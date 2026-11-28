"""History: a private local store, honest trend maths, and tools that only save when asked."""

import json
import os
import stat
from datetime import date

import pytest

pytest.importorskip("mcp")

from mcp.server.fastmcp.exceptions import ToolError  # noqa: E402

from lumen_mcp import server, trends  # noqa: E402
from lumen_mcp.history import HistoryStore, Point, StoredResult  # noqa: E402


async def call(tool: str, **args):
    return (await server.mcp.call_tool(tool, args)).structuredContent


def report(date_line: str, hb: str, ldl: str = "98", extra: str = "") -> str:
    return (
        f"Patient Name : Mr. Secret Person   UHID : X-4471\n{date_line}\n"
        f"Haemoglobin {hb} g/dL 13.0 - 17.0\n"
        f"LDL Cholesterol {ldl} mg/dL < 100\n"
        f"TSH 2.1 uIU/mL 0.27 - 4.2\n{extra}"
    )


JAN = report("Collected : 05/Jan/2026", "13.9", ldl="92")
APR = report("Collected : 10/Apr/2026", "16.2", ldl="118")
JUL = report("Collected : 18/Jul/2026", "18.6", ldl="131")


# ---- store ----------------------------------------------------------------

def result(test_id="hemoglobin", value=13.9, **kw):
    return StoredResult(test_id=test_id, value=value, unit="g/dL", ref_min=13.0, ref_max=17.0, **kw)


def test_store_saves_and_reads_back_in_date_order(tmp_path):
    store = HistoryStore(tmp_path)
    store.save([result(value=18.6)], date(2026, 7, 18), "digital_text")
    store.save([result(value=13.9)], date(2026, 1, 5), "digital_text")
    assert [p.value for p in store.series("hemoglobin")] == [13.9, 18.6]


def test_saving_the_same_report_twice_changes_nothing(tmp_path):
    store = HistoryStore(tmp_path)
    first = store.save([result()], date(2026, 1, 5), "digital_text")
    again = store.save([result()], date(2026, 1, 5), "tesseract", label="other label")
    assert first.created and not again.created
    assert again.report.id == first.report.id
    assert len(store.reports()) == 1


def test_same_values_on_a_different_date_are_a_new_report(tmp_path):
    store = HistoryStore(tmp_path)
    store.save([result()], date(2026, 1, 5), "digital_text")
    assert store.save([result()], date(2026, 2, 5), "digital_text").created


def test_reads_never_create_files(tmp_path):
    home = tmp_path / "never_made"
    store = HistoryStore(home)
    assert store.reports() == [] and store.series("hemoglobin") == [] and store.delete(1) is False
    assert not home.exists()


