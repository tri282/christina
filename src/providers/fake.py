"""A deterministic adapter for dry runs and tests. Never reaches the network, never spends.

Satisfies `ModelProvider` structurally, like every real adapter. Its output is derived from the
prompt so a dry run exercises the real validate/persist path instead of a stub: claims quote the
section text verbatim, which is what "no span, no row" requires of a real model.
"""

from __future__ import annotations

import json
import re

from src.providers.contract import FREE, Capabilities, Request, Response, Usage

FAKE_CAPS = Capabilities(
    structured_output="native",
    tool_calling="none",
    streaming=False,
    max_context_tokens=131_072,
    max_output_tokens=32_768,
    supports_system_role=True,
    rate_limit_signal="none",
)

#: The prompt fences untrusted text between explicit markers; the fake reads the same fence
#: rather than a prose heading, so a prompt reword does not silently empty its output.
_SECTION = re.compile(r"<<<SECTION\s*(.*?)\s*^SECTION", re.DOTALL | re.MULTILINE)

#: Split on sentence punctuation followed by whitespace, so a decimal ("28.4 BLEU") does not end a
#: sentence. A character-class rule cannot express that and silently returns nothing on real text.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_MIN_CLAIM_CHARS = 40


class FakeProvider:
    """`name` is `fake` so no run of it can be mistaken for a real one in the trace."""

    name = "fake"
    model = "fake-1"
    caps = FAKE_CAPS

    def __init__(self, *, claims_per_section: int = 2) -> None:
        self.calls = 0
        self._claims_per_section = claims_per_section

    def estimate_notional(self, req: Request) -> float | None:
        """A fake call is priced at a real zero, not unpriced: a dry run must reach the ceiling."""
        return 0.0

    async def complete(self, req: Request) -> Response:
        self.calls += 1
        prompt = "\n".join(m.content for m in req.messages)
        body = _SECTION.search(prompt)
        text = body.group(1).strip() if body else ""

        if req.output_schema is None:
            payload = text[:200]
            return Response(text=payload, usage=self._usage(prompt, payload), finish_reason="stop")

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
        )

    def _usage(self, prompt: str, completion: str) -> Usage:
        return Usage(
            prompt_tokens=len(prompt) // 4,
            completion_tokens=len(completion) // 4,
            model=self.model,
            cost=FREE,
        )
