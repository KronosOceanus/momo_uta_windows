import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_uta_app import __main__ as APP_MAIN
from momo_uta_app import lifecycle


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

    def test_all_legacy_private_entrypoint_names_remain_importable(self):
        legacy_names = (
            "_acquire_instance_lock", "_already_running", "_set_windows_app_id",
            "_wait_for_shutdown", "_run_app", "_run_demucs", "_show_startup_error", "main",
        )
        for name in legacy_names:
            with self.subTest(name=name):
                self.assertTrue(hasattr(APP_MAIN, name))
                self.assertIn(name, APP_MAIN.__all__)

    def test_windows_clr_check_accepts_import_and_wraps_failure(self):
        with patch.object(lifecycle.sys, "platform", "win32"), \
             patch("importlib.import_module", return_value=object()) as import_module:
            lifecycle._check_windows_clr()
        import_module.assert_called_once_with("clr")

        with patch.object(lifecycle.sys, "platform", "win32"), \
             patch("importlib.import_module", side_effect=ImportError("pythonnet unavailable")):
            with self.assertRaisesRegex(RuntimeError, "pythonnet unavailable"):
                lifecycle._check_windows_clr()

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
                  "lifecycle.py").read_text("utf-8")
        self.assertIn("_strip_zone_identifiers(Path(sys.executable).resolve().parent)", source)
        self.assertIn("_check_windows_clr()", source)
        self.assertIn("if _is_pythonnet_error(exc):", source)
        self.assertLess(source.index("_strip_zone_identifiers(Path(sys.executable).resolve().parent)"),
                        source.index("logsetup.setup()"))
        runtime = source[source.index("def start_runtime"):]
        self.assertLess(runtime.index("_check_windows_clr()"), runtime.index("make_server("))
        self.assertLess(runtime.index("_check_windows_clr()"), runtime.index("VOC.start_model_prefetch()"))
        self.assertLess(runtime.index("_check_windows_clr()"), runtime.index("import webview"))


if __name__ == "__main__":
    unittest.main()
