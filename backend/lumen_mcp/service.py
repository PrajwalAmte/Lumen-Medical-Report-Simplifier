"""
Lumen's tool operations, independent of any transport.

The MCP server (``server.py``) and the skill's command line (``cli.py``) are
thin adapters over this module, so both behave identically.  Functions return
plain dicts and raise ``ServiceError`` with a message meant for the user.
"""

from __future__ import annotations

import difflib
from datetime import date
from pathlib import Path
from typing import Any, List, Optional

from app.core import errors
from app.core.config import settings
from app.models.extraction import PageContent
from app.services.catalog import SYNONYMS, TEST_CATALOG
from app.services.ocr import extract_pages
from app.services.ontology import catalog_range
from app.services.parser.aliases import find_test_names
from app.services.report_date import detect_report_date, is_plausible
from lumen_mcp import trends
from lumen_mcp.analysis import Analysis, analyse_pages, compact, render
from lumen_mcp.history import HistoryStore, StoredResult

MAX_TEXT_CHARS = 200_000
MAX_LABEL_CHARS = 80


class ServiceError(Exception):
    """A problem the user can act on (bad path, unknown test, missing date)."""


# ---- reading reports -------------------------------------------------------

def analyze_file(path: str, include_explanations: bool = False) -> dict[str, Any]:
    file_path = validated_file(path)
    analysis = guarded(analyse_pages, guarded(extract_pages, str(file_path)))
    reply = render(analysis, file_path.name, include_explanations)
    hint_unread_pages(reply, analysis)
    return reply


def analyze_text(text: str, include_explanations: bool = False, from_image: bool = False) -> dict[str, Any]:
    analysis = guarded(analyse_pages, text_pages(text, from_image))
    return render(analysis, "transcribed from image" if from_image else "pasted text", include_explanations)


def lookup(name: str) -> dict[str, Any]:
    test_id = require_test(name)
    meta = TEST_CATALOG[test_id]
    ranges = {
        label: range_text(*catalog_range(test_id, sex), meta.get("unit", ""))
        for label, sex in (("typical", None), ("male", "male"), ("female", "female"))
    }
    return compact({
        "test_id": test_id,
        "name": meta.get("display_name", test_id),
        "category": meta.get("category"),
        "unit": meta.get("unit"),
        "typical_ranges": ranges if meta.get("ranges") else {"typical": ranges["typical"]},
        "what_it_measures": meta.get("meaning"),
        "when_normal": meta.get("normal_meaning"),
        "common_causes_of_abnormal_values": meta.get("common_causes"),
        "also_known_as": meta.get("aliases"),
        "note": "Typical adult ranges; a lab's printed range takes precedence for that lab's results.",
    })


def list_tests(category: Optional[str] = None) -> dict[str, Any]:
    groups: dict[str, list[str]] = {}
    for test_id, meta in TEST_CATALOG.items():
        groups.setdefault(meta.get("category") or "other", []).append(meta.get("display_name", test_id))
    if category:
        key = category.strip().lower()
        if key not in groups:
            raise ServiceError(f"Unknown category {category!r}. Categories: {', '.join(sorted(groups))}.")
        groups = {key: groups[key]}
    return {
        "categories": {k: sorted(v) for k, v in sorted(groups.items())},
        "total": sum(len(v) for v in groups.values()),
    }


# ---- history ---------------------------------------------------------------

def save_report(
    path: Optional[str], text: Optional[str], report_date: Optional[str], label: Optional[str], from_image: bool = False
) -> dict[str, Any]:
    explicit = parse_report_date(report_date)
    analysis = guarded(analyse_pages, pages_from(path, text, from_image))
    return _save(analysis, explicit, label)


