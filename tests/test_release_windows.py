from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_release_windows as release  # noqa: E402
import guard_release_windows as guard  # noqa: E402


class TestWindowsReleaseSidecars(unittest.TestCase):
    def test_matching_checksum_and_versions_bind_exact_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "momo_uta-1.7.0-win-x64-full.zip"
            archive.write_bytes(b"synthetic archive bytes")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            checksums = root / "momo_uta-1.7.0-checksums.txt"
            checksums.write_text(f"{digest}  {archive.name}\n", encoding="ascii")
            versions = root / "VERSIONS.txt"
            versions.write_text(
                f"Momo uta Windows x64 build\nversion: 1.7.0\nvariant: full\n"
                f"commit: {'a' * 40}\narchive: {digest}  {archive.name}\n", encoding="utf-8")
            release.validate_release_sidecars(
                archive, checksums, versions, "1.7.0", "full", "a" * 40)

    def test_stale_or_missing_release_sidecars_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "momo_uta-1.7.0-win-x64-full.zip"
            archive.write_bytes(b"current bytes")
            checksums = root / "momo_uta-1.7.0-checksums.txt"
            versions = root / "VERSIONS.txt"
            with self.assertRaisesRegex(ValueError, "missing checksum"):
                release.validate_release_sidecars(archive, checksums, versions, "1.7.0", "full")
            checksums.write_text(f"{'0' * 64}  {archive.name}\n", encoding="ascii")
            versions.write_text("version: 1.6.22\nvariant: thin\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "checksum file"):
                release.validate_release_sidecars(archive, checksums, versions, "1.7.0", "full")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            checksums.write_text(f"{digest}  {archive.name}\n", encoding="ascii")
            with self.assertRaisesRegex(ValueError, "VERSIONS.txt"):
                release.validate_release_sidecars(archive, checksums, versions, "1.7.0", "full")


class TestWindowsReleaseFfmpegDenylist(unittest.TestCase):
    def test_case_insensitive_root_and_nested_binary_names(self):
        for name in ("ffmpeg.exe", "FFMPEG.EXE", "native/FFprobe.exe", "_internal/x/FfPlay.EXE",
                     "licenses/ffmpeg-GPLv3.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.assert_no_ffmpeg_payload([name])

    def test_common_ffmpeg_dlls_are_rejected(self):
        for name in ("avcodec-61.dll", "AVFORMAT-61.DLL", "libavutil.dll",
                     "plugins/swresample-5.dll", "postproc-58.dll"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.assert_no_ffmpeg_payload([name])

    def test_unrelated_files_are_allowed(self):
        release.assert_no_ffmpeg_payload([
            "momo-uta-full.exe", "native/momo-media.exe", "_internal/torch/lib/torch_cpu.dll",
            "_internal/momo_player/static/index.html",
            "_internal/torchaudio/_backend/ffmpeg.py",
        ])

    def test_torchaudio_native_ffmpeg_extensions_are_rejected(self):
        for name in ("_internal/torchaudio/lib/_torchaudio_ffmpeg.pyd",
                     "_internal/torchaudio/lib/libtorchaudio_ffmpeg.dll",
                     "_internal/torchaudio/lib/libtorchaudio_ffmpeg6.dll",
                     "_internal/torchaudio/lib/_torchaudio_ffmpeg4.pyd",
                     "_internal/torchaudio/lib/_torio_ffmpeg6.pyd",
                     "_internal/torchaudio/lib/libtorio_ffmpeg6.pyd",
                     "TORCHAUDIO/LIB/_TORCHAUDIO_FFMPEG.DLL"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.assert_no_ffmpeg_payload([name])

    def test_exact_torio_wheel_filenames_are_rejected(self):
        for filename in ("_torio_ffmpeg6.pyd", "libtorio_ffmpeg6.pyd"):
            with self.subTest(filename=filename):
                self.assertTrue(release.is_forbidden_ffmpeg_member(filename))

    def test_model_checkpoint_payloads_are_rejected(self):
        for name in ("_internal/models/htdemucs/weights.th",
                     "_internal/models/htdemucs/model.safetensors",
                     "models/anything.bin", "momo-uta-full/models/anything.bin"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.assert_no_model_payload([name])

    def test_model_free_package_members_are_allowed(self):
        release.assert_no_model_payload([
            "momo-uta-full.exe", "_internal/torch/lib/torch_cpu.dll",
            "_internal/demucs/repo.py", "_internal/momo_player/static/index.html",
            "_internal/torchaudio/models/conformer.py",
            "momo-uta-full/_internal/torchaudio/models/rnnt.py",
        ])
        release.assert_no_ffmpeg_payload([
            "momo-uta-full.exe", "_internal/torch/lib/torch_cpu.dll",
            "_internal/demucs/repo.py", "_internal/momo_player/static/index.html",
        ])

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "package.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("momo-uta-full/momo-uta-full.exe", b"app")
                package.writestr("momo-uta-full/_internal/bin/AVCODEC-61.DLL", b"forbidden")
            with zipfile.ZipFile(archive) as package:
                with self.assertRaises(ValueError):
                    release.assert_no_ffmpeg_payload(package.namelist())


class TestWindowsFullOnlyReleaseChecker(unittest.TestCase):
    def test_clean_full_provenance_requires_matching_commit(self):
        commit = "a" * 40
        with patch.object(release, "current_git_commit", return_value=commit), \
             patch.object(release, "current_git_tree_clean", return_value=True):
            release.validate_provenance({
                "build_commit": commit,
                "build_tree_clean": True,
                "build_dirty": False,
            })

    def test_dirty_or_short_provenance_fails_closed(self):
        for info in (
                {"build_commit": "a" * 7, "build_tree_clean": True, "build_dirty": False},
                {"build_commit": "a" * 40, "build_tree_clean": False, "build_dirty": True},
                {"build_commit": "a" * 40, "build_tree_clean": True, "build_dirty": True},
        ):
            with self.subTest(info=info), self.assertRaises(ValueError):
                release.validate_provenance(info)

    def test_validate_tree_refuses_thin_direct_calls(self):
        with self.assertRaisesRegex(ValueError, "only full"):
            release.validate_tree(Path("not-a-package"), "thin")

    def test_thin_override_is_refused(self):
        with patch.dict(os.environ, {"MOMO_VARIANT": "thin"}):
            with self.assertRaisesRegex(SystemExit, "only MOMO_VARIANT=full"):
                release.main()


class TestWindowsDemoReleaseAssets(unittest.TestCase):
    def test_frozen_demo_driver_is_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            with self.assertRaisesRegex(ValueError, "demo_driver.js"):
                release.assert_demo_driver(app)
            driver = app / "_internal" / "momo_uta_app" / "demo_driver.js"
            driver.parent.mkdir(parents=True)
            driver.write_text("// demo driver", encoding="utf-8")
            release.assert_demo_driver(app)


class TestWindowsReleaseGuard(unittest.TestCase):
    def setUp(self):
        self.auth = patch.object(guard, "_github_token", return_value="test-token")
        self.auth.start()

    def tearDown(self):
        self.auth.stop()

    def test_missing_authentication_fails_closed(self):
        with patch.object(guard, "_github_token", return_value=None), \
             patch.object(guard, "_git_tag_exists") as git_check:
            with self.assertRaisesRegex(RuntimeError, "authentication required"):
                guard.guard_release("v1.7.0-win", "owner/repo")
        git_check.assert_not_called()

    def test_existing_remote_tag_is_refused_before_api_access(self):
        with patch.object(guard, "_git_tag_exists", return_value=True), \
             patch.object(guard, "_api_request") as api:
            with self.assertRaisesRegex(RuntimeError, "already exists"):
                guard.guard_release("v1.7.0-win", "owner/repo")
        api.assert_not_called()

    def test_existing_draft_or_published_release_is_refused(self):
        for draft in (True, False):
            with self.subTest(draft=draft), \
                 patch.object(guard, "_git_tag_exists", return_value=False), \
                 patch.object(guard, "_api_request", side_effect=[
                     ({"full_name": "owner/repo", "private": False, "visibility": "public"}, ""),
                     ([{"draft": draft, "tag_name": "v1.7.0-win"}], ""),
                 ]):
                with self.assertRaisesRegex(RuntimeError, "already has a"):
                    guard.guard_release("v1.7.0-win", "owner/repo")

    def test_untagged_historical_drafts_warn_without_blocking(self):
        with patch.object(guard, "_git_tag_exists", return_value=False), \
             patch.object(guard, "_api_request", side_effect=[
                 ({"full_name": "owner/repo", "private": False, "visibility": "public"}, ""),
                 ([{"draft": True, "tag_name": "untagged-abc", "name": "old draft"},
                   {"draft": True, "name": "missing tag draft"},
                   {"draft": False, "name": "published without tag"}], ""),
             ]):
            warnings = guard.guard_release("v1.7.0-win", "owner/repo")
        self.assertEqual(len(warnings), 2)
        self.assertTrue(any("old draft" in item for item in warnings))
        self.assertTrue(any("missing tag draft" in item for item in warnings))
        self.assertFalse(any("published without tag" in item for item in warnings))

    def test_untagged_draft_on_later_release_page_warns_without_blocking(self):
        next_page = "https://api.github.com/repos/owner/repo/releases?per_page=100&page=2"
        with patch.object(guard, "_git_tag_exists", return_value=False), \
             patch.object(guard, "_api_request", side_effect=[
                 ({"full_name": "owner/repo", "private": False, "visibility": "public"}, ""),
                 ([{"draft": True, "tag_name": "v1.6.22-win", "name": "tagged old draft"}],
                  f'<{next_page}>; rel="next"'),
                 ([{"draft": True, "tag_name": "untagged-later", "name": "later draft"}], ""),
             ]) as request:
            warnings = guard.guard_release("v1.7.0-win", "owner/repo")
        self.assertEqual(request.call_count, 3)
        self.assertEqual(request.call_args_list[2].args[0], next_page)
        self.assertEqual(len(warnings), 1)
        self.assertIn("later draft", warnings[0])

    def test_github_remote_urls_are_parsed(self):
        for remote_url in (
                "git@github.com:owner/repo.git",
                "https://github.com/owner/repo.git"):
            with self.subTest(remote_url=remote_url), \
                 patch.object(guard.subprocess, "run", return_value=type(
                     "Result", (), {"returncode": 0, "stdout": remote_url, "stderr": ""})()):
                self.assertEqual(guard._repo_from_remote(), ("owner", "repo"))

    def test_github_api_404_is_not_treated_as_missing_release(self):
        url = "https://api.github.com/repos/owner/repo/releases?per_page=100&page=1"
        error = HTTPError(url, 404, "Not Found", {}, None)
        with patch.object(guard, "urlopen", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
                guard._api_request(url, token="test-token")

    def test_api_request_uses_authenticated_get_only(self):
        class Response:
            headers = {"Link": ""}
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self):
                return b"{}"

        url = "https://api.github.com/repos/owner/repo"
        with patch.object(guard, "urlopen", return_value=Response()) as open_url:
            guard._api_request(url, token="test-token")
        request = open_url.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")

    def test_api_visibility_failure_is_closed(self):
        invalid_repositories = (
            None,
            {"full_name": "other/repo", "private": False, "visibility": "public"},
            {"full_name": "owner/repo"},
            {"full_name": "owner/repo", "private": False, "visibility": "unknown"},
            {"full_name": "owner/repo", "private": True, "visibility": "public"},
        )
        for repository in invalid_repositories:
            with self.subTest(repository=repository), \
                 patch.object(guard, "_git_tag_exists", return_value=False), \
                 patch.object(guard, "_api_request", return_value=(repository, "")):
                with self.assertRaisesRegex(RuntimeError, "could not be verified"):
                    guard.guard_release("v1.7.0-win", "owner/repo")

    def test_api_errors_fail_closed(self):
        with patch.object(guard, "_git_tag_exists", return_value=False), \
             patch.object(guard, "_api_request", side_effect=RuntimeError("network down")):
            with self.assertRaisesRegex(RuntimeError, "network down"):
                guard.guard_release("v1.7.0-win", "owner/repo")

    def test_non_list_release_payload_fails_closed(self):
        with patch.object(guard, "_git_tag_exists", return_value=False), \
             patch.object(guard, "_api_request", side_effect=[
                 ({"full_name": "owner/repo", "private": False, "visibility": "public"}, ""),
                 ({"unexpected": "object"}, ""),
             ]):
            with self.assertRaisesRegex(RuntimeError, "non-list payload"):
                guard.guard_release("v1.7.0-win", "owner/repo")

    def test_git_tag_check_is_read_only_and_fails_closed(self):
        result = type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        with patch.object(guard.subprocess, "run", return_value=result) as run:
            self.assertFalse(guard._git_tag_exists("v1.7.0-win"))
        self.assertEqual(run.call_args.args[0], [
            "git", "ls-remote", "--tags", "--refs", "origin", "refs/tags/v1.7.0-win"])

        failed = type("Result", (), {"returncode": 2, "stdout": "", "stderr": "network"})()
        with patch.object(guard.subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(RuntimeError, "git ls-remote failed"):
                guard._git_tag_exists("v1.7.0-win")

    def test_malformed_release_entry_fails_closed(self):
        with patch.object(guard, "_git_tag_exists", return_value=False), \
             patch.object(guard, "_api_request", side_effect=[
                 ({"full_name": "owner/repo", "private": False, "visibility": "public"}, ""),
                 ([None], ""),
             ]):
            with self.assertRaisesRegex(RuntimeError, "malformed release entry"):
                guard.guard_release("v1.7.0-win", "owner/repo")

    def test_next_page_rejects_external_host(self):
        with self.assertRaisesRegex(RuntimeError, "outside api.github.com"):
            guard._next_page("<https://evil.example/steal>; rel=\"next\"")

    def test_main_uses_windows_default_tag_and_repo_inference(self):
        with patch.dict(os.environ, {"GITHUB_REPOSITORY": ""}), \
             patch.object(guard, "_default_tag", return_value="v1.7.0-win"), \
             patch.object(guard, "_repo_from_remote", return_value=("owner", "repo")) as infer, \
             patch.object(guard, "guard_release", return_value=[]) as run_guard:
            self.assertEqual(guard.main([]), 0)
        infer.assert_called_once_with("origin")
        run_guard.assert_called_once_with("v1.7.0-win", "owner/repo", remote="origin")

    def test_invalid_tag_is_refused(self):
        for tag in ("v1.7.0", "v1.7.0-mac", "v1.7.0-win-preview", "--delete"):
            with self.subTest(tag=tag), self.assertRaisesRegex(
                    ValueError, "invalid Windows release tag"):
                guard.guard_release(tag, "owner/repo")


if __name__ == "__main__":
    unittest.main()
