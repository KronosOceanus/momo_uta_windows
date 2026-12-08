import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import tools


class TestTools(unittest.TestCase):
    def test_env_tool_has_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            p.write_text("tool", encoding="utf-8")
            if os.name != "nt":
                p.chmod(p.stat().st_mode | stat.S_IXUSR)
            with patch.dict(os.environ, {"MOMO_FFMPEG": str(p)}), \
                 patch.object(tools, "BUNDLE", Path(tmp) / "bundle"), \
                 patch.object(tools.shutil, "which", return_value=None):
                self.assertEqual(tools.find_tool("ffmpeg", "MOMO_FFMPEG"), str(p))

    def test_bundle_bin_is_searched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bundle"
            b = root / "bin"
            b.mkdir(parents=True)
            p = b / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            p.write_text("tool", encoding="utf-8")
            if os.name != "nt":
                p.chmod(p.stat().st_mode | stat.S_IXUSR)
            with patch.object(tools, "BUNDLE", root), \
                 patch.object(tools.shutil, "which", return_value=None):
                self.assertEqual(tools.find_tool("ffmpeg"), str(p))
    @unittest.skipUnless(os.name == "nt", "Windows tool search")
    def test_windows_suffix_and_winget_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "local"
            tool = local / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
            tool.parent.mkdir(parents=True)
            tool.write_text("tool", encoding="utf-8")
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local), "PATHEXT": ".EXE"}), \
                 patch.object(tools, "BUNDLE", root / "bundle"), \
                 patch.object(tools.shutil, "which", return_value=None):
                self.assertEqual(tools.find_tool("ffmpeg"), str(tool))
                invalid = root / "fake.txt"
                invalid.write_text("not executable", encoding="utf-8")
                with patch.dict(os.environ, {"MOMO_FFMPEG": str(invalid)}):
                    self.assertEqual(tools.find_tool("ffmpeg", "MOMO_FFMPEG"), str(tool))


if __name__ == "__main__":
    unittest.main()
