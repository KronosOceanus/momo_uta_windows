"""Windows named-mutex semantics."""
import sys
import unittest
import uuid

from momo_uta_app.platform_win.instance import acquire


@unittest.skipUnless(sys.platform == "win32", "Win32 named mutex")
class TestWindowsInstanceMutex(unittest.TestCase):
    def test_second_handle_is_rejected_until_owner_closes(self):
        name = rf"Local\momo-uta-test-{uuid.uuid4()}"
        first = acquire(name)
        self.assertIsNotNone(first)
        try:
            self.assertIsNone(acquire(name))
        finally:
            first.close()
        second = acquire(name)
        self.assertIsNotNone(second)
        second.close()
