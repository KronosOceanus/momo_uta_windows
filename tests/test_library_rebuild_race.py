"""Controlled interleavings between a full scan and per-path library updates."""
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from momo_player.core import library as LIB
from momo_player.core.lyrics import automatic


class TestRebuildRace(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.music = self.root / "music"
        self.music.mkdir()
        self.enterContext(patch.multiple(LIB, CACHE={}, BY_UID={}, LAST_MISSING=[],
                                         IMPORTS=self.root / "imports.json"))
        self.enterContext(patch.object(LIB, "music_dirs", return_value=[self.music]))
        self.enterContext(patch.multiple(LIB.LI, INDEX=self.root / "library.json",
                                         _data=None, _dirty=False))
        self.enterContext(patch.multiple(LIB.FP, INDEX=self.root / "fingerprints.json",
                                         _CACHE=None, _DIRTY=False))
        self.enterContext(patch.multiple(LIB.PL, FILE=self.root / "playlists.json",
                                         LOCK=self.root / "playlists.lock"))
        self.enterContext(patch.object(LIB.LRC, "store_index", return_value={}))
        self.enterContext(patch.object(automatic, "get_lrc", return_value=None))
        self.enterContext(patch.object(LIB.diag, "log"))

    def audio(self, folder, name, content):
        path = folder / (name + ".wav")
        path.write_bytes(content)
        return path

    def rebuild_with_interleave(self, change):
        scanned = threading.Event()
        resume = threading.Event()

        def gate():
            scanned.set()
            if not resume.wait(10):
                raise AssertionError("interleaved update did not finish before commit")

        with ThreadPoolExecutor(max_workers=1) as pool:
            rebuild = pool.submit(LIB.rebuild_library, begin_commit=gate)
            try:
                self.assertTrue(scanned.wait(5), "rebuild did not reach commit")
                change()
            finally:
                resume.set()
            return rebuild.result(timeout=5)

    def assert_index_uid(self, path, uid):
        records = json.loads(LIB.LI.INDEX.read_bytes())["records"]
        fingerprints = json.loads(LIB.FP.INDEX.read_bytes())
        path_key = os.path.normcase(str(path)) if os.name == "nt" else str(path)
        self.assertEqual(records[path_key]["uid"], uid)
        self.assertEqual(records[path_key]["file"], str(path))
        self.assertEqual(fingerprints[str(path)]["fp"], uid)

    def test_import_after_traversal_survives_prune_and_publication(self):
        base = self.audio(self.music, "scanned", b"scanned audio")
        imported = self.audio(self.root, "late", b"late import")
        obsolete = self.audio(self.root, "obsolete", b"obsolete audio")
        stale, = LIB.add_paths([obsolete])
        imported_uid = None

        def import_into_playlist():
            nonlocal imported_uid
            LIB.save_import(str(imported), imported.stem, "")
            item, = LIB.add_paths([imported])
            imported_uid = item["uid"]
            self.assertEqual(LIB.resolve(imported_uid), item)
            self.assertEqual(LIB.PL.add(LIB.PL.DEFAULT_ID, [imported_uid]), 1)

        result = self.rebuild_with_interleave(import_into_playlist)

        self.assertEqual(result, {"ok": True, "library": 2, "missing": 0, "recovered": 0})
        self.assertEqual([item["file"] for _, item in LIB.snapshot()], [str(base), str(imported)])
        self.assertEqual(LIB.resolve(imported_uid)["file"], str(imported))
        self.assertIsNone(LIB.resolve(stale["uid"]))
        self.assertEqual(LIB.LAST_MISSING, [])
        self.assertEqual(LIB.LI.meta()["last_missing"], [])
        self.assert_index_uid(imported, imported_uid)
        self.assertNotIn(stale["uid"], LIB.LI.paths_by_uid())
        self.assertEqual(LIB.FP.paths_for_uids([stale["uid"]]), {})
        playlists = LIB.PL.build([item for _, item in LIB.snapshot()])
        self.assertEqual([item["uid"] for item in playlists[0]["items"]], [imported_uid])
        self.assertEqual(playlists[0]["missing"], 0)

    def test_registering_already_cached_path_during_rebuild_keeps_it(self):
        audio = self.audio(self.root, "already cached", b"previously cached audio")
        item, = LIB.add_paths([audio])

        def register_existing():
            LIB.save_import(str(audio), audio.stem, "")
            self.assertEqual(LIB.add_paths([audio]), [])

        result = self.rebuild_with_interleave(register_existing)

        self.assertEqual(result["library"], 1)
        self.assertEqual(LIB.resolve(item["uid"]), item)
        self.assert_index_uid(audio, item["uid"])

    def test_match_status_update_survives_scan_publication(self):
        audio = self.audio(self.music, "existing", b"audio")
        item, = LIB.add_paths([audio])
        uid = item["uid"]
        self.rebuild_with_interleave(lambda: LIB.set_match_status(uid, "no_match"))
        self.assertEqual(LIB.resolve(uid)["match_status"], "no_match")
        self.assertNotIn("match_status", item)

    def test_refresh_after_traversal_keeps_new_uid_and_removal(self):
        replaced = self.audio(self.music, "replaced", b"old audio")
        removed = self.audio(self.music, "removed", b"removed audio")
        old, gone = LIB.add_paths([replaced, removed])
        LIB.PL.add(LIB.PL.DEFAULT_ID, [old["uid"], gone["uid"]])
        refreshed_uid = None

        def refresh_paths():
            nonlocal refreshed_uid
            replaced.write_bytes(b"new audio with a different fingerprint")
            LIB.refresh(old["uid"], force_fp=True, flush=False)
            refreshed_uid = LIB.snapshot()[0][1]["uid"]
            self.assertNotEqual(refreshed_uid, old["uid"])
            removed.unlink()
            LIB.refresh(gone["uid"], flush=False)

        result = self.rebuild_with_interleave(refresh_paths)

        self.assertEqual(result, {"ok": True, "library": 1, "missing": 2, "recovered": 0})
        self.assertEqual(LIB.LAST_MISSING, sorted([old["uid"], gone["uid"]]))
        self.assertEqual(LIB.LI.meta()["last_missing"], LIB.LAST_MISSING)
        self.assertIsNone(LIB.resolve(old["uid"]))
        self.assertIsNone(LIB.resolve(gone["uid"]))
        self.assertEqual(LIB.resolve(refreshed_uid)["file"], str(replaced))
        self.assert_index_uid(replaced, refreshed_uid)
        self.assertNotIn(str(removed), json.loads(LIB.LI.INDEX.read_bytes())["records"])
        self.assertNotIn(str(removed), json.loads(LIB.FP.INDEX.read_bytes()))
