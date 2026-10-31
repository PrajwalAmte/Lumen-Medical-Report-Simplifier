"""Patient context printed in the report header."""

import re
from typing import List, Optional

from app.models.extraction import PageContent

_SEX_PATTERNS = [
    re.compile(r"\b(?:sex|gender)\s*[:\-/]?\s*(male|female|m|f)\b", re.IGNORECASE),
    re.compile(
        r"\bage\s*/\s*(?:sex|gender)\s*[:\-]?\s*\d{1,3}\s*(?:y|yrs?|years?)?\.?\s*[/,]\s*(male|female|m|f)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b\d{1,3}\s*(?:y|yrs?|years?)\.?\s*[/,]\s*(male|female|m|f)\b", re.IGNORECASE),
]


def detect_patient_sex(pages: List[PageContent]) -> Optional[str]:
    """"male" / "female" from headers like "Age/Sex: 45 Y / F", or None."""
    for page in pages:
        text = page.raw_text or "\n".join(page.lines)
        for pattern in _SEX_PATTERNS:
            m = pattern.search(text)
            if m:
                return "male" if m.group(1).lower().startswith("m") else "female"
    return None
