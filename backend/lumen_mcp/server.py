"""
Lumen as an MCP server.

Exposes Lumen's deterministic pipeline — OCR, parsing, unit normalization,
validation and reconciliation — as tools for any MCP host (Claude Code,
Claude Desktop, Cursor, …).  The host's own model writes the explanation;
Lumen supplies facts it can trust.

Reading reports (read-only):
    analyze_report_file    a local PDF/JPG/PNG lab report or prescription
    analyze_report_text    report text the user pasted, or transcribed from an image
    view_report_images     the pages as images, for handwriting, photos and faint scans
    lookup_test            reference data for one test ("HbA1c", "TLC", …)
    list_supported_tests   the tests Lumen recognises, by category

History, for trends over time (opt-in, stored only on this computer):
    save_report_to_history   keep a report's values and date
    list_saved_reports       what is saved, and where
    get_test_history         one test across all saved reports, with its trend
    history_overview         what changed since the previous report
    delete_saved_report      remove one report, or everything

Privacy: everything runs on this machine.  Lumen makes no LLM call.  Images are
shown to the host model (which the user is already talking to) rather than sent
to a separate cloud vision API, which stays off unless LUMEN_MCP_ALLOW_VISION=true.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import logging
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any, Callable, List, Optional

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations

from app.core import errors
from app.core.config import settings
from app.models.extraction import PageContent
from app.services.catalog import SYNONYMS, TEST_CATALOG
from app.services.ocr import extract_pages
from app.services.ontology import catalog_range
from app.services.parser.aliases import find_test_names
from app.services.report_date import detect_report_date, is_plausible
from lumen_mcp import images, trends
from lumen_mcp.analysis import Analysis, analyse_pages, compact, render
from lumen_mcp.history import HistoryStore, StoredResult

# stdout carries the MCP protocol; every log line must go to stderr.
logging.basicConfig(stream=sys.stderr, level=os.environ["LOG_LEVEL"])

MAX_TEXT_CHARS = 200_000
MAX_LABEL_CHARS = 80

mcp = FastMCP(
    name="lumen",
    instructions=(
        "Lumen reads medical lab reports and prescriptions and returns validated, structured values. "
        "Call analyze_report_file for a PDF/photo on disk or analyze_report_text for pasted text, then explain "
        "the result to the user following the `guidance` field. If the result says pages could not be read (handwriting, "
        "photos, faint scans), call view_report_images, read the pages yourself, and pass what you transcribe to "
        "analyze_report_text with from_image=true. Use lookup_test for a single test. "
        "History is opt-in: only when the user asks or agrees, save_report_to_history keeps a report's values on "
        "this computer so get_test_history and history_overview can show trends. Tell them what is stored and "
        "that delete_saved_report removes it."
    ),
)

_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
_SAVES_LOCALLY = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
_DELETES_LOCALLY = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)


# ---------------------------------------------------------------------------
#  Reading reports
# ---------------------------------------------------------------------------

@mcp.tool(annotations=_READ_ONLY)
async def analyze_report_file(path: str, include_explanations: bool = False) -> CallToolResult:
    """Analyse a lab report or prescription saved on this computer (PDF, JPG or PNG).

    Returns each test with value, unit, reference range and high/low status,
    plus medicines, warnings, and how to present the results.  Imaging and ECG
    reports return their findings and impression.  Set include_explanations to
    add meaning, causes and doctor questions for the abnormal values.
    Runs locally; nothing is uploaded or saved.
    """
    file_path = _validated_file(path)
    pages = await _in_thread(extract_pages, str(file_path))
    analysis = await _in_thread(analyse_pages, pages)
    reply = render(analysis, file_path.name, include_explanations)
    _hint_unread_pages(reply, analysis)
    return _reply(reply)


@mcp.tool(annotations=_READ_ONLY)
async def analyze_report_text(text: str, include_explanations: bool = False, from_image: bool = False) -> CallToolResult:
    """Analyse the text of a lab report or prescription (e.g. pasted by the user).

    Keep one result per line as printed: "Haemoglobin 10.8 g/dL 12.0 - 15.5".
    Set from_image=true when you transcribed the text from page images
    (view_report_images): values are then marked as read from an image and
    the user is asked to verify them.  Returns the same as analyze_report_file.
    Nothing is saved.
    """
    analysis = await _in_thread(analyse_pages, _text_pages(text, from_image))
    return _reply(render(analysis, "transcribed from image" if from_image else "pasted text", include_explanations))


@mcp.tool(annotations=_READ_ONLY)
async def view_report_images(path: str, pages: Optional[List[int]] = None) -> CallToolResult:
    """Show the pages of a report (PDF, JPG or PNG) as images so you can read them yourself.

    Use this when analyze_report_file says pages could not be read: handwritten notes or
    values, photos, stamps, faint scans. Read the image, then call analyze_report_text with
    from_image=true, one result per line exactly as written ("Haemoglobin 10.8 g/dL 12.0 - 15.5").
    Never guess an unclear digit: leave that line out and tell the user. Handwritten items Lumen
    has no test for (blood pressure, weight, prescriptions) you can explain directly.
    At most 4 pages per call; pass `pages` (1-based) for others. The images stay in this conversation.
    """
    file_path = _validated_file(path)
    total = await _in_thread(images.page_count, file_path)
    chosen = await _in_thread(images.choose_pages, total, pages)
    content: list[Any] = [TextContent(type="text", text=_IMAGE_INSTRUCTIONS.format(
        name=file_path.name, shown=", ".join(map(str, chosen)), total=total,
        more=f" Call again with pages=[...] to see the rest." if len(chosen) < total else ""))]
    for number in chosen:
        data = await _in_thread(images.render_page, file_path, number)
        content.append(TextContent(type="text", text=f"Page {number}:"))
        content.append(ImageContent(type="image", data=images.to_base64(data), mimeType="image/jpeg"))
    return CallToolResult(content=content)


@mcp.tool(annotations=_READ_ONLY)
def lookup_test(name: str) -> CallToolResult:
    """Reference information for one lab test: what it measures, its unit,
    typical ranges (overall, male, female) and common causes of abnormal values.
    Accepts common names and abbreviations ("HbA1c", "TLC", "SGPT", "Haemoglobin")."""
    test_id = _require_test(name)
    meta = TEST_CATALOG[test_id]
    ranges = {
        label: _range_text(*catalog_range(test_id, sex), meta.get("unit", ""))
        for label, sex in (("typical", None), ("male", "male"), ("female", "female"))
    }
    return _reply(compact({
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
    }))


@mcp.tool(annotations=_READ_ONLY)
def list_supported_tests(category: Optional[str] = None) -> CallToolResult:
    """The lab tests Lumen recognises, grouped by category (e.g. cbc, lipid,
    thyroid, diabetes, kft, lft).  Pass a category to list just that group."""
    groups: dict[str, list[str]] = {}
    for test_id, meta in TEST_CATALOG.items():
        groups.setdefault(meta.get("category") or "other", []).append(meta.get("display_name", test_id))
    if category:
        key = category.strip().lower()
        if key not in groups:
            raise ToolError(f"Unknown category {category!r}. Categories: {', '.join(sorted(groups))}.")
        groups = {key: groups[key]}
    return _reply({
        "categories": {k: sorted(v) for k, v in sorted(groups.items())},
        "total": sum(len(v) for v in groups.values()),
    })


# ---------------------------------------------------------------------------
#  History
# ---------------------------------------------------------------------------

@mcp.tool(annotations=_SAVES_LOCALLY)
async def save_report_to_history(
    path: Optional[str] = None,
    text: Optional[str] = None,
    report_date: Optional[str] = None,
    label: Optional[str] = None,
    from_image: bool = False,
) -> CallToolResult:
    """Save a lab report's values to a private history on this computer, so trends can be tracked.

    Give either `path` (PDF/JPG/PNG) or `text`.  Ask the user first: this stores test values and the
    report date (never the name, file path or report text) under ~/.lumen.  The date is read from the
    report; if none is printed, pass report_date as YYYY-MM-DD.  `label` is an optional note
    ("annual checkup").  Saving the same report again changes nothing.  Values that failed validation
    are not saved.  Set from_image=true with `text` you transcribed from page images.
    """
    explicit = _parse_report_date(report_date)
    pages = await _pages_from(path, text, from_image)
    analysis = await _in_thread(analyse_pages, pages)
    return _reply(await _in_thread(_save, analysis, explicit, label))


@mcp.tool(annotations=_READ_ONLY)
def list_saved_reports() -> CallToolResult:
    """The reports saved in history (newest first), and where they are stored."""
    store = HistoryStore()
    reports = store.reports()
    if not reports:
        return _reply({"total": 0, "message": "Nothing is saved yet. Use save_report_to_history after the user agrees."})
    return _reply({
        "total": len(reports),
        "reports": [
            compact({"id": r.id, "date": r.report_date.isoformat(), "label": r.label, "tests": r.tests, "read_from": r.read_from})
            for r in reports
        ],
        "stored_at": str(store.path),
    })


@mcp.tool(annotations=_READ_ONLY)
def get_test_history(test: str) -> CallToolResult:
    """One test across all saved reports: every value with its date, range and status, plus the trend
    (rising, falling or stable, change, lowest/highest, how often it was outside range).
    Accepts common names and abbreviations ("HbA1c", "TLC", "Haemoglobin")."""
    test_id = _require_test(test)
    name = _display_name(test_id)
    points = HistoryStore().series(test_id)
    if not points:
        return _reply({"test": name, "reports": 0, "message": f"No saved results for {name} yet."})
    return _reply(compact({
        "test": name,
        "unit": points[-1].unit or TEST_CATALOG[test_id].get("unit"),
        **trends.trend_summary(points),
        "results": trends.describe_points(points),
        "notes": trends.caveats(points),
    }))


@mcp.tool(annotations=_READ_ONLY)
def history_overview() -> CallToolResult:
    """What changed between the latest saved report and the one before it, across all tests:
    biggest changes, tests newly outside range, back in range, or outside range in every report."""
    store = HistoryStore()
    reports = store.reports()
    if len(reports) < 2:
        return _reply({"reports": len(reports), "message": "Save at least two reports to compare them."})
    ordered = sorted(reports, key=lambda r: (r.report_date, r.id))
    return _reply({
        "reports": len(reports),
        "from": ordered[0].report_date.isoformat(),
        "to": ordered[-1].report_date.isoformat(),
        **trends.compare_latest(store.all_series(), _display_name),
    })


@mcp.tool(annotations=_DELETES_LOCALLY)
def delete_saved_report(report_id: Optional[int] = None, delete_all: bool = False) -> CallToolResult:
    """Remove one saved report (by id from list_saved_reports), or everything with delete_all=true.
    This cannot be undone."""
    if delete_all == (report_id is not None):
        raise ToolError("Give either report_id or delete_all=true, not both and not neither.")
    store = HistoryStore()
    if delete_all:
        deleted = store.delete_all()
    elif store.delete(report_id):
        deleted = 1
    else:
        raise ToolError(f"No saved report with id {report_id}.")
    return _reply({"deleted": deleted, "remaining": len(store.reports())})


@mcp.prompt()
def explain_report(path: str) -> str:
    """Explain a lab report on this computer in plain language."""
    return (
        f"Use the lumen analyze_report_file tool on {path!r}. Then explain the results to me in plain, "
        "friendly language, starting with anything outside the normal range. Follow the tool's `guidance` "
        "exactly, list what I should double-check on the original report, and end with questions I could "
        "ask my doctor."
    )


# ---------------------------------------------------------------------------
#  Helpers
# ---------------------------------------------------------------------------

def _reply(data: dict[str, Any]) -> CallToolResult:
    """Compact JSON text plus the same data as structured content.

    FastMCP's own text rendering is indented JSON, which costs the host model
    extra tokens on every call.
    """
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return CallToolResult(content=[TextContent(type="text", text=text)], structuredContent=data)


async def _in_thread(fn: Callable[..., Any], *args: Any) -> Any:
    """Run blocking OCR/parsing off the event loop; turn patient-facing errors into tool errors."""
    def run() -> Any:
        # OCR libraries may print; stdout belongs to the MCP protocol.
        with contextlib.redirect_stdout(sys.stderr):
            return fn(*args)
    try:
        return await anyio.to_thread.run_sync(run)
    except errors.UserFacingError as exc:
        raise ToolError(str(exc)) from exc


def _validated_file(path: str) -> Path:
    file_path = Path(path).expanduser().resolve()
    if not file_path.is_file():
        raise ToolError(f"No file found at {file_path}.")
    if file_path.suffix.lower() not in settings.ALLOWED_EXTENSIONS:
        raise ToolError(f"Unsupported file type {file_path.suffix!r}. Use one of: {', '.join(settings.ALLOWED_EXTENSIONS)}.")
    size_mb = file_path.stat().st_size / (1024 * 1024)
    if size_mb > settings.MAX_FILE_SIZE_MB:
        raise ToolError(f"The file is {size_mb:.1f} MB; the limit is {settings.MAX_FILE_SIZE_MB} MB.")
    return file_path


_IMAGE_INSTRUCTIONS = (
    "{name}: showing page(s) {shown} of {total}.{more} Transcribe every lab result and medicine you can read, one per "
    "line exactly as written (name, value, unit, printed range), then call analyze_report_text with from_image=true. "
    "If a digit or word is unclear, leave that line out and say so; a wrong number is worse than a missing one. "
    "Handwriting is easily misread, so tell the user to confirm anything handwritten."
)


def _hint_unread_pages(reply: dict[str, Any], analysis: Analysis) -> None:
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
            "Call view_report_images to read them yourself, then analyze_report_text with from_image=true."
        )


def _text_pages(text: str, from_image: bool = False) -> List[PageContent]:
    if not text or not text.strip():
        raise ToolError("No report text was provided.")
    if len(text) > MAX_TEXT_CHARS:
        raise ToolError(f"The text is too long ({len(text):,} characters; limit {MAX_TEXT_CHARS:,}).")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return [PageContent(page_num=1, lines=lines, raw_text=text, extraction_tier="vlm" if from_image else "digital_text")]


async def _pages_from(path: Optional[str], text: Optional[str], from_image: bool = False) -> List[PageContent]:
    if bool(path) == bool(text and text.strip()):
        raise ToolError("Give exactly one of `path` or `text`.")
    if path:
        return await _in_thread(extract_pages, str(_validated_file(path)))
    return _text_pages(text or "", from_image)


def _parse_report_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        day = date.fromisoformat(value.strip())
    except ValueError:
        raise ToolError("report_date must look like 2026-07-18 (YYYY-MM-DD).") from None
    if not is_plausible(day):
        raise ToolError("report_date must be between 1990 and today.")
    return day


def _save(analysis: Analysis, explicit_date: Optional[date], label: Optional[str]) -> dict[str, Any]:
    tests = analysis.payload["tests"]
    if not tests:
        raise ToolError("This report has no lab values to save.")

    if explicit_date:
        day, date_source = explicit_date, "provided by you"
    else:
        found = detect_report_date(analysis.pages)
        if not found:
            raise ToolError(
                "The report date isn't printed on this report. Ask the user for it, then call again "
                "with report_date='YYYY-MM-DD'."
            )
        day, date_source = found.value, f"read from the report ({found.source})"

    keep = [t for t in tests if t["validator_status"] == "passed"]
    skipped = [_display_name(t["id"]) for t in tests if t["validator_status"] != "passed"]
    if not keep:
        raise ToolError("None of the values were reliable enough to save; compare them with the original report.")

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


def _display_name(test_id: str) -> str:
    return TEST_CATALOG.get(test_id, {}).get("display_name", test_id)


def _resolve_test(name: str) -> Optional[str]:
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


def _require_test(name: str) -> str:
    test_id = _resolve_test(name)
    if test_id is None:
        suggestions = difflib.get_close_matches(
            name.lower(), [m.get("display_name", k).lower() for k, m in TEST_CATALOG.items()], n=5, cutoff=0.5
        )
        hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        raise ToolError(f"Lumen doesn't recognise the test {name!r}.{hint}")
    return test_id


def _range_text(lo: Optional[float], hi: Optional[float], unit: str) -> Optional[str]:
    def fmt(x: float) -> str:
        return str(int(x)) if float(x).is_integer() else str(x)
    if lo is not None and hi is not None:
        return f"{fmt(lo)} – {fmt(hi)} {unit}".strip()
    if hi is not None:
        return f"< {fmt(hi)} {unit}".strip()
    if lo is not None:
        return f"> {fmt(lo)} {unit}".strip()
    return None


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
