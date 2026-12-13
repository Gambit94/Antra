"""Offline workflow, real audio, no access to an existing beets library."""
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import numpy as np
from PIL import Image
from mutagen import File
from antra.core.engine import DownloadEngine, EngineConfig
from antra.core.audio_features import estimate
from antra.core.beets_register import completed_paths
from antra.core.release_tags import release_jobs
from antra.core.models import DownloadStatus, DownloadResult
from antra.core.resolver import SourceResolver
from antra.utils.organizer import LibraryOrganizer
from antra.utils.runtime import get_ffmpeg_exe
from antra.utils.tagger import ArtworkPreferences
from tools.test_best_depth import Mirror, song


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Library"
        self.org = LibraryOrganizer(str(self.root), full_albums=True, playlist_storage_mode="library",
                                    folder_structure_template="{album_artist}/{album}",
                                    album_track_filename_template="{track} {title}",
                                    featured_artists_mode="move")
        self.track = song()
        self.track.track_number = 7
        self.track.artists.append("Guest")
        self.track.genres = ["Rock"]
        self.track.lyrics = "Text"
        self.track.synced_lyrics = "[00:01.00]Text\n[00:45.00]Too late"
        self.track.artwork_url = "https://example.invalid/art"

    def test_register_only_completed(self):
        rows = [DownloadResult(self.track, state, str(self.root / "Song.flac"))
                for state in (DownloadStatus.COMPLETED, DownloadStatus.FAILED,
                              DownloadStatus.SKIPPED, DownloadStatus.CANCELLED)]
        self.assertEqual(len(completed_paths(rows, self.org)), 1)

    def test_tempo_and_key(self):
        t = np.arange(11025 * 12) / 11025
        for bpm in [72, 90, 120, 155, 175]:
            y = sum(np.sin(t * 2 * np.pi * f) for f in (261.63, 329.63, 392))
            tempo, key = estimate(y * np.exp(-10 * (t % (60/bpm))))
            self.assertLessEqual(abs(tempo - bpm), 1)
            self.assertEqual(key, "C")
        self.assertEqual(estimate(t*0), (None, None))

    @patch("antra.core.release_tags._mb_get")
    def test_release_lookup(self, get):
        t = self.track
        folder = self.org._album_folder(t)
        folder.mkdir(parents=True)
        (folder / "album.json").write_text(json.dumps({"release": {"upc": "123456789012"}}))
        get.side_effect = [{"releases": [{"barcode": "123456789012", "id": "release"}]},
                           {"id": "release", "media": [{"position": 1, "tracks": [
                               {"title": "Tone!", "position": 3, "recording": {"id": "rec","isrcs": [t.isrc]}}]}]}]
        job = release_jobs([t], self.org)[id(t)]
        job.run()
        job.run()
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[0].args[1]["query"], "barcode:123456789012")
        self.assertEqual((t.track_number, t.title, t.mb_recording), (3, "Tone!", "rec"))

    @patch("antra.core.release_tags._mb_get", return_value={"releases": [{"title":"Unrelated"}]})
    def test_no_match(self, get):
        t = self.track
        release_jobs([t], self.org)[id(t)].run()
        self.assertEqual((t.track_number, t.title), (7, "Tone"))

    @patch("antra.core.beets_register.BeetsWriter")
    @patch("antra.core.release_tags.lookup", return_value=None)
    @patch("antra.core.metadata_enricher.MetadataEnricher.enrich")
    def test_named_playlist_album_gets_its_own_copy(self, enrich, lookup, writer):
        data = self.root.parent / "source.flac"
        subprocess.run([get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=8",
                        "-sample_fmt", "s16", str(data)], check=True)
        source = Mirror("one", 16, data.read_bytes())
        def run():
            org = LibraryOrganizer(str(self.root), full_albums=True, library_index_enabled=False,
                                   playlist_storage_mode="library")
            return DownloadEngine(SourceResolver([source], "lossless"), org,
                                  config=EngineConfig(output_format="lossless", fetch_lyrics=False))
        t = song()
        t.request_kind, t.track_number, t.genres = "album", 7, ["Rock"]
        album = run().download_track(t)
        before = Path(album.file_path).read_bytes()
        t = song()
        t.album, t.track_number, t.request_kind, t.playlist_name = "Hits", 4, "playlist", "Car"
        result = run().download_playlist([t], complete_playlist=True)[0]
        self.assertEqual(result.status, DownloadStatus.COMPLETED)
        self.assertEqual(source.calls, 2)
        self.assertNotEqual(album.file_path, result.file_path)
        ref = (self.root / "Car.m3u8").read_text().splitlines()[1]
        self.assertEqual(self.root.resolve() / ref, Path(result.file_path).resolve())
        self.assertEqual(before, Path(album.file_path).read_bytes())
        t.request_kind, t.playlist_name, t.genres = "album", None, ["Rock"]
        self.assertEqual(run().download_track(t).status, DownloadStatus.SKIPPED)
        self.assertEqual(source.calls, 2)

    @patch("antra.core.beets_register.BeetsWriter")
    @patch("antra.core.release_tags.lookup", return_value=None)
    @patch("antra.core.metadata_enricher.MetadataEnricher.enrich")
    @patch("antra.utils.tagger.requests.get")
    def test_portable_playlist(self, get, enrich, lookup, writer):
        from copy import deepcopy
        img = io.BytesIO()
        Image.new("RGB", (1400,1400), "blue").save(img, format="JPEG")
        get.return_value = Mock(content=img.getvalue(), headers={"Content-Type":"image/jpeg"})
        first = self.track
        first.playlist_name = "Música"
        first.request_kind = "playlist"
        second = deepcopy(first)
        second.title, second.isrc, second.track_number = "Two", "USAAA2600002", 3
        tracks = [first, second, deepcopy(first)]
        for i,t in enumerate(tracks, 1):
            t.playlist_position = i
            t.duration_ms = 12000
        t = np.arange(11025*12)/11025
        y = sum(np.sin(t*2*np.pi*f) for f in (261.63,329.63,392))*.25*np.exp(-10*(t%.5))
        path = self.root.parent / "test.flac"
        subprocess.run([get_ffmpeg_exe(),"-v","error","-f","f32le","-ar","11025","-ac","1","-i","-",
                        "-ar","44100","-sample_fmt","s16",str(path)],input=y.astype("<f4").tobytes(),check=True)
        src = Mirror("one", 16, path.read_bytes())
        engine = DownloadEngine(SourceResolver([src], "lossless"), self.org, config=EngineConfig(
            output_format="lossless", max_workers=2, fetch_lyrics=False, save_cover_art_sidecar=True,
            artwork_prefs=ArtworkPreferences(local_artwork_size=1000)))
        results = engine.download_playlist(tracks, complete_playlist=True)
        self.assertEqual(len(completed_paths(results, self.org)), 2)
        self.assertEqual(src.calls, 2)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(lookup.call_count, 1)
        self.org.write_playlist_manifest("Música", [results[0].file_path], partial=True)
        dest = self.root.parent / "Android"
        shutil.move(self.root, dest)
        lines = (dest / "Música.m3u8").read_text().splitlines()[1:]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], lines[2])
        self.assertTrue(lines[0].startswith("Fixture/Offline/07 Tone (feat. Guest)"), lines)
        self.assertTrue(lines[1].startswith("Fixture/Offline/03 Two"))
        for line in lines:
            audio = File(dest / line)
            self.assertEqual(audio["initialkey"], ["C"])
            self.assertEqual(audio["bpm"], ["120"])
            self.assertEqual(audio["genre"], ["Rock"])
            self.assertEqual(audio["lyrics"], ["Text"])
            self.assertEqual(audio["syncedlyrics"], ["[00:01.00]Text"])
            self.assertEqual((dest / line).with_suffix(".lrc").read_text(), "[00:01.00]Text")
            self.assertEqual(audio.pictures[0].width, 1000)
            self.assertEqual(audio.pictures[0].data, ((dest / line).parent / "cover.jpg").read_bytes())
