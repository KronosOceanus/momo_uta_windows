"""Real Windows momo-media waveform path and cache integration."""
import math
import os
import struct
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from momo_player.core import media, waveform


@unittest.skipUnless(os.name == "nt" and media.media_path(),
                     "requires Windows and a built momo-media helper")
class TestWindowsWaveform(unittest.TestCase):
    def test_decode_limit_failure_reaps_process_and_reader_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "reader-cleanup.wav"
            with wave.open(str(audio), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(8000)
                output.writeframes(struct.pack("<h", 5000) * 8000)
            with patch.object(waveform, "WAVE_DIR", root / "cache"), \
                 patch.object(waveform, "RATE", 8000), \
                 patch.object(waveform, "STEP", 1 / 8000), \
                 patch.object(waveform, "_MAX_PEAKS", 0):
                request = waveform.prepare(audio)
                with self.assertRaises(waveform.WaveformError):
                    waveform._decode(request, lambda: time.monotonic() + 10)
            self.assertFalse(any(thread.name == "waveform-stdout" and thread.is_alive()
                                 for thread in threading.enumerate()))

    def test_long_audio_path_is_decoded_by_momo_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deep = root
            for index in range(4):
                deep = deep / (f"segment-{index}-" + "x" * 58)
            audio = deep / "桃歌-long.wav"
            try:
                audio.parent.mkdir(parents=True)
                with wave.open(str(audio), "wb") as output:
                    output.setnchannels(1)
                    output.setsampwidth(2)
                    output.setframerate(8000)
                    output.writeframes(struct.pack("<h", 5000) * 8000)
            except OSError as exc:
                self.skipTest(f"Windows LongPathsEnabled is not available: {exc}")
            self.assertGreater(len(str(audio)), 260)
            with patch.object(waveform, "WAVE_DIR", root / "cache"), \
                 patch.object(waveform, "RATE", 8000), patch.object(waveform, "STEP", 0.1):
                request = waveform.prepare(audio)
                result = waveform.generate(request, deadline=time.monotonic() + 10,
                                           cancel_requested=lambda: False, on_stage=lambda _: None)
            self.assertEqual(result["duration"], 1.0)
            self.assertEqual(len(result["peaks"]), 10)

    def test_native_media_decode_publishes_and_reuses_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "桃歌-waveform.wav"
            with wave.open(str(audio), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(8000)
                samples = [int(10000 * math.sin(2 * math.pi * 440 * index / 8000))
                           for index in range(8000)]
                output.writeframes(b"".join(struct.pack("<h", value) for value in samples))
            with patch.object(waveform, "WAVE_DIR", root / "cache"), \
                 patch.object(waveform, "RATE", 8000), patch.object(waveform, "STEP", 0.1):
                request = waveform.prepare(audio)
                result = waveform.generate(request, deadline=time.monotonic() + 10,
                                           cancel_requested=lambda: False, on_stage=lambda _: None)
                self.assertEqual(result["duration"], 1.0)
                self.assertEqual(len(result["peaks"]), 10)
                self.assertGreater(result["peaks"][0][1], 0.0)
                self.assertEqual(waveform.cached(request), result)


if __name__ == "__main__":
    unittest.main()
