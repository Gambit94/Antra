"""Conservative, release-scoped matching before filenames are chosen."""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import json
import logging
import re
import threading
import unicodedata

from antra.core.musicbrainz_fetcher import _mb_get

log = logging.getLogger(__name__)
BASE = "https://musicbrainz.org/ws/2/release/"


def norm(value):
    value = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(re.findall(r"\w+", value))


def similarity(a, b):
    return SequenceMatcher(None, norm(a), norm(b)).ratio() if a and b else 0


def sidecar_code(folder, album):
    codes = set()
    for path in folder.glob("*.json"):
        try:
            if path.is_symlink() or path.stat().st_size > 2_000_000:
                continue
            data = json.loads(path.read_text(encoding="utf8"))
            release = data.get("release") or data
            title = release.get("title") or release.get("album")
            if title and norm(title) != norm(album):
                continue
            code = str(release.get("upc") or release.get("barcode") or "")
            if re.fullmatch(r"\d{8,14}", code):
                codes.add(code)
        except (ValueError, AttributeError, OSError, TypeError):
            continue
    return next(iter(codes)) if len(codes) == 1 else None


def artist_name(release):
    credits = release.get("artist-credit") or [{}]
    return credits[0].get("name") or credits[0].get("artist", {}).get("name", "")


def lookup(track, artist, code):
    # Never silently substitute another edition for a supplied barcode.
    if code:
        query = "barcode:" + code
    else:
        query = f'release:"{norm(track.album)}" AND artist:"{norm(artist)}"'
    hits = _mb_get(BASE, {"query": query, "fmt": "json", "limit": 10}).get("releases", [])
    ranked = []
    for r in hits:
        if code and str(r.get("barcode") or "").lstrip("0") != code.lstrip("0"):
            continue
        if track.total_tracks and track.total_discs in (None, 1) and r.get("track-count") and int(r["track-count"]) != track.total_tracks:
            continue
        title_score = similarity(track.album, r.get("title"))
        artist_score = similarity(artist, artist_name(r))
        if not code and (title_score < .94 or artist_score < .92):
            continue
        ranked.append((title_score + artist_score, r["id"]))
    ranked.sort(reverse=True)
    if not ranked or (not code and len(ranked) > 1 and ranked[0][0] - ranked[1][0] < .05):
        return None
    return _mb_get(BASE + ranked[0][1], {"inc": "recordings+artist-credits+genres+isrcs", "fmt": "json"})


def map_tracks(tracks, release):
    rows = [(int(d["position"]), t) for d in release.get("media", []) for t in d.get("tracks", [])]
    used = {}
    mapped = []
    for track in tracks:
        matches = []
        for disc, row in rows:
            rec = row.get("recording", {})
            slot = disc, int(row["position"])
            title = row.get("title") or rec.get("title")
            length = row.get("length") or rec.get("length")
            if not title or (length and track.duration_ms and abs(int(length)-track.duration_ms) > 5000):
                continue
            codes = rec.get("isrcs", [])
            exact = bool(track.isrc and not track.isrc_guessed and track.isrc in codes)
            if codes and track.isrc and not track.isrc_guessed and not exact:
                continue
            score = similarity(re.split(r"(?i)\s*[\[(]?feat\.\s", track.title)[0], title)
            if not exact and score < .89:
                continue
            matches.append((int(exact), score, slot == (track.disc_number or 1, track.track_number), slot, title, rec))
        matches.sort(key=lambda x: x[:3], reverse=True)
        if not matches or (len(matches) > 1 and matches[0][:3] == matches[1][:3]):
            return []
        _, _, _, slot, title, rec = matches[0]
        identity = (track.isrc or track.tidal_track_id or norm(track.title), track.track_number)
        if slot in used and (not track.playlist_name or used[slot] != identity):
            return []
        used[slot] = identity
        mapped.append((track, slot, title, rec))
    return mapped


def release_jobs(tracks, organizer):
    groups = defaultdict(list)
    for t in tracks:
        if t.album and t.album != "Unknown Album":
            artist = (t.album_artists or t.artists or [""])[0]
            groups[(t.album_id or t.upc or norm(artist), norm(t.album), t.upc)].append(t)
    jobs = {}
    for group in groups.values():
        job = ReleaseJob(group, organizer)
        jobs.update((id(t), job) for t in group)
    return jobs


class ReleaseJob:
    """The first worker touching a release prepares it once for all workers."""
    def __init__(self, group, organizer):
        self.group = group
        self.organizer = organizer
        self.lock = threading.Lock()

    def run(self):
        with self.lock:
            if self.group:
                group, self.group = self.group, None
                self.prepare(group, self.organizer)

    @staticmethod
    def prepare(group, organizer):
        first = group[0]
        artist = Counter((t.album_artists or t.artists or ["Unknown Artist"])[0] for t in group).most_common(1)[0][0]
        for t in group:
            t.album_artists = [artist]
        try:
            code = str(first.upc or "").strip()
            if not re.fullmatch(r"\d{8,14}", code):
                code = sidecar_code(organizer._album_folder(first), first.album) if not organizer.flat_library_root else None
            release = lookup(first, artist, code)
            if not release:
                return
            mapped = map_tracks(group, release)
            if not mapped:
                return
            # Retain the source album name, including edition qualifiers, to
            # avoid collapsing a deluxe edition into its standard release.
            for t, (disc, number), title, rec in mapped:
                t.track_number, t.disc_number = number, disc
                t.total_discs = len(release["media"])
                t.title = title
                t.upc = code or release.get("barcode") or t.upc
                t.mb_release = release.get("id")
                t.mb_recording = rec.get("id")
                genres = rec.get("genres") or release.get("genres") or []
                if genres:
                    t.genres = [g["name"] for g in sorted(genres, key=lambda g: -g.get("count", 0))[:3]]
                if not t.artwork_url and t.mb_release and release.get("cover-art-archive", {}).get("front"):
                    t.artwork_url = f"https://coverartarchive.org/release/{t.mb_release}/front-1200"
        except Exception as exc:
            log.warning("Keeping source tags for %s (%s)", first.album, type(exc).__name__)
