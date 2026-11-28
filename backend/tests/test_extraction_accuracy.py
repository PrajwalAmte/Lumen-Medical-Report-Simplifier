"""
End-to-end extraction accuracy on real-world report row formats.

Each case runs the production order — parse → normalize → validate — and
checks the value the patient will see, in canonical units.
"""

import pytest

from app.models.extraction import PageContent
from app.services.medical_validator import validate
from app.services.ontology import normalize
from app.services.parser import parse_pages
from app.services.parser.lines import LINE_FORMULA, LINE_UNKNOWN, classify_line


def _run(text: str):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return validate(normalize(parse_pages([PageContent(page_num=1, lines=lines, raw_text=text)])))


def _get(result, test_id):
    return next((v for v in result.values if v.test_id == test_id), None)


@pytest.mark.parametrize("line, test_id, value, unit", [
    # scientific-notation counts used to be classified as formulas and dropped
    ("Total WBC Count 7.5 x10^3/uL 4.0 - 11.0", "wbc_count", 7500, "cells/mcL"),
    ("WBC 7.5 10*3/uL 4.0 - 11.0", "wbc_count", 7500, "cells/mcL"),
    ("RBC Count 4.5 x10^6/uL", "rbc_count", 4.5, "million/mcL"),
    # parenthetical abbreviation / method between name and value
    ("Hemoglobin (Hb) 13.5 g/dL 13.0 - 17.0", "hemoglobin", 13.5, "g/dL"),
    ("TSH (Ultrasensitive)  CLIA   5.8  uIU/mL  0.27 - 4.2", "tsh", 5.8, "μIU/mL"),
    ("ESR (Westergren) 28 mm/hr 0 - 20", "esr", 28, "mm/hr"),
    # lab flag between name and value, or between value and unit
    ("Hemoglobin L 11.2 g/dL 13.0 - 17.0", "hemoglobin", 11.2, "g/dL"),
    ("Haemoglobin  10.8  L  g/dL  12.0 - 15.5", "hemoglobin", 10.8, "g/dL"),
    # SI units — previously rejected by hard limits before conversion ran
    ("Fasting Blood Glucose 5.5 mmol/L 3.9 - 5.6", "fasting_glucose", 99.1, "mg/dL"),
    ("Hemoglobin 135 g/L 120 - 170", "hemoglobin", 13.5, "g/dL"),
    # platelets in the many Indian spellings
    ("Platelet Count 250000 /cumm 150000 - 410000", "platelet_count", 2.5, "lakh/mcL"),
    ("Platelet Count 2,50,000 /cumm", "platelet_count", 2.5, "lakh/mcL"),
    ("Platelet Count 1.45 lakhs/cumm 1.5 - 4.1", "platelet_count", 1.45, "lakh/mcL"),
    ("Platelets 250 x10^3/uL", "platelet_count", 2.5, "lakh/mcL"),
    # "Calculated" is a legit lipid-profile label, not a formula
    ("LDL Cholesterol (Calculated) 120 mg/dL < 100", "ldl", 120, "mg/dL"),
    # IU/L used to trip the prescription-line detector
    ("SGPT (ALT) 35 IU/L 0 - 40", "sgpt", 35, "U/L"),
    # Indian label order
    ("Glucose Fasting (Hexokinase)  138  mg/dL  70 - 100", "fasting_glucose", 138, "mg/dL"),
])
def test_row_formats(line, test_id, value, unit):
    v = _get(_run(line), test_id)
    assert v is not None, f"{test_id} not extracted from {line!r}"
    assert v.validator_status != "rejected", v.validator_note
    assert v.value_numeric == pytest.approx(value, rel=0.01)
    assert v.unit == unit


def test_unit_does_not_swallow_reference_range():
    v = _get(_run("Hemoglobin 13.5 13.0 - 17.0"), "hemoglobin")
    assert (v.ref_min, v.ref_max) == (13.0, 17.0)
    assert v.ref_source == "report"


