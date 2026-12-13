"""Bound idle time independently for each song. No timer runs in the queue."""
from concurrent.futures import Future, wait
from antra.core.reliability import report
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time


IDLE_SECONDS = 120.0


class TrackStalled(Exception):
    def __init__(self, phase, source=None):
        self.source = source
        super().__init__(f"No progress for {IDLE_SECONDS:g}s during {phase}" +
                         (f" ({source})" if source else ""))


def background(fn, *args, **kwargs):
    """Isolate blocking I/O. An abandoned network call must not join at process exit."""
    future = Future()

    def run():
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as exc:
            future.set_exception(exc)

    threading.Thread(target=run, daemon=True, name="antra-track-io").start()
    return future


def written(folder):
    # Only this attempt's staging directory counts. Ignore unrelated jobs,
    # log traffic, repeated status events and empty/recreated partial files.
    try:
        return sum(f.stat().st_size for f in Path(folder).rglob("*")
                   if not f.is_symlink() and f.is_file())
    except OSError:
        return 0


class TrackWatch:
    def __init__(self, controller=None):
        self.controller = controller
        self.progress()

    def progress(self):
        self.last = time.monotonic()

    def check(self, phase, source=None):
        if self.controller and self.controller.is_paused():
            self.progress()
        if time.monotonic() - self.last >= IDLE_SECONDS:
            raise TrackStalled(phase, source)

    def run(self, phase, fn, *args, folder=None, source=None, **kwargs):
        self.check(phase, source)
        report(phase=phase, provider=source)
        return self.await_result(background(fn, *args, **kwargs), phase, folder, source)

    def await_result(self, future, phase, folder=None, source=None):
        peak = 0
        sampled = time.monotonic()
        while not future.done():
            remaining = self.last + IDLE_SECONDS - time.monotonic()
            if wait([future], timeout=max(0, min(1, IDLE_SECONDS / 5, remaining))).done:
                break
            if folder:
                size = written(folder)
                if size > peak:
                    now = time.monotonic()
                    report(phase=phase, provider=source, speed=(size-peak)/max(.001, now-sampled))
                    sampled = now
                    peak = size
                    self.progress()
            if self.controller and self.controller.is_cancelled():
                raise TrackStalled(phase, source)
            self.check(phase, source)
        return future.result()

    def transfer(self, adapter, result, output_base):
        # Never give a detachable writer a real library path. Only this calling
        # thread can promote a successful transfer. A late result is discarded.
        with TemporaryDirectory(prefix=".antra-transfer-", dir=os.path.dirname(output_base) or ".") as folder:
            base = os.path.join(folder, "audio")
            candidate = self.run("download", adapter.download, result, base,
                                 folder=folder, source=adapter.name)
            if not candidate or not os.path.isfile(candidate):
                raise ValueError("No audio file delivered")
            destination = output_base + os.path.splitext(candidate)[1]
            os.replace(candidate, destination)
            self.progress()
            return destination
