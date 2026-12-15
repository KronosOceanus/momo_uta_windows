import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import media, tools


class TestTools(unittest.TestCase):
    def test_env_tool_has_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            p.write_text("tool", encoding="utf-8")
            if os.name != "nt":
                p.chmod(p.stat().st_mode | stat.S_IXUSR)
            with patch.dict(os.environ, {"MOMO_FFMPEG": str(p)}), \
                 patch.object(media, "BUNDLE", Path(tmp) / "bundle"), \
                 patch.object(tools.shutil, "which", return_value=None):
                self.assertEqual(tools.find_tool("ffmpeg", "MOMO_FFMPEG"), str(p))

    def test_ffmpeg_is_not_found_implicitly_from_bundle_or_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundled = Path(tmp) / "bundle" / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            bundled.parent.mkdir(parents=True)
            bundled.write_text("tool", encoding="utf-8")
            with patch.object(media, "BUNDLE", bundled.parents[1]), \
                 patch.object(tools.shutil, "which", return_value=str(bundled)), \
                 patch.dict(os.environ, {"MOMO_FFMPEG": "", "MOMO_MEDIA_BACKEND": "native"}):
                self.assertIsNone(tools.find_tool("ffmpeg"))
                self.assertNotIn("ffmpeg", tools.missing_tools())

    @unittest.skipUnless(os.name == "nt", "Windows tool search")
    def test_windows_suffix_and_winget_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "local"
            tool = local / "Microsoft" / "WinGet" / "Links" / "demucs.exe"
            tool.parent.mkdir(parents=True)
            tool.write_text("tool", encoding="utf-8")
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local), "PATHEXT": ".EXE"}), \
                 patch.object(tools.shutil, "which", return_value=None):
                self.assertEqual(tools.find_tool("demucs"), str(tool))
                invalid = root / "fake.txt"
                invalid.write_text("not executable", encoding="utf-8")
                with patch.dict(os.environ, {"MOMO_DEMUCS": str(invalid)}):
                    self.assertEqual(tools.find_tool("demucs", "MOMO_DEMUCS"), str(tool))


if __name__ == "__main__":
    unittest.main()
