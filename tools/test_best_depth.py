"""Offline integration tests. Run python -m unittest tools.test_best_depth."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from antra.core.engine import DownloadEngine, EngineConfig
from antra.core.lossless_check import verified_depth
from antra.core.models import AudioFormat, DownloadStatus, SearchResult, TrackMetadata
from antra.core.resolver import SourceResolver
from antra.sources.base import BaseSourceAdapter
from antra.utils.organizer import LibraryOrganizer
from antra.utils.runtime import get_ffmpeg_exe
from tools.test_source_order import SourceOrder  # Include offline comparisons in desktop CI.
from tools.test_track_watch import WatchTests


class Mirror(BaseSourceAdapter):
    def __init__(self, name, advertised, data, priority=1):
        self.name, self.advertised, self.data = name, advertised, data
        self.priority = priority
        self.calls = 0

    def is_available(self):
        return True

    def search(self, track):
        return SearchResult(self.name, track.title, track.artists, track.album,
                            8000, AudioFormat.FLAC, None, True, None, "123",
                            similarity_score=1, isrc_match=True, bit_depth=self.advertised)

    def download(self, result, base):
        self.calls += 1
        path = Path(base + (".m4a" if self.data[4:8] == b"ftyp" else ".flac"))
        path.write_bytes(self.data)
        return str(path)


def song():
    return TrackMetadata("Tone", ["Fixture"], "Offline", duration_ms=8000, isrc="USAAA2600001")


class BestDepth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = {}
        for bits in (16, 24):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "tone.flac"
                subprocess.check_call([
                get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=8:r=44100",
                "-sample_fmt", "s16" if bits == 16 else "s32", "-c:a", "flac",
                str(path)])
                cls.data[bits] = path.read_bytes()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.org = LibraryOrganizer(self.tmp.name, library_index_enabled=False)
        enrich = patch("antra.core.metadata_enricher.MetadataEnricher.enrich")
        enrich.start()
        self.addCleanup(enrich.stop)

    def engine(self, *sources):
        return DownloadEngine(SourceResolver(list(sources), "lossless"), self.org,
                              config=EngineConfig(output_format="lossless", max_retries=1,
                                                  fetch_lyrics=False, fetch_artwork=False))

    def check_result(self, result, bits):
        self.assertEqual(result.status, DownloadStatus.COMPLETED, result.error_message)
        self.assertEqual(verified_depth(result.file_path), bits)
        self.assertEqual(len(list(Path(self.tmp.name).rglob("*.flac"))), 1)

    def test_manual_version_review(self):
        from antra.core.versions import review
        from mutagen.flac import FLAC
        root = Path(self.tmp.name).resolve()
        def run(action, **kwargs):
            return review(root, dict(action=action, **kwargs), root / ".settings")

        for bits in [16, 24]:
            path = root / f"{bits}.flac"
            path.write_bytes(self.data[bits])
            tags = FLAC(path)
            tags["isrc"] = "USAAA1234567"
            tags["album"] = f"Album {bits}"
            tags.save()
        playlist = root / "Road.m3u8"
        playlist.write_bytes(b"#EXTM3U\n24.flac\n16.flac\n24.flac\n")
        original = {p:p.read_bytes() for p in root.iterdir() if p.is_file()}
        group = run("scan")["groups"][0]
        self.assertEqual([r["bits"] for r in group["copies"]], [24, 16])
        self.assertTrue(all(p.read_bytes() == data for p,data in original.items()))
        with self.assertRaises(ValueError):
            run("keep", id="stale", index=0)
        for i in (1, 0):
            result = run("keep", id=group["id"], index=i)
            self.assertEqual(result["groups"], [])
            self.assertTrue(result["undo"])
            self.assertEqual(playlist.read_text().splitlines()[1:], [group["copies"][i]["path"]] * 3)
            run("undo")
            self.assertTrue(all(p.read_bytes() == data for p,data in original.items()))

    def test_album_codec_lock(self):
        for bits in (16, 24):
            with self.subTest(bits=bits):
                engine = self.engine(Mirror("one", bits, self.data[bits]))
                engine.cfg.output_format = "alac"
                track = song()
                track.title = f"ALAC {bits}"
                track.isrc = None
                result = engine.download_track(track)
                self.assertEqual(result.status, DownloadStatus.COMPLETED, result.error_message)
                self.assertEqual(verified_depth(result.file_path, 8000, "alac"), bits)
                other = self.engine(Mirror("two", bits, Path(result.file_path).read_bytes()))
                track.title = f"FLAC {bits}"
                result = other.download_track(track)
                self.assertEqual(result.status, DownloadStatus.COMPLETED, result.error_message)
                self.assertEqual(verified_depth(result.file_path, 8000, "lossless"), bits)

    def test_24_first(self):
        low = Mirror("one", 16, self.data[16])
        self.check_result(self.engine(low, Mirror("two", 24, self.data[24], 2)).download_track(song()), 24)
        self.assertEqual(low.calls, 0)

    def test_unexpected_16_then_24(self):
        first = Mirror("one", 24, self.data[16])
        self.check_result(self.engine(first, Mirror("two", None, self.data[24], 2)).download_track(song()), 24)
        self.assertEqual(first.calls, 1)

    def test_preserve_16_if_next_fails(self):
        first = Mirror("one", 24, self.data[16])
        bad = Mirror("two", 24, b"broken", 2)
        self.check_result(self.engine(first, bad).download_track(song()), 16)
        self.assertEqual((first.calls, bad.calls), (1, 2))

    def test_same_recording_on_three_releases(self):
        self.org = LibraryOrganizer(self.tmp.name, full_albums=True)
        src = Mirror("one", 24, self.data[24])
        engine = self.engine(src)
        albums = ["Offline", "Offline (Deluxe)", "Greatest Hits"]
        paths = set()
        for expected in (DownloadStatus.COMPLETED, DownloadStatus.SKIPPED):
            for album in albums:
                t = song()
                t.album, t.track_number, t.request_kind = album, 1, "album"
                result = engine.download_track(t)
                self.assertEqual(result.status, expected, result.error_message)
                paths.add(result.file_path)
            self.org = LibraryOrganizer(self.tmp.name, full_albums=True)
            engine = self.engine(src)
        self.assertEqual(len(paths), 3)
        self.assertEqual(src.calls, 3)

    def test_numbered_paths_reused_across_discs_and_releases(self):
        self.org = LibraryOrganizer(self.tmp.name, full_albums=True, flat_library_root=True,
                                    album_track_filename_template="{title}")
        src = Mirror("one", 16, self.data[16])
        engine = self.engine(src)
        slots = [("Studio", 1, 1), ("Collection", 1, 1),
                 ("Collection", 2, 1), ("Collection", 2, 2)]
        saved = {}
        for expected in (DownloadStatus.COMPLETED, DownloadStatus.SKIPPED):
            for slot in slots:
                t = song()
                t.request_kind = "album"
                t.album, t.disc_number, t.track_number = slot
                result = engine.download_track(t)
                self.assertEqual(result.status, expected, result.error_message)
                self.assertEqual(saved.setdefault(slot, result.file_path), result.file_path)
        self.assertEqual(len(set(saved.values())), 4)
        self.assertEqual(src.calls, 4)

    def test_alac_same_title_different_release_barcodes(self):
        self.org = LibraryOrganizer(self.tmp.name, full_albums=True)
        src = Mirror("one", 16, self.data[16])
        engine = self.engine(src)
        engine.cfg.output_format = "alac"
        for expected in (DownloadStatus.COMPLETED, DownloadStatus.SKIPPED):
            for barcode in ("123456789012", "123456789013"):
                t = song()
                t.request_kind, t.track_number, t.upc = "album", 1, barcode
                result = engine.download_track(t)
                self.assertEqual(result.status, expected, result.error_message)
        self.assertEqual(src.calls, 2)
        self.assertEqual(len(list(Path(self.tmp.name).rglob("*.m4a"))), 2)

    def test_legacy_global_index_cannot_skip_album_tracks(self):
        src = Mirror("one", 16, self.data[16])
        engine = self.engine(src)
        self.assertEqual(engine.download_track(song()).status, DownloadStatus.COMPLETED)
        t = song()
        t.request_kind, t.album = "album", "Compilation"
        self.assertEqual(engine.download_track(t).status, DownloadStatus.COMPLETED)
        self.assertEqual(engine.download_track(t).status, DownloadStatus.SKIPPED)
        self.assertEqual(src.calls, 2)

    def test_parallel_skip(self):
        src = Mirror("one", 16, self.data[16])
        engine = self.engine(src)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(engine.download_track, [song(), song()]))
        self.assertCountEqual([r.status for r in results], [DownloadStatus.COMPLETED, DownloadStatus.SKIPPED])
        self.assertEqual(src.calls, 1)

    def test_repair_and_skip(self):
        src = Mirror("one", 16, self.data[16])
        engine = self.engine(src)
        first = engine.download_track(song())
        self.check_result(first, 16)
        path = Path(first.file_path)
        path.write_bytes(path.read_bytes()[:200000])
        before = path.read_bytes()
        self.assertEqual(self.engine(Mirror("bad", 24, b"bad")).download_track(song()).status, DownloadStatus.FAILED)
        self.assertEqual(path.read_bytes(), before)
        self.check_result(engine.download_track(song()), 16)
        self.assertEqual(engine.download_track(song()).status, DownloadStatus.SKIPPED)
        self.assertEqual(src.calls, 2)

    def test_stalled_transfer_retries_other_provider(self):
        import threading
        direct = Mirror("tidal", 24, self.data[24])
        alternate = Mirror("qobuz", 24, self.data[24])
        engine = self.engine(direct, alternate)
        stalled = threading.Event()
        self.addCleanup(stalled.set)
        def hang(result, base):
            direct.calls += 1
            stalled.wait(8)
            raise RuntimeError("late response")
        direct.download = hang
        original = engine.download_track
        def attempt(*args, **kwargs):
            if direct.calls:
                return original(*args, **kwargs)
            with patch("antra.core.track_watch.IDLE_SECONDS", 0.5):
                return original(*args, **kwargs)
        engine.download_track = attempt
        with patch("antra.core.release_tags.release_jobs", return_value={}), patch("antra.core.beets_register.BeetsWriter"):
            row = engine.download_playlist([song()])[0]
        self.check_result(row, 24)
        self.assertEqual(row.source_used, "qobuz")
        self.assertEqual((direct.calls, alternate.calls), (1,1))
