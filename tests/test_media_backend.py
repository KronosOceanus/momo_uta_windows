"""Backend selection and explicit external FFmpeg policy tests."""
from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from momo_player.core import media, tools


def _external_ffmpeg(root: Path) -> Path:
    binary = root / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    binary.write_bytes(b"external fixture, path validation only")
    if os.name != "nt":
        binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    return binary


class TestMediaBackendPolicy(unittest.TestCase):
    def test_default_native_and_reject_unknown_backend(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(media.backend(), "native")
        with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "bogus"}):
            with self.assertRaises(media.MediaError) as caught:
                media.backend()
            self.assertEqual(caught.exception.code, "invalid_args")

    def test_ffmpeg_requires_explicit_absolute_external_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = _external_ffmpeg(root)
            with patch.object(media, "BUNDLE", root / "bundle"), \
                 patch.dict(os.environ, {"MOMO_FFMPEG": str(binary)}):
                self.assertEqual(media.ffmpeg_path(), str(binary.resolve()))
                self.assertEqual(tools.find_tool("ffmpeg", "MOMO_FFMPEG"), str(binary.resolve()))
            with patch.dict(os.environ, {"MOMO_FFMPEG": "ffmpeg"}):
                with self.assertRaises(media.MediaError) as caught:
                    media.ffmpeg_path()
                self.assertEqual(caught.exception.code, "invalid_args")
            internal = root / "internal"
            internal.mkdir()
            bundled = _external_ffmpeg(internal)
            with patch.object(media, "BUNDLE", internal), \
                 patch.object(media.sys, "frozen", True, create=True), \
                 patch.object(media.sys, "executable", str(root / "app" / "momo-uta.exe")), \
                 patch.dict(os.environ, {"MOMO_FFMPEG": str(bundled)}):
                with self.assertRaises(media.MediaError) as caught:
                    media.ffmpeg_path()
                self.assertEqual(caught.exception.code, "invalid_args")

    def test_ffmpeg_is_not_discovered_from_path_or_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundled = root / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            bundled.parent.mkdir()
            bundled.write_bytes(b"bundled")
            with patch.object(tools, "_candidates", return_value=[bundled]), \
                 patch.object(tools.shutil, "which", return_value=str(bundled)), \
                 patch.dict(os.environ, {}, clear=True):
                self.assertIsNone(tools.find_tool("ffmpeg"))
                self.assertNotIn("ffmpeg", tools.missing_tools())

    def test_executable_directory_is_also_bundle_forbidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_dir = root / "app"
            app_dir.mkdir()
            binary = _external_ffmpeg(app_dir)
            with patch.object(media, "BUNDLE", root / "internal"), \
                 patch.object(media.sys, "frozen", True, create=True), \
                 patch.object(media.sys, "executable", str(app_dir / "momo-uta.exe")), \
                 patch.dict(os.environ, {"MOMO_FFMPEG": str(binary)}):
                with self.assertRaises(media.MediaError) as caught:
                    media.ffmpeg_path()
                self.assertEqual(caught.exception.code, "invalid_args")

    def test_auto_cancel_after_unsupported_does_not_start_ffmpeg(self):
        cancel = Mock(side_effect=[False, True])
        with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "auto"}), \
             patch.object(media, "_probe_native", side_effect=media.MediaError("unsupported_format")), \
             patch.object(media, "_start_ffmpeg_pcm") as fallback:
            with self.assertRaises(media.MediaError) as caught:
                media.start_pcm("input.wav", 16_000, cancel_requested=cancel)
        self.assertEqual(caught.exception.code, "cancelled")
        fallback.assert_not_called()

    def test_missing_ffmpeg_warning_only_when_external_backend_is_selected(self):
        with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "auto", "MOMO_FFMPEG": ""}), \
             patch.object(tools, "demucs_available", return_value=True):
            self.assertEqual(tools.missing_tools(), ["ffmpeg"])

    def test_auto_probe_falls_back_only_on_native_unsupported_format(self):
        expected = {"duration": 2.0, "sampleRate": 48_000.0, "channels": 2}
        with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "auto"}), \
             patch.object(media, "_probe_native",
                          side_effect=media.MediaError("unsupported_format")), \
             patch.object(media, "_probe_ffmpeg", return_value=expected) as fallback:
            self.assertEqual(media.probe("song.ape"), expected)
            fallback.assert_called_once()

        with patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "auto"}), \
             patch.object(media, "_probe_native",
                          side_effect=media.MediaError("decode_failed")), \
             patch.object(media, "_probe_ffmpeg") as fallback:
            with self.assertRaises(media.MediaError) as caught:
                media.probe("truncated.wav")
            self.assertEqual(caught.exception.code, "decode_failed")
            fallback.assert_not_called()

    def test_auto_pcm_fallback_uses_external_ffmpeg_after_unsupported_probe(self):
        proc = MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            binary = _external_ffmpeg(Path(tmp))
            env = {"MOMO_MEDIA_BACKEND": "auto", "MOMO_FFMPEG": str(binary)}
            with patch.dict(os.environ, env), \
                 patch.object(media, "_probe_native",
                              side_effect=media.MediaError("unsupported_format")), \
                 patch.object(media, "_spawn", return_value=proc) as spawn:
                self.assertIs(media.start_pcm("input.ape", 16_000), proc)
            command = spawn.call_args.args[0]
            self.assertEqual(command[0], str(binary.resolve()))
            self.assertIn("pipe:1", command)
            self.assertEqual(command[command.index("-ar") + 1], "16000")

    def test_auto_wav_fallback_only_after_explicit_unsupported_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ffmpeg = _external_ffmpeg(root)
            target = root / "result.wav"
            calls = 0

            class Finished:
                def __init__(self, code):
                    self.returncode = code
                def poll(self):
                    return self.returncode
                def wait(self, timeout=None):
                    return self.returncode
                def kill(self):
                    self.returncode = -1

            def spawn(command, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 1:
                    kwargs["stderr"].write(json.dumps({"error": "unsupported_format"}).encode())
                    return Finished(1)
                Path(command[-1]).write_bytes(b"valid staged wav")
                return Finished(0)

            with patch.object(media, "BUNDLE", root / "bundle"), \
                 patch.dict(os.environ, {"MOMO_MEDIA_BACKEND": "auto",
                                         "MOMO_FFMPEG": str(ffmpeg)}), \
                 patch.object(media, "_command", return_value=["momo-media", "wav"]), \
                 patch.object(media, "_spawn", side_effect=spawn):
                media.to_wav(root / "input.ape", target, rate=16_000, channels=1)
            self.assertEqual(calls, 2)
            self.assertEqual(target.read_bytes(), b"valid staged wav")


if __name__ == "__main__":
    unittest.main()
