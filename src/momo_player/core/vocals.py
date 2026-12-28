#!/usr/bin/env python3
"""人声分离：demucs 两轨模式跑一次，缓存 16k 单声道人声 + 元数据。

只做三件事：
  1. 队列化调用 demucs（串行，一条一条跑）
  2. 把 vocals.wav 转成 16k 单声道（波形与判定只用它）
  3. 算"有没有人声"的指标，写进 meta.json
"""
from __future__ import annotations

import array
import importlib.util
import math
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from queue import Queue

from momo_yomi.config import VC
from . import diag
from . import fsio as FS
from . import media as MEDIA
from . import tools as TOOLS
from .platform_win import console as WIN_CONSOLE
from momo_yomi.paths import CACHE, VOCALS

TMP_ROOT = VOCALS.parent / "tmp" / "vocals"
MODEL = VC["model"]
MIN_RATIO = VC["ratio_min"]          # 有唱帧占比超过它 → 认为有人声
FRAME = VC["frame_sec"]              # VAD 帧长（秒）
SAMPLE_RATE = VC["sample_rate"]
DEFAULT_MAX_BYTES = 8 * 1024 ** 3

_ACTIVE = frozenset({"queued", "running", "canceling"})
_lock = threading.RLock()
_worker: threading.Thread | None = None


class Cancelled(RuntimeError):
    """用户或任务编排主动取消，不是分离失败。"""


class SeparationTimeout(RuntimeError):
    """排队或子进程超出人声分离预算。"""

    code = "timeout"


