"""Recursive scans stop at nested junction/reparse-directory links."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import importing
from momo_player.core import library as LIB
from momo_player.core import safe_paths as PATHS


class TestSafePaths(unittest.TestCase):
    def test_selected_root_is_scanned_but_nested_reparse_directory_is_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selected-root"
            root.mkdir()
            (root / "root.mp3").touch()
            normal = root / "normal"
            normal.mkdir()
            (normal / "normal.mp3").touch()
            linked = root / "junction"
            linked.mkdir()
            (linked / "should-not-be-found.mp3").touch()

            real_is_link = PATHS.is_reparse_directory

            def is_link(path):
                return path == linked or real_is_link(path)

            with patch.object(PATHS, "is_reparse_directory", side_effect=is_link):
                found = list(PATHS.iter_tree(root))

            self.assertIn(root / "root.mp3", found)
            self.assertIn(normal / "normal.mp3", found)
            self.assertIn(linked, found)
            self.assertNotIn(linked / "should-not-be-found.mp3", found)

    def test_import_directory_scan_uses_same_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            visible = root / "visible.mp3"
            visible.touch()
            linked = root / "junction"
            linked.mkdir()
            hidden = linked / "hidden.mp3"
            hidden.touch()

            real_is_link = PATHS.is_reparse_directory

            def is_link(path):
                return path == linked or real_is_link(path)

            with patch.object(PATHS, "is_reparse_directory", side_effect=is_link):
                inputs = importing._collect_inputs([str(root)], with_lrc=False)

            self.assertEqual(inputs.incoming_audio, [visible])
            self.assertNotIn(hidden, inputs.incoming_audio)

    def test_library_scan_uses_same_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            visible = root / "visible.mp3"
            visible.touch()
            linked = root / "junction"
            linked.mkdir()
            hidden = linked / "hidden.mp3"
            hidden.touch()

            real_is_link = PATHS.is_reparse_directory

            def is_link(path):
                return path == linked or real_is_link(path)

            def fake_entry(path, group, stored, *, pending_fingerprints=None,
                           pending_entries=None):
                entry = {"file": str(path)}
                if pending_entries is not None:
                    pending_entries.setdefault(str(path), entry)
                return entry

            with patch.object(PATHS, "is_reparse_directory", side_effect=is_link), \
                 patch.object(LIB, "_entry", side_effect=fake_entry), \
                 patch.object(LIB.LRC, "store_index", return_value={}), \
                 patch.object(LIB, "load_imports", return_value=[]), \
                 patch.object(LIB.LI, "flush", return_value=True), \
                 patch.object(LIB.FP, "flush", return_value=True):
                rows = LIB.scan_library(root)

            self.assertEqual([row["file"] for row in rows], [str(visible)])
            self.assertNotIn(str(hidden), {row["file"] for row in rows})


if __name__ == "__main__":
    unittest.main()
