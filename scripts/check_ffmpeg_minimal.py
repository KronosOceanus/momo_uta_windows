#!/usr/bin/env python3
"""Validate the minimal FFmpeg build that ships with the Windows packages.

Two things are checked:

1. Provenance: the binary must report the pinned FFmpeg version and its configure
   line must not enable any third-party library. A build that links x264/x265/...
   would drag those libraries into our GPLv3 corresponding-source obligation, so
   such a binary must never be packaged.
2. Capabilities: the demuxers/decoders/muxers momo uta actually calls must all be
   compiled in, and the decode pipelines used by playback, probing and waveforms
   must run end to end.
"""
from __future__ import annotations

import argparse
import math
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

FFMPEG_VERSION = "9.1"
REQUIRED_DEMUXERS = ("aac", "flac", "mov", "mp3", "ogg", "wav")
REQUIRED_DECODERS = ("aac", "alac", "flac", "mp3", "mp3float", "opus",
                     "pcm_f32le", "pcm_s16le", "vorbis")
REQUIRED_MUXERS = ("f32le", "null", "s16le", "wav")
FORBIDDEN_CONFIGURE = (
    "--enable-libx264", "--enable-libx265", "--enable-libxvid",
    "--enable-gnutls", "--enable-libzimg", "--enable-libass",
    "--enable-libvpx", "--enable-libaom", "--enable-libopus",
)


def run(exe: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(exe), *args], capture_output=True, check=False)


def version_line(exe: Path) -> str:
    result = run(exe, "-hide_banner", "-version")
    if result.returncode:
        raise SystemExit(f"ffmpeg -version failed: {result.stderr.decode('utf-8', 'replace')[:400]}")
    return result.stdout.decode("utf-8", "replace").splitlines()[0]


def configure_line(exe: Path) -> str:
    result = run(exe, "-hide_banner", "-version")
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        if line.strip().startswith("configuration:"):
            return line.strip()
    return ""


def listed_names(exe: Path, flag: str, leading: str) -> set[str]:
    result = run(exe, "-hide_banner", flag)
    if result.returncode:
        raise SystemExit(f"ffmpeg {flag} failed: {result.stderr.decode('utf-8', 'replace')[:400]}")
    names = set()
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith(leading):
            # FFmpeg lists aliases comma-separated: "mov,mp4,m4a,3gp,3g2,mj2".
            names.update(alias for alias in parts[1].split(",") if alias)
    return names


def write_test_wav(path: Path, seconds: float = 1.0) -> None:
    rate = 44100
    frames = bytearray()
    for i in range(int(rate * seconds)):
        value = int(12000 * math.sin(2 * math.pi * 440 * i / rate))
        frames += struct.pack("<hh", value, value)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(bytes(frames))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    exe = args.exe
    if not exe.is_file():
        raise SystemExit(f"missing ffmpeg binary: {exe}")

    first = version_line(exe)
    if f"ffmpeg version {FFMPEG_VERSION}" not in first:
        raise SystemExit(f"unexpected ffmpeg version: {first}")

    configure = configure_line(exe)
    if not configure:
        raise SystemExit("binary does not report a configure line")
    offenders = [flag for flag in FORBIDDEN_CONFIGURE if flag in configure]
    if offenders:
        raise SystemExit(
            "bundled FFmpeg links third-party libraries and would extend the "
            f"corresponding-source obligation: {', '.join(offenders)}. "
            "Rebuild it with packaging/ffmpeg/build-minimal.sh."
        )

    demuxers = listed_names(exe, "-demuxers", "D")
    missing = [name for name in REQUIRED_DEMUXERS if name not in demuxers]
    if missing:
        raise SystemExit(f"minimal FFmpeg is missing demuxers: {', '.join(missing)}")

    decoders = listed_names(exe, "-decoders", "A")
    missing = [name for name in REQUIRED_DECODERS if name not in decoders]
    if missing:
        raise SystemExit(f"minimal FFmpeg is missing decoders: {', '.join(missing)}")

    muxers = listed_names(exe, "-muxers", "E")
    missing = [name for name in REQUIRED_MUXERS if name not in muxers]
    if missing:
        raise SystemExit(f"minimal FFmpeg is missing muxers: {', '.join(missing)}")

    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "tone.wav"
        write_test_wav(wav)

        probe = run(exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(wav),
                    "-map", "0:a:0", "-frames:a", "1", "-f", "null",
                    "NUL" if sys.platform == "win32" else "/dev/null")
        if probe.returncode:
            raise SystemExit(f"duration probe pipeline failed: "
                             f"{probe.stderr.decode('utf-8', 'replace')[:400]}")

        play = run(exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(wav),
                   "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "48000",
                   "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1")
        if play.returncode or len(play.stdout) < 8 * 1024 or len(play.stdout) % 8:
            raise SystemExit(
                "playback decode pipeline failed "
                f"(rc={play.returncode}, bytes={len(play.stdout)}): "
                f"{play.stderr.decode('utf-8', 'replace')[:400]}")
        pcm_seconds = len(play.stdout) / (8 * 48000)
        if abs(pcm_seconds - 1.0) > 0.15:
            raise SystemExit(f"decoded duration looks wrong: {pcm_seconds:.3f}s for a 1.0s tone")

        wave_out = run(exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(wav),
                       "-ac", "1", "-ar", "8000", "-f", "s16le", "-")
        if wave_out.returncode or len(wave_out.stdout) < 8000:
            raise SystemExit(
                "waveform decode pipeline failed "
                f"(rc={wave_out.returncode}, bytes={len(wave_out.stdout)})")

    print(f"minimal FFmpeg verified: {first}")
    print(f"  configure: {configure}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
