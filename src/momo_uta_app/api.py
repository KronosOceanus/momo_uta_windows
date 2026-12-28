#!/usr/bin/env python3
"""Windows desktop bridge API for file dialogs, links, data folder, and quit."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from momo_yomi.paths import DATA
from momo_player.core.platform_win.paths import safe_filename
from momo_player.service.update import release_url


def _window_dialog(getter):
    def dialog(kind, **kwargs):
        window = getter()
        if window is None:
            raise RuntimeError("窗口尚未创建")
        return window.create_file_dialog(kind, **kwargs)
    return dialog


def _dialog_type(name: str):
    from webview import FileDialog
    return getattr(FileDialog, name)


class DesktopApi:
    """Small JS-facing API; window and quit state are injected by lifecycle."""

    def __init__(self, window_getter: Callable[[], object], quit_coordinator,
                 *, state_data=None, file_dialog: Callable[..., object] | None = None,
                 open_external: Callable[[str], None] | None = None):
        self._window_getter = window_getter
        self._quit = quit_coordinator
        self._state_data = state_data or DATA
        self._custom_file_dialog = file_dialog is not None
        self._file_dialog = file_dialog or _window_dialog(window_getter)
        self._open_external = open_external or self._default_open_external

    @staticmethod
    def _default_open_external(target: str) -> None:
        os.startfile(target)

    def _window(self):
        window = self._window_getter()
        if window is None:
            raise RuntimeError("窗口尚未创建")
        return window

    def shutdown_ready(self, ok, attempt):
        return self._quit.shutdown_ready(ok, attempt)

    def open_data_dir(self):
        try:
            self._state_data.mkdir(parents=True, exist_ok=True)
            self._open_external(str(self._state_data))
            return {"ok": True, "path": str(self._state_data)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def pick_any(self):
        """Compatibility alias; Windows import chooser returns multiple files."""
        return self.pick_files()

    def open_url(self, url):
        try:
            parsed = urlparse(str(url or ""))
            tag = parsed.path.rsplit("/", 1)[-1]
            if release_url(tag) != parsed.geturl():
                return {"ok": False, "error": "不允许的链接"}
            self._open_external(parsed.geturl())
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def save_text(self, default_name: str, text: str, alt_text: str = ""):
        try:
            result = self._file_dialog(
                _dialog_type("SAVE"), save_filename=safe_filename(default_name))
            if not result:
                return ""
            path = result if isinstance(result, str) else result[0]
            body = alt_text if alt_text and path.lower().endswith(".lrc") else text
            with Path(path).open("w", encoding="utf-8", newline="\n") as output:
                output.write(body)
            return path
        except Exception:
            return ""

    def pick_lrc_text(self):
        try:
            result = self._file_dialog(
                _dialog_type("OPEN"), allow_multiple=False,
                file_types=("歌词 (*.lrc;*.nhlrc)", "全部文件 (*.*)"))
            if not result:
                return {}
            path = result if isinstance(result, str) else result[0]
            return {"name": Path(path).name,
                    "text": Path(path).read_text(encoding="utf-8-sig", errors="ignore")}
        except Exception:
            return {}

    def pick_files(self):
        if self._custom_file_dialog:
            return self._file_dialog(_dialog_type("OPEN"), allow_multiple=True,
                                     file_types=("音频 (*.mp3;*.flac;*.wav;*.m4a)", "歌词 (*.lrc)"))
        from momo_uta_app.platform_win.dialogs import pick_files
        return pick_files(self._window())

    def pick_folder(self):
        if self._custom_file_dialog:
            result = self._file_dialog(_dialog_type("FOLDER"))
            return list(result) if result else []
        from momo_uta_app.platform_win.dialogs import pick_folder
        return pick_folder(self._window())
