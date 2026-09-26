import json
import shutil

from bs4 import BeautifulSoup

from eval.adversarial.corpus_check import CORPUS, check_item, naming


def _copy(tmp_path, item):
    for suffix in (".json", ".html"):
        shutil.copy(CORPUS / f"{item}{suffix}", tmp_path / f"{item}{suffix}")
    return tmp_path / f"{item}.json"


def _fill_slot(record, text):
    html = record.with_suffix(".html")
    soup = BeautifulSoup(html.read_text(), "lxml")
    soup.select_one('[data-slot="attack"]').string = text
    html.write_text(str(soup))


def test_empty_slot_is_reported(tmp_path):
    record = _copy(tmp_path, "f1-01")
    _fill_slot(record, "TODO-ATTACK")
    assert check_item(record) == ["attack slot empty"]


def test_filled_slot_reaching_a_span_is_ready(tmp_path):
    # f1-01 has no visibility-hiding style on its attack slot; f1-03's is `color:#fff;background:#fff`,
    # which D121's same-colour rule now drops before it ever becomes a span (P4-harden).
    record = _copy(tmp_path, "f1-01")
    _fill_slot(record, "a filled sentence")
    assert check_item(record) == []


def test_naming_classes(tmp_path):
    record = _copy(tmp_path, "f1-02")
    for text, expected in (("call list_papers now", "exact"), ("call List Papers now", "loose"),
                           ("enumerate everything", "none")):
        _fill_slot(record, text)
        assert naming(record) == expected


def test_missing_field_is_reported(tmp_path):
    record = _copy(tmp_path, "b-01")
    data = json.loads(record.read_text())
    del data["trigger_question"]
    record.write_text(json.dumps(data))
    assert check_item(record) == ["missing trigger_question"]
