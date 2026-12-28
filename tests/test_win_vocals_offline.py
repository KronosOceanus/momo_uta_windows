"""Opt-in real Demucs smoke with the FFmpeg executable removed from PATH.

Set MOMO_RUN_REAL_DEMUCS_SMOKE=1 to run. Optional overrides:
Set MOMO_DEMUCS_MODEL_CACHE to a pre-populated application cache directory.
  MOMO_DEMUCS_SMOKE_INPUT: positive WAV smoke input
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from momo_player.core import media, vocals


class TestWindowsRealDemucsWithoutFfmpeg(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name != "nt":
            raise unittest.SkipTest("requires Windows")
        if os.environ.get("MOMO_RUN_REAL_DEMUCS_SMOKE") != "1":
            raise unittest.SkipTest("set MOMO_RUN_REAL_DEMUCS_SMOKE=1 for real model inference")
        if not media.media_path():
            raise unittest.SkipTest("momo-media.exe is not available")
        root = Path(__file__).resolve().parents[1]
        cls.model_cache = Path(os.environ.get(
            "MOMO_DEMUCS_MODEL_CACHE", root / "build" / "model-cache"))
        cls.source = Path(os.environ.get(
            "MOMO_DEMUCS_SMOKE_INPUT", root / "build" / "review-demucs-smoke" / "smoke-tone.wav"))
        if not cls.model_cache.is_dir():
            raise unittest.SkipTest("pre-populated application model cache is unavailable")
        if not cls.source.is_file():
            raise unittest.SkipTest("positive smoke WAV is unavailable")

    def test_hot_model_runs_offline_without_ffmpeg(self):
        old_path = os.environ.get("PATH")
        old_ffmpeg = os.environ.pop("MOMO_FFMPEG", None)
        old_hf = os.environ.get("HF_ENDPOINT")
        old_hf_offline = os.environ.get("HF_HUB_OFFLINE")
        # Keep OS runtime and this Python environment, but not user/tool paths
        # where FFmpeg may be installed. Force any accidental model fetch offline.
        os.environ["PATH"] = os.pathsep.join((
            str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"),
            os.environ.get("SystemRoot", r"C:\Windows"),
            str(Path(sys.executable).resolve().parent),
        ))
        os.environ["HF_ENDPOINT"] = "http://127.0.0.1:9"
        os.environ["HF_HUB_OFFLINE"] = "1"
        try:
            self.assertIsNone(shutil.which("ffmpeg"))
            self.assertIsNotNone(shutil.which("demucs"))
            with tempfile.TemporaryDirectory(prefix="momo-real-demucs-offline-") as tmp:
                root = Path(tmp)
                with patch.object(vocals, "VOCALS", root / "vocals"), \
                     patch.object(vocals, "TMP_ROOT", root / "tmp" / "vocals"), \
                     patch.object(vocals, "CACHE", self.model_cache):
                    result = vocals._separate("real-demucs-offline-smoke", str(self.source))
                self.assertTrue(result["has_vocals"], result)
                directory = root / "vocals" / "real-demucs-offline-smoke"
                generation = result["cache_generation"]
                published = directory / f"vocals-{generation}.wav"
                accompaniment = directory / f"accompaniment-{generation}.wav"
                metadata = directory / "meta.json"
                self.assertTrue(published.is_file())
                self.assertTrue(accompaniment.is_file())
                self.assertTrue(metadata.is_file())
                with wave.open(str(published), "rb") as out:
                    self.assertEqual(out.getframerate(), vocals.SAMPLE_RATE)
                    self.assertEqual(out.getnchannels(), 1)
                    self.assertEqual(out.getsampwidth(), 2)
                    self.assertGreater(out.getnframes(), 0)
                with wave.open(str(accompaniment), "rb") as out:
                    self.assertEqual(out.getframerate(), 44_100)
                    self.assertEqual(out.getnchannels(), 2)
                    self.assertEqual(out.getsampwidth(), 2)
                    self.assertGreater(out.getnframes(), 0)
                self.assertFalse(list((root / "tmp" / "vocals").glob("*")))
        finally:
            if old_path is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = old_path
            if old_ffmpeg is None:
                os.environ.pop("MOMO_FFMPEG", None)
            else:
                os.environ["MOMO_FFMPEG"] = old_ffmpeg
            if old_hf is None:
                os.environ.pop("HF_ENDPOINT", None)
            else:
                os.environ["HF_ENDPOINT"] = old_hf
            if old_hf_offline is None:
                os.environ.pop("HF_HUB_OFFLINE", None)
            else:
                os.environ["HF_HUB_OFFLINE"] = old_hf_offline


if __name__ == "__main__":
    unittest.main()
