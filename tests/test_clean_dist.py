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

    def test_script_targets_all_previous_package_outputs(self):
        source = SCRIPT.read_text("utf-8")
        self.assertIn("*-checksums.txt", source)
        self.assertIn("*.zip", source)
        self.assertIn("SHA256SUMS.txt", source)
        self.assertIn("VERSIONS.txt", source)
        self.assertIn("Get-ChildItem -LiteralPath $DistRoot -Directory", source)
        self.assertIn("Get-ChildItem -LiteralPath $DistRoot -File", source)

    def test_script_has_dry_run_and_no_dead_variant_selector(self):
        source = SCRIPT.read_text("utf-8")
        self.assertIn("SupportsShouldProcess", source)
        self.assertNotIn("$Variant", source)
        self.assertNotIn("ValidateSet", source)
        self.assertIn("ArchivesOnly", source)


if __name__ == "__main__":
    unittest.main()
