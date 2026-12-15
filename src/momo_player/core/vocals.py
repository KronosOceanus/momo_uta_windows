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

_ACTIVE = frozenset({"queued", "running", "canceling"})
_lock = threading.RLock()
_worker: threading.Thread | None = None


class Cancelled(RuntimeError):
    """用户或任务编排主动取消，不是分离失败。"""


class SeparationTimeout(RuntimeError):
    """排队或子进程超出人声分离预算。"""

    code = "timeout"


class Ticket:
    """同一 uid 的一次执行；等待方持有它直到观察到该次终态。"""

    def __init__(self, uid: str, begin_commit=None):
        self._uid = uid
        self._begin_commit = begin_commit
        self._queued_at = time.monotonic()
        self._cancel = threading.Event()
        self._proc: subprocess.Popen | None = None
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
    """Return the model preparation state for the startup status UI."""
    with _MODEL_LOCK:
        return dict(_MODEL_STATUS)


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
    d = VOCALS / uid
    return d, d / "vocals.wav", d / "meta.json"


def _touch(uid: str, m: dict) -> None:
    m["last_used"] = int(time.time())
    try:
        _, _, mp = paths(uid)
        FS.atomic_write_json(mp, m, indent=1)
    except Exception:
        pass


def meta(uid: str) -> dict | None:
    _, _, m = paths(uid)
    out = FS.read_json(m, None)
    if not isinstance(out, dict):
        return None
    return out if out.get("model", MODEL) == MODEL else None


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
        cached = meta(uid)
        if cached:
            return {"state": "done", **cached, "uid": uid}
        return (_snapshot(current, uid) if current else {"state": "none", "uid": uid})


def ensure(uid: str, audio: str, *, begin_commit=None) -> dict:
    """Return cache or ensure one ticketed run.

    ``begin_commit`` is bound only when this call creates a new ticket; it is
    called by that worker under the VOC lock immediately before cache publish.
    Existing shared tickets retain their original callback. Cached completions
    do not invoke it. A canceling run returns status only: retry ensure() once
    the old run and its cleanup have finished, without joining its ticket.
    """
    uid = str(uid)
    with _lock:
        current = _states.get(uid)
        if current and current._state["state"] in _ACTIVE:
            return _snapshot(current, uid, include_ticket=current._state["state"] != "canceling")
        cached = meta(uid)
        if cached:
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
        if state not in _ACTIVE:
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
    _d, wav, meta = paths(uid)
    for p in (wav, meta):
        try:
            p.unlink()
        except FileNotFoundError:
            pass
        except Exception:
            pass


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
    """打包后不能再用 python -m demucs；全量包走 app 子命令，薄壳走外部命令。"""
    diag.log("vocals", f"demucs resolve frozen={getattr(sys, 'frozen', False)} exe={sys.executable}")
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
    return [sys.executable, "-m", "demucs"]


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
    detail = f"原生媒体处理失败：{error}"
    if error.diagnostic:
        detail += f" ({error.diagnostic})"
    raise RuntimeError(detail) from error


