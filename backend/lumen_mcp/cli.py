"""
Lumen on the command line — the interface the Agensi skill uses.

    python -m lumen_mcp.cli analyze report.pdf [--explain]
    python -m lumen_mcp.cli pages report.pdf [--pages 1 2]       # page images to look at
    python -m lumen_mcp.cli text [--from-image] < transcript.txt
    python -m lumen_mcp.cli lookup HbA1c | tests [--category lipid]
    python -m lumen_mcp.cli save --path report.pdf [--date 2026-07-18] [--label ...]
    python -m lumen_mcp.cli reports | history TSH | overview | delete --id 3 | delete --all

Every command prints one compact JSON object on stdout.  Failures print
{"error": "..."} and exit with status 1.  Nothing needs the ``mcp`` package.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, List, Optional

from lumen_mcp import images, service
from lumen_mcp.service import ServiceError


def main(argv: Optional[List[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = args.run(args)
    except ServiceError as exc:
        _print({"error": str(exc)})
        return 1
    _print(result)
    return 0


# ---- commands --------------------------------------------------------------

def _analyze(a) -> dict[str, Any]:
    return service.analyze_file(a.path, a.explain)


def _text(a) -> dict[str, Any]:
    return service.analyze_text(_read_text(a), a.explain, a.from_image)


def _pages(a) -> dict[str, Any]:
    path = service.validated_file(a.path)
    total = service.guarded(images.page_count, path)
    chosen = service.guarded(images.choose_pages, total, a.pages)
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="lumen-pages-"))
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for number in chosen:
        target = out / f"page-{number}.jpg"
        target.write_bytes(service.guarded(images.render_page, path, number))
        target.chmod(0o600)
        files.append(str(target))
    return {
        "images": files,
        "total_pages": total,
        "instructions": images.INSTRUCTIONS.format(
            name=path.name, shown=", ".join(map(str, chosen)), total=total,
            more=" Run again with --pages to see the rest." if len(chosen) < total else "",
        ).replace("analyze_report_text with from_image=true", "`text --from-image`")
         + " Delete the image files when you are done.",
    }


def _save(a) -> dict[str, Any]:
    text = _read_text(a) if a.stdin else None
    return service.save_report(a.path, text, a.date, a.label, a.from_image)


def _delete(a) -> dict[str, Any]:
    return service.delete_report(a.id, a.all)


# ---- plumbing --------------------------------------------------------------

def _read_text(a) -> str:
    return sys.stdin.read()


def _print(data: dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lumen", description="Read medical lab reports locally.")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name, run, help):
        sp = sub.add_parser(name, help=help)
        sp.set_defaults(run=run)
        return sp

    sp = add("analyze", _analyze, "analyse a PDF/JPG/PNG report")
    sp.add_argument("path")
    sp.add_argument("--explain", action="store_true", help="include meaning, causes and doctor questions")

    sp = add("text", _text, "analyse report text read from stdin")
    sp.add_argument("--explain", action="store_true")
    sp.add_argument("--from-image", action="store_true", help="the text was transcribed from page images")

    sp = add("pages", _pages, "write report pages as JPEGs so you can look at them")
    sp.add_argument("path")
    sp.add_argument("--pages", type=int, nargs="+", help="1-based page numbers (default: first four)")
    sp.add_argument("--out", help="directory for the images (default: a new temporary one)")

    sp = add("lookup", lambda a: service.lookup(a.name), "reference data for one test")
    sp.add_argument("name")

    sp = add("tests", lambda a: service.list_tests(a.category), "the tests Lumen recognises")
    sp.add_argument("--category")

    sp = add("save", _save, "save a report's values to local history (ask the user first)")
    sp.add_argument("--path")
    sp.add_argument("--stdin", action="store_true", help="read report text from stdin instead of --path")
    sp.add_argument("--date", help="YYYY-MM-DD, when the report doesn't print one")
    sp.add_argument("--label")
    sp.add_argument("--from-image", action="store_true")

    add("reports", lambda a: service.list_reports(), "list saved reports")
    sp = add("history", lambda a: service.test_history(a.test), "one test across saved reports, with its trend")
    sp.add_argument("test")
    add("overview", lambda a: service.overview(), "what changed since the previous saved report")

    sp = add("delete", _delete, "delete one saved report or all of them")
    sp.add_argument("--id", type=int)
    sp.add_argument("--all", action="store_true")
    return p


if __name__ == "__main__":
    sys.exit(main())
