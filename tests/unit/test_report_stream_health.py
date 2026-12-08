"""Health and FFprobe information in every report format."""

import csv
import json
from pathlib import Path

from openpyxl import load_workbook

from iptv_manager.infrastructure.reports.csv_report_writer import CSVReportWriter
from iptv_manager.infrastructure.reports.excel_report_writer import ExcelReportWriter
from iptv_manager.infrastructure.reports.html_report_writer import HTMLReportWriter
from iptv_manager.infrastructure.reports.json_report_writer import JSONReportWriter
from tests.unit.report_test_helpers import build_full_report, build_probed_report


def _json(tmp_path: Path) -> dict:
    out = tmp_path / "r.json"
    JSONReportWriter().write(build_probed_report(), out)
    return json.loads(out.read_text(encoding="utf-8"))


def test_json_summary_counts(tmp_path: Path):
    streams = _json(tmp_path)["streams"]

    assert streams["timeout"] == 1
    assert streams["geo_restricted"] == 1
    # Readable + Unprobed are active; Garbled (HTTP ok, FFprobe failed),
    # Slow and Blocked need a recheck; only Dead is truly inactive.
    assert streams["health"] == {"active": 2, "inactive": 1, "recheck": 3}
    assert streams["ffprobe"] == {"probed": 2, "readable": 1}


def test_json_per_stream_fields(tmp_path: Path):
    by_name = {r["channel"]["name"]: r for r in _json(tmp_path)["streams"]["results"]}

    assert by_name["Readable"]["health"] == "active"
    assert by_name["Readable"]["ffprobe"] == "readable"
    assert by_name["Readable"]["media_info"]["resolution"] == "1920x1080"
    assert by_name["Garbled"]["ffprobe"] == "unreadable"
    assert by_name["Garbled"]["health"] == "recheck"
    assert by_name["Garbled"]["media_info"] is None
    assert by_name["Unprobed"]["ffprobe"] == "not_probed"
    assert by_name["Dead"]["health"] == "inactive"


def test_csv_has_health_and_media_columns(tmp_path: Path):
    out = tmp_path / "r.csv"
    CSVReportWriter().write(build_probed_report(), out)
    with out.open(encoding="utf-8") as f:
        rows = {r["name"]: r for r in csv.DictReader(f)}

    assert rows["Readable"]["health"] == "active"
    assert rows["Readable"]["ffprobe"] == "readable"
    assert rows["Readable"]["resolution"] == "1920x1080"
    assert rows["Readable"]["video_codec"] == "h264"
    assert rows["Readable"]["audio_codec"] == "aac"
    assert rows["Garbled"]["ffprobe"] == "unreadable"
    assert rows["Dead"]["health"] == "inactive"
    assert rows["Dead"]["resolution"] == ""


def test_csv_keeps_the_original_columns_first(tmp_path: Path):
    out = tmp_path / "r.csv"
    CSVReportWriter().write(build_probed_report(), out)
    header = out.read_text(encoding="utf-8").splitlines()[0].split(",")

    assert header[:8] == [
        "name", "group_title", "tvg_id", "url", "stream_status",
        "http_status", "response_time_ms", "logo_status",
    ]  # fmt: skip


def test_csv_without_stream_results_leaves_new_columns_blank(tmp_path: Path):
    out = tmp_path / "r.csv"
    report = build_full_report()
    report.stream_summary = None
    CSVReportWriter().write(report, out)
    with out.open(encoding="utf-8") as f:
        first = next(csv.DictReader(f))

    assert first["health"] == "" and first["ffprobe"] == ""


def test_xlsx_summary_and_streams_sheet(tmp_path: Path):
    out = tmp_path / "r.xlsx"
    ExcelReportWriter().write(build_probed_report(), out)
    wb = load_workbook(out)

    summary = {row[0].value: row[1].value for row in wb["Summary"].iter_rows() if row[0].value}
    assert summary["Timeout"] == 1
    assert summary["Geo restricted"] == 1
    assert (summary["Active"], summary["Inactive"], summary["Needs recheck"]) == (2, 1, 3)
    assert (summary["FFprobe probed"], summary["FFprobe readable"]) == (2, 1)

    rows = list(wb["Streams"].iter_rows(values_only=True))
    assert rows[0][-5:] == ("Health", "FFprobe", "Resolution", "Video Codec", "Audio Codec")
    readable = next(r for r in rows[1:] if r[0] == "Readable")
    assert readable[-5:] == ("active", "readable", "1920x1080", "h264", "aac")


def test_html_shows_health_and_ffprobe(tmp_path: Path):
    out = tmp_path / "r.html"
    HTMLReportWriter().write(build_probed_report(), out)
    html = out.read_text(encoding="utf-8")

    for label in ("FFprobe probed", "FFprobe readable", "Needs recheck", "Geo restricted"):
        assert label in html
    assert 'class="badge readable"' in html
    assert 'class="badge unreadable"' in html
    assert 'class="badge recheck"' in html
    assert "1920x1080 h264 / aac" in html
