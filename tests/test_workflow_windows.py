import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestWindowsWorkflowModelSmoke(unittest.TestCase):
    def test_full_job_builds_native_helpers_before_tests(self):
        source = (ROOT / ".github" / "workflows" / "windows.yml").read_text("utf-8")
        build = source.index("Build native helpers for integration tests")
        tests = source.index("Run architecture, lint, and test gates")
        self.assertLess(build, tests)
        self.assertIn('"-DCMAKE_POLICY_VERSION_MINIMUM=3.5"', source)
        self.assertIn("cmake --build build/momo-audio-win-ci --config Release", source)
        self.assertIn("torch==2.7.1+cpu torchaudio==2.7.1+cpu", source)
        self.assertIn("name: momo-uta-win-x64-full", source)
        self.assertIn("dist/win64/momo_uta-*-win-x64-full.zip", source)
        self.assertIn("upload a validation candidate, without publishing a GitHub Release", source)
        self.assertIn("full-validation:\n    needs: full", source)
        self.assertNotIn("thin:", source)
        self.assertNotIn("MOMO_FFMPEG", source)

    def test_full_validation_process_helper_propagates_exit_code(self):
        source = (ROOT / ".github" / "workflows" / "windows.yml").read_text("utf-8")
        self.assertIn("packaging/invoke-process.ps1", source)
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        if not powershell:
            self.skipTest("PowerShell is unavailable")
        helper = ROOT / "packaging" / "invoke-process.ps1"
        for expected in (0, 7):
            with self.subTest(expected=expected):
                result = subprocess.run(
                    [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                     str(helper), "-FilePath", "cmd.exe", "-ArgumentList",
                     f"/c exit {expected}"],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
        self.assertIn('"full-validation passed"', source)
        self.assertIn('"commit: $env:GITHUB_SHA"', source)
        self.assertIn('"run_id: $env:GITHUB_RUN_ID"', source)
        self.assertIn('"run_attempt: $env:GITHUB_RUN_ATTEMPT"', source)
        self.assertIn('"artifact: momo-uta-win-x64-full-validation"', source)
        self.assertIn("build/full-validation.txt", source)
        self.assertIn("build/full-smoke.log", source)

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
