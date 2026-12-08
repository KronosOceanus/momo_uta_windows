"""Low-level filesystem primitives shared by the engine and desktop app."""
from __future__ import annotations

import errno
import os
import time
from pathlib import Path


def replace_file(source: str | Path, destination: str | Path) -> None:
    """Replace a file, retrying transient Windows sharing/access violations."""
    for attempt in range(4):
        try:
            os.replace(source, destination)
            return
        except PermissionError as exc:
            winerror = getattr(exc, "winerror", None)
            retryable = (winerror in (5, 32) if os.name == "nt" and winerror is not None
                         else os.name == "nt" and exc.errno == errno.EACCES)
            if not retryable or attempt == 3:
                raise
            time.sleep(0.05)
