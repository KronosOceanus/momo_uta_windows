"""Small frozen-entry-point probe for the pinned CPU Torch runtime."""
from __future__ import annotations

import json
import sys

import torch
import torchaudio


def main() -> int:
    tensor = torch.tensor([[1.0, 2.0], [3.0, 4.0]], dtype=torch.float32)
    result = tensor @ tensor
    expected = torch.tensor([[7.0, 10.0], [15.0, 22.0]], dtype=torch.float32)
    if not torch.equal(result, expected):
        raise RuntimeError(f"Torch CPU probe produced unexpected result: {result!r}")
    if torch.cuda.is_available():
        raise RuntimeError("Expected the pinned CPU-only Torch wheel")
    print(json.dumps({
        "status": "ok",
        "python": sys.version.split()[0],
        "torch": torch.__version__,
        "torchaudio": torchaudio.__version__,
        "device": str(result.device),
        "matmul": result.tolist(),
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
