import os
import shlex
import signal
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from momo_player.service import native_audio as AUDIO


_REAL_WIN_POPEN = AUDIO.WIN_CONSOLE.popen


def install_fake_helper(testcase, script: Path):
    if os.name == "nt":
        testcase.enterContext(mock.patch.object(
            AUDIO.WIN_CONSOLE, "popen",
            side_effect=lambda _args, **kwargs: _REAL_WIN_POPEN(
                [sys.executable, str(script)], **kwargs)))
    return testcase.enterContext(mock.patch.object(AUDIO, "_helper_path", return_value=script))


class NativeAudioBridgeTest(unittest.TestCase):
    def setUp(self):
        AUDIO._stop()

    def tearDown(self):
        AUDIO._stop()

    def test_missing_helper_is_classified(self):
        with mock.patch.object(AUDIO, "_helper_path", return_value=None):
            with self.assertRaises(AUDIO.NativeAudioError) as cm:
                AUDIO.action({"action": "status"})
        self.assertEqual(cm.exception.kind, "helper_missing")


    def test_helper_stderr_is_drained_to_diag(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "helper"
            script.write_text('''#!/usr/bin/env python3
import json, sys
seq = 0
for line in sys.stdin:
    req = json.loads(line)
    print("native-diagnostic", file=sys.stderr, flush=True)
    seq += 1
    print(json.dumps(dict(v=1, type="reply", seq=seq, id=req["id"],
        load_id=None, ok=True, state="paused", current=0, duration=0,
        volume=1, rate=1, pitch=0, loop=False, loop_start=0,
        loop_end=0, ended=False, engine=True)), flush=True)
''', encoding="utf-8")
            script.chmod(0o755)
            with install_fake_helper(self, script), \
                 mock.patch.object(AUDIO.diag, "log") as log:
                AUDIO.action({"action": "status"})
                time.sleep(0.1)
        self.assertTrue(any("native-diagnostic" in str(c.args)
                            for c in log.call_args_list))


    def test_native_audio_rejects_arbitrary_local_paths(self):
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            with self.assertRaises(AUDIO.AUDIO_SOURCE.AudioSourceError):
                AUDIO._resolve(f.name)


    def test_native_load_resolves_accompaniment_through_shared_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            accompaniment = Path(tmp) / "accompaniment.wav"
            accompaniment.write_bytes(b"wav")
            with mock.patch.object(AUDIO.AUDIO_SOURCE.LIB, "resolve",
                                   return_value={"file": "/private/mix.mp3"}), \
                 mock.patch.object(AUDIO.AUDIO_SOURCE.VOC, "cache_files",
                                   return_value={"accompaniment": accompaniment}):
                self.assertEqual(
                    AUDIO._resolve("/audio/song?source=accompaniment"), str(accompaniment))
            with self.assertRaises(AUDIO.AUDIO_SOURCE.AudioSourceError):
                AUDIO._resolve("/audio/song?source=mix&extra=1")

    def test_loop_forwards_lead_in_position(self):
        with mock.patch.object(AUDIO, "_cmd", return_value={"ok": True}) as cmd:
            AUDIO.action({"action": "loop", "start": 2, "end": 4, "from": 2.4})
        payload = cmd.call_args.args[0]
        self.assertEqual(payload["start"], 2)
        self.assertEqual(payload["end"], 4)
        self.assertEqual(payload["from"], 2.4)

    def test_unknown_action_does_not_start_helper(self):
        result = AUDIO.action({"action": "nope"})
        self.assertFalse(result["ok"])
        self.assertIn("未知", result["error"])


class NativeAudioEventsBridgeTest(unittest.TestCase):
    def setUp(self):
        AUDIO._stop()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(AUDIO._stop)

    def helper(self, body):
        script = self.root / "fake.py"
        script.write_text('''\
import json
import os
import sys
import time
from pathlib import Path

assert sys.argv[1:] == []
root = Path(__file__).parent
seq = 0


def emit(kind, load_id=None, **fields):
    global seq
    seq += 1
    print(json.dumps(dict(v=1, type=kind, seq=seq, load_id=load_id, **fields)), flush=True)


def request():
    return json.loads(input())


def reply(req, load_id=None, ok=True, **fields):
    emit("reply", load_id, id=req["id"], ok=ok, **fields)

'''+ body, encoding="utf-8")
        if os.name == "nt":
            return install_fake_helper(self, script)
        wrapper = self.root / "helper"
        wrapper.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} "
                           f"{shlex.quote(str(script))} \"$@\"\n", encoding="utf-8")
        wrapper.chmod(0o700)
        return self.enterContext(mock.patch.object(AUDIO, "_helper_path", return_value=wrapper))

    def status(self):
        return AUDIO.action({"action": "status"})["ipc"]

    def poll(self, epoch, after):
        return AUDIO.action({"action": "events", "epoch": epoch, "after": after})

    def until(self, check):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            result = check()
            if result:
                return result
            time.sleep(0.01)
        self.fail("Timed out waiting for fake helper")

    def test_interleaves_events_and_replies_without_exposing_paths(self):
        self.helper('''\
load = request()
assert load["cmd"] == "load" and load["path"] == "/private/track.wav"
load_id = load["id"]
emit("event", load_id, event="state", cause_id=load_id, state="paused", path=load["path"])
reply(load, load_id, state="paused", path=load["path"])
emit("event", load_id, event="current", current=0.5)
stop = request()
assert stop["cmd"] == "stop"
emit("event", load_id, event="error", cause_id=load_id, error="cannot read " + load["path"])
reply(stop, load_id, state="paused")
input()
''')
        with mock.patch.object(AUDIO.AUDIO_SOURCE.LIB, "resolve", return_value={"file": "/private/track.wav"}):
            loaded = AUDIO.action({"action": "load", "src": "/audio/song"})
        ipc = loaded["ipc"]
        self.assertEqual(ipc, {"v": 1, "epoch": ipc["epoch"], "seq": 2, "load_id": loaded["id"]})
        self.assertNotIn("path", loaded)
        stopped = AUDIO.action({"action": "stop"})
        self.assertEqual(stopped["ipc"], {**ipc, "seq": 5})

        batch = self.poll(ipc["epoch"], 0)
        self.assertFalse(batch["reset"])
        self.assertEqual(batch["cursor"], 5)
        self.assertEqual([e["seq"] for e in batch["events"]], [1, 3, 4])
        self.assertEqual(batch["events"][0], {
            "v": 1, "type": "event", "seq": 1, "event": "state", "load_id": loaded["id"],
            "cause_id": loaded["id"], "state": "paused",
        })
        self.assertNotIn("/private/", repr(batch))
        self.assertEqual([e["seq"] for e in self.poll(ipc["epoch"], 2)["events"]], [3, 4])
        self.assertEqual(self.poll(ipc["epoch"], 5)["events"], [])

    def test_failed_load_may_clear_identity_and_keeps_generation(self):
        self.helper('''\
first = request()
reply(first, first["id"])
reply(request(), ok=False, error="cannot open /private/track.wav")
reply(request())
input()
''')
        with mock.patch.object(AUDIO.AUDIO_SOURCE.LIB, "resolve", return_value={"file": "/private/track.wav"}):
            loaded = AUDIO.action({"action": "load", "src": "/audio/song"})["ipc"]
            with self.assertRaises(AUDIO.NativeAudioError) as cm:
                AUDIO.action({"action": "load", "src": "/audio/other"})
        self.assertEqual(cm.exception.kind, "native_error")
        self.assertNotIn("/private/", str(cm.exception))
        now = self.status()
        self.assertEqual(now, {**loaded, "seq": 3, "load_id": None})
        self.assertEqual(self.poll(now["epoch"], 1)["cursor"], 3)

    def test_ring_overrun_checks_dropped_events_and_counts_replies(self):
        self.enterContext(mock.patch.object(AUDIO, "_EVENT_CAPACITY", 3))
        self.helper('''\
reply(request())
for current in range(4):
    emit("event", event="current", current=current)
reply(request())
input()
''')
        initial = self.status()
        final = self.status()
        epoch = final["epoch"]
        self.assertEqual(initial["seq"], 1)
        self.assertEqual(final["seq"], 6)
        reset = {"ok": True, "epoch": epoch, "reset": True, "events": [], "cursor": 6}
        self.assertEqual(self.poll(epoch, 1), reset)
        self.assertEqual(self.poll(epoch, 7), reset)
        self.assertEqual(self.poll("different", 0), reset)
        batch = self.poll(epoch, 2)
        self.assertFalse(batch["reset"])
        self.assertEqual(batch["cursor"], 6)
        self.assertEqual([e["seq"] for e in batch["events"]], [3, 4, 5])

    def test_invalid_frames_fail_pending_work(self):
        for bad in ('print("broken", flush=True)',
                    'print("{\\\"v\\\":true}", flush=True)',
                    'seq = 1; reply(req)',
                    'emit("reply", id=req["id"] + 1, ok=True)',
                    'emit("reply", id=req["id"], ok="true")',
                    'emit("reply", load_id=req["id"], id=req["id"], ok=True)',
                    'emit("event", event="unknown")',
                    'emit("event", event="state", cause_id=req["id"] + 1)'):
            with self.subTest(frame=bad):
                self.helper(f'req = request()\n{bad}\ninput()\n')
                with self.assertRaises(AUDIO.NativeAudioError) as cm:
                    self.status()
                self.assertEqual(cm.exception.kind, "helper_bad_response")
                self.assertIsNone(self.poll("old", 0)["epoch"])

    def test_eof_unblocks_waiter_and_restart_assigns_new_epoch(self):
        helper_path = self.helper('''\
reply(request())
count = root / "started"
if not count.exists():
    count.touch()
    request()
    sys.exit(0)
input()
''')
        first = self.status()
        with self.assertRaises(AUDIO.NativeAudioError) as cm:
            self.status()
        self.assertEqual(cm.exception.kind, "helper_dead")
        self.assertEqual(self.poll(first["epoch"], first["seq"]), {
            "ok": True, "epoch": None, "reset": True, "events": [], "cursor": 0,
        })
        self.assertEqual(helper_path.call_count, 1)
        second = self.status()
        self.assertEqual(second["seq"], 1)
        self.assertNotEqual(second["epoch"], first["epoch"])
        self.assertEqual(self.poll(first["epoch"], first["seq"])["epoch"], second["epoch"])

    def test_idle_death_invalidates_epoch_without_a_command(self):
        helper_path = self.helper('''\
reply(request())
(root / "pid").write_text(str(os.getpid()))
input()
''')
        initial = self.status()
        pid_file = self.root / "pid"
        self.until(lambda: pid_file.exists() and pid_file.stat().st_size)
        if os.name == "nt":
            AUDIO._EVENT_PROC.proc.kill()
        else:
            os.kill(int(pid_file.read_text()), signal.SIGKILL)
        self.until(lambda: self.poll(initial["epoch"], initial["seq"])["reset"])
        self.assertIsNone(self.poll(initial["epoch"], initial["seq"])["epoch"])
        self.assertEqual(helper_path.call_count, 1)

    def test_timeout_kills_helper_and_stale_reader_cannot_clear_replacement(self):
        self.helper('''\
reply(request())
request()
(root / "waiting").touch()
input()
''')
        initial = self.status()
        old = AUDIO._EVENT_PROC
        with mock.patch.object(AUDIO, "_TIMEOUT", 0.35):
            with self.assertRaises(AUDIO.NativeAudioError) as cm:
                self.status()
        self.assertTrue((self.root / "waiting").exists())
        self.assertEqual(cm.exception.kind, "helper_timeout")
        if os.name == "nt":
            self.assertIsNotNone(old.proc.returncode)
        else:
            self.assertEqual(old.proc.returncode, -signal.SIGKILL)
        self.assertIsNone(self.poll(initial["epoch"], initial["seq"])["epoch"])
        replacement = self.status()
        self.assertNotEqual(replacement["epoch"], initial["epoch"])
        AUDIO._fail_events(old, AUDIO.NativeAudioError("helper_dead", "stale reader"))
        self.assertFalse(self.poll(replacement["epoch"], replacement["seq"])["reset"])

    def test_timeout_also_covers_blocked_request_write(self):
        self.helper('''\
reply(request())
time.sleep(30)
''')
        initial = self.status()
        with mock.patch.object(AUDIO, "_TIMEOUT", 0.2), \
             mock.patch.object(AUDIO, "_resolve", return_value="/" + "x" * 60000):
            with self.assertRaises(AUDIO.NativeAudioError) as cm:
                AUDIO.action({"action": "load", "src": "/audio/song"})
        self.assertEqual(cm.exception.kind, "helper_timeout")
        self.assertIsNone(self.poll(initial["epoch"], initial["seq"])["epoch"])

    def test_poll_does_not_wait_for_command_or_start_another_helper(self):
        helper_path = self.helper('''\
reply(request())
command = request()
emit("event", event="state", state="paused")
while not (root / "release").exists():
    time.sleep(0.01)
reply(command)
input()
''')
        first = self.status()
        results = []
        waiter = threading.Thread(target=lambda: results.append(self.status()))
        waiter.start()
        try:
            def poll_ready():
                batch = self.poll(first["epoch"], first["seq"])
                return batch if batch["events"] else None

            batch = self.until(poll_ready)
            self.assertEqual(batch["cursor"], 2)
            self.assertEqual(results, [])
        finally:
            (self.root / "release").touch()
            waiter.join(3)
        self.assertEqual(results[0]["seq"], 3)
        self.assertEqual(helper_path.call_count, 1)


if __name__ == "__main__":
    unittest.main()
