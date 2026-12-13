"""Offline tests using subsecond idle windows. No music services or accounts."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

from antra.core.control import DownloadController
from antra.core.engine import DownloadEngine, EngineConfig
from antra.core.events import EngineEventType
from antra.core.models import TrackMetadata, DownloadResult, DownloadStatus
from antra.core.track_watch import TrackWatch, TrackStalled, IDLE_SECONDS
from antra.core.resolver import SourceResolver
from antra.utils.organizer import LibraryOrganizer


class WatchTests(unittest.TestCase):
    def test_default(self):
        self.assertEqual(IDLE_SECONDS, 120)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = str(Path(tmp.name) / "test")
        self.events = []
        self.engine = DownloadEngine(SourceResolver([], "lossless"),
            LibraryOrganizer(tmp.name, library_index_enabled=False),
            config=EngineConfig(output_format="lossless", max_workers=1),
            event_callback=self.events.append)
        self.tracks = [TrackMetadata(title, ["Test"], "Fixture") for title in ("A", "B", "C")]
        writer = patch("antra.core.beets_register.BeetsWriter")
        writer.start()
        self.addCleanup(writer.stop)

    @patch("antra.core.track_watch.IDLE_SECONDS", 0.2)
    def test_tail_retry_without_late_overwrite(self):
        calls = []
        stop = threading.Event()
        done = threading.Event()
        self.addCleanup(stop.set)

        def hung(result, base):
            try:
                with open(base + ".flac", "wb") as f:
                    f.write(b"partial")
                    stop.wait(3)
                    f.write(b"late")
            finally:
                done.set()
            return base + ".flac"

        def attempt(track, **kwargs):
            calls.append(track.title)
            if len(calls) == 1:
                adapter = Mock()
                adapter.name = "tidal"
                adapter.download = hung
                TrackWatch().transfer(adapter, None, self.base)
            if track.title == "A":
                Path(self.base + ".flac").write_bytes(b"good")
            return DownloadResult(track, DownloadStatus.COMPLETED)

        self.engine.download_track = attempt
        rows = self.engine.download_playlist(self.tracks)
        stop.set()
        self.assertTrue(done.wait(1))
        self.assertEqual(calls, ["A", "B", "C", "A"])
        self.assertEqual([r.track.title for r in rows], ["A","B","C"])
        self.assertEqual(Path(self.base + ".flac").read_bytes(), b"good")
        self.assertFalse(list(Path(self.base).parent.glob(".antra-transfer-*")))
        self.assertEqual(sum(e.type==EngineEventType.TRACK_DEFERRED for e in self.events), 1)
        self.assertFalse(any(e.type==EngineEventType.TRACK_FAILED for e in self.events))

    @patch("antra.core.track_watch.IDLE_SECONDS", 0.15)
    def test_search_stall_fails_only_after_one_retry(self):
        stop = threading.Event()
        self.addCleanup(stop.set)
        self.engine.resolver.resolve = Mock(side_effect=lambda *a,**kw: stop.wait(3))
        with patch("antra.core.release_tags.release_jobs",return_value={}):
            result = self.engine.download_playlist(self.tracks[:1])[0]
        self.assertEqual(self.engine.resolver.resolve.call_count, 2)
        self.assertEqual(result.status, DownloadStatus.FAILED)
        self.assertEqual(result.attempt_count, 2)
        self.assertEqual(sum(e.type==EngineEventType.TRACK_FAILED for e in self.events), 1)

    @patch("antra.core.track_watch.IDLE_SECONDS", 0.25)
    def test_growth_resets_idle_window(self):
        def slow(result, base):
            path = base + ".flac"
            with open(path, "wb") as f:
                for _ in range(9):
                    f.write(b"chunk")
                    f.flush()
                    time.sleep(.055)
            return path
        adapter = Mock()
        adapter.download = slow
        self.assertEqual(Path(TrackWatch().transfer(adapter,None,self.base)).stat().st_size, 45)

    def test_cancel_prevents_retry(self):
        self.engine.controller = DownloadController()
        def cancel(*args,**kwargs):
            self.engine.controller.cancel()
            raise TrackStalled("download")
        self.engine.download_track = Mock(side_effect=cancel)
        self.engine.download_playlist(self.tracks)
        self.assertEqual(self.engine.download_track.call_count,1)
