"""Local safeguards shared by downloads and the read-only versions scan."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import threading

from antra.utils.runtime import get_app_data_dir

RESERVE = 5 * 1024 ** 3
paused = threading.Event()


def report(**fields):
    if os.environ.get("ANTRA_QUEUE_METRICS") == "1":
        print(json.dumps(dict(type="queue_metrics", **fields)), flush=True)


class LowSpace(Exception):
    pass


def check_space(path):
    volume = Path(path).resolve()
    while not volume.exists() and volume != volume.parent:
        volume = volume.parent
    free = shutil.disk_usage(volume).free
    if free < RESERVE:
        paused.set()
        report(low_space=True, free=free)
        raise LowSpace("Under 5 GiB free on the music volume. Free space and resume.")
    report(free=free)


def version_conflict(left, right):
    # Only reject positive contradictions. A catalogue may omit a qualifier.
    for pattern in (r"\b(mono|stereo)\b", r"\btake\s*#?(\d+)\b",
                    r"\bset\s*#?(\d+)\b", r"\b(\d{4})\s+(?:re)?mix\b",
                    r"\b(?:re)?mix\s+(\d{4})\b", r"\bremaster(?:ed)?\s+(\d{4})\b"):
        a, b = (re.search(pattern, s or "", re.I) for s in (left, right))
        if a and b and a[1].lower() != b[1].lower():
            return True
    return False


def stamp(path):
    s = os.stat(path)
    return f"v1/{s.st_dev}/{s.st_ino}/{s.st_size}/{s.st_mtime_ns}/{s.st_ctime_ns}"


def cached_check(path, duration, validate):
    # The index never looks up a different file or makes a skip decision.
    key = json.dumps([os.path.realpath(path), duration])
    before = stamp(path)
    try:
        db = get_app_data_dir() / "verified.sqlite"
        with closing(sqlite3.connect(db, timeout=.2)) as con:
            con.execute("CREATE TABLE IF NOT EXISTS checked (id TEXT PRIMARY KEY, stamp TEXT)")
            if con.execute("SELECT stamp FROM checked WHERE id=?", (key,)).fetchone() == (before,):
                return
    except (OSError, sqlite3.Error):
        return validate(path, duration)
    validate(path, duration)
    if stamp(path) == before:
        try:
            with closing(sqlite3.connect(db, timeout=.2)) as con, con:
                con.execute("INSERT OR REPLACE INTO checked VALUES (?,?)", (key, before))
        except sqlite3.Error:
            pass


PROVIDERS = {"tidal": "tidal", "tidal_mirror": "tidal", "hifi": "tidal",
             "qobuz": "qobuz", "qobuz_mirror": "qobuz", "apple": "apple",
             "amazon": "amazon", "deezer": "deezer", "deezer_mirror": "deezer"}


def enabled_providers():
    """Read the desktop's atomic preference snapshot, including while a job runs."""
    path = os.getenv("ANTRA_PROVIDER_CONFIG")
    if not path:
        return None
    try:
        settings = json.loads(Path(path).read_text(encoding="utf-8"))
        choices = settings.get("download_sources") or [settings.get("download_source", "auto")]
        if "auto" in choices:
            return frozenset(PROVIDERS.values())
        return frozenset(choices).intersection(PROVIDERS.values())
    except (OSError, ValueError, TypeError, AttributeError):
        # Never broaden a selection on a read error.
        return frozenset()


def allowed(name, choices):
    return choices is None or PROVIDERS.get(name) in choices
