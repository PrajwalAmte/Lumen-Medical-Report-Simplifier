"""
Lumen as an MCP server.

Exposes Lumen's deterministic pipeline — OCR, parsing, unit normalization,
validation and reconciliation — as tools for any MCP host (Claude Code,
Claude Desktop, Cursor, …).  The host's own model writes the explanation;
Lumen supplies facts it can trust:

    analyze_report_file   read a local PDF/JPG/PNG lab report
    analyze_report_text   analyse report text the user pasted
    lookup_test           reference data for one test ("HbA1c", "TLC", …)
    list_supported_tests  the tests Lumen recognises, by category

Privacy: everything runs on this machine.  Lumen makes no LLM call, and the
cloud vision tier is off unless LUMEN_MCP_ALLOW_VISION=true is set.
"""

from __future__ import annotations

import contextlib
import difflib
import logging
import os
import sys
from pathlib import Path
from typing import Any, Callable, Optional

# Settings are read when app.* is imported, so configure first.  Explicit
# environment variables still win (setdefault).
os.environ.setdefault("STORAGE_TYPE", "local")    # no S3 needed for local files
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("LOG_LEVEL", "WARNING")
# The cloud vision tier would send report images to an external API.
ALLOW_VISION = os.environ.get("LUMEN_MCP_ALLOW_VISION", "").lower() == "true"
os.environ["VISION_ENABLED"] = "true" if ALLOW_VISION else "false"

import anyio  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402
from mcp.server.fastmcp.exceptions import ToolError  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from app.core import errors  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.models.extraction import PageContent  # noqa: E402
from app.services.catalog import SYNONYMS, TEST_CATALOG  # noqa: E402
from app.services.facts import extract_facts  # noqa: E402
from app.services.ocr import extract_pages  # noqa: E402
from app.services.ontology import catalog_range  # noqa: E402
from app.services.parser.aliases import find_test_names  # noqa: E402
from app.services.reconciler import reconcile  # noqa: E402

# Also enforce it on the settings object, in case app.* was imported first.
settings.VISION_ENABLED = ALLOW_VISION

# stdout carries the MCP protocol; every log line must go to stderr.
logging.basicConfig(stream=sys.stderr, level=os.environ["LOG_LEVEL"])

MAX_TEXT_CHARS = 200_000

GUIDANCE = (
    "Present these results to the patient in plain language. Rules: "
    "(1) use the values, units, ranges and high/low directions exactly as given here — never recompute or round them; "
    "(2) never diagnose — explain what a value may suggest and that their doctor will interpret it with their history; "
    "(3) mention every item in `warnings` and every `review_note`, and tell the patient to check those values on the original report; "
    "(4) when `range_source` is 'catalog', say it is a typical adult range because the lab's own range wasn't readable; "
    "(5) if anything looks urgent, advise contacting a doctor promptly."
)

mcp = FastMCP(
    name="lumen",
    instructions=(
        "Lumen reads medical lab reports and prescriptions and returns validated, structured values. "
        "Call analyze_report_file for a PDF/photo on disk or analyze_report_text for pasted text, then explain "
        "the result to the user following the `guidance` field. Use lookup_test for questions about a single test."
    ),
)

_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


# ---------------------------------------------------------------------------
#  Tools
# ---------------------------------------------------------------------------

@mcp.tool(annotations=_READ_ONLY)
async def analyze_report_file(path: str) -> dict[str, Any]:
    """Analyse a lab report or prescription saved on this computer.

    Accepts PDF, JPG or PNG.  Returns every test found with its value, unit,
    reference range, high/low status and severity, plus medicines, warnings
    about values to double-check, and guidance for explaining the results.
    Runs locally; nothing is uploaded.
    """
    file_path = _validated_file(path)
    pages = await _in_thread(extract_pages, str(file_path))
    return await _in_thread(_analyse, pages, file_path.name)


@mcp.tool(annotations=_READ_ONLY)
async def analyze_report_text(text: str) -> dict[str, Any]:
    """Analyse the text of a lab report or prescription (e.g. pasted by the user).

    Keep one result per line where possible, as printed on the report:
    "Haemoglobin 10.8 g/dL 12.0 - 15.5".  Returns the same structure as
    analyze_report_file.
    """
    if not text or not text.strip():
        raise ToolError("No report text was provided.")
    if len(text) > MAX_TEXT_CHARS:
        raise ToolError(f"The text is too long ({len(text):,} characters; limit {MAX_TEXT_CHARS:,}).")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    page = PageContent(page_num=1, lines=lines, raw_text=text)
    return await _in_thread(_analyse, [page], "pasted text")


@mcp.tool(annotations=_READ_ONLY)
def lookup_test(name: str) -> dict[str, Any]:
    """Reference information for one lab test: what it measures, its unit,
    typical ranges (overall, male, female) and common causes of abnormal values.
    Accepts common names and abbreviations ("HbA1c", "TLC", "SGPT", "Haemoglobin")."""
    test_id = _resolve_test(name)
    if test_id is None:
        suggestions = difflib.get_close_matches(
            name.lower(), [m.get("display_name", k).lower() for k, m in TEST_CATALOG.items()], n=5, cutoff=0.5
        )
        hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        raise ToolError(f"Lumen doesn't recognise the test {name!r}.{hint}")

    meta = TEST_CATALOG[test_id]
    ranges = {
        label: _range_text(*catalog_range(test_id, sex), meta.get("unit", ""))
        for label, sex in (("typical", None), ("male", "male"), ("female", "female"))
    }
    return _compact({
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


@mcp.tool(annotations=_READ_ONLY)
def list_supported_tests(category: Optional[str] = None) -> dict[str, Any]:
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
    return {
        "categories": {k: sorted(v) for k, v in sorted(groups.items())},
        "total": sum(len(v) for v in groups.values()),
    }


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


def _analyse(pages: list[PageContent], source: str) -> dict[str, Any]:
    if not any(p.raw_text.strip() for p in pages):
        raise errors.UserFacingError(errors.NO_TEXT_FOUND)
    extraction, payload = extract_facts(pages)
    # No LLM text: the reconciler fills explanations from the catalog and the
    # host's model does the writing.
    result = reconcile({}, payload)
    warnings = list(result["extraction_warnings"])
    if not payload["tests"] and not result["medicines"]:
        warnings.append(result["overall_summary"])

    return {
        "source": source,
        "read_from": extraction.extraction_tier,
        "pages": len(pages),
        "patient_sex": extraction.patient_sex,
        "summary": {
            "tests_found": len(payload["tests"]),
            "outside_range": len(result["abnormal_values"]),
            "medicines_found": len(result["medicines"]),
            "values_rejected_as_unrealistic": len(payload["extraction_artifacts"]),
        },
        "abnormal_values": [_compact(e) for e in result["abnormal_values"]],
        "normal_values": [_compact(e) for e in result["normal_values"]],
        "medicines": [_compact(m) for m in result["medicines"]],
        "warnings": warnings,
        "guidance": GUIDANCE,
    }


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


def _compact(d: dict[str, Any]) -> dict[str, Any]:
    """Drop empty fields so the host model sees only what's known."""
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
