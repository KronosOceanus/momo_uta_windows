"""Windows dialog helpers for pywebview."""
from __future__ import annotations

from webview import FileDialog


def pick_files(window):
    result = window.create_file_dialog(
        FileDialog.OPEN, allow_multiple=True,
        file_types=("音频 (*.mp3;*.flac;*.wav;*.m4a)", "歌词 (*.lrc)", "全部文件 (*.*)"),
    )
    return list(result) if result else []


def pick_folder(window):
    result = window.create_file_dialog(FileDialog.FOLDER, allow_multiple=True)
    return list(result) if result else []
