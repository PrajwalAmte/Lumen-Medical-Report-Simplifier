"""
Regression tests for extraction bugs found in the reliability audit:

1. Formula constants: "eAG = 28.7 x HbA1c - 46.7" must never yield HbA1c = 46.7.
2. Short-alias collisions: "22K cells" must not be potassium; "Nausea" not sodium.
3. Line classification feeds the scoring that discounts non-result rows.
"""

import re

import pytest

from app.models.extraction import PageContent
from app.services.parser import parse_pages
from app.services.parser.aliases import build_pattern, find_test_names
from app.services.parser.lines import (
    LINE_FORMULA, LINE_HEADER, LINE_RANGE, LINE_RX, LINE_UNKNOWN, classify_line,
)
from app.services.parser.scoring import score_candidate


def _values(text: str) -> dict:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return {v.test_id: v.value_numeric for v in parse_pages([PageContent(1, lines, text)]).values}


class TestClassifyLine:
    @pytest.mark.parametrize("line, expected", [
        ("eAG (mg/dL) = 28.7 x HbA1c - 46.7", LINE_FORMULA),
        ("eAG = (28.7 × HbA1c) − 46.7", LINE_FORMULA),
        ("Normal range: 4.0 - 5.6", LINE_RANGE),
        ("Reference range: 13-17 g/dL", LINE_RANGE),
        ("Tab Metformin 500mg", LINE_RX),
        ("Prescribed for 5 days", LINE_RX),
        ("Prescription", LINE_HEADER),
        ("rx", LINE_HEADER),
        ("Hemoglobin: 14.5 g/dL", LINE_UNKNOWN),
        ("WBC: 8500 cells/mcL", LINE_UNKNOWN),
        ("WBC 7.5 x 10^3/uL", LINE_UNKNOWN),   # scientific notation is not a formula
    ])
    def test_classification(self, line, expected):
        assert classify_line(line) == expected


class TestShortAliasGuard:
    def test_k_needs_word_boundaries(self):
        pattern = re.compile(build_pattern("k"), re.IGNORECASE)
        assert not pattern.search("WBC: 22K cells/mcL")
        assert pattern.search("K: 5.1 mEq/L")

    def test_na_does_not_match_inside_words(self):
        pattern = re.compile(build_pattern("Na"), re.IGNORECASE)
        assert not pattern.search("Nausea: patient reports mild nausea")
        assert pattern.search("Na: 140 mEq/L")

    def test_hb_preceded_by_digit(self):
        assert not re.compile(build_pattern("hb"), re.IGNORECASE).search("100HB: something")

    def test_long_alias_uses_word_boundaries(self):
        pattern_str = build_pattern("hemoglobin")
        assert "(?<!" not in pattern_str
        assert re.search(pattern_str, "Hemoglobin: 14.5 g/dL", re.IGNORECASE)

    def test_short_alias_mid_line_needs_delimiter(self):
        assert [m.test_id for m in find_test_names("500 mg 2 tabs")] == []


class TestScoreCandidate:
    def _score(self, value, unit, line_type, test_id="hba1c", catalog_unit="%"):
        return score_candidate(value=value, unit=unit, test_id=test_id, alias=test_id,
                               line_type=line_type, catalog_unit=catalog_unit)

    def test_formula_line_negative(self):
        assert self._score(46.7, "", LINE_FORMULA) < 0

    def test_hard_limit_violation_negative(self):
        assert self._score(46.7, "%", LINE_UNKNOWN) < 0

    def test_catalog_unit_bonus(self):
        assert self._score(5.9, "%", LINE_UNKNOWN) > self._score(5.9, "", LINE_UNKNOWN)

    def test_result_beats_formula(self):
        assert self._score(5.9, "%", LINE_UNKNOWN) > self._score(46.7, "", LINE_FORMULA)

    def test_range_line_negative(self):
        assert self._score(4.0, "%", LINE_RANGE) < 0

    def test_rx_line_negative(self):
        assert self._score(500.0, "mg", LINE_RX, test_id="hemoglobin", catalog_unit="g/dL") < 0


class TestRegressions:
    def test_formula_constant_not_selected(self):
        assert _values("HbA1c: 5.9 %\neAG (mg/dL) = 28.7 x HbA1c - 46.7")["hba1c"] == 5.9

    def test_formula_only_yields_nothing_wrong(self):
        assert _values("eAG (mg/dL) = 28.7 x HbA1c - 46.7").get("hba1c") != 46.7

    def test_22k_is_not_potassium(self):
        assert "potassium" not in _values("WBC: 22K cells/mcL")

    @pytest.mark.parametrize("line", ["K: 4.5 mEq/L", "Potassium: 4.5 mEq/L"])
    def test_potassium_extracted(self, line):
        assert _values(line)["potassium"] == 4.5

    def test_header_lines_do_not_crash(self):
        assert isinstance(_values("Patient Age: 45\nDate: 12/01/2024\nLab: SRL Diagnostics"), dict)
