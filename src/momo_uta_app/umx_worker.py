"""Offline Open-Unmix UMX-HQ runner used by the Windows full package."""
from __future__ import annotations

import argparse
import os
import wave
from pathlib import Path


def separate(input_path: Path, output_path: Path, weights_path: Path, *, threads: int = 2) -> None:
    import numpy as np
    import openunmix
    import torch

    if threads < 1:
        raise ValueError("threads must be >= 1")
    if not weights_path.is_file():
        raise FileNotFoundError(f"UMX-HQ vocals weights missing: {weights_path}")

    os.environ["OMP_NUM_THREADS"] = str(threads)
    os.environ["MKL_NUM_THREADS"] = str(threads)
    torch.set_num_threads(threads)

    separator = openunmix.umxhq(
        targets=["vocals"], residual=True, niter=1, device="cpu", pretrained=False,
    )
    weights = torch.load(weights_path, map_location="cpu", weights_only=True)
    incompatible = separator.target_models["vocals"].load_state_dict(weights, strict=False)
    if incompatible.missing_keys:
        raise RuntimeError(f"UMX-HQ checkpoint is missing model parameters: {incompatible.missing_keys}")
    separator.freeze()

    with wave.open(str(input_path), "rb") as source:
        if source.getnchannels() != 2 or source.getsampwidth() != 2 or source.getframerate() != 44100:
            raise ValueError("UMX-HQ input must be stereo 44.1 kHz PCM16 WAV")
        raw = source.readframes(source.getnframes())
        frames = source.getnframes()
    pcm = np.frombuffer(raw, dtype="<i2").copy().reshape(-1, 2)
    mixture = torch.from_numpy(pcm).to(torch.float32).div_(32768.0).transpose(0, 1).contiguous()
    del pcm
    prepared = openunmix.utils.preprocess(mixture, 44100, int(separator.sample_rate))

    with torch.inference_mode():
        estimates = separator(prepared)
    vocals = separator.to_dict(estimates)["vocals"][0].cpu().contiguous()
    peak = float(vocals.abs().max())
    gain = max(1.01 * peak, 1.0)
    output_pcm = ((vocals / gain).clamp(-1.0, 1.0).transpose(0, 1).numpy()
                  * 32767.0).round().astype("<i2")
    del separator, estimates, prepared, mixture, vocals

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as target:
        target.setnchannels(2)
        target.setsampwidth(2)
        target.setframerate(44100)
        target.setnframes(frames)
        target.writeframes(output_pcm.tobytes())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--weights", required=True, type=Path)
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args(argv)
    separate(args.input, args.output, args.weights, threads=args.threads)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
