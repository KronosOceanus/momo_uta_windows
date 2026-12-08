"""Windows global media hotkeys backed by RegisterHotKey."""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

BINDINGS = {
    "prev": (0x25, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT),
    "next": (0x27, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT),
    "toggle": (0x50, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT),
}
STATUS: dict = {"registered": [], "failed": [], "installed": False}


class Hotkeys:
    def __init__(self, callback: Callable[[str], None]):
        self.callback = callback
        self.thread_id = 0
        self.thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self.registered: list[int] = []
        self.status = {"registered": [], "failed": [], "installed": False}

    def install(self) -> dict:
        if self.thread and self.thread.is_alive():
            self.uninstall()
        self._ready.clear()
        self._stop.clear()
        self.thread = threading.Thread(target=self._run, name="global-hotkeys", daemon=True)
        self.thread.start()
        if not self._ready.wait(3):
            self._stop.set()
            self._post_quit()
            self.thread.join(timeout=3)
            if self.thread.is_alive():
                self.status = {"registered": [], "failed": list(BINDINGS), "installed": False}
            else:
                self.status = {"registered": [], "failed": list(BINDINGS), "installed": False}
        STATUS.update(self.status)
        return dict(self.status)

    def _post_quit(self) -> bool:
        if not self.thread_id:
            return False
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT,
                                              wintypes.WPARAM, wintypes.LPARAM)
        user32.PostThreadMessageW.restype = wintypes.BOOL
        return bool(user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0))

    def _run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.UnregisterHotKey.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                       wintypes.UINT, wintypes.UINT)
        user32.GetMessageW.restype = ctypes.c_int
        user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT,
                                              wintypes.WPARAM, wintypes.LPARAM)
        user32.PostThreadMessageW.restype = wintypes.BOOL
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self.thread_id = int(kernel32.GetCurrentThreadId())
        failed = []
        names = list(BINDINGS)
        for hotkey_id, (key, modifiers) in enumerate(BINDINGS.values(), 1):
            if self._stop.is_set():
                failed.extend(names[hotkey_id - 1:])
                break
            if user32.RegisterHotKey(None, hotkey_id, modifiers, key):
                self.registered.append(hotkey_id)
                self.status["registered"].append(names[hotkey_id - 1])
            else:
                failed.append(names[hotkey_id - 1])
        self.status["failed"] = failed
        self.status["installed"] = bool(self.registered)
        self._ready.set()
        names = list(BINDINGS)
        try:
            while not self._stop.is_set():
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result == -1 or result == 0 or msg.message == WM_QUIT:
                    break
                if msg.message == WM_HOTKEY:
                    hotkey_id = int(msg.wParam)
                    name = names[hotkey_id - 1] if 1 <= hotkey_id <= len(names) \
                        and hotkey_id in self.registered else None
                    if name:
                        try:
                            self.callback(name)
                        except Exception:
                            pass
        finally:
            for hotkey_id in self.registered:
                user32.UnregisterHotKey(None, hotkey_id)
            self.registered.clear()

    def uninstall(self) -> bool:
        self._stop.set()
        if self.thread_id and not self._post_quit():
            return False
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=3)
        if self.thread and self.thread.is_alive():
            return False
        self.thread_id = 0
        self.status = {"registered": [], "failed": [], "installed": False}
        STATUS.update(self.status)
        return True


_INSTANCE: Hotkeys | None = None
_LOCK = threading.RLock()


def install(callback: Callable[[str], None]) -> dict:
    global _INSTANCE
    with _LOCK:
        if _INSTANCE is not None and not _INSTANCE.uninstall():
            return {"registered": list(_INSTANCE.status["registered"]),
                    "failed": list(BINDINGS), "installed": bool(_INSTANCE.registered)}
        instance = Hotkeys(callback)
        _INSTANCE = instance
        return instance.install()


def uninstall() -> bool:
    global _INSTANCE
    with _LOCK:
        instance = _INSTANCE
        if instance is not None and not instance.uninstall():
            return False
        _INSTANCE = None
        STATUS.update({"registered": [], "failed": [], "installed": False})
        return True
