"""Integration tests: dead channels are removed from every published
bundle, but only on solid evidence, and they come back by themselves.

Streams are faked (no network): each channel's status is looked up in a
dict the test can change between runs, so "run the pipeline three
times, with this channel dead each time" is just three CLI invocations.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import iptv_manager.interfaces.cli.main as cli_main
from iptv_manager.config.settings import Settings, get_settings
from iptv_manager.domain.entities.stream_validation_result import (
    StreamStatus,
    StreamValidationResult,
)

runner = CliRunner()

ALIVE = "http://example.com/alive.m3u8"
FLAKY = "http://example.com/flaky.m3u8"
DEAD = "http://example.com/dead.m3u8"

LIVE_M3U = (
    "#EXTM3U\n"
    f'#EXTINF:-1 group-title="Sports",Alive\n{ALIVE}\n'
    f'#EXTINF:-1 group-title="Sports",Flaky\n{FLAKY}\n'
    f'#EXTINF:-1 group-title="Gone",Dead\n{DEAD}\n'
)
BUNDLES = "all=*\nsports=group:Sports\ndeadonly=group:Gone\nbystem=live\n"


class FakeStatusValidator:
    def __init__(self, statuses: dict[str, StreamStatus]) -> None:
        self.statuses = statuses

    async def validate(self, channel):
        status = self.statuses.get(str(channel.url), StreamStatus.ONLINE)
        return StreamValidationResult(channel=channel, status=status)


class Env:
    def __init__(self, root: Path, statuses: dict[str, StreamStatus]) -> None:
        self.root = root
        self.statuses = statuses

    def report(self, *extra: str):
        return runner.invoke(
            cli_main.app, ["report", "--skip-logos", "--formats", "json", *extra]
        )

    def bundle(self, name: str) -> str:
        return (self.root / "data" / "master" / f"{name}.m3u").read_text(encoding="utf-8")

    @property
    def history_path(self) -> Path:
        return self.root / "data" / "validation_history.json"

    def history(self) -> dict:
        return json.loads(self.history_path.read_text(encoding="utf-8"))["entries"]


@pytest.fixture
def make_env(tmp_path: Path, monkeypatch):
    def factory(*, channels: str = LIVE_M3U, **settings_overrides) -> Env:
        get_settings.cache_clear()
        settings = Settings(
            project_root=tmp_path,
            github_repository=None,
            ffprobe_max_streams=0,
            **{"quarantine_min_interval_minutes": 0, **settings_overrides},
        )
        settings.ensure_directories()
        (settings.categories_path / "live.m3u").write_text(channels, encoding="utf-8")
        (tmp_path / "data" / "playlists.txt").write_text(BUNDLES, encoding="utf-8")
        statuses: dict[str, StreamStatus] = {}
        monkeypatch.setattr(cli_main, "get_settings", lambda: settings)
        monkeypatch.setattr(
            cli_main, "HttpStreamValidator", lambda **_kw: FakeStatusValidator(statuses)
        )
        return Env(tmp_path, statuses)

    yield factory
    get_settings.cache_clear()


def test_dead_channel_is_removed_from_every_bundle_after_three_dead_runs(make_env):
    env = make_env()
    env.statuses[DEAD] = StreamStatus.OFFLINE

    for _ in range(2):  # strikes 1 and 2: still published everywhere
        assert env.report().exit_code == 0
        for bundle in ("all", "sports", "deadonly", "bystem"):
            assert DEAD in env.bundle(bundle) or bundle == "sports"
    result = env.report()  # strike 3

    assert result.exit_code == 0, result.output
    assert "Quarantine: 1 offline channel(s) removed from playlists" in result.output
    for bundle in ("all", "deadonly", "bystem"):
        assert DEAD not in env.bundle(bundle)
    assert ALIVE in env.bundle("all") and ALIVE in env.bundle("bystem")
    assert env.history()[DEAD]["strikes"] == 3


def test_timeouts_and_geo_blocks_never_remove_a_channel(make_env):
    env = make_env()
    env.statuses[FLAKY] = StreamStatus.TIMEOUT
    env.statuses[ALIVE] = StreamStatus.GEO_RESTRICTED

    for _ in range(6):
        assert env.report().exit_code == 0

    assert FLAKY in env.bundle("all") and ALIVE in env.bundle("all")
    assert not env.history_path.exists() or env.history() == {}


def test_a_dead_channel_comes_back_as_soon_as_it_works(make_env):
    env = make_env()
    env.statuses[DEAD] = StreamStatus.OFFLINE
    for _ in range(3):
        env.report()
    assert DEAD not in env.bundle("all")

    env.statuses[DEAD] = StreamStatus.ONLINE
    result = env.report()

    assert "1 recovered" in result.output
    assert DEAD in env.bundle("all") and DEAD in env.bundle("deadonly")
    assert env.history() == {}


def test_runs_too_close_together_do_not_add_up(make_env):
    env = make_env(quarantine_min_interval_minutes=60)
    env.statuses[DEAD] = StreamStatus.OFFLINE

    for _ in range(5):  # five runs within a few milliseconds
        env.report()

    assert DEAD in env.bundle("all")
    assert env.history()[DEAD]["strikes"] == 1


def test_a_bundle_whose_channels_are_all_dead_is_emptied_not_left_stale(make_env):
    env = make_env()
    env.statuses[DEAD] = StreamStatus.OFFLINE
    env.report()
    assert DEAD in env.bundle("deadonly")

    for _ in range(2):
        env.report()

    emptied = env.bundle("deadonly")
    assert emptied.startswith("#EXTM3U")
    assert "#EXTINF" not in emptied


def test_channel_numbers_stay_contiguous_after_removal(make_env):
    env = make_env()
    env.statuses[ALIVE] = StreamStatus.OFFLINE
    for _ in range(3):
        env.report()

    numbers = [
        int(line.split('tvg-chno="')[1].split('"')[0])
        for line in env.bundle("all").splitlines()
        if line.startswith("#EXTINF")
    ]
    assert numbers == list(range(1, len(numbers) + 1))
    assert len(numbers) == 2


def test_skip_streams_keeps_confirmed_dead_channels_out_without_touching_history(make_env):
    env = make_env()
    env.statuses[DEAD] = StreamStatus.OFFLINE
    for _ in range(3):
        env.report()
    before = env.history_path.read_text(encoding="utf-8")

    result = env.report("--skip-streams")

    assert result.exit_code == 0, result.output
    assert DEAD not in env.bundle("all")
    assert env.history_path.read_text(encoding="utf-8") == before


def test_merge_command_also_honours_the_quarantine(make_env):
    env = make_env()
    env.statuses[DEAD] = StreamStatus.OFFLINE
    for _ in range(3):
        env.report()

    assert runner.invoke(cli_main.app, ["merge"]).exit_code == 0

    assert DEAD not in env.bundle("all")


def test_history_file_stops_changing_once_a_channel_is_quarantined(make_env):
    env = make_env()
    env.statuses[DEAD] = StreamStatus.OFFLINE
    for _ in range(3):
        env.report()
    settled = env.history_path.read_text(encoding="utf-8")

    for _ in range(3):
        env.report()

    assert env.history_path.read_text(encoding="utf-8") == settled


def test_a_run_where_nearly_everything_fails_is_ignored(make_env):
    """If the validator's own network is down, every channel looks
    dead - that must not purge the playlist."""
    many = "#EXTM3U\n" + "".join(
        f'#EXTINF:-1 group-title="Sports",Chan{i}\nhttp://example.com/c{i}.m3u8\n'
        for i in range(60)
    )
    env = make_env(channels=many)
    for i in range(1, 60):
        env.statuses[f"http://example.com/c{i}.m3u8"] = StreamStatus.OFFLINE

    for _ in range(4):
        result = env.report()

    assert "quarantine not updated" in result.output
    assert env.bundle("all").count("#EXTINF") == 60
    assert not env.history_path.exists() or env.history() == {}


def test_strikes_zero_turns_removal_off_entirely(make_env):
    env = make_env(quarantine_strikes=0)
    env.statuses[DEAD] = StreamStatus.OFFLINE

    for _ in range(5):
        result = env.report()

    assert "Quarantine" not in result.output
    assert DEAD in env.bundle("all")
    assert not env.history_path.exists()


def test_unreadable_history_file_is_ignored_not_fatal(make_env):
    env = make_env()
    env.history_path.write_text("this is not json", encoding="utf-8")
    env.statuses[DEAD] = StreamStatus.OFFLINE

    result = env.report()

    assert result.exit_code == 0, result.output
    assert "ignoring" in result.output
    assert DEAD in env.bundle("all")  # nothing removed on bad data


class TestExemptions:
    """Channels whose failures from GitHub's servers prove nothing."""

    GEO = "http://geo.example.com/kompas.m3u8"
    CDN = "http://cdn.provider.example.org/x.m3u8"
    NAMED = "http://named.example.net/m.m3u8"
    PLAIN = "http://plain.example.com/p.m3u8"
    M3U = (
        "#EXTM3U\n"
        f'#EXTINF:-1 group-title="Sports",Alive\n{ALIVE}\n'
        f'#EXTINF:-1 group-title="News",Kompas TV [Geo-blocked]\n{GEO}\n'
        f'#EXTINF:-1 group-title="News",Provider Channel\n{CDN}\n'
        f'#EXTINF:-1 group-title="News",Metro TV HD\n{NAMED}\n'
        f'#EXTINF:-1 group-title="News",Plain Dead\n{PLAIN}\n'
    )

    def _kill_all_but_alive(self, env: Env) -> None:
        for url in (self.GEO, self.CDN, self.NAMED, self.PLAIN):
            env.statuses[url] = StreamStatus.DNS_ERROR

    def test_geo_tagged_channels_are_never_removed(self, make_env):
        env = make_env(channels=self.M3U)
        self._kill_all_but_alive(env)

        for _ in range(5):
            assert env.report().exit_code == 0

        assert self.GEO in env.bundle("all")
        assert self.GEO not in env.history()
        assert self.PLAIN not in env.bundle("all")  # an ordinary dead channel still goes

    def test_hosts_and_names_listed_in_the_file_are_never_removed(self, make_env):
        env = make_env(channels=self.M3U)
        (env.root / "data" / "quarantine_exempt.txt").write_text(
            "# provider that blocks datacenters\nhost:*.provider.example.org\nname:metro tv hd\n",
            encoding="utf-8",
        )
        self._kill_all_but_alive(env)

        for _ in range(5):
            env.report()

        everything = env.bundle("all")
        assert self.CDN in everything and self.NAMED in everything
        assert self.PLAIN not in everything
        assert set(env.history()) == {self.PLAIN}

    def test_a_channel_removed_earlier_returns_as_soon_as_it_is_exempted(self, make_env):
        env = make_env(channels=self.M3U)
        env.statuses[self.CDN] = StreamStatus.DNS_ERROR
        for _ in range(3):
            env.report()
        assert self.CDN not in env.bundle("all")

        (env.root / "data" / "quarantine_exempt.txt").write_text(
            "host:cdn.provider.example.org\n", encoding="utf-8"
        )

        # `merge` has no new validation results; it just re-reads the history,
        # and must already respect the new exemption.
        assert runner.invoke(cli_main.app, ["merge"]).exit_code == 0
        assert self.CDN in env.bundle("all")

        # The next full run also clears the stale record.
        env.report()
        assert self.CDN not in env.history()
        assert self.CDN in env.bundle("all")

    def test_a_malformed_exemptions_file_is_ignored_with_a_warning(self, make_env):
        env = make_env(channels=self.M3U)
        (env.root / "data" / "quarantine_exempt.txt").write_text(
            "this line is not valid\n", encoding="utf-8"
        )
        self._kill_all_but_alive(env)

        for _ in range(3):
            result = env.report()

        assert result.exit_code == 0, result.output
        assert "ignoring" in result.output
        assert self.GEO in env.bundle("all")  # the built-in geo rule still protects it
        assert self.PLAIN not in env.bundle("all")
