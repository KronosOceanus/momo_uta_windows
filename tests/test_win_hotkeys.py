"""Windows RegisterHotKey lifecycle behavior."""
import sys
import unittest

from momo_uta_app.platform_win import hotkeys


@unittest.skipUnless(sys.platform == "win32", "RegisterHotKey is Win32-only")
class TestWindowsHotkeys(unittest.TestCase):
    def tearDown(self):
        hotkeys.uninstall()

    def test_bindings_disable_held_key_repeat(self):
        self.assertEqual(set(hotkeys.BINDINGS), {"prev", "next", "toggle"})
        for _key, modifiers in hotkeys.BINDINGS.values():
            self.assertTrue(modifiers & hotkeys.MOD_NOREPEAT)

    def test_partial_conflicts_are_reported_and_reinstalled_cleanly(self):
        first = hotkeys.install(lambda _name: None)
        self.assertEqual(set(first), {"registered", "failed", "installed"})
        self.assertTrue(set(first["registered"]).issubset(hotkeys.BINDINGS))
        self.assertTrue(set(first["failed"]).issubset(hotkeys.BINDINGS))
        self.assertFalse(set(first["registered"]) & set(first["failed"]))
        hotkeys.uninstall()
        second = hotkeys.install(lambda _name: None)
        self.assertEqual(set(second), {"registered", "failed", "installed"})
        self.assertTrue(set(second["registered"]).issubset(hotkeys.BINDINGS))
