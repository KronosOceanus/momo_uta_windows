import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestWindowsBuildTooling(unittest.TestCase):
    def test_full_spec_passes_collected_torch_dlls_to_analysis(self):
        source = (ROOT / "packaging" / "windows.spec").read_text("utf-8")
        self.assertIn('binaries += [(str(path), "torch/lib")', source)
        self.assertIn("    binaries=binaries,", source)
        self.assertNotIn("    binaries=[],", source)

    def test_archive_and_checksum_follow_ascii_release_naming(self):
        source = (ROOT / "packaging" / "build.ps1").read_text("utf-8")
        self.assertIn('"momo_uta-$Version-win-x64-$Variant.zip"', source)
        self.assertIn('"momo_uta-$Version-checksums.txt"', source)
        self.assertNotIn("Taoge-", source)
        checker = (ROOT / "scripts" / "check_release_windows.py").read_text("utf-8")
        self.assertIn('f"momo_uta-{version}-win-x64-{variant}.zip"', checker)

    def test_skip_native_requires_prebuilt_helpers(self):
        source = (ROOT / "packaging" / "build.ps1").read_text("utf-8")
        self.assertIn("[switch] $SkipNative", source)
        self.assertIn("-SkipNative requires prebuilt helpers", source)
        self.assertIn("dist\\native\\momo-audio.exe", source)
        self.assertIn("dist\\native\\momo-media.exe", source)


if __name__ == "__main__":
    unittest.main()
