import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestWindowsWorkflowModelSmoke(unittest.TestCase):
    def test_full_validation_prepares_cache_and_uses_current_cli(self):
        source = (ROOT / ".github" / "workflows" / "windows.yml").read_text("utf-8")
        smoke = (ROOT / "scripts" / "check_full_smoke_windows.py").read_text("utf-8")
        self.assertIn("Prepare hot model cache", source)
        self.assertIn("hf_hub_download", source)
        self.assertIn("--cache build/full-model-cache", source)
        self.assertNotIn("--repo dist/win64/full", source)
        self.assertIn('add_argument("--cache", type=Path, required=True', smoke)


if __name__ == "__main__":
    unittest.main()
