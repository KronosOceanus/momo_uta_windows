"""Opt-in protocol/decode integration for the Windows Media Foundation player."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


class TestWindowsMfAudioProtocol(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name != "nt":
            raise unittest.SkipTest("requires Windows Media Foundation")
        if os.environ.get("MOMO_RUN_MF_AUDIO_MATRIX") != "1":
            raise unittest.SkipTest("set MOMO_RUN_MF_AUDIO_MATRIX=1 to run native MF player smoke")
        root = Path(__file__).resolve().parents[1]
        cls.helper = Path(os.environ.get("MOMO_AUDIO_HELPER", root / "build" / "momo-media-stage-2" / "momo-audio.exe"))
        cls.ffmpeg = shutil.which("ffmpeg")
        if not cls.helper.is_file():
            raise unittest.SkipTest(f"native audio helper not found: {cls.helper}")
        if not cls.ffmpeg:
            raise unittest.SkipTest("FFmpeg is used only to generate local compressed fixtures")

    def test_mf_load_seek_loop_for_supported_media_fixtures_without_ffmpeg_path(self):
        with tempfile.TemporaryDirectory(prefix="momo-audio-mf-") as tmp:
            root = Path(tmp)
            wav = root / "source.wav"
            generated = subprocess.run(
                [self.ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=330:sample_rate=48000:duration=2", "-ac", "2", str(wav)],
                capture_output=True, timeout=30)
            self.assertEqual(generated.returncode, 0, generated.stderr)
            fixtures = [wav]
            for name, codec in (("track.mp3", "libmp3lame"),
                                ("track.m4a", "aac"),
                                ("track.ogg", "libvorbis")):
                path = root / name
                encoded = subprocess.run(
                    [self.ffmpeg, "-y", "-v", "error", "-i", str(wav), "-c:a", codec,
                     str(path)], capture_output=True, timeout=30)
                self.assertEqual(encoded.returncode, 0, encoded.stderr)
                fixtures.append(path)

            # Keep OS runtimes but remove FFmpeg from the helper's search path.
            system_root = os.environ.get("SystemRoot", r"C:\Windows")
            clean_env = dict(os.environ)
            clean_env.pop("MOMO_FFMPEG", None)
            clean_env["PATH"] = os.pathsep.join((str(Path(system_root) / "System32"), system_root))
            self.assertIsNone(shutil.which("ffmpeg", path=clean_env["PATH"]))

            for fixture in fixtures:
                commands = [
                    {"id": 1, "cmd": "load", "path": str(fixture)},
                    {"id": 2, "cmd": "seek", "seconds": 1.0},
                    {"id": 3, "cmd": "loop", "start": 0.2, "end": 0.8, "from": 0.3},
                    {"id": 4, "cmd": "clear_loop"},
                    {"id": 5, "cmd": "quit"},
                ]
                result = subprocess.run(
                    [str(self.helper)], input="".join(json.dumps(c) + "\n" for c in commands),
                    capture_output=True, encoding="utf-8", timeout=45, env=clean_env)
                self.assertEqual(result.returncode, 0, result.stderr)
                replies = {frame["id"]: frame for frame in
                           (json.loads(line) for line in result.stdout.splitlines())
                           if frame.get("type") == "reply"}
                with self.subTest(fixture=fixture.suffix):
                    self.assertEqual(set(replies), {1, 2, 3, 4, 5}, result.stdout)
                    for request_id in replies:
                        self.assertTrue(replies[request_id]["ok"], replies[request_id])
                    self.assertAlmostEqual(replies[1]["duration"], 2.0, delta=0.15)
                    self.assertAlmostEqual(replies[2]["current"], 1.0, delta=0.02)
                    self.assertTrue(replies[3]["loop"])
                    self.assertFalse(replies[4]["loop"])
    def test_hour_long_flac_load_and_seek_stay_within_command_budget(self):
        with tempfile.TemporaryDirectory(prefix="momo-audio-mf-flac-long-") as tmp:
            source = Path(tmp) / "one-hour.flac"
            encoded = subprocess.run(
                [self.ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=44100:duration=3600", "-c:a", "flac", str(source)],
                capture_output=True, timeout=60)
            self.assertEqual(encoded.returncode, 0, encoded.stderr)
            commands = [
                {"id": 1, "cmd": "load", "path": str(source)},
                {"id": 2, "cmd": "seek", "seconds": 3599.0},
                {"id": 3, "cmd": "quit"},
            ]
            started = time.perf_counter()
            result = subprocess.run(
                [str(self.helper)], input="".join(json.dumps(command) + "\n" for command in commands),
                capture_output=True, encoding="utf-8", timeout=10)
            elapsed = time.perf_counter() - started
            self.assertEqual(result.returncode, 0, result.stderr)
            replies = {frame["id"]: frame for frame in
                       (json.loads(line) for line in result.stdout.splitlines())
                       if frame.get("type") == "reply"}
            self.assertEqual(set(replies), {1, 2, 3}, result.stdout)
            self.assertTrue(all(replies[index]["ok"] for index in replies), replies)
            self.assertAlmostEqual(replies[1]["duration"], 3600.0, delta=0.05)
            self.assertAlmostEqual(replies[2]["current"], 3599.0, delta=0.05)
            self.assertLess(elapsed, 2.0, f"one-hour FLAC load/seek took {elapsed:.3f}s")

    def test_empty_media_keeps_public_load_failed_error(self):
        with tempfile.TemporaryDirectory(prefix="momo-audio-mf-invalid-") as tmp:
            empty = Path(tmp) / "empty.wav"
            empty.write_bytes(b"")
            commands = [
                {"id": 1, "cmd": "load", "path": str(empty)},
                {"id": 2, "cmd": "quit"},
            ]
            system_root = os.environ.get("SystemRoot", r"C:\Windows")
            clean_env = dict(os.environ)
            clean_env.pop("MOMO_FFMPEG", None)
            clean_env["PATH"] = os.pathsep.join((str(Path(system_root) / "System32"), system_root))
            result = subprocess.run(
                [str(self.helper)], input="".join(json.dumps(c) + "\n" for c in commands),
                capture_output=True, encoding="utf-8", timeout=30, env=clean_env)
            self.assertEqual(result.returncode, 0, result.stderr)
            replies = {frame["id"]: frame for frame in
                       (json.loads(line) for line in result.stdout.splitlines())
                       if frame.get("type") == "reply"}
            self.assertFalse(replies[1]["ok"])
            self.assertEqual(replies[1]["error"], "load failed")
            self.assertTrue(replies[2]["ok"])

    
if __name__ == "__main__":
    unittest.main()
