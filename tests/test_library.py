"""歌曲库：扫描、缓存命中。"""
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from momo_player.core import library as LIB  # noqa: E402
from momo_player.core import lrc_files as LRF  # noqa: E402
from momo_player.core.lyrics import audio as AUDIO  # noqa: E402
from momo_player.core.lyrics import automatic, cache as lyric_cache  # noqa: E402
from tests import _rows as H


class TestLibrary(unittest.TestCase):
    @unittest.skipUnless(__import__("os").name == "nt", "Windows import history paths")
    def test_import_history_deduplicates_case_variants_without_rewriting_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "Song.mp3"
            audio.touch()
            original = str(audio)
            with patch.object(LIB, "IMPORTS", root / "imports.json"):
                LIB.save_import(original, "Song", "Artist")
                LIB.save_import(original.swapcase(), "Song", "Artist")
                rows = LIB.load_imports()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["audio"], original)

    def test_case_sensitive_path_collision_is_reported_not_silently_merged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first, second = root / "Song.mp3", root / "song.mp3"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            with patch.object(LIB, "IMPORTS", root / "imports.json"), \
                 patch.object(LIB, "_IS_WINDOWS", True), \
                 patch.object(LIB, "_path_key", side_effect=lambda p: str(p).lower()), \
                 patch.object(LIB, "_distinct_path_files", return_value=True), \
                 patch.object(LIB.diag, "log") as log:
                (root / "imports.json").write_text(json.dumps([
                    {"audio": str(first), "title": "First", "artist": "A"},
                    {"audio": str(second), "title": "Second", "artist": "A"},
                ]), encoding="utf-8")
                rows = LIB.load_imports()
                LIB.save_import(str(second), "Second", "A")
            self.assertEqual([row["audio"] for row in rows], [str(first)])
            self.assertGreaterEqual(log.call_count, 2)
            self.assertTrue(all("case conflict" in str(call.args).lower()
                                for call in log.call_args_list))

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.dir / "歌手A - 曲A.mp3").write_bytes(b"x")
        (self.dir / "歌手B - 曲B.mp3").write_bytes(b"x")
        (self.dir / "english only.mp3").write_bytes(b"x")      # 非日文名 → 跳过
        self.cache = self.dir / "cache"
        self.cache.mkdir()
        self.enterContext(patch.object(lyric_cache, "CACHE", self.cache))
        self.enterContext(patch.object(LRF, "LYRICS", self.dir / "lyrics"))

    def _write_hit(self, title, artist, lrc="[00:01.00]あ\n[00:02.00]い\n[00:03.00]う"):
        p = lyric_cache.cache_path(title, artist)
        p.write_text(json.dumps({"lrc": lrc, "name": title, "artist": artist,
                                 "lang": "ja"}), encoding="utf-8")

    def test_scan_includes_without_cache_as_no_lyric(self):
        """没有歌词也列出来，只是标记 has_lyric=False（点开时懒匹配）。"""
        rows = LIB.scan_library(self.dir)
        self.assertTrue(rows)
        self.assertTrue(all(r["has_lyric"] is False for r in rows))

    def test_nhlrc_without_cache_counts_as_lyric(self):
        audio = self.dir / "歌手A - 曲A.mp3"
        with patch.object(LRF, "LYRICS", self.dir / "lyrics"), \
             patch.object(AUDIO, "audio_duration", return_value=60):
            H.save(LRF, audio, [{"t": 1.0, "text": "あの日"},
                             {"t": 2.0, "text": "今も"},
                             {"t": 3.0, "text": "空を"}], {})
            rows = [r for r in LIB.scan_library(self.dir) if r["stem"].endswith("曲A")]
        self.assertTrue(rows)
        self.assertTrue(rows[0]["has_lyric"])

    def test_nhlrc_scan_never_uses_network(self):
        audio = self.dir / "歌手A - 曲A.mp3"
        seen = []
        orig = automatic.get_lrc

        def fake(title, artist, use_cache=True, duration=0.0, force=False, network=True):
            seen.append(network)
            return orig(title, artist, use_cache=use_cache, duration=duration,
                        force=force, network=False)

        with patch.object(LRF, "LYRICS", self.dir / "lyrics"), \
             patch.object(AUDIO, "audio_duration", return_value=60), \
             patch.object(automatic, "get_lrc", side_effect=fake):
            H.save(LRF, audio, [{"t": 1.0, "text": "あの日"},
                             {"t": 2.0, "text": "今も"},
                             {"t": 3.0, "text": "空を"}], {})
            rows = [r for r in LIB.scan_library(self.dir) if r["stem"].endswith("曲A")]
        self.assertTrue(rows)
        self.assertTrue(rows[0]["has_lyric"])
        self.assertTrue(seen)
        self.assertTrue(all(v is False for v in seen))

    def test_refresh_keeps_v2_has_lyric(self):
        audio = self.dir / "歌手A - 曲A.mp3"
        with patch.object(LRF, "LYRICS", self.dir / "lyrics"), \
             patch.object(AUDIO, "audio_duration", return_value=60):
            H.save(LRF, audio, [{"t": 1.0, "text": "あの日"},
                             {"t": 2.0, "text": "今も"},
                             {"t": 3.0, "text": "空を"}], {})
            rows = [r for r in LIB.scan_library(self.dir) if r["stem"].endswith("曲A")]
        self.assertTrue(rows)
        self.assertTrue(rows[0]["has_lyric"])
        old = dict(LIB.CACHE)
        LIB.CACHE.clear()
        try:
            LIB.CACHE["0"] = dict(rows[0])
            LIB.refresh(rows[0]["uid"])
            self.assertTrue(LIB.CACHE["0"]["has_lyric"])
        finally:
            LIB.CACHE.clear()
            LIB.CACHE.update(old)

    def test_cache_only_entry_after_index_has_lyric(self):
        """索引命中 rec 时也必须按 title, artist 查缓存，不能只看 nhlrc。"""
        self._write_hit("曲A", "歌手A")
        LIB.scan_library(self.dir)
        rows = LIB.scan_library(self.dir)
        target = [r for r in rows if r["stem"].endswith("曲A")]
        self.assertTrue(target)
        self.assertTrue(target[0]["has_lyric"])

    def test_display_artist_format_keeps_query_cache_identity(self):
        audio = self.dir / "MC 몽, 白智英 - New York.mp3"
        audio.write_bytes(b"x")
        cache = lyric_cache.cache_path("New York", "MC 몽,白智英")
        cache.write_text(json.dumps({
            "lrc": "[00:01.00]one\n[00:02.00]two\n[00:03.00]three",
            "name": "New York (平台歌名)", "artist": "MC 몽, 白智英",
        }), encoding="utf-8")
        for _ in range(2):
            rows = LIB.scan_library(self.dir)
            row = next(row for row in rows if row["file"] == str(audio))
            self.assertEqual(row["artist"], "MC 몽,白智英")
            self.assertEqual(row["title"], "New York (平台歌名)")
            self.assertTrue(row["has_lyric"])

    def test_metadata_only_v2_blocks_cache(self):
        audio = self.dir / "歌手A - 曲A.mp3"
        self._write_hit("曲A", "歌手A")
        res = LRF.save_rows(audio, [{"kind": "metadata", "text": "[ar:X]"}])
        self.assertTrue(res.get("ok"))
        self.assertFalse(LRF.store_index({LIB.FP.fingerprint(audio)}).get(LIB.FP.fingerprint(audio), True))
        rows = [r for r in LIB.scan_library(self.dir) if r["stem"].endswith("曲A")]
        self.assertTrue(rows)
        self.assertFalse(rows[0]["has_lyric"])

    def test_empty_nhlrc_is_not_lyric(self):
        audio = self.dir / "歌手A - 曲A.mp3"
        with patch.object(LRF, "LYRICS", self.dir / "lyrics"):
            LRF.store_path(audio).parent.mkdir(parents=True, exist_ok=True)
            LRF.store_path(audio).write_text("", encoding="utf-8")
            rows = [r for r in LIB.scan_library(self.dir) if r["stem"].endswith("曲A")]
        self.assertTrue(rows)
        self.assertFalse(rows[0]["has_lyric"])

    def test_untimed_network_cache_is_not_lyric(self):
        self._write_hit("曲A", "歌手A", "[00:01.00]あ\n[00:02.00]い\n[00:03.00]う")
        # 网络缓存必须带时间轴
        p = lyric_cache.cache_path("曲A", "歌手A")
        import json
        d = json.loads(p.read_text(encoding="utf-8"))
        d["lrc"] = "あ\nい\nう"
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        rows = [r for r in LIB.scan_library(self.dir) if r["stem"].endswith("曲A")]
        self.assertFalse(rows[0]["has_lyric"])

    def test_negative_cache_with_lyrics_is_not_a_hit(self):
        path = lyric_cache.cache_path("曲A", "歌手A")
        path.write_text(json.dumps({
            "miss": True,
            "lrc": "[00:01.00]あ\n[00:02.00]い\n[00:03.00]う",
        }), encoding="utf-8")
        audio = self.dir / "歌手A - 曲A.mp3"
        row = next(r for r in LIB.scan_library(self.dir) if r["file"] == str(audio))
        self.assertFalse(row["has_lyric"])

    def test_scan_picks_up_cached(self):
        self._write_hit("曲A", "歌手A")
        rows = LIB.scan_library(self.dir)
        with_lyric = [r for r in rows if r["has_lyric"]]
        self.assertEqual(len(with_lyric), 1)
        self.assertEqual(with_lyric[0]["title"], "曲A")
        self.assertEqual(len(with_lyric[0]["key"]), 12)
        self.assertEqual(len(with_lyric[0]["uid"]), 12)

    def test_scan_no_folder_uses_music_dirs(self):
        with patch.object(LIB, "music_dirs", return_value=[self.dir]), \
             patch.object(LIB, "load_imports", return_value=[]):
            rows = LIB.scan_library()
        self.assertTrue(rows)
        self.assertTrue(all(str(x["file"]).startswith(str(self.dir)) for x in rows))

    def test_metadata_only_lyrics_counts_as_no_lyric(self):
        """只有作词/作曲的行 → 当没歌词。"""
        self._write_hit("曲A", "歌手A", lrc="[00:00.00-1] 作词 : X")
        rows = [r for r in LIB.scan_library(self.dir) if r["stem"].endswith("曲A")]
        self.assertTrue(rows)
        self.assertFalse(rows[0]["has_lyric"])


