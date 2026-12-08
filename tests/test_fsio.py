"""fsio：原子写、JSON 读、可重入文件锁。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import fsio


class TestFsio(unittest.TestCase):
    def test_atomic_text_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / "a" / "x.json"
            fsio.atomic_write_json(p, {"v": 1}, indent=None)
            self.assertEqual(fsio.read_json(p), {"v": 1})
            self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"v": 1})
            self.assertEqual([x.name for x in p.parent.glob(".x.json.tmp-*")], [])

    def test_atomic_text_uses_lf_newlines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "text.lrc"
            fsio.atomic_write_text(path, "line one\nline two\n")
            self.assertEqual(path.read_bytes(), b"line one\nline two\n")

    def test_lock_is_reentrant(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "x.lock"
            with fsio.locked(lock):
                with fsio.locked(lock):
                    self.assertTrue(lock.exists())

    def test_lock_serializes_threads(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "x.lock"
            active = 0
            peak = 0
            guard = threading.Lock()

            def work():
                nonlocal active, peak
                with fsio.locked(lock):
                    with guard:
                        active += 1
                        peak = max(peak, active)
                    import time
                    time.sleep(0.02)
                    with guard:
                        active -= 1

            threads = [threading.Thread(target=work) for _ in range(3)]
            for t in threads: t.start()
            for t in threads: t.join()
            self.assertEqual(peak, 1)
    @unittest.skipUnless(os.name == "nt", "Windows msvcrt lock")
    def test_lock_serializes_processes(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "shared.lock"
            marker = Path(tmp) / "acquired"
            script = (
                "import sys; from pathlib import Path; "
                "from momo_player.core.fsio import locked; "
                "cm=locked(sys.argv[1]); cm.__enter__(); "
                "Path(sys.argv[2]).write_text('ok'); cm.__exit__(None,None,None)"
            )
            with fsio.locked(lock):
                child = subprocess.Popen([sys.executable, "-c", script, str(lock), str(marker)])
                time.sleep(0.25)
                self.assertFalse(marker.exists())
            self.assertEqual(child.wait(timeout=5), 0)
            self.assertEqual(marker.read_text(encoding="utf-8"), "ok")

    @unittest.skipUnless(os.name == "nt", "Windows replace retry")
    def test_replace_retries_sharing_violation(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, destination = Path(tmp) / "source", Path(tmp) / "destination"
            source.write_text("new", encoding="utf-8")
            destination.write_text("old", encoding="utf-8")
            busy = PermissionError("sharing violation")
            busy.winerror = 32
            with patch.object(fsio.os, "replace", side_effect=[busy, busy, None]) as replace, \
                 patch.object(fsio.time, "sleep") as sleep:
                fsio.replace_file(source, destination)
            self.assertEqual(replace.call_count, 3)
            self.assertEqual(sleep.call_count, 2)


if __name__ == "__main__":
    unittest.main()
