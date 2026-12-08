#!/usr/bin/env python3
"""桌面应用：在随机端口起服务，用系统 webview 开窗口。这是唯一入口。

开发时也可 `python -m momo_uta_app`；正式使用 `make app`。
"""
from __future__ import annotations

import sys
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


def _bundle_path() -> None:
    """让 full 包里的 ffmpeg 优先于系统 PATH。"""
    import os
    b = BUNDLE / "bin"
    if b.is_dir():
        os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")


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
    """full 包内 demucs 子进程入口，不启动窗口。"""
    import importlib
    demucs_main = importlib.import_module("demucs.separate").main
    sys.argv = ["demucs", *sys.argv[2:]]
    demucs_main()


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


def _acquire_instance_lock(path: str | Path | None = None):
    """拿平台单实例锁；失败说明已有实例。"""
    if sys.platform == "win32":
        from momo_uta_app.platform_win.instance import acquire
        return acquire()
    try:
        import fcntl
    except ImportError:                       # pragma: no cover - macOS target
        return None
    from momo_yomi.paths import ROOT
    p = Path(path) if path is not None else ROOT / "data" / "app.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    fh = open(p, "a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    return fh


def _already_running() -> None:
    """短暂提示已运行实例。"""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, "桃歌已经在运行。", "桃歌", 0x40 | 0x1000)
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


def _run_app(demo: bool = False, demo_auto: bool = False) -> None:
    from momo_player.core import diag
    # 先抢单实例锁，避免第二个实例写日志/轮转第一个实例的日志。
    instance_lock = _acquire_instance_lock()
    if instance_lock is None:
        _already_running()
        return
    try:
        log_path = logsetup.setup()
    except Exception as e:
        log_path = None
        print(f"日志初始化失败：{e}", file=sys.stderr)
    sys.excepthook = logsetup.log_exception
    if log_path:
        print(f"日志：{log_path}")
    diag.log("app", f"frozen={getattr(sys, 'frozen', False)} exe={sys.executable} bundle={BUNDLE}")
    _bundle_path()
    missing = TOOLS.missing_tools()
    if missing:
        diag.log("tools", "missing: " + ", ".join(missing))
    bootstrap()
    LIB.load_cache_for_playlists()
    VOC.cleanup(protected={v.get("uid") for _, v in LIB.snapshot()})
    CACHE_CLEAN.cleanup_startup()

    srv = make_server(0)                     # 随机端口，不占 8766
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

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
                subprocess.run(["open", str(DATA)], check=False)
                return {"ok": True, "path": str(DATA)}
            except Exception as e:
                return {"ok": False, "error": str(e)}

        def pick_any(self):
            """一个对话框，文件和文件夹都能选（NSOpenPanel 两个开关都打开）。"""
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
                subprocess.run(["open", parsed.geturl()], check=False)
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
            return webview.windows[0].create_file_dialog(
                FileDialog.OPEN, allow_multiple=True,
                file_types=("音频 (*.mp3;*.flac;*.wav;*.m4a)", "歌词 (*.lrc)"))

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

    hotkey_q: "queue.Queue[str]" = queue.Queue()
    hotkey_js = {name: momo_app_call(method) for name, method in
                 (("prev", "mediaPrev"), ("next", "mediaNext"), ("toggle", "mediaToggle"))}

    def hotkey_worker():
        while True:
            name = hotkey_q.get()
            js = hotkey_js.get(name)
            if js:
                try:
                    window.evaluate_js(js)
                except Exception:
                    pass

    threading.Thread(target=hotkey_worker, daemon=True, name="hotkeys").start()

    def on_hotkey(name):
        # Carbon 回调在主线程；evaluate_js 不能在主线程等自己。排队给单个 worker。
        hotkey_q.put(name)

    GLOBAL_KEYS = None
    try:
        from momo_uta_app import hotkeys as GLOBAL_KEYS
        hk = GLOBAL_KEYS.install(on_hotkey)
        if hk.get("failed"):
            from momo_player.core import diag
            diag.log("hotkeys", f"registered={hk.get('registered')} failed={hk.get('failed')}")
    except Exception:
        pass

    allow_quit = {"value": False}
    quitting = {"value": False}
    quit_failures = {"value": 0}

    def force_quit():
        allow_quit["value"] = True
        try:
            # Closing the last WebView stops its Cocoa event loop and lets
            # Python run the drain below. NSApplication.terminate_ can exit
            # the process directly, bypassing the finally block.
            window.destroy()
        except Exception as e:
            diag.log("app", f"window destruction failed: {e}")

    def quit_failed(message: str) -> None:
        """保存失败时把隐藏的窗口拉回来；连续失败 3 次才强制退出。"""
        quit_failures["value"] += 1
        try:
            show_window()
        except Exception:
            pass
        try:
            window.evaluate_js(momo_app_call("done", message))
        except Exception:
            pass
        if quit_failures["value"] >= 3:
            try:
                window.evaluate_js(momo_app_call("done", "连续保存失败，强制退出"))
            except Exception:
                pass
            force_quit()
            return
        quitting["value"] = False

    def on_closing():
        """Cmd+Q 时先让前端保存；窗口关闭按钮已经在 Cocoa 层改为隐藏。"""
        if allow_quit["value"]:
            return True
        if quitting["value"]:
            return False
        quitting["value"] = True
        with shutdown_lock:
            attempt = shutdown["attempt"] + 1
            shutdown.update(attempt=attempt, pending=True, ok=False)

        def run():
            ok = _wait_for_shutdown(window, attempt)
            with shutdown_lock:
                shutdown["pending"] = False
                shutdown["ok"] = ok
            if ok is None:
                # The JS API thread may still be waiting for its return-value
                # callback. Keep the window alive and let quit be retried.
                quit_failed("退出握手超时，已取消退出")
                return
            if not ok:
                quit_failed("保存失败，已取消退出")
                return
            quit_failures["value"] = 0
            # _wait_for_shutdown returns only after pywebview has delivered
            # shutdown_ready's return value back to this JS Promise.
            force_quit()

        threading.Thread(target=run, daemon=True, name="quit-save").start()
        return False

    window.events.closing += on_closing

    def check_update_menu():
        try:
            window.evaluate_js("window.MomoApp && window.MomoApp.checkUpdate && window.MomoApp.checkUpdate()")
        except Exception as e:
            diag.log("update", f"菜单检查更新失败: {e}")

    try:
        webview.start(menu=[
            Menu("__app__", [MenuAction("检查更新…", check_update_menu)]),
            Menu("窗口", [MenuAction("显示窗口", show_window)]),
        ])
    finally:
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
    # PyInstaller + torch/demucs: 子进程会重新执行本可执行文件。
    # 不先 freeze_support，它们会进入 main()，再开一个窗口。
    import multiprocessing
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "--momo-demucs":
        _run_demucs()
    else:
        main(demo=("--demo" in sys.argv or "--demo-auto" in sys.argv),
             demo_auto="--demo-auto" in sys.argv)
