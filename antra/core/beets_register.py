"""Register a batch in place via installed beets. Never run an importer or move files."""
from collections import defaultdict
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys


def register(lib, paths):
    from beets.dbcore.query import PathQuery
    from beets.library import Item
    grouped = defaultdict(list)
    for path, folder in paths:
        path = Path(path)
        if not path.is_file() or path.is_symlink():
            continue
        item = Item.from_path(os.fsencode(path))
        group = (folder, item.albumartist, item.album, item.get("barcode") or "", item.mb_albumid or "")
        grouped[group].append(item)

    count = 0
    with lib.transaction():
        for (folder, artist, album, barcode, mbid), items in grouped.items():
            present = list(lib.items(PathQuery("path", os.fsencode(folder))))
            known = {i.path for i in present}
            new = []
            for item in items:
                if item.path not in known:
                    known.add(item.path)
                    new.append(item)
            if not new:
                continue
            ids = {i.album_id for i in present if i.album_id and i.albumartist == artist and i.album == album
                   and (i.get("barcode") or "") == barcode and (i.mb_albumid or "") == mbid}
            if len(ids) == 1:
                for item in new:
                    item.album_id = next(iter(ids))
                    lib.add(item)
            else:
                created = lib.add_album(new)
                cover = Path(folder) / "cover.jpg"
                if cover.is_file():
                    created.artpath = os.fsencode(cover)
                    created.store()
            count += len(new)
    return count


def completed_paths(results, organizer):
    return [(os.path.abspath(r.file_path), organizer.release_folder_for(r.file_path))
            for r in results if r.status.value == "completed" and r.file_path and not r.tags_problem]


class BeetsWriter:
    """One local process per job. Send each finished path while the next file downloads."""
    def __init__(self, organizer):
        self.organizer = organizer
        self.child = None
        candidates = []
        if sys.platform == "darwin":
            candidates.extend(Path(base) / "opt/beets/libexec/bin/python"
                              for base in ("/opt/homebrew", "/usr/local"))
        if sys.platform.startswith("linux"):
            # Keep the venv path intact when the pipx entry point is a symlink.
            beet = shutil.which("beet")
            if beet:
                candidates.append(Path(beet).resolve().with_name("python3"))
            candidates.extend([Path.home() / ".local/share/pipx/venvs/beets/bin/python",
                               Path("/usr/bin/python3")])
        self.python = next((path for path in candidates if path.is_file() and
                            os.access(path, os.X_OK) and (path.parent / "beet").is_file()), None)
        self.enabled = self.python is not None

    def send(self, results):
        if not self.enabled:
            return
        try:
            rows = completed_paths(results, self.organizer)
            if not rows:
                return
            if self.child is None:
                self.child = subprocess.Popen(
                    [str(self.python), "-I", str(Path(__file__).with_suffix(".py"))],
                    stdin=subprocess.PIPE, text=True, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env={k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR", "BEETSDIR", "XDG_CONFIG_HOME") if k in os.environ})
            self.child.stdin.write(json.dumps(rows) + "\n")
            self.child.stdin.flush()
        except Exception as exc:
            self.enabled = False
            logging.getLogger(__name__).warning("[beets] Registration unavailable (%s)", type(exc).__name__)

    def close(self):
        if self.child:
            try:
                self.child.stdin.close()
                if self.child.wait(timeout=60):
                    raise RuntimeError("Registration incomplete")
            except Exception:
                logging.getLogger(__name__).warning("[beets] Check registration. Audio files are safe.")
                if self.child.poll() is None:
                    self.child.terminate()


if __name__ == "__main__":
    from beets import config, library
    config.read()
    db = config["library"].as_filename()
    if not os.path.isfile(db):
        sys.exit("No existing beets database")
    lib = library.Library(db, config["directory"].as_filename())
    failed = False
    for line in sys.stdin:
        try:
            register(lib, json.loads(line))
        except Exception:
            failed = True
    sys.exit(int(failed))
