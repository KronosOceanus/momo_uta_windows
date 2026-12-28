"""import_paths 拆分后的行为契约。

覆盖公开签名/DTO 顺序、部分成功与不回滚、版本冲突归类、incoming / pool 的
added / pending / failed / overwritten 差异、重复导入与文件快照、候选不可读、
ambiguous 输出顺序，以及保持现状的 invalid_auto 归类。
"""
import inspect
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import importing as IMP
from momo_player.core import lrc_files as LRF

VALID = "[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n"
OLD_TEXT = "[00:05.00]旧歌词\n[00:10.00]第二句\n[00:15.00]第三句\n"
NEW_TEXT = "[00:05.00]新歌词\n[00:10.00]第二句\n[00:15.00]第三句\n"


def _audio(root: Path, rel: str, data: bytes | None = None) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if data is not None else f"audio:{rel}".encode())
    return path


def _lrc(root: Path, rel: str, text: str = VALID) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class TestImportPartialFailure(unittest.TestCase):
    def test_first_failure_does_not_stop_later_audio_and_keeps_earlier_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audios = [_audio(root, f"{i:02d} - Song.mp3") for i in (1, 2, 3)]
            lrcs = [_lrc(root, f"{i:02d} - Song.lrc") for i in (1, 2, 3)]
            original = LRF.import_text

            def fake_import(audio, text, **kwargs):
                name = Path(audio).name
                if name == "01 - Song.mp3":
                    return {"ok": False, "error": "first write failed"}
                if name == "03 - Song.mp3":
                    return {"ok": False, "error": "third write failed"}
                return original(audio, text, **kwargs)

            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(LRF, "import_text", side_effect=fake_import):
                result = IMP.import_paths(
                    [str(p) for p in audios + lrcs], with_lrc=True)
                second_store = LRF.store_path(audios[1])
                second_exists = second_store.is_file()
                second_text = (second_store.read_text(encoding="utf-8")
                               if second_exists else "")
                first_exists = LRF.store_path(audios[0]).exists()
                third_exists = LRF.store_path(audios[2]).exists()

            self.assertEqual(result["added"], [str(p) for p in audios])
            self.assertEqual(result["pending"],
                             [str(audios[0]), str(audios[2])])
            self.assertEqual([item["audio"] for item in result["failed"]],
                             [str(audios[0]), str(audios[2])])
            self.assertEqual([item["lrc"] for item in result["failed"]],
                             [str(lrcs[0]), str(lrcs[2])])
            self.assertEqual([item["error"] for item in result["failed"]],
                             ["first write failed", "third write failed"])
            self.assertEqual(result["failed_count"], 2)
            self.assertEqual(result["overwritten"], 0)
            self.assertEqual(result["unpaired"], 0)
            self.assertEqual(result["ambiguous"], 0)
            # 第二次写入成功，且首个失败没有导致整体回滚。
            self.assertTrue(second_exists)
            self.assertIn("[00:05.00]君", second_text)
            self.assertFalse(first_exists)
            self.assertFalse(third_exists)


class TestImportVersionConflict(unittest.TestCase):
    def test_stale_versions_fail_incoming_and_pool_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            new_audio = _audio(root, "New - Song.mp3")
            new_lrc = _lrc(root, "New - Song.lrc", NEW_TEXT)
            old_audio = _audio(root, "Old - Song.mp3")
            old_lrc = _lrc(root, "Old - Song.lrc", NEW_TEXT)
            pool_audio = _audio(root, "Pool - Song.mp3")
            pool_lrc = _lrc(root, "Pool - Song.lrc", NEW_TEXT)
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                self.assertTrue(LRF.import_text(old_audio, OLD_TEXT)["ok"])
                self.assertTrue(LRF.import_text(pool_audio, OLD_TEXT)["ok"])
                old_store = LRF.store_path(old_audio)
                pool_store = LRF.store_path(pool_audio)
                old_before = old_store.read_bytes()
                pool_before = pool_store.read_bytes()
                versions = {str(new_audio): "stale", str(old_audio): "stale",
                            str(pool_audio): "stale"}
                result = IMP.import_paths(
                    [str(new_audio), str(old_audio),
                     str(new_lrc), str(old_lrc), str(pool_lrc)],
                    pool_audio=[str(pool_audio)], with_lrc=True,
                    versions=versions)
                self.assertEqual(old_store.read_bytes(), old_before)
                self.assertEqual(pool_store.read_bytes(), pool_before)
                self.assertFalse(LRF.store_path(new_audio).exists())

            self.assertEqual(result["added"], [str(new_audio), str(old_audio)])
            # 无既有歌词的 incoming 版本冲突后待匹配；已有歌词的不待匹配；pool 不写 pending。
            self.assertEqual(result["pending"], [str(new_audio)])
            self.assertEqual(result["overwritten"], 0)
            self.assertEqual(result["failed_count"], 3)
            self.assertEqual([item["audio"] for item in result["failed"]],
                             [str(new_audio), str(old_audio), str(pool_audio)])
            self.assertEqual([item["lrc"] for item in result["failed"]],
                             [str(new_lrc), str(old_lrc), str(pool_lrc)])
            for item in result["failed"]:
                self.assertEqual(item["error"], "歌词已更新，请重新加载")
            self.assertEqual(result["unpaired"], 0)
            self.assertEqual(result["ambiguous"], 0)


