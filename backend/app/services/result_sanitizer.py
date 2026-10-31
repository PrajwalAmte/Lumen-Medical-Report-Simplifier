"""
Coerces a result dict (LLM output, cache entry, DB row) into a shape that
always satisfies the ResultResponse schema.

LLMs return missing keys, wrong types and invented enum values; old cache
entries may predate a schema change.  This is the single place that absorbs
that, so routes and the frontend can rely on the shape.  Returns a new dict
(unknown top-level keys such as job_id/status are passed through).
"""

from typing import Any, Dict, List, Optional

URGENCY_LEVELS = {"routine", "soon", "urgent", "emergency"}
SEVERITIES = {"mild", "moderate", "severe", "critical", "low", "high", "unknown"}
MAX_MEDICINE_LIST_ITEMS = 3

# Provenance fields set by the reconciler and shown in the UI.
_PROVENANCE_KEYS = ("test_id", "range_source", "review_note", "conversion_note")


def _ensure_str(x: Any, default: Optional[str] = "") -> Optional[str]:
    if isinstance(x, str):
        return x.strip()
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return str(x)
    return default


def _ensure_list(x: Any) -> List[Any]:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _optional_str(x: Any) -> Optional[str]:
    return _ensure_str(x, None) if x is not None else None


def _as_float(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _as_int(x: Any, default: int = 0) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


def sanitize_result(data: Any) -> Dict[str, Any]:
    data = data if isinstance(data, dict) else {}
    urgency = (_ensure_str(data.get("urgency_level")) or "").lower()

    return {
        **data,
        "disclaimer": _ensure_str(data.get("disclaimer")),
        "overall_summary": _ensure_str(data.get("overall_summary"), "No data available") or "No data available",
        "confidence_score": _as_float(data.get("confidence_score")),
        "abnormal_values": [_sanitize_test(e, abnormal=True) for e in _ensure_list(data.get("abnormal_values"))],
        "normal_values": [_sanitize_test(e, abnormal=False) for e in _ensure_list(data.get("normal_values"))],
        "medicines": [_sanitize_medicine(m) for m in _ensure_list(data.get("medicines"))],
        "questions_to_ask_doctor": _ensure_list(data.get("questions_to_ask_doctor")),
        "next_steps": _ensure_list(data.get("next_steps")),
        "red_flags": _ensure_list(data.get("red_flags")),
        "extraction_warnings": [
            w.strip() for w in _ensure_list(data.get("extraction_warnings")) if isinstance(w, str) and w.strip()
        ],
        "urgency_level": urgency if urgency in URGENCY_LEVELS else None,
        "pattern_analysis": data.get("pattern_analysis") or None,
        "lifestyle_action_plan": data.get("lifestyle_action_plan") or None,
        "input_summary": _sanitize_input_summary(data.get("input_summary")),
        "metadata": _sanitize_metadata(data.get("metadata")),
    }


def _sanitize_test(entry: Any, abnormal: bool) -> Dict[str, Any]:
    e = entry if isinstance(entry, dict) else {}
    out: Dict[str, Any] = {
        "test_name": _ensure_str(e.get("test_name"), "Unknown") or "Unknown",
        "value": _ensure_str(e.get("value")),
        "normal_range": _ensure_str(e.get("normal_range")),
        "what_it_means": _ensure_str(e.get("what_it_means")),
    }
    if abnormal:
        severity = (_ensure_str(e.get("severity"), "mild") or "mild").lower()
        out.update({
            "severity": severity if severity in SEVERITIES else "unknown",
            "common_causes": _ensure_list(e.get("common_causes")),
            "what_to_ask_doctor": _ensure_list(e.get("what_to_ask_doctor")),
            "health_risks": _ensure_list(e.get("health_risks")),
            "lifestyle_recommendations": _ensure_list(e.get("lifestyle_recommendations")),
            "dietary_recommendations": _ensure_list(e.get("dietary_recommendations")),
        })
        if e.get("direction") in {"high", "low"}:
            out["direction"] = e["direction"]

    for key in _PROVENANCE_KEYS:
        value = _ensure_str(e.get(key), None)
        if value:
            out[key] = value
    if e.get("source_page") is not None and _as_int(e["source_page"], -1) >= 0:
        out["source_page"] = _as_int(e["source_page"])
    if e.get("extraction_confidence") is not None:
        out["extraction_confidence"] = _as_float(e["extraction_confidence"])
    return out


def _sanitize_medicine(entry: Any) -> Dict[str, Any]:
    m = entry if isinstance(entry, dict) else {}

    def capped(key: str) -> List[Any]:
        return _ensure_list(m.get(key))[:MAX_MEDICINE_LIST_ITEMS]

    return {
        "name": _ensure_str(m.get("name"), "Unknown") or "Unknown",
        "generic_name": m.get("generic_name"),
        "purpose": _ensure_str(m.get("purpose"), "Prescribed by your doctor.") or "Prescribed by your doctor.",
        "mechanism": _optional_str(m.get("mechanism")),
        "how_to_take": _optional_str(m.get("how_to_take")),
        "common_side_effects": capped("common_side_effects"),
        "serious_side_effects": capped("serious_side_effects"),
        "drug_interactions": capped("drug_interactions"),
        "precautions": capped("precautions"),
        "generic_alternative": m.get("generic_alternative"),
        "lifestyle_tips": capped("lifestyle_tips"),
        "cost_saving_tip": _optional_str(m.get("cost_saving_tip")),
    }


def _sanitize_input_summary(summary: Any) -> Dict[str, Any]:
    s = summary if isinstance(summary, dict) else {}
    return {
        **s,
        "document_type": _ensure_str(s.get("document_type"), "unknown") or "unknown",
        "detected_language": _ensure_str(s.get("detected_language"), "unknown") or "unknown",
        "detected_hospital": s.get("detected_hospital"),
        "date_of_report": s.get("date_of_report"),
    }


def _sanitize_metadata(metadata: Any) -> Dict[str, Any]:
    md = metadata if isinstance(metadata, dict) else {}
    return {
        **md,
        "processing_time_sec": _as_int(md.get("processing_time_sec")),
        "ocr_engine": _ensure_str(md.get("ocr_engine"), "unknown") or "unknown",
        "llm_provider": _ensure_str(md.get("llm_provider"), "unknown") or "unknown",
        "model": _ensure_str(md.get("model"), "unknown") or "unknown",
        "cached": bool(md.get("cached", False)),
    }
