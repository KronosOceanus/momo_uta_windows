"""Windows curl pipe-reader integration tests against a local HTTP server."""
import os
import shutil
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic
from unittest.mock import patch

from momo_player.core.lyrics import http


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/slow":
            time.sleep(3)
            body = b"late"
            status = 200
        elif self.path == "/limited":
            body = b"limited"
            status = 429
        else:
            body = "歌詞 lyrics".encode("utf-8")
            status = 200
        try:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, *_args):
        pass


@unittest.skipUnless(os.name == "nt" and shutil.which("curl"),
                     "requires Windows and curl")
class TestWindowsLyricsTransport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def _fetch(self, path, *, cancel_event=None):
        return http.fetch_text(
            self.base + path, deadline=monotonic() + 5, cancel_event=cancel_event,
            headers={"Accept": "text/plain"}, https_only=False)

    def test_pipe_reader_returns_utf8_body_and_classifies_http_429(self):
        env = dict(os.environ, no_proxy="*")
        with patch.object(http, "_curl_env", return_value=env):
            self.assertEqual(self._fetch("/ok"), "歌詞 lyrics")
            with self.assertRaises(http.LyricsRateLimited):
                self._fetch("/limited")

    def test_cancel_terminates_curl_and_closes_pipe_reader(self):
        cancel = threading.Event()
        env = dict(os.environ, no_proxy="*")
        with patch.object(http, "_curl_env", return_value=env), \
             ThreadPoolExecutor(max_workers=1) as pool:
            request = pool.submit(self._fetch, "/slow", cancel_event=cancel)
            time.sleep(0.2)
            started = monotonic()
            cancel.set()
            with self.assertRaises(http.ManualSearchCanceled):
                request.result(timeout=2)
            self.assertLess(monotonic() - started, 1.5)
            self.assertFalse(any(t.name.startswith("curl-") and t.is_alive()
                                 for t in threading.enumerate()))

    def test_deadline_terminates_curl_and_joins_pipe_readers(self):
        env = dict(os.environ, no_proxy="*")
        with patch.object(http, "_curl_env", return_value=env):
            started = monotonic()
            with self.assertRaises(http.LyricsRequestTimeout):
                http.fetch_text(self.base + "/slow", deadline=monotonic() + 5,
                                cancel_event=None, headers={"Accept": "text/plain"},
                                https_only=False, timeout_s=0.3)
        self.assertLess(monotonic() - started, 1.5)
        self.assertFalse(any(t.name.startswith("curl-") and t.is_alive()
                             for t in threading.enumerate()))


if __name__ == "__main__":
    unittest.main()
