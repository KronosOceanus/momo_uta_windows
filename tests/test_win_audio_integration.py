"""Opt-in real-device playback test; set MOMO_RUN_AUDIO_INTEGRATION=1."""
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from unittest.mock import patch

from momo_player.service import native_audio as audio

_HELPER_OVERRIDE = os.environ.get("MOMO_AUDIO_HELPER")
_ENABLED = (sys.platform == "win32" and
            (bool(audio._helper_path()) or bool(_HELPER_OVERRIDE and os.path.isfile(_HELPER_OVERRIDE)))
            and os.environ.get("MOMO_RUN_AUDIO_INTEGRATION") == "1")


@unittest.skipUnless(_ENABLED, "requires an audio device and MOMO_RUN_AUDIO_INTEGRATION=1")
class TestWindowsAudioPlayback(unittest.TestCase):
    def setUp(self):
        self._helper_patch = None
        if _HELPER_OVERRIDE:
            self._helper_patch = patch.object(audio, "_helper_path", return_value=_HELPER_OVERRIDE)
            self._helper_patch.start()

    def tearDown(self):
        if self._helper_patch:
            self._helper_patch.stop()

    def test_wav_play_pause_seek_and_long_unicode_path(self):
        with tempfile.TemporaryDirectory(prefix="桃歌音频-") as directory:
            folder = os.path.join(directory, *[str(index) * 72 for index in range(4)])
            try:
                os.makedirs(folder)
            except OSError as exc:
                if exc.winerror == 206:
                    self.skipTest("requires Windows LongPathsEnabled")
                raise
            path = os.path.join(folder, "测试音频.wav")
            self.assertGreater(len(path), 260)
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
                with patch.object(audio.AUDIO_SOURCE.LIB, "resolve", return_value={"file": path}):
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
                    audio.action({"action": "seek", "seconds": 4.8})
                    audio.action({"action": "play"})
                    time.sleep(0.7)
                    ended = audio.action({"action": "status"})
                    self.assertEqual(ended["state"], "ended")
                    self.assertTrue(ended["ended"])
                    self.assertAlmostEqual(ended["current"], 5.0, places=2)
                    events = audio.action({"action": "events", "epoch": loaded["ipc"]["epoch"],
                                           "after": 0})
                    self.assertEqual(sum(event["event"] == "ended" for event in events["events"]), 1)
            finally:
                audio._stop()

    def test_soundtouch_transform_loop_and_clear_loop(self):
        with tempfile.TemporaryDirectory(prefix="桃歌循环-") as directory:
            path = os.path.join(directory, "loop.wav")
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
                with patch.object(audio.AUDIO_SOURCE.LIB, "resolve", return_value={"file": path}):
                    loaded = audio.action({"action": "load", "src": "/audio/loop-wav"})
                    transformed = audio.action({"action": "transform", "rate": 0.75, "key": -3})
                    self.assertEqual(transformed["rate"], 0.75)
                    self.assertEqual(transformed["pitch"], -300.0)
                    looped = audio.action({"action": "loop", "start": 1.0, "end": 2.0,
                                           "from": 1.5})
                    self.assertTrue(looped["loop"])
                    audio.action({"action": "play"})
                    time.sleep(1.7)
                    status = audio.action({"action": "status"})
                    self.assertTrue(1.0 <= status["current"] < 2.0)
                    events = audio.action({"action": "events", "epoch": loaded["ipc"]["epoch"],
                                           "after": 0})
                    self.assertFalse(events["reset"])
                    self.assertTrue(any(event["event"] == "current" for event in events["events"]))
                    cleared = audio.action({"action": "clear_loop"})
                    self.assertFalse(cleared["loop"])
                    base = cleared["current"]
                    time.sleep(0.5)
                    continued = audio.action({"action": "status"})
                    self.assertGreater(continued["current"], base + 0.2)
                    self.assertLess(continued["current"], base + 0.9)
            finally:
                audio._stop()

    def test_44100_stereo_accompaniment_load_seek_loop_transform(self):
        with tempfile.TemporaryDirectory(prefix="桃歌伴奏-") as directory:
            path = os.path.join(directory, "accompaniment.wav")
            rate = 44_100
            with wave.open(path, "wb") as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(rate)
                frames = bytearray()
                for index in range(rate * 4):
                    sample = int(4000 * math.sin(2 * math.pi * 330 * index / rate))
                    frames.extend(struct.pack("<hh", sample, sample))
                output.writeframes(frames)
            try:
                with patch.object(audio.AUDIO_SOURCE.LIB, "resolve",
                                  return_value={"file": "/private/mix.mp3"}), \
                     patch.object(audio.AUDIO_SOURCE.VOC, "cache_files",
                                  return_value={"accompaniment": path}):
                    loaded = audio.action({
                        "action": "load",
                        "src": "/audio/accompaniment-smoke?source=accompaniment"})
                    self.assertTrue(loaded["engine"])
                    self.assertAlmostEqual(loaded["duration"], 4.0, places=2)
                    seeked = audio.action({"action": "seek", "seconds": 1.0})
                    self.assertAlmostEqual(seeked["current"], 1.0, delta=0.02)
                    transformed = audio.action({"action": "transform", "rate": 0.75, "key": 3})
                    self.assertEqual(transformed["rate"], 0.75)
                    self.assertEqual(transformed["pitch"], 300.0)
                    looped = audio.action({"action": "loop", "start": 0.5, "end": 1.5,
                                           "from": 1.0})
                    self.assertTrue(looped["loop"])
                    cleared = audio.action({"action": "clear_loop"})
                    self.assertFalse(cleared["loop"])
            finally:
                audio._stop()

    def test_flac_duration_and_seek_bounds_use_decoded_frames(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("requires ffmpeg on PATH")
        with tempfile.TemporaryDirectory(prefix="桃歌FLAC-") as directory:
            path = os.path.join(directory, "fractional-duration.flac")
            generated = subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=44100:duration=2.7", "-c:a", "flac", path],
                capture_output=True, text=True, check=False)
            self.assertEqual(generated.returncode, 0, generated.stderr)
            try:
                with patch.object(audio.AUDIO_SOURCE.LIB, "resolve", return_value={"file": path}):
                    loaded = audio.action({"action": "load", "src": "/audio/flac-test"})
                    self.assertTrue(loaded["engine"])
                    self.assertAlmostEqual(loaded["duration"], 2.7, delta=2 / 44100)
                    seeked = audio.action({"action": "seek", "seconds": 2.65})
                    self.assertAlmostEqual(seeked["current"], 2.65, delta=0.02)
            finally:
                audio._stop()

    def test_native_mf_loads_m4a_aac_and_ogg(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("requires ffmpeg on PATH")
        with tempfile.TemporaryDirectory(prefix="桃歌格式-") as directory:
            source = os.path.join(directory, "source.wav")
            rate = 48000
            with wave.open(source, "wb") as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(rate)
                frames = bytearray()
                for index in range(rate * 2):
                    sample = int(4000 * math.sin(2 * math.pi * 330 * index / rate))
                    frames.extend(struct.pack("<hh", sample, sample))
                output.writeframes(frames)

            targets = (("track.m4a", "aac"), ("track.aac", "aac"),
                       ("track.ogg", "libvorbis"))
            try:
                for name, codec in targets:
                    path = os.path.join(directory, name)
                    result = subprocess.run(
                        [ffmpeg, "-y", "-v", "error", "-i", source, "-c:a", codec, path],
                        capture_output=True, text=True, check=False)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    with patch.object(audio.AUDIO_SOURCE.LIB, "resolve", return_value={"file": path}):
                        loaded = audio.action({"action": "load", "src": "/audio/ffmpeg-test"})
                        self.assertTrue(loaded["engine"])
                        self.assertGreater(loaded["duration"], 1.9)
                        seeked = audio.action({"action": "seek", "seconds": 1.0})
                        self.assertAlmostEqual(seeked["current"], 1.0, delta=0.02)
                long_path = os.path.join(directory, "long-track.aac")
                generated = subprocess.run(
                    [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
                     "sine=frequency=440:sample_rate=48000:duration=600", "-c:a", "aac", long_path],
                    capture_output=True, text=True, check=False)
                self.assertEqual(generated.returncode, 0, generated.stderr)
                with patch.object(audio.AUDIO_SOURCE.LIB, "resolve", return_value={"file": long_path}):
                    started = time.monotonic()
                    loaded = audio.action({"action": "load", "src": "/audio/long-stream"})
                    self.assertLess(time.monotonic() - started, 2.0)
                    self.assertGreater(loaded["duration"], 580.0)
                    seeked = audio.action({"action": "seek", "seconds": 300.0})
                    self.assertAlmostEqual(seeked["current"], 300.0, delta=0.02)
                    started = time.monotonic()
                    looped = audio.action({"action": "loop", "start": 300.0, "end": 360.0,
                                           "from": 320.0})
                    self.assertLess(time.monotonic() - started, 2.0)
                    self.assertTrue(looped["loop"])
            finally:
                audio._stop()


if __name__ == "__main__":
    unittest.main()
