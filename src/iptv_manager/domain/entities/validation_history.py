"""Validation history: what past pipeline runs found out about streams.

A single failed check proves little - a provider can have a bad minute,
and a network hiccup on the validator's side looks identical to a dead
channel. So a channel is only removed from published playlists after it
has been found genuinely dead on several *separate* runs ("strikes").
This history is what carries that count from one run to the next.

Only channels with at least one strike are stored, so the file stays
small and a healthy channel leaves no trace. An entry is deliberately
rewritten only when something meaningful changes (a counted strike, or
the status changing) - not on every run - so an already-dead channel
doesn't churn the committed file twelve times a day.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    name: str
    strikes: int
    last_status: str
    first_failed_at: datetime
    last_strike_at: datetime


@dataclass(slots=True)
class ValidationHistory:
    entries: dict[str, HistoryEntry] = field(default_factory=dict)
    """Keyed by stream URL (the same key used for duplicate detection
    and manual overrides)."""

    def quarantined_urls(self, threshold: int) -> set[str]:
        """URLs whose strike count reached `threshold`. A threshold of
        0 or less means quarantine is switched off: nothing is ever
        quarantined."""
        if threshold <= 0:
            return set()
        return {url for url, entry in self.entries.items() if entry.strikes >= threshold}
