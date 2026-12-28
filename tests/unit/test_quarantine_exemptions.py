"""Unit tests for QuarantineExemptions and its file parser."""

from pathlib import Path

import pytest

from iptv_manager.domain.entities.quarantine_exemptions import QuarantineExemptions
from iptv_manager.infrastructure.sources.quarantine_exempt_file import (
    QuarantineExemptFileError,
    parse_quarantine_exempt_file,
)

URL = "http://stream.example.com/a.m3u8"


class TestGeoTag:
    @pytest.mark.parametrize(
        "name",
        [
            "Kompas TV [Geo-blocked]",
            "tvOne [geo-blocked]",
            "Some Channel [ Geo blocked ]",
            "Another [Geo-restricted]",
            "Mixed (720p) [Geo-blocked] [Not 24/7]",
        ],
    )
    def test_tagged_names_are_exempt(self, name: str):
        assert QuarantineExemptions().matches(name, URL)

    @pytest.mark.parametrize("name", ["Geo-blocked TV", "Geoblocked", "Plain Channel"])
    def test_the_words_without_the_bracketed_tag_are_not(self, name: str):
        assert not QuarantineExemptions().matches(name, URL)

    def test_the_geo_rule_can_be_turned_off(self):
        assert not QuarantineExemptions(exempt_geo_tagged=False).matches("X [Geo-blocked]", URL)


class TestHosts:
    def test_exact_host_matches_any_case(self):
        ex = QuarantineExemptions(hosts=frozenset({"stream.example.com"}))
        assert ex.matches("X", "http://STREAM.example.com/a.m3u8")
        assert not ex.matches("X", "http://other.example.com/a.m3u8")

    def test_exact_host_does_not_match_subdomains(self):
        ex = QuarantineExemptions(hosts=frozenset({"example.com"}))
        assert not ex.matches("X", "http://stream.example.com/a.m3u8")

    def test_wildcard_matches_the_apex_and_every_subdomain(self):
        ex = QuarantineExemptions(host_suffixes=("dens.tv",))
        assert ex.matches("X", "http://dens.tv/a")
        assert ex.matches("X", "http://op-group1.dens.tv/a")
        assert ex.matches("X", "http://a.b.dens.tv/a")

    def test_wildcard_does_not_match_lookalike_domains(self):
        ex = QuarantineExemptions(host_suffixes=("dens.tv",))
        assert not ex.matches("X", "http://evildens.tv/a")
        assert not ex.matches("X", "http://dens.tv.evil.com/a")

    def test_url_without_a_host_is_not_exempt(self):
        assert not QuarantineExemptions(hosts=frozenset({"x"})).matches("X", "not a url")


class TestNames:
    def test_name_match_is_exact_and_case_insensitive(self):
        ex = QuarantineExemptions(names=frozenset({"metro tv hd"}))
        assert ex.matches("Metro TV HD", URL)
        assert not ex.matches("Metro TV HD (720p)", URL)
        assert not ex.matches("Metro TV", URL)


class TestFileParser:
    def _parse(self, tmp_path: Path, text: str) -> QuarantineExemptions:
        path = tmp_path / "ex.txt"
        path.write_text(text, encoding="utf-8")
        return parse_quarantine_exempt_file(path)

    def test_missing_file_gives_the_default_exemptions(self, tmp_path: Path):
        ex = parse_quarantine_exempt_file(tmp_path / "none.txt")
        assert ex == QuarantineExemptions()
        assert ex.matches("X [Geo-blocked]", URL)

    def test_parses_hosts_wildcards_and_names(self, tmp_path: Path):
        ex = self._parse(
            tmp_path,
            "host:Edge.Metrotvnews.com\nhost:*.dens.tv\nname:Metro TV HD\n",
        )
        assert ex.hosts == {"edge.metrotvnews.com"}
        assert ex.host_suffixes == ("dens.tv",)
        assert ex.names == {"metro tv hd"}

    def test_ignores_comments_and_blank_lines(self, tmp_path: Path):
        ex = self._parse(tmp_path, "# note\n\n   \nhost:a.com\n  # indented comment\n")
        assert ex.hosts == {"a.com"}

    def test_tolerates_a_byte_order_mark(self, tmp_path: Path):
        path = tmp_path / "ex.txt"
        path.write_bytes("\ufeffhost:a.com\n".encode())
        assert parse_quarantine_exempt_file(path).hosts == {"a.com"}

    def test_value_may_contain_colons(self, tmp_path: Path):
        ex = self._parse(tmp_path, "name:News: Live\n")
        assert ex.names == {"news: live"}

    @pytest.mark.parametrize("line", ["a.com", "url:a.com", "host:", "host", ":a.com"])
    def test_malformed_lines_raise_with_the_line_number(self, tmp_path: Path, line: str):
        with pytest.raises(QuarantineExemptFileError, match=r":2:"):
            self._parse(tmp_path, f"host:ok.com\n{line}\n")
