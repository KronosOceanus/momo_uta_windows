"""Windows hidden-process and Job Object process-tree tests."""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from momo_player.core.platform_win import console


@unittest.skipUnless(os.name == "nt", "Windows Job Object integration")
class TestWindowsConsole(unittest.TestCase):
    def test_spawn_reads_pipes_and_reaps_process_tree_on_kill(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "grandchild-survived"
            child_code = (
                "import pathlib,time; time.sleep(1.0); "
                f"pathlib.Path({str(marker)!r}).write_text('alive')"
            )
            parent_code = (
                "import subprocess,sys,time; "
                f"subprocess.Popen([sys.executable,'-c',{child_code!r}]); "
                "print('ready', flush=True); time.sleep(30)"
            )
            process = console.popen(
                [sys.executable, "-c", parent_code], stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, bufsize=0, text=True)
            self.assertEqual(process.stdout.readline().strip(), "ready")
            process.kill()
            self.assertIsNotNone(process.wait(timeout=3))
            time.sleep(1.2)
            self.assertFalse(marker.exists(), "grandchild escaped the Job Object")
            process.stdout.close()
            process.stderr.close()

    def test_job_creation_failure_uses_taskkill_tree_fallback(self):
        with patch.object(console, "_create_job", return_value=None):
            process = console.popen(
                [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                bufsize=0, text=True)
        self.assertIsNone(process._job)
        self.assertEqual(process.stdout.readline().strip(), "ready")
        process.kill()
        self.assertIsNotNone(process.wait(timeout=5))
        process.stdout.close()
        process.stderr.close()

    def test_job_assignment_failure_uses_taskkill_tree_fallback(self):
        with patch.object(console, "_assign_job", return_value=False):
            process = console.popen(
                [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                bufsize=0, text=True)
        self.assertIsNone(process._job)
        self.assertEqual(process.stdout.readline().strip(), "ready")
        process.kill()
        self.assertIsNotNone(process.wait(timeout=5))
        process.stdout.close()
        process.stderr.close()

    def test_failed_taskkill_uses_recursive_win32_tree_fallback(self):
        failures = (SimpleNamespace(returncode=1), subprocess.TimeoutExpired("taskkill", 2))
        for failure in failures:
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                marker = Path(tmp) / "grandchild-survived"
                child_code = (
                    "import pathlib,time; time.sleep(0.8); "
                    f"pathlib.Path({str(marker)!r}).write_text('alive')"
                )
                parent_code = (
                    "import subprocess,sys,time; "
                    f"subprocess.Popen([sys.executable,'-c',{child_code!r}]); "
                    "print('ready', flush=True); time.sleep(30)"
                )
                with patch.object(console, "_create_job", return_value=None):
                    process = console.popen(
                        [sys.executable, "-c", parent_code], stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, bufsize=0, text=True)
                with process:
                    self.assertEqual(process.stdout.readline().strip(), "ready")
                    with patch.object(console.subprocess, "run", side_effect=[failure]):
                        process.kill()
                    self.assertIsNotNone(process.wait(timeout=5))
                time.sleep(1.0)
                self.assertFalse(marker.exists(), "fallback left a descendant process alive")

    def test_terminate_requests_graceful_signal_before_forced_tree_kill(self):
        with patch.object(console, "_create_job", return_value=None):
            process = console.popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL)
        with patch.object(process._process, "send_signal", side_effect=OSError("no console")) as signal_, \
             patch.object(process, "kill", wraps=process.kill) as kill:
            self.assertTrue(process.stop(grace_s=0.01))
        signal_.assert_called_once()
        kill.assert_called_once()

    def test_failed_force_stop_keeps_context_exit_bounded(self):
        from unittest.mock import Mock, call

        timeout = subprocess.TimeoutExpired("helper", 2)
        raw = Mock(args=["helper"])
        raw.poll.return_value = None
        raw.wait.side_effect = timeout
        raw.send_signal.side_effect = OSError("no console")
        process = console.JobProcess(raw, None)
        with patch.object(process, "_taskkill_tree") as taskkill:
            with self.assertRaisesRegex(ValueError, "original failure"), process:
                raise ValueError("original failure")
        self.assertEqual(raw.wait.call_args_list, [call(timeout=0.5), call(timeout=2)])
        taskkill.assert_called_once()
        raw.stdout.close.assert_not_called()

    def test_child_is_suspended_until_after_job_assignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "started"
            code = f"from pathlib import Path; Path({str(marker)!r}).write_text('run')"
            resume = console._resume_suspended_process

            def check_before_resume(pid):
                self.assertFalse(marker.exists(), "child executed before Job assignment")
                return resume(pid)

            with patch.object(console, "_resume_suspended_process", side_effect=check_before_resume):
                process = console.popen([sys.executable, "-c", code],
                                        stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
            self.assertEqual(process.wait(timeout=5), 0)
            self.assertTrue(marker.is_file())

    def test_repeated_spawn_reaps_win32_handles(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.GetProcessHandleCount.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong))
        kernel.GetProcessHandleCount.restype = ctypes.c_int

        def handle_count():
            count = ctypes.c_ulong()
            self.assertTrue(kernel.GetProcessHandleCount(kernel.GetCurrentProcess(), ctypes.byref(count)))
            return count.value

        baseline = handle_count()
        for _ in range(20):
            process = console.popen([sys.executable, "-c", "pass"],
                                    stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            self.assertEqual(process.wait(timeout=5), 0)
            del process
        self.assertLessEqual(handle_count(), baseline + 2)

    def test_long_path_is_accessible_to_job_managed_helper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deep = root
            for index in range(4):
                deep = deep / (f"segment-{index}-" + "x" * 58)
            target = deep / "input.txt"
            try:
                target.parent.mkdir(parents=True)
                target.write_text("long-path-ok", encoding="utf-8")
            except OSError as exc:
                self.skipTest(f"Windows LongPathsEnabled is not available: {exc}")
            self.assertGreater(len(str(target)), 260)
            process = console.popen(
                [sys.executable, "-c", "import pathlib,sys; print(pathlib.Path(sys.argv[1]).read_text())",
                 str(target)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL, bufsize=0, text=True)
            self.assertEqual(process.stdout.readline().strip(), "long-path-ok")
            self.assertEqual(process.wait(timeout=5), 0)
            process.stdout.close()
            process.stderr.close()

    def test_spawn_kwargs_hides_window(self):
        kwargs = console.spawn_kwargs()
        self.assertEqual(kwargs["creationflags"] & console.CREATE_NO_WINDOW, console.CREATE_NO_WINDOW)
        self.assertEqual(kwargs["startupinfo"].wShowWindow, console.SW_HIDE)


if __name__ == "__main__":
    unittest.main()
