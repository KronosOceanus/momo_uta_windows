"""Windows notification-area icon and callbacks."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable


class Tray:
    def __init__(self, icon_path: str | Path, *, show: Callable[[], None],
                 toggle: Callable[[], None], previous: Callable[[], None],
                 next_track: Callable[[], None], update: Callable[[], None],
                 about: Callable[[], None], quit_app: Callable[[], None],
                 about_label: str = "关于 桃歌"):
        import pystray
        from PIL import Image

        image = Image.open(icon_path).convert("RGBA")
        menu = pystray.Menu(
            pystray.MenuItem("显示窗口", lambda _icon, _item: show(), default=True),
            pystray.MenuItem("播放/暂停", lambda _icon, _item: toggle()),
            pystray.MenuItem("上一首", lambda _icon, _item: previous()),
            pystray.MenuItem("下一首", lambda _icon, _item: next_track()),
            pystray.MenuItem("检查更新…", lambda _icon, _item: update()),
            pystray.MenuItem(about_label, lambda _icon, _item: about()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda _icon, _item: quit_app()),
        )
        self._icon = pystray.Icon("momo-uta", image, "桃歌", menu)
        self._thread: threading.Thread | None = None
        self.ready = threading.Event()
        self.stopped = threading.Event()
        self.error: Exception | None = None

    def _setup_icon(self, icon) -> None:
        try:
            icon.visible = True
            self.ready.set()
        except Exception as exc:
            self.error = exc
            self.ready.set()

    def _run(self) -> None:
        try:
            self._icon.run(setup=self._setup_icon)
        except Exception as exc:
            self.error = exc
            self.ready.set()
        finally:
            self.stopped.set()

    def start(self, timeout: float = 5) -> bool:
        if self._thread and self._thread.is_alive():
            return self.ready.is_set() and self.error is None
        self.ready.clear()
        self.stopped.clear()
        self.error = None
        self._thread = threading.Thread(target=self._run, name="tray-icon", daemon=True)
        self._thread.start()
        return self.ready.wait(timeout) and self.error is None and not self.stopped.is_set()

    def stop(self) -> None:
        try:
            self._icon.stop()
        finally:
            if self._thread and self._thread is not threading.current_thread():
                self._thread.join(timeout=2)
