"""Unit tests for StreamHealth: the keep / drop / recheck decision."""

import pytest

from iptv_manager.domain.entities.channel import Channel
from iptv_manager.domain.entities.stream_media_info import StreamMediaInfo
from iptv_manager.domain.entities.stream_validation_result import (
    StreamHealth,
    StreamStatus,
    StreamValidationResult,
)
from iptv_manager.domain.value_objects.stream_url import StreamUrl


def _result(status: StreamStatus) -> StreamValidationResult:
    channel = Channel(name="X", url=StreamUrl.parse("http://x.com/a.m3u8"))
    return StreamValidationResult(channel=channel, status=status)


def test_online_is_active():
    assert _result(StreamStatus.ONLINE).health is StreamHealth.ACTIVE


@pytest.mark.parametrize("status", [StreamStatus.OFFLINE, StreamStatus.DNS_ERROR])
def test_conclusively_dead_statuses_are_inactive(status: StreamStatus):
    assert _result(status).health is StreamHealth.INACTIVE


@pytest.mark.parametrize(
    "status",
    [
        StreamStatus.TIMEOUT,
        StreamStatus.SSL_ERROR,
        StreamStatus.GEO_RESTRICTED,
        StreamStatus.ERROR,
    ],
)
def test_inconclusive_statuses_are_recheck_never_inactive(status: StreamStatus):
    """A timeout, a geo-block or a transient error must never read as
    a dead channel."""
    assert _result(status).health is StreamHealth.RECHECK


def test_online_and_readable_by_ffprobe_is_active():
    result = _result(StreamStatus.ONLINE).with_media_info(StreamMediaInfo(resolution="1280x720"))
    assert result.probed is True
    assert result.health is StreamHealth.ACTIVE


def test_online_but_unreadable_by_ffprobe_is_recheck():
    result = _result(StreamStatus.ONLINE).with_media_info(None)
    assert result.probed is True
    assert result.media_info is None
    assert result.health is StreamHealth.RECHECK


def test_online_and_not_probed_stays_active():
    result = _result(StreamStatus.ONLINE)
    assert result.probed is False
    assert result.health is StreamHealth.ACTIVE


def test_with_media_info_does_not_mutate_the_original():
    original = _result(StreamStatus.ONLINE)
    original.with_media_info(StreamMediaInfo(video_codec="h264"))
    assert original.probed is False
    assert original.media_info is None
