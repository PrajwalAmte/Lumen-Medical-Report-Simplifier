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
import json
import logging
import os
import sys
from typing import Any, Callable, List, Optional

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations

from lumen_mcp import images, service
from lumen_mcp.service import ServiceError

# stdout carries the MCP protocol; every log line must go to stderr.
logging.basicConfig(stream=sys.stderr, level=os.environ["LOG_LEVEL"])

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
    return _reply(await _run(service.analyze_file, path, include_explanations))


@mcp.tool(annotations=_READ_ONLY)
async def analyze_report_text(text: str, include_explanations: bool = False, from_image: bool = False) -> CallToolResult:
    """Analyse the text of a lab report or prescription (e.g. pasted by the user).

    Keep one result per line as printed: "Haemoglobin 10.8 g/dL 12.0 - 15.5".
    Set from_image=true when you transcribed the text from page images
    (view_report_images): values are then marked as read from an image and
    the user is asked to verify them.  Returns the same as analyze_report_file.
    Nothing is saved.
    """
    return _reply(await _run(service.analyze_text, text, include_explanations, from_image))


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
    file_path = await _run(service.validated_file, path)
    total = await _run(images.page_count, file_path)
    chosen = await _run(images.choose_pages, total, pages)
    content: list[Any] = [TextContent(type="text", text=images.INSTRUCTIONS.format(
        name=file_path.name, shown=", ".join(map(str, chosen)), total=total,
        more=" Call again with pages=[...] to see the rest." if len(chosen) < total else ""))]
    for number in chosen:
        data = await _run(images.render_page, file_path, number)
        content.append(TextContent(type="text", text=f"Page {number}:"))
        content.append(ImageContent(type="image", data=images.to_base64(data), mimeType="image/jpeg"))
    return CallToolResult(content=content)


@mcp.tool(annotations=_READ_ONLY)
async def lookup_test(name: str) -> CallToolResult:
    """Reference information for one lab test: what it measures, its unit,
    typical ranges (overall, male, female) and common causes of abnormal values.
    Accepts common names and abbreviations ("HbA1c", "TLC", "SGPT", "Haemoglobin")."""
    return _reply(await _run(service.lookup, name))


@mcp.tool(annotations=_READ_ONLY)
async def list_supported_tests(category: Optional[str] = None) -> CallToolResult:
    """The lab tests Lumen recognises, grouped by category (e.g. cbc, lipid,
    thyroid, diabetes, kft, lft).  Pass a category to list just that group."""
    return _reply(await _run(service.list_tests, category))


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
    return _reply(await _run(service.save_report, path, text, report_date, label, from_image))


@mcp.tool(annotations=_READ_ONLY)
async def list_saved_reports() -> CallToolResult:
    """The reports saved in history (newest first), and where they are stored."""
    return _reply(await _run(service.list_reports))


@mcp.tool(annotations=_READ_ONLY)
async def get_test_history(test: str) -> CallToolResult:
    """One test across all saved reports: every value with its date, range and status, plus the trend
    (rising, falling or stable, change, lowest/highest, how often it was outside range).
    Accepts common names and abbreviations ("HbA1c", "TLC", "Haemoglobin")."""
    return _reply(await _run(service.test_history, test))


@mcp.tool(annotations=_READ_ONLY)
async def history_overview() -> CallToolResult:
    """What changed between the latest saved report and the one before it, across all tests:
    biggest changes, tests newly outside range, back in range, or outside range in every report."""
    return _reply(await _run(service.overview))


@mcp.tool(annotations=_DELETES_LOCALLY)
async def delete_saved_report(report_id: Optional[int] = None, delete_all: bool = False) -> CallToolResult:
    """Remove one saved report (by id from list_saved_reports), or everything with delete_all=true.
    This cannot be undone."""
    return _reply(await _run(service.delete_report, report_id, delete_all))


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


async def _run(fn: Callable[..., Any], *args: Any) -> Any:
    """Run blocking OCR/parsing off the event loop; turn user-facing errors into tool errors."""
    def run() -> Any:
        # OCR libraries may print; stdout belongs to the MCP protocol.
        with contextlib.redirect_stdout(sys.stderr):
            return service.guarded(fn, *args)
    try:
        return await anyio.to_thread.run_sync(run)
    except ServiceError as exc:
        raise ToolError(str(exc)) from exc


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
