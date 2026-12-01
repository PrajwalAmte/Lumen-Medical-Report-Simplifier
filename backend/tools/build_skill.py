"""
Build the Agensi skill: dist/lumen-report-reader.zip

The zip holds SKILL.md at the root, scripts/, requirements.txt and lib/ — a
copy of exactly the modules the command line needs, so the skill and the
backend never drift apart.  Run from backend/:  python tools/build_skill.py
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
SKILL_SRC = BACKEND / "skill"
DIST = BACKEND / "dist"
NAME = "lumen-report-reader"
MAX_BYTES = 50 * 1024 * 1024        # Agensi's limit

# Modules reached by lumen_mcp.cli (verified by tests/test_skill_bundle.py).
APP_MODULES = [
    "app/__init__.py",
    "app/core/__init__.py", "app/core/config.py", "app/core/errors.py", "app/core/logging.py",
    "app/models/__init__.py", "app/models/extraction.py",
    "app/services/__init__.py", "app/services/catalog.py", "app/services/document_classifier.py",
    "app/services/facts.py", "app/services/medical_validator.py", "app/services/narrative.py",
    "app/services/ocr.py", "app/services/ontology.py", "app/services/reconciler.py",
    "app/services/report_date.py", "app/services/units.py",
    "app/services/parser/__init__.py", "app/services/parser/aliases.py", "app/services/parser/lines.py",
    "app/services/parser/medicines.py", "app/services/parser/patient.py", "app/services/parser/reader.py",
    "app/services/parser/routing.py", "app/services/parser/scoring.py",
]
APP_DIRS = ["app/catalog"]          # data files, copied whole
LUMEN_MODULES = [
    "__init__.py", "_env.py", "analysis.py", "cli.py", "history.py", "images.py", "service.py", "trends.py",
]


def build() -> Path:
    stage = DIST / NAME
    shutil.rmtree(stage, ignore_errors=True)
    (stage / "lib").mkdir(parents=True)

    shutil.copy(SKILL_SRC / "SKILL.md", stage / "SKILL.md")
    shutil.copy(SKILL_SRC / "requirements.txt", stage / "requirements.txt")
    shutil.copytree(SKILL_SRC / "scripts", stage / "scripts")
    for rel in APP_MODULES:
        _copy(BACKEND / rel, stage / "lib" / rel)
    for rel in APP_DIRS:
        shutil.copytree(BACKEND / rel, stage / "lib" / rel, ignore=shutil.ignore_patterns("__pycache__"))
    for name in LUMEN_MODULES:
        _copy(BACKEND / "lumen_mcp" / name, stage / "lib" / "lumen_mcp" / name)

    archive = DIST / f"{NAME}.zip"
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                info = zipfile.ZipInfo.from_file(path, path.relative_to(stage))
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, path.read_bytes())
    if archive.stat().st_size > MAX_BYTES:
        raise SystemExit(f"{archive} is larger than Agensi's 50 MB limit")
    return archive


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dst)


if __name__ == "__main__":
    print(build())
