"""Use case: drop channels (by stream URL) from a playlist - used to
keep quarantined channels out of every published bundle. Pure; returns
a new Playlist and never touches the sources."""

from __future__ import annotations

from collections.abc import Collection

from iptv_manager.domain.entities.playlist import Playlist


class ExcludeChannelsUseCase:
    def execute(self, playlist: Playlist, urls: Collection[str]) -> Playlist:
        if not urls:
            return playlist
        return Playlist(
            name=playlist.name,
            channels=[c for c in playlist if c.url.raw not in urls],
            category=playlist.category,
            warnings=list(playlist.warnings),
            epg_url=playlist.epg_url,
        )
