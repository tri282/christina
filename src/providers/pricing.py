"""The rate card: a dated, hand-maintained table that turns tokens into `usd_notional`.

Notional cost is `[computed]`, never `[measured]`, and is only quotable with its rate-card id (D20).
A missing row is `UNPRICED`, never zero — "this cost nothing" and "we could not work out what this
cost" must never render the same. A stale card warns; it never refuses (D20).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from src.providers.contract import UNPRICED, Cost

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Rate:
    usd_per_1k_prompt: float
    usd_per_1k_completion: float
    source_url: str


@dataclass(frozen=True)
class RateCard:
    rate_card: str
    read_date: date
    rates: dict[tuple[str, str], Rate]

    @classmethod
    def load(cls, path: Path | str, *, warn_after_days: int) -> RateCard:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        read_date = date.fromisoformat(payload["read_date"])
        age = (datetime.now(UTC).date() - read_date).days
        if age > warn_after_days:
            logger.warning(
                "rate card %s was read %d days ago (over %d); notional USD may be stale",
                payload["rate_card"],
                age,
                warn_after_days,
            )
        rates = {
            (row["provider"], row["model"]): Rate(
                usd_per_1k_prompt=row["usd_per_1k_prompt"],
                usd_per_1k_completion=row["usd_per_1k_completion"],
                source_url=row["source_url"],
            )
            for row in payload["rows"]
        }
        return cls(rate_card=payload["rate_card"], read_date=read_date, rates=rates)

    def cost(
        self,
        *,
        provider: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        metered: bool,
    ) -> Cost:
        """Price one call. No row means UNPRICED, which poisons the notional total downstream."""
        rate = self.rates.get((provider, model))
        if rate is None:
            logger.warning("no rate-card row for %s/%s; cost is UNPRICED", provider, model)
            return UNPRICED

        notional = (
            prompt_tokens / 1000 * rate.usd_per_1k_prompt
            + completion_tokens / 1000 * rate.usd_per_1k_completion
        )
        return Cost(
            usd_actual=notional if metered else 0.0,
            usd_notional=notional,
            metered=metered,
            rate_card=self.rate_card,
        )
