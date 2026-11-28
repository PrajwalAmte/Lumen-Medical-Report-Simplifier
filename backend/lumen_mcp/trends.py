"""
Trend maths over saved results — pure functions, no storage or MCP.

Every value in history is already in the catalog's unit (the pipeline
normalizes before saving), so points can be compared directly.  What can differ
between points is the reference range (different labs, different methods), so
each point keeps its own range and status.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence

from app.services.reconciler import fmt_number
from lumen_mcp.history import Point

STABLE_BELOW_PCT = 5.0      # smaller overall change reads as "stable"
NOTABLE_PCT = 10.0          # change worth listing in the overview
MAX_OVERVIEW_CHANGES = 15


def range_label(p: Point) -> Optional[str]:
    lo, hi = p.ref_min, p.ref_max
    if lo is not None and hi is not None:
        return f"{fmt_number(lo)} – {fmt_number(hi)}"
    if hi is not None:
        return f"< {fmt_number(hi)}"
    if lo is not None:
        return f"> {fmt_number(lo)}"
    return None


def value_label(p: Point) -> str:
    return f"{p.qualifier}{fmt_number(p.value)}"


def describe_points(points: Sequence[Point]) -> List[dict]:
    return [
        _drop_empty({
            "date": p.report_date.isoformat(),
            "value": value_label(p),
            "range": range_label(p),
            "flag": p.direction,
            "report": p.report_id,
        })
        for p in points
    ]


def percent_change(first: float, last: float) -> Optional[float]:
    return (last - first) / abs(first) * 100 if first else None


def trend_summary(points: Sequence[Point]) -> dict:
    """Headline numbers for one test across reports (oldest → newest)."""
    outside = sum(1 for p in points if p.direction)
    summary: dict = {"reports": len(points), "outside_range_in": f"{outside} of {len(points)} reports"}
    first, last = points[0], points[-1]
    summary["latest_flag"] = last.direction or "within range"
    if len(points) < 2:
        return summary

    change = last.value - first.value
    pct = percent_change(first.value, last.value)
    if pct is None or abs(pct) < STABLE_BELOW_PCT:
        summary["direction"] = "stable"
    else:
        summary["direction"] = "rising" if change > 0 else "falling"
    summary["change"] = _signed(change) + (f" ({_signed(pct, 0)}%)" if pct is not None else "")
    lowest = min(points, key=lambda p: p.value)
    highest = max(points, key=lambda p: p.value)
    summary["lowest"] = f"{fmt_number(lowest.value)} on {lowest.report_date.isoformat()}"
    summary["highest"] = f"{fmt_number(highest.value)} on {highest.report_date.isoformat()}"
    return summary


def caveats(points: Sequence[Point]) -> List[str]:
    notes: List[str] = []
    if len({(p.ref_min, p.ref_max) for p in points}) > 1:
        notes.append("Reference ranges differ between reports (different labs or methods): judge each value against its own range.")
    if any(p.qualifier for p in points):
        notes.append("Some values were printed as '<' or '>' a limit, so changes involving them are approximate.")
    return notes


def compare_latest(series: Dict[str, List[Point]], name_of: Callable[[str], str]) -> dict:
    """Latest report vs the one before it, per test, across everything saved."""
    changes: List[tuple] = []
    newly_outside: List[str] = []
    back_in_range: List[str] = []
    always_outside: List[str] = []
    single = 0

    for test_id, points in series.items():
        if len(points) < 2:
            single += 1
            continue
        prev, last = points[-2], points[-1]
        name = name_of(test_id)
        flag_changed = bool(prev.direction) != bool(last.direction)
        if last.direction and not prev.direction:
            newly_outside.append(name)
        elif prev.direction and not last.direction:
            back_in_range.append(name)
        if all(p.direction for p in points):
            always_outside.append(name)

        pct = percent_change(prev.value, last.value)
        if flag_changed or (pct is not None and abs(pct) >= NOTABLE_PCT):
            changes.append((abs(pct or 0.0), {
                "test": name,
                "previous": f"{value_label(prev)} ({prev.report_date.isoformat()})",
                "latest": f"{value_label(last)} ({last.report_date.isoformat()})",
                "change": f"{_signed(pct, 0)}%" if pct is not None else None,
                "flag": last.direction or "within range",
            }))

    changes.sort(key=lambda c: -c[0])
    return _drop_empty({
        "changes_since_previous_report": [row for _, row in changes[:MAX_OVERVIEW_CHANGES]],
        "newly_outside_range": sorted(newly_outside),
        "back_in_range": sorted(back_in_range),
        "outside_range_in_every_report": sorted(always_outside),
        "tests_with_one_result_only": single or None,
    })


def _signed(x: float, digits: Optional[int] = None) -> str:
    text = fmt_number(round(x, digits) if digits is not None else x)
    return f"+{text}" if x > 0 else text


def _drop_empty(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}
