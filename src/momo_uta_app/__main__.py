#!/usr/bin/env python3
"""桌面应用：在随机端口起服务，用系统 webview 开窗口。这是唯一入口。

开发时也可 `python -m momo_uta_app`；正式使用 `make app`。
"""
from __future__ import annotations

import sys
import os
import queue
import threading
from pathlib import Path

import webview
from webview import FileDialog
from webview.menu import Menu, MenuAction

from momo_yomi.config import APP
from momo_yomi.paths import BUNDLE, bootstrap

from momo_player.core import library as LIB
from momo_player.core import vocals as VOC
from momo_player.http.server import make_server
from momo_player.http.routes import TOKEN
from momo_player.core import cache_cleanup as CACHE_CLEAN
from momo_player.core import jobs as JOBS
from momo_player.core import tools as TOOLS
from momo_player.core.platform_win.paths import safe_filename as _safe_windows_filename
from momo_player.version import __version__

from momo_uta_app import logsetup
from momo_uta_app.desktop_bridge import momo_app_call


def _wait_for_shutdown(window, attempt: int, timeout: float = 5.0) -> bool | None:
    """等完整的 JS Promise 回调返回后再允许销毁窗口。"""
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


def _run_demucs() -> None:
    """thin/开发环境兼容的 Demucs 子进程入口，不启动窗口。"""
    import importlib
    import traceback
    from momo_yomi.paths import CACHE

    try:
        demucs_main = importlib.import_module("demucs.separate").main
        sys.argv = ["demucs", *sys.argv[2:]]
        demucs_main()
    except BaseException:
        try:
            log_path = CACHE / "demucs-child.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        raise


def _show_startup_error(exc: Exception) -> None:
    """启动失败时给用户一个可见出口；日志仍保留完整 traceback。"""
    import traceback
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
            log_path = CACHE / "app.log"
            ctypes.windll.user32.MessageBoxW(
                None, detail[:1200] + "\n\n日志：" + str(log_path),
                "桃歌启动失败", 0x10)
        except Exception:
            pass
        return
    try:
        from AppKit import NSAlert, NSApplication
        from momo_yomi.paths import CACHE
        alert = NSAlert.alloc().init()
        alert.setMessageText_("桃歌启动失败")
        alert.setInformativeText_(detail[:1200] + "\n\n日志：" + str(CACHE / "app.log"))
        alert.addButtonWithTitle_("退出")
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        alert.runModal()
    except Exception:
        pass


_ZONE_STREAM = ":Zone.Identifier"
_CLR_ERROR_MARKERS = ("python.runtime", "pythonnet", "clr_loader")
_WINDOWS_CLR_HELP = (
    "无法加载 .NET 运行时（pythonnet），窗口无法启动。请检查：\n"
    "1. 下载的 ZIP 是否完整解压（不要直接从压缩包内运行）；\n"
    "2. 是否已安装 .NET Framework 4.7.2 或更高版本（推荐 4.8）；\n"
    "3. 安全软件是否隔离了 _internal\\pythonnet\\runtime\\Python.Runtime.dll。"
)


def _strip_zone_identifiers(root: Path) -> int:
    """Best-effort removal of the Mark-of-the-Web ADS from extracted bundle files."""
    if os.name != "nt":
        return 0
    removed = 0
    try:
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                path = os.path.join(dirpath, name)
                try:
                    os.remove(path + _ZONE_STREAM)
                except OSError:
                    continue
                removed += 1
    except OSError:
        pass
    return removed


def _is_pythonnet_error(exc: BaseException) -> bool:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        text = f"{type(cur).__name__}: {cur}".lower()
        if any(marker in text for marker in _CLR_ERROR_MARKERS):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _check_windows_clr() -> None:
    """Fail fast with an actionable message before starting the server/UI."""
    if sys.platform != "win32":
        return
    try:
        import importlib
        importlib.import_module("clr")
    except Exception as e:
        raise RuntimeError(_WINDOWS_CLR_HELP + f"\n\n详细信息：{e}") from e


