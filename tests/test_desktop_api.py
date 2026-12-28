"""W-24 extracted Windows desktop API tests."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock

from momo_uta_app.api import DesktopApi


class TestDesktopApi(unittest.TestCase):
    def setUp(self):
        self.webview = types.ModuleType("webview")
        self.webview.FileDialog = types.SimpleNamespace(OPEN="open", SAVE="save", FOLDER="folder")
        self.old_webview = sys.modules.get("webview")
        sys.modules["webview"] = self.webview

    def tearDown(self):
        if self.old_webview is None:
            sys.modules.pop("webview", None)
        else:
            sys.modules["webview"] = self.old_webview

    def test_shutdown_and_url_allowlist(self):
        quit_coord = Mock()
        opened = []
        api = DesktopApi(lambda: Mock(), quit_coord, open_external=opened.append)
        self.assertEqual(api.shutdown_ready(True, 3), quit_coord.shutdown_ready.return_value)
        target = "https://github.com/KronosOceanus/momo_uta_windows/releases/tag/v1.7.0-win"
        self.assertEqual(api.open_url(target), {"ok": True})
        for invalid in (target.replace("momo_uta_windows", "momo_uta"),
                        target.replace("github.com", "evil.example"),
                        target.removesuffix("-win"), target + "?extra=1"):
            with self.subTest(url=invalid):
                self.assertFalse(api.open_url(invalid)["ok"])
        self.assertEqual(opened, [target])

    def test_data_dir_uses_injected_state_and_opener(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "data"
            opened = []
            api = DesktopApi(lambda: None, Mock(), state_data=state, open_external=opened.append)
            result = api.open_data_dir()
            self.assertTrue(state.is_dir())
            self.assertEqual(opened, [str(state)])
            self.assertEqual(result["path"], str(state))

    def test_save_alt_lrc_and_load_utf8_sig(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lyrics.lrc"
            dialog = Mock(side_effect=[str(path), [str(path)]])
            api = DesktopApi(lambda: Mock(), Mock(), file_dialog=dialog)
            self.assertEqual(api.save_text("bad:name.txt", "nhlrc", "[00:01]LRC"), str(path))
            self.assertEqual(path.read_text("utf-8"), "[00:01]LRC")
            path.write_text("\ufeff[00:01]歌", encoding="utf-8")
            self.assertEqual(api.pick_lrc_text(), {"name": "lyrics.lrc", "text": "[00:01]歌"})

    def test_pick_any_uses_multi_file_compat(self):
        window = Mock()
        api = DesktopApi(lambda: window, Mock())
        api.pick_files = Mock(return_value=["a.wav"])
        self.assertEqual(api.pick_any(), ["a.wav"])


if __name__ == "__main__":
    unittest.main()
