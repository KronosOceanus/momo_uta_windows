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
                self.assertEqual(Path(command[-1]).name, "demucs-input.wav")
                output = Path(command[command.index("-o") + 1])
                vocals_path = output / "htdemucs" / vocals.MODEL / "demucs-input" / "vocals.wav"
                vocals_path.parent.mkdir(parents=True)
                vocals_path.write_bytes(b"separated vocals")
                vocals_path.with_name("no_vocals.wav").write_bytes(b"separated accompaniment" * 4)
                return subprocess.CompletedProcess(command, 0, b"", b"")

            def fake_to_wav(_src, dst, **_kwargs):
                Path(dst).write_bytes(b"converted" * 10)

            with patch.object(vocals, "VOCALS", vocal_root), \
                 patch.object(vocals, "TMP_ROOT", temp_root), \
                 patch.object(vocals, "installed", return_value=True), \
                 patch.object(vocals, "_demucs_cmd", return_value=["demucs"]), \
                 patch.object(vocals.MEDIA, "probe", return_value={
                     "duration": 1.0, "sampleRate": 44_100.0, "channels": 2}), \
                 patch.object(vocals.MEDIA, "to_wav", side_effect=fake_to_wav), \
                                   patch.object(vocals, "_run_process", side_effect=run), \
                 patch.object(vocals, "analyze", return_value={
                     "duration": 1.0, "ratio": 0.5, "floor": 0.0, "threshold": 0.1,
                 }):
                result = vocals._separate("a" * 32, str(audio))

            output_wav = vocal_root / ("a" * 32) / f"vocals-{result['cache_generation']}.wav"
            meta = vocal_root / ("a" * 32) / "meta.json"
            self.assertTrue(result["has_vocals"])
            self.assertTrue(output_wav.is_file())
            self.assertTrue(meta.is_file())
            self.assertGreater(len(str(output_wav)), 260)


if __name__ == "__main__":
    unittest.main()
