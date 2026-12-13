"""Manual review of lossless copies. Never consulted by the downloader."""
import hashlib
import json
import os
from pathlib import Path
import re
from collections import defaultdict
from mutagen import File
from mutagen.flac import FLAC
from antra.core.lossless_check import verified_depth
from antra.utils.fsutil import write_atomic


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def inspect_audio(path, root):
    audio = File(path)
    flac = isinstance(audio, FLAC)
    if not flac and getattr(audio.info, "codec", "") != "alac":
        return None

    def tag(key, atom):
        value = (audio.get(key if flac else atom) or [""])[0]
        return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)

    isrc = re.sub(r"[- ]", "", tag("isrc", "----:com.apple.iTunes:ISRC")).upper()
    mbid = tag("musicbrainz_trackid", "----:com.apple.iTunes:MusicBrainz Track Id").lower()
    if re.fullmatch("[A-Z]{2}[A-Z0-9]{3}[0-9]{7}", isrc):
        key = isrc
    elif re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", mbid):
        key = mbid
    else:
        return None
    stat = path.stat()
    audio_id = None
    if flac and audio.info.md5_signature:
        audio_id = f"{audio.info.md5_signature:032x}/{audio.info.sample_rate}/{audio.info.channels}/{audio.info.bits_per_sample}"
    return dict(key=key, audio_id=audio_id, title=tag("title", "©nam") or path.stem, artist=tag("artist", "©ART"),
                album=tag("album", "©alb") or path.parent.name, path=path.relative_to(root).as_posix(),
                codec="FLAC" if flac else "ALAC", bits=audio.info.bits_per_sample,
                hz=audio.info.sample_rate, seconds=round(audio.info.length, 2),
                stamp=f"{stat.st_size}-{stat.st_mtime_ns}")


def inventory(root):
    tracks = defaultdict(list)
    playlists = []
    unreadable = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            p = Path(directory) / name
            if p.is_symlink() or name.startswith("."):
                continue
            if p.suffix.lower() in (".m3u8", ".m3u"):
                playlists.append(p)
            if p.suffix.lower() in (".flac", ".m4a"):
                try:
                    item = inspect_audio(p, root)
                    if item:
                        tracks[item["key"]].append(item)
                except Exception:
                    unreadable += 1
    groups = []
    for copies in tracks.values():
        if len(copies) < 2:
            continue
        copies.sort(key=lambda r: (-r["bits"], -r["hz"], r["path"]))
        duration = [r["seconds"] for r in copies]
        groups.append(dict(id=digest(copies), copies=copies, comparable=max(duration)-min(duration) <= 2))
    by_audio = defaultdict(list)
    for rows in tracks.values():
        for row in rows:
            if row["audio_id"]:
                by_audio[row["audio_id"]].append(row)
    for rows in by_audio.values():
        if len({r["key"] for r in rows}) > 1:
            rows.sort(key=lambda r: r["path"])
            groups.append(dict(id=digest(["audio", rows]), copies=rows,
                               comparable=False, conflict=True))
    groups.sort(key=lambda g: (not g.get("conflict"), g["copies"][0]["title"].casefold()))
    return groups, playlists, unreadable


def checked(root, rel):
    path = root / rel
    if not path.is_relative_to(root) or path.resolve() != path or ".." in path.parts:
        raise ValueError("Unsafe path")
    return path


def restore(root, journal):
    data = json.loads(journal.read_text(encoding="utf-8"))
    for rel in data["files"]:
        path = checked(root, rel)
        backup = checked(root, rel + ".antra-saved")
        if backup.is_file() and path.exists():
            raise ValueError("A new file occupies a saved path. Nothing was overwritten.")
    for rel in data["files"]:
        path = checked(root, rel)
        backup = checked(root, rel + ".antra-saved")
        if backup.is_file():
            backup.rename(path)
        elif not path.is_file():
            raise ValueError("A saved file is missing")
    for rel, before, after in data["lists"]:
        path = checked(root, rel)
        # Later edits win. A revised list still points to the retained track.
        if path.is_file() and path.read_bytes() == after.encode():
            write_atomic(str(path), before.encode())
    journal.rename(journal.with_suffix(".restored"))


def review(directory, request, state_dir):
    root = Path(directory).expanduser().resolve(strict=True)
    if not root.is_dir() or root == root.parent:
        raise ValueError("Choose a music folder")
    action = request.get("action")
    store = Path(state_dir) / "version-history" / digest(str(root))
    journals = sorted(store.glob(".antra-versions-*.json"), key=lambda p: p.stat().st_mtime_ns)
    if action == "undo" and journals:
        restore(root, checked(store, journals[-1].name))
        journals.pop()
    groups, playlists, unreadable = inventory(root)
    if action == "keep":
        group = next((g for g in groups if g["id"] == request.get("id")), None)
        if not group or not group["comparable"]:
            raise ValueError("Scan again. These files changed or their durations differ.")
        copies = group["copies"]
        index = request["index"]
        if type(index) is not int or not 0 <= index < len(copies):
            raise ValueError("Select one version")
        keep = checked(root, copies[index]["path"])
        verified_depth(str(keep))
        others = [checked(root, r["path"]) for i, r in enumerate(copies) if i != index]
        for p in others:
            if os.path.lexists(str(p) + ".antra-saved"):
                raise ValueError("Restore the previous selection first")
        changes = []
        for playlist in playlists:
            before = playlist.read_bytes().decode("utf-8")
            lines = before.splitlines(keepends=True)
            for i, line in enumerate(lines):
                item = line.rstrip("\r\n")
                if not item or item.startswith("#"):
                    continue
                if (playlist.parent / item.replace("\\", "/")).resolve() in others:
                    new = Path(os.path.relpath(keep, playlist.parent)).as_posix()
                    if "\n" in new or "\r" in new:
                        raise ValueError("Unsupported playlist path")
                    lines[i] = ("./" if new.startswith("#") else "") + new + line[len(item):]
            after = "".join(lines)
            if after != before:
                changes.append((playlist.relative_to(root).as_posix(), before, after))
        store.mkdir(parents=True, mode=0o700, exist_ok=True)
        journal = store / (".antra-versions-" + group["id"] + ".json")
        if journal.exists() or journal.is_symlink():
            raise ValueError("Restore the previous selection first")
        data = dict(files=[p.relative_to(root).as_posix() for p in others], lists=changes)
        write_atomic(str(journal), json.dumps(data))
        try:
            for rel, before, after in changes:
                path = checked(root, rel)
                if path.read_bytes() != before.encode():
                    raise ValueError("Playlist changed during review")
                write_atomic(str(path), after.encode())
            for path in others:
                path.rename(str(path) + ".antra-saved")
        except Exception:
            restore(root, journal)
            raise
        groups, _, unreadable = inventory(root)
        journals.append(journal)
    return dict(groups=groups, unreadable=unreadable, undo=bool(journals))