if __name__ == "__main__":
    unittest.main()


class TestImportsData(unittest.TestCase):
    def test_malformed_imports_are_discarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "imports.json"
            old = LIB.IMPORTS
            LIB.IMPORTS = path
            try:
                path.write_text('{"audio": "x"}', encoding="utf-8")
                self.assertEqual(LIB.load_imports(), [])
                path.write_text(json.dumps([
                    None, "x", 3,
                    {"audio": 1}, {"audio": ""},
                    {"audio": "/a.mp3", "title": 1, "artist": None},
                    {"audio": "/a.mp3"},
                    {"audio": "/b.mp3", "title": "B", "artist": "X"},
                ]), encoding="utf-8")
                rows = LIB.load_imports()
                self.assertEqual(rows, [
                    {"audio": "/a.mp3", "title": "", "artist": ""},
                    {"audio": "/b.mp3", "title": "B", "artist": "X"},
                ])
            finally:
                LIB.IMPORTS = old

    def test_save_import_recovers_from_malformed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "imports.json"
            old = LIB.IMPORTS
            LIB.IMPORTS = path
            try:
                path.write_text('{"broken": true}', encoding="utf-8")
                LIB.save_import("/a.mp3", "A", "X")
                self.assertEqual(LIB.load_imports(),
                                 [{"audio": "/a.mp3", "title": "A", "artist": "X"}])
            finally:
                LIB.IMPORTS = old


