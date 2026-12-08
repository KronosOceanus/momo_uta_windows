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
    def test_development_root_is_not_redirected_by_local_appdata(self):
        from momo_yomi import paths
        self.assertFalse(paths._FROZEN)
        self.assertEqual(paths.ROOT, paths._DEV_ROOT)


if __name__ == "__main__":
    unittest.main()
