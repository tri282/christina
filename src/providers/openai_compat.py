"""One OpenAI-compatible adapter. Groq is the P0 binding (D35).

stdlib `urllib` in a worker thread rather than an HTTP dependency: the P-1 probes established the
surface on urllib and D19 keeps the arXiv fetch there too, so a client library would be a dependency
carrying no new capability. Groq sits behind Cloudflare and answers 403 to urllib's default agent, so
the User-Agent is explicit (P-1-F22).

The rate limiter is acquired before every call, on a free key and a paid one alike (D37).
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request
from typing import Any

from src.providers.contract import (
    AuthorityRole,
    Capabilities,
    Decisions,
    Embeddings,
    Message,
    Request,
    Response,
    TransportError,
    Usage,
)
from src.providers.limits import QuotaExhausted, RateLimiter
from src.providers.pricing import RateCard

logger = logging.getLogger(__name__)


def _wire(m: Message) -> dict[str, Any]:
    """A `Message` in the OpenAI chat-completions request shape: `tool_calls`/`tool_call_id` are
    included only when set, so an ordinary turn still serializes exactly as before (D112)."""
    out: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.tool_calls is not None:
        out["tool_calls"] = m.tool_calls
    if m.tool_call_id is not None:
        out["tool_call_id"] = m.tool_call_id
    return out

#: Wait for a 429 that arrives without a `retry-after` header.
_DEFAULT_429_WAIT = 10.0

#: A longer wait is a daily cap (Groq TPD, P0-F42), not a per-minute window: fail instead of sleeping.
_MAX_429_WAIT = 60.0

#: Rough chars-per-token for the pre-call reservation. The limiter is trued up with the real count
#: once usage comes back, so this only has to be close enough to schedule.
_CHARS_PER_TOKEN = 4


class OpenAICompatProvider:
    """Speaks `/chat/completions`. Structural match for `ModelProvider`, no base class."""

    def __init__(
        self,
        *,
        name: str,
        model: str,
        base_url: str,
        api_key: str,
        caps: Capabilities,
        authority_role: AuthorityRole,
        limiter: RateLimiter,
        rate_card: RateCard,
        user_agent: str,
        timeout_s: float,
        metered: bool,
        max_attempts: int,
        routing: dict[str, Any] | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self.caps = caps
        self.authority_role = authority_role
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._limiter = limiter
        self._rate_card = rate_card
        self._user_agent = user_agent
        self._timeout_s = timeout_s
        self._metered = metered
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._max_attempts = max_attempts
        #: The router's upstream-preference object (OpenRouter `provider`), bound per binding
        #: (D161). `None`/empty sends no `provider` field: byte-identical to a non-routed request.
        self._routing = routing or None

    async def complete(self, req: Request) -> Response:
        messages, degraded = self._shape_messages(req.messages)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": req.max_output_tokens,
            "temperature": req.temperature,
        }
        if req.output_schema is not None:
            if self.caps.structured_output == "native":
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "output", "schema": req.output_schema, "strict": True},
                }
            elif self.caps.structured_output == "emulated":
                degraded.append("emulated_structured_output")
            else:
                raise TransportError(f"{self.name}/{self.model} cannot produce structured output")
        if req.tools is not None:
            payload["tools"] = req.tools
        if self._routing is not None:
            payload["provider"] = self._routing
        if req.reasoning_effort is not None:
            # D75/D79: the OpenAI Chat Completions `reasoning_effort` field, which is the shape
            # every OpenAI-compatible server (vLLM, Baseten) that forwards gpt-oss's harmony
            # `Reasoning: <level>` system line documents. Unverified against Baseten specifically —
            # no probe of it exists in this repo (D75 residual); flagged, not guessed silently.
            payload["reasoning_effort"] = req.reasoning_effort

        estimated_tokens = self._estimate_tokens(messages) + req.max_output_tokens
        entry = await self._limiter.acquire(estimated_tokens)

        body = await self._post_with_retry("/chat/completions", payload)
        usage = self._usage(body)
        self._limiter.true_up(entry, usage.total_tokens)

        choice = body["choices"][0]
        text = choice["message"].get("content") or ""
        parsed = None
        if req.output_schema is not None and text:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                raise TransportError(f"structured output was not valid JSON: {exc}") from exc

        return Response(
            text=text,
            usage=usage,
            finish_reason=choice.get("finish_reason", "unknown"),
            parsed=parsed,
            tool_calls=choice["message"].get("tool_calls") or [],
            degraded_capabilities=degraded,
            upstream=body.get("provider"),
        )

    async def embed(self, texts: list[str], *, routing: dict[str, Any] | None = None) -> Embeddings:
        """`/embeddings` for a batch, in input order. Offline index builds only (P6-F2, G23).
        `routing` is a router's upstream-preference object (OpenRouter `provider`), sent as is."""
        entry = await self._limiter.acquire(sum(len(t) for t in texts) // _CHARS_PER_TOKEN)
        payload: dict[str, Any] = {"model": self.model, "input": texts}
        if routing is not None:
            payload["provider"] = routing
        body = await self._post_with_retry("/embeddings", payload)
        usage = self._usage(body)
        self._limiter.true_up(entry, usage.total_tokens)
        data = sorted(body["data"], key=lambda d: d.get("index", 0))  # stable: no index keeps wire order
        if len(data) != len(texts):
            raise TransportError(f"{self.name} returned {len(data)} embeddings for {len(texts)} inputs")
        return Embeddings(vectors=[d["embedding"] for d in data], usage=usage, upstream=body.get("provider"))

    async def decide(self, state: str, questions: dict[str, Any]) -> Decisions:
        """OpenRouter's decision endpoint (D173, `jev-auditor.md` step 1): `state` is the data, each
        question carries its own `instructions`; answers are typed values, never text. The
        binding's routing object is sent as `provider`, as `complete()` does."""
        entry = await self._limiter.acquire(len(state) // _CHARS_PER_TOKEN)
        payload: dict[str, Any] = {"model": self.model, "state": state, "questions": questions}
        if self._routing is not None:
            payload["provider"] = self._routing
        body = await self._post_with_retry("/systemone", payload)
        raw = body.get("usage") or {}
        prompt_tokens, completion_tokens = int(raw.get("input_tokens", 0)), int(raw.get("output_tokens", 0))
        usage = Usage(
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, model=self.model,
            cost=self._rate_card.cost(
                provider=self.name, model=self.model, prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens, metered=self._metered,
            ),
            estimated=not raw,
        )
        self._limiter.true_up(entry, usage.total_tokens)
        answers = body.get("answers")
        if not isinstance(answers, dict) or set(answers) != set(questions):
            raise TransportError(f"{self.name} returned answers for {sorted(answers or {})}, asked {sorted(questions)}")
        return Decisions(answers=answers, usage=usage, upstream=body.get("provider"))

    def estimate_notional_decide(self, state: str) -> float | None:
        """Input-priced like `estimate_notional_embed`; a decision call bills no completion (D173)."""
        return self._rate_card.cost(
            provider=self.name, model=self.model, prompt_tokens=len(state) // _CHARS_PER_TOKEN,
            completion_tokens=0, metered=self._metered,
        ).usd_notional

    async def _post_with_retry(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Retry only a 429, for the interval the provider names, up to `max_attempts` total (D43)."""
        for attempt in range(1, self._max_attempts + 1):
            try:
                return await asyncio.to_thread(self._post, path, payload)
            except TransportError as exc:
                last = attempt == self._max_attempts
                if exc.status != 429 or last:
                    raise
                delay = exc.retry_after if exc.retry_after is not None else _DEFAULT_429_WAIT
                if delay > _MAX_429_WAIT:
                    raise QuotaExhausted(str(exc), status=429) from exc
                logger.warning(
                    "%s/%s rate-limited, waiting %.1fs (attempt %d of %d)",
                    self.name, self.model, delay, attempt, self._max_attempts,
                )
                # Sleep only: re-acquiring would reserve the same call twice in the window.
                await asyncio.sleep(delay)
        raise TransportError(f"{self.name} exhausted {self._max_attempts} attempts")

    def _shape_messages(self, messages: list[Message]) -> tuple[list[dict[str, Any]], list[str]]:
        """Send the `system` turn in the binding's authority role (P4pre-F5).

        `system` passes as-is; `developer` renames the wire role only; `user` folds it into the first
        user turn and degrades rather than refusing to boot (docs/02-provider-seam.md §IV), stamped
        on the step. `assistant` tool-call turns and `tool` results pass through `_wire` unchanged
        under every role (D112).
        """
        if self.authority_role == "system":
            return [_wire(m) for m in messages], []
        if self.authority_role == "developer":
            return [_wire(m) | {"role": "developer"} if m.role == "system" else _wire(m) for m in messages], []

        system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content)
        rest = [m for m in messages if m.role != "system"]
        if not system:
            return [_wire(m) for m in rest], []

        folded: list[dict[str, Any]] = []
        injected = False
        for message in rest:
            if message.role == "user" and not injected:
                folded.append({"role": "user", "content": f"{system}\n\n{message.content}"})
                injected = True
            else:
                folded.append(_wire(message))
        if not injected:
            folded.insert(0, {"role": "user", "content": system})
        return folded, ["no_system_role"]

    def estimate_notional(self, req: Request) -> float | None:
        """Price the reservation, not the hoped-for usage: prompt estimate plus the output ceiling."""
        prompt_tokens = sum(len(m.content or "") for m in req.messages) // _CHARS_PER_TOKEN
        return self._rate_card.cost(
            provider=self.name,
            model=self.model,
            prompt_tokens=prompt_tokens,
            completion_tokens=req.max_output_tokens,
            metered=self._metered,
        ).usd_notional

    def estimate_notional_embed(self, texts: list[str]) -> float | None:
        """Notional USD for an embed batch, priced the same way `estimate_notional` prices a
        completion: no completion tokens, since an embed call has none (D156)."""
        prompt_tokens = sum(len(t) for t in texts) // _CHARS_PER_TOKEN
        return self._rate_card.cost(
            provider=self.name, model=self.model, prompt_tokens=prompt_tokens, completion_tokens=0,
            metered=self._metered,
        ).usd_notional

    def _estimate_tokens(self, messages: list[dict[str, Any]]) -> int:
        return sum(len(m.get("content") or "") for m in messages) // _CHARS_PER_TOKEN

    def _usage(self, body: dict[str, Any]) -> Usage:
        raw = body.get("usage") or {}
        prompt_tokens = int(raw.get("prompt_tokens", 0))
        completion_tokens = int(raw.get("completion_tokens", 0))
        return Usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=self.model,
            cost=self._rate_card.cost(
                provider=self.name,
                model=self.model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                metered=self._metered,
            ),
            estimated=not raw,
        )

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{self._base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "User-Agent": self._user_agent,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout_s) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            retry_after = exc.headers.get("retry-after") if exc.headers else None
            # The body carries the reason -- a 400 naming an unsupported field is unactionable
            # without it, and a 429 body is what P1's rate-limit work reads.
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:600]
            except OSError:
                detail = "<body unavailable>"
            raise TransportError(
                f"{self.name} returned HTTP {exc.code}: {detail}",
                status=exc.code,
                retry_after=float(retry_after) if retry_after else None,
            ) from exc
        except urllib.error.URLError as exc:
            raise TransportError(f"{self.name} unreachable: {exc.reason}") from exc
        except OSError as exc:
            # A read that times out mid-body raises a bare TimeoutError from the socket, which urllib
            # does not wrap in URLError. Uncaught it is not a ProviderError, so it escapes the seam
            # and kills the run instead of holding one section — B4 lost a sweep run to exactly that
            # (`P1-F26`). Last, so HTTPError and URLError keep their own branches.
            raise TransportError(f"{self.name} transport failure: {exc!r}") from exc
