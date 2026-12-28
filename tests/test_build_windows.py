import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestWindowsBuildTooling(unittest.TestCase):
    def test_full_spec_passes_collected_torch_dlls_to_analysis(self):
        source = (ROOT / "packaging" / "windows.spec").read_text("utf-8")
        self.assertIn('binaries += [(str(path), "torch/lib")', source)
        self.assertIn("    binaries=binaries,", source)
        self.assertNotIn("    binaries=[],", source)

    def test_windows_build_is_full_only(self):
        spec = (ROOT / "packaging" / "windows.spec").read_text("utf-8")
        build = (ROOT / "packaging" / "build.ps1").read_text("utf-8")
        checker = (ROOT / "scripts" / "check_release_windows.py").read_text("utf-8")
        self.assertIn('VARIANT = os.environ.get("MOMO_VARIANT", "full")', spec)
        self.assertIn('assert VARIANT == "full"', spec)
        self.assertIn("[ValidateSet('full')]", build)
        self.assertIn("[string] $Variant = 'full'", build)
        self.assertIn('os.environ.get("MOMO_VARIANT", "full")', checker)
        self.assertIn('if variant != "full"', checker)
        self.assertNotIn('"thin"', spec)
        self.assertIn("[switch] $AllowDirty", build)
        self.assertIn("git status --porcelain=v1 --untracked-files=all", build)
        self.assertIn("Refusing release build from a dirty worktree", build)
        self.assertIn("build_tree_clean = $BuildTreeClean", build)
        self.assertIn("build_commit = $GitCommit", build)
        self.assertIn("full 40-character commit", checker)
        self.assertIn("TORCHAUDIO_FFMPEG_NATIVE", checker)

    def test_archive_and_checksum_follow_ascii_release_naming(self):
        source = (ROOT / "packaging" / "build.ps1").read_text("utf-8")
        self.assertIn('"momo_uta-$Version-win-x64-$Variant.zip"', source)
        self.assertIn('"momo_uta-$Version-checksums.txt"', source)
        self.assertNotIn("Taoge-", source)
        checker = (ROOT / "scripts" / "check_release_windows.py").read_text("utf-8")
        self.assertIn('f"momo_uta-{version}-win-x64-{variant}.zip"', checker)

    def test_release_includes_demo_driver_and_ffmpeg_defense(self):
        spec = (ROOT / "packaging" / "windows.spec").read_text("utf-8")
        self.assertIn('"demo_driver.js"), "momo_uta_app")', spec)
        self.assertIn('"torchaudio.lib._torchaudio_ffmpeg"', spec)
        self.assertIn('"torchaudio.lib.libtorchaudio_ffmpeg"', spec)
        checker = (ROOT / "scripts" / "check_release_windows.py").read_text("utf-8")
        self.assertIn('"_internal" / "momo_uta_app" / "demo_driver.js"', checker)
        self.assertIn('_internal/momo_uta_app/demo_driver.js', checker)

    def test_full_validation_runs_frozen_demucs_import_gate(self):
        workflow = (ROOT / ".github" / "workflows" / "windows.yml").read_text("utf-8")
        self.assertIn("packaging/invoke-process.ps1", workflow)
        self.assertIn("-ArgumentList @('--momo-demucs', '--help')", workflow)
        self.assertLess(workflow.index("packaging/invoke-process.ps1"),
                        workflow.index("check_full_smoke_windows.py"))

    def test_obsolete_macos_packaging_entry_points_are_removed(self):
        for relative in (
                "packaging/build.sh", "packaging/dmg.sh", "packaging/momo_uta.spec",
                "packaging/entitlements.plist", "packaging/rosetta-bin/lipo",
                "packaging/rosetta-bin/install_name_tool", "packaging/licenses/ffmpeg-GPLv3.txt"):
            with self.subTest(relative=relative):
                self.assertFalse((ROOT / relative).exists())

    def test_skip_native_requires_prebuilt_helpers(self):
        source = (ROOT / "packaging" / "build.ps1").read_text("utf-8")
        self.assertIn("[switch] $SkipNative", source)
        self.assertIn("-SkipNative requires prebuilt helpers", source)
        self.assertIn("dist\\native\\momo-audio.exe", source)
        self.assertIn("dist\\native\\momo-media.exe", source)

    def test_build_cleans_previous_package_outputs_after_success(self):
        source = (ROOT / "packaging" / "build.ps1").read_text("utf-8")
        self.assertIn("Clean previous package outputs", source)
        self.assertIn("Refusing to clean path outside dist\\win64", source)
        self.assertIn("$Item.Name -like '*.zip'", source)
        self.assertIn("$Item.Name -like '*-checksums.txt'", source)
        self.assertIn("$Item.Name -eq 'SHA256SUMS.txt'", source)
        self.assertIn("if ($Item.Name -eq $Variant) { continue }", source)
        self.assertGreater(source.index("Clean previous package outputs"),
                           source.index("Archive creation failed"))



if __name__ == "__main__":
    unittest.main()