class SeparationMediaError(RuntimeError):
    """A momo-media failure whose stable helper code reaches the API state."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class AudioChanged(RuntimeError):
    """The source audio changed while a separation job was running."""

    code = "input_changed"


class Ticket:
    """同一 uid 的一次执行；等待方持有它直到观察到该次终态。"""

    def __init__(self, uid: str, begin_commit=None):
        self._uid = uid
        self._begin_commit = begin_commit
        self._queued_at = time.monotonic()
        self._cancel = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._committed = False
        self._state = {"state": "queued", "since": time.time()}


_queue: Queue[tuple[Ticket, str]] = Queue()
_states: dict[str, Ticket] = {}

# Demucs 4.1 can use the Hugging Face checkpoint cache and the legacy Torch
# checkpoint cache. Prefetch only downloads cache files; it must not import
# torch or construct a separation model on the UI startup path.
_MODEL_REPO = "adefossez/HTDemucs"
_MODEL_FILES = ("htdemucs.yaml", "955717e8.safetensors")
_MODEL_TORCH_FILES = ("955717e8-8726e21a.th",)
_MODEL_LOCK = threading.RLock()
_MODEL_STATUS: dict[str, object] = {"state": "idle", "error": None, "updated": time.time()}
_MODEL_EVENT = threading.Event()
_MODEL_EVENT.set()
_MODEL_THREAD: threading.Thread | None = None


def _model_cache_paths() -> tuple[Path, Path, Path]:
    torch_home = CACHE / "torch"
    hf_home = CACHE / "huggingface"
    return torch_home, hf_home, hf_home / "hub"


def _model_env(base: dict | None = None) -> dict:
    torch_home, hf_home, hf_hub_cache = _model_cache_paths()
    env = dict(os.environ if base is None else base)
    torch_home.mkdir(parents=True, exist_ok=True)
    hf_hub_cache.mkdir(parents=True, exist_ok=True)
    env["TORCH_HOME"] = str(torch_home)
    env["HF_HOME"] = str(hf_home)
    env["HF_HUB_CACHE"] = str(hf_hub_cache)
    endpoint = VC.get("hf_endpoint")
    if endpoint:
        env.setdefault("HF_ENDPOINT", str(endpoint))
    return env


def _model_prefetch_supported() -> bool:
    if MODEL != "htdemucs":
        return False
    try:
        return importlib.util.find_spec("demucs") is not None
    except (ImportError, ValueError):
        return False


def _model_cached() -> bool:
    """Check known model caches without importing torch/demucs."""
    _, _, hf_hub_cache = _model_cache_paths()
    try:
        from huggingface_hub import try_to_load_from_cache
        if all(
            isinstance(path, str) and Path(path).is_file()
            for filename in _MODEL_FILES
            for path in (try_to_load_from_cache(
                _MODEL_REPO, filename, cache_dir=str(hf_hub_cache)),)
        ):
            return True
    except Exception:
        pass
    torch_home, _, _ = _model_cache_paths()
    checkpoints = torch_home / "hub" / "checkpoints"
    return any((checkpoints / filename).is_file() for filename in _MODEL_TORCH_FILES)


def _apply_model_env() -> dict:
    env = _model_env()
    os.environ.update({key: env[key] for key in ("TORCH_HOME", "HF_HOME", "HF_HUB_CACHE", "HF_ENDPOINT")
                       if key in env})
    return env


def _download_model() -> None:
    _, _, hf_hub_cache = _model_cache_paths()
    _apply_model_env()
    from huggingface_hub import hf_hub_download
    for filename in _MODEL_FILES:
        hf_hub_download(repo_id=_MODEL_REPO, filename=filename,
                        cache_dir=str(hf_hub_cache))


def _model_set_state(state: str, *, error: str | None = None) -> None:
    with _MODEL_LOCK:
        _MODEL_STATUS.update(state=state, error=error[:300] if error else None,
                             updated=time.time())


def _model_mark_ready_after_use() -> None:
    """A successful Demucs run proves the model is usable after a failed prefetch."""
    with _MODEL_LOCK:
        if _MODEL_STATUS.get("state") != "unavailable":
            _MODEL_STATUS.update(state="ready", error=None, updated=time.time())


def _run_model_prefetch() -> None:
    try:
        _apply_model_env()
        if _model_cached():
            _model_set_state("ready")
            return
        _model_set_state("downloading")
        _download_model()
        _model_set_state("ready")
    except Exception as exc:
        diag.log("vocals.model", f"prefetch failed: {exc}")
        _model_set_state("failed", error=str(exc))
    finally:
        _MODEL_EVENT.set()


def model_prefetch_status() -> dict:
    """Return model preparation and capability state without importing Demucs."""
    with _MODEL_LOCK:
        status = dict(_MODEL_STATUS)
    available = installed()
    return {**status, "available": available,
            "reason": None if available else "no_demucs",
            "modelState": status.get("state", "idle")}


def start_model_prefetch() -> dict:
    """Start one background model download after startup; never block the UI."""
    global _MODEL_THREAD
    if not _model_prefetch_supported():
        _model_set_state("unavailable")
        _MODEL_EVENT.set()
        return model_prefetch_status()
    with _MODEL_LOCK:
        if _MODEL_STATUS.get("state") in ("checking", "downloading", "ready", "unavailable"):
            return dict(_MODEL_STATUS)
        if _MODEL_THREAD is not None and _MODEL_THREAD.is_alive():
            return dict(_MODEL_STATUS)
        _MODEL_STATUS.update(state="checking", error=None, updated=time.time())
        _MODEL_EVENT.clear()
        _MODEL_THREAD = threading.Thread(target=_run_model_prefetch, daemon=True,
                                         name="vocals-model-prefetch")
        _MODEL_THREAD.start()
        return dict(_MODEL_STATUS)


def wait_model_prefetch(*, cancel_requested=lambda: False,
                        timeout: float | None = None) -> None:
    """Wait for shared prefetch, bounded by the vocals run budget."""
    event = _MODEL_EVENT
    deadline = time.monotonic() + (float(VC["run_timeout_s"]) if timeout is None else max(0, timeout))
    while not event.is_set():
        if cancel_requested():
            raise Cancelled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SeparationTimeout("等待人声模型准备超时")
        event.wait(min(0.1, remaining))
    if cancel_requested():
        raise Cancelled()


def paths(uid: str) -> tuple[Path, Path, Path]:
    directory = VOCALS / str(uid)
    return directory, directory / "vocals.wav", directory / "meta.json"


def _safe_uid_directory(directory: Path, *, create: bool = False) -> Path:
    """Return a cache UID directory only when it is a direct child of VOCALS."""
    if _is_reparse_point(VOCALS):
        raise RuntimeError("VOCALS 缓存根目录不能是符号链接或 junction")
    root = VOCALS.resolve()
    try:
        if directory.absolute().parent != VOCALS.absolute():
            raise RuntimeError("缓存 UID 目录必须是 VOCALS 的直接子目录")
    except OSError as error:
        raise RuntimeError("缓存 UID 目录无效") from error
    if _is_reparse_point(directory):
        raise RuntimeError("缓存 UID 目录不能是符号链接或 junction")
    if create:
        directory.mkdir(parents=True, exist_ok=True)
    if _is_reparse_point(directory) or not directory.is_dir():
        raise RuntimeError("缓存 UID 目录无效")
    resolved = directory.resolve()
    if resolved.parent != root:
        raise RuntimeError("缓存 UID 目录越界")
    return resolved


def _generation_name(value: object) -> bool:
    return (isinstance(value, str) and 16 <= len(value) <= 64
            and all(c in "0123456789abcdef" for c in value))


def meta(uid: str) -> dict | None:
    with _lock:
        directory, _wav, marker = paths(uid)
        try:
            directory = _safe_uid_directory(directory)
        except (OSError, RuntimeError):
            return None
        marker_path = directory / marker.name
        if marker_path.is_symlink() or not marker_path.is_file():
            return None
        out = FS.read_json(marker_path, None)
        if not isinstance(out, dict):
            return None
        return out if out.get("model", MODEL) == MODEL else None


def _meta_marker(uid: str) -> bool:
    """Whether a safe UID directory has a meta marker, even if it is malformed."""
    directory, _wav, marker = paths(uid)
    try:
        if directory.absolute().parent != VOCALS.absolute() or _is_reparse_point(directory):
            return False
        return marker.exists() or marker.is_symlink()
    except OSError:
        return False


def cache_files(uid: str, metadata: dict | None = None) -> dict | None:
    with _lock:
        return _cache_files_unlocked(str(uid), metadata)


def _cache_files_unlocked(uid: str, metadata: dict | None = None) -> dict | None:
    """Return only files named by a valid schema-2 manifest."""
    metadata = meta(uid) if metadata is None else metadata
    if not isinstance(metadata, dict) or metadata.get("schema") != 2:
        return None
    generation = metadata.get("cache_generation")
    files = metadata.get("files")
    if not _generation_name(generation) or not isinstance(files, dict):
        return None
    if metadata.get("has_vocals") is False:
        return {} if metadata.get("has_accompaniment") is False and not files else None
    if metadata.get("has_vocals") is not True or metadata.get("has_accompaniment") is not True:
        return None
    expected = {"vocals": f"vocals-{generation}.wav",
                "accompaniment": f"accompaniment-{generation}.wav"}
    if files != expected:
        return None
    if metadata.get("accompaniment") != {
            "format": "wav", "sample_rate": 44_100, "channels": 2}:
        return None
    try:
        directory = _safe_uid_directory(VOCALS / str(uid))
    except (OSError, RuntimeError):
        return None
    out = {}
    for key, filename in expected.items():
        path = directory / filename
        try:
            st = path.lstat()
            if path.is_symlink() or not path.is_file() or st.st_size <= 0:
                return None
            if path.resolve().parent != directory:
                return None
        except OSError:
            return None
        out[key] = path
    return out


def cache_snapshot(uid: str) -> tuple[str, dict | None, dict | None]:
    """Derive cache validity, metadata, and resolved generation files once."""
    uid = str(uid)
    with _lock:
        cached = meta(uid)
        if cached is None:
            return ("invalid", None, None) if _meta_marker(uid) else ("none", None, None)
        files = cache_files(uid, cached)
        if files is None:
            return "invalid", cached, None
        return ("pure" if not files else "ready"), cached, files


def cache_state(uid: str) -> str:
    return cache_snapshot(str(uid))[0]


def _touch(uid: str, m: dict) -> None:
    try:
        with _lock:
            directory, _wav, marker = paths(uid)
            directory = _safe_uid_directory(directory)
            marker = directory / marker.name
            if marker.is_symlink() or not marker.is_file():
                return
            current = FS.read_json(marker, None)
            if (not isinstance(current, dict)
                    or current.get("schema") != 2
                    or current.get("cache_generation") != m.get("cache_generation")):
                return
            current["last_used"] = int(time.time())
            FS.atomic_write_json(marker, current, indent=1)
    except (OSError, TypeError, ValueError):
        pass


def _snapshot(ticket: Ticket, uid: str, *, include_ticket: bool = False) -> dict:
    with _lock:
        st = dict(ticket._state)
    st["uid"] = uid
    if include_ticket:
        st["ticket"] = ticket
    return st


def status(uid: str, ticket: Ticket | None = None) -> dict:
    uid = str(uid)
    with _lock:
        current = _states.get(uid)
        if ticket is not None:
            return _snapshot(ticket, uid)
        if current and current._state["state"] in _ACTIVE:
            return _snapshot(current, uid)
        cache_status, cached, _files = cache_snapshot(uid)
        if cache_status in {"ready", "pure"}:
            return {"state": "done", **cached, "uid": uid}
        if cache_status == "invalid":
            return {"state": "none", "cache_state": "invalid", "uid": uid}
        return _snapshot(current, uid) if current else {"state": "none", "uid": uid}


def ensure(uid: str, audio: str, *, begin_commit=None) -> dict:
    """Return a validated cache or enqueue one shared ticketed separation."""
    uid = str(uid)
    with _lock:
        current = _states.get(uid)
        if current and current._state["state"] in _ACTIVE:
            return _snapshot(current, uid, include_ticket=current._state["state"] != "canceling")
        cache_status, cached, _files = cache_snapshot(uid)
        if cache_status in {"ready", "pure"}:
            _touch(uid, cached)
            return {"state": "done", **cached, "uid": uid}
        ticket = Ticket(uid, begin_commit=begin_commit)
        _states[uid] = ticket
        _queue.put((ticket, str(audio)))
        _start_worker()
        return _snapshot(ticket, uid, include_ticket=True)


def active() -> list[dict]:
    with _lock:
        return [_snapshot(ticket, uid) for uid, ticket in _states.items()
                if ticket._state["state"] in _ACTIVE]


def _is_canceled(uid: str | None, ticket: Ticket | None = None) -> bool:
    if ticket is None:
        return False
    return ticket._cancel.is_set()


def _kill_proc(ticket: Ticket | None, process: subprocess.Popen | None = None) -> None:
    p = process or (ticket._proc if ticket else None)
    if not p:
        return
    if os.name == "nt":
        p.stop()
        return
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def cancel(uid: str, include_running: bool = True,
           ticket: Ticket | None = None) -> dict:
    """Cancel one uid or the supplied execution ticket; never a later retry."""
    uid = str(uid)
    with _lock:
        current = _states.get(uid)
        selected = ticket or current
        if selected is None or selected._uid != uid:
            return {"ok": True, "uid": uid, "state": "none"}
        if ticket is None and selected is not current:
            return _snapshot(selected, uid)
        state = selected._state["state"]
        if state not in _ACTIVE or selected._committed:
            return {"ok": True, **_snapshot(selected, uid)}
        if state == "running" and not include_running:
            return {"ok": False, **_snapshot(selected, uid), "error": "任务正在执行"}
        selected._cancel.set()
        if state == "queued":
            selected._state = {"state": "canceled", "error": "已取消",
                               "error_code": "canceled", "since": time.time()}
            return {"ok": True, **_snapshot(selected, uid)}
        selected._state = {"state": "canceling", "since": time.time()}
        proc = selected._proc
    if proc:
        _kill_proc(selected)
    return {"ok": True, **_snapshot(selected, uid)}


def cancel_all(include_running: bool = True) -> list[dict]:
    with _lock:
        tickets = [(u, t) for u, t in _states.items()
                   if t._state["state"] in _ACTIVE]
    return [cancel(u, include_running=include_running, ticket=t)
            for u, t in tickets]


def _discard_outputs(uid: str) -> None:
    # Separation output stays in a private staging directory until commit.
    # Never delete a prior generation when canceling a replacement run.
    return


def _start_worker() -> None:
    global _worker
    if _worker and _worker.is_alive():
        return
    _worker = threading.Thread(target=_run, daemon=True, name="vocals")
    _worker.start()


def _finish(ticket: Ticket, state: str, *, error: str | None = None,
            error_code: str | None = None, result: dict | None = None) -> None:
    uid = ticket._uid
    with _lock:
        if ticket._cancel.is_set() and state == "done":
            _discard_outputs(uid)
            state, error, error_code, result = "canceled", "已取消", "canceled", None
        snap = {"state": state, "since": time.time()}
        if state == "done" and isinstance(result, dict):
            snap.update(result)
        if error is not None:
            snap["error"] = error[:300]
        if error_code:
            snap["error_code"] = error_code
        ticket._state = snap
        if _states.get(uid) is ticket:
            _states[uid] = ticket


def _run() -> None:
    while True:
        ticket, audio = _queue.get()
        uid = ticket._uid
        with _lock:
            if _states.get(uid) is not ticket or ticket._state["state"] != "queued":
                _queue.task_done()
                continue
            canceled = ticket._cancel.is_set()
            expired = time.monotonic() - ticket._queued_at > float(VC["queue_timeout_s"])
            if not canceled and not expired:
                ticket._state = {"state": "running", "since": time.time()}
        if canceled or expired:
            if canceled:
                _discard_outputs(uid)
                _finish(ticket, "canceled", error="已取消", error_code="canceled")
            else:
                _finish(ticket, "failed", error="人声分离排队超时", error_code="timeout")
            _queue.task_done()
            continue
        result = None
        try:
            result = _separate(uid, audio, ticket=ticket)
            final = ("done", None, None)
        except Cancelled as e:
            final = ("canceled", str(e) or "已取消", "canceled")
        except Exception as e:
            canceled = ticket._cancel.is_set() or getattr(e, "code", None) == "canceled"
            final = (("canceled", str(e) or "已取消", "canceled") if canceled
                     else ("failed", str(e), getattr(e, "code", None)))
        if ticket._cancel.is_set() or final[0] == "canceled":
            _discard_outputs(uid)
            final = ("canceled", final[1] or "已取消", "canceled")
        _finish(ticket, final[0], error=final[1], error_code=final[2],
                result=result if final[0] == "done" else None)
        _queue.task_done()


def installed() -> bool:
    return TOOLS.demucs_available()


def _demucs_cmd() -> list[str]:
    """Prefer an explicit external command; frozen apps must have a real entrypoint."""
    diag.log("vocals", f"demucs resolve frozen={getattr(sys, 'frozen', False)} exe={sys.executable}")
    explicit = os.environ.get("MOMO_DEMUCS")
    if explicit:
        found = TOOLS.find_tool("demucs", "MOMO_DEMUCS")
        if found:
            return [found]
        raise RuntimeError(f"MOMO_DEMUCS 指定的 Demucs 命令不可用：{explicit}")
    try:
        import importlib
        importlib.import_module("demucs")
        if getattr(sys, "frozen", False):
            return [sys.executable, "--momo-demucs"]
    except Exception:
        pass
    found = TOOLS.find_tool("demucs", "MOMO_DEMUCS")
    if found:
        return [found]
    if getattr(sys, "frozen", False):
        raise RuntimeError("当前冻结应用未包含 Demucs，也未找到外部 Demucs。请安装 full 版或设置有效的 MOMO_DEMUCS 路径。")
    return [sys.executable, "-m", "demucs"]


def _input_version(audio: str | Path) -> tuple[int, ...]:
    """Fingerprint source identity and mutation-sensitive stats on POSIX/Windows."""
    st = os.stat(audio)
    # Windows st_ctime is creation time, not a mutation timestamp. On POSIX it
    # remains useful for detecting metadata/content changes beyond mtime.
    identity = (int(getattr(st, "st_dev", 0) or 0),
                int(getattr(st, "st_ino", 0) or 0))
    mtime_ns = getattr(st, "st_mtime_ns", None)
    if mtime_ns is None:
        mtime_ns = int(st.st_mtime * 1e9)
    ctime_ns = 0
    if os.name != "nt":
        ctime_ns = getattr(st, "st_ctime_ns", None)
        if ctime_ns is None:
            ctime_ns = int(st.st_ctime * 1e9)
    return (*identity, int(st.st_size), int(mtime_ns), int(ctime_ns))


def _require_current_input(audio: str | Path, expected: tuple[int, ...]) -> None:
    try:
        current = _input_version(audio)
    except OSError as error:
        raise AudioChanged("音频文件在分离期间已被删除或替换") from error
    if current != expected:
        raise AudioChanged("音频文件在分离期间发生变化，未发布缓存")


def _required_demucs_space(duration: float) -> int:
    """Conservative disk estimate for source WAV, Demucs stems and staging."""
    # A 44.1 kHz stereo PCM stream is about 176.4 kB/s. Budget six copies for
    # the converted input, Demucs intermediates, and normalized cache outputs.
    return max(64 * 1024 ** 2, int(max(0.0, float(duration)) * 44_100 * 2 * 2 * 6))


def _is_reparse_point(path: Path) -> bool:
    """Detect symlinks and Windows junction/reparse directories without following."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        attrs = getattr(path.lstat(), "st_file_attributes", 0)
        return bool(attrs & getattr(__import__("stat"), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _run_process(cmd: list[str], *, timeout: float, env: dict | None = None,
                 timeout_message: str = "人声分离执行超时", uid: str | None = None,
                 ticket: Ticket | None = None, low_priority: bool = False):
    """Run an isolated process group; always terminate and reap before return."""
    if _is_canceled(uid, ticket):
        raise Cancelled()
    with tempfile.TemporaryFile(mode="w+t") as out_file, tempfile.TemporaryFile(mode="w+t") as err_file:
        spawn = WIN_CONSOLE.popen if os.name == "nt" else subprocess.Popen
        options = ({"creationflags": WIN_CONSOLE.CREATE_BELOW_NORMAL_PRIORITY_CLASS}
                   if os.name == "nt" and low_priority
                   else ({} if os.name == "nt" else {"start_new_session": True}))
        p = spawn(cmd, stdout=out_file, stderr=err_file, text=True, env=env, **options)
        if ticket:
            ticket._proc = p
        try:
            if _is_canceled(uid, ticket):
                _kill_proc(ticket)
            try:
                p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                if _is_canceled(uid, ticket):
                    raise Cancelled()
                raise SeparationTimeout(timeout_message)
            if _is_canceled(uid, ticket):
                raise Cancelled()
            out_file.seek(0)
            err_file.seek(0)
            return subprocess.CompletedProcess(cmd, p.returncode, out_file.read(), err_file.read())
        finally:
            try:
                if p.poll() is None:
                    _kill_proc(ticket, p)
                    if os.name != "nt":
                        p.wait()
            finally:
                if ticket and ticket._proc is p:
                    ticket._proc = None


def _bundled_model_repo_args() -> list[str]:
    """W-04 no longer uses a checkpoint repository bundled in the package."""
    return []


def _raise_media_error(error: MEDIA.MediaError) -> None:
    if error.code == "cancelled":
        raise Cancelled() from error
    if error.code == "timeout":
        raise SeparationTimeout(str(error)) from error
    detail = f"原生媒体处理失败 [{error.code}]：{error}"
    if error.diagnostic:
        detail += f" ({error.diagnostic})"
    raise SeparationMediaError(error.code, detail) from error


def _publish(directory: Path, meta_path: Path, staged: dict, metadata: dict) -> None:
    """Publish immutable generation files, then atomically switch meta.json."""
    directory = _safe_uid_directory(directory)
    if meta_path.is_symlink() or meta_path.resolve().parent != directory:
        raise RuntimeError("缓存 meta 路径越界")
    generation = metadata["cache_generation"]
    destinations = {
        "vocals": directory / f"vocals-{generation}.wav",
        "accompaniment": directory / f"accompaniment-{generation}.wav",
    }
    published = []
    try:
        if metadata["has_vocals"]:
            for key in ("vocals", "accompaniment"):
                source = Path(staged[key])
                if not source.is_file() or source.stat().st_size <= 0:
                    raise RuntimeError(f"缓存 staged 文件无效：{key}")
                os.replace(source, destinations[key])
                published.append(destinations[key])
        FS.atomic_write_json(meta_path, metadata, indent=1)
    except Exception:
        for path in published:
            try:
                path.unlink()
            except OSError:
                pass
        raise


def _separate(uid: str, audio: str, *, ticket: Ticket | None = None) -> dict:
    if not installed():
        if getattr(sys, "frozen", False):
            raise RuntimeError("当前冻结应用未包含 Demucs，也未找到外部 Demucs。请安装 full 版或设置有效的 MOMO_DEMUCS 路径。")
        raise RuntimeError("未找到可用的 Demucs；请安装 Demucs 或设置 MOMO_DEMUCS 路径")
    try:
        input_version = _input_version(audio)
    except OSError as error:
        raise SeparationMediaError("input_missing", "音频文件不存在或不可读取") from error
    d, _legacy_wav, meta_path = paths(uid)
    _safe_uid_directory(d, create=True)
    base_meta = meta(uid)
    base_generation = (base_meta.get("cache_generation")
                       if isinstance(base_meta, dict) and base_meta.get("schema") == 2
                       else None)
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="job-", dir=TMP_ROOT))
    try:
        media_timeout = float(VC["run_timeout_s"])
        canceled = lambda: _is_canceled(uid, ticket)

        try:
            input_info = MEDIA.probe(audio, timeout=media_timeout, cancel_requested=canceled)
        except MEDIA.MediaError as error:
            _raise_media_error(error)
        if canceled():
            raise Cancelled()
        required_space = _required_demucs_space(input_info.get("duration", 0))
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        try:
            free_space = shutil.disk_usage(TMP_ROOT).free
        except OSError as error:
            raise SeparationMediaError("insufficient_space", f"无法检查人声分离磁盘空间：{error}") from error
        if free_space < required_space:
            mib = (required_space + 1024 ** 2 - 1) // (1024 ** 2)
            raise SeparationMediaError("insufficient_space", f"人声分离磁盘空间不足（至少需要 {mib} MiB）")
        _require_current_input(audio, input_version)

        demucs_input = tmp / "demucs-input.wav"
        try:
            MEDIA.to_wav(audio, demucs_input, rate=44_100, channels=2,
                         timeout=media_timeout, cancel_requested=canceled)
        except MEDIA.MediaError as error:
            _raise_media_error(error)
        if canceled():
            raise Cancelled()
        if not demucs_input.is_file():
            raise MEDIA.MediaError("output_failed", "媒体转码未生成 Demucs 输入 WAV")

        wait_model_prefetch(cancel_requested=canceled)
        model_repo_args = _bundled_model_repo_args()
        command = _demucs_cmd() + ["--two-stems=vocals", "-n", MODEL, "-o", str(tmp),
                                   *model_repo_args, str(demucs_input)]
        env = _model_env()
        env["TMPDIR"] = str(tmp)
        result = _run_process(command, env=env, timeout=float(VC["run_timeout_s"]),
                              timeout_message="人声分离执行超时", uid=uid,
                              ticket=ticket, low_priority=True)
        if canceled():
            raise Cancelled()
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "demucs 失败")[-400:])
        _model_mark_ready_after_use()

        raw_vocals = next(tmp.rglob("vocals.wav"), None) or next(tmp.rglob("vocals.*"), None)
        raw_accompaniment = next(tmp.rglob("no_vocals.wav"), None)
        if not raw_vocals:
            raise RuntimeError("demucs 没有产出 vocals 文件")
        if not raw_accompaniment:
            raise RuntimeError("demucs 没有产出 no_vocals.wav")

        staged_vocals = tmp / "vocals-16k-mono.wav"
        try:
            MEDIA.to_wav(raw_vocals, staged_vocals, rate=SAMPLE_RATE, channels=1,
                         timeout=media_timeout, cancel_requested=canceled)
        except MEDIA.MediaError as error:
            _raise_media_error(error)
        if not staged_vocals.is_file() or staged_vocals.stat().st_size <= 44:
            raise SeparationMediaError("output_failed", "转 16k 单声道人声失败")

        # Cache contract is 44.1 kHz stereo. Probe first, convert only when
        # necessary, then probe the completed WAV again; do not compare duration.
        try:
            accompaniment_info = MEDIA.probe(
                str(raw_accompaniment), timeout=media_timeout, cancel_requested=canceled)
        except MEDIA.MediaError as error:
            if error.code == "cancelled" or canceled():
                raise Cancelled() from error
            if error.code == "timeout":
                raise SeparationTimeout("伴奏 probe 超时") from error
            raise SeparationMediaError(error.code, f"伴奏 probe 失败 [{error.code}]: {error}") from error
        staged_accompaniment = tmp / "accompaniment-44k-stereo.wav"
        if (int(accompaniment_info["sampleRate"]) == 44_100
                and accompaniment_info["channels"] == 2):
            shutil.copyfile(raw_accompaniment, staged_accompaniment)
        else:
            try:
                MEDIA.to_wav(raw_accompaniment, staged_accompaniment, rate=44_100, channels=2,
                             timeout=media_timeout, cancel_requested=canceled)
            except MEDIA.MediaError as error:
                if error.code == "cancelled" or canceled():
                    raise Cancelled() from error
                if error.code == "timeout":
                    raise SeparationTimeout("伴奏转码超时") from error
                raise SeparationMediaError(error.code, f"伴奏转码失败 [{error.code}]: {error}") from error
        if not staged_accompaniment.is_file() or staged_accompaniment.stat().st_size <= 44:
            raise SeparationMediaError("output_failed", "伴奏 WAV 输出无效")
        try:
            final_info = MEDIA.probe(
                str(staged_accompaniment), timeout=media_timeout, cancel_requested=canceled)
        except MEDIA.MediaError as error:
            if error.code == "cancelled" or canceled():
                raise Cancelled() from error
            if error.code == "timeout":
                raise SeparationTimeout("伴奏格式校验超时") from error
            raise SeparationMediaError(error.code, f"伴奏格式校验失败 [{error.code}]: {error}") from error
        if int(final_info["sampleRate"]) != 44_100 or final_info["channels"] != 2:
            raise SeparationMediaError("output_failed", "伴奏格式校验失败：需要 44.1kHz 立体声 WAV")
        if canceled():
            raise Cancelled()

        stats = analyze(staged_vocals)
        if canceled():
            raise Cancelled()
        now = int(time.time())
        generation = secrets.token_hex(12)
        has_vocals = stats["ratio"] >= MIN_RATIO
        metadata = {"schema": 2, "cache_generation": generation,
                    "model": MODEL, "created": now, "last_used": now,
                    "duration": stats["duration"], "ratio": stats["ratio"],
                    "floor": stats["floor"], "threshold": stats["threshold"],
                    "has_vocals": has_vocals, "has_accompaniment": has_vocals,
                    "files": ({"vocals": f"vocals-{generation}.wav",
                               "accompaniment": f"accompaniment-{generation}.wav"}
                              if has_vocals else {})}
        if has_vocals:
            metadata["accompaniment"] = {
                "format": "wav", "sample_rate": 44_100, "channels": 2}

        # Metadata is the sole commit point. Serialize publish with cancellation,
        # cache touches and startup cleanup; CAS prevents stale work overwriting a
        # generation published since this job began.
        with _lock:
            if ticket and ticket._cancel.is_set():
                raise Cancelled()
            _require_current_input(audio, input_version)
            if ticket and ticket._begin_commit and ticket._begin_commit() is False:
                raise Cancelled()
            if ticket and ticket._cancel.is_set():
                raise Cancelled()
            _require_current_input(audio, input_version)
            current_meta = meta(uid)
            current_generation = (current_meta.get("cache_generation")
                                  if isinstance(current_meta, dict)
                                  and current_meta.get("schema") == 2 else None)
            if current_generation != base_generation:
                raise RuntimeError("人声缓存已被其他任务更新，放弃本次发布")
            _publish(d, meta_path,
                     {"vocals": staged_vocals, "accompaniment": staged_accompaniment},
                     metadata)
            if ticket:
                ticket._committed = True
        return metadata
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cleanup(protected=None, max_bytes=None) -> dict:
    """Prune schema-2 orphan generations, stale jobs, and over-budget cache rows."""
    protected = {str(value) for value in (protected or [])}
    max_bytes = int(max_bytes if max_bytes is not None
                    else VC.get("max_bytes", DEFAULT_MAX_BYTES))
    removed_uids: list[str] = []
    freed = 0

    # Share the executor lock with ensure(), touch, and publish. This keeps a
    # new ticket from racing startup cleanup while files/manifests are examined.
    with _lock:
        active_uids = {uid for uid, ticket in _states.items()
                       if ticket._state["state"] in _ACTIVE}
        active = bool(active_uids)
        if TMP_ROOT.is_dir() and not _is_reparse_point(TMP_ROOT) and not active:
            for item in TMP_ROOT.iterdir():
                if item.is_dir() and not item.is_symlink():
                    shutil.rmtree(item, ignore_errors=True)

        rows: list[tuple[int, int, str, Path, bool]] = []
        if VOCALS.is_dir() and not _is_reparse_point(VOCALS):
            for item in list(VOCALS.iterdir()):
                if item.name in active_uids or _is_reparse_point(item) or not item.is_dir():
                    continue
                try:
                    directory = _safe_uid_directory(item)
                except (OSError, RuntimeError):
                    continue
                marker = directory / "meta.json"
                metadata = (FS.read_json(marker, None)
                            if marker.is_file() and not marker.is_symlink() else None)

                if isinstance(metadata, dict) and metadata.get("schema") == 2:
                    validity = cache_files(item.name, metadata)
                    if validity is not None:
                        current_names = {path.name for path in validity.values()}
                        # Valid pure-music manifests intentionally name no WAVs.
                        for path in directory.iterdir():
                            if _is_reparse_point(path):
                                continue
                            name = path.name
                            generated = ((name.startswith("vocals-")
                                          or name.startswith("accompaniment-"))
                                         and name.endswith(".wav"))
                            if generated and name not in current_names:
                                try:
                                    if path.is_file() or path.is_symlink():
                                        path.unlink()
                                except OSError:
                                    pass
                    # Malformed schema-2 manifests/files are retained for
                    # accounting/manual repair; do not guess their generation.
                elif metadata is None:
                    legacy_wav = directory / "vocals.wav"
                    if not marker.exists() and not legacy_wav.exists():
                        # With no manifest and no legacy fixed-name cache, only
                        # recognized new-format generation files are known
                        # orphans. Leave unrelated files untouched.
                        for path in directory.iterdir():
                            if _is_reparse_point(path):
                                continue
                            name = path.name
                            generated = ((name.startswith("vocals-")
                                          or name.startswith("accompaniment-"))
                                         and name.endswith(".wav"))
                            if generated and (path.is_file() or path.is_symlink()):
                                try:
                                    path.unlink()
                                except OSError:
                                    pass
                        try:
                            if not any(directory.iterdir()):
                                directory.rmdir()
                                removed_uids.append(item.name)
                                continue
                        except OSError:
                            pass
                    # A malformed existing marker and legacy fixed-name files
                    # are deliberately retained without interpretation.
                else:
                    # Old-format metadata is deliberately not interpreted or
                    # migrated. Its files remain accounted for by normal LRU.
                    pass

                try:
                    used = int(metadata.get("last_used") or metadata.get("created") or 0) \
                        if isinstance(metadata, dict) else 0
                except (TypeError, ValueError):
                    used = 0
                size = 0
                pending_dirs = [directory]
                while pending_dirs:
                    current_dir = pending_dirs.pop()
                    try:
                        children = list(current_dir.iterdir())
                    except OSError:
                        continue
                    for path in children:
                        if _is_reparse_point(path):
                            continue
                        try:
                            info = path.lstat()
                            if path.is_dir():
                                pending_dirs.append(path)
                            elif path.is_file():
                                size += info.st_size
                        except OSError:
                            continue
                rows.append((used, size, item.name, directory, item.name in protected))

        total = sum(row[1] for row in rows)
        for _used, size, uid, directory, _is_protected in sorted(
                rows, key=lambda row: (row[4], row[0])):
            if total <= max_bytes:
                break
            shutil.rmtree(directory, ignore_errors=True)
            total -= size
            removed_uids.append(uid)
            freed += size

    diag.log("vocals", f"cleanup removed={len(removed_uids)} freed={freed} total={total}")
    return {"ok": True, "removed": removed_uids, "freed": freed, "total": total}


def analyze(wav_path: Path) -> dict:
    """对 16k 单声道 PCM 做人声活动度统计。"""
    with wave.open(str(wav_path), "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        raw = w.readframes(n)
    arr = array.array("h")
    arr.frombytes(raw[: len(raw) // 2 * 2])
    frame = max(1, int(sr * FRAME))
    rms: list[float] = []
    for i in range(0, len(arr) - frame + 1, frame):
        s = 0
        for j in range(i, i + frame):
            v = arr[j]
            s += v * v
        rms.append(math.sqrt(s / frame))
    if not rms:
        return {"duration": 0.0, "ratio": 0.0, "floor": 0.0, "threshold": 0.0}
    ordered = sorted(rms)
    floor = ordered[int(len(ordered) * 0.1)]
    threshold = max(floor * VC["floor_mult"], float(VC["abs_threshold"]))
    ratio = sum(1 for x in rms if x > threshold) / len(rms)
    return {"duration": round(len(arr) / sr, 2), "ratio": round(ratio, 3),
            "floor": round(floor, 1), "threshold": round(threshold, 1)}
