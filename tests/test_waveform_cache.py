"""Waveform request identity, cache validation, and executor life cycle."""
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from momo_player.core import waveform
from momo_player.core.platform_win import console


_REAL_POPEN = subprocess.Popen
_REAL_WIN_SPAWN = console.popen
_REAL_SPAWN = _REAL_WIN_SPAWN if os.name == "nt" else _REAL_POPEN
_SAMPLE = struct.pack("<hhhhhhh", -32768, 16384, 0, 32767, -8192, 8192, 4096)
_EMIT_PCM = f"import os; os.write(1, {_SAMPLE!r})"

class TestWaveform(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.audio = self.root / "song.wav"
        self.audio.write_bytes(b"audio")
        self.wave_dir = self.root / "wave"
        self.enterContext(patch.object(waveform, "WAVE_DIR", self.wave_dir))
        self.enterContext(patch.object(waveform, "RATE", 100))
        self.enterContext(patch.object(waveform, "STEP", 0.02))
        self.request = waveform.prepare(self.audio)
        self.cache = waveform.cache_path(self.audio)

    def generate(self, request=None, **overrides):
        options = dict(deadline=time.monotonic() + 3, cancel_requested=lambda: False,
                       on_stage=lambda _: None)
        options.update(overrides)
        return waveform.generate(request or self.request, **options)

    def make_symlink(self, link: Path, target: Path) -> None:
        try:
            link.symlink_to(target)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
                self.skipTest("symlink privilege is unavailable")
            raise

    def mock_decoder(self, program):
        procs = []

        def start_pcm(path, rate, *, stderr=subprocess.PIPE, timeout=10, cancel_requested=lambda: False):
            self.assertTrue(Path(path).is_file())
            self.assertEqual(rate, waveform.RATE)
            self.assertIs(stderr, subprocess.DEVNULL)
            kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=stderr, bufsize=0)
            if os.name == "nt":
                proc = _REAL_WIN_SPAWN([sys.executable, "-c", program], **kwargs)
            else:
                proc = _REAL_POPEN([sys.executable, "-c", program],
                                   **kwargs, start_new_session=True)
            procs.append(proc)
            return proc

        self.enterContext(patch.object(waveform.MEDIA, "start_pcm", side_effect=start_pcm))
        return procs

    def assert_code(self, code, call, **kwargs):
        with self.assertRaises(waveform.WaveformError) as caught:
            call(**kwargs)
        self.assertEqual(caught.exception.code, code)

    def assert_no_cache(self):
        self.assertIsNone(waveform.cached(self.request))
        self.assertFalse(self.cache.exists())
        self.assertEqual(list(self.wave_dir.glob(".*.tmp-*")), [])

    def assert_reaped(self, proc):
        self.assertTrue(proc.stdout.closed)
        self.assertIsNotNone(proc.returncode)
        if os.name == "nt":
            self.assertIsNotNone(proc.poll())
        else:
            with self.assertRaises(ChildProcessError):
                os.waitpid(proc.pid, os.WNOHANG)

    def test_request_key_selects_canonical_path_actual_source_version_and_parameters(self):
        alias = self.root / "alias.wav"
        self.make_symlink(alias, self.audio)
        second = self.root / "second.wav"
        os.link(self.audio, second)
        # Creating a hard link changes ctime; capture the baseline after setup.
        original = waveform.prepare(self.audio)
        self.assertEqual(waveform.prepare(alias).key, original.key)
        self.assertNotEqual(waveform.prepare(second).key, original.key)
        self.assertNotEqual(waveform.prepare(self.audio, "vocals").key, original.key)
        with patch.object(waveform, "RATE", 200):
            self.assertNotEqual(waveform.prepare(self.audio).key, original.key)
        with patch.object(waveform, "STEP", 0.04):
            self.assertNotEqual(waveform.prepare(self.audio).key, original.key)
        st = self.audio.stat()
        replacement = self.root / "replacement.wav"
        replacement.write_bytes(b"other")
        os.utime(replacement, ns=(st.st_atime_ns, st.st_mtime_ns))
        replacement.replace(self.audio)
        self.assertNotEqual(waveform.prepare(self.audio).key, original.key)

    def test_missing_audio_and_missing_media_helper_preserve_sync_errors(self):
        with self.assertRaises(waveform.WaveformError) as caught:
            waveform.prepare(self.root / "missing.wav")
        self.assertEqual(caught.exception.code, "audio_not_found")
        self.assertEqual(waveform.peaks(self.root), {"error": "音频文件不存在"})
        with patch.object(waveform.MEDIA, "start_pcm",
                          side_effect=waveform.MEDIA.MediaError("media_missing")):
            self.assert_code("media_missing", self.generate)
            self.assertEqual(waveform.peaks(self.audio), {"error": "没有原生媒体解码器"})
        self.assert_no_cache()

    def test_nonblocking_cache_hit_with_valid_peaks_and_exact_partial_bucket(self):
        procs = self.mock_decoder(_EMIT_PCM)
        stages = []
        with patch.object(waveform, "_READ_BYTES", 3):
            out = self.generate(on_stage=stages.append)
        self.assertEqual(out["duration"], 0.07)
        self.assertEqual(out["step"], 0.02)
        self.assertEqual(out["peaks"], [[-1.0, 0.5], [0.0, 1.0], [-0.25, 0.25], [0.125, 0.125]])
        self.assertEqual(stages, ["waiting", "decoding", "committing"])
        self.assertEqual(len(procs), 1)
        self.assert_reaped(procs[0])
        with patch.object(waveform, "_key_lock", side_effect=AssertionError("cache took job lock")), \
             patch.object(waveform.MEDIA, "start_pcm", side_effect=AssertionError("cache looked for media helper")):
            self.assertEqual(waveform.cached(self.request), out)
            self.assertEqual(waveform.peaks(self.audio), out)

    def test_cache_validation_rejects_invalid_json_shape_key_and_values(self):
        self.mock_decoder(_EMIT_PCM)
        self.generate()
        original = self.cache.read_text(encoding="utf-8")
        invalid = ["{", "[]"]
        for key, value in [("duration", float("nan")), ("duration", 99), ("step", True),
                           ("audio_size", -1), ("audio_mtime", 0), ("peaks", []),
                           ("peaks", [[1, -1]] * 4), ("peaks", [[True, 1]] * 4)]:
            envelope = json.loads(original)
            envelope["waveform"][key] = value
            invalid.append(json.dumps(envelope))
        envelope = json.loads(original)
        envelope["key"] = "other"
        invalid.append(json.dumps(envelope))
        for raw in invalid:
            with self.subTest(raw=raw):
                self.cache.write_text(raw, encoding="utf-8")
                self.assertIsNone(waveform.cached(self.request))
        self.assertEqual(self.generate(), waveform.cached(self.request))

    def test_cache_lookup_rejects_fifo_and_oversize_file(self):
        self.wave_dir.mkdir()
        if hasattr(os, "mkfifo"):
            os.mkfifo(self.cache)
            self.assertIsNone(waveform.cached(self.request))
            self.cache.unlink()
        else:
            self.assertIsNone(waveform.cached(self.request))
        self.cache.write_bytes(b" " * 11)
        with patch.object(waveform, "_MAX_CACHE_BYTES", 10):
            self.assertIsNone(waveform.cached(self.request))

    def test_old_cache_cannot_be_read_using_retained_or_new_request(self):
        self.mock_decoder(_EMIT_PCM)
        self.generate()
        self.audio.write_bytes(b"changed audio")
        new_request = waveform.prepare(self.audio)
        self.assertNotEqual(new_request.key, self.request.key)
        self.assertIsNone(waveform.cached(self.request))
        self.assertIsNone(waveform.cached(new_request))
        self.assert_code("audio_changed", self.generate)
        self.assertEqual(self.generate(new_request), waveform.cached(new_request))

    def test_symlink_retargeting_invalidates_request(self):
        alias = self.root / "alias.wav"
        self.make_symlink(alias, self.audio)
        req = waveform.prepare(alias)
        alias.unlink()
        alternate = self.root / "alternate.wav"
        alternate.write_bytes(b"audio")
        self.make_symlink(alias, alternate)
        with self.assertRaises(waveform.WaveformError) as caught:
            self.generate(req)
        self.assertEqual(caught.exception.code, "audio_changed")
        self.assert_no_cache()

    def test_nonzero_exit_empty_output_and_misaligned_sample_never_cache(self):
        for program in [_EMIT_PCM + "; raise SystemExit(1)", "pass", "import os; os.write(1, b'x')"]:
            with self.subTest(program=program), patch.object(
                    waveform.MEDIA, "start_pcm",
                    side_effect=lambda *args, **kw: _REAL_SPAWN(
                        [sys.executable, "-c", program], stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                        **({} if os.name == "nt" else {"start_new_session": True}))):
                self.assert_code("decode_failed", self.generate)
                self.assert_no_cache()

    def test_output_is_capped(self):
        procs = self.mock_decoder(_EMIT_PCM)
        with patch.object(waveform, "_MAX_PEAKS", 3):
            self.assert_code("decode_failed", self.generate)
        self.assert_no_cache()
        self.assert_reaped(procs[0])

    def test_cancel_after_partial_output_closes_pipe_and_reaps_before_return(self):
        marker = self.root / "running"
        procs = self.mock_decoder(
            _EMIT_PCM + f"; open({str(marker)!r}, 'w').close(); import time; time.sleep(30)"
        )
        self.assert_code("canceled", self.generate, cancel_requested=marker.exists)
        self.assertEqual(len(procs), 1)
        self.assert_reaped(procs[0])
        self.assert_no_cache()

    def test_timeout_waiting_for_exit_after_stdout_eof_reaps(self):
        procs = self.mock_decoder(_EMIT_PCM + "; os.close(1); import time; time.sleep(30)")
        self.assert_code("timeout", self.generate, deadline=time.monotonic() + 0.3)
        self.assertEqual(len(procs), 1)
        self.assert_reaped(procs[0])
        self.assert_no_cache()

    def test_slot_wait_is_cancellable_and_bounded_and_does_not_spawn(self):
        slot = threading.BoundedSemaphore(1)
        acquired = threading.Event()
        cancel = threading.Event()
        with patch.object(waveform, "_SEM", slot), slot, \
             patch.object(waveform.MEDIA, "start_pcm", side_effect=AssertionError("started media helper")):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(self.generate, on_stage=lambda _: acquired.set(),
                                     cancel_requested=lambda: acquired.is_set() and cancel.is_set())
                self.assertTrue(acquired.wait(1))
                cancel.set()
                self.assert_code("canceled", future.result, timeout=1)
            self.assert_code("timeout", self.generate, deadline=time.monotonic() + 0.03)
        self.assert_no_cache()

    def test_concurrent_same_request_decodes_once_and_cache_lookup_does_not_wait(self):
        ready, release = threading.Event(), threading.Event()
        procs = self.mock_decoder(_EMIT_PCM)

        def on_stage(stage):
            if stage == "decoding":
                ready.set()
                if not release.wait(2):
                    raise AssertionError("generation did not resume")

        with ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(self.generate, on_stage=on_stage)
            self.assertTrue(ready.wait(1))
            second = pool.submit(self.generate)
            try:
                self.assertIsNone(pool.submit(waveform.cached, self.request).result(timeout=1))
            finally:
                release.set()
            self.assertEqual(first.result(timeout=2), second.result(timeout=2))
        self.assertEqual(len(procs), 1)

    def test_different_keys_share_slot_and_cancel_reaps_before_reuse(self):
        other = self.root / "other.wav"
        other.write_bytes(b"other")
        other_request = waveform.prepare(other)
        marker = self.root / "first-running"
        cancel = threading.Event()
        seen = []

        def start_pcm(path, rate, *, stderr=subprocess.PIPE, timeout=10, cancel_requested=lambda: False):
            program = _EMIT_PCM
            if not seen:
                program += f"; open({str(marker)!r}, 'w').close(); import time; time.sleep(30)"
            else:
                self.assert_reaped(seen[0])
            kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=stderr, bufsize=0)
            if os.name == "nt":
                proc = _REAL_WIN_SPAWN([sys.executable, "-c", program], **kwargs)
            else:
                proc = _REAL_POPEN([sys.executable, "-c", program],
                                   **kwargs, start_new_session=True)
            seen.append(proc)
            return proc

        slot = threading.BoundedSemaphore(1)
        with patch.object(waveform, "_SEM", slot), \
             patch.object(waveform.MEDIA, "start_pcm", side_effect=start_pcm), \
             ThreadPoolExecutor(max_workers=2) as pool:
            running = threading.Event()

            def canceled():
                if marker.exists():
                    running.set()
                return cancel.is_set()

            first = pool.submit(self.generate, cancel_requested=canceled)
            try:
                self.assertTrue(running.wait(1))
                self.assert_code("timeout", self.generate, request=other_request,
                                 deadline=time.monotonic() + 0.05)
                second = pool.submit(self.generate, other_request)
            finally:
                cancel.set()
            self.assert_code("canceled", first.result, timeout=2)
            self.assertEqual(second.result(timeout=2), waveform.cached(other_request))
        self.assertEqual(len(seen), 2)
        self.assert_no_cache()

    def test_cancel_before_commit_and_atomic_publish(self):
        self.mock_decoder(_EMIT_PCM)
        observed = []

        def deny():
            observed.append(waveform.cached(self.request))
            return False

        self.assert_code("canceled", self.generate, begin_commit=deny)
        self.assertEqual(observed, [None])
        self.assert_no_cache()
        cancel = threading.Event()

        def enter_commit():
            observed.append(waveform.cached(self.request))
            cancel.set()

        out = self.generate(begin_commit=enter_commit, cancel_requested=cancel.is_set)
        self.assertEqual(observed, [None, None])
        self.assertEqual(waveform.cached(self.request), out)

    def test_source_changed_during_decode_or_commit_does_not_publish(self):
        for when in ("decoding", "commit"):
            with self.subTest(when=when):
                self.request = waveform.prepare(self.audio)
                self.cache = waveform.cache_path(self.audio)
                changed = b"different audio" if when == "decoding" else b"even newer audio"
                program = _EMIT_PCM
                if when == "decoding":
                    program += f"; from pathlib import Path; Path({str(self.audio)!r}).write_bytes({changed!r})"
                self.mock_decoder(program)

                def begin_commit():
                    self.audio.write_bytes(changed)
                    return True

                self.assert_code("audio_changed", self.generate, begin_commit=begin_commit)
                self.assert_no_cache()

    def test_source_replacement_during_rename_cannot_be_served_or_reported_as_success(self):
        self.mock_decoder(_EMIT_PCM)
        replace = os.replace

        def replace_with_race(src, dst):
            self.audio.write_bytes(b"replaced during rename")
            replace(src, dst)
            self.assertIsNone(waveform.cached(self.request))

        with patch.object(waveform.os, "replace", side_effect=replace_with_race):
            self.assert_code("audio_changed", self.generate)
        self.assertIsNone(waveform.cached(waveform.prepare(self.audio)))

    def test_failed_force_preserves_last_valid_cache(self):
        procs = self.mock_decoder(_EMIT_PCM)
        original = self.generate()
        with patch.object(waveform.os, "replace", side_effect=OSError("disk error")):
            self.assertEqual(waveform.peaks(self.audio, force=True), {"error": "无法写入波形缓存"})
        self.assertEqual(len(procs), 2)
        self.assertEqual(waveform.cached(self.request), original)
        self.assertEqual(list(self.wave_dir.glob(".*.tmp-*")), [])


if __name__ == "__main__":
    unittest.main()
