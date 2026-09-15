"""Rate card: a missing row is UNPRICED, never zero; a stale card warns and still prices."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from src.providers.pricing import RateCard

PATH = "pricing/2026-09-15.json"


def test_the_p0_card_prices_both_groq_tiers():
    card = RateCard.load(PATH, warn_after_days=3650)
    cost = card.cost(provider="groq", model="openai/gpt-oss-20b", prompt_tokens=1000, completion_tokens=1000, metered=False)
    assert cost.usd_notional == 0.000075 + 0.0003
    assert cost.usd_actual == 0.0
    assert cost.rate_card == "2026-09-15"


def test_a_free_tier_call_is_a_priced_zero_not_an_unpriced_one():
    card = RateCard.load(PATH, warn_after_days=3650)
    cost = card.cost(provider="groq", model="openai/gpt-oss-20b", prompt_tokens=10, completion_tokens=0, metered=False)
    assert cost.usd_actual == 0.0 and cost.priced


def test_a_metered_call_bills_the_notional_figure():
    card = RateCard.load(PATH, warn_after_days=3650)
    cost = card.cost(provider="groq", model="openai/gpt-oss-120b", prompt_tokens=1000, completion_tokens=0, metered=True)
    assert cost.usd_actual == cost.usd_notional == 0.00015


def test_a_missing_row_is_unpriced_not_zero(caplog):
    card = RateCard.load(PATH, warn_after_days=3650)
    with caplog.at_level(logging.WARNING):
        cost = card.cost(provider="openai", model="gpt-5", prompt_tokens=100, completion_tokens=100, metered=True)
    assert cost.usd_notional is None
    assert not cost.priced
    assert "UNPRICED" in caplog.text


def test_a_stale_card_warns_and_still_prices(caplog, tmp_path):
    payload = json.loads(Path(PATH).read_text())
    payload["read_date"] = "2020-01-01"
    stale = tmp_path / "old.json"
    stale.write_text(json.dumps(payload))
    with caplog.at_level(logging.WARNING):
        card = RateCard.load(stale, warn_after_days=30)
    assert "stale" in caplog.text
    assert card.cost(provider="groq", model="openai/gpt-oss-20b", prompt_tokens=1000, completion_tokens=0, metered=False).priced


def test_every_row_carries_a_source_url_and_a_read_date():
    payload = json.loads(Path(PATH).read_text())
    assert payload["read_date"]
    assert all(row["source_url"] for row in payload["rows"])