def test_si_reference_range_converted_with_value():
    """Value and printed range must share a unit after conversion."""
    v = _get(_run("Fasting Blood Glucose 5.5 mmol/L 3.9 - 5.6"), "fasting_glucose")
    assert v.ref_min == pytest.approx(70.3, abs=0.2)
    assert v.ref_max == pytest.approx(100.9, abs=0.2)


def test_longest_alias_wins_over_generic_alias():
    """'HDL Cholesterol 55' must not be read as Total Cholesterol = 55."""
    r = _run("HDL Cholesterol 55 mg/dL\nTotal Cholesterol 190 mg/dL")
    assert _get(r, "total_cholesterol").value_numeric == 190
    assert _get(r, "hdl").value_numeric == 55


def test_two_tests_on_one_line():
    r = _run("Sodium 140 mEq/L   Potassium 4.5 mEq/L")
    assert _get(r, "sodium").value_numeric == 140
    assert _get(r, "potassium").value_numeric == 4.5


def test_one_sided_ranges_are_kept_one_sided():
    r = _run("Total Cholesterol 232 mg/dL < 200\nHDL Cholesterol 38 mg/dL > 50")
    tc, hdl = _get(r, "total_cholesterol"), _get(r, "hdl")
    assert (tc.ref_min, tc.ref_max) == (None, 200)
    assert (hdl.ref_min, hdl.ref_max) == (50, None)


def test_less_than_qualifier_captured():
    v = _get(_run("CRP < 5 mg/L 0 - 6"), "crp")
    assert v.value_numeric == 5 and v.value_qualifier == "<"


def test_flag_between_value_and_unit_with_single_spaces():
    """pdfplumber collapses column gaps to one space: "11,800 H /cumm"."""
    v = _get(_run("Total Leucocyte Count 11,800 H /cumm 4000 - 11000"), "wbc_count")
    assert (v.value_numeric, v.unit, v.report_flag) == (11800, "cells/mcL", "H")
    assert (v.ref_min, v.ref_max) == (4000, 11000)


def test_ocr_space_after_thousands_comma():
    v = _get(_run("Total Leucocyte Count 11, 800 /cumm 4000 - 11000"), "wbc_count")
    assert v.value_numeric == 11800


def test_comma_list_is_not_merged_into_one_number():
    r = _run("Sodium 140, Potassium 4.5 mEq/L")
    assert _get(r, "sodium").value_numeric == 140


def test_report_flags_captured():
    r = _run("Haemoglobin  10.8  L  g/dL  12.0 - 15.5\nTotal Leucocyte Count  11,800  H  /cumm  4000 - 11000")
    assert _get(r, "hemoglobin").report_flag == "L"
    assert _get(r, "wbc_count").report_flag == "H"


def test_sex_specific_catalog_range_for_female_patient():
    r = _run("Age/Sex : 32 Y / F\nHemoglobin 12.5 g/dL")
    hb = _get(r, "hemoglobin")
    assert r.patient_sex == "female"
    assert hb.ref_source == "catalog"
    assert (hb.ref_min, hb.ref_max) == (12.0, 15.5)


@pytest.mark.parametrize("line", [
    "Tab Metformin 500 mg 1-0-1",       # "mg" must not become magnesium
    "WBC: 22K cells/mcL",               # "K" must not become potassium
    "Report date 12/01/2024 Hemoglobin 12/01/2024",  # dates are not values
    "Chol/HDL Ratio 6.1",               # "HDL" inside a ratio label
])
def test_no_false_positives(line):
    r = _run(line)
    ids = {v.test_id for v in r.values}
    assert not ids & {"magnesium", "potassium", "hemoglobin", "hdl"}, ids


def test_scientific_notation_is_not_a_formula():
    assert classify_line("WBC 7.5 x 10^3/uL") == LINE_UNKNOWN
    assert classify_line("eAG (mg/dL) = 28.7 x HbA1c - 46.7") == LINE_FORMULA


