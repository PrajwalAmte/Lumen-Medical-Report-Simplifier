"""Lumen MCP server: tools return validated facts, refuse bad input clearly, and stay local."""

import io
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp.server.fastmcp.exceptions import ToolError  # noqa: E402

from lumen_mcp import server, service  # noqa: E402

REPORT = """CITY DIAGNOSTICS   Age/Sex : 45 Y / F
Haemoglobin              10.8  L    g/dL          12.0 - 15.5
Total Leucocyte Count    11,800  H  /cumm         4000 - 11000
Fasting Blood Glucose    5.5        mmol/L        3.9 - 5.6
HDL Cholesterol          38         mg/dL         > 50
TSH (Ultrasensitive) CLIA  2.1      uIU/mL        0.27 - 4.2"""


async def call(tool: str, **args):
    return (await server.mcp.call_tool(tool, args)).structuredContent


def by_test(rows):
    """Abnormal rows keyed by test name."""
    return {r["test"]: r for r in rows}


def normal_row(result, name):
    return next(r for r in result["normal_values"] if r.startswith(name + ":"))


# ---- analyze_report_text ----

async def test_text_report_values_are_validated_facts():
    result = await call("analyze_report_text", text=REPORT)

    assert result["patient_sex"] == "female"
    assert result["summary"]["tests_found"] == 5
    abnormal = by_test(result["abnormal_values"])
    assert abnormal["Hemoglobin"]["value"] == "10.8 g/dL"
    assert abnormal["Hemoglobin"]["direction"] == "low"
    assert abnormal["WBC Count"]["direction"] == "high"
    assert abnormal["HDL Cholesterol"]["range"] == "> 50"       # one-sided range kept

    glucose = normal_row(result, "Fasting Blood Glucose")
    assert glucose == "Fasting Blood Glucose: 99.1 mg/dL (range 70.3 – 100.9)"   # SI value and range converted
    assert any("5.5 mmol/L" in note for note in result["check"])
    assert "Never diagnose" in result["guidance"]


async def test_empty_fields_are_dropped():
    result = await call("analyze_report_text", text="TSH 2.1 uIU/mL 0.27 - 4.2")
    assert "abnormal_values" not in result and "check" not in result and "medicines" not in result
    assert "values_rejected_as_unrealistic" not in result["summary"]


async def test_text_without_results_explains_what_to_do():
    result = await call("analyze_report_text", text="Thank you for visiting City Diagnostics.")
    assert result["summary"]["tests_found"] == 0
    assert any("couldn't find any test results" in w for w in result["warnings"])


