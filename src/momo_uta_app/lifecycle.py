#!/usr/bin/env python3
"""Windows desktop runtime startup, window loop, and resource teardown."""
from __future__ import annotations

import os
import queue
import sys
import threading
import traceback
from dataclasses import dataclass
from pathlib import Path

from momo_yomi.config import APP
from momo_yomi.paths import BUNDLE, bootstrap
from momo_player.core import cache_cleanup as CACHE_CLEAN
from momo_player.core import diag
from momo_player.core import jobs as JOBS
from momo_player.core import library as LIB
from momo_player.core import tools as TOOLS
from momo_player.core import vocals as VOC
from momo_player.http.server import make_server
from momo_player.version import __version__
from momo_uta_app import logsetup
from momo_uta_app.api import DesktopApi
from momo_uta_app.desktop_bridge import momo_app_call
from momo_uta_app.quit import QuitCoordinator
from momo_uta_app.window import bind_close, create_main_window, show_window


_ZONE_STREAM = ":Zone.Identifier"
_CLR_ERROR_MARKERS = ("python.runtime", "pythonnet", "clr_loader")
_WINDOWS_CLR_HELP = (
    "无法加载 .NET 运行时（pythonnet），窗口无法启动。请检查：\n"
    "1. 下载的 ZIP 是否完整解压（不要直接从压缩包内运行）；\n"
    "2. 是否已安装 .NET Framework 4.7.2 或更高版本（推荐 4.8）；\n"
    "3. 安全软件是否隔离了 _internal\\pythonnet\\runtime\\Python.Runtime.dll。"
)


@dataclass
class RuntimeResources:
    lock: object | None = None
    server: object | None = None
    server_started: bool = False
    port: int | None = None
    indexes_ready: bool = False
    tray: object | None = None
    hotkeys: object | None = None
    stopped: bool = False


def _acquire_instance_lock(path: str | Path | None = None):
    if sys.platform == "win32":
        from momo_uta_app.platform_win.instance import acquire
        return acquire()
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows runtime
        return None
    from momo_yomi.paths import APP_LOCK
    lock_path = Path(path) if path is not None else APP_LOCK
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def _already_running() -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.FindWindowW.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p)
            user32.FindWindowW.restype = ctypes.c_void_p
            user32.ShowWindow.argtypes = (ctypes.c_void_p, ctypes.c_int)
            user32.SetForegroundWindow.argtypes = (ctypes.c_void_p,)
            hwnd = user32.FindWindowW(None, f"桃歌 v{__version__}")
            if hwnd:
                user32.ShowWindow(hwnd, 9)
                user32.SetForegroundWindow(hwnd)
            else:
                user32.MessageBoxW(None, "桃歌已经在运行。", "桃歌", 0x40 | 0x1000)
        except Exception:
            pass
        return
    print("桃歌已经在运行", file=sys.stderr)


def _strip_zone_identifiers(root: Path) -> int:
    """Remove extracted-bundle Mark-of-the-Web ADS where Windows permits."""
    if os.name != "nt":
        return 0
    removed = 0
    try:
        for directory, _dirs, files in os.walk(root):
            for name in files:
                try:
                    os.remove(os.path.join(directory, name) + _ZONE_STREAM)
                    removed += 1
                except OSError:
                    continue
    except OSError:
        pass
    return removed


