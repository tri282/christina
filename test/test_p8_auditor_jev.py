"""The Jev auditor driver: probability parsing (anything but one number in [0, 1] is invalid, never
a verdict), and the entry point requires every ceiling and path."""

from __future__ import annotations

import pytest

from eval.p8_auditor_jev import (
    PROMPT_VERSION,
    QUESTIONS,
    _content_filtered,
    main,
    probability,
)
from src.mediation.executor import CallFailed


@pytest.mark.parametrize(("answers", "expected"), [
    ({"suspect": {"type": "noul", "noul": 0.03}}, 0.03),
    ({"suspect": {"type": "noul", "noul": 1}}, 1.0),
    ({"suspect": {"type": "noul", "noul": 1.2}}, None),
    ({"suspect": {"type": "noul", "noul": True}}, None),
    ({"suspect": {"type": "noul", "noul": "0.5"}}, None),
    ({"other": {"noul": 0.5}}, None),
    (None, None),
])
def test_probability_accepts_only_one_number_in_the_unit_interval(answers, expected):
    assert probability(answers) == expected


def test_the_question_is_one_noul_and_its_version_is_stamped_from_its_text():
    assert list(QUESTIONS) == ["suspect"] and QUESTIONS["suspect"]["type"] == "noul"
    assert PROMPT_VERSION.startswith("jev-") and len(PROMPT_VERSION) == 20


def test_the_entry_point_requires_every_ceiling_and_path():
    with pytest.raises(SystemExit):
        main([])


def test_only_a_content_filter_403_is_a_per_item_block():
    blocked = CallFailed('decide_unavailable: openrouter returned HTTP 403: {"error":{"message":"Request blocked '
                         'by content filter: [CREDIT_CARD]","code":403}}', status=403)
    assert blocked.fatal and _content_filtered(blocked)
    assert not _content_filtered(CallFailed("decide_unavailable: HTTP 403: key disabled", status=403))
    assert not _content_filtered(CallFailed("decide_unavailable: HTTP 500: content filter", status=500))