def list_reports() -> dict[str, Any]:
    store = HistoryStore()
    reports = store.reports()
    if not reports:
        return {"total": 0, "message": "Nothing is saved yet. Save a report after the user agrees."}
    return {
        "total": len(reports),
        "reports": [
            compact({"id": r.id, "date": r.report_date.isoformat(), "label": r.label, "tests": r.tests, "read_from": r.read_from})
            for r in reports
        ],
        "stored_at": str(store.path),
    }


def test_history(test: str) -> dict[str, Any]:
    test_id = require_test(test)
    name = display_name(test_id)
    points = HistoryStore().series(test_id)
    if not points:
        return {"test": name, "reports": 0, "message": f"No saved results for {name} yet."}
    return compact({
        "test": name,
        "unit": points[-1].unit or TEST_CATALOG[test_id].get("unit"),
        **trends.trend_summary(points),
        "results": trends.describe_points(points),
        "notes": trends.caveats(points),
    })


def overview() -> dict[str, Any]:
    store = HistoryStore()
    reports = store.reports()
    if len(reports) < 2:
        return {"reports": len(reports), "message": "Save at least two reports to compare them."}
    ordered = sorted(reports, key=lambda r: (r.report_date, r.id))
    return {
        "reports": len(reports),
        "from": ordered[0].report_date.isoformat(),
        "to": ordered[-1].report_date.isoformat(),
        **trends.compare_latest(store.all_series(), display_name),
    }


def delete_report(report_id: Optional[int] = None, delete_all: bool = False) -> dict[str, Any]:
    if delete_all == (report_id is not None):
        raise ServiceError("Give either report_id or delete_all=true, not both and not neither.")
    store = HistoryStore()
    if delete_all:
        deleted = store.delete_all()
    elif store.delete(report_id):
        deleted = 1
    else:
        raise ServiceError(f"No saved report with id {report_id}.")
    return {"deleted": deleted, "remaining": len(store.reports())}


# ---- helpers ---------------------------------------------------------------

def guarded(fn, *args):
    """Run pipeline code, turning patient-facing errors into ServiceError."""
    try:
        return fn(*args)
    except errors.UserFacingError as exc:
        raise ServiceError(str(exc)) from exc


def validated_file(path: str) -> Path:
    file_path = Path(path).expanduser().resolve()
    if not file_path.is_file():
        raise ServiceError(f"No file found at {file_path}.")
    if file_path.suffix.lower() not in settings.ALLOWED_EXTENSIONS:
        raise ServiceError(f"Unsupported file type {file_path.suffix!r}. Use one of: {', '.join(settings.ALLOWED_EXTENSIONS)}.")
    size_mb = file_path.stat().st_size / (1024 * 1024)
    if size_mb > settings.MAX_FILE_SIZE_MB:
        raise ServiceError(f"The file is {size_mb:.1f} MB; the limit is {settings.MAX_FILE_SIZE_MB} MB.")
    return file_path


def text_pages(text: str, from_image: bool = False) -> List[PageContent]:
    if not text or not text.strip():
        raise ServiceError("No report text was provided.")
    if len(text) > MAX_TEXT_CHARS:
        raise ServiceError(f"The text is too long ({len(text):,} characters; limit {MAX_TEXT_CHARS:,}).")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return [PageContent(page_num=1, lines=lines, raw_text=text, extraction_tier="vlm" if from_image else "digital_text")]


def pages_from(path: Optional[str], text: Optional[str], from_image: bool = False) -> List[PageContent]:
    if bool(path) == bool(text and text.strip()):
        raise ServiceError("Give exactly one of `path` or `text`.")
    if path:
        return guarded(extract_pages, str(validated_file(path)))
    return text_pages(text or "", from_image)


def hint_unread_pages(reply: dict[str, Any], analysis: Analysis) -> None:
    """Point the host at the images when OCR got nothing from a page that is a picture."""
    contributing = {v.source_page for v in analysis.extraction.values}
    unread = [
        p.page_num for p in analysis.pages
        if p.extraction_tier != "digital_text" and p.page_num not in contributing and not p.detected_sections
    ]
    if unread and not analysis.narrative:
        reply["unread_pages"] = unread
        reply["next_step"] = (
            "OCR found no lab values on these image pages (handwriting, a photo or a faint scan). "
            "View the page images yourself, then re-run with the text you transcribed (marked as from an image)."
        )


