"""Use case: fold one run's stream-validation results into the
validation history, and decide which channels are now quarantined
(removed from published playlists).

The rules, in order of importance:

1. Only conclusive evidence counts. A result is a "strike" only when
   its health is INACTIVE (OFFLINE or DNS_ERROR). Inconclusive results
   (timeouts, geo-blocks, SSL errors, 5xx, an HTTP-ok stream FFprobe
   couldn't read, channels the run ran out of time to reach) change
   nothing: they neither add a strike nor clear existing ones.
2. Strikes must come from separate checks. A new strike is only
   counted if at least `min_interval` has passed since the last one, so
   several runs in quick succession (e.g. a push-triggered run right
   after a scheduled one) can't add up to a removal.
3. Recovery is automatic and immediate. One ACTIVE result clears a
   channel's record, quarantined or not.
4. A broken run must never empty the playlist. If almost nothing was
   reachable at all (fewer than `min_active_ratio` of the streams,
   given a big enough sample to be meaningful), the validator's own
   network is far more likely to be at fault than every channel at
   once, so the run is ignored entirely.
5. Channels that no longer exist in the sources are forgotten.
6. Exempt channels (geo-tagged, or listed by the maintainer) are never
   given a strike, and any record already held for one is dropped: from
   the validator's foreign vantage point their failures prove nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from iptv_manager.domain.entities.quarantine_exemptions import QuarantineExemptions
from iptv_manager.domain.entities.stream_validation_result import (
    StreamHealth,
    StreamValidationResult,
)
from iptv_manager.domain.entities.validation_history import HistoryEntry, ValidationHistory


@dataclass(frozen=True, slots=True)
class QuarantinePolicy:
    strikes: int = 3
    """Separate dead checks needed before removal. 0 disables it."""
    min_interval: timedelta = timedelta(minutes=60)
    min_active_ratio: float = 0.05
    guard_min_sample: int = 50


@dataclass(slots=True)
class HistoryUpdate:
    history: ValidationHistory
    newly_quarantined: list[str] = field(default_factory=list)
    recovered: list[str] = field(default_factory=list)
    skipped_reason: str | None = None
    """Set when the run was ignored as unreliable (rule 4)."""


class UpdateValidationHistoryUseCase:
    """Pure domain logic, no I/O."""

    def execute(
        self,
        history: ValidationHistory,
        results: list[StreamValidationResult],
        *,
        now: datetime,
        policy: QuarantinePolicy,
        exemptions: QuarantineExemptions | None = None,
    ) -> HistoryUpdate:
        if policy.strikes <= 0 or not results:
            return HistoryUpdate(history=history)

        active = sum(1 for r in results if r.health is StreamHealth.ACTIVE)
        if len(results) >= policy.guard_min_sample and active / len(results) < (
            policy.min_active_ratio
        ):
            return HistoryUpdate(
                history=history,
                skipped_reason=(
                    f"only {active} of {len(results)} streams were reachable - treating this "
                    "run as unreliable and leaving the history unchanged"
                ),
            )

        present = {r.channel.url.raw for r in results}
        entries = {url: e for url, e in history.entries.items() if url in present}
        newly: list[str] = []
        recovered: list[str] = []

        for result in results:
            url = result.channel.url.raw
            entry = entries.get(url)

            if exemptions is not None and exemptions.matches(result.channel.name, url):
                entries.pop(url, None)
                continue

            if result.health is StreamHealth.ACTIVE:
                if entry is not None:
                    if entry.strikes >= policy.strikes:
                        recovered.append(url)
                    del entries[url]
                continue

            if result.health is not StreamHealth.INACTIVE:
                continue  # inconclusive: no evidence either way

            status = result.status.value
            previous_strikes = entry.strikes if entry is not None else 0
            if entry is None:
                updated = HistoryEntry(
                    name=result.channel.name,
                    strikes=1,
                    last_status=status,
                    first_failed_at=now,
                    last_strike_at=now,
                )
            elif entry.strikes >= policy.strikes:
                # Already quarantined: nothing more to count. Leave the
                # record alone (bar a status change) so a channel that
                # stays dead doesn't rewrite the history file every run.
                updated = entry
                if entry.last_status != status:
                    updated = replace(entry, last_status=status)
            elif now - entry.last_strike_at >= policy.min_interval:
                updated = replace(
                    entry,
                    name=result.channel.name,
                    strikes=min(entry.strikes + 1, policy.strikes),
                    last_status=status,
                    last_strike_at=now,
                )
            else:
                # Too soon after the last strike to count as a separate
                # check; only record a change of status.
                updated = entry
                if entry.last_status != status:
                    updated = replace(entry, last_status=status)

            if previous_strikes < policy.strikes <= updated.strikes:
                newly.append(url)
            entries[url] = updated

        return HistoryUpdate(
            history=ValidationHistory(entries=entries),
            newly_quarantined=newly,
            recovered=recovered,
        )
