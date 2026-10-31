"""
Medical catalogs loaded once at import time (app/catalog/*.json).

TEST_CATALOG      test_id → reference data (aliases, units, ranges, hard limits)
MEDICINE_CATALOG  medicine_id → drug information
SYNONYMS          alternative name → test_id or medicine_id
UNITS             printed unit spelling (lowercase) → canonical spelling
"""

import json
from pathlib import Path
from typing import Dict

_CATALOG_DIR = Path(__file__).resolve().parent.parent / "catalog"


def _load_json(filename: str) -> Dict:
    with open(_CATALOG_DIR / filename, encoding="utf-8") as f:
        return json.load(f)


def _load_tests() -> Dict[str, dict]:
    # tests.json carries bookkeeping records (e.g. "_metadata") next to tests.
    return {
        key: entry for key, entry in _load_json("tests.json").items()
        if not key.startswith("_") and isinstance(entry, dict)
    }


TEST_CATALOG: Dict[str, dict] = _load_tests()
MEDICINE_CATALOG: Dict[str, dict] = _load_json("medicines.json")
SYNONYMS: Dict[str, str] = _load_json("synonyms.json")
UNITS: Dict[str, str] = _load_json("units.json")
