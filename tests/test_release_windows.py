from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_release_windows as release  # noqa: E402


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
            "momo-uta-thin.exe", "native/momo-media.exe", "_internal/torch/lib/torch_cpu.dll",
            "_internal/momo_player/static/index.html",
            "_internal/torchaudio/_backend/ffmpeg.py",
        ])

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
                package.writestr("momo-uta-thin/momo-uta-thin.exe", b"app")
                package.writestr("momo-uta-thin/_internal/bin/AVCODEC-61.DLL", b"forbidden")
            with zipfile.ZipFile(archive) as package:
                with self.assertRaises(ValueError):
                    release.assert_no_ffmpeg_payload(package.namelist())


if __name__ == "__main__":
    unittest.main()
