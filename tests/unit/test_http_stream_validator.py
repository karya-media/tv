"""Unit tests for infrastructure.validators.http_stream_validator.

All HTTP calls are intercepted with aioresponses - no real network
access is made, and no real IPTV stream is required.
"""

import asyncio

import aiohttp
import pytest
from aiohttp.client_reqrep import ConnectionKey
from aioresponses import aioresponses
from yarl import URL

from iptv_manager.domain.entities.channel import Channel
from iptv_manager.domain.entities.stream_validation_result import StreamStatus
from iptv_manager.domain.value_objects.group_title import GroupTitle
from iptv_manager.domain.value_objects.stream_url import StreamUrl
from iptv_manager.infrastructure.validators.http_stream_validator import HttpStreamValidator

STREAM_URL = "http://provider.example.com/stream/channel1.m3u8"
TS_URL = "http://provider.example.com/live/channel1.ts"
HLS_BODY = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n"
TS_BODY = b"\x47" + b"\x00" * 1023  # MPEG-TS sync byte, then payload


def _channel(url: str = STREAM_URL) -> Channel:
    return Channel(
        name="Test Channel",
        url=StreamUrl.parse(url),
        group_title=GroupTitle.parse("Test"),
    )


def _calls(mocked: aioresponses, url: str = STREAM_URL) -> int:
    return len(mocked.requests.get(("GET", URL(url)), []))


def _connector_error() -> aiohttp.ClientConnectorError:
    key = ConnectionKey(
        host="provider.example.com",
        port=80,
        is_ssl=False,
        ssl=None,
        proxy=None,
        proxy_auth=None,
        proxy_headers_hash=None,
    )
    return aiohttp.ClientConnectorError(key, ConnectionRefusedError())


class TestOnline:
    @pytest.mark.asyncio
    async def test_hls_playlist_is_online(self):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, status=200, body=HLS_BODY, content_type="application/x-mpegurl")
            result = await HttpStreamValidator().validate(_channel())

        assert result.status is StreamStatus.ONLINE
        assert result.http_status == 200
        assert result.response_time_ms is not None
        assert result.error_message is None

    @pytest.mark.asyncio
    async def test_mpeg_ts_stream_is_online(self):
        with aioresponses() as mocked:
            mocked.get(TS_URL, status=200, body=TS_BODY, content_type="video/mp2t")
            result = await HttpStreamValidator().validate(_channel(TS_URL))

        assert result.status is StreamStatus.ONLINE

    @pytest.mark.asyncio
    async def test_hls_with_bom_and_leading_whitespace_is_online(self):
        with aioresponses() as mocked:
            mocked.get(
                STREAM_URL,
                status=200,
                body=b"\xef\xbb\xbf\r\n" + HLS_BODY,
                content_type="application/octet-stream",
            )
            result = await HttpStreamValidator().validate(_channel())

        assert result.status is StreamStatus.ONLINE

    @pytest.mark.asyncio
    async def test_redirect_is_followed_and_recorded(self):
        redirected_url = "http://cdn.example.com/stream/channel1.m3u8"
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, status=302, headers={"Location": redirected_url})
            mocked.get(redirected_url, status=200, body=HLS_BODY, content_type="text/plain")
            result = await HttpStreamValidator().validate(_channel())

        assert result.status is StreamStatus.ONLINE
        assert result.redirected is True
        assert result.final_url == redirected_url


class TestNotARealStream:
    """HTTP 200 alone is not proof of a working stream."""

    @pytest.mark.asyncio
    async def test_html_error_page_with_200_is_offline(self):
        with aioresponses() as mocked:
            mocked.get(TS_URL, status=200, body=b"<html><body>Not found</body></html>",
                       content_type="text/html")
            result = await HttpStreamValidator().validate(_channel(TS_URL))

        assert result.status is StreamStatus.OFFLINE
        assert "HTML" in (result.error_message or "")

    @pytest.mark.asyncio
    async def test_html_body_is_detected_even_with_a_misleading_content_type(self):
        with aioresponses() as mocked:
            mocked.get(TS_URL, status=200, body=b"  <!DOCTYPE html><html></html>",
                       content_type="video/mp2t")
            result = await HttpStreamValidator().validate(_channel(TS_URL))

        assert result.status is StreamStatus.OFFLINE

    @pytest.mark.asyncio
    async def test_json_error_body_with_200_is_offline(self):
        with aioresponses() as mocked:
            mocked.get(TS_URL, status=200, body=b'{"error": "account expired"}',
                       content_type="application/json")
            result = await HttpStreamValidator().validate(_channel(TS_URL))

        assert result.status is StreamStatus.OFFLINE
        assert "JSON" in (result.error_message or "")

    @pytest.mark.asyncio
    async def test_m3u8_url_without_extm3u_header_is_offline(self):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, status=200, body=b"hello this is not a playlist",
                       content_type="text/plain")
            result = await HttpStreamValidator().validate(_channel())

        assert result.status is StreamStatus.OFFLINE
        assert "EXTM3U" in (result.error_message or "")

    @pytest.mark.asyncio
    async def test_empty_body_with_200_is_an_inconclusive_error(self):
        with aioresponses() as mocked:
            mocked.get(TS_URL, status=200, body=b"", content_type="video/mp2t")
            result = await HttpStreamValidator().validate(_channel(TS_URL))

        assert result.status is StreamStatus.ERROR
        assert result.error_message == "empty response body"


