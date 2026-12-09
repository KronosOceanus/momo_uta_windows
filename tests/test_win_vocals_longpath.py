"""Windows vocals temporary/output path handling beyond MAX_PATH."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.core import vocals


@unittest.skipUnless(os.name == "nt", "Windows long paths")
class TestWindowsVocalsLongPath(unittest.TestCase):
    def test_demucs_temp_and_output_paths_exceed_260_characters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deep = root / ("a" * 70) / ("b" * 70) / ("c" * 70)
            audio = deep / "Artist - Song.wav"
            try:
                audio.parent.mkdir(parents=True)
                audio.write_bytes(b"audio")
            except OSError as exc:
                self.skipTest(f"Windows LongPathsEnabled is not available: {exc}")

            vocal_root = deep / "user-vocals"
            temp_root = deep / "temporary-demucs"

            def run(command, **_kwargs):
                if command[0] == "demucs":
                    output = Path(command[command.index("-o") + 1])
                    stem = Path(command[-1]).stem
                    vocals_path = output / "htdemucs" / vocals.MODEL / stem / "vocals.wav"
                    vocals_path.parent.mkdir(parents=True)
                    vocals_path.write_bytes(b"separated")
                else:
                    Path(command[-1]).write_bytes(b"converted")
                return subprocess.CompletedProcess(command, 0, b"", b"")

            with patch.object(vocals, "VOCALS", vocal_root), \
                 patch.object(vocals, "TMP_ROOT", temp_root), \
                 patch.object(vocals, "installed", return_value=True), \
                 patch.object(vocals, "_use_umxhq", return_value=False), \
                 patch.object(vocals, "_demucs_cmd", return_value=["demucs"]), \
                 patch.object(vocals, "_run_process", side_effect=run), \
                 patch.object(vocals.TOOLS, "find_tool", return_value="ffmpeg.exe"), \
                 patch.object(vocals, "analyze", return_value={
                     "duration": 1.0, "ratio": 0.5, "floor": 0.0, "threshold": 0.1,
                 }):
                result = vocals._separate("a" * 32, str(audio))

            output_wav = vocal_root / ("a" * 32) / "vocals.wav"
            meta = vocal_root / ("a" * 32) / "meta.json"
            self.assertTrue(result["has_vocals"])
            self.assertTrue(output_wav.is_file())
            self.assertTrue(meta.is_file())
            self.assertGreater(len(str(output_wav)), 260)


if __name__ == "__main__":
    unittest.main()
