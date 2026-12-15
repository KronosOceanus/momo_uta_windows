"""Windows user-data path selection for development and frozen builds."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET


class TestWindowsPaths(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows data paths")
    def test_frozen_data_root_uses_local_appdata_and_preserves_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "local"
            script = (
                "import json,sys; sys.frozen=True; "
                "from momo_yomi.paths import ROOT,DATA; "
                "print(json.dumps([str(ROOT),str(DATA)]))"
            )
            env = os.environ.copy()
            env.pop("MOMO_STATE_HOME", None)
            env.pop("MOMO_HOME", None)
            env.pop("NIHONCO_HOME", None)
            env["LOCALAPPDATA"] = str(local)
            result = subprocess.run([sys.executable, "-c", script], env=env,
                                    capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(result.stdout),
                             [str(local / "momo uta"), str(local / "momo uta" / "data")])

            for key in ("MOMO_HOME", "NIHONCO_HOME"):
                env[key] = str(root / key)
                result = subprocess.run([sys.executable, "-c", script], env=env,
                                        capture_output=True, text=True, check=True)
                self.assertEqual(json.loads(result.stdout)[0], env[key])
                env.pop(key)

    @unittest.skipUnless(os.name == "nt", "Windows filenames")
    def test_save_filename_sanitizes_invalid_and_reserved_names(self):
        from momo_uta_app.__main__ import _safe_windows_filename
        self.assertEqual(_safe_windows_filename("A/B.lrc"), "A_B.lrc")
        self.assertEqual(_safe_windows_filename("CON.live.lrc"), "CON_.live.lrc")
        self.assertEqual(_safe_windows_filename("COM¹.txt"), "COM¹_.txt")
        self.assertEqual(_safe_windows_filename("bad:name<1>.nhlrc"), "bad_name_1_.nhlrc")

    @unittest.skipUnless(os.name == "nt", "Windows long paths")
    def test_long_path_manifest_and_library_scan(self):
        manifest = Path(__file__).resolve().parents[1] / "packaging" / "windows.manifest"
        document = ET.parse(manifest)
        ns = {"ws2": "http://schemas.microsoft.com/SMI/2016/WindowsSettings"}
        setting = document.find(".//ws2:longPathAware", ns)
        self.assertIsNotNone(setting)
        self.assertEqual((setting.text or "").lower(), "true")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deep = root
            for index in range(4):
                deep = deep / (f"segment-{index}-" + "x" * 58)
            audio = deep / "Artist - Long Path.wav"
            try:
                audio.parent.mkdir(parents=True)
                audio.write_bytes(b"a" * 4096)
                audio.stat()
            except OSError as exc:
                self.skipTest(f"Windows LongPathsEnabled is not available: {exc}")
            self.assertGreater(len(str(audio)), 260)

            from momo_player.core import fingerprint as FP, importing, library as LIB
            from momo_player.core import library_index as LI, lrc_files as LRC
            from momo_player.core.lyrics import audio as lyric_audio

            lyric = audio.with_suffix(".lrc")
            lyric.write_text("[00:05.00]君\n[00:10.00]花\n[00:15.00]夜\n", encoding="utf-8-sig")
            with patch.object(LI, "INDEX", root / "library-index.json"), \
                 patch.object(LI, "_data", {}), patch.object(LI, "_dirty", False), \
                 patch.object(FP, "INDEX", root / "fingerprints.json"), \
                 patch.object(FP, "_CACHE", {}), patch.object(FP, "_DIRTY", False), \
                 patch.object(LIB, "IMPORTS", root / "imports.json"), \
                 patch.object(LRC, "LYRICS", deep / "lyrics"), \
                 patch.object(lyric_audio, "audio_duration", return_value=60), \
                 patch.object(LIB.automatic, "get_lrc", return_value={}):
                imported = importing.import_paths([str(audio), str(lyric)], with_lrc=True)
                self.assertEqual(imported["added"], [str(audio)], imported)
                self.assertTrue(LRC.store_path(audio).is_file())
                rows = LIB.scan_library(deep)
                self.assertIn(str(audio), [row["file"] for row in rows])
                LIB.save_import(str(audio), "Long Path", "Artist")
                self.assertEqual(LIB.load_imports()[0]["audio"], str(audio))

    @unittest.skipUnless(os.name == "nt", "Windows data paths")
    def test_development_state_is_outside_checkout_and_resources_stay_in_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "local"
            script = (
                "import json; from momo_yomi import paths; from momo_yomi.config import LOCAL; "
                "print(json.dumps({k:str(getattr(paths,k)) for k in "
                "('SOURCE_ROOT','SOURCE_DATA','STATE_ROOT','STATE_DATA','ROOT','DATA',"
                "'TABLES','CORPUS','CONFIG','EVAL','GOLD','APP_LOCK','CURATED','CACHE',"
                "'LYRICS','VOCALS','SOURCES','TMP')} | {'LOCAL_CONFIG':str(LOCAL)}))"
            )
            env = os.environ.copy()
            for key in ("MOMO_STATE_HOME", "MOMO_HOME", "NIHONCO_HOME"):
                env.pop(key, None)
            env["LOCALAPPDATA"] = str(local)
            result = subprocess.run([sys.executable, "-c", script], env=env,
                                    capture_output=True, text=True, check=True)
            got = json.loads(result.stdout)
            repo = str(Path(__file__).resolve().parents[1])
            self.assertEqual(got["SOURCE_ROOT"], repo)
            self.assertEqual(got["SOURCE_DATA"], str(Path(repo) / "data"))
            self.assertEqual(got["STATE_ROOT"], str(local / "momo uta dev"))
            self.assertEqual(got["STATE_DATA"], str(local / "momo uta dev" / "data"))
            self.assertEqual(got["ROOT"], got["STATE_ROOT"])
            self.assertEqual(got["DATA"], got["STATE_DATA"])
            for name, suffix in (("CURATED", "data/curated"), ("CACHE", "data/cache"),
                                 ("LYRICS", "data/lyrics"), ("VOCALS", "data/vocals"),
                                 ("SOURCES", "data/sources"), ("TMP", "data/tmp"),
                                 ("LOCAL_CONFIG", "data/config.json"),
                                 ("APP_LOCK", "data/app.lock")):
                self.assertEqual(Path(got[name]), Path(got["STATE_ROOT"]) / suffix)
            for name, suffix in (("TABLES", "data/tables"), ("CORPUS", "data/corpus"),
                                 ("CONFIG", "config"), ("EVAL", "eval"),
                                 ("GOLD", "eval/gold")):
                self.assertEqual(Path(got[name]), Path(repo) / suffix)
            self.assertEqual(got["APP_LOCK"], str(local / "momo uta dev" / "data" / "app.lock"))
            self.assertFalse((local / "momo uta dev").exists(),
                             "importing paths must not initialize the development state directory")

    @unittest.skipUnless(os.name == "nt", "Windows state bootstrap")
    def test_bootstrap_seeds_defaults_without_migrating_old_repo_state(self):
        from momo_yomi import paths
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_curated = root / "repo" / "data" / "curated"
            old_lyrics = root / "repo" / "data" / "lyrics" / "old.nhlrc"
            state_data = root / "state" / "data"
            source_curated.mkdir(parents=True)
            old_lyrics.parent.mkdir(parents=True)
            (source_curated / "lyrics_exclude.json").write_text('{"patterns":[]}\n', encoding="utf-8")
            (source_curated / "glossary_lyrics.json").write_text('{}\n', encoding="utf-8")
            (source_curated / "counters.json").write_text('{}\n', encoding="utf-8")
            (source_curated / "playlists.json").write_text('{"lists":[{"id":"old"}]}\n', encoding="utf-8")
            old_lyrics.write_text("user lyric must remain untouched\n", encoding="utf-8")

            with patch.object(paths, "SOURCE_CURATED", source_curated), \
                 patch.object(paths, "CURATED", state_data / "curated"), \
                 patch.object(paths, "CACHE", state_data / "cache"), \
                 patch.object(paths, "LYRICS", state_data / "lyrics"), \
                 patch.object(paths, "VOCALS", state_data / "vocals"), \
                 patch.object(paths, "SOURCES", state_data / "sources"), \
                 patch.object(paths, "TMP", state_data / "tmp"), \
                 patch.object(paths, "STATE_ROOT", root / "state"):
                paths.bootstrap()
                self.assertTrue((state_data / "curated" / "lyrics_exclude.json").is_file())
                self.assertFalse((state_data / "curated" / "playlists.json").exists())
                self.assertEqual(list((state_data / "lyrics").iterdir()), [])
                self.assertEqual(old_lyrics.read_text(encoding="utf-8"),
                                 "user lyric must remain untouched\n")

    @unittest.skipUnless(os.name == "nt", "Windows state override precedence")
    def test_state_override_precedence_and_resource_roots_are_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = (
                "import json; from momo_yomi.paths import SOURCE_ROOT,STATE_ROOT,STATE_DATA; "
                "print(json.dumps([str(SOURCE_ROOT),str(STATE_ROOT),str(STATE_DATA)]))"
            )
            env = os.environ.copy()
            for key in ("MOMO_STATE_HOME", "MOMO_HOME", "NIHONCO_HOME"):
                env.pop(key, None)
            env["LOCALAPPDATA"] = str(root / "local")
            env["MOMO_STATE_HOME"] = str(root / "state")
            env["MOMO_HOME"] = str(root / "momo")
            env["NIHONCO_HOME"] = str(root / "nihonco")
            result = subprocess.run([sys.executable, "-c", script], env=env,
                                    capture_output=True, text=True, check=True)
            source, state, data = json.loads(result.stdout)
            self.assertEqual(Path(source), Path(__file__).resolve().parents[1])
            self.assertEqual(state, str(root / "state"))
            self.assertEqual(data, str(root / "state" / "data"))

            env.pop("MOMO_STATE_HOME")
            result = subprocess.run([sys.executable, "-c", script], env=env,
                                    capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(result.stdout)[1], str(root / "momo"))
    def test_llm_env_file_is_development_only_and_resource_root_bound(self):
        from momo_yomi import llm
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            source.mkdir()
            (source / ".env").write_text("DEEPSEEK_API_KEY=from-source\n", encoding="utf-8")
            with patch.object(llm, "SOURCE_ROOT", source), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch.object(sys, "frozen", False, create=True):
                self.assertEqual(llm.api_key(), "from-source")
                os.environ["DEEPSEEK_API_KEY"] = "from-process"
                self.assertEqual(llm.api_key(), "from-process")

            with patch.object(llm, "SOURCE_ROOT", source), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch.object(sys, "frozen", True, create=True):
                with self.assertRaisesRegex(RuntimeError, "没有 DEEPSEEK_API_KEY"):
                    llm.api_key()



if __name__ == "__main__":
    unittest.main()
