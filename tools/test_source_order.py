"""Offline catalog comparisons with the production resolver."""
import unittest
from itertools import permutations
from unittest.mock import Mock

from antra.core.models import TrackMetadata, SearchResult, AudioFormat
from antra.core.resolver import SourceResolver
from antra.sources.base import BaseSourceAdapter


class SourceOrder(unittest.TestCase):
    def compare(self, qualities, expected, fmt="lossless", excluded=(), unqueried=()):
        track = TrackMetadata("Tone", ["Fixture"], "Test", duration_ms=8000,
                              source_service="apple", source_rule="exclusive")
        adapters = []
        for name, (bits, rate) in qualities.items():
            a = Mock(spec=BaseSourceAdapter)
            a.name, a.priority, a.always_lossy = name, len(adapters)+1, False
            a.is_available.return_value = True
            a.search.return_value = SearchResult(
                name, track.title, track.artists, track.album, 8000, AudioFormat.FLAC,
                None, True, None, "1", similarity_score=1, isrc_match=True,
                bit_depth=bits, sample_rate_hz=rate)
            if bits == 0:
                a.search.side_effect = TimeoutError("offline")
            adapters.append(a)
        resolver = SourceResolver(adapters, fmt, preserve_input_order=True)
        result = resolver.resolve(track, set(excluded))
        self.assertEqual(result[1].name, expected)
        for a in adapters:
            self.assertEqual(a.search.call_count, int(a.name not in excluded and a.name not in unqueried))

    def test_equal_quality(self):
        for names in permutations(["apple", "tidal_mirror", "qobuz_mirror"]):
            for fmt in ("flac", "alac", "lossless"):
                self.compare(dict.fromkeys(names, (24, 96000)), "tidal_mirror", fmt)

    def test_quality_before_service(self):
        self.compare(dict(tidal=(16, 44100), qobuz=(24, 48000), apple=(24, 96000)), "apple")
        self.compare(dict(tidal=(24, 44100), apple=(24, 96000), qobuz=(24, 192000)), "qobuz")
        self.compare(dict(tidal=(16, 44100), apple=(None, None), qobuz=(16, 44100)), "apple")

    def test_fallback(self):
        sources = dict(apple=(16, 44100), qobuz=(16, 44100), tidal=(0, None))
        self.compare(sources, "qobuz")
        self.compare(sources, "apple", excluded=("qobuz", "tidal"))

    def test_amazon_only_when_needed(self):
        sources = dict(amazon=(24,192000), tidal=(16,44100), apple=(16,44100), qobuz=(16,44100))
        self.compare(sources, "tidal", unqueried=("amazon",))
        self.compare(sources, "amazon", excluded=("tidal","apple","qobuz"))
        self.compare(dict(amazon=(16,44100), tidal=(0,None)), "amazon")

    def test_direct_tidal_tie(self):
        self.compare(dict(tidal_mirror=(24,96000), tidal=(24,96000)), "tidal")
        self.compare(dict(tidal_mirror=(24,96000), tidal=(16,44100)), "tidal_mirror")

    def test_disabled_atmos(self):
        for fmt in ("atmos","atmos-apple","atmos-amazon","atmos-tidal","ATMOS"):
            with self.assertRaisesRegex(ValueError,"disabled"):
                SourceResolver([],fmt)
