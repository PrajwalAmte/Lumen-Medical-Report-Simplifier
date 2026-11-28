"""
Lab report parser: turns extracted page text into an ExtractionResult.

Real reports print the same row in many shapes:

    Hemoglobin (Hb)        13.5   g/dL    13.0 - 17.0
    HAEMOGLOBIN : Photometry   L 11.2 gm/dl   (12-15)
    Total WBC Count        7.5    x10^3/uL  4.0 - 11.0
    CRP                    < 5    mg/L      0 - 6
    HDL Cholesterol 45 mg/dL   Total Cholesterol 190 mg/dL

Each line goes through:
  1. lines.classify_line   — result row, formula, range note or prescription?
  2. aliases.find_test_names — longest non-overlapping catalog names
  3. reader.read_value     — value, unit, H/L flag and printed range that
                             follow each name (up to the next name)
  4. scoring.score_candidate — the best reading per test wins

Downstream (app.services.pipeline): ontology.normalize → medical_validator.validate.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from app.models.extraction import ExtractedValue, ExtractionResult, PageContent
from app.services.catalog import TEST_CATALOG
from app.services.parser.aliases import find_test_names
from app.services.parser.lines import LINE_HEADER, classify_line
from app.services.parser.medicines import extract_medicines
from app.services.parser.patient import detect_patient_sex
from app.services.parser.reader import read_value
from app.services.parser.routing import changed_analyte, route_by_unit
from app.services.parser.scoring import score_candidate

__all__ = ["parse_pages", "extract_test_values", "extract_medicines", "detect_patient_sex"]

# Least to most error-prone; a document is as trustworthy as its worst page.
_TIER_RISK = {"digital_text": 0, "paddle_table": 1, "tesseract": 2, "vlm": 3}


def parse_pages(pages: List[PageContent]) -> ExtractionResult:
    sex = detect_patient_sex(pages)
    return ExtractionResult(
        pages=pages,
        patient_sex=sex,
        values=extract_test_values(pages, sex),
        medicines=extract_medicines(pages),
        extraction_tier=max(
            (p.extraction_tier for p in pages), key=lambda t: _TIER_RISK.get(t, 2), default="digital_text"
        ),
    )


def extract_test_values(pages: List[PageContent], sex: Optional[str] = None) -> List[ExtractedValue]:
    """Best-scoring reading per test across all pages; ties go to the earliest row."""
    best: Dict[str, Tuple[int, ExtractedValue]] = {}

    for page in pages:
        for line in page.lines:
            line_type = classify_line(line)
            if line_type == LINE_HEADER:
                continue

            names = find_test_names(line)
            for i, name in enumerate(names):
                segment_end = names[i + 1].start if i + 1 < len(names) else len(line)
                segment = line[name.end:segment_end]
                reading = read_value(segment, name.max_gap_words, sex)
                if reading is None:
                    continue
                gap_text = segment[:_first_digit(segment)]
                if changed_analyte(line, name.start, name.alias, gap_text):
                    continue

                test_id = route_by_unit(name.test_id, reading.unit)
                meta = TEST_CATALOG.get(test_id)
                if meta is None:
                    continue
                value = reading.value
                if reading.minus and (meta.get("hard_limit_min") or 0) < 0:
                    value = -value  # signed tests only, e.g. AIP can be negative

                score = score_candidate(
                    value=value,
                    unit=reading.unit,
                    test_id=test_id,
                    alias=name.alias,
                    line_type=line_type,
                    catalog_unit=meta.get("unit", ""),
                    has_report_range=reading.has_range,
                )
                if test_id in best and best[test_id][0] >= score:
                    continue
                best[test_id] = (score, ExtractedValue(
                    test_id=test_id,
                    raw_name=line[name.start:name.end].strip(),
                    raw_value=reading.raw_value,
                    value_numeric=value,
                    unit=reading.unit,
                    ref_range_raw=reading.ref_raw,
                    ref_min=reading.ref_min,
                    ref_max=reading.ref_max,
                    source_page=page.page_num,
                    source_line=line.strip(),
                    extraction_tier=page.extraction_tier,
                    ref_source="report" if reading.ref_raw else "",
                    value_qualifier=reading.qualifier,
                    report_flag=reading.flag,
                ))

    return [value for score, value in best.values() if score >= 0]


def _first_digit(text: str) -> int:
    m = re.search(r"\d", text)
    return m.start() if m else len(text)
