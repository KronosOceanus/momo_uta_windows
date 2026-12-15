import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestWindowsWorkflowModelSmoke(unittest.TestCase):
    def test_thin_job_builds_native_helpers_before_tests(self):
        source = (ROOT / ".github" / "workflows" / "windows.yml").read_text("utf-8")
        build = source.index("Build native helpers for integration tests")
        tests = source.index("Run architecture, lint, and test gates")
        self.assertLess(build, tests)
        self.assertIn('"-DCMAKE_POLICY_VERSION_MINIMUM=3.5"', source)
        self.assertIn("cmake --build build/momo-audio-win-ci --config Release", source)

    def test_full_validation_prepares_cache_and_uses_current_cli(self):
        source = (ROOT / ".github" / "workflows" / "windows.yml").read_text("utf-8")
        smoke = (ROOT / "scripts" / "check_full_smoke_windows.py").read_text("utf-8")
        self.assertIn("Prepare hot model cache", source)
        self.assertIn("hf_hub_download", source)
        self.assertIn("--cache build/full-model-cache", source)
        self.assertNotIn("--repo dist/win64/full", source)
        self.assertIn('add_argument("--cache", type=Path, required=True', smoke)
        self.assertIn("name: momo-uta-win-x64-full", source)
        self.assertIn("dist/win64/momo_uta-*-win-x64-full.zip", source)
        self.assertIn("dist/win64/momo_uta-*-checksums.txt", source)
        self.assertNotIn("Taoge-", source)


if __name__ == "__main__":
    unittest.main()
