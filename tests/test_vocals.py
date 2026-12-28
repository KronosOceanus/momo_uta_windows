"""人声分离：VAD 统计与缓存路径（不跑 demucs 本体）。"""
import array
import json
import math
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from momo_player.core import vocals
from momo_player.core import vocals as vocals_mod


def _write_wav(path: Path, segments):
    """segments: [(秒数, 振幅)]，16k 单声道。"""
    rate = vocals.SAMPLE_RATE
    frames = array.array("h")
    for sec, amp in segments:
        n = int(sec * rate)
        for i in range(n):
            frames.append(int(amp * 32767 * math.sin(2 * math.pi * 220 * i / rate)))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames.tobytes())


class TestVocalStats(unittest.TestCase):
    def test_song_with_vocals_has_high_ratio(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "v.wav"
            _write_wav(p, [(1.0, 0.0), (2.0, 0.5), (1.0, 0.0), (2.0, 0.5)])
            s = vocals.analyze(p)
            self.assertGreater(s["ratio"], 0.3)
            self.assertAlmostEqual(s["duration"], 6.0, delta=0.1)

    def test_silence_has_zero_ratio(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "v.wav"
            _write_wav(p, [(3.0, 0.0)])
            s = vocals.analyze(p)
            self.assertEqual(s["ratio"], 0.0)

    def test_status_none_then_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(vocals, "VOCALS", Path(tmp)):
                uid = "abc123"
                self.assertEqual(vocals.status(uid)["state"], "none")
                generation = "0123456789abcdef01234567"
                d, _legacy_wav, meta = vocals.paths(uid)
                d.mkdir(parents=True)
                vocals_wav = d / f"vocals-{generation}.wav"
                accompaniment_wav = d / f"accompaniment-{generation}.wav"
                vocals_wav.write_bytes(b"vocals")
                accompaniment_wav.write_bytes(b"accompaniment")
                meta.write_text(json.dumps({
                    "schema": 2, "cache_generation": generation,
                    "model": vocals.MODEL, "has_vocals": True,
                    "has_accompaniment": True,
                    "files": {"vocals": vocals_wav.name,
                              "accompaniment": accompaniment_wav.name},
                    "accompaniment": {"format": "wav", "sample_rate": 44100,
                                      "channels": 2},
                    "ratio": 0.4, "duration": 10,
                }), encoding="utf-8")
                st = vocals.status(uid)
                self.assertEqual(st["state"], "done")
                self.assertTrue(st["has_vocals"])


class TestVocalCompletionResult(unittest.TestCase):
    def test_worker_completion_preserves_analysis_metadata_on_ticket(self):
        uid = "result-uid"
        ticket = vocals_mod.Ticket(uid)
        ticket._state = {"state": "queued", "since": 0}
        metadata = {"model": "htdemucs", "created": 2, "has_vocals": False,
                    "duration": 12.0, "ratio": 0.01}

        class OneItemQueue:
            def __init__(self):
                self.item = (ticket, "audio")

            def get(self):
                if self.item is None:
                    raise StopIteration
                item, self.item = self.item, None
                return item

            def task_done(self):
                pass

        states = {uid: ticket}
        with patch.object(vocals_mod, "_queue", OneItemQueue()), \
             patch.object(vocals_mod, "_states", states), \
             patch.object(vocals_mod, "_separate", return_value=metadata):
            with self.assertRaises(StopIteration):
                vocals_mod._run()
            result = vocals_mod.status(uid, ticket=ticket)

        self.assertEqual(result["state"], "done")
        self.assertFalse(result["has_vocals"])
        self.assertEqual(result["model"], "htdemucs")
        self.assertEqual(result["ratio"], 0.01)


class TestVocalCancel(unittest.TestCase):
    def test_cancel_queued_task_and_retry_stale_entry_is_ignored(self):
        from queue import Queue
        with tempfile.TemporaryDirectory() as tmp:
            q, states = Queue(), {}
            with patch.object(vocals_mod, "VOCALS", Path(tmp) / "vocals"), \
                 patch.object(vocals_mod, "_queue", q), \
                 patch.object(vocals_mod, "_states", states), \
                 patch.object(vocals_mod, "_start_worker", lambda: None):
                first = vocals_mod.ensure("u-cancel", str(Path(tmp) / "a.mp3"))
                first_ticket = first["ticket"]
                self.assertEqual(first["state"], "queued")
                canceled = vocals_mod.cancel("u-cancel", ticket=first_ticket)
                self.assertEqual(canceled["state"], "canceled")
                # Retry remains queued even when old uid-only work item is consumed.
                retry = vocals_mod.ensure("u-cancel", str(Path(tmp) / "a.mp3"))
                retry_ticket = retry["ticket"]
                self.assertIsNot(first_ticket, retry_ticket)
                stale, audio = q.get_nowait()
                self.assertIs(stale, first_ticket)
                self.assertIs(states["u-cancel"], retry_ticket)
                self.assertEqual(vocals_mod.status("u-cancel", ticket=retry_ticket)["state"], "queued")
                # A delayed cancellation for the old generation cannot cancel retry.
                self.assertEqual(vocals_mod.cancel("u-cancel", ticket=first_ticket)["state"], "canceled")
                self.assertEqual(vocals_mod.status("u-cancel")["state"], "queued")

    def test_canceling_occupies_uid_until_output_cleanup_finishes(self):
        import threading
        from queue import Queue
        with tempfile.TemporaryDirectory() as tmp:
            q, states = Queue(), {}
            process_started, release_process = threading.Event(), threading.Event()
            cleanup_started, release_cleanup = threading.Event(), threading.Event()
            def separate(uid, audio, *, ticket=None):
                process_started.set()
                release_process.wait(2)
                raise vocals_mod.Cancelled()
            def discard(uid):
                cleanup_started.set()
                release_cleanup.wait(2)
            with patch.object(vocals_mod, "VOCALS", Path(tmp) / "vocals"), \
                 patch.object(vocals_mod, "_queue", q), \
                 patch.object(vocals_mod, "_states", states), \
                 patch.object(vocals_mod, "_separate", separate), \
                 patch.object(vocals_mod, "_discard_outputs", discard), \
                 patch.object(vocals_mod, "_start_worker", lambda: threading.Thread(
                     target=vocals_mod._run, daemon=True).start()):
                first = vocals_mod.ensure("uid", "audio")
                ticket = first["ticket"]
                self.assertTrue(process_started.wait(1))
                self.assertEqual(ticket._state["state"], "running")
                vocals_mod.cancel("uid", ticket=ticket)
                release_process.set()
                self.assertTrue(cleanup_started.wait(1))
                self.assertEqual(vocals_mod.status("uid")["state"], "canceling")
                # No widening of the queue and no sharing the canceled generation.
                retry = vocals_mod.ensure("uid", "audio")
                self.assertEqual(retry["state"], "canceling")
                self.assertNotIn("ticket", retry)
                self.assertIs(states["uid"], ticket)
                self.assertTrue(q.empty())
                release_cleanup.set()
                deadline = __import__("time").time() + 2
                while vocals_mod.status("uid")["state"] == "canceling" and __import__("time").time() < deadline:
                    __import__("time").sleep(0.01)
                self.assertEqual(vocals_mod.status("uid")["state"], "canceled")


class TestVocalCacheModel(unittest.TestCase):
    def test_cache_for_current_demucs_model_is_accepted_and_other_model_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            d = root / "uid"
            d.mkdir()
            meta_path = d / "meta.json"
            with patch.object(vocals_mod, "VOCALS", root):
                meta_path.write_text('{"model":"htdemucs","has_vocals":true}', encoding="utf-8")
                self.assertEqual(vocals_mod.meta("uid")["model"], "htdemucs")
                meta_path.write_text('{"model":"umxhq","has_vocals":true}', encoding="utf-8")
                self.assertIsNone(vocals_mod.meta("uid"))


class TestBundledDemucsModel(unittest.TestCase):
    def test_model_repo_argument_is_never_added_after_weight_removal(self):
        self.assertEqual(vocals_mod._bundled_model_repo_args(), [])


class TestVocalTimeout(unittest.TestCase):
    def test_low_priority_process_uses_below_normal_windows_class(self):
        from unittest.mock import Mock
        proc = Mock()
        proc.returncode = 0
        proc.poll.return_value = 0
        proc.wait.return_value = 0
        with patch.object(vocals_mod.os, "name", "nt"), \
             patch.object(vocals_mod.WIN_CONSOLE, "popen", return_value=proc) as spawn:
            vocals_mod._run_process(["worker"], timeout=1, low_priority=True)
        self.assertEqual(spawn.call_args.kwargs["creationflags"],
                         vocals_mod.WIN_CONSOLE.CREATE_BELOW_NORMAL_PRIORITY_CLASS)

    def test_begin_commit_callback_can_reject_before_cache_publish(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def fake_run(cmd, **kwargs):
                self.assertEqual(Path(cmd[-1]).name, "demucs-input.wav")
                out = Path(cmd[cmd.index("-o") + 1]) / "model" / "song"
                out.mkdir(parents=True)
                (out / "vocals.wav").write_bytes(b"raw vocals" * 10)
                (out / "no_vocals.wav").write_bytes(b"raw accompaniment" * 10)
                return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

            def fake_to_wav(src, dst, **kwargs):
                Path(dst).write_bytes(b"converted" * 10)

            begin_commit = Mock(side_effect=vocals_mod.Cancelled("job cancel requested"))
            ticket = vocals_mod.Ticket("commit-rejected", begin_commit=begin_commit)
            source = root / "source.wav"
            source.write_bytes(b"input")
            with patch.object(vocals_mod, "VOCALS", root / "vocals"), \
                 patch.object(vocals_mod, "TMP_ROOT", root / "tmp" / "vocals"), \
                 patch.object(vocals_mod, "installed", return_value=True), \
                 patch.object(vocals_mod, "_demucs_cmd", return_value=["demucs"]), \
                 patch.object(vocals_mod.MEDIA, "probe", return_value={
                     "duration": 1.0, "sampleRate": 44_100.0, "channels": 2}), \
                 patch.object(vocals_mod.MEDIA, "to_wav", side_effect=fake_to_wav) as to_wav, \
                                   patch.object(vocals_mod, "_run_process", side_effect=fake_run), \
                 patch.object(vocals_mod, "analyze", return_value={
                     "duration": 1, "ratio": 1, "floor": 0, "threshold": 0
                 }):
                with self.assertRaises(vocals_mod.Cancelled):
                    vocals_mod._separate("commit-rejected", str(source), ticket=ticket)
            begin_commit.assert_called_once_with()
            self.assertEqual(to_wav.call_count, 2)
            self.assertFalse((root / "vocals" / "commit-rejected" / "meta.json").exists())
            self.assertFalse(list((root / "vocals" / "commit-rejected").glob("*-*.wav")))

    def test_queue_timeout_has_stable_code(self):
        import threading
        import time
        from queue import Queue
        with tempfile.TemporaryDirectory() as tmp:
            q, states = Queue(), {}
            ticket = vocals_mod.Ticket("queued-timeout")
            ticket._queued_at -= 60
            with patch.object(vocals_mod, "VOCALS", Path(tmp) / "vocals"), \
                 patch.object(vocals_mod, "_queue", q), \
                 patch.object(vocals_mod, "_states", states), \
                 patch.object(vocals_mod, "VC", {**vocals_mod.VC, "queue_timeout_s": 0.01}):
                states[ticket._uid] = ticket
                q.put((ticket, "audio"))
                worker = threading.Thread(target=vocals_mod._run, daemon=True)
                worker.start()
                deadline = time.time() + 2
                while ticket._state["state"] == "queued" and time.time() < deadline:
                    time.sleep(0.01)
                self.assertEqual(ticket._state["state"], "failed")
                self.assertEqual(ticket._state["error_code"], "timeout")

    def test_demucs_timeout_kills_and_cleans_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "a.mp3"
            source.write_bytes(b"input")
            with patch.object(vocals_mod, "VOCALS", root / "vocals"), \
                 patch.object(vocals_mod, "TMP_ROOT", root / "tmp" / "vocals"), \
                 patch.object(vocals_mod, "installed", return_value=True), \
                 patch.object(vocals_mod.MEDIA, "probe", return_value={
                     "duration": 1.0, "sampleRate": 44_100.0, "channels": 2}), \
                 patch.object(vocals_mod.MEDIA, "to_wav", side_effect=lambda _src, dst, **_kw:
                              Path(dst).write_bytes(b"wav")), \
                 patch.object(vocals_mod, "_run_process",
                              side_effect=RuntimeError("人声分离执行超时")):
                with self.assertRaises(RuntimeError) as cm:
                    vocals_mod._separate("uid-timeout", str(source))
            self.assertIn("超时", str(cm.exception))
            self.assertEqual(list((root / "tmp" / "vocals").glob("*")), [])

    def test_media_probe_timeout_maps_to_separation_timeout_and_cleans_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "input.wav"
            source.write_bytes(b"input")
            with patch.object(vocals_mod, "VOCALS", root / "vocals"), \
                 patch.object(vocals_mod, "TMP_ROOT", root / "tmp" / "vocals"), \
                 patch.object(vocals_mod, "installed", return_value=True), \
                 patch.object(vocals_mod.MEDIA, "probe",
                              side_effect=vocals_mod.MEDIA.MediaError("timeout", "probe timed out")):
                with self.assertRaises(vocals_mod.SeparationTimeout) as caught:
                    vocals_mod._separate("probe-timeout", str(source))
            self.assertEqual(caught.exception.code, "timeout")
            self.assertEqual(list((root / "tmp" / "vocals").glob("*")), [])

    def test_media_cancel_maps_to_cancelled_and_cleans_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "input.wav"
            source.write_bytes(b"input")
            ticket = vocals_mod.Ticket("probe-cancel")
            ticket._cancel.set()
            with patch.object(vocals_mod, "VOCALS", root / "vocals"), \
                 patch.object(vocals_mod, "TMP_ROOT", root / "tmp" / "vocals"), \
                 patch.object(vocals_mod, "installed", return_value=True), \
                 patch.object(vocals_mod.MEDIA, "probe",
                              side_effect=vocals_mod.MEDIA.MediaError("cancelled")):
                with self.assertRaises(vocals_mod.Cancelled):
                    vocals_mod._separate("probe-cancel", str(source), ticket=ticket)
            self.assertEqual(list((root / "tmp" / "vocals").glob("*")), [])

    @unittest.skipUnless(sys.platform == "darwin", "POSIX process-group test; Windows Job Object/tree behavior is covered by tests/test_win_console.py")
    def test_timeout_kills_child_process_group(self):
        import subprocess
        import sys
        import time
        with tempfile.TemporaryDirectory() as tmp:
            pidfile = Path(tmp) / "child.pid"
            child = "import time; time.sleep(30)"
            parent = ("import subprocess,sys,time;"
                      "p=subprocess.Popen([sys.executable,'-c',%r]);"
                      "open(%r,'w').write(str(p.pid));time.sleep(30)"
                      % (child, str(pidfile)))
            with self.assertRaises(RuntimeError) as cm:
                vocals_mod._run_process([sys.executable, "-c", parent],
                                        timeout=0.6)
            self.assertIn("超时", str(cm.exception))
            self.assertEqual(getattr(cm.exception, "code", None), "timeout")
            deadline = time.time() + 3
            while time.time() < deadline:
                try:
                    pid = int(pidfile.read_text())
                except Exception:
                    time.sleep(0.05); continue
                ps = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                                    capture_output=True, text=True)
                if not ps.stdout.strip() or ps.stdout.strip().startswith("Z"):
                    break
                time.sleep(0.05)
            else:
                self.fail("辅助子进程仍然存活")


class TestVocalCleanup(unittest.TestCase):
    def test_cleanup_keeps_valid_unlisted_cache_and_removes_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vocals = root / "vocals"
            job = root / "tmp" / "vocals" / "job"
            job.mkdir(parents=True)
            for uid in ("keep", "orphan"):
                d = vocals / uid
                d.mkdir(parents=True)
                (d / "vocals.wav").write_bytes(b"x" * 10)
                (d / "meta.json").write_text('{"created":1,"last_used":1}', encoding="utf-8")
            with patch.object(vocals_mod, "VOCALS", vocals), \
                 patch.object(vocals_mod, "TMP_ROOT", root / "tmp" / "vocals"), \
                 patch.object(vocals_mod, "_states", {}):
                res = vocals_mod.cleanup(protected={"keep"})
            self.assertTrue((vocals / "keep" / "vocals.wav").is_file())
            self.assertTrue((vocals / "orphan" / "vocals.wav").is_file())
            self.assertFalse(job.exists())
            self.assertNotIn("orphan", res["removed"])

    def test_cleanup_keeps_pure_meta_without_wav(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vocals = root / "vocals"
            d = vocals / "pure"
            d.mkdir(parents=True)
            (d / "meta.json").write_text(
                '{"has_vocals": false, "created": 1, "last_used": 1}', encoding="utf-8")
            with patch.object(vocals_mod, "VOCALS", vocals), \
                 patch.object(vocals_mod, "TMP_ROOT", root / "tmp" / "vocals"), \
                 patch.object(vocals_mod, "_states", {}):
                res = vocals_mod.cleanup(protected={"pure"})
            self.assertTrue((d / "meta.json").is_file())
            self.assertFalse((d / "vocals.wav").exists())
            self.assertNotIn("pure", res["removed"])

    def test_cleanup_cap_evicts_oldest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vocals = root / "vocals"
            for uid, used in (("old", 1), ("new", 2)):
                d = vocals / uid
                d.mkdir(parents=True)
                (d / "vocals.wav").write_bytes(b"x" * 100)
                (d / "meta.json").write_text(
                    '{"created":%d,"last_used":%d}' % (used, used), encoding="utf-8")
            with patch.object(vocals_mod, "VOCALS", vocals), \
                 patch.object(vocals_mod, "TMP_ROOT", root / "tmp" / "vocals"), \
                 patch.object(vocals_mod, "_states", {}):
                res = vocals_mod.cleanup(protected={"old", "new"}, max_bytes=150)
            self.assertFalse((vocals / "old").exists())
            self.assertTrue((vocals / "new" / "vocals.wav").is_file())
            self.assertIn("old", res["removed"])


if __name__ == "__main__":
    unittest.main()