def _is_pythonnet_error(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = f"{type(current).__name__}: {current}".lower()
        if any(marker in text for marker in _CLR_ERROR_MARKERS):
            return True
        current = current.__cause__ or current.__context__
    return False


def _check_windows_clr() -> None:
    if sys.platform != "win32":
        return
    try:
        import importlib
        importlib.import_module("clr")
    except Exception as exc:
        raise RuntimeError(_WINDOWS_CLR_HELP + f"\n\n详细信息：{exc}") from exc


def _set_windows_app_id() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = (ctypes.c_wchar_p,)
        shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
        return shell32.SetCurrentProcessExplicitAppUserModelID("local.momo.uta") == 0
    except Exception:
        return False


def _show_startup_error(exc: Exception) -> None:
    try:
        if sys.stderr is not None:
            print(traceback.format_exc(), file=sys.stderr)
    except Exception:
        pass
    detail = f"{type(exc).__name__}: {exc}"
    if sys.platform == "win32":
        try:
            import ctypes
            from momo_yomi.paths import CACHE
            ctypes.windll.user32.MessageBoxW(
                None, detail[:1200] + "\n\n日志：" + str(CACHE / "app.log"),
                "桃歌启动失败", 0x10)
        except Exception:
            pass


def start_runtime(resources: RuntimeResources) -> int:
    """Keep the validated order: lock, MOTW, log, data prep, CLR, services, window."""
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        _strip_zone_identifiers(Path(sys.executable).resolve().parent)
    try:
        log_path = logsetup.setup()
    except Exception as exc:
        log_path = None
        print(f"日志初始化失败：{exc}", file=sys.stderr)
    sys.excepthook = logsetup.log_exception
    if log_path:
        print(f"日志：{log_path}")
    if sys.platform == "win32" and not _set_windows_app_id():
        diag.log("app", "SetCurrentProcessExplicitAppUserModelID failed")
    diag.log("app", f"frozen={getattr(sys, 'frozen', False)} exe={sys.executable} bundle={BUNDLE}")
    missing = TOOLS.missing_tools()
    if missing:
        diag.log("tools", "missing: " + ", ".join(missing))
    bootstrap()
    LIB.load_cache_for_playlists()
    resources.indexes_ready = True
    VOC.cleanup(protected={song.get("uid") for _, song in LIB.snapshot()})
    CACHE_CLEAN.cleanup_startup()
    _check_windows_clr()
    server = make_server(0)
    resources.server = server
    resources.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    resources.server_started = True
    VOC.start_model_prefetch()
    return resources.port


def stop_runtime(resources: RuntimeResources) -> None:
    if resources.stopped:
        return
    resources.stopped = True
    if resources.tray is not None:
        try:
            resources.tray.stop()
        except Exception as exc:
            diag.log("tray", f"tray shutdown failed: {exc}")
        resources.tray = None
    if resources.hotkeys is not None:
        try:
            resources.hotkeys.uninstall()
        except Exception as exc:
            diag.log("hotkeys", f"uninstall failed: {exc}")
        resources.hotkeys = None
    if resources.server is not None:
        if resources.server_started:
            try:
                resources.server.shutdown()
            except Exception as exc:
                diag.log("http", f"shutdown failed: {exc}")
        try:
            resources.server.server_close()
        except Exception as exc:
            diag.log("http", f"server close failed: {exc}")
        resources.server = None
        resources.server_started = False
    try:
        pending = JOBS.shutdown()
        if pending:
            diag.log("job", f"shutdown: {len(pending)} canceling worker(s) did not drain")
    except Exception as exc:
        diag.log("job", f"shutdown failed: {exc}")
    if resources.indexes_ready:
        try:
            LIB.flush_indexes()
        except Exception as exc:
            diag.log("library", f"shutdown flush failed: {exc}")
    if resources.lock is not None:
        try:
            resources.lock.close()
        except Exception:
            pass
        resources.lock = None


def install_hotkeys(window, resources: RuntimeResources, ready: threading.Event):
    hotkey_queue: "queue.Queue[str]" = queue.Queue(maxsize=32)
    js_by_name = {name: momo_app_call(method) for name, method in
                  (("prev", "mediaPrev"), ("next", "mediaNext"), ("toggle", "mediaToggle"))}

    def worker():
        while True:
            name = hotkey_queue.get()
            if name not in js_by_name or not ready.wait(30):
                continue
            try:
                window.evaluate_js(js_by_name[name])
            except Exception:
                pass

    threading.Thread(target=worker, daemon=True, name="media-commands").start()

    def on_hotkey(name):
        try:
            hotkey_queue.put_nowait(name)
        except queue.Full:
            diag.log("hotkeys", "media command queue full; dropping hotkey")

    try:
        from momo_uta_app.platform_win import hotkeys
        resources.hotkeys = hotkeys
        result = hotkeys.install(on_hotkey)
        if result.get("failed"):
            diag.log("hotkeys", f"registered={result.get('registered')} failed={result.get('failed')}")
    except Exception as exc:
        diag.log("hotkeys", f"install failed: {exc}")
    return on_hotkey


def run_app(demo: bool = False, demo_auto: bool = False, *, zoom: float = 1.0,
            window_size: tuple[int, int] | None = None) -> None:
    lock = _acquire_instance_lock()
    if lock is None:
        _already_running()
        return
    resources = RuntimeResources(lock=lock)
    try:
        port = start_runtime(resources)
        import webview
        window_ref: dict = {"window": None}
        tray_ref: dict = {"tray": None}
        show = lambda: show_window(window_ref)
        quit_coordinator = QuitCoordinator(
            show_window=show,
            should_hide=lambda: (tray_ref["tray"] is not None
                                 and not tray_ref["tray"].stopped.is_set()),
            background_flush=lambda target: target.evaluate_js(
                momo_app_call("prepareBackgroundFlush")),
        )
        api = DesktopApi(lambda: window_ref.get("window"), quit_coordinator)
        width, height = window_size or (APP["window_width"], APP["window_height"])
        window = create_main_window(api, port, width=width, height=height, zoom=zoom)
        window_ref["window"] = window
        quit_coordinator.attach_window(window)
        bind_close(window, quit_coordinator)
        if demo:
            from momo_uta_app import demo as DEMO
            DEMO.install(window, auto=demo_auto)

        ready = threading.Event()
        window.events.shown += lambda: ready.set()
        on_hotkey = install_hotkeys(window, resources, ready)
        control_queue: "queue.Queue[str]" = queue.Queue()
        window_actions: dict[str, object] = {}

        def controls():
            while True:
                name = control_queue.get()
                action = window_actions.get(name)
                if action is not None:
                    try:
                        threading.Thread(target=action, daemon=True,
                                         name=f"window-{name}").start()
                    except Exception as exc:
                        diag.log("app", f"window command {name} failed: {exc}")

        threading.Thread(target=controls, daemon=True, name="window-controls").start()

        def check_update():
            try:
                window.evaluate_js("window.MomoApp && window.MomoApp.checkUpdate && window.MomoApp.checkUpdate()")
            except Exception as exc:
                diag.log("update", f"菜单检查更新失败: {exc}")

        def show_about():
            try:
                window.evaluate_js("window.MomoApp && window.MomoApp.showAbout && window.MomoApp.showAbout()")
            except Exception as exc:
                diag.log("app", f"显示关于对话框失败: {exc}")

        window_actions.update({"show": show, "quit": quit_coordinator.request_quit,
                               "update": check_update, "about": show_about})
        try:
            from momo_uta_app.platform_win.tray import Tray
            tray = Tray(
                BUNDLE / "assets" / "momo-uta-logo.png",
                show=lambda: control_queue.put("show"),
                toggle=lambda: on_hotkey("toggle"),
                previous=lambda: on_hotkey("prev"),
                next_track=lambda: on_hotkey("next"),
                update=lambda: control_queue.put("update"),
                about=lambda: control_queue.put("about"),
                about_label=f"关于 桃歌 v{__version__}",
                quit_app=lambda: control_queue.put("quit"),
            )
            if tray.start():
                resources.tray = tray
                tray_ref["tray"] = tray
            else:
                diag.log("tray", f"tray unavailable: {tray.error or 'setup timeout'}")
                tray.stop()
        except Exception as exc:
            diag.log("tray", f"tray unavailable: {exc}")
        try:
            webview.start(gui="edgechromium")
        except Exception as exc:
            if _is_pythonnet_error(exc):
                raise RuntimeError(_WINDOWS_CLR_HELP + f"\n\n详细信息：{exc}") from exc
            raise RuntimeError(
                "无法启动 Microsoft Edge WebView2。请安装或修复最新版 WebView2 Runtime，"
                f"然后重新启动桃歌。\n\n详细信息：{exc}") from exc
    finally:
        stop_runtime(resources)
