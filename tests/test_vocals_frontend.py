import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1] / "src" / "momo_player" / "static"


class TestVocalsFrontend(unittest.TestCase):
    def test_success_refreshes_authoritative_song_payload_for_same_uid(self):
        source = (ROOT / "vocals.js").read_text("utf-8")
        self.assertIn("refreshSong(uid)", source)
        self.assertIn("String(song.uid)===String(uid)", source)
        self.assertIn("if(song && String(song.uid)===uid)", source)
        self.assertIn("setSongStatus(uid,song.vocals||committed", source)

    def test_app_wires_song_refresh_without_audio_reload(self):
        source = (ROOT / "app.js").read_text("utf-8")
        self.assertIn("refreshSong: uid => api('/api/song/'+encodeURIComponent(uid))", source)
        self.assertIn("player.onAccompanimentStateChanged(uid)", source)
        self.assertIn("waveform.syncSource?.()", source)
        self.assertNotIn("loadWave: force => waveform.load(force)", source)

    def test_app_composes_player_owned_seek_and_view_timeline_ports(self):
        source = (ROOT / "app.js").read_text("utf-8")
        self.assertIn("seekPlayback: time => player.seekPlayback(time)", source)
        self.assertIn("playingUid: player.playingUid, speedValues: SPEED_VALUES, seekBy: player.seekBy", source)
        self.assertNotIn("duration: controller.duration, seekBy: player.seekBy, seekPlayback: player.seekPlayback", source)
        self.assertIn("beforeViewChange: () => player.refreshPlayingTimeline({reconcile:false})", source)
        editor_call = source[source.index("createEditorView({") : source.index("const editorSession")]
        self.assertIn(
            "refreshPlayingTimeline: (...args) => player.refreshPlayingTimeline(...args)", editor_call)

    def test_refresh_is_guarded_by_current_view_uid(self):
        source = (ROOT / "vocals.js").read_text("utf-8")
        self.assertIn("if(shouldDisplayUid(uid))", source)


if __name__ == "__main__":
    unittest.main()
