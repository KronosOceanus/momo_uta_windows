"""导入配对：同一首歌同时有 .lrc 与 .nhlrc 时，优先 .nhlrc。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import importing, lrc_files as LRF, lyric_rows as R
from momo_player.core.lyrics import audio as AUDIO
from momo_player.core.lyrics import cache as lyrics_cache
from tests import _rows as H


class TestImportPreferNhlrc(unittest.TestCase):
    def test_case_sensitive_path_conflict_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first, second = root / "Song.mp3", root / "song.mp3"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            conflicts = []
            with patch.object(importing, "_norm_path_key",
                              side_effect=lambda value: value.lower()), \
                 patch.object(importing, "_file_identity", side_effect=[(1, 1), (1, 2)]):
                unique = importing._unique_paths([first, second], conflicts)
            self.assertEqual(unique, [])
            self.assertEqual(conflicts, [(first, second)])

    def test_public_import_reports_case_canonical_collision_without_overwriting_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "artist-a" / "Song.mp3"
            second = root / "artist-b" / "song.mp3"
            first.parent.mkdir()
            second.parent.mkdir()
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            lrc = first.with_suffix(".lrc")
            lrc.write_text("[00:05.00]replacement\n[00:10.00]second\n[00:15.00]third\n",
                           encoding="utf-8")
            old_text = "[00:05.00]existing\n[00:10.00]second\n[00:15.00]third\n"
            canonical = importing._canonical
            collision_paths = {first.resolve(), second.resolve()}

            def collision_key(value):
                path = Path(value)
                if path.resolve() in collision_paths:
                    return "case-insensitive-audio-collision"
                return canonical(value)

            with patch.object(LRF, "LYRICS", root / "lyrics"):
                self.assertTrue(LRF.import_text(first, old_text)["ok"])
                store = LRF.store_path(first)
                before = store.read_bytes()
                with patch.object(importing, "_canonical", side_effect=collision_key):
                    result = importing.import_paths(
                        [str(first), str(second), str(lrc)], with_lrc=True)
                self.assertEqual(store.read_bytes(), before)

            self.assertEqual(result["failed_count"], 1)
            self.assertIn("路径大小写冲突", result["failed"][0]["error"])
            self.assertEqual(result["added"], [])

    def test_bom_lrc_import_and_reserved_device_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "song.mp3"
            lrc = root / "song.lrc"
            audio.touch()
            lrc.write_bytes(b"\xef\xbb\xbf" +
                            "[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n".encode("utf-8"))
            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(AUDIO, "audio_duration", return_value=60):
                result = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                self.assertEqual(result["added"], [str(audio)])
                self.assertTrue(LRF.exists(audio))
                self.assertIn("[00:05.00]君", LRF.store_path(audio).read_text(encoding="utf-8"))
            self.assertEqual(LRF.store_name("CON", "", "a" * 40).startswith("CON_."),
                             os.name == "nt")

    def test_nhlrc_wins_over_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"
            audio.touch()
            (root / "歌手 - 曲.lrc").write_text(
                "[00:05.00]旧歌词\n[00:10.00]第二句\n[00:15.00]第三句\n",
                encoding="utf-8")
            rows = [
                {"kind": "lyric", "text": "新歌词", "t": 5.0, "lid": "l_a",
                 "tokens": [{"tid": "t_a", "start": 0, "end": 1,
                             "base": "新", "ruby": "あら", "level": "A"},
                            {"tid": "t_b", "start": 1, "end": 3,
                             "base": "歌词", "ruby": None, "level": None}]},
                {"kind": "lyric", "text": "第二句", "t": 10.0, "lid": "l_b",
                 "tokens": []},
                {"kind": "lyric", "text": "第三句", "t": 15.0, "lid": "l_c",
                 "tokens": []},
            ]
            (root / "歌手 - 曲.nhlrc").write_text(R.render_rows(rows), encoding="utf-8")
            with patch.object(lyrics_cache, "CACHE", root / "cache"), \
                 patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(AUDIO, "audio_duration", return_value=60):
                res = importing.import_paths([str(audio)], with_lrc=True)
                self.assertEqual(len(res["added"]), 1)
                doc = H.load(LRF, audio)            # 只读缓存，没有本地 .lrc/.nhlrc 冲突
                self.assertEqual([r["text"] for r in doc["lines"]][0], "新歌词")
                # 导入 nhlrc 时标注一并进缓存（不丢读音）
                self.assertEqual(doc["annotations"],
                                 {0: [["新", "あら", "A"], ["歌词", None, None]]})

    def test_audio_only_ignores_local_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"
            audio.touch()
            (root / "歌手 - 曲.lrc").write_text(
                "[00:05.00]本地歌词\n[00:10.00]第二句\n[00:15.00]第三句\n",
                encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(AUDIO, "audio_duration", return_value=60):
                res = importing.import_paths([str(audio)])
                self.assertEqual(res["lrc_found"], 0)
                self.assertEqual(res["pending"], [str(audio)])
                self.assertFalse(LRF.store_path(audio).is_file())

    def test_audio_only_rejects_explicit_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"
            lrc = root / "歌手 - 曲.lrc"
            audio.touch()
            lrc.write_text("[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n",
                           encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(AUDIO, "audio_duration", return_value=60):
                res = importing.import_paths([str(audio), str(lrc)])
                self.assertEqual(res["rejected_lrc"], 1)
                self.assertFalse(LRF.store_path(audio).is_file())

    def test_import_with_lrc_counts_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"
            lrc = root / "歌手 - 曲.lrc"
            audio.touch()
            lrc.write_text("[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n",
                           encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(AUDIO, "audio_duration", return_value=60):
                first = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                second = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                self.assertEqual(first["overwritten"], 0)
                self.assertEqual(second["overwritten"], 1)

    def test_import_deduplicates_file_and_parent_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"
            lrc = root / "歌手 - 曲.lrc"
            audio.touch()
            lrc.write_text("[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n",
                           encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(AUDIO, "audio_duration", return_value=60):
                res = importing.import_paths([str(audio), str(root)], with_lrc=True)
                self.assertEqual(res["added"], [str(audio)])
                self.assertEqual(res["overwritten"], 0)

    def test_import_text_keeps_nhlrc_readings(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "歌手 - 曲.mp3"
            audio.touch()
            text = R.render_rows([{"kind": "lyric", "text": "君", "t": 1.0,
                                   "lid": "l_aaa",
                                   "tokens": [{"tid": "t_aaa", "start": 0, "end": 1,
                                               "base": "君", "ruby": "きみ", "level": "A"}]}])
            with patch.object(LRF, "LYRICS", Path(tmp) / "lyrics"), \
                 patch.object(AUDIO, "audio_duration", return_value=60):
                res = LRF.import_text(audio, text)
                self.assertTrue(res["ok"])
                raw = LRF.store_path(audio).read_text(encoding="utf-8")
                doc = H.load(LRF, audio)
            self.assertIn("#NHLRC", raw)                 # 读音一起导入
            self.assertIn("[00:01.00]君", raw)
            self.assertEqual(doc["annotations"], {0: [["君", "きみ", "A"]]})


if __name__ == "__main__":
    unittest.main()


class TestImportFailure(unittest.TestCase):
    def _env(self, root):
        audio = root / "歌手 - 曲.mp3"
        lrc = root / "歌手 - 曲.lrc"
        audio.touch()
        lrc.write_text("[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8")
        return audio, lrc

    def test_lrc_import_failure_keeps_audio_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio, lrc = self._env(root)
            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(LRF, "import_text",
                              return_value={"ok": False, "error": "disk full"}):
                res = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
            self.assertIn(str(audio), res["added"])
            self.assertIn(str(audio), res["pending"])
            self.assertEqual(res["failed_count"], 1)
            self.assertIn("disk full", res["failed"][0]["error"])

    def test_invalid_explicit_lrc_keeps_existing_lyrics_and_does_not_mark_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
            lrc = root / "歌手 - 曲.lrc"; lrc.write_text("", encoding="utf-8")
            old_text = "[00:05.00]旧歌词\n[00:10.00]第二句\n[00:15.00]第三句\n"
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                self.assertTrue(LRF.import_text(audio, old_text)["ok"])
                store = LRF.store_path(audio)
                before = store.read_bytes()
                result = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                self.assertEqual(store.read_bytes(), before)
            self.assertEqual(result["failed_count"], 1)
            self.assertNotIn(str(audio), result["pending"])

    def test_malformed_utf8_candidate_does_not_overwrite_existing_lyrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "Artist - Song.mp3"
            audio.write_bytes(b"audio")
            lrc = root / "Artist - Song.lrc"
            lrc.write_bytes(
                b"[00:05.00]new\xff\n[00:10.00]second\n[00:15.00]third\n")
            old_text = "[00:05.00]existing\n[00:10.00]second\n[00:15.00]third\n"
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                self.assertTrue(LRF.import_text(audio, old_text)["ok"])
                store = LRF.store_path(audio)
                before = store.read_bytes()
                result = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                self.assertEqual(store.read_bytes(), before)
            self.assertEqual(result["failed_count"], 1)
            self.assertNotIn(str(audio), result["pending"])
            self.assertIn("codec", result["failed"][0]["error"])

    def test_write_failure_with_existing_lyrics_does_not_mark_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio, lrc = self._env(root)
            old_text = "[00:05.00]旧歌词\n[00:10.00]第二句\n[00:15.00]第三句\n"
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                self.assertTrue(LRF.import_text(audio, old_text)["ok"])
                store = LRF.store_path(audio)
                before = store.read_bytes()
                with patch.object(LRF, "import_text", return_value={"ok": False, "error": "disk full"}):
                    result = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                self.assertEqual(store.read_bytes(), before)
            self.assertEqual(result["failed_count"], 1)
            self.assertNotIn(str(audio), result["pending"])

    def test_disabled_document_is_not_marked_pending_after_invalid_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
            lrc = root / "歌手 - 曲.lrc"; lrc.write_text("", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                deleted = LRF.delete_store(audio)
                self.assertTrue(deleted["ok"])
                store = LRF.store_path(audio)
                before = store.read_bytes()
                result = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                self.assertTrue(LRF.load_rows(audio, network=False)["disabled"])
                self.assertEqual(store.read_bytes(), before)
            self.assertEqual(result["failed_count"], 1)
            self.assertNotIn(str(audio), result["pending"])

    def test_metadata_only_authority_without_pair_is_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                LRF.store_path(audio).parent.mkdir(parents=True, exist_ok=True)
                LRF.store_path(audio).write_text(
                    R.render_rows([{"kind": "metadata", "text": "[ar:歌手]"}]),
                    encoding="utf-8")
                result = importing.import_paths([str(audio)], with_lrc=True)
            self.assertIn(str(audio), result["pending"])

    def test_empty_authority_without_pair_is_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                store = LRF.store_path(audio)
                store.parent.mkdir(parents=True, exist_ok=True)
                store.write_text("", encoding="utf-8")
                result = importing.import_paths([str(audio)], with_lrc=True)
            self.assertIn(str(audio), result["pending"])

    def test_lrc_import_exception_keeps_audio_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio, lrc = self._env(root)
            with patch.object(LRF, "LYRICS", root / "lyrics"), \
                 patch.object(LRF, "import_text", side_effect=OSError("boom")):
                res = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
            self.assertIn(str(audio), res["pending"])
            self.assertEqual(res["failed_count"], 1)
            self.assertIn("boom", res["failed"][0]["error"])


class TestStrictPairing(unittest.TestCase):
    def test_exact_song_beats_numbered_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            song = root / "Song.mp3"; song.write_bytes(b"song-audio")
            numbered = root / "01 Song.mp3"; numbered.write_bytes(b"numbered-audio")
            (root / "Song.lrc").write_text(
                "[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                res = importing.import_paths([str(root)], with_lrc=True)
                self.assertIn(str(song), res["added"])
                self.assertIn(str(numbered), res["pending"])
                self.assertTrue(LRF.store_path(song).is_file())
                self.assertFalse(LRF.store_path(numbered).is_file())

    def test_same_dir_exact_wins_over_other_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "A" / "Song.mp3"; b = root / "B" / "Song.mp3"
            a.parent.mkdir(); b.parent.mkdir(); a.touch(); b.touch()
            (b.parent / "Song.lrc").write_text(
                "[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                res = importing.import_paths([str(root)], with_lrc=True)
                self.assertIn(str(b), res["added"])
                self.assertIn(str(a), res["pending"])
                self.assertTrue(LRF.store_path(b).is_file())

    def test_multiple_different_lrc_bases_are_not_guessed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "Song.mp3"; audio.touch()
            (root / "Song (1).lrc").write_text(
                "[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8")
            (root / "Song (2).lrc").write_text(
                "[00:05.00]別\n[00:10.00]歌\n[00:15.00]詞\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                res = importing.import_paths([str(root)], with_lrc=True)
                self.assertIn(str(audio), res["pending"])
                self.assertEqual(res["ambiguous"], 1)
                self.assertFalse(LRF.store_path(audio).is_file())


class TestReversePairingAmbiguity(unittest.TestCase):
    def test_two_audio_candidates_are_ambiguous(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "A" / "Song.mp3"; b = root / "B" / "Song.mp3"
            a.parent.mkdir(); b.parent.mkdir()
            a.write_bytes(b"a"); b.write_bytes(b"b")
            lrc = root / "Song.lrc"
            lrc.write_text("[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                res = importing.import_paths([str(lrc)], pool_audio=[str(a), str(b)], with_lrc=True)
            self.assertEqual(res["ambiguous"], 2)
            self.assertEqual(res["unpaired"], 0)
            self.assertFalse(LRF.store_path(a).is_file())
            self.assertFalse(LRF.store_path(b).is_file())


class TestUnifiedCandidateGraph(unittest.TestCase):
    def test_incoming_and_pool_audio_are_ambiguous_before_either_claims_the_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            incoming = root / "new" / "Song.mp3"
            pool = root / "pool" / "Song.mp3"
            incoming.parent.mkdir(); pool.parent.mkdir()
            incoming.write_bytes(b"new"); pool.write_bytes(b"pool")
            lrc = root / "lyrics" / "Song.lrc"
            lrc.parent.mkdir()
            lrc.write_text("[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                result = importing.import_paths([str(incoming), str(lrc)],
                                                pool_audio=[str(pool)], with_lrc=True)
                self.assertEqual(result["ambiguous"], 2)
                self.assertEqual(result["unpaired"], 0)
                self.assertEqual(result["pending"], [str(incoming)])
                self.assertEqual(len(result["failed"]), 2)
                self.assertFalse(LRF.store_path(incoming).exists())
                self.assertFalse(LRF.store_path(pool).exists())

    def test_normalized_cross_directory_one_to_many_is_ambiguous(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "A" / "Song (1).mp3"; audio.parent.mkdir(); audio.write_bytes(b"audio")
            lrc_a = root / "B" / "Song (2).lrc"
            lrc_b = root / "C" / "Song (3).lrc"
            lrc_a.parent.mkdir(); lrc_b.parent.mkdir()
            text = "[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n"
            lrc_a.write_text(text, encoding="utf-8"); lrc_b.write_text(text, encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                result = importing.import_paths([str(audio), str(lrc_a), str(lrc_b)], with_lrc=True)
            self.assertEqual(result["ambiguous"], 1)
            self.assertEqual(result["pending"], [str(audio)])
            self.assertEqual(result["unpaired"], 0)
            self.assertFalse(LRF.store_path(audio).exists())

    def test_normalized_cross_directory_many_to_many_is_one_ambiguous_component(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audios = [root / "A" / "Song (1).mp3", root / "B" / "Song (2).mp3"]
            lyrics = [root / "C" / "Song (3).lrc", root / "D" / "Song (4).lrc"]
            for path in audios + lyrics:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"audio") if path.suffix == ".mp3" else path.write_text(
                    "[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                result = importing.import_paths([str(p) for p in audios + lyrics], with_lrc=True)
            self.assertEqual(result["ambiguous"], 2)
            self.assertEqual(result["unpaired"], 0)
            self.assertEqual(set(result["pending"]), {str(p) for p in audios})
            self.assertEqual(result["failed_count"], 2)
            self.assertTrue(all(item["error"] == "多个歌词/音频候选，未自动配对"
                                for item in result["failed"]))

    def test_ambiguous_metadata_only_authority_is_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "Song.mp3"; audio.write_bytes(b"audio")
            lrc_a = root / "Song (1).lrc"
            lrc_b = root / "Song (2).lrc"
            text = "[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n"
            lrc_a.write_text(text, encoding="utf-8")
            lrc_b.write_text(text, encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                LRF.store_path(audio).parent.mkdir(parents=True, exist_ok=True)
                LRF.store_path(audio).write_text(
                    R.render_rows([{"kind": "metadata", "text": "[ar:歌手]"}]),
                    encoding="utf-8")
                result = importing.import_paths([str(audio), str(lrc_a), str(lrc_b)],
                                                with_lrc=True)
            self.assertEqual(result["ambiguous"], 1)
            self.assertIn(str(audio), result["pending"])

    def test_single_lrc_folder_matches_one_eligible_pool_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pool = root / "pool" / "Song.mp3"; pool.parent.mkdir(); pool.write_bytes(b"pool")
            lrc = root / "lrc" / "Song.lrc"; lrc.parent.mkdir()
            lrc.write_text("[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                result = importing.import_paths([str(lrc)], pool_audio=[str(pool)], with_lrc=True)
                self.assertEqual(result["added"], [str(pool)])
                self.assertEqual(result["overwritten"], 0)
                self.assertEqual(result["unpaired"], 0)
                self.assertTrue(LRF.store_path(pool).is_file())

    def test_existing_incoming_lyrics_do_not_claim_discovered_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = root / "existing" / "Song.mp3"
            incoming = root / "incoming" / "Song.mp3"
            for path, data in ((existing, b"existing audio"), (incoming, b"incoming audio")):
                path.parent.mkdir()
                path.write_bytes(data)
            lrc = root / "sources" / "Song.lrc"
            lrc.parent.mkdir()
            lrc.write_text("[00:05.00]新歌词\n[00:10.00]第二句\n[00:15.00]第三句\n", encoding="utf-8")

            with patch.object(LRF, "LYRICS", root / "store"):
                saved = LRF.import_text(existing, "[00:05.00]旧歌词\n[00:10.00]第二句\n[00:15.00]第三句\n")
                self.assertTrue(saved["ok"])
                existing_store = LRF.store_path(existing)
                before = existing_store.read_bytes()
                # Both songs can match at the same global priority. Selecting the
                # lyrics directory (not the file) makes Song.lrc a discovered source.
                result = importing.import_paths(
                    [str(existing), str(incoming), str(lrc.parent)], with_lrc=True)
                self.assertEqual(existing_store.read_bytes(), before)
                self.assertIn("[00:05.00]新歌词", LRF.store_path(incoming).read_text(encoding="utf-8"))

            self.assertCountEqual(result["added"], [str(existing), str(incoming)])
            self.assertEqual(result["pending"], [])
            for key in ("ambiguous", "overwritten", "unpaired", "failed_count"):
                self.assertEqual(result[key], 0, key)

    def test_existing_pool_authority_is_not_overwritten_by_discovered_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / "Selected.mp3"; selected.write_bytes(b"selected")
            pool = root / "pool" / "Song.mp3"; pool.parent.mkdir(); pool.write_bytes(b"pool")
            lrc = root / "Song.lrc"
            lrc.write_text("[00:05.00]新\n[00:10.00]歌词\n[00:15.00]内容\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                old = LRF.import_text(pool, "[00:05.00]旧\n[00:10.00]歌词\n[00:15.00]内容\n")
                self.assertTrue(old["ok"])
                before = LRF.store_path(pool).read_text(encoding="utf-8")
                result = importing.import_paths([str(selected)], pool_audio=[str(pool)], with_lrc=True)
                self.assertEqual(LRF.store_path(pool).read_text(encoding="utf-8"), before)
                self.assertEqual(result["overwritten"], 0)
                self.assertEqual(result["unpaired"], 1)

    def test_explicit_lrc_can_overwrite_pool_target_using_current_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pool = root / "Song.mp3"; pool.write_bytes(b"pool")
            lrc = root / "Song.lrc"
            lrc.write_text("[00:05.00]新\n[00:10.00]歌词\n[00:15.00]内容\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                LRF.import_text(pool, "[00:05.00]旧\n[00:10.00]歌词\n[00:15.00]内容\n")
                result = importing.import_paths([str(lrc)], pool_audio=[str(pool)], with_lrc=True)
                self.assertEqual(result["overwritten"], 1)
                self.assertIn("[00:05.00]新", LRF.store_path(pool).read_text(encoding="utf-8"))

    def test_frontend_version_conflict_prevents_pool_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pool = root / "Song.mp3"; pool.write_bytes(b"pool")
            lrc = root / "Song.lrc"
            lrc.write_text("[00:05.00]新\n[00:10.00]歌词\n[00:15.00]内容\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                saved = LRF.import_text(pool, "[00:05.00]旧\n[00:10.00]歌词\n[00:15.00]内容\n")
                old = LRF.store_path(pool).read_text(encoding="utf-8")
                result = importing.import_paths([str(lrc)], pool_audio=[str(pool)], with_lrc=True,
                                                versions={str(pool): "stale-version"})
                self.assertEqual(result["failed_count"], 1)
                self.assertEqual(LRF.store_path(pool).read_text(encoding="utf-8"), old)
                self.assertNotEqual(saved["version"], "stale-version")

    def test_pool_nhlrc_created_after_baseline_is_rejected_as_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pool = root / "Song.mp3"; pool.write_bytes(b"pool")
            lrc = root / "Song.lrc"
            lrc.write_text("[00:05.00]新\n[00:10.00]歌词\n[00:15.00]内容\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                baseline = LRF.store_path(pool)
                original_import = LRF.import_text
                changed = False

                def concurrent_create(audio, text, **kwargs):
                    nonlocal changed
                    if not changed:
                        baseline.parent.mkdir(parents=True, exist_ok=True)
                        baseline.write_text("[00:05.00]并发\n[00:10.00]创建\n[00:15.00]歌词\n",
                                            encoding="utf-8")
                        changed = True
                    return original_import(audio, text, **kwargs)

                with patch.object(LRF, "import_text", side_effect=concurrent_create):
                    result = importing.import_paths([str(lrc)], pool_audio=[str(pool)], with_lrc=True)
                self.assertEqual(result["failed_count"], 1)
                self.assertIn("已更新", result["failed"][0]["error"])
                self.assertIn("并发", baseline.read_text(encoding="utf-8"))

    def test_write_uses_validated_lrc_snapshot_even_if_source_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "Song.mp3"; audio.write_bytes(b"audio")
            lrc = root / "Song.lrc"
            snapshot = "[00:05.00]原来的歌词\n[00:10.00]第二句\n[00:15.00]第三句\n"
            changed = snapshot.replace("原来的歌词", "改动后的歌词")
            lrc.write_text(snapshot, encoding="utf-8")
            original_read = Path.read_text
            original_version = LRF.current_version
            reads = []

            def read_text(path, *args, **kwargs):
                if path.resolve() == lrc.resolve():
                    reads.append(path)
                return original_read(path, *args, **kwargs)

            def current_version(*args, **kwargs):
                # The destination baseline is taken after validation, before writing.
                lrc.write_text(changed, encoding="utf-8")
                return original_version(*args, **kwargs)

            with patch.object(LRF, "LYRICS", root / "store"), \
                 patch.object(Path, "read_text", read_text), \
                 patch.object(LRF, "current_version", side_effect=current_version):
                result = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                stored = LRF.store_path(audio).read_text(encoding="utf-8")
            self.assertEqual(result["failed_count"], 0)
            self.assertEqual(reads, [lrc])
            self.assertEqual(lrc.read_text(encoding="utf-8"), changed)
            self.assertIn("[00:05.00]原来的歌词", stored)
            self.assertNotIn("改动后的歌词", stored)


class TestExplicitPriority(unittest.TestCase):
    def test_explicit_lrc_beats_auto_nhlrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
            lrc = root / "歌手 - 曲.lrc"; lrc.write_text(
                "[00:05.00]显式LRC\n[00:10.00]第二句\n[00:15.00]第三句\n",
                encoding="utf-8")
            rows = [{"kind": "lyric", "text": "自动NHLRC", "t": 5.0,
                     "lid": "l_a", "tokens": []},
                    {"kind": "lyric", "text": "第二句", "t": 10.0,
                     "lid": "l_b", "tokens": []},
                    {"kind": "lyric", "text": "第三句", "t": 15.0,
                     "lid": "l_c", "tokens": []}]
            (root / "歌手 - 曲.nhlrc").write_text(R.render_rows(rows), encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                res = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                doc = H.load(LRF, audio)
            self.assertTrue(res["added"])
            self.assertEqual(doc["lines"][0]["text"], "显式LRC")

    def test_auto_empty_nhlrc_falls_back_to_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
            (root / "歌手 - 曲.lrc").write_text(
                "[00:05.00]自动LRC\n[00:10.00]第二句\n[00:15.00]第三句\n",
                encoding="utf-8")
            (root / "歌手 - 曲.nhlrc").write_text("", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                res = importing.import_paths([str(audio)], with_lrc=True)
                doc = H.load(LRF, audio)
            self.assertTrue(res["added"])
            self.assertEqual(doc["lines"][0]["text"], "自动LRC")

    def test_explicit_invalid_lrc_does_not_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
            lrc = root / "歌手 - 曲.lrc"; lrc.write_text("", encoding="utf-8")
            rows = [{"kind": "lyric", "text": "自动NHLRC", "t": 5.0,
                     "lid": "l_a", "tokens": []}]
            (root / "歌手 - 曲.nhlrc").write_text(R.render_rows(rows), encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                res = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
                exists = LRF.store_path(audio).exists()
            self.assertIn(str(audio), res["pending"])
            self.assertEqual(res["failed_count"], 1)
            self.assertFalse(exists)


class TestMetadataOnlyImport(unittest.TestCase):
    def _env(self, root):
        audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
        lrc = root / "歌手 - 曲.lrc"
        lrc.write_text("[00:05.00]LRC\n[00:10.00]第二句\n[00:15.00]第三句\n",
                       encoding="utf-8")
        nhlrc = root / "歌手 - 曲.nhlrc"
        nhlrc.write_text(R.render_rows([{"kind": "metadata", "text": "[ar:X]"}]),
                         encoding="utf-8")
        return audio, lrc, nhlrc

    def test_auto_metadata_only_does_not_fall_back_to_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio, lrc, nhlrc = self._env(root)
            old = nhlrc.read_text(encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                res = importing.import_paths([str(audio)], with_lrc=True)
                self.assertEqual(nhlrc.read_text(encoding="utf-8"), old)
                self.assertEqual(res["pending"], [])
                self.assertIn(str(audio), res["added"])

    def test_explicit_metadata_only_wins_over_lrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio, lrc, nhlrc = self._env(root)
            old = nhlrc.read_text(encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "lyrics"):
                res = importing.import_paths([str(audio), str(nhlrc)], with_lrc=True)
                self.assertEqual(nhlrc.read_text(encoding="utf-8"), old)
                self.assertEqual(res["failed_count"], 0)
                self.assertEqual(res["pending"], [])

class TestResultShape(unittest.TestCase):
    def test_import_result_fields_stay_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "Song.mp3"; audio.write_bytes(b"audio")
            lrc = root / "Song.lrc"
            lrc.write_text("[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8")
            with patch.object(LRF, "LYRICS", root / "store"):
                result = importing.import_paths([str(audio), str(lrc)], with_lrc=True)
            self.assertEqual(set(result), {
                "added", "pending", "overwritten", "unpaired", "ambiguous",
                "rejected_lrc", "failed", "failed_count", "audio_found", "lrc_found",
            })

class TestScanCap(unittest.TestCase):
    def test_total_scan_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("x", encoding="utf-8")
            (root / "b.txt").write_text("x", encoding="utf-8")
            with patch.object(importing, "MAX_SCAN_FILES", 1):
                res = importing.import_paths([str(root)])
            self.assertFalse(res.get("ok", True))
            self.assertIn("扫描文件超过", res["error"])

class TestSiblingScanCap(unittest.TestCase):
    def test_sibling_scan_counts_non_lyrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "a.mp3"; audio.write_bytes(b"audio")
            (root / "x.txt").write_text("x", encoding="utf-8")
            (root / "y.txt").write_text("y", encoding="utf-8")
            with patch.object(importing, "MAX_SCAN_FILES", 1):
                res = importing.import_paths([str(audio)], with_lrc=True)
            self.assertFalse(res.get("ok", True))
            self.assertIn("扫描文件超过", res["error"])
