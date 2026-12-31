"""Unit tests for the quarantine rules in UpdateValidationHistoryUseCase."""

from datetime import UTC, datetime, timedelta

from iptv_manager.application.use_cases.update_validation_history import (
    QuarantinePolicy,
    UpdateValidationHistoryUseCase,
)
from iptv_manager.domain.entities.channel import Channel
from iptv_manager.domain.entities.quarantine_exemptions import QuarantineExemptions
from iptv_manager.domain.entities.stream_validation_result import (
    StreamStatus,
    StreamValidationResult,
)
from iptv_manager.domain.entities.validation_history import ValidationHistory
from iptv_manager.domain.value_objects.stream_url import StreamUrl

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
POLICY = QuarantinePolicy(strikes=3, min_interval=timedelta(minutes=60), guard_min_sample=50)
URL = "http://x.com/a.m3u8"


def _result(status: StreamStatus, url: str = URL, name: str = "A") -> StreamValidationResult:
    channel = Channel(name=name, url=StreamUrl.parse(url))
    return StreamValidationResult(channel=channel, status=status)


def _run(history, results, at, policy=POLICY):
    return UpdateValidationHistoryUseCase().execute(history, results, now=at, policy=policy)


def _strikes(history: ValidationHistory, url: str = URL) -> int:
    return history.entries[url].strikes if url in history.entries else 0


def test_first_dead_check_is_one_strike_not_a_removal():
    update = _run(ValidationHistory(), [_result(StreamStatus.OFFLINE)], T0)

    assert _strikes(update.history) == 1
    assert update.history.quarantined_urls(3) == set()
    assert update.newly_quarantined == []


def test_removed_only_after_three_separate_dead_checks():
    history = ValidationHistory()
    for i in range(3):
        update = _run(history, [_result(StreamStatus.OFFLINE)], T0 + i * 2 * HOUR)
        history = update.history

    assert _strikes(history) == 3
    assert history.quarantined_urls(3) == {URL}
    assert update.newly_quarantined == [URL]  # reported on the run that crossed the line


def test_checks_too_close_together_count_as_one():
    history = ValidationHistory()
    for minutes in (0, 5, 20, 40):  # four runs inside one hour
        at = T0 + timedelta(minutes=minutes)
        history = _run(history, [_result(StreamStatus.OFFLINE)], at).history

    assert _strikes(history) == 1


def test_dns_error_counts_like_offline():
    update = _run(ValidationHistory(), [_result(StreamStatus.DNS_ERROR)], T0)
    assert _strikes(update.history) == 1


def test_inconclusive_results_neither_add_nor_clear_strikes():
    history = _run(ValidationHistory(), [_result(StreamStatus.OFFLINE)], T0).history

    for status in (
        StreamStatus.TIMEOUT,
        StreamStatus.GEO_RESTRICTED,
        StreamStatus.SSL_ERROR,
        StreamStatus.ERROR,
    ):
        history = _run(history, [_result(status)], T0 + 5 * HOUR).history

    assert _strikes(history) == 1


def test_inconclusive_result_never_creates_an_entry():
    update = _run(ValidationHistory(), [_result(StreamStatus.TIMEOUT)], T0)
    assert update.history.entries == {}


def test_online_but_unreadable_by_ffprobe_is_inconclusive():
    unreadable = _result(StreamStatus.ONLINE).with_media_info(None)
    history = _run(ValidationHistory(), [_result(StreamStatus.OFFLINE)], T0).history
    history = _run(history, [unreadable], T0 + 5 * HOUR).history

    assert _strikes(history) == 1


def test_one_active_check_clears_the_record():
    history = _run(ValidationHistory(), [_result(StreamStatus.OFFLINE)], T0).history
    update = _run(history, [_result(StreamStatus.ONLINE)], T0 + 5 * HOUR)

    assert update.history.entries == {}
    assert update.recovered == []  # it was never removed, so nothing "recovered"


def test_a_quarantined_channel_recovers_automatically():
    history = ValidationHistory()
    for i in range(3):
        history = _run(history, [_result(StreamStatus.OFFLINE)], T0 + i * 2 * HOUR).history
    assert history.quarantined_urls(3) == {URL}

    update = _run(history, [_result(StreamStatus.ONLINE)], T0 + 10 * HOUR)

    assert update.history.quarantined_urls(3) == set()
    assert update.recovered == [URL]


def test_strikes_stop_at_the_threshold_and_the_record_stops_changing():
    history = ValidationHistory()
    for i in range(3):
        history = _run(history, [_result(StreamStatus.OFFLINE)], T0 + i * 2 * HOUR).history
    before = history.entries[URL]

    later = _run(history, [_result(StreamStatus.OFFLINE)], T0 + 20 * HOUR)

    assert later.history.entries[URL] == before  # no churn for an already-dead channel
    assert later.newly_quarantined == []


