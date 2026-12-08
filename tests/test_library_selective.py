"""启动按需加载：只取歌单成员 + imports，索引缺失才全量兜底。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import fingerprint as FP
from momo_player.core import library as LIB
from momo_player.core import lrc_files as LRF
from momo_player.core.library import CACHE


class TestSelectiveLibrary(unittest.TestCase):
    def setUp(self):
        self.old = dict(CACHE)
        self.old_missing = list(LIB.LAST_MISSING)
        CACHE.clear()
        LIB.LAST_MISSING = []
        self.old_lyrics = LRF.LYRICS
        self._lyr_tmp = tempfile.TemporaryDirectory()
        LRF.LYRICS = Path(self._lyr_tmp.name) / "lyrics"

    def tearDown(self):
        CACHE.clear()
        CACHE.update(self.old)
        LIB.LAST_MISSING = self.old_missing
        LRF.LYRICS = self.old_lyrics
        self._lyr_tmp.cleanup()

    def test_only_playlist_uids_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "X - A.mp3"; a.touch()
            b = root / "X - B.mp3"; b.touch()
            with patch.object(LIB, "load_imports", return_value=[]), \
                 patch.object(FP, "paths_for_uids", return_value={"u1": [str(a)]}), \
                 patch.object(FP, "fingerprint", side_effect=lambda p: "u1" if str(p) == str(a) else "u2"), \
                 patch.object(LIB, "scan_library", side_effect=AssertionError("不该全量扫描")):
                # all_uids 通过临时 playlists 文件提供
                from momo_player.core import playlists as PL
                old = PL.FILE
                PL.set_file(root / "playlists.json")
                try:
                    PL.add("default", ["u1"])
                    lib = LIB.load_for_playlists()
                finally:
                    PL.set_file(old)
            self.assertEqual([x["file"] for x in lib], [str(a)])

    def test_index_record_avoids_fingerprint(self):
        from momo_player.core import library_index as LI
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "X - A.mp3"; a.touch()
            with patch.object(LI, "INDEX", root / "idx.json"), \
                 patch.object(LI, "_data", {}), patch.object(LI, "_dirty", False), \
                 patch.object(FP, "fingerprint", side_effect=AssertionError("不该重算指纹")), \
                 patch.object(LIB, "_has_lyric", return_value=False):
                LI.put({"file": str(a), "uid": "u-index", "key": "k",
                        "title": "A", "artist": "X", "stem": a.stem, "group": "g"})
                e = LIB._entry(a, "g")
            self.assertEqual(e["uid"], "u-index")
            self.assertEqual(e["title"], "A")

    def test_no_playlists_does_not_scan(self):
        with patch.object(FP, "paths_for_uids", return_value={}), \
             patch.object(LIB, "load_imports", return_value=[]), \
             patch.object(LIB, "scan_library", side_effect=AssertionError("不该全量扫描")):
            from momo_player.core import playlists as PL
            with tempfile.TemporaryDirectory() as tmp:
                old = PL.FILE
                PL.set_file(Path(tmp) / "playlists.json")
                try:
                    self.assertEqual(LIB.load_for_playlists(), [])
                finally:
                    PL.set_file(old)

    def test_unreferenced_imports_are_not_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "X - A.mp3"; a.touch()
            b = root / "X - B.mp3"; b.touch()
            with patch.object(LIB, "load_imports", return_value=[{"audio": str(b)}]), \
                 patch.object(FP, "paths_for_uids", return_value={"u1": [str(a)]}), \
                 patch.object(FP, "fingerprint", side_effect=lambda p: "u1" if str(p) == str(a) else "u2"), \
                 patch.object(LIB, "scan_library", side_effect=AssertionError("不该全量扫描")):
                from momo_player.core import playlists as PL
                old = PL.FILE
                PL.set_file(root / "playlists.json")
                try:
                    PL.add("default", ["u1"])
                    lib = LIB.load_for_playlists()
                finally:
                    PL.set_file(old)
            self.assertEqual([x["file"] for x in lib], [str(a)])

    def test_import_referenced_by_playlist_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            b = root / "X - B.mp3"; b.touch()
            with patch.object(LIB, "load_imports", return_value=[{"audio": str(b)}]), \
                 patch.object(FP, "paths_for_uids", return_value={}), \
                 patch.object(FP, "fingerprint", return_value="u2"), \
                 patch.object(LIB, "scan_library", side_effect=AssertionError("不该全量扫描")):
                from momo_player.core import playlists as PL
                old = PL.FILE
                PL.set_file(root / "playlists.json")
                try:
                    PL.add("default", ["u2"])
                    lib = LIB.load_for_playlists()
                finally:
                    PL.set_file(old)
            self.assertEqual([x["file"] for x in lib], [str(b)])

    def test_unresolved_uid_is_marked_without_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "X - A.mp3"; a.touch()
            with patch.object(LIB, "load_imports", return_value=[]), \
                 patch.object(FP, "paths_for_uids", return_value={}), \
                 patch.object(LIB, "scan_library", side_effect=AssertionError("不该全量扫描")) as scan:
                from momo_player.core import playlists as PL
                old = PL.FILE
                PL.set_file(root / "playlists.json")
                try:
                    PL.add("default", ["u1"])
                    lib = LIB.load_for_playlists()
                finally:
                    PL.set_file(old)
            scan.assert_not_called()
            self.assertEqual(lib, [])
            self.assertEqual(LIB.LAST_MISSING, ["u1"])

    def test_rebuild_library_recovers_missing(self):
        old_missing = list(LIB.LAST_MISSING)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "X - A.mp3"; a.touch()
            entry = {"uid": "u1", "file": str(a), "title": "A", "artist": "X",
                     "stem": a.stem, "key": "k", "group": "g", "has_lyric": False}
            LIB.LAST_MISSING = ["u1"]
            try:
                with patch.object(LIB, "music_dirs", return_value=[root]), \
                     patch.object(LIB, "load_imports", return_value=[]), \
                     patch.object(LIB, "_entry", return_value=entry), \
                     patch.object(LIB.PL, "all_uids", return_value=["u1"]), \
                     patch.object(LIB, "FP"), patch.object(LIB, "LI") as li:
                    r = LIB.rebuild_library()
                self.assertEqual(r["recovered"], 1)
                self.assertEqual(r["missing"], 0)
                li.set_meta.assert_called_once()
            finally:
                LIB.LAST_MISSING = old_missing

    def test_auto_rebuild_only_for_changed_or_unseen_missing(self):
        old_missing = list(LIB.LAST_MISSING)
        try:
            LIB.LAST_MISSING = ["u1"]
            with patch.object(LIB, "roots_available", return_value=True), \
                 patch.object(LIB.LI, "meta", return_value={}):
                self.assertTrue(LIB.should_auto_rebuild())
            with patch.object(LIB, "roots_available", return_value=True), \
                 patch.object(LIB.LI, "meta", return_value={"last_missing": ["u1"]}):
                self.assertFalse(LIB.should_auto_rebuild())
            with patch.object(LIB, "roots_available", return_value=True), \
                 patch.object(LIB.LI, "meta", return_value={"last_missing": ["u2"]}):
                self.assertTrue(LIB.should_auto_rebuild())
        finally:
            LIB.LAST_MISSING = old_missing


if __name__ == "__main__":
    unittest.main()


class TestStaleIndexUid(unittest.TestCase):
    def test_index_path_with_changed_uid_is_missing(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from momo_player.core import library as LIB
        from momo_player.core import playlists as PL
        from momo_player.core import fingerprint as FP
        from momo_player.core.library import CACHE

        old = dict(CACHE)
        old_missing = list(LIB.LAST_MISSING)
        CACHE.clear(); LIB.LAST_MISSING = []
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                a = root / "X - A.mp3"; a.touch()
                old_file = PL.FILE
                PL.set_file(root / "playlists.json")
                try:
                    PL.add("default", ["u-old"])
                    with patch.object(LIB, "load_imports", return_value=[]), \
                         patch.object(FP, "paths_for_uids", return_value={"u-old": [str(a)]}), \
                         patch.object(LIB, "_entry", return_value={"uid": "u-new", "file": str(a)}):
                        lib = LIB.load_for_playlists()
                finally:
                    PL.set_file(old_file)
                self.assertEqual(lib, [])
                self.assertEqual(LIB.LAST_MISSING, ["u-old"])
        finally:
            CACHE.clear(); CACHE.update(old)
            LIB.LAST_MISSING = old_missing


class TestSecondImportsFill(unittest.TestCase):
    def test_changed_index_uid_can_fall_back_to_imports(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from momo_player.core import library as LIB
        from momo_player.core import playlists as PL
        from momo_player.core import fingerprint as FP
        from momo_player.core import library_index as LI
        from momo_player.core.library import CACHE

        old = dict(CACHE); old_missing = list(LIB.LAST_MISSING)
        CACHE.clear(); LIB.LAST_MISSING = []
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                bad = root / "X - bad.mp3"; good = root / "X - good.mp3"
                bad.write_bytes(b"bad"); good.write_bytes(b"good")
                old_file = PL.FILE
                PL.set_file(root / "playlists.json")
                try:
                    PL.add("default", ["u-old"])
                    def entry(path, group, stored=None, **kw):
                        return {"uid": "u-new" if path == bad else "u-old",
                                "file": str(path), "title": path.stem, "group": group}
                    with patch.object(FP, "paths_for_uids", return_value={"u-old": [str(bad)]}), \
                         patch.object(LI, "paths_by_uid", return_value={}), \
                         patch.object(LIB, "load_imports", return_value=[{"audio": str(good)}]), \
                         patch.object(LIB, "_entry", side_effect=entry):
                        lib = LIB.load_for_playlists()
                finally:
                    PL.set_file(old_file)
                self.assertEqual([e["file"] for e in lib], [str(good)])
                self.assertEqual(LIB.LAST_MISSING, [])
        finally:
            CACHE.clear(); CACHE.update(old)
            LIB.LAST_MISSING = old_missing


class TestEmptyPlaylistsMissing(unittest.TestCase):
    def test_empty_playlists_resets_last_missing(self):
        from unittest.mock import patch
        from momo_player.core import library as LIB
        from momo_player.core import playlists as PL
        old = list(LIB.LAST_MISSING)
        try:
            with patch.object(PL, "all_uids", return_value=[]):
                LIB.LAST_MISSING = ["old"]
                self.assertEqual(LIB.load_for_playlists(), [])
                self.assertEqual(LIB.LAST_MISSING, [])
        finally:
            LIB.LAST_MISSING = old
