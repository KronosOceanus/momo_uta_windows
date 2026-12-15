"""Python facade and optional Windows Media Foundation integration tests."""
from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import tempfile
import wave
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from momo_player.core import media
from momo_player.core.platform_win import console


class TestMediaFacade(unittest.TestCase):
    def test_media_path_prefers_explicit_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            helper = Path(tmp) / "media helper.exe"
            helper.write_bytes(b"stub")
            with patch.dict(os.environ, {"MOMO_MEDIA": str(helper)}):
                self.assertEqual(media.media_path(), str(helper.resolve()))

    def test_invalid_explicit_media_path_does_not_silently_search(self):
        with patch.dict(os.environ, {"MOMO_MEDIA": "missing-momo-media.exe"}):
            self.assertIsNone(media.media_path())

    def test_media_path_uses_development_native_dist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper = root / "dist" / "native" / "momo-media.exe"
            helper.parent.mkdir(parents=True)
            helper.write_bytes(b"stub")
            with patch.dict(os.environ, {}, clear=True), \
                 patch.object(media, "BUNDLE", root), \
                 patch.object(media.sys, "frozen", False, create=True):
                self.assertEqual(media.media_path(), str(helper.resolve()))

    def test_decode_error_allowlists_code_and_diagnostic(self):
        error = media.decode_error(
            b'{"error":"unsupported_format","message":"no codec",'
            b'"diagnostic":"HRESULT:0xc00d5212"}\n'
        )
        self.assertEqual(error.code, "unsupported_format")
        self.assertEqual(error.diagnostic, "HRESULT:0xc00d5212")
        self.assertEqual(media.decode_error(b'{"error":"/private/path"}').code, "decode_failed")
        self.assertEqual(media.decode_error(b"not json").code, "decode_failed")

    def test_start_pcm_uses_windows_job_process_and_argv(self):
        proc = MagicMock()
        with patch.object(media, "media_path", return_value=r"C:\app folder\native\momo-media.exe"), \
             patch.object(console, "popen", return_value=proc) as popen:
            self.assertIs(media.start_pcm(r"C:\music\曲 1.wav", 44_100), proc)
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [r"C:\app folder\native\momo-media.exe", "pcm", "--input",
                                   str(Path(r"C:\music\曲 1.wav").absolute()), "--rate", "44100",
                                   "--channels", "1", "--format", "s16le"])
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.PIPE)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)

    def test_to_wav_stages_then_publishes_without_overwriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "final.wav"
            captured = {}

            class FinishedProcess:
                returncode = 0
                def poll(self): return self.returncode
                def wait(self, timeout=None): return self.returncode
                def kill(self): self.returncode = -1

            def spawn(command, **kwargs):
                staged = Path(command[command.index("--output") + 1])
                staged.write_bytes(b"validated wav")
                captured["stage"] = staged
                return FinishedProcess()

            with patch.object(media, "media_path", return_value="momo-media.exe"), \
                 patch.object(media, "_spawn", side_effect=spawn):
                media.to_wav("input.wav", target)
            self.assertEqual(target.read_bytes(), b"validated wav")
            self.assertFalse(captured["stage"].exists())

            with patch.object(media, "_spawn") as spawn_again:
                with self.assertRaises(media.MediaError) as caught:
                    media.to_wav("input.wav", target)
            self.assertEqual(caught.exception.code, "output_failed")
            spawn_again.assert_not_called()

    def test_to_wav_cancel_cleans_only_its_helper_temp(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cancel.wav"
            owned = {}

            class RunningProcess:
                returncode = None
                def poll(self): return self.returncode
                def stop(self, grace_s=0.5): self.returncode = -1
                def wait(self, timeout=None): return self.returncode
                def kill(self): self.returncode = -1

            def spawn(command, **kwargs):
                staged = Path(command[command.index("--output") + 1])
                leftover = staged.parent / ("." + staged.name + ".tmp{guid}")
                leftover.write_bytes(b"partial")
                owned["leftover"] = leftover
                return RunningProcess()

            cancel = iter((False, True, True))
            with patch.object(media, "media_path", return_value="momo-media.exe"), \
                 patch.object(media, "_spawn", side_effect=spawn):
                with self.assertRaises(media.MediaError) as caught:
                    media.to_wav("input.wav", target,
                                 cancel_requested=lambda: next(cancel, True))
            self.assertEqual(caught.exception.code, "cancelled")
            self.assertFalse(target.exists())
            self.assertFalse(owned["leftover"].exists())

    def test_start_pcm_rejects_invalid_rate(self):
        for rate in (0, 7_999, 192_001, True, 44_100.0):
            with self.subTest(rate=rate), self.assertRaises(media.MediaError) as caught:
                media.start_pcm("input.wav", rate)
            self.assertEqual(caught.exception.code, "invalid_args")

    def test_probe_validates_timeout_and_wav_validates_format(self):
        with patch.object(media, "media_path", return_value="helper.exe"):
            with self.assertRaises(media.MediaError) as caught:
                media.probe("input.wav", timeout=float("nan"))
            self.assertEqual(caught.exception.code, "invalid_args")
            with self.assertRaises(media.MediaError) as caught:
                media.to_wav("input.wav", "output.wav", channels=3)
            self.assertEqual(caught.exception.code, "invalid_args")


class TestWindowsNativeMediaHelper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name != "nt":
            raise unittest.SkipTest("requires Windows Media Foundation")
        cls.helper = media.media_path()
        if not cls.helper or Path(cls.helper).name.lower() != "momo-media.exe":
            raise unittest.SkipTest("momo-media.exe has not been built")

    @staticmethod
    def make_wav(path: Path, rate: int = 44_100, seconds: float = 0.1):
        count = round(rate * seconds)
        pcm = b"".join(struct.pack("<h", round(8000 * math.sin(2 * math.pi * 440 * i / rate)))
                       for i in range(count))
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(pcm)

    def run_helper(self, *args):
        return subprocess.run([self.helper, *map(str, args)], capture_output=True, timeout=15)

    def test_native_pcm_wav_probe_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "音声 sample.wav"
            self.make_wav(source)

            probe = self.run_helper("probe", "--input", source)
            self.assertEqual(probe.returncode, 0, probe.stderr.decode("utf-8", "replace"))
            info = json.loads(probe.stdout.decode("utf-8"))
            self.assertAlmostEqual(info["duration"], 0.1, delta=0.01)
            self.assertEqual(info["sampleRate"], 44_100)
            self.assertEqual(info["channels"], 1)

            pcm = self.run_helper("pcm", "--input", source, "--rate", "16000",
                                  "--channels", "1", "--format", "s16le")
            self.assertEqual(pcm.returncode, 0, pcm.stderr.decode("utf-8", "replace"))
            self.assertEqual(len(pcm.stdout), 1600 * 2)

            output = root / "decoded.wav"
            result = self.run_helper("wav", "--input", source, "--output", output,
                                     "--rate", "16000", "--channels", "1", "--bits", "16")
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
            with wave.open(str(output), "rb") as decoded:
                self.assertEqual(decoded.getframerate(), 16_000)
                self.assertEqual(decoded.getnchannels(), 1)
                self.assertEqual(decoded.getsampwidth(), 2)
                self.assertEqual(decoded.getnframes(), 1600)
            self.assertFalse(list(root.glob(".decoded.wav.tmp*")))

            via_facade = root / "facade result.wav"
            media.to_wav(source, via_facade, rate=16_000, channels=1)
            with wave.open(str(via_facade), "rb") as decoded:
                self.assertEqual(decoded.getframerate(), 16_000)
                self.assertEqual(decoded.getnframes(), 1600)
            original = via_facade.read_bytes()
            with self.assertRaises(media.MediaError) as caught:
                media.to_wav(source, via_facade, rate=16_000, channels=1)
            self.assertEqual(caught.exception.code, "output_failed")
            self.assertEqual(via_facade.read_bytes(), original)

            existing = self.run_helper("wav", "--input", source, "--output", output,
                                        "--rate", "16000", "--channels", "1", "--bits", "16")
            self.assertNotEqual(existing.returncode, 0)
            self.assertEqual(json.loads(existing.stderr.decode("utf-8").splitlines()[-1])["error"],
                             "output_failed")

            missing = self.run_helper("probe", "--input", root / "missing.wav")
            self.assertNotEqual(missing.returncode, 0)
            self.assertEqual(json.loads(missing.stderr.decode("utf-8").splitlines()[-1])["error"],
                             "input_missing")


if __name__ == "__main__":
    unittest.main()
