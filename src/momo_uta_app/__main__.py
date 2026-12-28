#!/usr/bin/env python3
"""Windows desktop entry point: legacy exports, CLI, and Demucs child mode."""
from __future__ import annotations

import sys

from momo_uta_app.lifecycle import (
    _acquire_instance_lock,
    _already_running,
    _check_windows_clr,
    _is_pythonnet_error,
    _show_startup_error,
    _set_windows_app_id,
    _strip_zone_identifiers,
    run_app,
)
from momo_uta_app.quit import _wait_for_shutdown
from momo_player.core.platform_win.paths import safe_filename as _safe_windows_filename

__all__ = [
    "_acquire_instance_lock", "_already_running", "_wait_for_shutdown",
    "_run_app", "_run_demucs", "_show_startup_error", "main",
    "_strip_zone_identifiers", "_check_windows_clr", "_is_pythonnet_error",
    "_set_windows_app_id",
    "_safe_windows_filename",
]


def _run_demucs() -> None:
    """Frozen full-package child entry; never initialize the desktop window."""
    import importlib
    import traceback
    from momo_yomi.paths import CACHE

    try:
        demucs_main = importlib.import_module("demucs.separate").main
        sys.argv = ["demucs", *sys.argv[2:]]
        demucs_main()
    except BaseException:
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            (CACHE / "demucs-child.log").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        raise


def _run_app(demo: bool = False, demo_auto: bool = False, *, zoom: float = 1.0,
             window_size: tuple[int, int] | None = None) -> None:
    """Compatibility wrapper; runtime composition lives in lifecycle.py."""
    run_app(demo=demo, demo_auto=demo_auto, zoom=zoom, window_size=window_size)


def main(demo: bool = False, demo_auto: bool = False) -> None:
    try:
        _run_app(demo=demo, demo_auto=demo_auto)
    except Exception as exc:
        _show_startup_error(exc)
        raise


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "--momo-demucs":
        _run_demucs()
    else:
        main(demo=("--demo" in sys.argv or "--demo-auto" in sys.argv),
             demo_auto="--demo-auto" in sys.argv)
