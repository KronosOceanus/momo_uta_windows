#!/usr/bin/env python3
"""Offline end-to-end smoke test for the frozen Windows full package."""
from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    for path in (args.exe, args.repo / "htdemucs.yaml", args.repo / "955717e8-8726e21a.th", args.audio):
        if not path.is_file():
            raise SystemExit(f"missing smoke-test input: {path}")
    args.output.mkdir(parents=True, exist_ok=True)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(args.exe), "--momo-demucs", "--two-stems=vocals", "-n", "htdemucs",
        "--repo", str(args.repo), "-o", str(args.output), str(args.audio),
    ]
    env = os.environ.copy()
    env.update({"HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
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
    print(f"Frozen offline HTDemucs smoke passed: {stems[0]} ({stems[0].stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
