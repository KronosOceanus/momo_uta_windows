"""Loopback checks for the native audio event observer."""
import json
import shlex
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from momo_player.http.routes import TOKEN
from momo_player.http.server import make_server
from momo_player.service import native_audio as AUDIO


@unittest.skipIf(sys.platform == "win32", "POSIX shell fake-helper fixture; Windows native helper protocol is tested separately")
class NativeAudioEventsHTTPTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server = cls.enterClassContext(make_server(0))
        cls.port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, 5)
        cls.addClassCleanup(server.shutdown)

    def setUp(self):
        AUDIO._stop()
        self.addCleanup(AUDIO._stop)

    def post(self, payload, *, token=TOKEN, origin=None, host=None):
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["X-Momo-Token"] = token
        if origin is not None:
            headers["Origin"] = origin
        if host is not None:
            headers["Host"] = host
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/api/native_audio", json.dumps(payload), headers)
            with conn.getresponse() as response:
                return response.status, json.load(response)
        finally:
            conn.close()

    def test_observer_is_authenticated_and_does_not_launch_helper(self):
        query = {"action": "events", "epoch": "old", "after": 0}
        with patch.object(AUDIO, "_helper_path") as helper:
            self.assertEqual(self.post(query, token=None)[0], 403)
            self.assertEqual(self.post(query, origin="https://example.test")[0], 403)
            self.assertEqual(self.post(query, host="example.test")[0], 403)
            status, payload = self.post(query)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload, {"ok": True, "epoch": None, "reset": True,
                                       "events": [], "cursor": 0})
            helper.assert_not_called()

    def test_bad_cursor_does_not_launch_helper(self):
        with patch.object(AUDIO, "_helper_path") as helper:
            for fields in ({"epoch": "test"}, {"epoch": "test", "after": True},
                           {"epoch": "test", "after": -1}, {"epoch": 1, "after": 0}):
                status, payload = self.post({"action": "events", **fields})
                self.assertEqual((status, payload["kind"]), (400, "invalid_cursor"))
            helper.assert_not_called()

    def test_reply_and_events_are_distinct_and_do_not_return_local_paths(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = root / "fake.py"
        executable = root / "fake-helper"
        executable.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} "
                              f"{shlex.quote(str(script))} \"$@\"\n", encoding="utf-8")
        executable.chmod(0o700)
        script.write_text('''\
import json
import sys

assert sys.argv[1:] == []
seq = 0
load_id = None
snapshot = dict(state="paused", current=0, duration=10, volume=1, rate=1, pitch=0,
                loop=False, loop_start=0, loop_end=0, ended=False, engine=True)
for line in sys.stdin:
    req = json.loads(line)
    if req["cmd"] == "quit":
        break
    if req["cmd"] == "load":
        assert req["path"] == "/private/local-song.wav"
        load_id = req["id"]
        seq += 1
        out = dict(v=1, type="event", seq=seq, event="state", load_id=load_id,
                   cause_id=req["id"], path=req["path"], **snapshot)
        print(json.dumps(out), flush=True)
    seq += 1
    out = dict(v=1, type="reply", seq=seq, id=req["id"], ok=True, load_id=load_id,
               path="/private/local-song.wav", **snapshot)
    print(json.dumps(out), flush=True)
''', encoding="utf-8")
        with patch.object(AUDIO, "_helper_path", return_value=executable), \
             patch.object(AUDIO.AUDIO_SOURCE.LIB, "resolve", return_value={"file": "/private/local-song.wav"}):
            status, loaded = self.post({"action": "load", "src": "/audio/song"})
            self.assertEqual(status, 200, loaded)
            ipc = loaded["ipc"]
            self.assertEqual(ipc["seq"], 2)
            self.assertIsInstance(ipc["load_id"], int)
            self.assertNotIn("/private/", json.dumps(loaded))

            status, batch = self.post({"action": "events", "epoch": ipc["epoch"], "after": 0})
            self.assertEqual(status, 200, batch)
            self.assertFalse(batch["reset"])
            self.assertEqual(batch["cursor"], 2)
            self.assertEqual([(e["seq"], e["event"], e["load_id"]) for e in batch["events"]],
                             [(1, "state", ipc["load_id"])])
            self.assertNotIn("/private/", json.dumps(batch))

            status, snapshot = self.post({"action": "status"})
            self.assertEqual(status, 200, snapshot)
            self.assertEqual(snapshot["ipc"]["seq"], 3)
            status, empty = self.post({"action": "events", "epoch": ipc["epoch"], "after": 2})
            self.assertEqual(status, 200, empty)
            self.assertEqual(empty["events"], [])
            self.assertEqual(empty["cursor"], 3)
