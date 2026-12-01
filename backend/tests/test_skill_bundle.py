"""The Agensi skill bundles a copy of the modules the command line needs; keep it complete."""

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("pdf2image")

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND / "tools"))
import build_skill  # noqa: E402


def test_bundle_contains_every_module_the_cli_imports(tmp_path):
    probe = (
        "import sys; from lumen_mcp import cli; cli.main(['tests']);"
        "print('\\n'.join(sorted(m for m in sys.modules if m.startswith(('app', 'lumen_mcp')))))"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe], cwd=BACKEND, capture_output=True, text=True, check=True,
        env={**__import__("os").environ, "LUMEN_HOME": str(tmp_path)},
    ).stdout.splitlines()
    loaded = {m for m in out if m.startswith(("app", "lumen_mcp"))}

    bundled = {
        p.removeprefix("lib/").removesuffix(".py").removesuffix("/__init__").replace("/", ".")
        for p in zipfile.ZipFile(build_skill.build()).namelist() if p.endswith(".py")
    }
    assert loaded - bundled == set(), f"missing from the skill bundle: {sorted(loaded - bundled)}"


def test_bundle_is_small_and_has_skill_md_at_root():
    names = zipfile.ZipFile(build_skill.build()).namelist()
    assert "SKILL.md" in names and "scripts/lumen" in names
    assert not any(n.endswith("server.py") for n in names)       # the skill never needs the mcp package
    assert (build_skill.DIST / f"{build_skill.NAME}.zip").stat().st_size < 5 * 1024 * 1024
