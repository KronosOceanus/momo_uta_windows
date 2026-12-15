"""Windows Media Foundation codec matrix (fixtures encoded by local FFmpeg)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import wave
from pathlib import Path

from momo_player.core import media


@unittest.skipUnless(os.name == "nt" and media.media_path() and shutil.which("ffmpeg"),
                     "requires Windows, momo-media.exe and FFmpeg fixture encoder")
class TestWindowsMediaFormatMatrix(unittest.TestCase):
    FORMATS = {
        "mp3": ["-c:a", "libmp3lame", "-b:a", "128k"],
        "flac": ["-c:a", "flac"],
        "m4a-aac": ["-c:a", "aac", "-f", "ipod"],
        "aac-adts": ["-c:a", "aac", "-f", "adts"],
        "ogg-vorbis": ["-c:a", "libvorbis", "-q:a", "4", "-f", "ogg"],
        "ogg-opus": ["-c:a", "libopus", "-b:a", "96k", "-f", "ogg"],
        "wav-48k-stereo": ["-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", "-f", "wav"],
        "wav-5.1": ["-ar", "48000", "-ac", "6", "-c:a", "pcm_s16le", "-f", "wav"],
    }

    def test_codec_probe_pcm_and_wav_matrix(self):
        encoder = shutil.which("ffmpeg")
        outcomes = {}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, codec_args in self.FORMATS.items():
                suffix = {"mp3": ".mp3", "flac": ".flac", "m4a-aac": ".m4a",
                          "aac-adts": ".aac", "ogg-vorbis": ".ogg",
                          "ogg-opus": ".ogg", "wav-48k-stereo": ".wav",
                          "wav-5.1": ".wav"}[name]
                source = root / f"{name}{suffix}"
                encoded = subprocess.run(
                    [encoder, "-y", "-v", "error", "-f", "lavfi", "-i",
                     "sine=frequency=440:sample_rate=44100:duration=0.25", *codec_args,
                     str(source)], capture_output=True, timeout=30)
                self.assertEqual(encoded.returncode, 0,
                                 f"fixture encoder failed for {name}: {encoded.stderr!r}")

                probe = subprocess.run([media.media_path(), "probe", "--input", str(source)],
                                       capture_output=True, timeout=15)
                if probe.returncode:
                    error = json.loads(probe.stderr.decode("utf-8", "replace").splitlines()[-1])
                    self.fail(f"{name} probe failed unexpectedly: {error}")

                details = json.loads(probe.stdout.decode("utf-8"))
                self.assertGreater(details["duration"], 0)
                if name == "flac":
                    self.assertAlmostEqual(details["duration"], 0.25, delta=0.02)
                self.assertGreater(details["sampleRate"], 0)
                expected_channels = {"wav-48k-stereo": 2, "wav-5.1": 6}.get(name)
                if expected_channels is not None:
                    self.assertEqual(details["channels"], expected_channels)
                else:
                    self.assertGreaterEqual(details["channels"], 1)
                pcm = subprocess.run(
                    [media.media_path(), "pcm", "--input", str(source), "--rate", "16000",
                     "--channels", "1", "--format", "s16le"],
                    capture_output=True, timeout=20)
                self.assertEqual(pcm.returncode, 0,
                                 f"{name} probe succeeded but PCM decode failed: {pcm.stderr!r}")
                self.assertGreater(len(pcm.stdout), 0)

                output = root / f"{name}-converted.wav"
                converted = subprocess.run(
                    [media.media_path(), "wav", "--input", str(source), "--output", str(output),
                     "--rate", "16000", "--channels", "1", "--bits", "16"],
                    capture_output=True, timeout=20)
                self.assertEqual(converted.returncode, 0,
                                 f"{name} probe succeeded but WAV conversion failed: {converted.stderr!r}")
                with wave.open(str(output), "rb") as wav:
                    self.assertEqual(wav.getframerate(), 16_000)
                    self.assertEqual(wav.getnchannels(), 1)
                    self.assertEqual(wav.getsampwidth(), 2)
                    self.assertGreater(wav.getnframes(), 0)
                outcomes[name] = "probe+pcm+wav:ok"
        print("Windows Media Foundation matrix:", json.dumps(outcomes, sort_keys=True))

    def test_flac_probe_reports_exact_short_and_fractional_durations(self):
        encoder = shutil.which("ffmpeg")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for seconds in (0.25, 0.5, 0.8, 1.0, 1.5, 2.7):
                with self.subTest(seconds=seconds):
                    source = root / f"flac-{seconds}.flac"
                    encoded = subprocess.run(
                        [encoder, "-y", "-v", "error", "-f", "lavfi", "-i",
                         f"sine=frequency=440:sample_rate=44100:duration={seconds}",
                         "-c:a", "flac", str(source)], capture_output=True, timeout=30)
                    self.assertEqual(encoded.returncode, 0, encoded.stderr)
                    probe = subprocess.run(
                        [media.media_path(), "probe", "--input", str(source)],
                        capture_output=True, timeout=20)
                    self.assertEqual(probe.returncode, 0, probe.stderr)
                    details = json.loads(probe.stdout.decode("utf-8"))
                    self.assertAlmostEqual(details["duration"], seconds, delta=2 / 44100)

    def test_hour_long_flac_probe_uses_streaminfo_without_full_decode(self):
        encoder = shutil.which("ffmpeg")
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "one-hour.flac"
            encoded = subprocess.run(
                [encoder, "-y", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=44100:duration=3600", "-c:a", "flac", str(source)],
                capture_output=True, timeout=60)
            self.assertEqual(encoded.returncode, 0, encoded.stderr)
            started = time.perf_counter()
            probe = subprocess.run([media.media_path(), "probe", "--input", str(source)],
                                   capture_output=True, timeout=10)
            elapsed = time.perf_counter() - started
            self.assertEqual(probe.returncode, 0, probe.stderr)
            details = json.loads(probe.stdout.decode("utf-8"))
            self.assertAlmostEqual(details["duration"], 3600.0, delta=1 / 44100)
            self.assertLess(elapsed, 2.0, f"one-hour FLAC probe took {elapsed:.3f}s")

    def test_flac_unknown_streaminfo_sample_count_falls_back_to_decode(self):
        encoder = shutil.which("ffmpeg")
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "unknown-total-samples.flac"
            encoded = subprocess.run(
                [encoder, "-y", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=44100:duration=0.8", "-c:a", "flac", str(source)],
                capture_output=True, timeout=30)
            self.assertEqual(encoded.returncode, 0, encoded.stderr)
            payload = bytearray(source.read_bytes())
            self.assertEqual(payload[:4], b"fLaC")
            self.assertGreaterEqual(len(payload), 26)
            payload[21] &= 0xF0
            payload[22:26] = bytes(4)
            source.write_bytes(payload)
            probe = subprocess.run([media.media_path(), "probe", "--input", str(source)],
                                   capture_output=True, timeout=10)
            self.assertEqual(probe.returncode, 0, probe.stderr)
            details = json.loads(probe.stdout.decode("utf-8"))
            self.assertAlmostEqual(details["duration"], 0.8, delta=2 / 44100)

    def test_damaged_and_no_audio_inputs_are_not_misreported_unsupported(self):
        encoder = shutil.which("ffmpeg")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = root / "empty.mp3"
            empty.write_bytes(b"")

            good = root / "valid.mp3"
            encoded = subprocess.run(
                [encoder, "-y", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=44100:duration=0.5", "-c:a", "libmp3lame",
                 "-b:a", "128k", str(good)], capture_output=True, timeout=30)
            self.assertEqual(encoded.returncode, 0, encoded.stderr)
            damaged = root / "truncated.mp3"
            data = good.read_bytes()
            damaged.write_bytes(data[:min(24, len(data))])

            video_only = root / "video-only.mp4"
            video = subprocess.run(
                [encoder, "-y", "-v", "error", "-f", "lavfi", "-i",
                 "color=c=black:s=32x32:d=0.25", "-an", "-c:v", "mpeg4", str(video_only)],
                capture_output=True, timeout=30)
            self.assertEqual(video.returncode, 0, video.stderr)

            observed = {}
            for name, path in (("empty", empty), ("truncated", damaged),
                               ("no-audio-track", video_only)):
                result = subprocess.run([media.media_path(), "probe", "--input", str(path)],
                                        capture_output=True, timeout=15)
                if result.returncode:
                    error = json.loads(result.stderr.decode("utf-8", "replace").splitlines()[-1])
                    observed[name] = error["error"]
                else:
                    pcm = subprocess.run(
                        [media.media_path(), "pcm", "--input", str(path), "--rate", "16000",
                         "--channels", "1", "--format", "s16le"],
                        capture_output=True, timeout=15)
                    self.assertNotEqual(pcm.returncode, 0,
                                        f"damaged input unexpectedly decoded: {name}")
                    error = json.loads(pcm.stderr.decode("utf-8", "replace").splitlines()[-1])
                    observed[name] = error["error"]
            for name in ("empty", "truncated"):
                self.assertNotEqual(observed[name], "unsupported_format",
                                    f"ambiguous damaged sample was overclassified: {name}")
                self.assertIn(observed[name], {"decode_failed", "input_missing", "no_audio_track"})
            self.assertIn(observed["no-audio-track"], {"no_audio_track", "decode_failed"})
            print("Windows malformed-media matrix:", json.dumps(observed, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
