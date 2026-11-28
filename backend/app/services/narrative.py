"""
Narrative reports — radiology, ultrasound, ECG, echo.

These have no numeric results to parse: the content is the doctor's written
findings and impression.  This module pulls those out, without the
identifying header (name, UHID, bill and visit numbers) or the signature
block, so a host model can explain them without re-reading the whole file.
"""

from __future__ import annotations

import re
from typing import List, Optional

from app.models.extraction import PageContent
from app.services.document_classifier import detect_sections

_IDENTIFIER_RE = re.compile(
    r"\b(patient\s*name|uhid|age\s*/\s*(?:gender|sex)|op\s*visit|visit\s*(?:id|no)|printed\s*on|bill\s*no"
    r"|registration\s*no|employer\s*id|referred\s*by|advised/pres|qualification|sin\s*no|barcode|lab\s*no"
    r"|mobile|phone|address|date\s*of\s*birth|dob)\b",
    re.IGNORECASE,
)
_DEPARTMENT_RE = re.compile(r"^\s*department\s+of\b", re.IGNORECASE)
_END_RE = re.compile(r"end\s+of\s+(?:the\s+)?report", re.IGNORECASE)
_SIGNATURE_RE = re.compile(
    r"^\s*(?:dr\.?\s*[a-z]|mbbs|md\b|dnb|dmrd|frcr|\d{3,}\s*$|radiology\s*$|cardiology\s*$)", re.IGNORECASE
)
_NOTE_RE = re.compile(r"^\s*note\s*[:\-]*\s*(.*)$", re.IGNORECASE)
_IMPRESSION_RE = re.compile(r"^\s*(impression|conclusion|opinion)\s*[:\-]*\s*(.*)$", re.IGNORECASE)


def extract_narrative(pages: List[PageContent]) -> Optional[dict]:
    """Findings and impression of a narrative report, or None for lab reports."""
    lines = _content_lines(pages)
    kinds = detect_sections("\n".join(lines))
    if not kinds or not lines:
        return None

    # A real narrative report has a conclusion section.  Without one this is
    # something else (a service checklist that merely names "X-Ray", "ECG").
    if not any(_IMPRESSION_RE.match(ln) for ln in lines):
        return None

    title = next((ln for ln in lines if _is_title(ln)), None)
    findings: List[str] = []
    impression: List[str] = []
    notes: List[str] = []
    target = findings
    for ln in lines:
        if ln == title:
            continue
        note = _NOTE_RE.match(ln)
        if note:
            notes.append(note.group(1).strip() or ln)
            continue
        m = _IMPRESSION_RE.match(ln)
        if m:
            target = impression
            if m.group(2).strip():
                impression.append(m.group(2).strip())
            continue
        target.append(ln)

    result = {"type": kinds, "title": title, "findings": findings, "impression": impression}
    if notes:
        result["notes"] = notes
    return result


def _content_lines(pages: List[PageContent]) -> List[str]:
    out: List[str] = []
    for page in pages:
        for raw in page.lines:
            line = raw.strip()
            if _END_RE.search(line):
                break  # what follows is the signature block
            if not line or _IDENTIFIER_RE.search(line) or _DEPARTMENT_RE.match(line) or _SIGNATURE_RE.match(line):
                continue
            if line not in out:  # headers repeat on every page
                out.append(line)
    return out


def _is_title(line: str) -> bool:
    letters = [c for c in line if c.isalpha()]
    return len(letters) >= 3 and all(c.isupper() for c in letters) and not _IMPRESSION_RE.match(line)
