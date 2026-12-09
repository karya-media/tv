"""HTTP-based stream validator.

A 200 status code alone proves nothing for IPTV: dead providers
routinely answer 200 with an HTML error page, an empty body, or a JSON
error message. So this validator always issues a GET and reads the
first chunk of the body (never draining a live feed - one small read,
then the connection is closed), and only reports ONLINE when that
chunk looks like an actual stream:

- the body is non-empty (no data within the timeout is a TIMEOUT, not
  success - a server that sends headers and then nothing is not a
  working stream);
- it is not an HTML page or a JSON document (an error page served with
  status 200);
- for HLS (".m3u8" URLs or an mpegurl content-type) it starts with
  "#EXTM3U".

Failures are classified by how conclusive they are. 404/410 mean the
stream is gone (OFFLINE); 403/451 are blocks that say nothing about
whether the stream works elsewhere (GEO_RESTRICTED); timeouts and
5xx/429-style errors are probably temporary (TIMEOUT / ERROR). Only
that last, transient group is retried, after a pause, instead of
hammering a struggling server immediately.

Response time is measured to the first byte of a successful response,
since "full body" is meaningless for a stream.
"""

from __future__ import annotations

import asyncio
import ssl
import time
from urllib.parse import urlparse

import aiohttp

from iptv_manager.domain.entities.channel import Channel
from iptv_manager.domain.entities.stream_validation_result import (
    StreamStatus,
    StreamValidationResult,
)

# Blocks that don't say whether the stream works from somewhere else:
# 403 (often how providers geo-fence) and 451 (unavailable for legal
# reasons).
_GEO_RESTRICTED_STATUSES = frozenset({403, 451})

# The server is telling us the stream does not exist (anymore).
_GONE_STATUSES = frozenset({404, 410})

# Only these are worth retrying - everything else is conclusive.
_TRANSIENT_STATUSES = frozenset({StreamStatus.TIMEOUT, StreamStatus.ERROR})

_PROBE_CHUNK_BYTES = 1024
_BOM_AND_WHITESPACE = b"\xef\xbb\xbf \t\r\n"


