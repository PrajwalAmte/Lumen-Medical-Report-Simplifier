import pytest

from app.services.units import count_unit_factor, normalize_unit, unit_in, unit_key


@pytest.mark.parametrize("raw, key", [
    ("mmol/L", "mmol/l"),
    ("μmol/L", "umol/l"),   # Greek mu
    ("µg/dL", "ug/dl"),     # micro sign
    ("mmol / L", "mmol/l"),
])
def test_unit_key(raw, key):
    assert unit_key(raw) == key


def test_unit_in_is_case_and_micro_insensitive():
    assert unit_in("mEq/L", {"meq/l", "mmol/l"})
    assert unit_in("μIU/mL", {"uiu/ml", "miu/ml"})
    assert not unit_in("mg/dL", {"meq/l", "mmol/l"})


@pytest.mark.parametrize("raw, expected", [
    ("g/dl", "g/dL"),
    ("  mg/dl  ", "mg/dL"),
    ("foobar", "foobar"),   # unknown units pass through
    ("g/aL", "g/dL"),       # OCR: lost ascender on "d"
    ("ulU/mL", "μIU/mL"),   # OCR: I read as l
    ("mg/dI", "mg/dL"),
    ("mg/l", "mg/L"),       # valid unit — never "corrected" to mg/dL
])
def test_normalize_unit(raw, expected):
    assert normalize_unit(raw) == expected


@pytest.mark.parametrize("unit, factor", [
    ("/cumm", 1), ("cells/mcL", 1), ("x10^3/uL", 1e3), ("×10³/mcL", 1e3),
    ("K/uL", 1e3), ("lakh/mcL", 1e5), ("lakhs/cumm", 1e5), ("million/mcL", 1e6),
    ("mill/cumm", 1e6), ("x10^9/L", 1e3), ("mg/dL", None), ("%", None),
])
def test_count_unit_factor(unit, factor):
    assert count_unit_factor(unit) == factor
