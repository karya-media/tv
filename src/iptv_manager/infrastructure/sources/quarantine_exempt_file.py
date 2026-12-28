"""Parser for data/quarantine_exempt.txt: channels that must never be
removed as offline (see domain.entities.quarantine_exemptions).

One entry per line; blank lines and "#" comments are ignored:

    host:edge.metrotvnews.com      an exact hostname
    host:*.dens.tv                 dens.tv and every subdomain of it
    name:Kompas TV                 an exact channel name (any case)

The file is optional. Channels tagged "[Geo-blocked]" are always exempt
and need no entry here.
"""

from __future__ import annotations

from pathlib import Path

from iptv_manager.domain.entities.quarantine_exemptions import QuarantineExemptions


class QuarantineExemptFileError(ValueError):
    """A line in the file isn't "host:..." or "name:..."."""


def parse_quarantine_exempt_file(path: Path) -> QuarantineExemptions:
    if not path.exists():
        return QuarantineExemptions()

    hosts: set[str] = set()
    suffixes: list[str] = []
    names: set[str] = set()
    text = path.read_text(encoding="utf-8-sig")  # tolerate a BOM from Notepad etc.
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        kind, sep, value = line.partition(":")
        kind, value = kind.strip().lower(), value.strip()
        if not sep or not value or kind not in {"host", "name"}:
            raise QuarantineExemptFileError(
                f"{path}:{line_no}: expected 'host:<hostname>' or 'name:<channel name>', "
                f"got: {raw_line!r}"
            )
        if kind == "name":
            names.add(value.casefold())
        elif value.startswith("*."):
            suffixes.append(value[2:].lower())
        else:
            hosts.add(value.lower())
    return QuarantineExemptions(
        hosts=frozenset(hosts), host_suffixes=tuple(suffixes), names=frozenset(names)
    )
