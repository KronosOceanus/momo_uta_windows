"""Native-only media backend policy tests."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import media, tools
from momo_player.web import page


class TestMediaBackendPolicy(unittest.TestCase):
    def test_default_backend_is_native(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(tools.selected_media_backend(), "native")
            self.assertEqual(media.backend(), "native")

    def test_legacy_auto_and_ffmpeg_modes_are_rejected_by_tools_and_media(self):
        for value in ("auto", "ffmpeg", "bogus", ""):
            with self.subTest(value=value), patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": value}):
                with self.assertRaisesRegex(ValueError, "only supports native"):
                    tools.selected_media_backend()
                with self.assertRaisesRegex(media.MediaError, "only supports native"):
                    media.backend()

    def test_media_calls_reject_legacy_backend_before_work(self):
        with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "ffmpeg"}), \
             patch.object(media, "_spawn", side_effect=AssertionError("helper spawned")):
            with self.assertRaisesRegex(media.MediaError, "only supports native"):
                media.start_pcm("input.wav", 16_000)
            with self.assertRaisesRegex(media.MediaError, "only supports native"):
                media.probe("input.wav")
            with self.assertRaisesRegex(media.MediaError, "only supports native"):
                media.to_wav("input.wav", "output.wav")

    def test_missing_tools_finds_frozen_bundled_helper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "momo-uta-full.exe"
            exe.write_bytes(b"stub")
            helper = root / "native" / "momo-media.exe"
            helper.parent.mkdir()
            helper.write_bytes(b"stub")
            with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "native"}, clear=True), \
                 patch.object(media.sys, "frozen", True, create=True), \
                 patch.object(media.sys, "executable", str(exe)), \
                 patch.object(media, "BUNDLE", root / "bundle"), \
                 patch.object(tools, "demucs_available", return_value=True):
                self.assertEqual(tools.missing_tools(), [])

    def test_missing_tools_finds_source_build_helper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper = root / "dist" / "native" / "momo-media.exe"
            helper.parent.mkdir(parents=True)
            helper.write_bytes(b"stub")
            with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "native"}, clear=True), \
                 patch.object(media.sys, "frozen", False, create=True), \
                 patch.object(media, "BUNDLE", root), \
                 patch.object(tools, "demucs_available", return_value=True):
                self.assertEqual(tools.missing_tools(), [])

    def test_invalid_backend_page_warning_does_not_claim_bundled_helper_missing(self):
        with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "ffmpeg"}, clear=True), \
             patch.object(media, "media_path", return_value="momo-media.exe"), \
             patch.object(tools, "demucs_available", return_value=True):
            html = page()
        self.assertIn(r"MOMO_MEDIA_BACKEND \u65e0\u6548", html)
        self.assertNotIn("momo-media（重新安装 Windows 包", html)

    def test_missing_tools_reports_native_helper_and_demucs(self):
        with patch.object(media, "media_path", return_value=None), \
             patch.object(tools, "demucs_available", return_value=False):
            self.assertEqual(tools.missing_tools(), ["momo-media", "demucs"])

    def test_missing_tools_reports_invalid_media_backend(self):
        with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "ffmpeg"}), \
             patch.object(media, "media_path", return_value="momo-media.exe"), \
             patch.object(tools, "demucs_available", return_value=True):
            self.assertEqual(tools.missing_tools(), ["media_backend"])

    def test_missing_tools_does_not_report_ffmpeg(self):
        with patch.object(media, "media_path", return_value="momo-media.exe"), \
             patch.object(tools, "demucs_available", return_value=True):
            with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "native"}):
                self.assertEqual(tools.missing_tools(), [])

    def test_ffmpeg_is_not_a_special_tool_lookup(self):
        with patch.object(tools, "_candidates", return_value=[]), \
             patch.object(tools.shutil, "which", return_value=None):
            self.assertIsNone(tools.find_tool("ffmpeg"))


if __name__ == "__main__":
    unittest.main()