def test_tier_propagates_from_page():
    page = PageContent(page_num=1, lines=["Hemoglobin 13.5 g/dL"], raw_text="", extraction_tier="tesseract")
    r = validate(normalize(parse_pages([page])))
    assert r.extraction_tier == "tesseract"
    assert r.values[0].confidence < 1.0


FULL_REPORT = """CITY DIAGNOSTICS PVT LTD  NABL Accredited  Ph: 080-2345 6789
Patient Name : Mrs. Lakshmi R          Age/Sex : 45 Y / F
Sample Collected: 12/03/2025 08:30   Lab No: 245678
Test Name                Result     Unit          Biological Ref. Interval
Haemoglobin              10.8  L    g/dL          12.0 - 15.5
Total Leucocyte Count    11,800  H  /cumm         4000 - 11000
Neutrophils              72         %             40 - 75
Platelet Count           1.45       lakhs/cumm    1.5 - 4.1
MCH                      26.3       pg            27 - 32
Total Cholesterol        232        mg/dL         < 200
HDL Cholesterol          38         mg/dL         > 50
LDL Cholesterol - Calculated   158  mg/dL         < 100
HbA1c                    7.2        %             4.0 - 5.6
eAG (mg/dL) = 28.7 x HbA1c - 46.7
TSH (Ultrasensitive)  CLIA   5.8     uIU/mL        0.27 - 4.2
Vitamin D (25-OH)        14.2       ng/mL         30 - 100
Note: Kindly correlate clinically. Results are reported in 2 pages. Page 1 of 2"""


def test_full_report_has_no_false_positives_and_no_misses():
    r = _run(FULL_REPORT)
    got = {v.test_id: v.value_numeric for v in r.values}
    assert got == {
        "hemoglobin": 10.8, "wbc_count": 11800, "neutrophils": 72,
        "platelet_count": 1.45, "mch": 26.3, "total_cholesterol": 232,
        "hdl": 38, "ldl": 158, "hba1c": 7.2, "tsh": 5.8, "vitamin_d": 14.2,
    }
    assert all(v.validator_status == "passed" for v in r.values)
    assert all(v.ref_source == "report" for v in r.values)


# ---- OCR character confusions ----

def test_ocr_digit_letter_confusion_in_names():
    v = _get(_run("HbAlc 7.2 % 4.0 - 5.6"), "hba1c")
    assert v is not None and v.value_numeric == 7.2


# ---- Real report rows (Nov 2026 audit of a 12-page Indian lab report) ----
# Row text only; no patient details.

@pytest.mark.parametrize("line, test_id, value", [
    ("R.D.W 14.4 % 11.6-14 Calculated", "rdw", 14.4),
    ("PROTEIN, TOTAL 8.39 g/dL 6.6-8.3 Biuret", "total_protein", 8.39),
    ("GAMMA GLUTAMYL 22.00 U/L <55 IFCC", "ggt", 22),
    ("CHOL / HDL RATIO 3.88 0-4.97 Calculated", "cholesterol_hdl_ratio", 3.88),
    ("TRI-IODOTHYRONINE (T3, TOTAL) 99.7 ng/dL 84.6-202 ECLIA", "t3", 99.7),
    ("BILIRUBIN CONJUGATED (DIRECT) 0.08 mg/dL <0.2 DPD", "direct_bilirubin", 0.08),
    ("BILIRUBIN (INDIRECT) 0.45 mg/dL 0.0-1.1 Calculated", "indirect_bilirubin", 0.45),
    ("NON-HDL CHOLESTEROL 146 mg/dL <130 Calculated", "non_hdl_cholesterol", 146),
    ("Neutrophil lymphocyte ratio (NLR) 1.44 0.78- 3.53 Calculated", "nlr", 1.44),
    ("ATHEROGENIC INDEX (AIP) 0.210 <0.11 Calculated", "atherogenic_index", 0.21),
    ("AST (SGOT) / ALT (SGPT) RATIO (DE 0.8 <1.15 Calculated", "ast_alt_ratio", 0.8),
    (".eGFR - ESTIMATED GLOMERULAR 108.36 mL/min/1.73m² >60 CKD-EPI Formula 2021", "egfr", 108.36),
    ("GLUCOSE, POST PRANDIAL (PP), 2 123 mg/dL Non-diabetic <140 ~ Hexokinase", "pp_glucose", 123),
    ("NEUTROPHILS 3700.47 Cells/cu.mm 2000-7000 Calculated", "neutrophils_absolute", 3700.47),
    ("LYMPHOCYTES 2573.93 Cells/cu.mm 1000-3000 Calculated", "lymphocytes_absolute", 2573.93),
    ("pH 6.50 5-7.5 Automated-Reflectance", "urine_ph", 6.5),
    ("SP. GRAVITY 1.005 Automated-Reflectance", "urine_specific_gravity", 1.005),
    ("Pus Cells 3 /hpf 0-5 Automated Image", "urine_pus_cells", 3),
    ("EPITHELIAL CELLS 0 /hpf < 10 Automated Image", "urine_epithelial_cells", 0),
])
def test_real_report_rows(line, test_id, value):
    v = _get(_run(line), test_id)
    assert v is not None, f"{test_id} not extracted from {line!r}"
    assert v.value_numeric == pytest.approx(value)
    assert v.validator_status != "rejected", v.validator_note


