"""
Test-name matching.

Every catalog alias (plus synonyms and common Indian report spellings) is
compiled once.  For each line, all hits are collected and the longest
non-overlapping ones win — "HDL Cholesterol" beats "Cholesterol", "Mean
Corpuscular Hemoglobin" beats "Hemoglobin".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Pattern, Tuple

from app.services.catalog import SYNONYMS, TEST_CATALOG

# Spellings seen on Indian lab reports that the catalog doesn't carry.
EXTRA_ALIASES: Dict[str, List[str]] = {
    "fasting_glucose": [
        "glucose fasting", "glucose, fasting", "glucose (fasting)", "fasting glucose",
        "fasting plasma glucose", "plasma glucose fasting", "blood glucose fasting",
        "blood sugar fasting", "sugar fasting", "fpg", "glucose - fasting",
    ],
    "pp_glucose": [
        "glucose pp", "glucose post prandial", "glucose, post prandial",
        "post prandial glucose", "postprandial glucose", "post prandial blood sugar",
        "plasma glucose pp", "blood sugar pp", "glucose (pp)", "ppbg", "glucose - pp",
    ],
    "random_glucose": [
        "glucose random", "glucose, random", "random glucose", "blood glucose random",
        "random plasma glucose", "rbg",
    ],
    "wbc_count": ["total wbc count", "total leucocyte count", "total leucocytes count", "total count"],
    "hemoglobin": ["hemoglobin (hb)", "haemoglobin (hb)"],
    "cholesterol_hdl_ratio": [
        "chol/hdl ratio", "total cholesterol/hdl ratio", "tc/hdl ratio", "cholesterol/hdl ratio",
    ],
}

# Aliases this short ("k", "na", "hb", "mg") collide with ordinary text.
SHORT_ALIAS_MAX_LEN = 3


@dataclass(frozen=True)
class NameMatch:
    test_id: str
    alias: str
    start: int
    end: int

    @property
    def is_short(self) -> bool:
        return len(self.alias) <= SHORT_ALIAS_MAX_LEN

    @property
    def max_gap_words(self) -> int:
        """Method/specimen words allowed between name and value ("TSH  CLIA  2.5").

        One- and two-letter aliases get none — "mg" in "500 mg 2 tabs" must
        never become magnesium = 2.
        """
        n = len(self.alias)
        return 0 if n <= 2 else 2 if n == 3 else 3


def build_pattern(alias: str) -> str:
    """Name-matching regex for one alias.

    Short aliases must not touch a word character on either side ("22K cells"
    and "Nausea" must not match "k" / "na").  Long aliases use word boundaries
    and tolerate variable whitespace ("Glucose   Fasting").  OCR digit/letter
    confusions are accepted ("HbAlc", "Vitamin Bl2").
    """
    stripped = alias.strip()
    escaped = re.escape(stripped).replace(r"\ ", r"\s+").replace("/", r"\s*/\s*")
    escaped = re.sub(r"(?<=[A-Za-z])1|1(?=[A-Za-z])", "[1lI]", escaped)
    escaped = re.sub(r"(?<=[A-Za-z])0|0(?=[A-Za-z])", "[0O]", escaped)
    if len(stripped) <= SHORT_ALIAS_MAX_LEN:
        return rf"(?<![\w]){escaped}(?![\w])"
    lead = r"\b" if stripped[:1].isalnum() else ""
    tail = r"\b" if stripped[-1:].isalnum() else ""
    return rf"{lead}{escaped}{tail}"


def _aliases_for(test_id: str, meta: dict) -> List[str]:
    names = [meta.get("display_name") or test_id, *meta.get("aliases", [])]
    names += EXTRA_ALIASES.get(test_id, [])
    names += [syn for syn, target in SYNONYMS.items() if target == test_id]
    unique: Dict[str, str] = {}
    for name in names:
        name = (name or "").strip()
        if name:
            unique.setdefault(name.lower(), name)
    return list(unique.values())


def _compile_index() -> List[Tuple[str, str, Pattern[str]]]:
    index = []
    for test_id, meta in TEST_CATALOG.items():
        for alias in _aliases_for(test_id, meta):
            index.append((test_id, alias, re.compile(build_pattern(alias), re.IGNORECASE)))
    return index


_INDEX = _compile_index()


def _short_alias_in_context(line: str, match: NameMatch) -> bool:
    """A short alias counts only at the start of a row or when followed by a delimiter."""
    if not line[:match.start].strip(" \t•·*-|"):
        return True
    return bool(re.match(r"\s*(?:\([^()]{0,30}\)\s*)?[:\-|=]", line[match.end:]))


def find_test_names(line: str) -> List[NameMatch]:
    """All test-name hits in *line*, longest-first with overlaps removed, in reading order."""
    hits = [
        NameMatch(test_id, alias, m.start(), m.end())
        for test_id, alias, pattern in _INDEX
        for m in pattern.finditer(line)
    ]
    hits.sort(key=lambda h: (-(h.end - h.start), h.start))

    accepted: List[NameMatch] = []
    for hit in hits:
        if any(hit.start < a.end and a.start < hit.end for a in accepted):
            continue
        if hit.is_short and not _short_alias_in_context(line, hit):
            continue
        accepted.append(hit)
    return sorted(accepted, key=lambda h: h.start)
