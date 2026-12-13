"""Desktop queue policies. CLI-only commands keep their normal service."""
from dataclasses import replace
import threading

from antra.core.reliability import check_space, LowSpace, paused
from antra.core.service import AntraService
from antra.core.track_watch import TrackWatch


class DesktopQueue(AntraService):
    def build_engine(self, cfg, *args, **kwargs):
        # Build all available adapters. The resolver checks the live switches
        # on every search, including for sources re-enabled during this job.
        engine = super().build_engine(replace(cfg, source_preference="auto"), *args, **kwargs)
        if engine.cfg.output_format in {"lossless", "flac", "alac"}:
            engine.cfg.prefetch_resolves = min(2, engine.cfg.max_workers)
        return engine

    def fetch_playlist_tracks(self, playlist, options=None, enrich_override=None, page_callback=None):
        try:
            check_space(self.build_runtime_config(options).output_dir)
        except LowSpace:
            raise SystemExit(0)
        watch = TrackWatch()
        finished = threading.Event()
        delivered = 0

        def progress(rows):
            nonlocal delivered
            if not finished.is_set() and len(rows) > delivered:
                delivered = len(rows)
                watch.progress()
                page_callback(rows)
        try:
            return watch.run("release lookup", super().fetch_playlist_tracks, playlist, options,
                             enrich_override, progress if page_callback else None)
        finally:
            finished.set()

    def enrich_tracks_for_download(self, tracks, playlist, options=None):
        return TrackWatch().run("release enrichment", super().enrich_tracks_for_download,
                                tracks, playlist, options)

    def download_tracks(self, *args, **kwargs):
        results = super().download_tracks(*args, **kwargs)
        if paused.is_set():
            # The desktop receives low_space before exit and retains the job.
            raise SystemExit(0)
        return results