def _acquire_instance_lock(path: str | Path | None = None):
    """拿平台单实例锁；失败说明已有实例。"""
    if sys.platform == "win32":
        from momo_uta_app.platform_win.instance import acquire
        return acquire()
    try:
        import fcntl
    except ImportError:                       # pragma: no cover - macOS target
        return None
    from momo_yomi.paths import APP_LOCK
    p = Path(path) if path is not None else APP_LOCK
    p.parent.mkdir(parents=True, exist_ok=True)
    fh = open(p, "a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    return fh


def _already_running() -> None:
    """短暂提示已运行实例，并在 Windows 尽力唤醒已有窗口。"""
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
                return
            user32.MessageBoxW(None, "桃歌已经在运行。", "桃歌", 0x40 | 0x1000)
        except Exception:
            pass
        return
    try:
        from AppKit import NSAlert, NSApplication, NSModalPanelRunLoopMode
        from Foundation import NSRunLoop, NSTimer
        app = NSApplication.sharedApplication()
        alert = NSAlert.alloc().init()
        alert.setMessageText_("桃歌已经在运行")
        alert.setInformativeText_("请切换到已打开的窗口。")
        alert.addButtonWithTitle_("好")
        timer = NSTimer.timerWithTimeInterval_repeats_block_(
            1.5, False, lambda _t: app.abortModal())
        NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSModalPanelRunLoopMode)
        app.activateIgnoringOtherApps_(True)
        alert.runModal()
    except Exception:
        try:
            print("桃歌已经在运行", file=sys.stderr)
        except Exception:
            pass


def _set_windows_app_id() -> bool:
    """Set a stable taskbar grouping identity before the first window exists."""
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