@pytest.mark.parametrize("line, wrong_test", [
    ("NON-HDL CHOLESTEROL 146 mg/dL <130 Calculated", "hdl"),
    ("BILIRUBIN CONJUGATED (DIRECT) 0.08 mg/dL <0.2 DPD", "total_bilirubin"),
    ("BILIRUBIN (INDIRECT) 0.45 mg/dL 0.0-1.1 Calculated", "total_bilirubin"),
    ("Neutrophil lymphocyte ratio (NLR) 1.44 0.78- 3.53 Calculated", "lymphocytes"),
    ("AST (SGOT) / ALT (SGPT) RATIO (DE 0.8 <1.15 Calculated", "sgot"),
    ("NEUTROPHILS 3700.47 Cells/cu.mm 2000-7000 Calculated", "neutrophils"),
    ("RBC 0 /hpf 0-2 Automated Image", "rbc_count"),
])
def test_qualified_rows_never_feed_the_base_test(line, wrong_test):
    """A ratio, a fraction or a urine count must never be read as the plain blood test."""
    assert _get(_run(line), wrong_test) is None


def test_percent_and_absolute_counts_both_kept():
    r = _run("NEUTROPHILS 51.9 % 40-80 Flow cytometry\nNEUTROPHILS 3700.47 Cells/cu.mm 2000-7000 Calculated")
    assert _get(r, "neutrophils").value_numeric == 51.9
    assert _get(r, "neutrophils_absolute").value_numeric == 3700.47


def test_method_word_is_not_a_unit():
    v = _get(_run("SP. GRAVITY 1.005 Automated-Reflectance"), "urine_specific_gravity")
    assert (v.value_numeric, v.unit) == (1.005, "")


def test_phone_number_is_not_urine_ph():
    assert _get(_run("Lab Ph: 080-2345 6789"), "urine_ph") is None


def test_signed_value_only_for_signed_tests():
    assert _get(_run("ATHEROGENIC INDEX (AIP) -0.05 <0.11"), "atherogenic_index").value_numeric == -0.05
    assert _get(_run("Hemoglobin -13.5 g/dL"), "hemoglobin").value_numeric == 13.5


def test_esr_unit_printed_as_mm_is_accepted():
    v = _get(_run("ESR 3 mm at the end 0-15 Kinetic photometry"), "esr")
    assert v.validator_status == "passed"


def test_formula_method_name_is_not_a_formula_line():
    assert classify_line(".eGFR 108.36 mL/min/1.73m² >60 CKD-EPI Formula 2021") == LINE_UNKNOWN


def test_stray_number_before_value_is_skipped_only_when_next_has_unit():
    assert _get(_run("Hemoglobin 13.5 13.0 - 17.0"), "hemoglobin").value_numeric == 13.5