class TestImportIncomingPoolSemantics(unittest.TestCase):
    def test_incoming_failure_adds_and_pends_while_pool_failure_only_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            incoming = _audio(root, "Incoming - Song.mp3")
            incoming_lrc = _lrc(root, "Incoming - Song.lrc", NEW_TEXT)
            pool = _audio(root, "Pool - Song.mp3")
            pool_lrc = _lrc(root, "Pool - Song.lrc", NEW_TEXT)
            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(LRF, "import_text",
                              return_value={"ok": False, "error": "disk full"}):
                result = IMP.import_paths(
                    [str(incoming), str(incoming_lrc), str(pool_lrc)],
                    pool_audio=[str(pool)], with_lrc=True)
                incoming_exists = LRF.store_path(incoming).exists()
                pool_exists = LRF.store_path(pool).exists()

            self.assertEqual(result["added"], [str(incoming)])
            self.assertEqual(result["pending"], [str(incoming)])
            self.assertEqual(result["overwritten"], 0)
            self.assertEqual(result["failed_count"], 2)
            self.assertEqual([item["audio"] for item in result["failed"]],
                             [str(incoming), str(pool)])
            self.assertEqual([item["error"] for item in result["failed"]],
                             ["disk full", "disk full"])
            self.assertEqual(result["unpaired"], 0)
            self.assertEqual(result["ambiguous"], 0)
            self.assertFalse(incoming_exists)
            self.assertFalse(pool_exists)

    def test_incoming_success_always_adds_while_pool_adds_only_without_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            incoming = _audio(root, "IncomingOld - Song.mp3")
            incoming_lrc = _lrc(root, "IncomingOld - Song.lrc", NEW_TEXT)
            pool_new = _audio(root, "PoolNew - Song.mp3")
            pool_new_lrc = _lrc(root, "PoolNew - Song.lrc", NEW_TEXT)
            pool_old = _audio(root, "PoolOld - Song.mp3")
            pool_old_lrc = _lrc(root, "PoolOld - Song.lrc", NEW_TEXT)
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                self.assertTrue(LRF.import_text(incoming, OLD_TEXT)["ok"])
                self.assertTrue(LRF.import_text(pool_old, OLD_TEXT)["ok"])
                result = IMP.import_paths(
                    [str(incoming), str(incoming_lrc),
                     str(pool_new_lrc), str(pool_old_lrc)],
                    pool_audio=[str(pool_new), str(pool_old)], with_lrc=True)
                for path in (incoming, pool_new, pool_old):
                    self.assertIn("[00:05.00]新",
                                  LRF.store_path(path).read_text(encoding="utf-8"))

            self.assertEqual(result["added"], [str(incoming), str(pool_new)])
            self.assertEqual(result["pending"], [])
            self.assertEqual(result["overwritten"], 2)
            self.assertEqual(result["failed_count"], 0)
            self.assertEqual(result["unpaired"], 0)
            self.assertEqual(result["ambiguous"], 0)

    def test_ambiguous_component_records_incoming_pending_and_pool_failed_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            incoming = _audio(root, "incoming/Song.mp3")
            pool = _audio(root, "pool/Song.mp3")
            lrc = _lrc(root, "lyrics/Song.lrc", NEW_TEXT)
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                result = IMP.import_paths(
                    [str(incoming), str(lrc)], pool_audio=[str(pool)],
                    with_lrc=True)
                incoming_exists = LRF.store_path(incoming).exists()
                pool_exists = LRF.store_path(pool).exists()

            expected_order = [str(path) for path in sorted(
                (incoming, pool), key=lambda p: str(p.resolve()))]
            self.assertEqual(result["ambiguous"], 2)
            self.assertEqual(result["unpaired"], 0)
            self.assertEqual(result["added"], [str(incoming)])
            self.assertEqual(result["pending"], [str(incoming)])
            self.assertEqual(result["failed_count"], 2)
            self.assertEqual([item["audio"] for item in result["failed"]],
                             expected_order)
            for item in result["failed"]:
                self.assertEqual(item["lrc"], str(lrc))
                self.assertEqual(item["error"], "多个音频候选，未自动配对")
            self.assertFalse(incoming_exists)
            self.assertFalse(pool_exists)

    def test_many_to_many_ambiguous_records_are_ordered_and_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audios = [_audio(root, "A/Song (1).mp3"),
                      _audio(root, "B/Song (2).mp3")]
            lrcs = [_lrc(root, "C/Song (3).lrc", NEW_TEXT),
                    _lrc(root, "D/Song (4).lrc", NEW_TEXT)]
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                result = IMP.import_paths(
                    [str(p) for p in audios + lrcs], with_lrc=True)
                stored = [LRF.store_path(path).exists() for path in audios]

            expected_audio_order = [str(path) for path in sorted(
                audios, key=lambda p: str(p.resolve()))]
            expected_lyric = str(sorted(lrcs,
                                        key=lambda p: str(p.resolve()))[0])
            self.assertEqual(result["ambiguous"], 2)
            self.assertEqual(result["unpaired"], 0)
            self.assertEqual(result["added"], expected_audio_order)
            self.assertEqual(result["pending"], expected_audio_order)
            self.assertEqual(result["failed_count"], 2)
            self.assertEqual([item["audio"] for item in result["failed"]],
                             expected_audio_order)
            for item in result["failed"]:
                self.assertEqual(item["error"], "多个歌词/音频候选，未自动配对")
                self.assertEqual(item["lrc"], expected_lyric)
            self.assertEqual(stored, [False, False])

    def test_auto_invalid_is_not_failed_while_explicit_invalid_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            explicit_audio = _audio(root, "explicit/Song.mp3")
            explicit_lrc = _lrc(root, "explicit/Song.lrc", "")
            auto_audio = _audio(root, "auto/Song.mp3")
            _lrc(root, "auto/Song.lrc", "")
            pool_audio = _audio(root, "pool/Song.mp3")
            _lrc(root, "pool_lrcs/Song.lrc", "")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                explicit_result = IMP.import_paths(
                    [str(explicit_audio), str(explicit_lrc)], with_lrc=True)
                auto_result = IMP.import_paths(
                    [str(root / "auto")], with_lrc=True)
                pool_result = IMP.import_paths(
                    [str(root / "pool_lrcs")], pool_audio=[str(pool_audio)],
                    with_lrc=True)
                stored = [LRF.store_path(path).exists()
                          for path in (explicit_audio, auto_audio, pool_audio)]

            self.assertEqual(explicit_result["failed_count"], 1)
            self.assertEqual(explicit_result["added"], [str(explicit_audio)])
            self.assertEqual(explicit_result["pending"], [str(explicit_audio)])
            failure = explicit_result["failed"][0]
            self.assertEqual(failure["audio"], str(explicit_audio))
            self.assertEqual(failure["lrc"], str(explicit_lrc))
            self.assertEqual(failure["error"], "文件是空的")

            self.assertEqual(auto_result["failed_count"], 0)
            self.assertEqual(auto_result["failed"], [])
            self.assertEqual(auto_result["added"], [str(auto_audio)])
            self.assertEqual(auto_result["pending"], [str(auto_audio)])
            self.assertEqual(auto_result["unpaired"], 0)

            self.assertEqual(pool_result["failed_count"], 0)
            self.assertEqual(pool_result["failed"], [])
            self.assertEqual(pool_result["added"], [])
            self.assertEqual(pool_result["pending"], [])
            self.assertEqual(pool_result["unpaired"], 0)

            self.assertEqual(stored, [False, False, False])

    def test_unreadable_candidate_is_reported_for_explicit_but_not_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            explicit_audio = _audio(root, "explicit/Song.mp3")
            explicit_lrc = _lrc(root, "explicit/Song.lrc", NEW_TEXT)
            auto_audio = _audio(root, "auto/Song.mp3")
            auto_lrc = _lrc(root, "auto/Song.lrc", NEW_TEXT)
            unreadable = {explicit_lrc.resolve(), auto_lrc.resolve()}
            original_read = Path.read_text

            def read_text(path, *args, **kwargs):
                if Path(path).resolve() in unreadable:
                    raise OSError("candidate unreadable")
                return original_read(path, *args, **kwargs)

            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(Path, "read_text", read_text):
                explicit_result = IMP.import_paths(
                    [str(explicit_audio), str(explicit_lrc)], with_lrc=True)
                auto_result = IMP.import_paths(
                    [str(root / "auto")], with_lrc=True)
                stored = [LRF.store_path(explicit_audio).exists(),
                          LRF.store_path(auto_audio).exists()]

            self.assertEqual(explicit_result["failed_count"], 1)
            failure = explicit_result["failed"][0]
            self.assertEqual(failure["audio"], str(explicit_audio))
            self.assertEqual(failure["lrc"], str(explicit_lrc))
            self.assertEqual(failure["error"], "candidate unreadable")
            self.assertEqual(explicit_result["added"], [str(explicit_audio)])
            self.assertEqual(explicit_result["pending"], [str(explicit_audio)])

            self.assertEqual(auto_result["failed_count"], 0)
            self.assertEqual(auto_result["failed"], [])
            self.assertEqual(auto_result["added"], [str(auto_audio)])
            self.assertEqual(auto_result["pending"], [str(auto_audio)])
            self.assertEqual(auto_result["unpaired"], 0)

            self.assertEqual(stored, [False, False])

    def test_existing_authority_requires_explicit_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = _audio(root, "existing/Song.mp3")
            source = _lrc(root, "sources/Song.lrc", NEW_TEXT)
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                self.assertTrue(LRF.import_text(audio, OLD_TEXT)["ok"])
                store = LRF.store_path(audio)
                before = store.read_bytes()
                discovered = IMP.import_paths(
                    [str(audio), str(root / "sources")], with_lrc=True)
                self.assertEqual(store.read_bytes(), before)
                explicit = IMP.import_paths(
                    [str(audio), str(source)], with_lrc=True)
                after = store.read_text(encoding="utf-8")

            self.assertEqual(discovered["added"], [str(audio)])
            self.assertEqual(discovered["pending"], [])
            self.assertEqual(discovered["overwritten"], 0)
            self.assertEqual(discovered["unpaired"], 1)
            self.assertEqual(discovered["failed_count"], 0)
            self.assertEqual(explicit["added"], [str(audio)])
            self.assertEqual(explicit["pending"], [])
            self.assertEqual(explicit["overwritten"], 1)
            self.assertEqual(explicit["unpaired"], 0)
            self.assertIn("[00:05.00]新", after)


