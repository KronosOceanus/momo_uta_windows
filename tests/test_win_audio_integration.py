"""Opt-in real-device playback test; set MOMO_RUN_AUDIO_INTEGRATION=1."""
import math
import os
import struct
import sys
import tempfile
import time
import unittest
import wave
from unittest.mock import patch

from momo_player.service import native_audio as audio

_ENABLED = (sys.platform == "win32" and bool(audio._helper_path())
            and os.environ.get("MOMO_RUN_AUDIO_INTEGRATION") == "1")


@unittest.skipUnless(_ENABLED, "requires an audio device and MOMO_RUN_AUDIO_INTEGRATION=1")
class TestWindowsAudioPlayback(unittest.TestCase):
    def test_wav_play_pause_seek_and_unicode_path(self):
        with tempfile.TemporaryDirectory(prefix="桃歌音频-") as directory:
            path = os.path.join(directory, "测试音频.wav")
            rate = 48000
            with wave.open(path, "wb") as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(rate)
                frames = bytearray()
                for index in range(rate * 5):
                    sample = int(5000 * math.sin(2 * math.pi * 440 * index / rate))
                    frames.extend(struct.pack("<hh", sample, sample))
                output.writeframes(frames)

            try:
                with patch.object(audio.LIB, "resolve", return_value={"file": path}):
                    loaded = audio.action({"action": "load", "src": "/audio/test-wav"})
                    self.assertTrue(loaded["engine"])
                    self.assertAlmostEqual(loaded["duration"], 5.0, places=2)
                    audio.action({"action": "play"})
                    time.sleep(0.8)
                    audio.action({"action": "pause"})
                    paused = audio.action({"action": "status"})
                    self.assertEqual(paused["state"], "paused")
                    self.assertGreater(paused["current"], 0.5)
                    seeked = audio.action({"action": "seek", "seconds": 2.25})
                    self.assertAlmostEqual(seeked["current"], 2.25, delta=0.02)
                    audio.action({"action": "play"})
                    time.sleep(0.25)
                    audio.action({"action": "pause"})
                    resumed = audio.action({"action": "status"})
                    self.assertGreater(resumed["current"], 2.25)
            finally:
                audio._stop()


if __name__ == "__main__":
    unittest.main()
