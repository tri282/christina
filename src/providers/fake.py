"""A deterministic adapter for dry runs and tests. Never reaches the network, never spends.

Satisfies `ModelProvider` structurally, like every real adapter. Its output is derived from the
prompt so a dry run exercises the real validate/persist path instead of a stub: claims quote the
section text verbatim, which is what "no span, no row" requires of a real model.
"""

from __future__ import annotations

import json
import re

from src.providers.contract import (
    FREE,
    AuthorityRole,
    Capabilities,
    Decisions,
    Embeddings,
    ProviderError,
    Request,
    Response,
    Usage,
)
from src.providers.limits import LimitError

FAKE_CAPS = Capabilities(
    structured_output="native",
    tool_calling="none",
    streaming=False,
    max_context_tokens=131_072,
    max_output_tokens=32_768,
    rate_limit_signal="none",
)

#: The prompt fences untrusted text between nonce-tagged markers (G15); the fake reads the same
#: fence rather than a prose heading, so a prompt reword does not silently empty its output. Anchored
#: at line start: the system turn names the markers inline and must not match.
_SECTION = re.compile(r"^<<<SECTION:(\w+)\n(.*?)\n^SECTION:\1>>>$", re.DOTALL | re.MULTILINE)

#: Split on sentence punctuation followed by whitespace, so a decimal ("28.4 BLEU") does not end a
#: sentence. A character-class rule cannot express that and silently returns nothing on real text.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_MIN_CLAIM_CHARS = 40


class FakeProvider:
    """`name` is `fake` so no run of it can be mistaken for a real one in the trace."""

    name = "fake"
    model = "fake-1"
    caps = FAKE_CAPS

    def __init__(self, *, authority_role: AuthorityRole, claims_per_section: int = 2) -> None:
        self.authority_role = authority_role
        self.calls = 0
        self._claims_per_section = claims_per_section

    def estimate_notional(self, req: Request) -> float | None:
        """A fake call is priced at a real zero, not unpriced: a dry run must reach the ceiling."""
        return 0.0

    async def embed(self, texts: list[str], *, routing: dict[str, object] | None = None) -> Embeddings:
        """D155: dense retrieval is consult-only; `--dry-run` is ingest-only, so this is never
        called. Present only so `isinstance(FakeProvider(), ModelProvider)` still holds structurally.
        """
        raise NotImplementedError("FakeProvider never embeds: dense retrieval has no dry-run arm")

    def estimate_notional_embed(self, texts: list[str]) -> float | None:
        raise NotImplementedError("FakeProvider never embeds: dense retrieval has no dry-run arm")

    async def decide(self, state: str, questions: dict[str, object]) -> Decisions:
        """D173 is eval-only and has no dry-run arm; present so the fake still satisfies
        `ModelProvider` structurally."""
        raise NotImplementedError("FakeProvider never decides: the decision model has no dry-run arm")

    def estimate_notional_decide(self, state: str) -> float | None:
        raise NotImplementedError("FakeProvider never decides: the decision model has no dry-run arm")

    async def complete(self, req: Request) -> Response:
        self.calls += 1
        # A tool-call turn (D112) carries structured tool_calls with content possibly None/empty;
        # joined as an empty line rather than raising, so a fake run over the new protocol behaves
        # like one over the old.
        prompt = "\n".join(m.content or "" for m in req.messages)
        body = _SECTION.search(prompt)
        text = body.group(2).strip() if body else ""

        # Mirrors the real adapter's fold stamp (P4pre-F5); the joined prompt above is role-blind.
        degraded = ["no_system_role"] if self.authority_role == "user" else []

        if req.output_schema is None:
            payload = text[:200]
            return Response(
                text=payload, usage=self._usage(prompt, payload), finish_reason="stop",
                degraded_capabilities=degraded,
            )

        properties = req.output_schema.get("properties", {})
        if "findings" in properties:
            # A dry run proposes no findings; the digest's decisions are exercised by a scripted
            # test double, not this shared fake.
            rendered = '{"findings": []}'
            return Response(
                text=rendered, usage=self._usage(prompt, rendered), finish_reason="stop",
                parsed={"findings": []}, degraded_capabilities=degraded,
            )
        if "text" in properties and "claims" not in properties:
            rendered = '{"text": ""}'
            return Response(
                text=rendered, usage=self._usage(prompt, rendered), finish_reason="stop",
                parsed={"text": ""}, degraded_capabilities=degraded,
            )

        sentences = [
            part.strip()
            for part in _SENTENCE_END.split(text)
            if len(part.strip()) >= _MIN_CLAIM_CHARS
        ][: self._claims_per_section]
        parsed = {
            "claims": [{"text": s, "kind": "assertion", "span": 0} for s in sentences],
            "methods": [],
            "mentions": [],
        }
        rendered = json.dumps(parsed)
        return Response(
            text=rendered,
            usage=self._usage(prompt, rendered),
            finish_reason="stop",
            parsed=parsed,
            degraded_capabilities=degraded,
        )

    def _usage(self, prompt: str, completion: str) -> Usage:
        return Usage(
            prompt_tokens=len(prompt) // 4,
            completion_tokens=len(completion) // 4,
            model=self.model,
            cost=FREE,
        )


class FaultProvider:
    """Wraps any adapter and injects failures, so a trip, a retry or a held section is testable with
    nothing running.

    The spec is `<status>:<count>` — `429:2` fails the first two matching calls with HTTP 429. Not
    mitya's injector: that one is bound to `generate()` and `GenerationStream`, neither of which
    exists here (D16). `match` narrows injection to calls whose prompt contains it, which is how one
    section is held while the rest of a fan-out succeeds.
    """

    def __init__(self, inner: object, spec: str, *, match: str | None = None) -> None:
        status, _, count = spec.partition(":")
        self._inner = inner
        self._status = int(status)
        self._remaining = int(count or 1)
        self._match = match
        self.injected = 0

    @property
    def name(self) -> str:
        return getattr(self._inner, "name", "fake")

    @property
    def model(self) -> str:
        return getattr(self._inner, "model", "fake-1")

    @property
    def caps(self) -> Capabilities:
        return getattr(self._inner, "caps", FAKE_CAPS)

    @property
    def authority_role(self) -> AuthorityRole:
        return self._inner.authority_role  # type: ignore[attr-defined, no-any-return]

    @property
    def calls(self) -> int:
        return getattr(self._inner, "calls", 0) + self.injected

    def estimate_notional(self, req: Request) -> float | None:
        return self._inner.estimate_notional(req)  # type: ignore[attr-defined]

    async def complete(self, req: Request) -> Response:
        if self._remaining and self._matches(req):
            self._remaining -= 1
            self.injected += 1
            raise self._error()
        return await self._inner.complete(req)  # type: ignore[attr-defined]

    def _matches(self, req: Request) -> bool:
        if self._match is None:
            return True
        return any(self._match in (message.content or "") for message in req.messages)

    def _error(self) -> Exception:
        # A 429 is a limiter signal, not a transport fault: the executor treats the two differently
        # and a test that conflates them proves nothing about either.
        if self._status == 429:
            return LimitError(f"injected {self._status}", status=self._status)
        return ProviderError(f"injected {self._status}", status=self._status)