class TestImportRepeatAndSnapshot(unittest.TestCase):
    def test_repeated_import_preserves_semantics_and_snapshots_previous_document(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            incoming = _audio(root, "incoming/Song.mp3")
            incoming_lrc = _lrc(root, "incoming/Song.lrc", NEW_TEXT)
            pool = _audio(root, "pool/Pool.mp3")
            pool_lrc = _lrc(root, "pool/Pool.lrc", NEW_TEXT)
            incoming_lrc_before = incoming_lrc.read_bytes()
            pool_lrc_before = pool_lrc.read_bytes()
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                args = [str(incoming), str(incoming_lrc), str(pool_lrc)]
                first = IMP.import_paths(
                    args, pool_audio=[str(pool)], with_lrc=True)
                incoming_store = LRF.store_path(incoming)
                pool_store = LRF.store_path(pool)
                first_incoming = incoming_store.read_bytes()
                first_pool = pool_store.read_bytes()
                first_snapshots = (LRF.snapshot_candidates(incoming),
                                   LRF.snapshot_candidates(pool))
                first_backups = (LRF.store_backup(incoming).exists(),
                                 LRF.store_backup(pool).exists())
                second = IMP.import_paths(
                    args, pool_audio=[str(pool)], with_lrc=True)
                snapshots_in = LRF.snapshot_candidates(incoming)
                snapshots_pool = LRF.snapshot_candidates(pool)
                incoming_after = incoming_store.read_text(encoding="utf-8")
                pool_after = pool_store.read_text(encoding="utf-8")
                backup_in_after = LRF.store_backup(incoming).read_bytes()
                backup_pool_after = LRF.store_backup(pool).read_bytes()
                temp_files = [p for p in (root / "lyrics").rglob("*")
                              if p.is_file() and ".tmp-" in p.name]

            self.assertEqual(first["added"], [str(incoming), str(pool)])
            self.assertEqual(first["overwritten"], 0)
            self.assertEqual(first["pending"], [])
            self.assertEqual(first["failed_count"], 0)
            self.assertEqual(first["unpaired"], 0)
            self.assertEqual(first["ambiguous"], 0)

            self.assertEqual(second["added"], [str(incoming)])
            self.assertEqual(second["overwritten"], 2)
            self.assertEqual(second["pending"], [])
            self.assertEqual(second["failed_count"], 0)
            self.assertEqual(second["unpaired"], 0)
            self.assertEqual(second["ambiguous"], 0)

            # 首次导入不产生快照/备份；二次覆盖前保存旧文档快照与原备份。
            self.assertEqual(first_snapshots, ([], []))
            self.assertEqual(first_backups, (False, False))
            self.assertEqual(len(snapshots_in), 1)
            self.assertEqual(len(snapshots_pool), 1)
            self.assertEqual(snapshots_in[0].read_bytes(), first_incoming)
            self.assertEqual(snapshots_pool[0].read_bytes(), first_pool)
            self.assertEqual(backup_in_after, first_incoming)
            self.assertEqual(backup_pool_after, first_pool)

            self.assertIn("[00:05.00]新", incoming_after)
            self.assertIn("[00:05.00]新", pool_after)
            self.assertEqual(incoming_lrc.read_bytes(), incoming_lrc_before)
            self.assertEqual(pool_lrc.read_bytes(), pool_lrc_before)
            self.assertEqual(temp_files, [])


class TestImportDtoAndCaps(unittest.TestCase):
    def test_import_paths_public_signature_stays_stable(self):
        signature = inspect.signature(IMP.import_paths)
        self.assertEqual(list(signature.parameters),
                         ["paths", "pool_audio", "with_lrc", "versions"])
        self.assertIsNone(signature.parameters["pool_audio"].default)
        self.assertIs(signature.parameters["with_lrc"].default, False)
        self.assertIsNone(signature.parameters["versions"].default)

    def test_result_field_order_matches_existing_dto(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = _audio(root, "Song.mp3")
            lrc = _lrc(root, "Song.lrc", NEW_TEXT)
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                result = IMP.import_paths([str(audio), str(lrc)], with_lrc=True)
            self.assertEqual(list(result.keys()), [
                "added", "pending", "overwritten", "unpaired", "ambiguous",
                "rejected_lrc", "failed", "failed_count", "audio_found",
                "lrc_found"])

    def test_max_import_paths_returns_early_with_error_dto(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = _audio(root, "First.mp3")
            second = _audio(root, "Second.mp3")
            with patch.object(IMP, "MAX_IMPORT_PATHS", 1):
                result = IMP.import_paths([str(first), str(second)])
            self.assertEqual(list(result.keys()), [
                "ok", "error", "added", "pending", "overwritten", "unpaired",
                "ambiguous", "rejected_lrc", "failed", "failed_count",
                "audio_found", "lrc_found"])
            self.assertEqual(result, {
                "ok": False, "error": "一次最多导入 1 个路径", "added": [],
                "pending": [], "overwritten": 0, "unpaired": 0, "ambiguous": 0,
                "rejected_lrc": 0, "failed": [], "failed_count": 0,
                "audio_found": 0, "lrc_found": 0})

    def test_scan_cap_mid_directory_scan_reports_partial_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scan_dir = root / "scan"
            scan_dir.mkdir()
            (scan_dir / "a.mp3").write_bytes(b"audio:a")
            (scan_dir / "b.mp3").write_bytes(b"audio:b")
            (scan_dir / "c.txt").write_text("x", encoding="utf-8")
            with patch.object(IMP, "MAX_SCAN_FILES", 2):
                result = IMP.import_paths([str(scan_dir)])
            self.assertFalse(result.get("ok", True))
            self.assertEqual(result["error"], "扫描文件超过 2 个")
            self.assertEqual(result["audio_found"], 2)
            self.assertEqual(result["lrc_found"], 0)
            self.assertEqual(result["added"], [])
            self.assertEqual(result["failed"], [])


if __name__ == "__main__":
    unittest.main()
