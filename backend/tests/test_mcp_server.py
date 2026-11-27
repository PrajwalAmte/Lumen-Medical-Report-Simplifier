"""Lumen MCP server: tools return validated facts, refuse bad input clearly, and stay local."""

import io
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp.server.fastmcp.exceptions import ToolError  # noqa: E402

from lumen_mcp import server  # noqa: E402

REPORT = """CITY DIAGNOSTICS   Age/Sex : 45 Y / F
Haemoglobin              10.8  L    g/dL          12.0 - 15.5
Total Leucocyte Count    11,800  H  /cumm         4000 - 11000
Fasting Blood Glucose    5.5        mmol/L        3.9 - 5.6
HDL Cholesterol          38         mg/dL         > 50
TSH (Ultrasensitive) CLIA  2.1      uIU/mL        0.27 - 4.2"""


async def call(tool: str, **args):
    _content, structured = await server.mcp.call_tool(tool, args)
    return structured


def by_id(entries):
    return {e["test_id"]: e for e in entries}


# ---- analyze_report_text ----

async def test_text_report_values_are_validated_facts():
    result = await call("analyze_report_text", text=REPORT)

    assert result["patient_sex"] == "female"
    assert result["summary"]["tests_found"] == 5
    abnormal = by_id(result["abnormal_values"])
    assert abnormal["hemoglobin"]["value"] == "10.8 g/dL"
    assert abnormal["hemoglobin"]["direction"] == "low"
    assert abnormal["wbc_count"]["direction"] == "high"
    assert abnormal["hdl"]["normal_range"] == "> 50 mg/dL"     # one-sided range kept

    glucose = by_id(result["normal_values"])["fasting_glucose"]
    assert glucose["value"] == "99.1 mg/dL"                     # SI value converted …
    assert glucose["normal_range"] == "70.3 – 100.9 mg/dL"      # … with its range
    assert "5.5 mmol/L" in glucose["conversion_note"]
    assert "never diagnose" in result["guidance"]


async def test_entries_drop_empty_fields():
    result = await call("analyze_report_text", text="TSH 2.1 uIU/mL 0.27 - 4.2")
    [tsh] = result["normal_values"]
    assert all(v not in (None, "", [], {}) for v in tsh.values())


async def test_text_without_results_explains_what_to_do():
    result = await call("analyze_report_text", text="Thank you for visiting City Diagnostics.")
    assert result["summary"]["tests_found"] == 0
    assert any("couldn't find any test results" in w for w in result["warnings"])


@pytest.mark.parametrize("text, message", [
    ("   ", "No report text"),
    ("x" * (server.MAX_TEXT_CHARS + 1), "too long"),
])
async def test_text_input_is_checked(text, message):
    with pytest.raises(ToolError, match=message):
        await call("analyze_report_text", text=text)


# ---- analyze_report_file ----

async def test_missing_file(tmp_path):
    with pytest.raises(ToolError, match="No file found"):
        await call("analyze_report_file", path=str(tmp_path / "nope.pdf"))


async def test_unsupported_extension(tmp_path):
    note = tmp_path / "report.txt"
    note.write_text("Hemoglobin 13.5 g/dL")
    with pytest.raises(ToolError, match="Unsupported file type"):
        await call("analyze_report_file", path=str(note))


async def test_file_too_large(tmp_path, monkeypatch):
    pdf = tmp_path / "big.pdf"
    pdf.write_bytes(b"%PDF-1.4" + b"0" * 2048)
    monkeypatch.setattr(server.settings, "MAX_FILE_SIZE_MB", 0.001)
    with pytest.raises(ToolError, match="limit"):
        await call("analyze_report_file", path=str(pdf))


async def test_damaged_pdf_gives_patient_message(tmp_path):
    pdf = tmp_path / "broken.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%truncated")
    with pytest.raises(ToolError, match="damaged"):
        await call("analyze_report_file", path=str(pdf))


FONT = Path("/System/Library/Fonts/Supplemental/Courier New.ttf")


@pytest.mark.skipif(shutil.which("tesseract") is None or not FONT.exists(), reason="needs tesseract and a mono font")
async def test_photo_report_is_read_with_ocr(tmp_path):
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype(str(FONT), 22)
    rows = REPORT.splitlines()
    img = Image.new("RGB", (1000, 40 + 34 * len(rows)), (238, 236, 228))
    draw = ImageDraw.Draw(img)
    for i, row in enumerate(rows):
        draw.text((20, 20 + i * 34), row, fill=(35, 35, 40), font=font)
    photo = tmp_path / "report.png"
    img.save(photo)

    result = await call("analyze_report_file", path=str(photo))

    assert result["read_from"] == "tesseract"
    assert by_id(result["abnormal_values"])["hemoglobin"]["value"] == "10.8 g/dL"
    assert any("read from an image" in w for w in result["warnings"])


# ---- lookup_test / list_supported_tests ----

@pytest.mark.parametrize("name, test_id", [
    ("HbA1c", "hba1c"),
    ("haemoglobin", "hemoglobin"),
    ("TLC", "wbc_count"),
    ("Glucose Fasting", "fasting_glucose"),
])
async def test_lookup_resolves_common_names(name, test_id):
    assert (await call("lookup_test", name=name))["test_id"] == test_id


async def test_lookup_has_sex_specific_ranges():
    hb = await call("lookup_test", name="Hemoglobin")
    assert hb["typical_ranges"]["female"] == "12 – 15.5 g/dL"
    assert hb["typical_ranges"]["male"] == "13 – 17 g/dL"


async def test_lookup_unknown_test_suggests_names():
    with pytest.raises(ToolError, match="Did you mean"):
        await call("lookup_test", name="haemoglobn")


async def test_list_supported_tests():
    everything = await call("list_supported_tests")
    assert everything["total"] == len(server.TEST_CATALOG)
    cbc = await call("list_supported_tests", category="CBC")
    assert "Hemoglobin" in cbc["categories"]["cbc"]
    with pytest.raises(ToolError, match="Unknown category"):
        await call("list_supported_tests", category="astrology")


# ---- privacy and protocol hygiene ----

def test_cloud_vision_off_by_default():
    assert server.settings.VISION_ENABLED is False


async def test_tools_are_read_only():
    for tool in await server.mcp.list_tools():
        assert tool.annotations.readOnlyHint is True
        assert tool.annotations.openWorldHint is False


async def test_library_prints_never_reach_stdout(monkeypatch):
    fake_stdout = io.StringIO()
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    await server._in_thread(lambda: print("noisy OCR library"))
    assert fake_stdout.getvalue() == ""
