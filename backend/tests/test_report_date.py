"""Report date detection: labelled dates only, day-first, never a date of birth."""

from datetime import date

import pytest

from app.models.extraction import PageContent
from app.services.report_date import detect_report_date, is_plausible

TODAY = date(2026, 11, 27)


def detect(*lines: str, today=TODAY):
    return detect_report_date([PageContent(1, list(lines), "\n".join(lines))], today=today)


@pytest.mark.parametrize("line, expected, source", [
    ("Age/Gender : 23 Y 1 M 24 D/M Received : 18/Jul/2026 12:18PM", date(2026, 7, 18), "received"),
    ("Sample Collected: 12/03/2025 08:30", date(2025, 3, 12), "collected"),       # day-first
    ("Collected on 03-Jul-2026", date(2026, 7, 3), "collected"),
    ("Printed On : Jul 18, 2026, 1:10 PM", date(2026, 7, 18), "printed"),
    ("Reported on 2026-07-19", date(2026, 7, 19), "reported"),
    ("Date: 25.12.2025", date(2025, 12, 25), "dated"),
    ("Registered : 5th August 2025", date(2025, 8, 5), "registered"),
    ("Collection Date : 07/18/2026", date(2026, 7, 18), "collected"),             # 18 can't be a month
])
def test_formats(line, expected, source):
    found = detect(line)
    assert (found.value, found.source) == (expected, source)


def test_sample_date_beats_print_date_regardless_of_order():
    found = detect("Printed On : 20/Jul/2026", "Collected : 18/Jul/2026")
    assert (found.value, found.source) == (date(2026, 7, 18), "collected")


@pytest.mark.parametrize("line", ["Date of Birth : 12/03/1990", "DOB: 01/01/2000", "Birth date : 12/03/1990", "D.O.B. Date 01/01/2000"])
def test_date_of_birth_is_never_used(line):
    assert detect(line) is None


def test_received_date_on_the_same_line_as_a_date_of_birth_is_kept():
    found = detect("Patient DOB 01/01/2000    Received : 18/Jul/2026")
    assert (found.value, found.source) == (date(2026, 7, 18), "received")


def test_unlabelled_dates_are_ignored():
    assert detect("Take 1 tablet for 15/07/2026 onwards", "Results valid until 31/12/2027") is None


@pytest.mark.parametrize("line", [
    "Collected : 31/Feb/2026",        # impossible
    "Collected : 05/Jan/1985",        # before 1990
    "Collected : 01/Jan/2030",        # in the future
])
def test_implausible_dates_rejected(line):
    assert detect(line) is None


def test_two_digit_year():
    assert detect("Collected: 03/07/26").value == date(2026, 7, 3)


def test_first_page_wins_among_equal_labels():
    pages = [PageContent(1, ["Received : 18/Jul/2026"], ""), PageContent(2, ["Received : 19/Jul/2026"], "")]
    assert detect_report_date(pages, today=TODAY).value == date(2026, 7, 18)


def test_is_plausible_allows_a_day_of_slack():
    assert is_plausible(date(2026, 11, 28), today=TODAY)
    assert not is_plausible(date(2026, 11, 29), today=TODAY)
