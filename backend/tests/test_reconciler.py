"""The LLM explains; the extraction decides.  Tests for app.services.reconciler."""

import pytest

from app.services.reconciler import compute_status, compute_severity, format_range, reconcile


def _test(**kw):
    base = {
        "id": "hemoglobin", "name": "Haemoglobin", "value": 10.8, "unit": "g/dL",
        "normal_min": 12.0, "normal_max": 15.5, "ref_source": "report",
        "report_flag": "", "value_qualifier": "", "source_page": 1,
        "extraction_confidence": 1.0, "validator_status": "passed",
        "validator_note": "", "original_value": None, "original_unit": "",
    }
    base.update(kw)
    return base


def _parsed(tests, medicines=None, artifacts=None, tier="digital_text"):
    return {
        "tests": tests,
        "medicines": medicines or [],
        "extraction_artifacts": artifacts or [],
        "document_summary": {"avg_confidence": 0.9, "extraction_tier": tier},
    }


# ---- status ----

@pytest.mark.parametrize("args, expected", [
    ((10.8, 12, 15.5), (True, "low")),
    ((16.0, 12, 15.5), (True, "high")),
    ((13.0, 12, 15.5), (False, None)),
    ((232, None, 200), (True, "high")),       # one-sided "< 200"
    ((38, 50, None), (True, "low")),          # one-sided "> 50"
    ((70, 50, None), (False, None)),          # HDL above "> 50" is fine
    ((13.0, 12, 15.5, "H"), (True, "high")),  # lab flag wins
    ((5, 0, 6, "", "<"), (False, None)),      # "< 5" with range 0-6
    ((None, 12, 15.5), (False, None)),
])
def test_compute_status(args, expected):
    assert compute_status(*args) == expected


def test_severity_never_critical():
    assert compute_severity(1.0, 12, 15.5, "low") == "severe"
    assert compute_severity(11.5, 12, 15.5, "low") == "mild"


def test_format_range_one_sided():
    assert format_range({"normal_min": None, "normal_max": 200, "unit": "mg/dL"}) == "< 200 mg/dL"
    assert format_range({"normal_min": 50, "normal_max": None, "unit": "mg/dL"}) == "> 50 mg/dL"


# ---- reconciliation ----

def test_llm_cannot_change_values_or_placement():
    """LLM put a low Hb under normal_values with a rounded value — extraction wins."""
    explanation = {
        "abnormal_values": [],
        "normal_values": [{"test_id": "hemoglobin", "test_name": "Hemoglobin", "value": "11 g/dL",
                           "normal_range": "11-16", "what_it_means": "Your Hb is fine."}],
        "medicines": [],
    }
    out = reconcile(explanation, _parsed([_test()]))
    assert out["normal_values"] == []
    [hb] = out["abnormal_values"]
    assert hb["value"] == "10.8 g/dL"
    assert hb["normal_range"] == "12 – 15.5 g/dL"
    assert hb["direction"] == "low"
    # The LLM's "you're fine" prose described the wrong situation — not reused.
    assert "fine" not in hb["what_it_means"]


def test_llm_text_kept_when_classification_agrees():
    explanation = {
        "abnormal_values": [{"test_id": "hemoglobin", "test_name": "Hemoglobin",
                             "what_it_means": "Your haemoglobin is a little low.",
                             "common_causes": ["Iron deficiency"], "what_to_ask_doctor": ["Do I need iron?"]}],
        "normal_values": [], "medicines": [],
    }
    [hb] = reconcile(explanation, _parsed([_test()]))["abnormal_values"]
    assert hb["what_it_means"] == "Your haemoglobin is a little low."
    assert hb["what_to_ask_doctor"] == ["Do I need iron?"]


def test_hallucinated_tests_dropped_and_missing_tests_added():
    explanation = {
        "abnormal_values": [{"test_name": "Serum Ferritin", "value": "8 ng/mL", "what_it_means": "Low iron"}],
        "normal_values": [],
        "medicines": [],
    }
    out = reconcile(explanation, _parsed([_test()]))
    names = [e["test_name"] for e in out["abnormal_values"] + out["normal_values"]]
    assert names == ["Hemoglobin"]           # ferritin was never on the report
    assert out["abnormal_values"][0]["what_it_means"]  # catalog text filled in


