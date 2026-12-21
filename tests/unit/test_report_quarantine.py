"""The 'offline channels removed' section in the JSON, XLSX and HTML reports."""

import json
from datetime import UTC, datetime
from pathlib import Path

from openpyxl import load_workbook

from iptv_manager.application.dto.validation_report import QuarantinedChannel, QuarantineSummary
from iptv_manager.infrastructure.reports.excel_report_writer import ExcelReportWriter
from iptv_manager.infrastructure.reports.html_report_writer import HTMLReportWriter
from iptv_manager.infrastructure.reports.json_report_writer import JSONReportWriter
from tests.unit.report_test_helpers import build_probed_report

SINCE = datetime(2026, 11, 18, 9, 30, tzinfo=UTC)


def _report(removed: int = 2, skipped: str | None = None):
    report = build_probed_report()
    report.quarantine = QuarantineSummary(
        threshold=3,
        removed=[
            QuarantinedChannel(f"Dead {i}", f"http://x.com/dead{i}.m3u8", 3, "offline", SINCE)
            for i in range(removed)
        ],
        newly_removed_count=1,
        recovered_count=4,
        tracked_count=7,
        skipped_reason=skipped,
    )
    return report


def test_json_section(tmp_path: Path):
    out = tmp_path / "r.json"
    JSONReportWriter().write(_report(), out)
    q = json.loads(out.read_text(encoding="utf-8"))["quarantine"]

    assert (q["threshold"], q["removed_count"], q["newly_removed"]) == (3, 2, 1)
    assert (q["recovered"], q["tracked"], q["skipped_reason"]) == (4, 7, None)
    assert q["removed"][0] == {
        "name": "Dead 0",
        "url": "http://x.com/dead0.m3u8",
        "strikes": 3,
        "last_status": "offline",
        "failing_since": "2026-11-18T09:30:00+00:00",
    }


def test_json_has_no_quarantine_key_when_not_computed(tmp_path: Path):
    out = tmp_path / "r.json"
    JSONReportWriter().write(build_probed_report(), out)

    assert "quarantine" not in json.loads(out.read_text(encoding="utf-8"))


def test_xlsx_summary_and_removed_sheet(tmp_path: Path):
    out = tmp_path / "r.xlsx"
    ExcelReportWriter().write(_report(skipped="network looked down"), out)
    wb = load_workbook(out)

    summary = {r[0].value: r[1].value for r in wb["Summary"].iter_rows() if r[0].value}
    assert summary["Removed from playlists"] == 2
    assert summary["Newly removed this run"] == 1
    assert summary["Recovered this run"] == 4
    assert summary["Being tracked (not yet removed)"] == 7
    assert summary["Dead checks needed for removal"] == 3
    assert summary["History not updated"] == "network looked down"

    rows = list(wb["Removed (offline)"].iter_rows(values_only=True))
    assert rows[0] == ("Name", "URL", "Last Status", "Dead Checks", "Failing Since")
    assert rows[1][:4] == ("Dead 0", "http://x.com/dead0.m3u8", "offline", 3)


def test_xlsx_has_no_removed_sheet_when_not_computed(tmp_path: Path):
    out = tmp_path / "r.xlsx"
    ExcelReportWriter().write(build_probed_report(), out)

    assert "Removed (offline)" not in load_workbook(out).sheetnames


def test_html_section(tmp_path: Path):
    out = tmp_path / "r.html"
    HTMLReportWriter().write(_report(skipped="network looked down"), out)
    html = out.read_text(encoding="utf-8")

    assert "Offline Channels Removed" in html
    assert "Removed from playlists" in html
    assert "Dead 0" in html and "http://x.com/dead1.m3u8" in html
    assert "after 3 separate checks" in html
    assert "History not updated this run: network looked down" in html


def test_html_caps_the_table_but_says_so(tmp_path: Path):
    out = tmp_path / "r.html"
    HTMLReportWriter().write(_report(removed=250), out)
    html = out.read_text(encoding="utf-8")

    assert "Dead 199" in html and "Dead 200" not in html
    assert "Showing the first 200 of 250" in html


def test_html_omits_the_section_when_not_computed(tmp_path: Path):
    out = tmp_path / "r.html"
    HTMLReportWriter().write(build_probed_report(), out)

    assert "Offline Channels Removed" not in out.read_text(encoding="utf-8")
