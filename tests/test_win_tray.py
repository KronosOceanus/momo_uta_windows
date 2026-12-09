"""Windows notification-area callback queue behavior."""
import importlib.util
import sys
import threading
import unittest
from unittest.mock import Mock, patch

from momo_uta_app.platform_win.tray import Tray


class TestTrayCallbacks(unittest.TestCase):
    def test_menu_callbacks_are_marshaled_to_supplied_functions(self):
        calls = {name: Mock() for name in
                 ("show", "toggle", "previous", "next_track", "update", "about",
                  "quit_app")}

        class MenuItem:
            def __init__(self, label, action, **kwargs):
                self.label, self.action = label, action

        class Menu:
            SEPARATOR = object()

            def __init__(self, *items):
                self.items = items

        class Icon:
            def __init__(self, *args):
                self.menu = args[-1]

        fake = type("Pystray", (), {"Icon": Icon, "Menu": Menu, "MenuItem": MenuItem})
        fake_image = Mock(convert=Mock(return_value="image"))
        pillow = type("PIL", (), {"Image": type("Image", (), {"open": Mock(return_value=fake_image)})})
        with patch.dict("sys.modules", {"pystray": fake, "PIL": pillow,
                                         "PIL.Image": pillow.Image}):
            tray = Tray("unused", **calls)
        for item in tray._icon.menu.items:
            if not isinstance(item, MenuItem):
                continue
            item.action(tray._icon, None)
        for callback in calls.values():
            callback.assert_called_once_with()


class TestTrayLifecycle(unittest.TestCase):
    def test_start_waits_for_visible_setup_and_stop_clears_readiness(self):
        class MenuItem:
            def __init__(self, *args, **kwargs):
                pass

        class Menu:
            SEPARATOR = object()

            def __init__(self, *args):
                pass

        class Icon:
            def __init__(self, *args):
                self.stop_event = threading.Event()

            def run(self, setup=None):
                setup(self)
                self.stop_event.wait(2)

            def stop(self):
                self.stop_event.set()

        fake = type("Pystray", (), {"Icon": Icon, "Menu": Menu, "MenuItem": MenuItem})
        fake_image = Mock(convert=Mock(return_value="image"))
        pillow = type("PIL", (), {"Image": type("Image", (), {"open": Mock(return_value=fake_image)})})
        noop = lambda: None
        with patch.dict("sys.modules", {"pystray": fake, "PIL": pillow,
                                         "PIL.Image": pillow.Image}):
            tray = Tray("unused", show=noop, toggle=noop, previous=noop,
                        next_track=noop, update=noop, about=noop, quit_app=noop)
        self.assertTrue(tray.start())
        tray.stop()
        self.assertTrue(tray.stopped.is_set())


@unittest.skipUnless(sys.platform == "win32" and importlib.util.find_spec("pystray")
                     and importlib.util.find_spec("PIL"), "requires Windows tray extra")
class TestWindowsTraySmoke(unittest.TestCase):
    def test_pystray_and_pillow_are_available_for_windows_extra(self):
        import pystray
        from PIL import Image
        self.assertTrue(pystray)
        self.assertTrue(Image)
