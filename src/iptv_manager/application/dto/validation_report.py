"""ValidationReport DTO.

Aggregates the results of every earlier use case (merge, stream
validation, logo validation, XMLTV comparison) into one object that
Phase 4's report writers (infrastructure/reports/) render into
HTML/JSON/CSV/Excel.

Deliberately placed in the application layer rather than domain: this
is a shape describing *use case outputs*, not a business concept in
its own right, and its fields are typed against other use cases'
result dataclasses (MergeResult, StreamValidationSummary, ...) - typing
it here avoids creating a domain -> application dependency that would
exist if it lived in domain/entities instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from iptv_manager.application.use_cases.compare_with_xmltv import XMLTVComparisonResult
from iptv_manager.application.use_cases.merge_playlists import MergeResult
from iptv_manager.application.use_cases.validate_logos import LogoValidationSummary
from iptv_manager.application.use_cases.validate_streams import StreamValidationSummary


@dataclass(frozen=True, slots=True)
class QuarantinedChannel:
    """A channel removed from the published playlists as confirmed dead."""

    name: str
    url: str
    strikes: int
    last_status: str
    since: datetime
    """When it first failed (not when it crossed the threshold)."""


@dataclass(slots=True)
class QuarantineSummary:
    threshold: int
    removed: list[QuarantinedChannel] = field(default_factory=list)
    newly_removed_count: int = 0
    recovered_count: int = 0
    tracked_count: int = 0
    """Channels with some strikes but not yet enough to be removed."""
    skipped_reason: str | None = None
    """Set when this run was ignored as unreliable (see
    UpdateValidationHistoryUseCase) - the history was left unchanged."""


@dataclass(slots=True)
class ValidationReport:
    generated_at: datetime
    master_playlist_name: str
    merge_result: MergeResult | None = None
    stream_summary: StreamValidationSummary | None = None
    logo_summary: LogoValidationSummary | None = None
    epg_comparison: XMLTVComparisonResult | None = None
    quarantine: QuarantineSummary | None = None