def test_status_change_within_the_interval_is_recorded_without_a_new_strike():
    history = _run(ValidationHistory(), [_result(StreamStatus.OFFLINE)], T0).history
    update = _run(history, [_result(StreamStatus.DNS_ERROR)], T0 + timedelta(minutes=10))

    assert update.history.entries[URL].strikes == 1
    assert update.history.entries[URL].last_status == "dns_error"


def test_strike_threshold_of_one_removes_immediately():
    policy = QuarantinePolicy(strikes=1)
    update = _run(ValidationHistory(), [_result(StreamStatus.OFFLINE)], T0, policy)

    assert update.newly_quarantined == [URL]


def test_strikes_zero_disables_everything():
    history = ValidationHistory()
    update = _run(history, [_result(StreamStatus.OFFLINE)], T0, QuarantinePolicy(strikes=0))

    assert update.history is history
    assert update.history.quarantined_urls(0) == set()


def test_channels_gone_from_the_sources_are_forgotten():
    history = _run(ValidationHistory(), [_result(StreamStatus.OFFLINE)], T0).history
    other = _result(StreamStatus.ONLINE, url="http://x.com/other.m3u8", name="B")
    update = _run(history, [other], T0 + 5 * HOUR)

    assert update.history.entries == {}


class TestNetworkOutageGuard:
    def _population(self, active: int, dead: int) -> list[StreamValidationResult]:
        online = [
            _result(StreamStatus.ONLINE, f"http://x.com/on{i}.m3u8", f"on{i}")
            for i in range(active)
        ]
        offline = [
            _result(StreamStatus.OFFLINE, f"http://x.com/off{i}.m3u8", f"off{i}")
            for i in range(dead)
        ]
        return online + offline

    def test_a_run_where_almost_nothing_works_is_ignored(self):
        history = ValidationHistory()
        update = _run(history, self._population(active=1, dead=99), T0)

        assert update.skipped_reason is not None
        assert update.history is history
        assert update.newly_quarantined == []

    def test_a_normal_mixed_run_is_processed(self):
        update = _run(ValidationHistory(), self._population(active=40, dead=60), T0)

        assert update.skipped_reason is None
        assert len(update.history.entries) == 60

    def test_small_samples_are_not_guarded(self):
        # Below guard_min_sample the ratio means nothing.
        update = _run(ValidationHistory(), self._population(active=0, dead=3), T0)

        assert update.skipped_reason is None
        assert len(update.history.entries) == 3


class TestExemptions:
    def _exempt_run(self, history, results, at, exemptions):
        return UpdateValidationHistoryUseCase().execute(
            history, results, now=at, policy=POLICY, exemptions=exemptions
        )

    def test_an_exempt_channel_never_gets_a_strike(self):
        exemptions = QuarantineExemptions(names=frozenset({"a"}))
        history = ValidationHistory()
        for i in range(6):
            update = self._exempt_run(
                history, [_result(StreamStatus.OFFLINE)], T0 + i * 2 * HOUR, exemptions
            )
            history = update.history

        assert history.entries == {}
        assert update.newly_quarantined == []

    def test_a_geo_tagged_channel_is_exempt_by_default(self):
        tagged = _result(StreamStatus.DNS_ERROR, name="Kompas TV [Geo-blocked]")
        update = self._exempt_run(ValidationHistory(), [tagged], T0, QuarantineExemptions())

        assert update.history.entries == {}

    def test_an_existing_record_is_dropped_once_the_channel_becomes_exempt(self):
        history = ValidationHistory()
        for i in range(3):
            history = _run(history, [_result(StreamStatus.OFFLINE)], T0 + i * 2 * HOUR).history
        assert history.quarantined_urls(3) == {URL}

        update = self._exempt_run(
            history,
            [_result(StreamStatus.OFFLINE)],
            T0 + 10 * HOUR,
            QuarantineExemptions(hosts=frozenset({"x.com"})),
        )

        assert update.history.entries == {}

    def test_other_channels_are_still_tracked(self):
        other = _result(StreamStatus.OFFLINE, url="http://y.com/b.m3u8", name="B")
        update = self._exempt_run(
            ValidationHistory(),
            [_result(StreamStatus.OFFLINE), other],
            T0,
            QuarantineExemptions(hosts=frozenset({"x.com"})),
        )

        assert list(update.history.entries) == ["http://y.com/b.m3u8"]
