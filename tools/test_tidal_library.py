"""Exercise TIDAL library paging without a user account."""
import unittest
from types import SimpleNamespace as Item
from unittest.mock import Mock
from antra.core.external_music_fetcher import ExternalMusicFetcher


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.fetcher = ExternalMusicFetcher(Item(tidal_enabled=True))
        self.items = [Item(id=i, name=f"Song {i}", duration=3) for i in range(1, 104)]
        self.pages = Mock(side_effect=lambda limit, offset: self.items[offset:offset+limit])
        user = Item(playlist_and_favorite_playlists=self.pages, favorites=Item(tracks=self.pages))
        self.fetcher._tidal_session = Mock(return_value=Item(user=user))

    def test_owned_and_saved_playlists(self):
        rows = self.fetcher.tidal_library()["playlists"]
        self.assertEqual(len(rows), 103)
        self.assertEqual(rows[-1]["url"], "https://tidal.com/browse/playlist/103")
        self.assertEqual(self.pages.call_count, 3)

    def test_favorites(self):
        tracks = self.fetcher._fetch_tidal("https://tidal.com/browse/playlist/favorites")
        self.assertEqual(len(tracks), 103)
        self.assertEqual(tracks[-1].tidal_track_id, "103")
        self.assertEqual(tracks[-1].playlist_position, 103)

    def test_no_public_fallback_for_favorites(self):
        self.fetcher._tidal_session.side_effect = RuntimeError("expired")
        self.fetcher._fetch_tidal_public = Mock()
        with self.assertRaises(RuntimeError):
            self.fetcher._fetch_tidal("https://tidal.com/browse/playlist/favorites")
        self.fetcher._fetch_tidal_public.assert_not_called()
