#!/usr/bin/env python3
"""本地音频波形：缓存查询不等待执行器，生成时按版本发布。"""
from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import selectors
import signal
import stat
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from struct import iter_unpack

from momo_yomi.config import WV
from momo_yomi.paths import CACHE

from . import fsio as FS
from . import tools as TOOLS
from .platform_win import console as WIN_CONSOLE

WAVE_DIR = CACHE / "wave"
STEP = WV["step"]    # 峰值步长（秒）
RATE = WV["rate"]    # 解码采样率
TIMEOUT = float(WV.get("timeout_s", 60) or 60)
CONCURRENT = max(1, int(WV.get("concurrent", 2) or 2))
_SEM = threading.BoundedSemaphore(CONCURRENT)
_locks: dict[str, tuple[threading.Lock, int]] = {}
_locks_guard = threading.Lock()
_POLL_S = 0.05
_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_READ_BYTES = 16 * 1024
_MAX_PEAKS = 500_000  # 默认步长 5ms 时约 41 分钟；限制峰值与 JSON 内存占用。
_MAX_CACHE_BYTES = 10 * 1024 * 1024
_CACHE_VERSION = 1


class WaveformError(RuntimeError):
    """稳定的领域错误；调用方可以用 code 映射 HTTP / job 结果。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class _Version:
    dev: int
    ino: int
    size: int
    mtime_ns: int
    ctime_ns: int

    @classmethod
    def from_stat(cls, s: os.stat_result) -> _Version:
        if not stat.S_ISREG(s.st_mode):
            raise OSError("not a regular file")
        return cls(s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns,
                   0 if os.name == "nt" else s.st_ctime_ns)


@dataclass(frozen=True)
class WaveformRequest:
    key: str
    source: str
    path: Path  # 实际解码路径（规范化）
    rate: int
    step: float
    _version: _Version
    _input_path: Path  # 同时检测原始路径上的符号链接是否换了目标

    @property
    def _cache_path(self) -> Path:
        # 保留启动清理所识别的 rate/step 后缀。
        return WAVE_DIR / f"{self.key}.{self.rate}.{self.step}.json"


def prepare(audio: str | Path, source: str = "mix") -> WaveformRequest:
    """捕获实际音源、路径、文件版本和解码参数，无解码或缓存 I/O。"""
    try:
        input_path = Path(audio).absolute()
        path = input_path.resolve(strict=True)
        version = _Version.from_stat(path.stat())
    except (OSError, ValueError, RuntimeError) as e:
        raise WaveformError("audio_not_found", "音频文件不存在") from e
    rate, step = RATE, STEP
    try:
        valid = (type(rate) is int and rate > 0 and type(step) in (float, int)
                 and math.isfinite(step) and math.isfinite(rate * step) and rate * step >= 1)
    except OverflowError:
        valid = False
    if not valid:
        raise WaveformError("decode_failed", "波形解码参数无效")
    identity = json.dumps((_CACHE_VERSION, source, str(path), version.dev, version.ino,
                           version.size, version.mtime_ns, version.ctime_ns, rate, step))
    key = hashlib.sha256(identity.encode()).hexdigest()
    request = WaveformRequest(key, source, path, rate, step, version, input_path)
    _require_current(request)
    return request


def cache_path(audio: str | Path, source: str = "mix") -> Path:
    return prepare(audio, source)._cache_path


def _require_current(request: WaveformRequest) -> None:
    try:
        path = request._input_path.resolve(strict=True)
        if path == request.path and _Version.from_stat(path.stat()) == request._version:
            return
    except (OSError, ValueError, RuntimeError):
        pass
    raise WaveformError("audio_changed", "音频文件已变更")


def _number_in_range(value, low, high) -> bool:
    # Comparisons reject NaN/inf, without converting very large integers to float.
    return type(value) in (int, float) and low <= value <= high


def _valid_payload(out, request: WaveformRequest) -> bool:
    if not isinstance(out, dict):
        return False
    if (type(out.get("audio_size")) is not int or out["audio_size"] != request._version.size
            or type(out.get("audio_mtime")) is not int or out["audio_mtime"] != request._version.mtime_ns
            or not _number_in_range(out.get("step"), request.step, request.step)):
        return False
    points = out.get("peaks")
    if not isinstance(points, list) or not 0 < len(points) <= _MAX_PEAKS:
        return False
    # Duration is rounded to two decimals; the final bucket may be partial.
    per = int(request.rate * request.step)
    min_duration = round(((len(points) - 1) * per + 1) / request.rate, 2)
    max_duration = round(len(points) * per / request.rate, 2)
    if not _number_in_range(out.get("duration"), min_duration, max_duration):
        return False
    return all(isinstance(pair, list) and len(pair) == 2
               and _number_in_range(pair[0], -1, 1) and _number_in_range(pair[1], pair[0], 1)
               for pair in points)


def cached(request: WaveformRequest) -> dict | None:
    """只读已完成的快照，不等待同键锁、解码名额或 ffmpeg。"""
    try:
        _require_current(request)
        with open(request._cache_path, "rb",
                  opener=lambda path, flags: os.open(path, flags | _NONBLOCK)) as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_CACHE_BYTES:
                return None
            raw = fh.read(_MAX_CACHE_BYTES + 1)
        if len(raw) > _MAX_CACHE_BYTES:
            return None
        envelope = json.loads(raw)
        if not isinstance(envelope, dict) or envelope.get("key") != request.key:
            return None
        out = envelope.get("waveform")
        if not _valid_payload(out, request):
            return None
        _require_current(request)
        return out
    except (OSError, ValueError, RecursionError, WaveformError):
        return None


def _remaining(deadline: float, cancel_requested: Callable[[], bool]) -> float:
    if cancel_requested():
        raise WaveformError("canceled", "波形生成已取消")
    left = deadline - time.monotonic()
    if not math.isfinite(left) or left <= 0:
        raise WaveformError("timeout", "波形生成超时")
    return left


@contextmanager
def _key_lock(key: str):
    # 只保留有持有者/等待者的锁，避免文件版本变化不断积累锁。
    with _locks_guard:
        lock, users = _locks.get(key, (None, 0))
        if lock is None:
            lock = threading.Lock()
        _locks[key] = lock, users + 1
    try:
        yield lock
    finally:
        with _locks_guard:
            _, users = _locks[key]
            if users == 1:
                del _locks[key]
            else:
                _locks[key] = lock, users - 1


@contextmanager
def _acquired(lock, remaining: Callable[[], float]):
    while not lock.acquire(timeout=min(_POLL_S, remaining())):
        pass
    try:
        remaining()
        yield
    finally:
        lock.release()


def _read_peaks(proc: subprocess.Popen, request: WaveformRequest,
                remaining: Callable[[], float],
                readers: list[threading.Thread] | None = None) -> dict:
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    if os.name != "nt":
        os.set_blocking(fd, False)
    per = int(request.rate * request.step)
    points: list[list[float]] = []
    cur_min, cur_max, cur_n, total = 0, 0, 0, 0
    tail = b""

    def append_bucket():
        if len(points) >= _MAX_PEAKS:
            raise WaveformError("decode_failed", "波形峰值数量超过上限")
        points.append([round(cur_min / 32768.0, 4), round(cur_max / 32768.0, 4)])

    def consume(chunk: bytes) -> None:
        nonlocal cur_min, cur_max, cur_n, tail, total
        chunk = tail + chunk
        aligned = len(chunk) & ~1
        tail = chunk[aligned:]
        total += aligned // 2
        for (value,) in iter_unpack("<h", chunk[:aligned]):
            cur_min = min(cur_min, value) if cur_n else value
            cur_max = max(cur_max, value) if cur_n else value
            cur_n += 1
            if cur_n == per:
                append_bucket()
                cur_n = 0

    if os.name == "nt":
        chunks: queue.Queue[bytes | None] = queue.Queue(maxsize=4)
        reader_stop = threading.Event()

        def deliver(chunk: bytes | None) -> bool:
            while not reader_stop.is_set():
                try:
                    chunks.put(chunk, timeout=_POLL_S)
                    return True
                except queue.Full:
                    continue
            return False

        def read_pipe() -> None:
            try:
                while not reader_stop.is_set():
                    chunk = proc.stdout.read(_READ_BYTES)
                    if not chunk or not deliver(chunk):
                        break
            except OSError:
                pass
            finally:
                deliver(None)

        reader = threading.Thread(target=read_pipe, name="waveform-stdout", daemon=True)
        if readers is not None:
            readers.append(reader)
        reader.start()
        try:
            while True:
                remaining()
                try:
                    chunk = chunks.get(timeout=min(_POLL_S, remaining()))
                except queue.Empty:
                    continue
                if chunk is None:
                    break
                consume(chunk)
        finally:
            reader_stop.set()
    else:
        with selectors.DefaultSelector() as selector:
            selector.register(fd, selectors.EVENT_READ)
            while True:
                if not selector.select(min(_POLL_S, remaining())):
                    continue
                try:
                    chunk = os.read(fd, _READ_BYTES)
                except BlockingIOError:
                    continue
                if not chunk:
                    break
                consume(chunk)

    # EOF is not process completion: stderr is discarded and wait remains bounded.
    while True:
        try:
            returncode = proc.wait(timeout=min(_POLL_S, remaining()))
            break
        except subprocess.TimeoutExpired:
            pass
    if returncode != 0 or tail or not total:
        raise WaveformError("decode_failed", "波形解码失败")
    if cur_n:
        append_bucket()
    return {"duration": round(total / request.rate, 2), "step": request.step,
            "audio_size": request._version.size, "audio_mtime": request._version.mtime_ns,
            "peaks": points}


@contextmanager
def _open_audio(request: WaveformRequest):
    # Pin the opened inode; a FIFO replacing it between stat/open must not block us.
    try:
        fd = os.open(request.path, os.O_RDONLY | _NONBLOCK)
    except OSError as e:
        _require_current(request)
        raise WaveformError("decode_failed", "无法打开音频文件") from e
    try:
        try:
            version = _Version.from_stat(os.fstat(fd))
        except OSError as e:
            raise WaveformError("audio_changed", "音频文件已变更") from e
        if version != request._version:
            raise WaveformError("audio_changed", "音频文件已变更")
        yield fd
    finally:
        os.close(fd)


def _decode(request: WaveformRequest, remaining: Callable[[], float]) -> dict:
    ffmpeg = TOOLS.find_tool("ffmpeg", "MOMO_FFMPEG")
    if not ffmpeg:
        raise WaveformError("ffmpeg_missing", "没有 ffmpeg")
    with _open_audio(request) as fd:
        remaining()
        try:
            if os.name == "nt":
                args = [ffmpeg, "-v", "error", "-xerror", "-nostdin", "-i", str(request.path),
                        "-ac", "1", "-ar", str(request.rate), "-f", "s16le", "-"]
                proc = WIN_CONSOLE.popen(
                    args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0)
            else:
                args = [ffmpeg, "-v", "error", "-xerror", "-nostdin", "-protocol_whitelist", "file,pipe",
                        "-i", f"/dev/fd/{fd}", "-ac", "1", "-ar", str(request.rate), "-f", "s16le", "-"]
                proc = subprocess.Popen(
                    args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    bufsize=0, pass_fds=(fd,), start_new_session=True)
        except FileNotFoundError as e:
            raise WaveformError("ffmpeg_missing", "没有 ffmpeg") from e
        except OSError as e:
            raise WaveformError("decode_failed", "无法启动 ffmpeg") from e
        readers: list[threading.Thread] = []
        try:
            return _read_peaks(proc, request, remaining, readers)
        except (OSError, ValueError) as e:
            raise WaveformError("decode_failed", "波形解码失败") from e
        finally:
            if os.name == "nt":
                stopped = proc.stop()
                for reader in readers:
                    reader.join(timeout=1)
                if stopped and not any(reader.is_alive() for reader in readers):
                    proc.stdout.close()
            else:
                try:
                    if proc.returncode is None:
                        with suppress(ProcessLookupError):
                            os.killpg(proc.pid, signal.SIGKILL)
                    if proc.stdout is not None:
                        proc.stdout.close()
                finally:
                    proc.wait()


def _publish(request: WaveformRequest, out: dict, remaining: Callable[[], float],
             begin_commit: Callable[[], bool | None] | None) -> None:
    path = request._cache_path
    tmp = None
    try:
        # Stage disk I/O before entering the noncancelable commit boundary.
        raw = json.dumps({"key": request.key, "waveform": out}, separators=(",", ":"),
                         allow_nan=False).encode()
        if len(raw) > _MAX_CACHE_BYTES:
            raise WaveformError("cache_write_failed", "波形缓存超过大小上限")
        remaining()
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{path.name}.tmp-",
                                         dir=path.parent, delete=False) as fh:
            tmp = Path(fh.name)
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        _require_current(request)
        remaining()
        if begin_commit is not None and begin_commit() is False:
            raise WaveformError("canceled", "波形生成已取消")
        _require_current(request)
        FS.replace_file(tmp, path)
        tmp = None
        # Source writes cannot share our lock. Reject success if the rename raced
        # one. The snapshot remains addressable only by its captured version.
        _require_current(request)
    except OSError as e:
        raise WaveformError("cache_write_failed", "无法写入波形缓存") from e
    finally:
        if tmp is not None:
            with suppress(OSError):
                tmp.unlink()


def _generate(request: WaveformRequest, *, deadline: float, cancel_requested: Callable[[], bool],
              on_stage: Callable[[str], object], begin_commit: Callable[[], bool | None] | None,
              force: bool) -> dict:
    def remaining() -> float:
        return _remaining(deadline, cancel_requested)

    remaining()
    on_stage("waiting")
    with _key_lock(request.key) as lock, _acquired(lock, remaining):
        _require_current(request)
        if not force:
            out = cached(request)
            remaining()
            if out is not None:
                return out
        with _acquired(_SEM, remaining):
            _require_current(request)
            on_stage("decoding")
            remaining()
            out = _decode(request, remaining)
            _require_current(request)
            remaining()
            on_stage("committing")
            _publish(request, out, remaining, begin_commit)
            return out


def generate(request: WaveformRequest, *, deadline: float, cancel_requested: Callable[[], bool],
             on_stage: Callable[[str], object],
             begin_commit: Callable[[], bool | None] | None = None) -> dict:
    """Generate with an absolute monotonic deadline, including slot waits.

    The optional begin_commit atomically reserves publication against cancellation.
    Returning False or raising aborts the commit. A normal None return accepts it.
    """
    return _generate(request, deadline=deadline, cancel_requested=cancel_requested,
                     on_stage=on_stage, begin_commit=begin_commit, force=False)


def peaks(audio: str | Path, source: str = "mix", force: bool = False) -> dict:
    """兼容同步入口；失败返回 {"error": ...}。"""
    try:
        request = prepare(audio, source)
        if not force:
            out = cached(request)
            if out is not None:
                return out
        return _generate(request, deadline=time.monotonic() + TIMEOUT,
                         cancel_requested=lambda: False, on_stage=lambda _: None,
                         begin_commit=None, force=force)
    except WaveformError as e:
        return {"error": str(e)}
