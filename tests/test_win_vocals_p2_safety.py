"""P2 safety regressions for vocals on Windows-compatible filesystems."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from momo_player.core import vocals


class TestVocalsP2Safety(unittest.TestCase):
    def test_insufficient_disk_space_has_stable_error_code_before_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.wav"
            source.write_bytes(b"source")
            with patch.object(vocals, "VOCALS", root / "vocals"), \
                 patch.object(vocals, "TMP_ROOT", root / "tmp"), \
                 patch.object(vocals, "installed", return_value=True), \
                 patch.object(vocals.MEDIA, "probe", return_value={"duration": 60}), \
                 patch.object(vocals, "_model_env", return_value={}), \
                 patch.object(vocals.shutil, "disk_usage", return_value=SimpleNamespace(free=0)), \
                 patch.object(vocals.MEDIA, "to_wav") as convert:
                with self.assertRaises(vocals.SeparationMediaError) as caught:
                    vocals._separate("low-space", str(source))
            self.assertEqual(caught.exception.code, "insufficient_space")
            convert.assert_not_called()
            self.assertFalse((root / "vocals" / "low-space" / "meta.json").exists())

    def test_uid_junction_is_rejected_before_cache_read_or_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vocals"
            root.mkdir()
            uid = root / "link"
            uid.mkdir()
            with patch.object(vocals, "VOCALS", root), \
                 patch.object(vocals, "_is_reparse_point", side_effect=lambda p: p == uid):
                with self.assertRaisesRegex(RuntimeError, "junction"):
                    vocals._safe_uid_directory(uid)
                self.assertIsNone(vocals.meta("link"))

    def test_fingerprint_uses_windows_stat_ns_fields_and_detects_changes(self):
        first = SimpleNamespace(st_dev=7, st_ino=11, st_size=100,
                                st_mtime_ns=1_000, st_ctime_ns=2_000)
        second = SimpleNamespace(st_dev=7, st_ino=11, st_size=100,
                                 st_mtime_ns=1_001, st_ctime_ns=2_000)
        with patch.object(vocals.os, "name", "nt"), \
             patch.object(vocals.os, "stat", side_effect=[first, second]):
            original = vocals._input_version("C:/audio.wav")
            with self.assertRaises(vocals.AudioChanged) as caught:
                vocals._require_current_input("C:/audio.wav", original)
        self.assertEqual(caught.exception.code, "input_changed")

    def test_windows_creation_time_change_is_not_input_mutation(self):
        before = SimpleNamespace(st_dev=7, st_ino=11, st_size=100,
                                 st_mtime_ns=1_000, st_ctime_ns=2_000)
        after = SimpleNamespace(st_dev=7, st_ino=11, st_size=100,
                                st_mtime_ns=1_000, st_ctime_ns=9_000)
        with patch.object(vocals.os, "name", "nt"), \
             patch.object(vocals.os, "stat", side_effect=[before, after]):
            original = vocals._input_version("C:/audio.wav")
            vocals._require_current_input("C:/audio.wav", original)


if __name__ == "__main__":
    unittest.main()
