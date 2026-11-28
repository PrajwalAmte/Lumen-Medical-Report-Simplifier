"""
Result reconciler — makes the deterministic extraction the source of truth.

The LLM is asked to *explain* the extracted tests, but nothing forces it to
copy values faithfully: it can drop a test, round or re-unit a number, file a
normal value under "abnormal", or invent an entry that was never on the report.
This module runs after the LLM and rebuilds the patient-facing lists from the
extraction itself:

  * value, unit, reference range, abnormal/normal placement and severity are
    always computed here from the extracted data;
  * the LLM only contributes the explanatory text (what_it_means, causes,
    questions, lifestyle tips) for tests it matched;
  * LLM entries that match no extracted test are dropped (hallucinations);
  * extracted tests the LLM skipped are filled in from the catalog;
  * medicines the LLM mentions that were never extracted are dropped;
  * plain-language warnings tell the patient what to double-check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from app.core.logging import get_logger
from app.services.catalog import TEST_CATALOG, MEDICINE_CATALOG

logger = get_logger("reconciler")

# Values below this confidence (AI-vision reads, validator-flagged values) get
# their own "please double-check" hint.  Ordinary OCR (0.8) is covered by the
# document-level warning instead, so every row isn't marked.
REVIEW_CONFIDENCE_THRESHOLD = 0.78

# Most severe first, for sorting abnormal values.
_SEVERITY_RANK = {"severe": 0, "moderate": 1, "mild": 2, "unknown": 3}


# ---------------------------------------------------------------------------
#  Deterministic status
# ---------------------------------------------------------------------------

def compute_status(
    value: Optional[float],
    ref_min: Optional[float],
    ref_max: Optional[float],
    report_flag: str = "",
    qualifier: str = "",
) -> Tuple[bool, Optional[str]]:
    """Return (is_abnormal, direction) where direction is "high", "low" or None.

    The lab's own printed H/L flag wins — it reflects the lab's method-specific
    range, which may differ from what was parsed.  Otherwise the value is
    compared with whichever sides of the range are known.  "< 5" / "> 90"
    values can only be judged in the direction the qualifier allows.
    """
    if report_flag == "H":
        return True, "high"
    if report_flag == "L":
        return True, "low"
    if value is None:
        return False, None

    if qualifier == "<":
        if ref_min is not None and value <= ref_min:
            return True, "low"
        return False, None
    if qualifier == ">":
        if ref_max is not None and value >= ref_max:
            return True, "high"
        return False, None

    if ref_min is not None and value < ref_min:
        return True, "low"
    if ref_max is not None and value > ref_max:
        return True, "high"
    return False, None


def compute_severity(value: Optional[float], ref_min: Optional[float], ref_max: Optional[float], direction: Optional[str]) -> str:
    """Rough severity from distance outside the range.

    Percentage deviation is not a clinical grading, so this never returns
    "critical" — that word would need lab-specific panic values we don't have.
    """
    if value is None or direction is None:
        return "unknown"
    bound = ref_min if direction == "low" else ref_max
    if bound is None or bound == 0:
        return "mild"
    deviation = abs(value - bound) / abs(bound) * 100
    if deviation > 50:
        return "severe"
    if deviation > 20:
        return "moderate"
    return "mild"


# ---------------------------------------------------------------------------
#  Formatting
# ---------------------------------------------------------------------------

def fmt_number(x: Optional[float]) -> str:
    if x is None:
        return ""
    if float(x).is_integer():
        return str(int(x))
    return f"{x:.4f}".rstrip("0").rstrip(".")  # 1.005 must not print as "1"


def format_value(t: dict) -> str:
    qual = t.get("value_qualifier") or ""
    num = fmt_number(t.get("value"))
    unit = t.get("unit") or ""
    return f"{qual}{' ' if qual else ''}{num} {unit}".strip()


def format_range(t: dict) -> str:
    lo, hi, unit = t.get("normal_min"), t.get("normal_max"), t.get("unit") or ""
    if lo is not None and hi is not None:
        text = f"{fmt_number(lo)} – {fmt_number(hi)}"
    elif hi is not None:
        text = f"< {fmt_number(hi)}"
    elif lo is not None:
        text = f"> {fmt_number(lo)}"
    else:
        return "Not available"
    return f"{text} {unit}".strip()


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _display_name(t: dict) -> str:
    meta = TEST_CATALOG.get(t.get("id") or "", {})
    return meta.get("display_name") or t.get("name") or "Unknown test"


def _name_keys(t: dict) -> set:
    meta = TEST_CATALOG.get(t.get("id") or "", {})
    keys = {_norm(t.get("id")), _norm(t.get("name")), _norm(meta.get("display_name"))}
    keys.update(_norm(a) for a in meta.get("aliases", []))
    return {k for k in keys if k}


# ---------------------------------------------------------------------------
#  Matching LLM entries to extracted tests
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _LLMEntry:
    data: dict
    listed_as_abnormal: bool


def _llm_entries(explanation: dict) -> List[_LLMEntry]:
    return [
        _LLMEntry(e, listed_as_abnormal=abnormal)
        for key, abnormal in (("abnormal_values", True), ("normal_values", False))
        for e in explanation.get(key) or []
        if isinstance(e, dict)
    ]


def _match_llm_entries(tests: List[dict], entries: List[_LLMEntry]) -> Tuple[Dict[int, _LLMEntry], List[_LLMEntry]]:
    """Map index-in-tests → LLM entry.  Returns (matches, unmatched entries)."""
    matches: Dict[int, _LLMEntry] = {}
    unmatched: List[_LLMEntry] = []
    keys = [_name_keys(t) for t in tests]

    for entry in entries:
        idx = _find_match(tests, keys, entry.data, matches)
        if idx is None:
            unmatched.append(entry)
        else:
            matches[idx] = entry
    return matches, unmatched


def _find_match(tests: List[dict], keys: List[set], entry: dict, taken: Dict[int, _LLMEntry]) -> Optional[int]:
    entry_id = entry.get("test_id")
    if entry_id:
        for i, t in enumerate(tests):
            if i not in taken and t.get("id") == entry_id:
                return i

    name = _norm(entry.get("test_name"))
    if not name:
        return None
    for i, k in enumerate(keys):
        if i not in taken and name in k:
            return i
    # Loose containment ("serumcreatinine" vs "creatinine"), longest key first.
    best, best_len = None, 0
    for i, k in enumerate(keys):
        if i in taken:
            continue
        for key in k:
            if len(key) >= 4 and (key in name or name in key) and len(key) > best_len:
                best, best_len = i, len(key)
    return best


# ---------------------------------------------------------------------------
#  Building entries
# ---------------------------------------------------------------------------

def _catalog_text(t: dict, abnormal: bool, direction: Optional[str]) -> dict:
    meta = TEST_CATALOG.get(t.get("id") or "", {})
    name = _display_name(t)
    if abnormal:
        meaning = meta.get("meaning") or f"This value is {'below' if direction == 'low' else 'above'} the reference range."
        level = "low" if direction == "low" else "high"
        questions = [
            f"What could be causing my {level} {name}?",
            f"Do I need any further tests for {name}?",
            f"Is there anything I should change in my diet or routine for my {name}?",
        ]
    else:
        meaning = meta.get("normal_meaning") or "This value is within the reference range."
        questions = []
    return {
        "what_it_means": meaning,
        "common_causes": list(meta.get("common_causes", [])) if abnormal else [],
        "what_to_ask_doctor": questions,
    }


def _review_note(t: dict) -> Optional[str]:
    notes: List[str] = []
    if t.get("validator_status") == "flagged":
        notes.append("This value looked unusual to our checks")
    elif (t.get("extraction_confidence") or 0) < REVIEW_CONFIDENCE_THRESHOLD:
        notes.append("This value was hard to read on the image")
    if not notes:
        return None
    return notes[0] + " — please compare it with your original report."


def _conversion_note(t: dict) -> Optional[str]:
    if t.get("original_value") is None:
        return None
    if not t.get("original_unit"):
        return "No unit was printed for this value, so we assumed the standard one."
    shown = f"{fmt_number(t['original_value'])} {t['original_unit']}"
    return f"Your report showed {shown}; converted to standard units for comparison."


def _severity(t: dict, direction: Optional[str]) -> str:
    """Distance from the limit grades most tests, but not calculated indices,
    ratios or narrow-scale values (urine pH, cells per field), where a large
    percentage is routine and the label would only alarm."""
    if TEST_CATALOG.get(t.get("id") or "", {}).get("grade_by_distance") is False:
        return "unknown"
    return compute_severity(t.get("value"), t.get("normal_min"), t.get("normal_max"), direction)


def _build_entry(t: dict, matched: Optional[_LLMEntry]) -> Tuple[dict, bool]:
    abnormal, direction = compute_status(
        t.get("value"), t.get("normal_min"), t.get("normal_max"),
        t.get("report_flag", ""), t.get("value_qualifier", ""),
    )
    fallback = _catalog_text(t, abnormal, direction)
    # If the LLM disagreed with the deterministic classification, its prose
    # describes the wrong situation — use the catalog wording instead.
    llm = matched.data if matched and matched.listed_as_abnormal == abnormal else {}

    def pick(key: str):
        val = llm.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list) and val:
            return [str(x) for x in val if x]
        return fallback.get(key, [] if key != "what_it_means" else "")

    entry: Dict[str, Any] = {
        "test_id": t.get("id"),
        "test_name": _display_name(t),
        "value": format_value(t),
        "normal_range": format_range(t),
        "what_it_means": pick("what_it_means"),
        "range_source": t.get("ref_source") or None,
        "source_page": t.get("source_page"),
        "extraction_confidence": t.get("extraction_confidence"),
        "review_note": _review_note(t),
        "conversion_note": _conversion_note(t),
    }
    if abnormal:
        entry.update({
            "direction": direction,
            "severity": _severity(t, direction),
            "common_causes": pick("common_causes"),
            "what_to_ask_doctor": pick("what_to_ask_doctor"),
            "health_risks": llm.get("health_risks") or [],
            "lifestyle_recommendations": llm.get("lifestyle_recommendations") or [],
            "dietary_recommendations": llm.get("dietary_recommendations") or [],
        })
    return entry, abnormal


def _reconcile_medicines(extracted: List[dict], llm_meds: List[dict]) -> List[dict]:
    out: List[dict] = []
    used: set = set()
    for m in extracted:
        names = {_norm(m.get("id")), _norm(m.get("name"))}
        meta = MEDICINE_CATALOG.get(m.get("id") or "", {})
        names.update(_norm(a) for a in meta.get("aliases", []))
        names.add(_norm(meta.get("generic_name")))
        names.discard("")
        match = None
        for i, lm in enumerate(llm_meds):
            if i in used or not isinstance(lm, dict):
                continue
            cand = {_norm(lm.get("name")), _norm(lm.get("generic_name"))} - {""}
            if any(c in names or any(n in c or c in n for n in names if len(n) >= 4) for c in cand):
                match = i
                break
        if match is not None:
            used.add(match)
            out.append(llm_meds[match])
        else:
            out.append({
                "name": meta.get("display_name") or m.get("name") or "Unknown",
                "generic_name": meta.get("generic_name"),
                "purpose": meta.get("purpose") or "Prescribed by your doctor — ask them what it is for.",
                "mechanism": meta.get("mechanism"),
                "how_to_take": meta.get("how_to_take"),
                "common_side_effects": meta.get("common_side_effects", [])[:3],
                "serious_side_effects": meta.get("serious_side_effects", [])[:3],
                "drug_interactions": meta.get("drug_interactions", [])[:3],
                "precautions": meta.get("precautions", [])[:3],
                "generic_alternative": meta.get("generic_alternative"),
                "lifestyle_tips": meta.get("lifestyle_tips", [])[:3],
            })
    dropped = len(llm_meds) - len(used)
    if dropped:
        logger.warning("Dropped %d LLM medicine(s) not present in the extracted document", dropped)
    return out


def _warnings(parsed: dict, tests: List[dict]) -> List[str]:
    warnings: List[str] = []
    for a in parsed.get("extraction_artifacts", []):
        meta = TEST_CATALOG.get(a.get("test_id") or "", {})
        name = meta.get("display_name") or a.get("test_id") or "a test"
        raw = f"{a.get('raw_value', '')} {a.get('unit') or ''}".strip()
        page = a.get("source_page")
        where = f" on page {page}" if page else ""
        warnings.append(
            f"We found \"{name}: {raw}\"{where}, but it isn't a realistic reading, "
            f"so it was left out. Please check this value on your report."
        )

    catalog_ranged = [t for t in tests if t.get("ref_source") == "catalog"]
    if catalog_ranged:
        warnings.append(
            f"For {len(catalog_ranged)} test(s) we couldn't read your lab's reference range, "
            f"so we compared against typical adult ranges. Your lab's own range may differ slightly."
        )

    tier = (parsed.get("document_summary") or {}).get("extraction_tier")
    if tier in {"tesseract", "vlm", "paddle_table"} and tests:
        warnings.append(
            "This document was read from an image, so a number may occasionally be misread. "
            "Please compare the values with your original report before acting on them."
        )
    return warnings


def _rebuild_fallback_text(out: dict, abnormal: List[dict], normal: List[dict]) -> None:
    """The AI explanation was unavailable — write summary and next steps from the facts."""
    total = len(abnormal) + len(normal)
    if abnormal:
        names = ", ".join(e["test_name"] for e in abnormal[:4])
        more = f" and {len(abnormal) - 4} more" if len(abnormal) > 4 else ""
        out["overall_summary"] = (
            f"We read {total} test result(s) from your report. {len(abnormal)} "
            f"{'is' if len(abnormal) == 1 else 'are'} outside the reference range: "
            f"{names}{more}. Please discuss these with your doctor."
        )
        out["next_steps"] = [
            "Share this report with your doctor and ask about the values outside the range",
            "Ask whether any of these tests should be repeated, and when",
        ]
    elif total:
        out["overall_summary"] = f"We read {total} test result(s) from your report and all are within the reference range."
        out["next_steps"] = ["Keep this report for your records and follow your doctor's routine check-up advice"]
    questions: List[str] = []
    for e in abnormal:
        questions.extend(e.get("what_to_ask_doctor") or [])
    out["questions_to_ask_doctor"] = list(dict.fromkeys(questions))[:8]
    out["extraction_warnings"].append(
        "Detailed AI explanations were temporarily unavailable, so standard explanations are shown. "
        "Your values and ranges are unaffected."
    )


def reconcile(explanation: dict, parsed: dict) -> dict:
    """Rebuild the patient-facing result so it agrees with the extracted data."""
    tests: List[dict] = parsed.get("tests", [])
    matches, unmatched = _match_llm_entries(tests, _llm_entries(explanation))
    if unmatched:
        logger.warning(
            "Dropped %d LLM test entries with no matching extracted value: %s",
            len(unmatched), [e.data.get("test_name") for e in unmatched][:5],
        )

    abnormal_out: List[dict] = []
    normal_out: List[dict] = []
    for i, t in enumerate(tests):
        entry, is_abnormal = _build_entry(t, matches.get(i))
        (abnormal_out if is_abnormal else normal_out).append(entry)

    abnormal_out.sort(key=lambda e: _SEVERITY_RANK.get(e.get("severity"), len(_SEVERITY_RANK)))

    out = dict(explanation)
    is_fallback = bool(out.pop("_fallback", False))
    out["abnormal_values"] = abnormal_out
    out["normal_values"] = normal_out
    out["medicines"] = _reconcile_medicines(parsed.get("medicines", []), explanation.get("medicines") or [])
    out["extraction_warnings"] = _warnings(parsed, tests)
    out["confidence_score"] = float((parsed.get("document_summary") or {}).get("avg_confidence") or 0.0)

    if is_fallback:
        _rebuild_fallback_text(out, abnormal_out, normal_out)

    urgency = out.get("urgency_level")
    if any(e.get("severity") == "severe" for e in abnormal_out) and urgency in (None, "", "routine"):
        out["urgency_level"] = "soon"

    if not tests and not out["medicines"]:
        out["overall_summary"] = (
            "We couldn't find any test results or medicines in this document. "
            "If it is a lab report or prescription, try uploading the original PDF, "
            "or a sharp, well-lit photo taken straight on with the whole page visible."
        )
        out["urgency_level"] = None

    return out
