"""Stream validation result entities.

StreamStatus distinguishes *why* a stream is unreachable, because each
cause implies a different fix for the playlist maintainer: OFFLINE
means the channel is genuinely down, DNS_ERROR usually means the
domain/provider is gone entirely, SSL_ERROR often means an expired
certificate the provider needs to renew, and GEO_RESTRICTED means the
stream is fine but blocked for the validator's network location.

StreamHealth collapses those statuses into the three-way decision a
playlist actually needs - keep it, drop it, or look again later - so
callers filtering a playlist never have to re-derive that policy:

- ACTIVE: confirmed playable right now.
- INACTIVE: the stream looks genuinely dead (OFFLINE, DNS_ERROR).
- RECHECK: inconclusive (TIMEOUT, SSL_ERROR, GEO_RESTRICTED, ERROR, or
  reachable over HTTP but FFprobe could not read it). A temporary
  failure or a geo-block must never be mistaken for a dead channel, so
  these are kept and tested again.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from iptv_manager.domain.entities.channel import Channel
from iptv_manager.domain.entities.stream_media_info import StreamMediaInfo


class StreamStatus(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"
    TIMEOUT = "timeout"
    DNS_ERROR = "dns_error"
    SSL_ERROR = "ssl_error"
    GEO_RESTRICTED = "geo_restricted"
    ERROR = "error"


class StreamHealth(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    RECHECK = "recheck"


_INACTIVE_STATUSES = frozenset({StreamStatus.OFFLINE, StreamStatus.DNS_ERROR})


@dataclass(frozen=True, slots=True)
class StreamValidationResult:
    channel: Channel
    status: StreamStatus
    http_status: int | None = None
    response_time_ms: float | None = None
    final_url: str | None = None
    redirected: bool = False
    error_message: str | None = None
    media_info: StreamMediaInfo | None = None
    probed: bool = False
    """True once FFprobe was attempted on this stream (successfully or
    not). media_info stays None when probing failed or wasn't run."""

    @property
    def is_online(self) -> bool:
        return self.status is StreamStatus.ONLINE

    @property
    def health(self) -> StreamHealth:
        if self.status in _INACTIVE_STATUSES:
            return StreamHealth.INACTIVE
        if self.status is StreamStatus.ONLINE:
            if self.probed and self.media_info is None:
                return StreamHealth.RECHECK
            return StreamHealth.ACTIVE
        return StreamHealth.RECHECK

    @property
    def ffprobe_state(self) -> str:
        """"not_probed", "readable" or "unreadable" - for reports."""
        if not self.probed:
            return "not_probed"
        return "readable" if self.media_info is not None else "unreadable"

    def with_media_info(self, media_info: StreamMediaInfo | None) -> StreamValidationResult:
        """Record an FFprobe attempt: media_info is None if it failed."""
        return replace(self, media_info=media_info, probed=True)
