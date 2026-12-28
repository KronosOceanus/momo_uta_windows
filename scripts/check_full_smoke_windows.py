#!/usr/bin/env python3
"""Offline end-to-end smoke test for the frozen Windows full package."""
from __future__ import annotations

import math
import os
import struct
import subprocess
import wave
from pathlib import Path


def write_test_tone(path: Path, seconds: float = 1.0) -> None:
    """Generate a stereo tone without relying on the packaged FFmpeg encoders."""
    rate = 44100
    frames = bytearray()
    for i in range(int(rate * seconds)):
        value = int(12000 * math.sin(2 * math.pi * 440 * i / rate))
        frames += struct.pack("<hh", value, value)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(bytes(frames))


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True,
                        help="pre-populated application model cache for hot-cache offline smoke")
    parser.add_argument("--audio", type=Path, default=None,
                        help="optional input WAV; a 1s tone is generated when omitted")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    if not args.cache.is_dir():
        raise SystemExit(f"missing hot-cache directory: {args.cache}")
    args.output.mkdir(parents=True, exist_ok=True)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    if args.audio is None:
        # Generate locally so the smoke test does not depend on FFmpeg encoders.
        args.audio = args.output.parent / "smoke-tone.wav"
        write_test_tone(args.audio)
    elif not args.audio.is_file():
        raise SystemExit(f"missing smoke-test input: {args.audio}")
    command = [str(args.exe), "--momo-demucs", "--two-stems=vocals", "-n", "htdemucs",
               "-o", str(args.output), str(args.audio)]
    env = os.environ.copy()
    env.update({"HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
                "TORCH_HOME": str(args.cache / "torch"),
                "HF_HOME": str(args.cache / "huggingface"),
                "HF_HUB_CACHE": str(args.cache / "huggingface" / "hub"),
                "OMP_NUM_THREADS": "2", "MKL_NUM_THREADS": "2"})
    with args.log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT,
                                env=env, timeout=300, check=False)
    log = args.log.read_text("utf-8", errors="replace")
    if result.returncode:
        raise SystemExit(f"frozen Demucs exited {result.returncode}; log: {args.log}\n{log[-5000:]}")
    stems = list(args.output.rglob("vocals.wav"))
    if not stems or stems[0].stat().st_size <= 44:
        raise SystemExit(f"frozen Demucs did not produce a valid vocals.wav; log: {args.log}\n{log[-5000:]}")
    accompaniment = list(args.output.rglob("no_vocals.wav"))
    if not accompaniment or accompaniment[0].stat().st_size <= 44:
        raise SystemExit(
            f"frozen Demucs did not produce a valid no_vocals.wav; log: {args.log}\n{log[-5000:]}")
    try:
        with wave.open(str(accompaniment[0]), "rb") as wav:
            rate, channels = wav.getframerate(), wav.getnchannels()
    except (OSError, wave.Error) as exc:
        raise SystemExit(f"frozen Demucs accompaniment stem is not readable WAV: {exc}") from exc
    if rate != 44100 or channels != 2:
        raise SystemExit(
            f"frozen Demucs accompaniment stem is not 44.1k stereo: {rate} Hz / {channels} ch")
    print(f"Frozen offline HTDemucs smoke passed: {stems[0]} ({stems[0].stat().st_size} bytes), "
          f"accompaniment {accompaniment[0].name} ({accompaniment[0].stat().st_size} bytes, {rate} Hz / {channels} ch)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
