#!/usr/bin/env python3
"""Windows main-window creation and small window operations."""
from __future__ import annotations

from momo_yomi.config import APP
from momo_player.http.routes import TOKEN
from momo_player.version import __version__


def show_window(window_ref: dict) -> None:
    window = window_ref.get("window")
    if window is not None:
        window.show()


def create_main_window(api, port: int, *, width: int | None = None,
                       height: int | None = None, zoom: float = 1.0):
    import webview
    width = APP["window_width"] if width is None else width
    height = APP["window_height"] if height is None else height
    window = webview.create_window(
        f"桃歌 v{__version__}", f"http://127.0.0.1:{port}/#token={TOKEN}",
        width=width, height=height,
        min_size=tuple(APP["window_min"]), js_api=api,
    )
    if zoom != 1.0:
        window.events.loaded += lambda: window.evaluate_js(
            f"document.documentElement.style.zoom = {float(zoom)!r}")
    return window


def bind_close(window, quit_coordinator) -> None:
    window.events.closing += quit_coordinator.on_closing
