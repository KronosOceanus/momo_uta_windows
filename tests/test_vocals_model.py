"""Background model preparation stays non-blocking and uses app-owned caches."""
import builtins
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import vocals
from momo_player.http.routes import H


class TestVocalModelPrefetch(unittest.TestCase):
    def setUp(self):
        with vocals._MODEL_LOCK:
            vocals._MODEL_STATUS.update(state="idle", error=None, updated=0)
            vocals._MODEL_THREAD = None
            vocals._MODEL_EVENT.set()

    def test_unavailable_backend_is_a_noop(self):
        with patch.object(vocals, "_model_prefetch_supported", return_value=False):
            result = vocals.start_model_prefetch()
        self.assertEqual(result["state"], "unavailable")
        self.assertTrue(vocals._MODEL_EVENT.is_set())

    def test_status_includes_capability_and_model_state_without_demucs_import(self):
        with patch.object(vocals, "installed", return_value=False):
            result = vocals.model_prefetch_status()
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], "no_demucs")
        self.assertEqual(result["modelState"], result["state"])

    def test_model_endpoint_never_imports_demucs_or_torch(self):
        original_import = builtins.__import__

        def guarded_import(name, *args, **kwargs):
            if name.split(".", 1)[0] in {"demucs", "torch"}:
                raise AssertionError(f"unexpected heavy import: {name}")
            return original_import(name, *args, **kwargs)

        class Handler:
            result = None

            def _json(self, value):
                self.result = value
                return value

        handler = Handler()
        with patch.object(vocals, "installed", return_value=False), \
             patch("builtins.__import__", side_effect=guarded_import):
            result = H._get_vocals_model(handler)
        self.assertEqual(result["reason"], "no_demucs")
        self.assertEqual(handler.result, result)

    def test_cached_model_becomes_ready_without_download(self):
        with patch.object(vocals, "_model_prefetch_supported", return_value=True), \
             patch.object(vocals, "_model_cached", return_value=True), \
             patch.object(vocals, "_download_model") as download, \
             patch.object(vocals, "_model_env"):
            vocals.start_model_prefetch()
            self.assertTrue(vocals._MODEL_EVENT.wait(2))
            result = vocals.model_prefetch_status()
        self.assertEqual(result["state"], "ready")
        download.assert_not_called()

    def test_download_failure_is_reported_without_blocking(self):
        entered, release = threading.Event(), threading.Event()

        def download():
            entered.set()
            release.wait(2)
            raise RuntimeError("offline")

        with patch.object(vocals, "_model_prefetch_supported", return_value=True), \
             patch.object(vocals, "_model_cached", return_value=False), \
             patch.object(vocals, "_download_model", side_effect=download), \
             patch.object(vocals, "_model_env"):
            vocals.start_model_prefetch()
            self.assertTrue(entered.wait(2))
            self.assertEqual(vocals.model_prefetch_status()["state"], "downloading")
            release.set()
            self.assertTrue(vocals._MODEL_EVENT.wait(2))
        result = vocals.model_prefetch_status()
        self.assertEqual(result["state"], "failed")
        self.assertIn("offline", result["error"])

    def test_wait_has_timeout(self):
        vocals._MODEL_EVENT.clear()
        try:
            with self.assertRaises(vocals.SeparationTimeout):
                vocals.wait_model_prefetch(timeout=0.01)
        finally:
            vocals._MODEL_EVENT.set()

    def test_successful_use_clears_stale_prefetch_failure(self):
        vocals._model_set_state("failed", error="offline")
        vocals._model_mark_ready_after_use()
        result = vocals.model_prefetch_status()
        self.assertEqual(result["state"], "ready")
        self.assertIsNone(result["error"])

    def test_model_cache_environment_is_app_owned(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(vocals, "CACHE", Path(tmp) / "cache"), \
                 patch.dict(vocals.os.environ, {"TORCH_HOME": "old"}, clear=True):
                env = vocals._model_env()
            self.assertEqual(env["TORCH_HOME"], str(Path(tmp) / "cache" / "torch"))
            self.assertEqual(env["HF_HOME"], str(Path(tmp) / "cache" / "huggingface"))
            self.assertEqual(env["HF_HUB_CACHE"], str(Path(tmp) / "cache" / "huggingface" / "hub"))
            self.assertTrue((Path(tmp) / "cache" / "torch").is_dir())
            self.assertTrue((Path(tmp) / "cache" / "huggingface" / "hub").is_dir())


if __name__ == "__main__":
    unittest.main()
