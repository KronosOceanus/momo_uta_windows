import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "packaging" / "clean-dist.ps1"


class TestCleanDist(unittest.TestCase):
    def test_script_has_containment_and_protected_paths(self):
        source = SCRIPT.read_text("utf-8")
        self.assertIn("GetFullPath", source)
        self.assertIn("outside checkout", source)
        self.assertIn("native helper", source)
        self.assertIn("build/", source)
        self.assertIn("model caches", source)

    def test_script_supports_dry_run_and_explicit_variants(self):
        source = SCRIPT.read_text("utf-8")
        self.assertIn("SupportsShouldProcess", source)
        self.assertIn("ValidateSet('thin','full','all')", source)
        self.assertIn("ArchivesOnly", source)


if __name__ == "__main__":
    unittest.main()
