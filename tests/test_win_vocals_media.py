"""Windows vocals media pipeline integration using the native helper (Demucs mocked)."""
import math
import os
import struct
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from momo_player.core import media, vocals


@unittest.skipUnless(os.name == "nt" and media.media_path(),
                     "requires Windows and a built momo-media helper")
class TestWindowsVocalsMedia(unittest.TestCase):
    @staticmethod
    def write_stereo_wav(path: Path, *, rate: int, seconds: float) -> None:
        frames = round(rate * seconds)
        raw = bytearray()
        for index in range(frames):
            sample = round(9000 * math.sin(2 * math.pi * 440 * index / rate))
            raw.extend(struct.pack("<hh", sample, sample))
        with wave.open(str(path), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(raw)

    def test_probe_standardizes_demucs_input_and_publishes_dual_stems(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "音声 source.wav"
            self.write_stereo_wav(source, rate=44_100, seconds=0.2)
            vocal_root = root / "cache" / "vocals"
            temp_root = root / "cache" / "tmp-vocals"
            torch_root = root / "cache" / "torch"
            seen = {}

            def fake_demucs(command, **_kwargs):
                standardized = Path(command[-1])
                with wave.open(str(standardized), "rb") as inp:
                    self.assertEqual(inp.getframerate(), 44_100)
                    self.assertEqual(inp.getnchannels(), 2)
                    self.assertEqual(inp.getsampwidth(), 2)
                    self.assertGreater(inp.getnframes(), 0)
                output = Path(command[command.index("-o") + 1])
                vocals_path = output / "htdemucs" / vocals.MODEL / standardized.stem / "vocals.wav"
                vocals_path.parent.mkdir(parents=True)
                self.write_stereo_wav(vocals_path, rate=48_000, seconds=0.2)
                accompaniment_path = vocals_path.with_name("no_vocals.wav")
                self.write_stereo_wav(accompaniment_path, rate=48_000, seconds=0.2)
                seen["input"] = standardized
                return subprocess.CompletedProcess(command, 0, "", "")

            with patch.object(vocals, "VOCALS", vocal_root), \
                 patch.object(vocals, "TMP_ROOT", temp_root), \
                 patch.object(vocals, "CACHE", root / "cache"), \
                 patch.object(vocals, "installed", return_value=True), \
                 patch.object(vocals, "_demucs_cmd", return_value=["demucs"]), \
                 patch.object(vocals, "_run_process", side_effect=fake_demucs), \
                 patch.object(vocals, "analyze", return_value={
                     "duration": 0.2, "ratio": 0.5, "floor": 0.0, "threshold": 0.1,
                 }):
                result = vocals._separate("a" * 32, str(source))

            self.assertTrue(result["has_vocals"])
            self.assertFalse(seen["input"].exists())  # private staging is always removed
            generation = result["cache_generation"]
            cached_vocals = vocal_root / ("a" * 32) / f"vocals-{generation}.wav"
            accompaniment = vocal_root / ("a" * 32) / f"accompaniment-{generation}.wav"
            with wave.open(str(cached_vocals), "rb") as wav:
                self.assertEqual(wav.getframerate(), vocals.SAMPLE_RATE)
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertGreater(wav.getnframes(), 0)
            with wave.open(str(accompaniment), "rb") as wav:
                self.assertEqual(wav.getframerate(), 44_100)
                self.assertEqual(wav.getnchannels(), 2)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertGreater(wav.getnframes(), 0)
            self.assertTrue(result["has_accompaniment"])
            self.assertEqual(result["files"], {
                "vocals": cached_vocals.name, "accompaniment": accompaniment.name})
            self.assertTrue((vocal_root / ("a" * 32) / "meta.json").is_file())
            self.assertFalse(list(temp_root.glob("*")))
            self.assertTrue(torch_root.is_dir())


if __name__ == "__main__":
    unittest.main()
