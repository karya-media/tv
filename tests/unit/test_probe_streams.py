"""Unit tests for application.use_cases.probe_streams, using a
hand-written fake analyzer (no ffprobe binary, no subprocess)."""

import asyncio

import pytest

from iptv_manager.application.use_cases.probe_streams import ProbeStreamsUseCase
from iptv_manager.application.use_cases.validate_streams import StreamValidationSummary
from iptv_manager.domain.entities.channel import Channel
from iptv_manager.domain.entities.stream_media_info import StreamMediaInfo
from iptv_manager.domain.entities.stream_validation_result import (
    StreamHealth,
    StreamStatus,
    StreamValidationResult,
)
from iptv_manager.domain.value_objects.stream_url import StreamUrl

GOOD = StreamMediaInfo(resolution="1920x1080", video_codec="h264", audio_codec="aac")


def _url(name: str) -> str:
    return f"http://x.com/{name}.m3u8"


def _result(name: str, status: StreamStatus = StreamStatus.ONLINE) -> StreamValidationResult:
    channel = Channel(name=name, url=StreamUrl.parse(_url(name)))
    return StreamValidationResult(channel=channel, status=status)


class FakeAnalyzer:
    """Returns GOOD for URLs containing 'good', None for 'bad', raises
    for 'boom', and hangs forever for 'hang'. Records what it was asked."""

    def __init__(self, empty_for: str | None = None) -> None:
        self.calls: list[str] = []
        self._empty_for = empty_for

    async def analyze(self, stream_url: str) -> StreamMediaInfo | None:
        self.calls.append(stream_url)
        if "boom" in stream_url:
            raise FileNotFoundError("ffprobe")
        if "hang" in stream_url:
            await asyncio.Event().wait()
        if self._empty_for and self._empty_for in stream_url:
            return StreamMediaInfo()
        return GOOD if "good" in stream_url else None


def _summary(*names: str) -> StreamValidationSummary:
    return StreamValidationSummary(results=[_result(n) for n in names])


@pytest.mark.asyncio
async def test_records_media_info_for_a_readable_stream():
    out = await ProbeStreamsUseCase(FakeAnalyzer()).execute(_summary("good1"), limit=10)

    assert out.results[0].media_info == GOOD
    assert out.results[0].probed is True
    assert out.results[0].health is StreamHealth.ACTIVE
    assert (out.probed_count, out.readable_count) == (1, 1)


@pytest.mark.asyncio
async def test_unreadable_stream_becomes_recheck_not_dead():
    out = await ProbeStreamsUseCase(FakeAnalyzer()).execute(_summary("bad1"), limit=10)

    assert out.results[0].probed is True
    assert out.results[0].media_info is None
    assert out.results[0].health is StreamHealth.RECHECK
    assert out.results[0].status is StreamStatus.ONLINE  # HTTP verdict untouched


@pytest.mark.asyncio
async def test_empty_media_info_counts_as_unreadable():
    analyzer = FakeAnalyzer(empty_for="good1")
    out = await ProbeStreamsUseCase(analyzer).execute(_summary("good1"), limit=10)

    assert out.results[0].media_info is None
    assert out.results[0].health is StreamHealth.RECHECK


@pytest.mark.asyncio
async def test_only_online_streams_are_probed():
    summary = StreamValidationSummary(
        results=[_result("good1"), _result("good2", StreamStatus.OFFLINE)]
    )
    analyzer = FakeAnalyzer()
    out = await ProbeStreamsUseCase(analyzer).execute(summary, limit=10)

    assert analyzer.calls == [_url("good1")]
    assert out.results[1].probed is False


@pytest.mark.asyncio
async def test_already_probed_streams_are_not_probed_again():
    first = await ProbeStreamsUseCase(FakeAnalyzer()).execute(_summary("good1"), limit=10)
    analyzer = FakeAnalyzer()
    await ProbeStreamsUseCase(analyzer).execute(first, limit=10)

    assert analyzer.calls == []


@pytest.mark.asyncio
async def test_a_probe_that_cannot_run_leaves_the_result_untouched():
    """A missing ffprobe binary is the environment's fault, not
    evidence against the stream - and must not stop other probes."""
    out = await ProbeStreamsUseCase(FakeAnalyzer()).execute(_summary("boom1", "good1"), limit=10)

    assert out.results[0].probed is False
    assert out.results[0].health is StreamHealth.ACTIVE
    assert out.results[1].probed is True


@pytest.mark.asyncio
async def test_limit_caps_how_many_streams_are_probed():
    analyzer = FakeAnalyzer()
    out = await ProbeStreamsUseCase(analyzer).execute(
        _summary("good1", "good2", "good3", "good4"), limit=2
    )

    assert len(analyzer.calls) == 2
    assert out.probed_count == 2


@pytest.mark.asyncio
async def test_priority_urls_are_probed_first_within_the_limit():
    analyzer = FakeAnalyzer()
    out = await ProbeStreamsUseCase(analyzer).execute(
        _summary("good1", "good2", "good3"), limit=1, priority_urls={_url("good3")}
    )

    assert analyzer.calls == [_url("good3")]
    assert [r.probed for r in out.results] == [False, False, True]


@pytest.mark.asyncio
async def test_limit_zero_disables_probing_entirely():
    summary = _summary("good1")
    analyzer = FakeAnalyzer()
    out = await ProbeStreamsUseCase(analyzer).execute(summary, limit=0)

    assert out is summary
    assert analyzer.calls == []


@pytest.mark.asyncio
async def test_deadline_gives_up_on_slow_probes_without_a_verdict():
    out = await ProbeStreamsUseCase(FakeAnalyzer()).execute(
        _summary("hang1", "good1"), limit=10, deadline_seconds=0.1
    )

    assert out.results[0].probed is False  # ran out of time: no verdict
    assert out.results[1].probed is True


@pytest.mark.asyncio
async def test_input_summary_is_not_modified():
    summary = _summary("good1")
    await ProbeStreamsUseCase(FakeAnalyzer()).execute(summary, limit=10)

    assert summary.results[0].probed is False
    assert summary.results[0].media_info is None
