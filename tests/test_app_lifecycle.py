"""W-24 lifecycle ordering and idempotent teardown contracts."""
from contextlib import ExitStack
import types
import unittest
from unittest.mock import Mock, patch

from momo_uta_app import lifecycle


class TestLifecycle(unittest.TestCase):
    def test_run_app_preserves_lock_motw_clr_before_server_prefetch_and_window(self):
        events = []
        lock = Mock()
        server = Mock()
        server.server_address = ("127.0.0.1", 8123)

        class Event:
            def __iadd__(self, _callback):
                return self

        window = types.SimpleNamespace(events=types.SimpleNamespace(shown=Event()))

        class Tray:
            def __init__(self, *_args, **_kwargs):
                events.append("tray")
            def start(self):
                return False
            def stop(self):
                pass

        def fake_thread(*_args, **_kwargs):
            return Mock(start=lambda: events.append("thread"))

        webview = types.SimpleNamespace(start=lambda **_kwargs: events.append("webview"))
        from momo_uta_app.platform_win import tray as tray_module
        with ExitStack() as stack:
            stack.enter_context(patch.object(lifecycle, "_acquire_instance_lock",
                                             side_effect=lambda: events.append("lock") or lock))
            stack.enter_context(patch.object(lifecycle.sys, "platform", "win32"))
            stack.enter_context(patch.object(lifecycle.sys, "frozen", True, create=True))
            stack.enter_context(patch.object(lifecycle, "_strip_zone_identifiers",
                                             side_effect=lambda _path: events.append("motw")))
            stack.enter_context(patch.object(lifecycle.logsetup, "setup",
                                             side_effect=lambda: events.append("logging")))
            stack.enter_context(patch.object(lifecycle, "_set_windows_app_id",
                                             side_effect=lambda: events.append("appid") or True))
            stack.enter_context(patch.object(lifecycle.TOOLS, "missing_tools",
                                             side_effect=lambda: events.append("backend") or []))
            stack.enter_context(patch.object(lifecycle, "bootstrap",
                                             side_effect=lambda: events.append("bootstrap")))
            stack.enter_context(patch.object(lifecycle.LIB, "load_cache_for_playlists",
                                             side_effect=lambda: events.append("library")))
            stack.enter_context(patch.object(lifecycle.LIB, "snapshot", return_value=[]))
            stack.enter_context(patch.object(lifecycle.VOC, "cleanup",
                                             side_effect=lambda **_kw: events.append("vocals")))
            stack.enter_context(patch.object(lifecycle.CACHE_CLEAN, "cleanup_startup",
                                             side_effect=lambda: events.append("cache")))
            stack.enter_context(patch.object(lifecycle, "make_server", side_effect=lambda *_a: events.append("make-server") or server))
            stack.enter_context(patch.object(lifecycle.threading, "Thread", side_effect=fake_thread))
            stack.enter_context(patch.object(lifecycle.VOC, "start_model_prefetch",
                                             side_effect=lambda: events.append("prefetch")))
            stack.enter_context(patch.object(lifecycle, "_check_windows_clr",
                                             side_effect=lambda: events.append("clr")))
            stack.enter_context(patch.object(lifecycle, "create_main_window",
                                             side_effect=lambda *_a, **_kw: events.append("window") or window))
            stack.enter_context(patch.object(lifecycle, "QuitCoordinator", return_value=Mock()))
            stack.enter_context(patch.object(lifecycle, "bind_close"))
            stack.enter_context(patch.object(lifecycle, "install_hotkeys", return_value=lambda *_a: None))
            stack.enter_context(patch.object(lifecycle, "stop_runtime",
                                             side_effect=lambda _resources: events.append("stop")))
            stack.enter_context(patch.object(tray_module, "Tray", Tray))
            stack.enter_context(patch.dict("sys.modules", {"webview": webview}))
            lifecycle.run_app()

        for before, after in (("lock", "motw"), ("motw", "logging"),
                              ("logging", "backend"), ("backend", "clr"),
                              ("clr", "make-server"), ("make-server", "thread"),
                              ("thread", "prefetch"), ("prefetch", "window"),
                              ("window", "webview")):
            self.assertLess(events.index(before), events.index(after), (before, after, events))

    def test_stop_runtime_continues_cleanup_after_job_shutdown_error(self):
        lock = Mock()
        server = Mock()
        tray = Mock()
        hotkeys = Mock()
        resources = lifecycle.RuntimeResources(
            lock=lock, server=server, server_started=True, indexes_ready=True,
            tray=tray, hotkeys=hotkeys)
        with patch.object(lifecycle.JOBS, "shutdown", side_effect=RuntimeError("bad")), \
             patch.object(lifecycle.LIB, "flush_indexes") as flush:
            lifecycle.stop_runtime(resources)
            lifecycle.stop_runtime(resources)
        tray.stop.assert_called_once()
        hotkeys.uninstall.assert_called_once()
        server.shutdown.assert_called_once()
        server.server_close.assert_called_once()
        flush.assert_called_once()
        lock.close.assert_called_once()

    def test_start_runtime_preserves_motw_logging_services_clr_before_server_prefetch(self):
        events = []
        server = Mock()
        server.server_address = ("127.0.0.1", 8123)
        fake_thread = Mock()
        fake_thread.start.side_effect = lambda: events.append("server")
        resources = lifecycle.RuntimeResources()
        with patch.object(lifecycle.sys, "platform", "win32"), \
             patch.object(lifecycle.sys, "frozen", True, create=True), \
             patch.object(lifecycle, "_strip_zone_identifiers", side_effect=lambda _p: events.append("motw")), \
             patch.object(lifecycle.logsetup, "setup", side_effect=lambda: events.append("logging") or None), \
             patch.object(lifecycle, "_set_windows_app_id", side_effect=lambda: events.append("appid") or True), \
             patch.object(lifecycle.TOOLS, "missing_tools", side_effect=lambda: events.append("backend") or []), \
             patch.object(lifecycle, "bootstrap", side_effect=lambda: events.append("bootstrap")), \
             patch.object(lifecycle.LIB, "load_cache_for_playlists", side_effect=lambda: events.append("library")), \
             patch.object(lifecycle.LIB, "snapshot", return_value=[]), \
             patch.object(lifecycle.VOC, "cleanup", side_effect=lambda **_kw: events.append("vocals-cleanup")), \
             patch.object(lifecycle.CACHE_CLEAN, "cleanup_startup", side_effect=lambda: events.append("cache-cleanup")), \
             patch.object(lifecycle, "make_server", side_effect=lambda *_a: events.append("make-server") or server), \
             patch.object(lifecycle.threading, "Thread", return_value=fake_thread), \
             patch.object(lifecycle.VOC, "start_model_prefetch", side_effect=lambda: events.append("prefetch")), \
             patch.object(lifecycle, "_check_windows_clr", side_effect=lambda: events.append("clr")):
            port = lifecycle.start_runtime(resources)
        self.assertEqual(port, 8123)
        self.assertEqual(resources.port, 8123)
        self.assertTrue(resources.server_started)
        self.assertLess(events.index("motw"), events.index("logging"))
        self.assertLess(events.index("logging"), events.index("backend"))
        self.assertLess(events.index("clr"), events.index("make-server"))
        self.assertLess(events.index("clr"), events.index("server"))
        self.assertLess(events.index("clr"), events.index("prefetch"))

    def test_clr_failure_does_not_start_server_or_model_prefetch(self):
        server = Mock()
        prefetch = Mock()
        with patch.object(lifecycle.sys, "platform", "win32"), \
             patch.object(lifecycle.sys, "frozen", False, create=True), \
             patch.object(lifecycle.logsetup, "setup", return_value=None), \
             patch.object(lifecycle, "_set_windows_app_id", return_value=True), \
             patch.object(lifecycle.TOOLS, "missing_tools", return_value=[]), \
             patch.object(lifecycle, "bootstrap"), \
             patch.object(lifecycle.LIB, "load_cache_for_playlists"), \
             patch.object(lifecycle.LIB, "snapshot", return_value=[]), \
             patch.object(lifecycle.VOC, "cleanup"), \
             patch.object(lifecycle.CACHE_CLEAN, "cleanup_startup"), \
             patch.object(lifecycle, "_check_windows_clr", side_effect=RuntimeError("CLR unavailable")), \
             patch.object(lifecycle, "make_server", return_value=server) as make_server, \
             patch.object(lifecycle.VOC, "start_model_prefetch", prefetch):
            with self.assertRaisesRegex(RuntimeError, "CLR unavailable"):
                lifecycle.start_runtime(lifecycle.RuntimeResources())
        make_server.assert_not_called()
        prefetch.assert_not_called()

    def test_failed_thread_start_does_not_claim_running_server(self):
        resources = lifecycle.RuntimeResources(server=Mock(), server_started=False)
        resources.server.server_address = ("127.0.0.1", 8123)
        resources.server.serve_forever = Mock()
        def failed_thread(*_args, **_kwargs):
            thread = Mock()
            thread.start.side_effect = RuntimeError("start failed")
            return thread
        with patch.object(lifecycle, "make_server", return_value=resources.server), \
             patch.object(lifecycle.threading, "Thread", side_effect=failed_thread):
            # Exercise the point after helper construction with pre-arranged dependencies omitted.
            with patch.object(lifecycle.sys, "platform", "linux"), \
                 patch.object(lifecycle.logsetup, "setup", return_value=None), \
                 patch.object(lifecycle.TOOLS, "missing_tools", return_value=[]), \
                 patch.object(lifecycle, "bootstrap"), \
                 patch.object(lifecycle.LIB, "load_cache_for_playlists"), \
                 patch.object(lifecycle.LIB, "snapshot", return_value=[]), \
                 patch.object(lifecycle.VOC, "cleanup"), \
                 patch.object(lifecycle.CACHE_CLEAN, "cleanup_startup"), \
                 patch.object(lifecycle, "_check_windows_clr"):
                with self.assertRaisesRegex(RuntimeError, "start failed"):
                    lifecycle.start_runtime(resources)
        self.assertFalse(resources.server_started)
    def test_run_app_startup_failure_releases_lock_without_flushing(self):
        lock = Mock()
        with patch.object(lifecycle, "_acquire_instance_lock", return_value=lock), \
             patch.object(lifecycle, "start_runtime", side_effect=RuntimeError("startup failed")), \
             patch.object(lifecycle.JOBS, "shutdown", return_value=[]), \
             patch.object(lifecycle.LIB, "flush_indexes") as flush:
            with self.assertRaisesRegex(RuntimeError, "startup failed"):
                lifecycle.run_app()
        lock.close.assert_called_once()
        flush.assert_not_called()

    def test_run_app_failure_after_server_start_cleans_server_and_lock(self):
        lock = Mock()
        server = Mock()

        def fail_after_server(resources):
            resources.server = server
            resources.server_started = True
            resources.indexes_ready = True
            raise RuntimeError("CLR failed")

        with patch.object(lifecycle, "_acquire_instance_lock", return_value=lock), \
             patch.object(lifecycle, "start_runtime", side_effect=fail_after_server), \
             patch.object(lifecycle.JOBS, "shutdown", return_value=[]), \
             patch.object(lifecycle.LIB, "flush_indexes") as flush:
            with self.assertRaisesRegex(RuntimeError, "CLR failed"):
                lifecycle.run_app()
        server.shutdown.assert_called_once()
        server.server_close.assert_called_once()
        flush.assert_called_once()
        lock.close.assert_called_once()

    def test_run_app_window_creation_failure_cleans_started_runtime(self):
        lock = Mock()
        server = Mock()

        def started(resources):
            resources.server = server
            resources.server_started = True
            resources.indexes_ready = True
            return 8123

        with patch.dict("sys.modules", {"webview": Mock()}), \
             patch.object(lifecycle, "_acquire_instance_lock", return_value=lock), \
             patch.object(lifecycle, "start_runtime", side_effect=started), \
             patch.object(lifecycle, "create_main_window", side_effect=RuntimeError("window failed")), \
             patch.object(lifecycle.JOBS, "shutdown", return_value=[]), \
             patch.object(lifecycle.LIB, "flush_indexes") as flush:
            with self.assertRaisesRegex(RuntimeError, "window failed"):
                lifecycle.run_app()
        server.shutdown.assert_called_once()
        server.server_close.assert_called_once()
        flush.assert_called_once()
        lock.close.assert_called_once()

    def test_stop_with_unstarted_server_closes_without_shutdown_or_flush(self):
        server = Mock()
        resources = lifecycle.RuntimeResources(server=server, server_started=False)
        with patch.object(lifecycle.JOBS, "shutdown", return_value=[]), \
             patch.object(lifecycle.LIB, "flush_indexes") as flush:
            lifecycle.stop_runtime(resources)
        server.shutdown.assert_not_called()
        server.server_close.assert_called_once()
        flush.assert_not_called()


if __name__ == "__main__":
    unittest.main()
