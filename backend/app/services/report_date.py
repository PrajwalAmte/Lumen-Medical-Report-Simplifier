"""
Report date: when the specimen was collected or the report was issued.

Only dates that follow a label ("Collected on", "Received", "Reported",
"Registered", "Printed on", "Date") are used, so dates of birth, dates inside
reference notes and doses are never mistaken for the report date.  Numeric
dates are read day-first (the Indian convention) unless the numbers force
month-first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import List, Optional

from app.models.extraction import PageContent

EARLIEST_YEAR = 1990

_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}

_DATE_FORMATS = [
    ("dmy_text", re.compile(rf"(\d{{1,2}})(?:st|nd|rd|th)?[-/ .,]+({_MON})[-/ .,]+(\d{{4}}|\d{{2}})(?!\d)", re.I)),
    ("mdy_text", re.compile(rf"({_MON})[-/ .]+(\d{{1,2}})(?:st|nd|rd|th)?,?[-/ .]+(\d{{4}})(?!\d)", re.I)),
    ("iso", re.compile(r"(\d{4})-(\d{2})-(\d{2})(?!\d)")),
    ("numeric", re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?!\d)")),
]

# Most specific first: the sample date beats the print date.
_LABELS = [
    ("collected", r"(?:sample\s*|specimen\s*)?collect(?:ed|ion)(?:\s*(?:on|date|time))?"),
    ("received", r"received(?:\s*(?:on|date))?"),
    ("reported", r"report(?:ed|ing)?(?:\s*(?:on|date))?"),
    ("registered", r"regist(?:ered|ration)(?:\s*(?:on|date))?"),
    ("printed", r"printed(?:\s*on)?"),
    ("dated", r"date(?!\s*of\s*birth)"),
]
_LABEL_RES = [(i, name, re.compile(rf"(?<![a-z]){pattern}", re.I)) for i, (name, pattern) in enumerate(_LABELS)]
# A label right after "birth"/"DOB" ("Birth date: …") names a date of birth.
_BIRTH_BEFORE_RE = re.compile(r"(?:birth|\bdob|d\.o\.b\.?)\W*$", re.I)
_SKIP_BEFORE_DATE = re.compile(r"[\s:\-|.]*")


@dataclass(frozen=True)
class ReportDate:
    value: date
    source: str   # which label it followed: "collected", "received", …


def detect_report_date(pages: List[PageContent], today: Optional[date] = None) -> Optional[ReportDate]:
    """The report's date, or None when no labelled, plausible date is printed."""
    today = today or date.today()
    best: Optional[tuple] = None   # (label priority, reading order, ReportDate)
    order = 0
    for page in pages:
        for line in page.lines:
            order += 1
            for priority, name, label_re in _LABEL_RES:
                for m in label_re.finditer(line):
                    if _BIRTH_BEFORE_RE.search(line[:m.start()]):
                        continue
                    found = _date_right_after(line, m.end(), today)
                    if found and (best is None or (priority, order) < best[:2]):
                        best = (priority, order, ReportDate(found, name))
    return best[2] if best else None


def is_plausible(day: date, today: Optional[date] = None) -> bool:
    """Not before 1990 and not in the future (a day of slack for time zones)."""
    today = today or date.today()
    return EARLIEST_YEAR <= day.year and day <= today + timedelta(days=1)


def _date_right_after(line: str, start: int, today: date) -> Optional[date]:
    tail = line[start:]
    tail = tail[_SKIP_BEFORE_DATE.match(tail).end():]
    for kind, pattern in _DATE_FORMATS:
        m = pattern.match(tail)
        if not m:
            continue
        day = _build(kind, m.groups())
        if day and is_plausible(day, today):
            return day
    return None


def _build(kind: str, parts: tuple) -> Optional[date]:
    try:
        if kind == "dmy_text":
            d, mon, y = int(parts[0]), _MONTHS[parts[1][:3].lower()], _year(parts[2])
        elif kind == "mdy_text":
            mon, d, y = _MONTHS[parts[0][:3].lower()], int(parts[1]), _year(parts[2])
        elif kind == "iso":
            y, mon, d = int(parts[0]), int(parts[1]), int(parts[2])
        else:
            a, b, y = int(parts[0]), int(parts[1]), _year(parts[2])
            d, mon = (b, a) if b > 12 and a <= 12 else (a, b)   # day-first unless forced
        return date(y, mon, d)
    except (ValueError, KeyError):
        return None


def _year(text: str) -> int:
    year = int(text)
    return 2000 + year if year < 100 else year
