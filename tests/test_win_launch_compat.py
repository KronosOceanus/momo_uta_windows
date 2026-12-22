import os
import tempfile
import unittest
from pathlib import Path

from momo_uta_app import __main__ as APP_MAIN


class TestWindowsLaunchCompat(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows alternate data streams")
    def test_strip_zone_identifiers_removes_motw_from_nested_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nested = root / "sub"
            nested.mkdir()
            target = nested / "Python.Runtime.dll"
            target.write_text("x", encoding="utf-8")
            ads = str(target) + ":Zone.Identifier"
            Path(ads).write_text("[ZoneTransfer]\r\nZoneId=3\r\n", encoding="utf-8")
            self.assertTrue(os.path.exists(ads))
            self.assertEqual(APP_MAIN._strip_zone_identifiers(root), 1)
            self.assertFalse(os.path.exists(ads))
            self.assertTrue(target.is_file())
            self.assertEqual(APP_MAIN._strip_zone_identifiers(root), 0)

    def test_pythonnet_failure_is_not_reported_as_webview2_missing(self):
        inner = RuntimeError(
            "Failed to resolve Python.Runtime.Loader.Initialize from "
            r"C:\bundle\_internal\pythonnet\runtime\Python.Runtime.dll")
        self.assertTrue(APP_MAIN._is_pythonnet_error(inner))
        wrapped = RuntimeError("无法启动")
        wrapped.__cause__ = inner
        self.assertTrue(APP_MAIN._is_pythonnet_error(wrapped))
        self.assertFalse(APP_MAIN._is_pythonnet_error(
            RuntimeError("WebView2 runtime is not installed")))

    def test_webview2_wrapper_distinguishes_pythonnet_errors(self):
        source = (Path(__file__).resolve().parents[1] / "src" / "momo_uta_app" /
                  "__main__.py").read_text("utf-8")
        self.assertIn("_strip_zone_identifiers(Path(sys.executable).resolve().parent)", source)
        self.assertIn("_check_windows_clr()", source)
        self.assertIn("if _is_pythonnet_error(e):", source)


if __name__ == "__main__":
    unittest.main()