def test_name_matching_without_test_id():
    explanation = {
        "abnormal_values": [{"test_name": "Haemoglobin (Hb)", "what_it_means": "Slightly low."}],
        "normal_values": [], "medicines": [],
    }
    [hb] = reconcile(explanation, _parsed([_test()]))["abnormal_values"]
    assert hb["what_it_means"] == "Slightly low."


def test_hallucinated_medicines_dropped():
    explanation = {"abnormal_values": [], "normal_values": [],
                   "medicines": [{"name": "Atorvastatin", "purpose": "cholesterol"}]}
    out = reconcile(explanation, _parsed([_test()], medicines=[]))
    assert out["medicines"] == []


def test_extracted_medicine_kept_with_llm_text():
    explanation = {"abnormal_values": [], "normal_values": [],
                   "medicines": [{"name": "Metformin 500mg", "purpose": "Controls blood sugar"}]}
    out = reconcile(explanation, _parsed([], medicines=[{"id": "metformin", "name": "Metformin"}]))
    assert [m["purpose"] for m in out["medicines"]] == ["Controls blood sugar"]


def test_warnings_for_artifacts_catalog_ranges_and_scans():
    out = reconcile(
        {"abnormal_values": [], "normal_values": [], "medicines": []},
        _parsed(
            [_test(ref_source="catalog", extraction_confidence=0.75)],
            artifacts=[{"test_id": "hemoglobin", "raw_value": "135", "unit": "", "source_page": 2}],
            tier="tesseract",
        ),
    )
    text = " ".join(out["extraction_warnings"])
    assert "135" in text and "page 2" in text
    assert "typical adult ranges" in text
    assert "read from an image" in text
    assert out["abnormal_values"][0]["review_note"]


def test_empty_document_gets_actionable_summary():
    out = reconcile({"abnormal_values": [], "normal_values": [], "medicines": [],
                     "overall_summary": "All values are normal."}, _parsed([]))
    assert "couldn't find any test results" in out["overall_summary"]


def test_confidence_comes_from_extraction_not_llm():
    out = reconcile({"abnormal_values": [], "normal_values": [], "medicines": [],
                     "confidence_score": 0.99}, _parsed([_test()]))
    assert out["confidence_score"] == 0.9


def test_conversion_note_is_patient_friendly():
    t = _test(id="fasting_glucose", name="Glucose", value=99.1, unit="mg/dL", normal_min=70, normal_max=100,
              original_value=5.5, original_unit="mmol/L")
    [g] = reconcile({"abnormal_values": [], "normal_values": [], "medicines": []}, _parsed([t]))["normal_values"]
    assert g["conversion_note"] == "Your report showed 5.5 mmol/L; converted to standard units for comparison."


def test_fallback_summary_rebuilt_from_reconciled_values():
    explanation = {"abnormal_values": [], "normal_values": [], "medicines": [],
                   "overall_summary": "All detected values are within normal ranges.", "_fallback": True}
    out = reconcile(explanation, _parsed([_test()]))
    assert "1 is outside the reference range: Hemoglobin" in out["overall_summary"]
    assert "_fallback" not in out
    assert any("temporarily unavailable" in w for w in out["extraction_warnings"])


def test_small_decimals_keep_their_precision():
    from app.services.reconciler import fmt_number
    assert fmt_number(1.005) == "1.005"
    assert fmt_number(108.46) == "108.46"
    assert fmt_number(13.0) == "13"


def test_calculated_indices_are_not_graded_by_distance():
    """AIP 0.21 vs "< 0.11" is 90% over the limit, but "severe" would be a false alarm."""
    t = _test(id="atherogenic_index", name="AIP", value=0.21, unit="", normal_min=None, normal_max=0.11)
    [entry] = reconcile({"abnormal_values": [], "normal_values": [], "medicines": []}, _parsed([t]))["abnormal_values"]
    assert entry["direction"] == "high" and entry["severity"] == "unknown"


def test_ordinary_tests_are_still_graded():
    [entry] = reconcile({"abnormal_values": [], "normal_values": [], "medicines": []}, _parsed([_test(value=2.0)]))["abnormal_values"]
    assert entry["severity"] == "severe"

