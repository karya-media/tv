"""Use case: validate every channel's stream in a playlist concurrently.

Concurrency is bounded by the validator itself (HttpStreamValidator
owns its own semaphore), so this use case just fans requests out and
doesn't need to manage concurrency directly.

An optional overall deadline keeps one slow batch (thousands of dead
streams each burning through timeouts and retries) from running past a
CI job's time limit: when it expires, unfinished validations are
cancelled and recorded as an inconclusive ERROR - never as OFFLINE - so
a channel that simply wasn't reached in time is rechecked, not dropped.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from iptv_manager.domain.entities.playlist import Playlist
from iptv_manager.domain.entities.stream_validation_result import (
    StreamHealth,
    StreamStatus,
    StreamValidationResult,
)
from iptv_manager.domain.ports.stream_validator import StreamValidator


@dataclass(slots=True)
class StreamValidationSummary:
    results: list[StreamValidationResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    def count_by_status(self, status: StreamStatus) -> int:
        return sum(1 for r in self.results if r.status is status)

    @property
    def online_count(self) -> int:
        return self.count_by_status(StreamStatus.ONLINE)

    @property
    def offline_count(self) -> int:
        return self.total - self.online_count

    def filter_by_status(self, status: StreamStatus) -> list[StreamValidationResult]:
        return [r for r in self.results if r.status is status]

    def count_by_health(self, health: StreamHealth) -> int:
        return sum(1 for r in self.results if r.health is health)

    @property
    def active_count(self) -> int:
        return self.count_by_health(StreamHealth.ACTIVE)

    @property
    def inactive_count(self) -> int:
        return self.count_by_health(StreamHealth.INACTIVE)

    @property
    def recheck_count(self) -> int:
        return self.count_by_health(StreamHealth.RECHECK)

    @property
    def timeout_count(self) -> int:
        return len(self.filter_by_status(StreamStatus.TIMEOUT))

    @property
    def geo_restricted_count(self) -> int:
        return len(self.filter_by_status(StreamStatus.GEO_RESTRICTED))

    @property
    def probed_count(self) -> int:
        """Streams FFprobe was attempted on."""
        return sum(1 for r in self.results if r.probed)

    @property
    def readable_count(self) -> int:
        """Streams FFprobe could actually read."""
        return sum(1 for r in self.results if r.media_info is not None)


DEADLINE_MESSAGE = "not validated: validation deadline reached"


@dataclass(slots=True)
class ValidateStreamsUseCase:
    validator: StreamValidator
    deadline_seconds: float | None = None

    async def execute(self, playlist: Playlist) -> StreamValidationSummary:
        channels = list(playlist)
        if not channels:
            return StreamValidationSummary()

        tasks = [asyncio.ensure_future(self.validator.validate(c)) for c in channels]
        if self.deadline_seconds is None:
            return StreamValidationSummary(results=list(await asyncio.gather(*tasks)))

        _done, pending = await asyncio.wait(tasks, timeout=self.deadline_seconds)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

        results = [
            StreamValidationResult(
                channel=channel, status=StreamStatus.ERROR, error_message=DEADLINE_MESSAGE
            )
            if task in pending
            else task.result()
            for channel, task in zip(channels, tasks, strict=True)
        ]
        return StreamValidationSummary(results=results)
