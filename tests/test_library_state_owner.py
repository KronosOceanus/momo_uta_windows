import unittest

from momo_player.core import library as LIB


class TestLibraryStateOwner(unittest.TestCase):
    def setUp(self):
        LIB.reset_library_state()

    def tearDown(self):
        LIB.reset_library_state()

    def test_cache_only_builds_uid_index_with_last_duplicate(self):
        first = {"uid": "u", "file": "a"}
        second = {"uid": "u", "file": "b"}
        LIB.reset_library_state(cache={"0": first, "1": second})
        self.assertEqual(LIB.resolve("u")["file"], "b")

    def test_explicit_index_requires_identity_and_complete_uids(self):
        item = {"uid": "u"}
        LIB.reset_library_state(cache={"0": item}, by_uid={"u": item})
        with self.assertRaises(ValueError):
            LIB.reset_library_state(cache={"0": item}, by_uid={"u": {"uid": "u"}})
        with self.assertRaises(ValueError):
            LIB.reset_library_state(by_uid={"u": item})

    def test_missing_only_preserves_cache_and_returns_copy(self):
        item = {"uid": "u"}
        LIB.reset_library_state(cache={"0": item}, last_missing=["old"])
        LIB.reset_library_state(last_missing=["new"])
        self.assertEqual(LIB.snapshot(), [("0", item)])
        missing = LIB.missing_snapshot()
        missing.append("local")
        self.assertEqual(LIB.missing_snapshot(), ["new"])

    def test_owner_containers_and_locks_are_stable(self):
        cache, by_uid = LIB.CACHE, LIB.BY_UID
        lock, scan_lock = LIB._STATE.lock, LIB._STATE.scan_lock
        LIB.reset_library_state(cache={"0": {"uid": "u"}})
        self.assertIs(cache, LIB.CACHE)
        self.assertIs(by_uid, LIB.BY_UID)
        self.assertIs(lock, LIB._STATE.lock)
        self.assertIs(scan_lock, LIB._STATE.scan_lock)


if __name__ == "__main__":
    unittest.main()
