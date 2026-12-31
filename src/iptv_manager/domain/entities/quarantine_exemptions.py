"""Channels that must never be removed as "offline", whatever the
validator sees.

The validator runs from GitHub's servers abroad, so for some channels a
failure says nothing about whether they work for the people the
playlist is for:

- Sources tag geo-restricted channels explicitly (iptv-org appends
  "[Geo-blocked]"). When such a channel fails to load from a foreign
  datacenter that is exactly what you'd expect, not evidence it is dead.
- Some providers refuse datacenter addresses, or only resolve their
  hostnames inside one country. Those can't be detected automatically,
  so the maintainer can list them by hand (data/quarantine_exempt.txt).

An exempt channel is never given a strike and never removed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

_GEO_TAG = re.compile(r"\[\s*geo[\s-]*(?:blocked|restricted)\s*\]", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class QuarantineExemptions:
    hosts: frozenset[str] = field(default_factory=frozenset)
    """Exact hostnames, lower-case."""
    host_suffixes: tuple[str, ...] = ()
    """From "*.example.com" entries: matches example.com and any
    subdomain of it."""
    names: frozenset[str] = field(default_factory=frozenset)
    """Exact channel names, case-folded."""
    exempt_geo_tagged: bool = True

    def matches(self, name: str, url: str) -> bool:
        if self.exempt_geo_tagged and _GEO_TAG.search(name):
            return True
        if name.casefold() in self.names:
            return True
        host = (urlparse(url).hostname or "").lower()
        if host in self.hosts:
            return True
        return any(host == s or host.endswith("." + s) for s in self.host_suffixes)
