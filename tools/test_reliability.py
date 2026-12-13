import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from antra.core import reliability as policy
from tools.test_best_depth import Mirror, SourceResolver, song


class Reliability(unittest.TestCase):
    def test_version_identity(self):
        for a, b in [('mono','stereo'), ('Set 1','Set 2'), ('Take 01','Take 2'),
                     ('2022 Mix', '2023 Mix')]:
            self.assertTrue(policy.version_conflict('Music ('+a+')', 'Music ('+b+')'))
        self.assertFalse(policy.version_conflict('Music','Music (Stereo)'))

    @patch('antra.core.resolver.QUALITY_GRACE', .05)
    def test_silent_first_provider(self):
        stop = threading.Event()
        self.addCleanup(stop.set)
        sources = [Mirror(name, bits, None) for name, bits in
                   [('tidal',24), ('qobuz_mirror',24), ('apple',16)]]
        sources[0].search = Mock(side_effect=lambda t: stop.wait(2) or None)
        resolver = SourceResolver(sources, 'lossless')
        self.assertEqual(resolver.resolve(song())[1].name, 'qobuz_mirror')
        self.assertEqual(resolver.last_resolve_report()['tidal'], 'search timed out')

    def test_wrong_take_even_if_higher_depth(self):
        a, b = Mirror("tidal",24,None), Mirror("apple",16,None)
        t = song()
        t.title += " (Take 1)"
        other = a.search(t)
        other.title = "Tone (Take 2)"
        a.search = Mock(return_value=other)
        self.assertEqual(SourceResolver([a,b], 'lossless').resolve(t)[1], b)

    def test_no_cross_album_cache_and_changed_bytes(self):
        with tempfile.TemporaryDirectory() as d, patch.object(policy, 'get_app_data_dir',return_value=Path(d)):
            check = Mock()
            for name in ['Studio','Collection']:
                p = Path(d)/name
                p.write_bytes(b'first')
                policy.cached_check(p, 123, check)
                policy.cached_check(p, 123, check)
                p.write_bytes(b'second')
                policy.cached_check(p, 123, check)
            self.assertEqual(check.call_count, 4)

    def test_low_space(self):
        self.addCleanup(policy.paused.clear)
        with patch.object(policy.shutil, "disk_usage",return_value=Mock(free=1)):
            with self.assertRaises(policy.LowSpace):
                policy.check_space(".")
            self.assertTrue(policy.paused.is_set())

    def test_live_switches_and_mirrors(self):
        import os, json
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"providers.json"
            providers = [Mirror(name,24,None) for name in ("apple","deezer_mirror","tidal_mirror","amazon")]
            for p in providers:
                p.search = Mock(wraps=p.search)
            resolver = SourceResolver(providers,'lossless')
            with patch.dict(os.environ, ANTRA_PROVIDER_CONFIG=str(path)):
                for name, expected in (("apple","apple"), ("deezer","deezer_mirror"),
                                       ("tidal","tidal_mirror"), ("amazon","amazon")):
                    path.write_text(json.dumps({"download_sources":[name]}))
                    self.assertEqual(resolver.resolve(song())[1].name, expected)
                for p in providers:
                    self.assertEqual(p.search.call_count, 1)
                path.write_text('{"download_sources":["qobuz"]}')
                self.assertIsNone(resolver.resolve(song()))
