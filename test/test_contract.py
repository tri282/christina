"""Cost semantics: the two columns never conflate, and an unpriced stage poisons the notional total."""

from __future__ import annotations

import pytest

from src.providers.contract import (
    FREE,
    UNPRICED,
    Capabilities,
    Cost,
    ModelProvider,
    Needs,
    Request,
    Response,
    Usage,
    total_cost,
)

CAPS = Capabilities(
    structured_output="native",
    tool_calling="native",
    streaming=False,
    max_context_tokens=131_072,
    max_output_tokens=32_768,
    rate_limit_signal="reset_header",
)


def priced(usd: float, *, metered: bool = False) -> Cost:
    return Cost(usd_actual=usd if metered else 0.0, usd_notional=usd, metered=metered, rate_card="rc")


def test_free_and_unpriced_never_render_the_same():
    assert FREE.usd_notional == 0.0 and FREE.priced
    assert UNPRICED.usd_notional is None and not UNPRICED.priced


def test_one_unpriced_stage_poisons_the_notional_total():
    total = total_cost([priced(0.01), UNPRICED, priced(0.02)])
    assert total.usd_notional is None


def test_an_unmetered_stage_still_gives_a_real_zero_actual():
    total = total_cost([priced(0.01), priced(0.02)])
    assert total.usd_actual == 0.0
    assert total.metered is False
    assert total.usd_notional == pytest.approx(0.03)


def test_the_total_is_metered_only_if_every_stage_is():
    assert total_cost([priced(0.01, metered=True), priced(0.02, metered=True)]).metered is True
    assert total_cost([priced(0.01, metered=True), priced(0.02)]).metered is False


def test_an_empty_roll_up_is_free_not_unpriced():
    assert total_cost([]) is FREE


def test_a_mixed_rate_card_does_not_claim_one():
    a = Cost(usd_actual=0.0, usd_notional=0.01, metered=False, rate_card="rc-1")
    b = Cost(usd_actual=0.0, usd_notional=0.01, metered=False, rate_card="rc-2")
    assert total_cost([a, b]).rate_card is None
    assert total_cost([a, a]).rate_card == "rc-1"


# --- capability requirements ---------------------------------------------

def test_emulated_structured_output_is_a_degradation_not_a_failure():
    needs = Needs(structured_output="native")
    emulated = Capabilities(**{**CAPS.__dict__, "structured_output": "emulated"})
    assert needs.unmet(emulated) == []
    assert needs.degradations(emulated, "system") == ["emulated_structured_output"]


def test_no_structured_output_at_all_is_unmet():
    needs = Needs(structured_output="native")
    none = Capabilities(**{**CAPS.__dict__, "structured_output": "none"})
    assert needs.unmet(none) == ["structured_output"]


@pytest.mark.parametrize(("role", "degraded"), [("system", []), ("developer", []), ("user", ["no_system_role"])])
def test_only_a_folded_authority_role_degrades(role, degraded):
    needs = Needs(authority_turn=True)
    assert needs.unmet(CAPS) == []
    assert needs.degradations(CAPS, role) == degraded


def test_a_context_window_that_is_too_small_is_unmet():
    assert Needs(min_context_tokens=200_000).unmet(CAPS) == ["max_context_tokens<200000"]


# --- the fake adapter satisfies the Protocol structurally ----------------

class FakeProvider:
    name = "fake"
    model = "fake-1"
    caps = CAPS
    authority_role = "system"

    def estimate_notional(self, req: Request) -> float | None:
        return FREE.usd_notional

    async def complete(self, req: Request) -> Response:
        return Response(
            text="ok",
            usage=Usage(prompt_tokens=1, completion_tokens=1, model=self.model, cost=FREE),
            finish_reason="stop",
        )

    async def embed(self, texts, *, routing=None):
        raise NotImplementedError

    def estimate_notional_embed(self, texts):
        return FREE.usd_notional

    async def decide(self, state, questions):
        raise NotImplementedError

    def estimate_notional_decide(self, state):
        return FREE.usd_notional


def test_a_fake_adapter_satisfies_the_protocol_with_no_base_class():
    assert isinstance(FakeProvider(), ModelProvider)
