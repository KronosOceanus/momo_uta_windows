"""W-24 quit handshake state-machine tests."""
import time
import unittest
from unittest.mock import Mock

from momo_uta_app.quit import QuitCoordinator, _wait_for_shutdown


class TestQuitCoordinator(unittest.TestCase):
    def test_wait_returns_callback_result_or_timeout(self):
        class Window:
            def evaluate_js(self, _script, callback):
                callback(True)
        self.assertTrue(_wait_for_shutdown(Window(), 1, 0.1))
        self.assertIsNone(_wait_for_shutdown(Mock(), 2, 0.001))

    def test_explicit_quit_handshake_force_and_stale_failure_ignored(self):
        window = Mock()
        show = Mock()
        waits = []
        def wait(_window, attempt):
            waits.append(attempt)
            return False
        quit_coord = QuitCoordinator(window, show_window=show, wait_for_shutdown=wait,
                                     js_call=lambda *_args: "js", log=lambda *_args: None)
        quit_coord.request_quit()
        time.sleep(0.05)
        self.assertEqual(quit_coord.failures, 1)
        quit_coord.quit_failed("stale", waits[0] - 1)
        self.assertEqual(quit_coord.failures, 1)
        time.sleep(0.05)
        quit_coord.request_quit()
        time.sleep(0.05)
        quit_coord.request_quit()
        time.sleep(0.05)
        self.assertTrue(quit_coord.allow_quit)
        window.destroy.assert_called_once()
        self.assertGreaterEqual(show.call_count, 3)

    def test_ordinary_close_hides_and_flushes_with_tray(self):
        window = Mock()
        flushed = []
        quit_coord = QuitCoordinator(window, should_hide=lambda: True,
                                     background_flush=flushed.append,
                                     log=lambda *_args: None)
        self.assertFalse(quit_coord.on_closing())
        window.hide.assert_called_once()
        self.assertEqual(flushed, [window])
        self.assertFalse(quit_coord.closing)


if __name__ == "__main__":
    unittest.main()