def _separate(uid: str, audio: str, *, ticket: Ticket | None = None) -> dict:
    if not installed():
        raise RuntimeError("未找到可用的 Demucs（full 包内置，thin 可配置外部命令）")
    d, wav, meta_path = paths(uid)
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    tmp = TMP_ROOT / f"{uid}-{os.getpid()}-{int(time.time() * 1000)}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    d.mkdir(parents=True, exist_ok=True)
    try:
        env = _model_env()
        media_timeout = float(VC["run_timeout_s"])
        canceled = lambda: _is_canceled(uid, ticket)
        try:
            MEDIA.probe(audio, timeout=media_timeout, cancel_requested=canceled)
        except MEDIA.MediaError as error:
            _raise_media_error(error)
        if canceled():
            raise Cancelled()

        demucs_input = tmp / "demucs-input.wav"
        try:
            MEDIA.to_wav(audio, demucs_input, rate=44_100, channels=2,
                         timeout=media_timeout, cancel_requested=canceled)
        except MEDIA.MediaError as error:
            _raise_media_error(error)
        if canceled():
            raise Cancelled()

        wait_model_prefetch(cancel_requested=canceled)
        model_repo_args = _bundled_model_repo_args()
        cmd = _demucs_cmd() + ["--two-stems=vocals", "-n", MODEL, "-o", str(tmp),
                               *model_repo_args, str(demucs_input)]
        r = _run_process(cmd, env=env, timeout=float(VC["run_timeout_s"]),
                         timeout_message="人声分离执行超时", uid=uid, ticket=ticket,
                         low_priority=True)
        if _is_canceled(uid, ticket):
            raise Cancelled()
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or "demucs 失败")[-400:])
        _model_mark_ready_after_use()
        src = next(tmp.rglob("vocals.wav"), None) or next(tmp.rglob("vocals.*"), None)
        if not src:
            raise RuntimeError("demucs 没有产出 vocals 文件")

        if _is_canceled(uid, ticket):
            raise Cancelled()
        staged_wav = tmp / "vocals-16k.wav"
        try:
            MEDIA.to_wav(src, staged_wav, rate=SAMPLE_RATE, channels=1,
                         timeout=media_timeout, cancel_requested=canceled)
        except MEDIA.MediaError as error:
            _raise_media_error(error)
        if _is_canceled(uid, ticket):
            raise Cancelled()
        if not staged_wav.is_file():
            raise RuntimeError("转 16k 单声道失败")

        if _is_canceled(uid, ticket):
            raise Cancelled()
        stats = analyze(staged_wav)
        if _is_canceled(uid, ticket):
            raise Cancelled()
        now = int(time.time())
        m = {"model": MODEL, "created": now, "last_used": now,
             "duration": stats["duration"], "ratio": stats["ratio"],
             "floor": stats["floor"], "threshold": stats["threshold"],
             "has_vocals": stats["ratio"] >= MIN_RATIO}
        # Cancellation and cache commit share the executor lock: whichever
        # wins defines the outcome, and an accepted cancel never leaves cache.
        with _lock:
            if ticket and ticket._cancel.is_set():
                raise Cancelled()
            if ticket and ticket._begin_commit:
                ticket._begin_commit()
            if ticket and ticket._cancel.is_set():
                raise Cancelled()
            if m["has_vocals"]:
                FS.replace_file(staged_wav, wav)
            FS.atomic_write_json(meta_path, m, indent=1)
        return m
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cleanup(protected=None, max_bytes=None) -> dict:
    """清理 vocals：孤儿、旧 tmp、超出容量时按 last_used 淘汰。"""
    protected = {str(x) for x in (protected or [])}
    max_bytes = int(max_bytes if max_bytes is not None else VC.get("max_bytes", 2 * 1024 ** 3))
    removed_uids: list[str] = []
    freed = 0

    with _lock:
        active = any(t._state["state"] in _ACTIVE for t in _states.values())
        active_uids = {u for u, t in _states.items()
                       if t._state["state"] in _ACTIVE}
    if TMP_ROOT.is_dir() and not active:
        for p in TMP_ROOT.iterdir():
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)

    rows: list[tuple[int, int, str, Path]] = []
    if VOCALS.is_dir():
        for d in list(VOCALS.iterdir()):
            if not d.is_dir() or d.name in active_uids:
                continue
            wav, mp = d / "vocals.wav", d / "meta.json"
            if not mp.is_file():
                shutil.rmtree(d, ignore_errors=True)
                removed_uids.append(d.name)
                continue
            m = FS.read_json(mp, None)
            if not isinstance(m, dict):
                shutil.rmtree(d, ignore_errors=True)
                removed_uids.append(d.name)
                continue
            # 纯音乐可以只有 meta；有人声的缓存必须有 wav。
            if m.get("has_vocals", True) and not wav.is_file():
                shutil.rmtree(d, ignore_errors=True)
                removed_uids.append(d.name)
                continue
            try:
                used = int(m.get("last_used") or m.get("created") or 0)
            except Exception:
                used = 0
            size = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
            rows.append((used, size, d.name, d, d.name in protected))

    total = sum(x[1] for x in rows)
    # 先淘汰未保护的旧缓存，再淘汰受保护的；总量仍受 max_bytes 约束。
    for used, size, uid, d, _is_protected in sorted(rows, key=lambda x: (x[4], x[0])):
        if total <= max_bytes:
            break
        shutil.rmtree(d, ignore_errors=True)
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
