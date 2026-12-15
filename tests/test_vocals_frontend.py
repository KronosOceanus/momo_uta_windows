import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1] / "src" / "momo_player" / "static"


class TestVocalsFrontend(unittest.TestCase):
    def test_success_refreshes_authoritative_song_payload_for_same_uid(self):
        source = (ROOT / "vocals.js").read_text("utf-8")
        self.assertIn("refreshSong(uid)", source)
        self.assertIn("String(song.uid)===String(uid)", source)
        self.assertIn("showSong(song)", source)

    def test_app_wires_song_refresh_without_audio_reload(self):
        source = (ROOT / "app.js").read_text("utf-8")
        self.assertIn("refreshSong: uid => api('/api/song/'+encodeURIComponent(uid))", source)
        self.assertIn("loadWave: force => waveform.load(force)", source)

    def test_refresh_is_guarded_by_current_view_uid(self):
        source = (ROOT / "vocals.js").read_text("utf-8")
        self.assertIn("if(isViewedSong(uid) && song && String(song.uid)===String(uid))", source)


if __name__ == "__main__":
    unittest.main()
