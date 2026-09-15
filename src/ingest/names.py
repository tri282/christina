"""Mechanical name normalization for entity linking.

Vendored from `../mitya/src/rag/names.py:103-113` (D16), `normalize()` only. Its `fold()` and
`TRANSLIT_RULES` were **dropped**: they fold Russian transliteration conventions
(`Matveyevitch`/`Matveevich`) onto a shared key, which a research-paper hub has no use for, and
D16's drop case says a unit that cannot be taken cleanly is rewritten rather than carried.

The output is a match key, never written back over a canonical name (§VII.6): a model never merges
two existing canonicals, and creating a new one is normalization plus exact match.
"""

from __future__ import annotations

import re
import unicodedata

LIGATURES = {"æ": "ae", "œ": "oe", "ﬁ": "fi", "ﬂ": "fl"}

_SEPARATORS = re.compile(r"[\s\-_/]+")


def normalize(name: str) -> str:
    """Casefold, expand ligatures, strip diacritics, collapse separators."""
    text = name.casefold()
    for ligature, expansion in LIGATURES.items():
        text = text.replace(ligature, expansion)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _SEPARATORS.sub(" ", text).strip()
