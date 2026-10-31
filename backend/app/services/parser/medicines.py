"""
Medicine extraction.

Only fires inside a prescription section ("Rx", "Medications", …) or on lines
with dosage language, so lab rows like "Vitamin D 12 ng/mL" never become drugs.
Brand names come in via the synonyms catalog ("Dolo" → paracetamol).
"""

from __future__ import annotations

import re
from typing import Dict, List

from app.models.extraction import ExtractedMedicine, PageContent
from app.services.catalog import MEDICINE_CATALOG, SYNONYMS
from app.services.parser.lines import LINE_HEADER, LINE_RX, classify_line

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\-]*")
_MIN_SINGLE_WORD_LEN = 4   # "tab", "cap", "od" are dosage words, not drugs
_MAX_NAME_WORDS = 3


def _build_name_index() -> Dict[str, str]:
    """Lowercase name (generic, alias or brand) → medicine id."""
    index: Dict[str, str] = {}
    for med_id, meta in MEDICINE_CATALOG.items():
        for name in [med_id, meta.get("display_name", ""), *meta.get("aliases", [])]:
            if name:
                index.setdefault(name.lower().strip(), med_id)
    for name, target in SYNONYMS.items():
        if target in MEDICINE_CATALOG:
            index.setdefault(name.lower().strip(), target)
    return index


_NAME_INDEX = _build_name_index()


def _medicine_ids_in(line: str) -> List[str]:
    tokens = _TOKEN_RE.findall(line.lower())
    found: List[str] = []
    for size in range(_MAX_NAME_WORDS, 0, -1):
        for i in range(len(tokens) - size + 1):
            phrase = " ".join(tokens[i:i + size])
            if size == 1 and len(phrase) < _MIN_SINGLE_WORD_LEN:
                continue
            med_id = _NAME_INDEX.get(phrase)
            if med_id and med_id not in found:
                found.append(med_id)
    return found


def extract_medicines(pages: List[PageContent]) -> List[ExtractedMedicine]:
    meds: Dict[str, ExtractedMedicine] = {}
    for page in pages:
        in_rx_section = False
        for line in page.lines:
            line_type = classify_line(line)
            if line_type == LINE_HEADER:
                in_rx_section = True
                continue
            if not in_rx_section and line_type != LINE_RX:
                continue
            for med_id in _medicine_ids_in(line):
                if med_id in meds:
                    continue
                meta = MEDICINE_CATALOG[med_id]
                meds[med_id] = ExtractedMedicine(
                    id=med_id,
                    name=meta.get("display_name") or med_id,
                    category=meta.get("category"),
                    source_page=page.page_num,
                    source_line=line.strip(),
                )
    return list(meds.values())