class TestStatusCodes:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("code", [404, 410])
    async def test_gone_status_is_offline(self, code: int):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, status=code)
            result = await HttpStreamValidator().validate(_channel())

        assert result.status is StreamStatus.OFFLINE
        assert result.http_status == code

    @pytest.mark.asyncio
    @pytest.mark.parametrize("code", [403, 451])
    async def test_block_status_is_geo_restricted_not_offline(self, code: int):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, status=code)
            result = await HttpStreamValidator().validate(_channel())

        assert result.status is StreamStatus.GEO_RESTRICTED

    @pytest.mark.asyncio
    @pytest.mark.parametrize("code", [401, 429, 500, 502, 503])
    async def test_other_failures_are_inconclusive_errors(self, code: int):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, status=code)
            result = await HttpStreamValidator().validate(_channel())

        assert result.status is StreamStatus.ERROR
        assert result.http_status == code


class TestConnectionFailures:
    @pytest.mark.asyncio
    async def test_connection_refused_is_offline(self):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, exception=_connector_error())
            result = await HttpStreamValidator().validate(_channel())

        assert result.status is StreamStatus.OFFLINE

    @pytest.mark.asyncio
    async def test_timeout_is_reported(self):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, exception=TimeoutError())
            result = await HttpStreamValidator().validate(_channel())

        assert result.status is StreamStatus.TIMEOUT


class TestRetry:
    @pytest.mark.asyncio
    async def test_timeout_is_retried_and_can_recover(self):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, exception=TimeoutError())
            mocked.get(STREAM_URL, status=200, body=HLS_BODY, content_type="text/plain")
            result = await HttpStreamValidator(retries=2).validate(_channel())

            assert _calls(mocked) == 2
        assert result.status is StreamStatus.ONLINE

    @pytest.mark.asyncio
    async def test_server_error_is_retried_and_can_recover(self):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, status=503)
            mocked.get(STREAM_URL, status=200, body=HLS_BODY, content_type="text/plain")
            result = await HttpStreamValidator(retries=2).validate(_channel())

        assert result.status is StreamStatus.ONLINE

    @pytest.mark.asyncio
    @pytest.mark.parametrize("code", [404, 403])
    async def test_conclusive_failures_are_not_retried(self, code: int):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, status=code)
            await HttpStreamValidator(retries=3).validate(_channel())

            assert _calls(mocked) == 1

    @pytest.mark.asyncio
    async def test_connection_refused_is_not_retried(self):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, exception=_connector_error())
            await HttpStreamValidator(retries=3).validate(_channel())

            assert _calls(mocked) == 1

    @pytest.mark.asyncio
    async def test_gives_up_after_the_configured_attempts(self):
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, exception=TimeoutError(), repeat=True)
            result = await HttpStreamValidator(retries=3).validate(_channel())

            assert _calls(mocked) == 3
        assert result.status is StreamStatus.TIMEOUT

    @pytest.mark.asyncio
    async def test_pauses_between_attempts(self, monkeypatch: pytest.MonkeyPatch):
        delays: list[float] = []
        real_sleep = asyncio.sleep

        async def recording_sleep(seconds: float) -> None:
            delays.append(seconds)
            await real_sleep(0)

        monkeypatch.setattr(asyncio, "sleep", recording_sleep)
        with aioresponses() as mocked:
            mocked.get(STREAM_URL, exception=TimeoutError(), repeat=True)
            await HttpStreamValidator(retries=3, retry_delay_seconds=2.5).validate(_channel())

        assert delays == [2.5, 2.5]  # between 3 attempts, not before the first


@pytest.mark.asyncio
async def test_concurrency_limit_is_respected():
    """Sanity check that the semaphore doesn't deadlock when many
    channels are validated at once."""
    channels = [_channel(f"http://provider.example.com/stream/ch{i}.m3u8") for i in range(20)]
    with aioresponses() as mocked:
        for channel in channels:
            mocked.get(str(channel.url), status=200, body=HLS_BODY, content_type="text/plain")
        validator = HttpStreamValidator(retries=1, max_concurrency=5)
        results = await asyncio.gather(*(validator.validate(c) for c in channels))

    assert len(results) == 20
    assert all(r.status is StreamStatus.ONLINE for r in results)
