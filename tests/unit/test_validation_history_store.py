"""Unit tests for the JSON validation-history store and the exclude use case."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from iptv_manager.application.use_cases.exclude_channels import ExcludeChannelsUseCase
from iptv_manager.domain.entities.channel import Channel
from iptv_manager.domain.entities.playlist import Playlist
from iptv_manager.domain.entities.validation_history import HistoryEntry, ValidationHistory
from iptv_manager.domain.value_objects.stream_url import StreamUrl
from iptv_manager.infrastructure.repositories.validation_history_store import (
    ValidationHistoryError,
    load_validation_history,
    save_validation_history,
)

T = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def _history() -> ValidationHistory:
    return ValidationHistory(
        entries={
            "http://x.com/b.m3u8": HistoryEntry("Bé 📺", 3, "offline", T, T),
            "http://x.com/a.m3u8": HistoryEntry("A", 1, "dns_error", T, T),
        }
    )


class TestStore:
    def test_missing_file_is_an_empty_history(self, tmp_path: Path):
        assert load_validation_history(tmp_path / "none.json").entries == {}

    def test_round_trip(self, tmp_path: Path):
        path = tmp_path / "h.json"
        save_validation_history(_history(), path)

        assert load_validation_history(path) == _history()

    def test_saving_identical_content_does_not_rewrite(self, tmp_path: Path):
        path = tmp_path / "h.json"
        assert save_validation_history(_history(), path) is True
        assert save_validation_history(_history(), path) is False

    def test_a_change_is_written(self, tmp_path: Path):
        path = tmp_path / "h.json"
        save_validation_history(_history(), path)

        assert save_validation_history(ValidationHistory(), path) is True

    def test_output_is_stable_regardless_of_insertion_order(self, tmp_path: Path):
        a, b = tmp_path / "a.json", tmp_path / "b.json"
        save_validation_history(_history(), a)
        reverse = ValidationHistory(entries=dict(reversed(list(_history().entries.items()))))
        save_validation_history(reverse, b)

        assert a.read_text(encoding="utf-8") == b.read_text(encoding="utf-8")

    def test_no_temp_file_is_left_behind(self, tmp_path: Path):
        save_validation_history(_history(), tmp_path / "h.json")
        assert [p.name for p in tmp_path.iterdir()] == ["h.json"]

    def test_creates_missing_parent_directories(self, tmp_path: Path):
        path = tmp_path / "data" / "h.json"
        save_validation_history(_history(), path)
        assert path.exists()

    @pytest.mark.parametrize(
        "content",
        [
            "not json",
            '{"version": 99, "entries": {}}',
            '{"version": 1}',
            '{"version": 1, "entries": {"u": {}}}',
        ],
    )
    def test_unreadable_files_raise_a_clear_error(self, tmp_path: Path, content: str):
        path = tmp_path / "h.json"
        path.write_text(content, encoding="utf-8")

        with pytest.raises(ValidationHistoryError):
            load_validation_history(path)


class TestQuarantinedUrls:
    def test_threshold_selects_entries(self):
        assert _history().quarantined_urls(3) == {"http://x.com/b.m3u8"}
        assert _history().quarantined_urls(1) == {"http://x.com/a.m3u8", "http://x.com/b.m3u8"}

    def test_zero_threshold_means_off(self):
        assert _history().quarantined_urls(0) == set()


class TestExcludeChannels:
    def _playlist(self) -> Playlist:
        channels = [Channel(name=n, url=StreamUrl.parse(f"http://x.com/{n}.m3u8")) for n in "abc"]
        return Playlist(name="p", channels=channels, epg_url="http://e.com/epg.xml")

    def test_removes_the_given_urls_and_keeps_order(self):
        out = ExcludeChannelsUseCase().execute(self._playlist(), {"http://x.com/b.m3u8"})
        assert [c.name for c in out] == ["a", "c"]

    def test_nothing_to_exclude_returns_the_same_playlist(self):
        playlist = self._playlist()
        assert ExcludeChannelsUseCase().execute(playlist, set()) is playlist

    def test_does_not_mutate_the_input_and_keeps_epg_url(self):
        playlist = self._playlist()
        out = ExcludeChannelsUseCase().execute(playlist, {"http://x.com/a.m3u8"})

        assert len(playlist) == 3
        assert out.epg_url == "http://e.com/epg.xml"
