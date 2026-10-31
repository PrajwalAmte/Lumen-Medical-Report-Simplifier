"""Parser basics: numbers, single rows, medicines, page bookkeeping."""

import pytest

from app.models.extraction import PageContent
from app.services.parser import extract_medicines, parse_pages
from app.services.parser.reader import parse_number


def _page(*lines: str, page_num: int = 1) -> PageContent:
    return PageContent(page_num=page_num, lines=list(lines), raw_text="\n".join(lines))


def _values(*lines: str) -> dict:
    return {v.test_id: v for v in parse_pages([_page(*lines)]).values}


class TestParseNumber:
    @pytest.mark.parametrize("raw, expected", [
        ("42", 42.0), ("12.5", 12.5), ("4,500", 4500.0), ("2,50,000", 250000.0), ("  7.2 ", 7.2),
    ])
    def test_numbers(self, raw, expected):
        assert parse_number(raw) == expected

    @pytest.mark.parametrize("raw", ["abc", None, ""])
    def test_garbage(self, raw):
        assert parse_number(raw) is None


class TestTestValues:
    def test_hemoglobin(self):
        hb = _values("Hemoglobin: 14.5 g/dL")["hemoglobin"]
        assert (hb.value_numeric, hb.unit) == (14.5, "g/dL")

    def test_alias(self):
        assert _values("HGB 10.0 g/dl")["hemoglobin"].value_numeric == 10.0

    def test_comma_grouped_value(self):
        assert _values("WBC Count: 8,500 cells/mcL")["wbc_count"].value_numeric == 8500

    def test_no_match(self):
        assert _values("The patient feels fine.") == {}

    def test_source_page_and_tier(self):
        result = parse_pages([
            _page("Random stuff"),
            PageContent(page_num=2, lines=["HbA1c: 5.9 %"], raw_text="HbA1c: 5.9 %", extraction_tier="tesseract"),
        ])
        [hba1c] = result.values
        assert (hba1c.source_page, hba1c.extraction_tier) == (2, "tesseract")
        assert result.extraction_tier == "tesseract"

    def test_empty_document(self):
        result = parse_pages([])
        assert (result.values, result.medicines, result.extraction_tier) == ([], [], "digital_text")


class TestMedicines:
    def test_detected_on_dosage_line(self):
        [med] = extract_medicines([_page("Patient prescribed paracetamol 500mg twice daily.")])
        assert (med.id, med.name, med.category) == ("acetaminophen", "Acetaminophen", "analgesic")

    def test_detected_in_prescription_section(self):
        meds = extract_medicines([_page("Prescription", "Metformin 500mg")])
        assert [m.id for m in meds] == ["metformin"]

    def test_deduplicated(self):
        meds = extract_medicines([_page("Tab paracetamol", "Tab paracetamol 650 twice daily")])
        assert [m.id for m in meds] == ["acetaminophen"]

    def test_lab_rows_are_not_medicines(self):
        assert extract_medicines([_page("Vitamin D: 12 ng/mL", "Ferritin: 45 ng/mL")]) == []

    def test_no_match(self):
        assert extract_medicines([_page("Tab something unknown daily")]) == []
