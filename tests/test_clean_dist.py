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

    def test_script_only_targets_current_version_outputs(self):
        source = SCRIPT.read_text("utf-8")
        self.assertIn("$CurrentArchive = \"momo_uta-$Version-win-x64-full.zip\"", source)
        self.assertIn("$CurrentChecksums = \"momo_uta-$Version-checksums.txt\"", source)
        self.assertNotIn("momo_uta-*-checksums.txt", source)
        self.assertNotIn("$targets.Add((Join-Path $DistRoot 'VERSIONS.txt'))", source)
        self.assertIn("VERSIONS.txt is retained", source)
        self.assertNotIn("-Filter '*.zip'", source)

    def test_script_has_dry_run_and_no_dead_variant_selector(self):
        source = SCRIPT.read_text("utf-8")
        self.assertIn("SupportsShouldProcess", source)
        self.assertNotIn("$Variant", source)
        self.assertNotIn("ValidateSet", source)
        self.assertIn("ArchivesOnly", source)
        self.assertIn("momo-uta-full", source)


if __name__ == "__main__":
    unittest.main()
