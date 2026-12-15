import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestWindowsBuildTooling(unittest.TestCase):
    def test_skip_native_requires_prebuilt_helpers(self):
        source = (ROOT / "packaging" / "build.ps1").read_text("utf-8")
        self.assertIn("[switch] $SkipNative", source)
        self.assertIn("-SkipNative requires prebuilt helpers", source)
        self.assertIn("dist\\native\\momo-audio.exe", source)
        self.assertIn("dist\\native\\momo-media.exe", source)


if __name__ == "__main__":
    unittest.main()