def test_files_are_private(tmp_path):
    store = HistoryStore(tmp_path / "lumen")
    store.save([result()], date(2026, 1, 5), "digital_text")
    assert stat.S_IMODE(os.stat(store.directory).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600


def test_delete_one_and_delete_all(tmp_path):
    store = HistoryStore(tmp_path)
    a = store.save([result(value=1.0)], date(2026, 1, 5), "digital_text").report.id
    store.save([result(value=2.0)], date(2026, 2, 5), "digital_text")
    assert store.delete(a) and not store.delete(a)
    assert [p.value for p in store.series("hemoglobin")] == [2.0]      # its results went with it
    assert store.delete_all() == 1 and store.reports() == []


# ---- trend maths ----------------------------------------------------------

def point(day, value, direction=None, lo=13.0, hi=17.0, qualifier=""):
    return Point(1, day, value, "g/dL", qualifier, lo, hi, direction)


def test_trend_summary_rising_with_out_of_range_count():
    pts = [point(date(2026, 1, 5), 13.9), point(date(2026, 4, 10), 16.2), point(date(2026, 7, 18), 18.6, "high")]
    s = trends.trend_summary(pts)
    assert s["direction"] == "rising"
    assert s["change"] == "+4.7 (+34%)"
    assert s["lowest"] == "13.9 on 2026-01-05" and s["highest"] == "18.6 on 2026-07-18"
    assert s["outside_range_in"] == "1 of 3 reports" and s["latest_flag"] == "high"


def test_small_changes_are_stable():
    s = trends.trend_summary([point(date(2026, 1, 1), 14.0), point(date(2026, 2, 1), 14.3)])
    assert s["direction"] == "stable"


def test_single_result_has_no_direction():
    s = trends.trend_summary([point(date(2026, 1, 1), 14.0)])
    assert "direction" not in s and s["reports"] == 1


def test_caveats_for_changing_ranges_and_limits():
    pts = [point(date(2026, 1, 1), 14.0), point(date(2026, 2, 1), 5.0, lo=None, hi=6.0, qualifier="<")]
    notes = " ".join(trends.caveats(pts))
    assert "ranges differ" in notes and "approximate" in notes


def test_overview_finds_new_and_persistent_problems():
    d = [date(2026, 1, 5), date(2026, 7, 18)]
    series = {
        "hemoglobin": [point(d[0], 13.9), point(d[1], 18.6, "high")],                      # newly high, +34%
        "ldl": [point(d[0], 140, "high"), point(d[1], 150, "high")],                       # always high
        "tsh": [point(d[0], 2.1), point(d[1], 2.1)],                                       # unchanged
        "esr": [point(d[1], 3)],                                                           # one result only
        "fasting_glucose": [point(d[0], 120, "high"), point(d[1], 95)],                    # back in range
    }
    o = trends.compare_latest(series, lambda t: t.upper())
    assert o["newly_outside_range"] == ["HEMOGLOBIN"]
    assert o["back_in_range"] == ["FASTING_GLUCOSE"]
    assert o["outside_range_in_every_report"] == ["LDL"]
    assert o["tests_with_one_result_only"] == 1
    assert [c["test"] for c in o["changes_since_previous_report"]][0] == "HEMOGLOBIN"
    assert "TSH" not in str(o["changes_since_previous_report"])


# ---- tools ----------------------------------------------------------------

async def test_nothing_is_saved_by_analysing():
    await call("analyze_report_text", text=JAN)
    assert (await call("list_saved_reports"))["total"] == 0
    assert not HistoryStore().path.exists()


async def test_save_reads_date_and_stores_no_identity():
    saved = await call("save_report_to_history", text=JAN, label="annual checkup")
    assert saved["status"] == "saved" and saved["report_date"] == "2026-01-05"
    assert saved["date_source"] == "read from the report (collected)"
    assert saved["tests_saved"] == 3

    raw = HistoryStore().path.read_bytes()
    for private in (b"Secret Person", b"X-4471", b"Haemoglobin 13.9"):
        assert private not in raw
    assert b"annual checkup" in raw                      # only what the user chose to label


async def test_saving_twice_reports_already_saved():
    await call("save_report_to_history", text=JAN)
    again = await call("save_report_to_history", text=JAN)
    assert again["status"] == "already_saved" and again["total_reports_saved"] == 1


async def test_missing_date_asks_for_one_then_accepts_it():
    undated = "Haemoglobin 13.9 g/dL 13.0 - 17.0"
    with pytest.raises(ToolError, match="report_date"):
        await call("save_report_to_history", text=undated)
    saved = await call("save_report_to_history", text=undated, report_date="2026-03-01")
    assert saved["date_source"] == "provided by you" and saved["report_date"] == "2026-03-01"


@pytest.mark.parametrize("bad", ["01/03/2026", "yesterday", "1980-01-01", "2999-01-01"])
async def test_bad_dates_are_refused(bad):
    with pytest.raises(ToolError, match="report_date"):
        await call("save_report_to_history", text=JAN, report_date=bad)


async def test_exactly_one_source_is_required(tmp_path):
    with pytest.raises(ToolError, match="exactly one"):
        await call("save_report_to_history")
    with pytest.raises(ToolError, match="exactly one"):
        await call("save_report_to_history", text=JAN, path=str(tmp_path / "x.pdf"))


async def test_report_without_values_is_not_saved():
    with pytest.raises(ToolError, match="no lab values"):
        await call("save_report_to_history", text="Thank you for visiting.\nCollected : 05/Jan/2026")


async def test_unreliable_values_are_not_saved():
    # TSH printed in a unit that makes no sense for it is flagged by the validator.
    odd = report("Collected : 05/Jan/2026", "13.9").replace("TSH 2.1 uIU/mL", "TSH 2.1 mg/dL")
    saved = await call("save_report_to_history", text=odd)
    assert saved["not_saved_needs_checking"] == ["TSH"] and saved["tests_saved"] == 2


async def test_trend_across_three_reports():
    for text in (JAN, APR, JUL):
        await call("save_report_to_history", text=text)

    hb = await call("get_test_history", test="haemoglobin")
    assert hb["test"] == "Hemoglobin" and hb["unit"] == "g/dL"
    assert [r["date"] for r in hb["results"]] == ["2026-01-05", "2026-04-10", "2026-07-18"]
    assert [r["value"] for r in hb["results"]] == ["13.9", "16.2", "18.6"]
    assert hb["results"][-1]["flag"] == "high" and "flag" not in hb["results"][0]
    assert hb["direction"] == "rising" and hb["outside_range_in"] == "1 of 3 reports"

    ldl = await call("get_test_history", test="LDL")
    assert ldl["outside_range_in"] == "2 of 3 reports"     # 118 and 131 are above < 100


async def test_overview_after_two_or_more_reports():
    await call("save_report_to_history", text=JAN)
    assert "at least two" in (await call("history_overview"))["message"]
    await call("save_report_to_history", text=JUL)

    overview = await call("history_overview")
    assert (overview["from"], overview["to"]) == ("2026-01-05", "2026-07-18")
    assert "Hemoglobin" in overview["newly_outside_range"] and "LDL Cholesterol" in overview["newly_outside_range"]
    assert "TSH" not in str(overview["changes_since_previous_report"])


async def test_history_for_a_test_with_no_results_or_unknown_name():
    assert (await call("get_test_history", test="HbA1c"))["reports"] == 0
    with pytest.raises(ToolError, match="doesn't recognise"):
        await call("get_test_history", test="astrology")


async def test_list_shows_reports_newest_first_and_location():
    await call("save_report_to_history", text=JAN, label="winter")
    await call("save_report_to_history", text=JUL)
    listing = await call("list_saved_reports")
    assert [r["date"] for r in listing["reports"]] == ["2026-07-18", "2026-01-05"]
    assert listing["reports"][1]["label"] == "winter" and listing["stored_at"].endswith("history.db")


async def test_delete_requires_exactly_one_choice_and_cleans_up():
    await call("save_report_to_history", text=JAN)
    await call("save_report_to_history", text=JUL)
    with pytest.raises(ToolError, match="either report_id or delete_all"):
        await call("delete_saved_report")
    with pytest.raises(ToolError, match="either report_id or delete_all"):
        await call("delete_saved_report", report_id=1, delete_all=True)
    with pytest.raises(ToolError, match="No saved report"):
        await call("delete_saved_report", report_id=99)

    assert await call("delete_saved_report", report_id=1) == {"deleted": 1, "remaining": 1}
    assert (await call("delete_saved_report", delete_all=True))["remaining"] == 0
    assert (await call("get_test_history", test="Hemoglobin"))["reports"] == 0


# ---- trimmed output -------------------------------------------------------

async def test_default_output_is_facts_only_and_explanations_are_opt_in():
    lean = await call("analyze_report_text", text=JUL)
    row = next(r for r in lean["abnormal_values"] if r["test"] == "Hemoglobin")
    assert row == {"test": "Hemoglobin", "value": "18.6 g/dL", "range": "13 – 17", "direction": "high", "severity": "mild"}

    full = await call("analyze_report_text", text=JUL, include_explanations=True)
    rich = next(r for r in full["abnormal_values"] if r["test"] == "Hemoglobin")
    assert rich["meaning"] and rich["common_causes"] and rich["ask_doctor"]


async def test_text_copy_is_compact_json_not_indented():
    result = await server.mcp.call_tool("analyze_report_text", {"text": JUL})
    text = result.content[0].text
    assert "\n" not in text and '": ' not in text and ", \"" not in text    # no indentation, no padding
    assert json.loads(text) == result.structuredContent