class HttpStreamValidator:
    """Concrete implementation of domain.ports.StreamValidator."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        max_concurrency: int = 50,
        user_agent: str = "IPTV-Playlist-Manager/0.1",
        retries: int = 1,
        retry_delay_seconds: float = 0.0,
    ) -> None:
        """retries is the total number of attempts (1 = no retry)."""
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._user_agent = user_agent
        self._retries = max(1, retries)
        self._retry_delay = max(0.0, retry_delay_seconds)

    async def validate(self, channel: Channel) -> StreamValidationResult:
        result: StreamValidationResult | None = None
        for attempt in range(self._retries):
            if attempt > 0:
                # Sleep *outside* the semaphore so a waiting retry
                # doesn't hold a concurrency slot.
                await asyncio.sleep(self._retry_delay)
            async with self._semaphore:
                result = await self._validate_once(channel)
            if result.is_online or result.status not in _TRANSIENT_STATUSES:
                return result
        assert result is not None
        return result

    async def _validate_once(self, channel: Channel) -> StreamValidationResult:
        url = str(channel.url)
        headers = {"User-Agent": self._user_agent}
        start = time.monotonic()
        try:
            async with (
                aiohttp.ClientSession(timeout=self._timeout, headers=headers) as session,
                session.get(url, allow_redirects=True) as response,
            ):
                if 200 <= response.status < 300:
                    # One small read: proves data is actually flowing
                    # and lets us sniff what kind of data it is.
                    chunk = await response.content.read(_PROBE_CHUNK_BYTES)
                else:
                    chunk = b""
                elapsed_ms = (time.monotonic() - start) * 1000
                return self._evaluate(channel, response, elapsed_ms, chunk)
        except TimeoutError:
            return StreamValidationResult(
                channel=channel,
                status=StreamStatus.TIMEOUT,
                error_message="no data received before the timeout",
            )
        except aiohttp.ClientConnectorCertificateError as exc:
            return StreamValidationResult(
                channel=channel, status=StreamStatus.SSL_ERROR, error_message=str(exc)
            )
        except aiohttp.ClientSSLError as exc:
            return StreamValidationResult(
                channel=channel, status=StreamStatus.SSL_ERROR, error_message=str(exc)
            )
        except aiohttp.ClientConnectorDNSError as exc:
            return StreamValidationResult(
                channel=channel, status=StreamStatus.DNS_ERROR, error_message=str(exc)
            )
        except aiohttp.ClientConnectorError as exc:
            # aiohttp doesn't always distinguish DNS failure from a
            # refused/unreachable connection at this exception level -
            # inspect the wrapped OS error when possible.
            if isinstance(exc.os_error, OSError) and exc.os_error.errno in (
                -2,  # EAI_NONAME (getaddrinfo failed)
                -3,  # EAI_AGAIN
                8,  # legacy socket.gaierror code on some platforms
            ):
                return StreamValidationResult(
                    channel=channel, status=StreamStatus.DNS_ERROR, error_message=str(exc)
                )
            return StreamValidationResult(
                channel=channel, status=StreamStatus.OFFLINE, error_message=str(exc)
            )
        except ssl.SSLError as exc:
            return StreamValidationResult(
                channel=channel, status=StreamStatus.SSL_ERROR, error_message=str(exc)
            )
        except aiohttp.ClientError as exc:
            return StreamValidationResult(
                channel=channel, status=StreamStatus.ERROR, error_message=str(exc)
            )

    def _evaluate(
        self,
        channel: Channel,
        response: aiohttp.ClientResponse,
        elapsed_ms: float,
        chunk: bytes,
    ) -> StreamValidationResult:
        status_code = response.status
        status, message = self._classify(channel, response, chunk)
        return StreamValidationResult(
            channel=channel,
            status=status,
            http_status=status_code,
            response_time_ms=round(elapsed_ms, 1),
            final_url=str(response.url),
            redirected=len(response.history) > 0,
            error_message=message,
        )

    def _classify(
        self, channel: Channel, response: aiohttp.ClientResponse, chunk: bytes
    ) -> tuple[StreamStatus, str | None]:
        code = response.status
        if code in _GEO_RESTRICTED_STATUSES:
            return StreamStatus.GEO_RESTRICTED, f"HTTP {code}"
        if code in _GONE_STATUSES:
            return StreamStatus.OFFLINE, f"HTTP {code}: stream not found"
        if not 200 <= code < 300:
            return StreamStatus.ERROR, f"HTTP {code}"

        if not chunk:
            return StreamStatus.ERROR, "empty response body"

        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        not_a_stream = _sniff_non_stream(chunk, content_type)
        if not_a_stream is not None:
            return StreamStatus.OFFLINE, not_a_stream

        if _is_hls(str(channel.url), content_type) and not chunk.lstrip(
            _BOM_AND_WHITESPACE
        ).startswith(b"#EXTM3U"):
            return StreamStatus.OFFLINE, "not a valid HLS playlist (missing #EXTM3U)"

        return StreamStatus.ONLINE, None


def _is_hls(url: str, content_type: str) -> bool:
    return urlparse(url).path.lower().endswith(".m3u8") or "mpegurl" in content_type


def _sniff_non_stream(chunk: bytes, content_type: str) -> str | None:
    """Detect an error page/document served where a stream should be.
    Real stream data (MPEG-TS, fMP4, FLV, HLS/DASH manifests) never
    starts with an HTML tag or a JSON bracket."""
    head = chunk.lstrip(_BOM_AND_WHITESPACE)[:32].lower()
    if content_type == "text/html" or head.startswith((b"<!doctype html", b"<html")):
        return "server returned an HTML page instead of a stream"
    if head.startswith((b"{", b"[")):
        return "server returned JSON instead of a stream"
    return None