def _run_app(demo: bool = False, demo_auto: bool = False) -> None:
    from momo_player.core import diag
    # 先抢单实例锁，避免第二个实例写日志/轮转第一个实例的日志。
    instance_lock = _acquire_instance_lock()
    if instance_lock is None:
        _already_running()
        return
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        # 从网络下载的 ZIP 解压后，文件带 Zone.Identifier；.NET 加载器会拒绝加载
        # 带该标记的 DLL（报 “Failed to resolve Python.Runtime.Loader.Initialize”）。
        # 启动时清掉残留标记，用户无需手动解除封锁。
        _strip_zone_identifiers(Path(sys.executable).resolve().parent)
    if sys.platform == "win32" and not _set_windows_app_id():
        diag.log("app", "SetCurrentProcessExplicitAppUserModelID failed")
    try:
        log_path = logsetup.setup()
    except Exception as e:
        log_path = None
        print(f"日志初始化失败：{e}", file=sys.stderr)
    sys.excepthook = logsetup.log_exception
    if log_path:
        print(f"日志：{log_path}")
    diag.log("app", f"frozen={getattr(sys, 'frozen', False)} exe={sys.executable} bundle={BUNDLE}")
    missing = TOOLS.missing_tools()
    if missing:
        diag.log("tools", "missing: " + ", ".join(missing))
    bootstrap()
    LIB.load_cache_for_playlists()
    VOC.cleanup(protected={v.get("uid") for _, v in LIB.snapshot()})
    CACHE_CLEAN.cleanup_startup()
    _check_windows_clr()

    srv = make_server(0)                     # 随机端口，不占 8766
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    VOC.start_model_prefetch()

    shutdown_lock = threading.Lock()
    shutdown = {"attempt": 0, "pending": False, "ok": False}

    class Api:
        """前端只调 pick_any()：一个对话框里文件、文件夹都能选，程序自己判断。"""

        def shutdown_ready(self, ok, attempt):
            with shutdown_lock:
                if not shutdown["pending"] or attempt != shutdown["attempt"]:
                    return {"ok": False}
                shutdown["ok"] = ok is True
                return {"ok": True}


        def open_data_dir(self):
            """用 Finder 打开当前用户数据目录；路径由后端决定，前端不硬编码。"""
            try:
                import subprocess
                from momo_yomi.paths import DATA
                DATA.mkdir(parents=True, exist_ok=True)
                if sys.platform == "win32":
                    subprocess.Popen(["explorer.exe", str(DATA)])
                elif sys.platform == "darwin":
                    subprocess.run(["open", str(DATA)], check=False)
                else:
                    subprocess.Popen(["xdg-open", str(DATA)])
                return {"ok": True, "path": str(DATA)}
            except Exception as e:
                return {"ok": False, "error": str(e)}

        def pick_any(self):
            """兼容旧前端入口；Windows 上退化为多选文件。"""
            if sys.platform == "win32":
                return self.pick_files()
            try:
                from AppKit import NSOpenPanel
                from PyObjCTools import AppHelper

                out: dict = {}
                done = threading.Event()

                def show():                    # NSOpenPanel 必须在主线程
                    try:
                        panel = NSOpenPanel.openPanel()
                        panel.setCanChooseFiles_(True)
                        panel.setCanChooseDirectories_(True)
                        panel.setAllowsMultipleSelection_(True)
                        panel.setPrompt_("导入")
                        panel.setMessage_("文件夹、音频或歌词都可以选")
                        out["paths"] = [u.path() for u in panel.URLs()] if panel.runModal() else []
                    except Exception:
                        out["paths"] = []
                    finally:
                        done.set()

                AppHelper.callAfter(show)
                done.wait(300)
                return out.get("paths", [])
            except Exception:
                r = webview.windows[0].create_file_dialog(FileDialog.FOLDER)
                return list(r) if r else []

        def open_url(self, url):
            """只允许打开本项目的 GitHub Release 页面。"""
            try:
                from urllib.parse import urlparse
                parsed = urlparse(str(url or ""))
                if (parsed.scheme != "https" or parsed.netloc != "github.com"
                        or not parsed.path.startswith("/KronosOceanus/momo_uta/releases/")):
                    return {"ok": False, "error": "不允许的链接"}
                import subprocess
                if sys.platform == "win32":
                    import os
                    os.startfile(parsed.geturl())
                elif sys.platform == "darwin":
                    subprocess.run(["open", parsed.geturl()], check=False)
                else:
                    subprocess.run(["xdg-open", parsed.geturl()], check=False)
                return {"ok": True}
            except Exception as e:
                return {"ok": False, "error": str(e)}

        def save_text(self, default_name: str, text: str, alt_text: str = ""):
            """保存文本；.lrc 扩展名写 alt_text（纯 LRC），其余写 text（.nhlrc）。"""
            try:
                r = webview.windows[0].create_file_dialog(
                    FileDialog.SAVE,
                    save_filename=_safe_windows_filename(default_name)
                    if sys.platform == "win32" else default_name)
                if not r:
                    return ""
                path = r if isinstance(r, str) else r[0]
                body = alt_text if (alt_text and path.lower().endswith(".lrc")) else text
                with Path(path).open("w", encoding="utf-8", newline="\n") as output:
                    output.write(body)
                return path
            except Exception:
                return ""

        def pick_lrc_text(self):
            """选一个 .lrc / .nhlrc，返回 {"name","text"}；取消返回空。"""
            try:
                r = webview.windows[0].create_file_dialog(
                    FileDialog.OPEN, allow_multiple=False,
                    file_types=("歌词 (*.lrc;*.nhlrc)", "全部文件 (*.*)"))
                if not r:
                    return {}
                path = r if isinstance(r, str) else r[0]
                return {"name": Path(path).name,
                        "text": Path(path).read_text(encoding="utf-8-sig", errors="ignore")}
            except Exception:
                return {}

        def pick_files(self):
            if sys.platform == "win32":
                from momo_uta_app.platform_win.dialogs import pick_files
                return pick_files(webview.windows[0])
            return webview.windows[0].create_file_dialog(
                FileDialog.OPEN, allow_multiple=True,
                file_types=("音频 (*.mp3;*.flac;*.wav;*.m4a)", "歌词 (*.lrc)"))

        def pick_folder(self):
            if sys.platform == "win32":
                from momo_uta_app.platform_win.dialogs import pick_folder
                return pick_folder(webview.windows[0])
            return []

    window_ref: dict = {"window": None}

    def show_window():
        try:
            w = window_ref.get("window")
            if w:
                w.show()
        except Exception:
            pass

    # 关闭窗口只隐藏，音频和全局热键继续；⌘Q 仍正常退出。
    if sys.platform == "darwin":
        try:
            from webview.platforms import cocoa

            class HideOnClose(cocoa.BrowserView.WindowDelegate):
                def windowShouldClose_(self, window):
                    i = cocoa.BrowserView.get_instance("window", window)
                    if i:
                        w = i.pywebview_window
                        # 隐藏窗口后仍让前端把当前 LRC 草稿落盘；不阻塞关闭。
                        def flush():
                            try:
                                w.evaluate_js(momo_app_call("prepareBackgroundFlush"))
                            except Exception:
                                pass
                        threading.Thread(target=flush, daemon=True,
                                         name="hide-flush").start()
                        w.hide()
                    return False

            class ReopenOnDock(cocoa.BrowserView.AppDelegate):
                def applicationShouldHandleReopen_hasVisibleWindows_(self, app, has_visible):
                    show_window()
                    return True

            cocoa.BrowserView.WindowDelegate = HideOnClose
            cocoa.BrowserView.AppDelegate = ReopenOnDock
        except Exception:
            pass

    window = webview.create_window(
        f"桃歌 v{__version__}", f"http://127.0.0.1:{port}/#token={TOKEN}",
        width=APP["window_width"], height=APP["window_height"],
        min_size=tuple(APP["window_min"]), js_api=Api(),
    )
    window_ref["window"] = window
    if demo:
        from momo_uta_app import demo as DEMO
        DEMO.install(window, auto=demo_auto)

    hotkey_q: "queue.Queue[str]" = queue.Queue(maxsize=32)
    control_q: "queue.Queue[str]" = queue.Queue()
    window_actions = {}
    webview_ready = threading.Event()
    hotkey_js = {name: momo_app_call(method) for name, method in
                 (("prev", "mediaPrev"), ("next", "mediaNext"), ("toggle", "mediaToggle"))}

    def media_worker():
        while True:
            name = hotkey_q.get()
            if name not in hotkey_js or not webview_ready.wait(30):
                continue
            try:
                window.evaluate_js(hotkey_js[name])
            except Exception:
                pass

    def control_worker():
        while True:
            name = control_q.get()
            action = window_actions.get(name)
            if action:
                try:
                    threading.Thread(target=action, daemon=True,
                                     name=f"window-{name}").start()
                except Exception as exc:
                    diag.log("app", f"window command {name} failed: {exc}")

    threading.Thread(target=media_worker, daemon=True, name="media-commands").start()
    threading.Thread(target=control_worker, daemon=True, name="window-controls").start()

    def on_hotkey(name):
        try:
            hotkey_q.put_nowait(name)
        except queue.Full:
            diag.log("hotkeys", "media command queue full; dropping hotkey")

    GLOBAL_KEYS = None
    try:
        if sys.platform == "win32":
            from momo_uta_app.platform_win import hotkeys as GLOBAL_KEYS
        else:
            from momo_uta_app import hotkeys as GLOBAL_KEYS
        hk = GLOBAL_KEYS.install(on_hotkey)
        if hk.get("failed"):
            diag.log("hotkeys", f"registered={hk.get('registered')} failed={hk.get('failed')}")
    except Exception as e:
        diag.log("hotkeys", f"install failed: {e}")

    allow_quit = {"value": False}
    quitting = {"value": False}
    quit_failures = {"value": 0}
    quit_lock = threading.RLock()
    tray_state = {"tray": None}
    explicit_quit = {"value": False}

    def force_quit():
        allow_quit["value"] = True
        try:
            # Closing the last WebView stops its Cocoa event loop and lets
            # Python run the drain below. NSApplication.terminate_ can exit
            # the process directly, bypassing the finally block.
            window.destroy()
        except Exception as e:
            diag.log("app", f"window destruction failed: {e}")

    def quit_failed(message: str, attempt: int) -> None:
        """保存失败后恢复窗口；忽略已过期的握手回调。"""
        with quit_lock:
            if shutdown["attempt"] != attempt:
                return
            quit_failures["value"] += 1
            failures = quit_failures["value"]
            quitting["value"] = False
            explicit_quit["value"] = False
        try:
            show_window()
        except Exception:
            pass
        try:
            window.evaluate_js(momo_app_call("done", message))
        except Exception:
            pass
        if failures >= 3:
            force_quit()

    def request_quit():
        with quit_lock:
            explicit_quit["value"] = True
        on_closing()

    def _background_flush(target):
        try:
            target.evaluate_js(momo_app_call("prepareBackgroundFlush"))
        except Exception:
            pass

    def on_closing():
        """Windows 关闭按钮隐藏窗口；菜单/托盘退出继续走保存握手。"""
        with quit_lock:
            if allow_quit["value"]:
                return True
            if quitting["value"]:
                return False
            should_hide = (sys.platform == "win32" and tray_state["tray"] is not None
                           and not tray_state["tray"].stopped.is_set()
                           and not explicit_quit["value"])
            if not should_hide:
                quitting["value"] = True
                with shutdown_lock:
                    attempt = shutdown["attempt"] + 1
                    shutdown.update(attempt=attempt, pending=True, ok=False)
        if should_hide:
            threading.Thread(target=_background_flush, args=(window,), daemon=True,
                             name="background-flush").start()
            try:
                window.hide()
                return False
            except Exception as e:
                diag.log("app", f"window hide failed; falling back to quit: {e}")
                with quit_lock:
                    explicit_quit["value"] = True
                    quitting["value"] = False
                return on_closing()

        def run():
            ok = _wait_for_shutdown(window, attempt)
            with quit_lock:
                with shutdown_lock:
                    if shutdown["attempt"] != attempt:
                        return
                    shutdown["pending"] = False
                    shutdown["ok"] = ok
            if ok is None:
                quit_failed("退出握手超时，已取消退出", attempt)
                return
            if not ok:
                quit_failed("保存失败，已取消退出", attempt)
                return
            with quit_lock:
                if shutdown["attempt"] != attempt:
                    return
                quit_failures["value"] = 0
            force_quit()

        threading.Thread(target=run, daemon=True, name="quit-save").start()
        return False

    if sys.platform == "win32":
        window.events.shown += lambda: webview_ready.set()
    else:
        webview_ready.set()
    window_actions.update({"show": show_window, "quit": request_quit})

    tray = None
    if sys.platform == "win32":
        try:
            from momo_uta_app.platform_win.tray import Tray
            tray = Tray(
                BUNDLE / "assets" / "momo-uta-logo.png",
                show=lambda: control_q.put("show"),
                toggle=lambda: hotkey_q.put("toggle"),
                previous=lambda: hotkey_q.put("prev"),
                next_track=lambda: hotkey_q.put("next"),
                update=lambda: control_q.put("update"),
                about=lambda: control_q.put("about"),
                about_label=f"关于 桃歌 v{__version__}",
                quit_app=lambda: control_q.put("quit"),
            )
            if tray.start():
                tray_state["tray"] = tray
            else:
                diag.log("tray", f"tray unavailable: {tray.error or 'setup timeout'}")
                tray.stop()
                tray = None
        except Exception as e:
            diag.log("tray", f"tray unavailable: {e}")

    def check_update_menu():
        try:
            window.evaluate_js("window.MomoApp && window.MomoApp.checkUpdate && window.MomoApp.checkUpdate()")
        except Exception as e:
            diag.log("update", f"菜单检查更新失败: {e}")

    def show_about():
        try:
            window.evaluate_js("window.MomoApp && window.MomoApp.showAbout && window.MomoApp.showAbout()")
        except Exception as e:
            diag.log("app", f"显示关于对话框失败: {e}")

    window_actions["update"] = check_update_menu
    window_actions["about"] = show_about
    try:
        if sys.platform == "win32":
            # 不传 menu：pywebview 在 Windows 上用 WinForms MenuStrip 渲染它，
            # 该控件不跟随深色主题，会在标题栏下留一条白带。这些命令改由托盘菜单提供。
            webview.start(gui="edgechromium")
        else:
            webview.start(menu=[
                Menu("__app__", [MenuAction("检查更新…", check_update_menu)]),
                Menu("窗口", [MenuAction("显示窗口", show_window)]),
            ])
    except Exception as e:
        if sys.platform == "win32":
            if _is_pythonnet_error(e):
                raise RuntimeError(_WINDOWS_CLR_HELP + f"\n\n详细信息：{e}") from e
            raise RuntimeError(
                "无法启动 Microsoft Edge WebView2。请安装或修复最新版 WebView2 Runtime，"
                f"然后重新启动桃歌。\n\n详细信息：{e}") from e
        raise
    finally:
        if tray is not None:
            try:
                tray.stop()
            except Exception as e:
                diag.log("tray", f"tray shutdown failed: {e}")
        try:
            if GLOBAL_KEYS is not None:
                GLOBAL_KEYS.uninstall()
        except Exception:
            pass
        try:
            srv.shutdown()
            srv.server_close()
        except Exception as e:
            diag.log("http", f"shutdown failed: {e}")
        pending = JOBS.shutdown()
        if pending:
            diag.log("job", f"shutdown: {len(pending)} canceling worker(s) did not drain")
        try:
            LIB.flush_indexes()
        except Exception as e:
            diag.log("library", f"shutdown flush failed: {e}")
        try:
            instance_lock.close()
        except Exception:
            pass


def main(demo: bool = False, demo_auto: bool = False) -> None:
    try:
        _run_app(demo=demo, demo_auto=demo_auto)
    except Exception as e:
        _show_startup_error(e)
        raise


if __name__ == "__main__":
    # PyInstaller 子进程需在入口处分流，否则会重新启动主窗口。
    import multiprocessing
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "--momo-demucs":
        _run_demucs()
    else:
        main(demo=("--demo" in sys.argv or "--demo-auto" in sys.argv),
             demo_auto="--demo-auto" in sys.argv)
