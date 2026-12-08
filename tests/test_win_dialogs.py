"""Windows native file/folder dialog adapter tests."""
import unittest
from unittest.mock import Mock, patch

from momo_uta_app.platform_win import dialogs


class TestWindowsDialogs(unittest.TestCase):
    def test_file_and_folder_picklists_return_string_lists(self):
        window = Mock()
        with patch.object(dialogs, "FileDialog") as kinds:
            window.create_file_dialog.side_effect = [["C:/a.wav", "C:/b.lrc"], ["C:/music"]]
            self.assertEqual(dialogs.pick_files(window), ["C:/a.wav", "C:/b.lrc"])
            self.assertEqual(dialogs.pick_folder(window), ["C:/music"])
            self.assertEqual(window.create_file_dialog.call_args_list[0].args[0], kinds.OPEN)
            self.assertEqual(window.create_file_dialog.call_args_list[1].args[0], kinds.FOLDER)

    def test_cancel_returns_empty_lists(self):
        window = Mock()
        window.create_file_dialog.return_value = None
        with patch.object(dialogs, "FileDialog"):
            self.assertEqual(dialogs.pick_files(window), [])
            self.assertEqual(dialogs.pick_folder(window), [])
