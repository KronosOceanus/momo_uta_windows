"""Portable Demucs resolution checks for full and external Windows installs."""
import sys
import unittest
from unittest.mock import patch

from momo_player.core import vocals


class TestDemucsCommandResolution(unittest.TestCase):
    def test_frozen_app_prefers_configured_external_command_over_bundled_module(self):
        with patch.dict("os.environ", {"MOMO_DEMUCS": "C:/tools/custom-demucs.exe"}), \
             patch("importlib.import_module", return_value=object()), \
             patch.object(vocals.sys, "frozen", True, create=True), \
             patch.object(vocals.TOOLS, "find_tool", return_value="C:/tools/custom-demucs.exe"):
            self.assertEqual(vocals._demucs_cmd(), ["C:/tools/custom-demucs.exe"])

    def test_frozen_app_uses_embedded_demucs_subcommand(self):
        with patch("importlib.import_module", return_value=object()), \
             patch.object(vocals.sys, "frozen", True, create=True), \
             patch.object(vocals.TOOLS, "find_tool", return_value=None):
            self.assertEqual(vocals._demucs_cmd(), [sys.executable, "--momo-demucs"])

    def test_frozen_app_uses_external_command_when_embedded_import_fails(self):
        with patch("importlib.import_module", side_effect=ImportError("demucs missing")), \
             patch.object(vocals.sys, "frozen", True, create=True), \
             patch.object(vocals.TOOLS, "find_tool", return_value="C:/tools/demucs.exe"):
            self.assertEqual(vocals._demucs_cmd(), ["C:/tools/demucs.exe"])

    def test_frozen_app_errors_clearly_when_no_demucs_entrypoint_exists(self):
        with patch("importlib.import_module", side_effect=ImportError("demucs missing")), \
             patch.object(vocals.sys, "frozen", True, create=True), \
             patch.object(vocals.TOOLS, "find_tool", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "MOMO_DEMUCS"):
                vocals._demucs_cmd()

    def test_explicit_override_is_not_silently_replaced_when_invalid(self):
        with patch.dict("os.environ", {"MOMO_DEMUCS": "C:/tools/missing-demucs.exe"}), \
             patch.object(vocals.TOOLS, "find_tool", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "C:/tools/missing-demucs.exe"):
                vocals._demucs_cmd()

    def test_external_momo_demucs_is_supported_when_module_is_missing(self):
        with patch("importlib.import_module", side_effect=ImportError("no module")), \
             patch.object(vocals.sys, "frozen", False, create=True), \
             patch.object(vocals.TOOLS, "find_tool", return_value="C:/tools/demucs.exe"):
            self.assertEqual(vocals._demucs_cmd(), ["C:/tools/demucs.exe"])

    def test_missing_module_and_executable_falls_back_to_python_module(self):
        with patch("importlib.import_module", side_effect=ImportError("no module")), \
             patch.object(vocals.sys, "frozen", False, create=True), \
             patch.object(vocals.TOOLS, "find_tool", return_value=None):
            self.assertEqual(vocals._demucs_cmd(), [sys.executable, "-m", "demucs"])


if __name__ == "__main__":
    unittest.main()
