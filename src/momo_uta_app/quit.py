#!/usr/bin/env python3
"""Windows close/quit save handshake and retry state machine."""
from __future__ import annotations

import threading
from typing import Callable

from momo_uta_app.desktop_bridge import momo_app_call


def _wait_for_shutdown(window, attempt: int, timeout: float = 5.0) -> bool | None:
    completed = threading.Event()
    result = {"ok": False}

    def callback(value):
        result["ok"] = value is True
        completed.set()

    try:
        window.evaluate_js(momo_app_call("prepareShutdown", attempt), callback=callback)
    except Exception:
        return None
    if not completed.wait(timeout):
        return None
    return result["ok"]


class QuitCoordinator:
    """Hide on ordinary close; perform an attempt-guarded save handshake on quit."""

    def __init__(self, window=None, *, show_window: Callable[[], None] | None = None,
                 should_hide: Callable[[], bool] | None = None,
                 background_flush: Callable[[object], None] | None = None,
                 js_call: Callable[..., str] = momo_app_call,
                 wait_for_shutdown: Callable[..., bool | None] = _wait_for_shutdown,
                 log: Callable[..., None] | None = None):
        self._window = window
        self._show_window = show_window or (lambda: None)
        self._should_hide = should_hide or (lambda: False)
        self._background_flush = background_flush or (lambda _window: None)
        self._js_call = js_call
        self._wait_for_shutdown = wait_for_shutdown
        if log is None:
            from momo_player.core import diag
            log = diag.log
        self._log = log
        self._lock = threading.RLock()
        self._allow_quit = False
        self._quitting = False
        self._explicit_quit = False
        self._failures = 0
        self._attempt = 0
        self._pending = False
        self._ok = False

    def attach_window(self, window) -> None:
        with self._lock:
            self._window = window

    def shutdown_ready(self, ok, attempt):
        with self._lock:
            if not self._pending or attempt != self._attempt:
                return {"ok": False}
            self._ok = ok is True
            return {"ok": True}

    def request_quit(self):
        with self._lock:
            self._explicit_quit = True
        self.on_closing()

    def on_closing(self):
        with self._lock:
            if self._allow_quit:
                return True
            if self._quitting:
                return False
            hide = not self._explicit_quit and self._should_hide()
            window = self._window
            if not hide:
                self._quitting = True
                self._attempt += 1
                attempt = self._attempt
                self._pending = True
                self._ok = False

        if hide:
            try:
                threading.Thread(target=self._background_flush, args=(window,),
                                 daemon=True, name="background-flush").start()
                window.hide()
            except Exception as exc:
                self._log("app", f"window hide failed; falling back to quit: {exc}")
                with self._lock:
                    self._explicit_quit = True
                return self.on_closing()
            return False

        def run():
            ok = self._wait_for_shutdown(window, attempt)
            with self._lock:
                if self._attempt != attempt:
                    return
                self._pending = False
                self._ok = ok is True
            if ok is None:
                self.quit_failed("退出握手超时，已取消退出", attempt)
            elif not ok:
                self.quit_failed("保存失败，已取消退出", attempt)
            else:
                with self._lock:
                    if self._attempt != attempt:
                        return
                    self._failures = 0
                self.force_quit()

        threading.Thread(target=run, daemon=True, name="quit-save").start()
        return False

    def quit_failed(self, message: str, attempt: int) -> None:
        with self._lock:
            if self._attempt != attempt:
                return
            self._failures += 1
            failures = self._failures
            self._quitting = False
            self._explicit_quit = False
            window = self._window
        try:
            self._show_window()
        except Exception as exc:
            self._log("app", f"restore window failed: {exc}")
        try:
            if window is not None:
                window.evaluate_js(self._js_call("done", message))
        except Exception as exc:
            self._log("app", f"quit notice failed: {exc}")
        if failures >= 3:
            self.force_quit()

    def force_quit(self) -> None:
        with self._lock:
            if self._allow_quit:
                return
            self._allow_quit = True
            window = self._window
        if window is not None:
            try:
                window.destroy()
            except Exception as exc:
                self._log("app", f"window destruction failed: {exc}")

    @property
    def closing(self) -> bool:
        with self._lock:
            return self._quitting

    @property
    def allow_quit(self) -> bool:
        with self._lock:
            return self._allow_quit

    @property
    def failures(self) -> int:
        with self._lock:
            return self._failures