@pytest.mark.parametrize("text, message", [
    ("   ", "No report text"),
    ("x" * (service.MAX_TEXT_CHARS + 1), "too long"),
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
    monkeypatch.setattr(service.settings, "MAX_FILE_SIZE_MB", 0.001)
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
    assert by_test(result["abnormal_values"])["Hemoglobin"]["value"] == "10.8 g/dL"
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
    assert everything["total"] == len(service.TEST_CATALOG)
    cbc = await call("list_supported_tests", category="CBC")
    assert "Hemoglobin" in cbc["categories"]["cbc"]
    with pytest.raises(ToolError, match="Unknown category"):
        await call("list_supported_tests", category="astrology")


# ---- privacy and protocol hygiene ----

def test_cloud_vision_off_by_default():
    assert service.settings.VISION_ENABLED is False


WRITE_TOOLS = {"save_report_to_history", "delete_saved_report"}


async def test_only_history_tools_write_and_none_reach_the_network():
    tools = await server.mcp.list_tools()
    writers = {t.name for t in tools if not t.annotations.readOnlyHint}
    assert writers == WRITE_TOOLS
    assert all(t.annotations.openWorldHint is False for t in tools)
    destructive = {t.name for t in tools if t.annotations.destructiveHint}
    assert destructive == {"delete_saved_report"}


async def test_library_prints_never_reach_stdout(monkeypatch):
    fake_stdout = io.StringIO()
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    await server._run(lambda: print("noisy OCR library"))
    assert fake_stdout.getvalue() == ""


# ---- narrative reports ----

ULTRASOUND = """Patient Name : Mr. Test Person Advised/Pres Doctor : --
Age/ Gender : 30 Yrs / Male Department : Radiology
UHID : X.0001 Qualification : --
DEPARTMENT OF RADIOLOGY
ULTRASOUND ABDOMEN AND PELVIS
LIVER: Appears normal in size, shape and echopattern.
KIDNEYS: Both kidneys appear normal in size. No calculi.
IMPRESSION:
NO SIGNIFICANT SONOGRAPHIC ABNORMALITY DETECTED.
---End Of The Report---
Dr.Some Radiologist
MBBS, DMRD"""


async def test_narrative_report_returns_findings_without_identifiers():
    result = await call("analyze_report_text", text=ULTRASOUND)
    n = result["narrative"]
    assert "radiology" in n["type"]
    assert n["title"] == "ULTRASOUND ABDOMEN AND PELVIS"
    assert any(f.startswith("LIVER") for f in n["findings"])
    assert n["impression"] == ["NO SIGNIFICANT SONOGRAPHIC ABNORMALITY DETECTED."]
    flat = str(n)
    assert "Test Person" not in flat and "UHID" not in flat and "MBBS" not in flat
    assert not any("couldn't find any test results" in w for w in result.get("warnings", []))
    assert "narrative report" in result["guidance"]


async def test_ecg_report_is_narrative():
    text = "DEPARTMENT OF CARDIOLOGY\nECG\nObservation :-\n1. Normal Sinus Rhythm.\nImpression:-\nNORMAL RESTING ECG."
    n = (await call("analyze_report_text", text=text))["narrative"]
    assert "ecg" in n["type"] and n["impression"] == ["NORMAL RESTING ECG."]


async def test_lab_report_has_no_narrative():
    assert "narrative" not in await call("analyze_report_text", text=REPORT)


async def test_signature_and_notes_are_kept_out_of_the_impression():
    text = ULTRASOUND.replace("---End Of The Report---\n", "") + "\nNOTE:-KINDLY KEEP THE FILM\nDr.RAMESH G"
    n = (await call("analyze_report_text", text=text))["narrative"]
    assert n["impression"] == ["NO SIGNIFICANT SONOGRAPHIC ABNORMALITY DETECTED."]
    assert n["notes"] == ["KINDLY KEEP THE FILM"]


async def test_service_checklist_naming_xray_is_not_a_narrative():
    text = "Sno. Service Name Department\n7 CHEST PA X Ray Radiology\n8 ECG Cardiology\n9 LIPID PROFILE Biochemistry"
    assert "narrative" not in await call("analyze_report_text", text=text)



# ---- images and handwriting: the host model reads the page ----------------

def _photo(tmp_path, size=(3000, 2000)):
    from PIL import Image
    path = tmp_path / "handwritten.png"
    Image.new("RGB", size, "white").save(path)
    return path


async def test_view_report_images_returns_downscaled_jpeg(tmp_path):
    import base64, io
    from PIL import Image
    result = await server.mcp.call_tool("view_report_images", {"path": str(_photo(tmp_path))})
    images = [c for c in result.content if c.type == "image"]
    assert len(images) == 1 and images[0].mimeType == "image/jpeg"
    assert max(Image.open(io.BytesIO(base64.b64decode(images[0].data))).size) <= 1568
    assert "from_image=true" in result.content[0].text


async def test_view_report_images_rejects_a_missing_page(tmp_path):
    with pytest.raises(ToolError, match="no page 5"):
        await server.mcp.call_tool("view_report_images", {"path": str(_photo(tmp_path)), "pages": [5]})


async def test_text_transcribed_from_an_image_is_marked_and_still_validated():
    text = "Haemoglobin 10.8 g/dL 12.0 - 15.5\nTSH 2.1 mg/dL 0.27 - 4.2"
    result = await server.mcp.call_tool("analyze_report_text", {"text": text, "from_image": True})
    data = result.structuredContent
    assert data["source"] == "transcribed from image" and data["read_from"] == "vlm"
    assert any("read from an image" in w for w in data["warnings"])
    assert any(r["test"] == "Hemoglobin" for r in data["abnormal_values"])