class TestEmptyNhlrcFallback(unittest.TestCase):
    def test_empty_nhlrc_does_not_block_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
            cache = root / "cache"
            cache.mkdir()
            with patch.object(lyric_cache, "CACHE", cache), patch.object(LRF, "LYRICS", root / "lyrics"):
                title, artist = "曲", "歌手"
                p = lyric_cache.cache_path(title, artist)
                p.write_text(json.dumps({"lrc": "[00:01.00]缓存歌词\n[00:02.00]第二句\n[00:03.00]第三句",
                                         "name": title, "artist": artist}), encoding="utf-8")
                uid = LIB.FP.fingerprint(audio)
                sp = LRF.store_path(audio, uid, title, artist)
                sp.parent.mkdir(parents=True, exist_ok=True)
                sp.write_text("", encoding="utf-8")
                doc = H.load(LRF, audio, uid, title, artist)
                self.assertEqual(doc["kind"], "cache")
                self.assertTrue(doc["lines"])


class TestBrokenV2Fallback(unittest.TestCase):
    def test_broken_v2_falls_back_to_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "歌手 - 曲.mp3"; audio.write_bytes(b"audio")
            cache = root / "cache"
            cache.mkdir()
            with patch.object(lyric_cache, "CACHE", cache), patch.object(LRF, "LYRICS", root / "lyrics"):
                title, artist = "曲", "歌手"
                lyric_cache.cache_path(title, artist).write_text(
                    json.dumps({"lrc": "[00:01.00]缓存\n[00:02.00]第二句\n[00:03.00]第三句",
                                "name": title, "artist": artist}), encoding="utf-8")
                uid = LIB.FP.fingerprint(audio)
                sp = LRF.store_path(audio, uid, title, artist)
                sp.parent.mkdir(parents=True, exist_ok=True)
                sp.write_text("x\n#NHLRC 2\n{\"v\":2,\"lines\":[]}\n", encoding="utf-8")
                real_parse = LRF.parse_v2_rows
                def bad_v2(text):
                    if "#NHLRC" in text:
                        raise ValueError("bad")
                    return real_parse(text)
                with patch.object(LRF, "parse_v2_rows", side_effect=bad_v2):
                    doc = LRF.load_rows(audio, uid, title, artist)
                self.assertEqual(doc["kind"], "cache")
                self.assertTrue(doc["rows"])
