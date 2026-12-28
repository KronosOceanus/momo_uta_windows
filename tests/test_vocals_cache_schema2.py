"""Schema-2 vocals cache safety and lifecycle regressions."""
import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import vocals


GEN_A = "0123456789abcdef01234567"
GEN_B = "abcdef0123456789abcdef01"


class TestSchema2Cache(unittest.TestCase):
    def make_ready(self, root: Path, uid: str, generation: str = GEN_A,
                   *, used: int = 5, legacy: bool = False) -> dict:
        directory = root / uid
        directory.mkdir(parents=True, exist_ok=True)
        vocal_name = f"vocals-{generation}.wav"
        accompaniment_name = f"accompaniment-{generation}.wav"
        (directory / vocal_name).write_bytes(b"vocal stem")
        (directory / accompaniment_name).write_bytes(b"accompaniment stem")
        metadata = {
            "schema": 2,
            "cache_generation": generation,
            "model": vocals.MODEL,
            "created": used,
            "last_used": used,
            "duration": 10.0,
            "ratio": 0.5,
            "has_vocals": True,
            "has_accompaniment": True,
            "files": {"vocals": vocal_name, "accompaniment": accompaniment_name},
            "accompaniment": {"format": "wav", "sample_rate": 44_100, "channels": 2},
        }
        (directory / "meta.json").write_text(json.dumps(metadata), encoding="utf-8")
        if legacy:
            (directory / "vocals.wav").write_bytes(b"legacy, do not touch")
        return metadata

    def test_schema2_status_requires_complete_pair_and_reports_accompaniment(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vocals, "VOCALS", Path(tmp)):
            metadata = self.make_ready(Path(tmp), "ready")
            result = vocals.status("ready")
            self.assertEqual(result["state"], "done")
            self.assertTrue(result["has_vocals"])
            self.assertTrue(result["has_accompaniment"])
            self.assertEqual(vocals.cache_state("ready"), "ready")
            (Path(tmp) / "ready" / metadata["files"]["accompaniment"]).unlink()
            self.assertEqual(vocals.status("ready")["cache_state"], "invalid")

    def test_legacy_fixed_name_is_not_read_or_removed_by_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vocals, "VOCALS", Path(tmp)), \
             patch.object(vocals, "_states", {}):
            directory = Path(tmp) / "legacy"
            directory.mkdir()
            legacy = directory / "vocals.wav"
            legacy.write_bytes(b"old cache")
            (directory / "meta.json").write_text(
                '{"model":"htdemucs","has_vocals":true}', encoding="utf-8")
            self.assertEqual(vocals.status("legacy")["state"], "none")
            self.assertEqual(vocals.cache_state("legacy"), "invalid")
            vocals.cleanup(protected={"legacy"})
            self.assertTrue(legacy.is_file())

    def test_schema2_pure_music_is_valid_meta_only_cache(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vocals, "VOCALS", Path(tmp)):
            directory = Path(tmp) / "pure"
            directory.mkdir()
            metadata = {"schema": 2, "cache_generation": GEN_A, "model": vocals.MODEL,
                        "has_vocals": False, "has_accompaniment": False, "files": {},
                        "created": 1, "last_used": 1}
            (directory / "meta.json").write_text(json.dumps(metadata), encoding="utf-8")
            self.assertEqual(vocals.cache_state("pure"), "pure")
            result = vocals.status("pure")
            self.assertEqual(result["state"], "done")
            self.assertFalse(result["has_vocals"])
            self.assertFalse(result["has_accompaniment"])
            self.assertFalse(list(directory.glob("*.wav")))

    def test_path_escape_and_damaged_manifest_are_invalid(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vocals, "VOCALS", Path(tmp)):
            self.assertEqual(vocals.cache_state("../outside"), "none")
            directory = Path(tmp) / "damaged"
            directory.mkdir()
            (directory / "meta.json").write_text("{bad json", encoding="utf-8")
            self.assertEqual(vocals.cache_state("damaged"), "invalid")
            self.assertEqual(vocals.status("damaged")["cache_state"], "invalid")

    def test_cleanup_preserves_malformed_schema2_for_manual_repair(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vocals, "VOCALS", Path(tmp)), \
             patch.object(vocals, "TMP_ROOT", Path(tmp) / "tmp"), \
             patch.object(vocals, "_states", {}):
            directory = Path(tmp) / "damaged-schema2"
            directory.mkdir()
            (directory / "meta.json").write_text(
                json.dumps({"schema": 2, "cache_generation": "bad", "files": {}}),
                encoding="utf-8")
            generation_file = directory / f"vocals-{GEN_A}.wav"
            generation_file.write_bytes(b"keep for manual repair")
            vocals.cleanup(protected={"damaged-schema2"})
            self.assertTrue((directory / "meta.json").is_file())
            self.assertTrue(generation_file.is_file())

    def test_cleanup_removes_only_orphan_generation_and_preserves_legacy_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vocals, "VOCALS", Path(tmp)), \
             patch.object(vocals, "TMP_ROOT", Path(tmp) / "tmp"), \
             patch.object(vocals, "_states", {}):
            directory = Path(tmp) / "song"
            metadata = self.make_ready(Path(tmp), "song", legacy=True)
            orphan_vocal = directory / f"vocals-{GEN_B}.wav"
            orphan_accompaniment = directory / f"accompaniment-{GEN_B}.wav"
            orphan_vocal.write_bytes(b"orphan")
            orphan_accompaniment.write_bytes(b"orphan")
            vocals.cleanup(protected={"song"})
            self.assertTrue((directory / metadata["files"]["vocals"]).is_file())
            self.assertTrue((directory / metadata["files"]["accompaniment"]).is_file())
            self.assertTrue((directory / "vocals.wav").is_file())
            self.assertFalse(orphan_vocal.exists())
            self.assertFalse(orphan_accompaniment.exists())

    def test_touch_uses_generation_cas(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vocals, "VOCALS", Path(tmp)):
            directory = Path(tmp) / "song"
            old = self.make_ready(Path(tmp), "song", GEN_A, used=1)
            new = self.make_ready(Path(tmp), "song", GEN_B, used=77)
            vocals._touch("song", old)
            saved = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["cache_generation"], GEN_B)
            self.assertEqual(saved["last_used"], 77)
            self.assertEqual(new["cache_generation"], saved["cache_generation"])

    def test_publish_failure_rolls_back_new_pair_without_touching_old(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vocals, "VOCALS", Path(tmp)):
            root = Path(tmp)
            directory = root / "song"
            old = self.make_ready(root, "song")
            staged_vocals = root / "staged-vocals.wav"
            staged_accompaniment = root / "staged-accompaniment.wav"
            staged_vocals.write_bytes(b"new vocal")
            staged_accompaniment.write_bytes(b"new accompaniment")
            new = {**old, "cache_generation": GEN_B,
                   "files": {"vocals": f"vocals-{GEN_B}.wav",
                             "accompaniment": f"accompaniment-{GEN_B}.wav"}}
            real_write = vocals.FS.atomic_write_json

            def fail_meta(path, value, **kwargs):
                raise OSError("injected metadata commit failure")

            with patch.object(vocals.FS, "atomic_write_json", side_effect=fail_meta):
                with self.assertRaisesRegex(OSError, "metadata commit failure"):
                    vocals._publish(directory, directory / "meta.json",
                                    {"vocals": staged_vocals,
                                     "accompaniment": staged_accompaniment}, new)
            saved = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["cache_generation"], GEN_A)
            self.assertTrue((directory / old["files"]["vocals"]).is_file())
            self.assertTrue((directory / old["files"]["accompaniment"]).is_file())
            self.assertFalse((directory / f"vocals-{GEN_B}.wav").exists())
            self.assertFalse((directory / f"accompaniment-{GEN_B}.wav").exists())
            self.assertTrue(staged_vocals.exists() is False)
            self.assertTrue(staged_accompaniment.exists() is False)
            self.assertTrue(callable(real_write))

    def test_failed_final_accompaniment_probe_does_not_publish_any_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "audio.wav"
            source.write_bytes(b"test input")
            probes = iter((
                {"duration": 1.0, "sampleRate": 44_100, "channels": 2},
                {"duration": 1.0, "sampleRate": 44_100, "channels": 2},
                {"duration": 1.0, "sampleRate": 48_000, "channels": 2},
            ))

            def fake_demucs(command, **_kwargs):
                output = Path(command[command.index("-o") + 1]) / "model" / "song"
                output.mkdir(parents=True)
                (output / "vocals.wav").write_bytes(b"raw vocals" * 10)
                (output / "no_vocals.wav").write_bytes(b"raw accompaniment" * 10)
                return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

            def fake_wav(_source, target, **_kwargs):
                Path(target).write_bytes(b"demucs input" * 10)

            with patch.object(vocals, "VOCALS", root / "vocals"), \
                 patch.object(vocals, "TMP_ROOT", root / "tmp"), \
                 patch.object(vocals, "installed", return_value=True), \
                 patch.object(vocals, "_demucs_cmd", return_value=["demucs"]), \
                 patch.object(vocals, "_model_env", return_value={}), \
                 patch.object(vocals, "wait_model_prefetch"), \
                 patch.object(vocals.MEDIA, "probe", side_effect=lambda *_a, **_k: next(probes)), \
                 patch.object(vocals.MEDIA, "to_wav", side_effect=fake_wav), \
                                  patch.object(vocals, "_run_process", side_effect=fake_demucs), \
                 patch.object(vocals, "analyze", return_value={
                     "duration": 1, "ratio": 0.5, "floor": 0, "threshold": 0
                 }):
                with self.assertRaises(vocals.SeparationMediaError) as error:
                    vocals._separate("bad-final-format", str(source))
            self.assertEqual(error.exception.code, "output_failed")
            directory = root / "vocals" / "bad-final-format"
            self.assertFalse((directory / "meta.json").exists())
            self.assertFalse(list(directory.glob("*-*.wav")))

    def test_helper_decode_error_code_survives_mapping(self):
        error = vocals.MEDIA.MediaError("decode_failed", "bad media")
        with self.assertRaises(vocals.SeparationMediaError) as raised:
            vocals._raise_media_error(error)
        self.assertEqual(raised.exception.code, "decode_failed")

    def test_cleanup_uses_explicit_eight_gib_default_when_config_key_is_missing(self):
        self.assertEqual(vocals.DEFAULT_MAX_BYTES, 8 * 1024 ** 3)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vocals"
            with patch.object(vocals, "VOCALS", root), \
                 patch.object(vocals, "TMP_ROOT", Path(tmp) / "temp"), \
                 patch.object(vocals, "_states", {}), \
                 patch.object(vocals, "VC", {}), \
                 patch.object(vocals, "DEFAULT_MAX_BYTES", 1):
                self.make_ready(root, "over-limit")
                result = vocals.cleanup()
            self.assertIn("over-limit", result["removed"])
            self.assertFalse((root / "over-limit").exists())

    def test_cleanup_evicts_unprotected_cache_before_older_protected_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            protected = self.make_ready(root, "protected", used=1)
            unprotected = self.make_ready(root, "unprotected", used=100)
            protected_dir = root / "protected"
            protected_size = sum(path.stat().st_size for path in protected_dir.rglob("*"))
            self.assertTrue(protected)
            self.assertTrue(unprotected)
            with patch.object(vocals, "VOCALS", root), \
                 patch.object(vocals, "TMP_ROOT", Path(tmp) / "temp"), \
                 patch.object(vocals, "_states", {}):
                result = vocals.cleanup(protected={"protected"}, max_bytes=protected_size)
            self.assertIn("unprotected", result["removed"])
            self.assertNotIn("protected", result["removed"])
            self.assertTrue((protected_dir / "meta.json").is_file())
            self.assertFalse((root / "unprotected").exists())

    def test_cleanup_holds_lock_against_new_ensure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vocals"
            root.mkdir()
            entered, release, enqueued = threading.Event(), threading.Event(), threading.Event()
            original_iterdir = Path.iterdir
            q = queue.Queue()

            def blocked_iterdir(path):
                if path == root:
                    entered.set()
                    release.wait(2)
                return original_iterdir(path)

            with patch.object(vocals, "VOCALS", root), \
                 patch.object(vocals, "TMP_ROOT", Path(tmp) / "tmp"), \
                 patch.object(vocals, "_states", {}), \
                 patch.object(vocals, "_queue", q), \
                 patch.object(vocals, "_start_worker"), \
                 patch.object(Path, "iterdir", blocked_iterdir):
                cleaner = threading.Thread(target=vocals.cleanup)
                cleaner.start()
                self.assertTrue(entered.wait(1))

                def enqueue():
                    vocals.ensure("after-cleanup", "audio")
                    enqueued.set()

                worker = threading.Thread(target=enqueue)
                worker.start()
                self.assertFalse(enqueued.wait(0.05))
                release.set()
                cleaner.join(2)
                worker.join(2)
                self.assertTrue(enqueued.is_set())
                self.assertEqual(vocals.status("after-cleanup")["state"], "queued")


if __name__ == "__main__":
    unittest.main()
