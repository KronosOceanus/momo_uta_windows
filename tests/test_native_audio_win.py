"""Windows integration checks for the built native-audio helper."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import wave

from momo_player.service.native_audio import _helper_path


@unittest.skipUnless(sys.platform == "win32" and _helper_path(),
                     "requires the Windows helper built by CMake")
class TestWindowsNativeAudioProtocol(unittest.TestCase):
    def test_v1_status_load_error_and_quit_sequence(self):
        helper = _helper_path()
        proc = subprocess.Popen(
            [str(helper)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0, close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))

        def request(request_id, command, **fields):
            request = {"id": request_id, "cmd": command, **fields}
            proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            frames = []
            while True:
                line = proc.stdout.readline(64 * 1024 + 1)
                if not line:
                    self.fail("helper closed stdout before its reply")
                self.assertLessEqual(len(line), 64 * 1024)
                self.assertTrue(line.endswith(b"\n"))
                frame = json.loads(line)
                frames.append(frame)
                if frame.get("type") == "reply" and frame.get("id") == request_id:
                    return frames

        try:
            status = request(1, "status")
            self.assertEqual([frame["seq"] for frame in status], [1])
            self.assertEqual(status[0]["state"], "paused")
            self.assertIsNone(status[0]["load_id"])
            self.assertFalse(status[0]["engine"])

            failed_load = request(2, "load", path="")
            self.assertEqual([frame["seq"] for frame in failed_load], [2])
            self.assertFalse(failed_load[0]["ok"])
            self.assertEqual(failed_load[0]["error"], "missing path")
            self.assertIsNone(failed_load[0]["load_id"])

            quit_frames = request(3, "quit")
            self.assertEqual([frame["seq"] for frame in quit_frames], [3, 4])
            self.assertEqual(quit_frames[0]["event"], "state")
            self.assertEqual(quit_frames[0]["cause_id"], 3)
            self.assertTrue(quit_frames[1]["ok"])
            self.assertEqual(proc.wait(timeout=5), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream:
                    stream.close()
    @unittest.skipUnless(os.environ.get("MOMO_TEST_AUDIO_DEVICE") == "1",
                         "set MOMO_TEST_AUDIO_DEVICE=1 on a machine with a usable output device")
    def test_44k_stereo_accompaniment_play_and_source_switch(self):
        helper = _helper_path()
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = os.path.join(tmp, "accompaniment-44k-stereo.wav")
            next_path = os.path.join(tmp, "next-44k-stereo.wav")
            for path in (wav_path, next_path):
                with wave.open(path, "wb") as out:
                    out.setnchannels(2)
                    out.setsampwidth(2)
                    out.setframerate(44_100)
                    out.writeframes(b"\0" * (44_100 * 2 * 2))

            proc = subprocess.Popen(
                [str(helper)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, bufsize=0, close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))

            def request(request_id, command, **fields):
                payload = {"id": request_id, "cmd": command, **fields}
                proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
                frames = []
                while True:
                    line = proc.stdout.readline(64 * 1024 + 1)
                    if not line:
                        self.fail("helper closed stdout before its reply")
                    self.assertLessEqual(len(line), 64 * 1024)
                    self.assertTrue(line.endswith(b"\n"))
                    frame = json.loads(line)
                    frames.append(frame)
                    if frame.get("type") == "reply" and frame.get("id") == request_id:
                        return frames

            try:
                commands = (
                    (1, "load", {"path": wav_path}),
                    (2, "seek", {"seconds": 0.2}),
                    (3, "transform", {"rate": 1.1, "key": 1}),
                    (4, "loop", {"start": 0.05, "end": 0.4, "from": 0.2}),
                    (5, "clear_loop", {}),
                    (6, "play", {}),
                    (7, "load", {"path": next_path}),
                    (8, "pause", {}),
                )
                for request_id, command, fields in commands:
                    frames = request(request_id, command, **fields)
                    reply = next(frame for frame in frames
                                 if frame.get("type") == "reply"
                                 and frame.get("id") == request_id)
                    self.assertTrue(reply.get("ok"),
                                    f"{command} failed: {reply.get('error')}")
                quit_frames = request(9, "quit")
                self.assertTrue(any(frame.get("type") == "reply" and frame.get("id") == 9
                                    and frame.get("ok") for frame in quit_frames))
                self.assertEqual(proc.wait(timeout=5), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream:
                        stream.close()


if __name__ == "__main__":
    unittest.main()