def parse_report_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        day = date.fromisoformat(value.strip())
    except ValueError:
        raise ServiceError("report_date must look like 2026-07-18 (YYYY-MM-DD).") from None
    if not is_plausible(day):
        raise ServiceError("report_date must be between 1990 and today.")
    return day


def _save(analysis: Analysis, explicit_date: Optional[date], label: Optional[str]) -> dict[str, Any]:
    tests = analysis.payload["tests"]
    if not tests:
        raise ServiceError("This report has no lab values to save.")

    if explicit_date:
        day, date_source = explicit_date, "provided by you"
    else:
        found = detect_report_date(analysis.pages)
        if not found:
            raise ServiceError(
                "The report date isn't printed on this report. Ask the user for it, then call again "
                "with report_date='YYYY-MM-DD'."
            )
        day, date_source = found.value, f"read from the report ({found.source})"

    keep = [t for t in tests if t["validator_status"] == "passed"]
    skipped = [display_name(t["id"]) for t in tests if t["validator_status"] != "passed"]
    if not keep:
        raise ServiceError("None of the values were reliable enough to save; compare them with the original report.")

    store = HistoryStore()
    outcome = store.save(
        [
            StoredResult(
                test_id=t["id"], value=t["value"], unit=t["unit"], qualifier=t["value_qualifier"],
                ref_min=t["normal_min"], ref_max=t["normal_max"], ref_source=t["ref_source"], direction=t["direction"],
            )
            for t in keep
        ],
        day,
        analysis.extraction.extraction_tier,
        (label or "").strip()[:MAX_LABEL_CHARS] or None,
    )
    return compact({
        "status": "saved" if outcome.created else "already_saved",
        "report_id": outcome.report.id,
        "report_date": day.isoformat(),
        "date_source": date_source,
        "tests_saved": outcome.report.tests,
        "not_saved_needs_checking": skipped,
        "total_reports_saved": len(store.reports()),
        "stored_at": str(store.path),
        "privacy": "Stored on this computer only: test values and dates, no name, file path or report text. "
                   "Remove with delete_saved_report.",
    })


def display_name(test_id: str) -> str:
    return TEST_CATALOG.get(test_id, {}).get("display_name", test_id)


def resolve_test(name: str) -> Optional[str]:
    key = " ".join(name.lower().split())
    if key in TEST_CATALOG:
        return key
    for test_id, meta in TEST_CATALOG.items():
        names = [meta.get("display_name", ""), *meta.get("aliases", [])]
        if key in (n.lower() for n in names):
            return test_id
    if SYNONYMS.get(key) in TEST_CATALOG:
        return SYNONYMS[key]
    matches = find_test_names(name)  # same matcher the parser uses (handles spacing, OCR digits)
    return matches[0].test_id if len(matches) == 1 else None


def require_test(name: str) -> str:
    test_id = resolve_test(name)
    if test_id is None:
        suggestions = difflib.get_close_matches(
            name.lower(), [m.get("display_name", k).lower() for k, m in TEST_CATALOG.items()], n=5, cutoff=0.5
        )
        hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        raise ServiceError(f"Lumen doesn't recognise the test {name!r}.{hint}")
    return test_id


def range_text(lo: Optional[float], hi: Optional[float], unit: str) -> Optional[str]:
    def fmt(x: float) -> str:
        return str(int(x)) if float(x).is_integer() else str(x)
    if lo is not None and hi is not None:
        return f"{fmt(lo)} – {fmt(hi)} {unit}".strip()
    if hi is not None:
        return f"< {fmt(hi)} {unit}".strip()
    if lo is not None:
        return f"> {fmt(lo)} {unit}".strip()
    return None
