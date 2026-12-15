"""Process facade for the one-shot Windows Media Foundation helper."""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import TypedDict

from momo_yomi.paths import BUNDLE

from .platform_win import console as win_console

_MAX_ERROR_BYTES = 64 * 1024
_MAX_PROBE_BYTES = 16 * 1024
_ALLOWED_ERRORS = {
    "input_missing", "unsupported_format", "no_audio_track", "decode_failed",
    "permission_denied", "disk_full", "audio_changed", "output_failed",
    "invalid_args", "cancelled", "consumer_closed", "media_missing", "timeout",
    "insufficient_space",
}


class ProbeResult(TypedDict):
    duration: float
    sampleRate: float
    channels: int


class MediaError(RuntimeError):
    """Stable media-layer error with a machine-readable helper code."""

    def __init__(self, code: str, message: str | None = None,
                 diagnostic: str | None = None):
        self.code = code if code in _ALLOWED_ERRORS else "decode_failed"
        self.diagnostic = diagnostic
        super().__init__(message or self.code.replace("_", " "))


def backend() -> str:
    """Return the configured backend; native remains the fail-closed default."""
    value = os.environ.get("MOMO_MEDIA_BACKEND", "native").strip().lower()
    if value not in {"native", "auto", "ffmpeg"}:
        raise MediaError("invalid_args", "MOMO_MEDIA_BACKEND 必须是 native、auto 或 ffmpeg")
    return value


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def ffmpeg_path() -> str:
    """Resolve only an explicit, absolute, bundle-external FFmpeg executable."""
    configured = os.environ.get("MOMO_FFMPEG")
    if not configured:
        raise MediaError("media_missing", "需要显式设置 bundle 外部的 MOMO_FFMPEG")
    candidate = Path(configured).expanduser()
    if not candidate.is_absolute():
        raise MediaError("invalid_args", "MOMO_FFMPEG 必须是绝对路径")
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise MediaError("media_missing", "MOMO_FFMPEG 指向的文件不存在") from exc
    if not resolved.is_file():
        raise MediaError("media_missing", "MOMO_FFMPEG 不是文件")
    if os.name == "nt":
        if resolved.suffix.lower() != ".exe":
            raise MediaError("invalid_args", "Windows MOMO_FFMPEG 必须指向 .exe 文件")
    elif not os.access(resolved, os.X_OK):
        raise MediaError("invalid_args", "MOMO_FFMPEG 不可执行")

    bundled_roots: list[Path] = []
    if getattr(sys, "frozen", False):
        bundled_roots.extend((BUNDLE, Path(sys.executable).resolve().parent))
    configured_absolute = Path(os.path.abspath(candidate))
    if any(_is_within(path, root) for path in (configured_absolute, resolved)
           for root in bundled_roots):
        raise MediaError("invalid_args", "MOMO_FFMPEG 不得指向应用包内文件")
    return str(resolved)


def media_path() -> str | None:
    """Find the explicit helper, then the packaged or local build output."""
    configured = os.environ.get("MOMO_MEDIA")
    if configured:
        candidate = Path(configured).expanduser()
        try:
            return str(candidate.resolve(strict=True)) if candidate.is_file() else None
        except OSError:
            return None

    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        executable_dir = Path(sys.executable).resolve().parent
        candidates.extend((executable_dir / "native" / "momo-media.exe",
                           BUNDLE / "native" / "momo-media.exe"))
    else:
        candidates.extend((BUNDLE / "dist" / "native" / "momo-media.exe",
                           BUNDLE / "build" / "native" / "momo-media.exe"))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate.resolve())
        except OSError:
            continue
    return None


def _command(*args: str) -> list[str]:
    path = media_path()
    if not path:
        raise MediaError("media_missing", "未找到 momo-media.exe")
    return [path, *args]


def _spawn(command: list[str], **kwargs):
    try:
        return win_console.popen(command, **kwargs)
    except FileNotFoundError as exc:
        raise MediaError("media_missing", "无法启动配置的媒体工具") from exc
    except OSError as exc:
        raise MediaError("decode_failed", "无法启动配置的媒体工具") from exc


def start_pcm(path: str | os.PathLike[str], rate: int, *,
              stderr=subprocess.PIPE, timeout: float = 10,
              cancel_requested=lambda: False) -> subprocess.Popen:
    """Start PCM streaming; the caller must drain stdout and configured stderr."""
    if type(rate) is not int or not 8_000 <= rate <= 192_000:
        raise MediaError("invalid_args", "PCM 采样率无效")
    _validate_timeout(timeout)
    if cancel_requested():
        raise MediaError("cancelled", "PCM 流启动已取消")
    mode = backend()
    source = str(Path(path).absolute())
    if mode == "ffmpeg":
        return _start_ffmpeg_pcm(source, rate, stderr=stderr)
    if mode == "auto":
        try:
            _probe_native(source, timeout=timeout, cancel_requested=cancel_requested)
        except MediaError as error:
            if error.code != "unsupported_format":
                raise
            if cancel_requested():
                raise MediaError("cancelled", "PCM 流启动已取消") from error
            return _start_ffmpeg_pcm(source, rate, stderr=stderr)
    if cancel_requested():
        raise MediaError("cancelled", "PCM 流启动已取消")
    command = _command("pcm", "--input", source, "--rate", str(rate),
                       "--channels", "1", "--format", "s16le")
    return _spawn(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                  stderr=stderr, bufsize=0)


def _start_ffmpeg_pcm(source: str, rate: int, *, stderr=subprocess.PIPE) -> subprocess.Popen:
    command = [ffmpeg_path(), "-nostdin", "-hide_banner", "-loglevel", "error",
               "-i", source, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(rate),
               "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]
    return _spawn(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                  stderr=stderr, bufsize=0)


def decode_error(stderr: bytes) -> MediaError:
    try:
        payload = json.loads(stderr[-_MAX_ERROR_BYTES:].decode("utf-8", "replace").strip().splitlines()[-1])
    except (ValueError, IndexError, TypeError):
        return MediaError("decode_failed", "原生媒体处理失败")
    if not isinstance(payload, dict):
        return MediaError("decode_failed", "原生媒体处理失败")
    code, message, diagnostic = payload.get("error"), payload.get("message"), payload.get("diagnostic")
    return MediaError(code if isinstance(code, str) else "decode_failed",
                      message if isinstance(message, str) else None,
                      diagnostic if isinstance(diagnostic, str) else None)


def _terminate(proc) -> None:
    """Stop the Windows Job Object/process tree, then always reap its leader."""
    if proc.poll() is not None:
        return
    stop = getattr(proc, "stop", None)
    if callable(stop):
        stop(grace_s=0.25)
    else:
        try:
            subprocess.run(["taskkill.exe", "/F", "/T", "/PID", str(proc.pid)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=win_console.CREATE_NO_WINDOW,
                           check=False, timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _run_ffmpeg(command: list[str], *, timeout: float,
                cancel_requested=lambda: False) -> bytes:
    _validate_timeout(timeout)
    if cancel_requested():
        raise MediaError("cancelled", "外部 FFmpeg 处理已取消")
    with tempfile.TemporaryFile() as err_file:
        proc = _spawn(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                      stderr=err_file, bufsize=0)
        deadline = time.monotonic() + timeout
        try:
            while proc.poll() is None:
                if cancel_requested():
                    _terminate(proc)
                    raise MediaError("cancelled", "外部 FFmpeg 处理已取消")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _terminate(proc)
                    raise MediaError("timeout", "外部 FFmpeg 处理超时")
                try:
                    proc.wait(timeout=min(0.05, remaining))
                except subprocess.TimeoutExpired:
                    continue
            if cancel_requested():
                raise MediaError("cancelled", "外部 FFmpeg 处理已取消")
            err_file.seek(0, os.SEEK_END)
            size = err_file.tell()
            err_file.seek(max(0, size - _MAX_ERROR_BYTES))
            stderr = err_file.read(_MAX_ERROR_BYTES)
            if proc.returncode:
                detail = stderr.decode("utf-8", "replace")[-4000:]
                raise MediaError("decode_failed", "外部 FFmpeg 媒体处理失败", detail)
            return stderr
        finally:
            if proc.poll() is None:
                _terminate(proc)
            if proc.poll() is None:
                proc.kill()
            proc.wait()


def _probe_ffmpeg(src: str | os.PathLike[str], *, timeout: float,
                  cancel_requested=lambda: False) -> ProbeResult:
    executable = ffmpeg_path()
    command = [executable, "-nostdin", "-hide_banner", "-i", str(Path(src).absolute()),
               "-map", "0:a:0", "-frames:a", "1", "-f", "null", "-"]
    detail = _run_ffmpeg(command, timeout=timeout, cancel_requested=cancel_requested)
    text = detail.decode("utf-8", "replace")
    duration = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    audio = re.search(r"Audio:[^\r\n]*", text, re.IGNORECASE)
    if not duration or not audio:
        raise MediaError("decode_failed", "外部 FFmpeg 无法解析音频流", text[-4000:])
    seconds = int(duration.group(1)) * 3600 + int(duration.group(2)) * 60 + float(duration.group(3))
    line = audio.group(0)
    rate_match = re.search(r"(\d+)\s*Hz", line, re.IGNORECASE)
    channels_match = re.search(r"\b(\d+)\s+channels?\b", line, re.IGNORECASE)
    if re.search(r"\bmono\b", line, re.IGNORECASE):
        channels = 1
    elif re.search(r"\bstereo\b", line, re.IGNORECASE):
        channels = 2
    elif channels_match:
        channels = int(channels_match.group(1))
    else:
        layout = re.search(r"\b(\d+(?:\.\d+)?)(?:\([^)]*\))?\s*,", line)
        layouts = {"2.1": 3, "3.0": 3, "3.1": 4, "4.0": 4, "4.1": 5,
                   "5.0": 5, "5.1": 6, "6.1": 7, "7.1": 8}
        channels = layouts.get(layout.group(1)) if layout else None
    if (not math.isfinite(seconds) or seconds <= 0 or not rate_match or
            channels is None or channels < 1):
        raise MediaError("decode_failed", "外部 FFmpeg 音频元数据无效", text[-4000:])
    return {"duration": float(seconds), "sampleRate": float(rate_match.group(1)),
            "channels": channels}


def _validate_timeout(timeout: float) -> None:
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise MediaError("invalid_args", "媒体处理超时时间无效")


def _probe_native(src: str | os.PathLike[str], *, timeout: float = 10,
                  cancel_requested=lambda: False) -> ProbeResult:
    _validate_timeout(timeout)
    if cancel_requested():
        raise MediaError("cancelled", "媒体 probe 已取消")
    command = _command("probe", "--input", str(Path(src).absolute()))
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        proc = _spawn(command, stdin=subprocess.DEVNULL, stdout=out_file,
                      stderr=err_file, bufsize=0)
        deadline = time.monotonic() + timeout
        try:
            while proc.poll() is None:
                if cancel_requested():
                    _terminate(proc)
                    raise MediaError("cancelled", "媒体 probe 已取消")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _terminate(proc)
                    raise MediaError("timeout", "媒体 probe 超时")
                try:
                    proc.wait(timeout=min(0.05, remaining))
                except subprocess.TimeoutExpired:
                    continue
            if cancel_requested():
                raise MediaError("cancelled", "媒体 probe 已取消")
            out_file.seek(0, os.SEEK_END)
            if out_file.tell() > _MAX_PROBE_BYTES:
                raise MediaError("decode_failed", "probe 元数据超限")
            out_file.seek(0)
            payload_bytes = out_file.read(_MAX_PROBE_BYTES + 1)
            if proc.returncode:
                err_file.seek(0, os.SEEK_END)
                err_file.seek(max(0, err_file.tell() - _MAX_ERROR_BYTES))
                raise decode_error(err_file.read(_MAX_ERROR_BYTES))
            payload = json.loads(payload_bytes.decode("utf-8"))
            duration = payload.get("duration") if isinstance(payload, dict) else None
            sample_rate = payload.get("sampleRate") if isinstance(payload, dict) else None
            channels = payload.get("channels") if isinstance(payload, dict) else None
            if (type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0
                    or type(sample_rate) not in (int, float) or not math.isfinite(sample_rate)
                    or sample_rate <= 0 or type(channels) is not int or channels < 1):
                raise MediaError("decode_failed", "probe 元数据格式无效")
            return {"duration": float(duration), "sampleRate": float(sample_rate),
                    "channels": channels}
        except (UnicodeError, ValueError, TypeError) as exc:
            raise MediaError("decode_failed", "probe 元数据格式无效") from exc
        finally:
            if proc.poll() is None:
                _terminate(proc)
            if proc.poll() is None:
                proc.kill()
            proc.wait()


def probe(src: str | os.PathLike[str], *, timeout: float = 10,
          cancel_requested=lambda: False) -> ProbeResult:
    _validate_timeout(timeout)
    mode = backend()
    if mode == "ffmpeg":
        return _probe_ffmpeg(src, timeout=timeout, cancel_requested=cancel_requested)
    try:
        return _probe_native(src, timeout=timeout, cancel_requested=cancel_requested)
    except MediaError as error:
        if mode != "auto" or error.code != "unsupported_format":
            raise
    return _probe_ffmpeg(src, timeout=timeout, cancel_requested=cancel_requested)


def to_wav(src: str | os.PathLike[str], dst: str | os.PathLike[str], *,
           rate: int = 44_100, channels: int = 2, timeout: float = 60,
           cancel_requested=lambda: False) -> None:
    if (type(rate) is not int or not 8_000 <= rate <= 192_000
            or type(channels) is not int or channels not in (1, 2)):
        raise MediaError("invalid_args", "WAV 目标格式无效")
    _validate_timeout(timeout)
    mode = backend()
    source = str(Path(src).absolute())
    target = Path(dst).absolute()
    try:
        if target.exists():
            raise MediaError("output_failed", "WAV 输出目标已存在")
    except OSError as exc:
        raise MediaError("output_failed", "无法检查 WAV 输出目标") from exc
    staged = target.with_name(f".{target.name}.momo-stage-{uuid.uuid4().hex}.wav")
    native_command = None
    if mode != "ffmpeg":
        native_command = _command("wav", "--input", source, "--output", str(staged),
                                  "--rate", str(rate), "--channels", str(channels), "--bits", "16")
    deadline = time.monotonic() + timeout

    def execute(command: list[str], native: bool) -> None:
        if cancel_requested():
            raise MediaError("cancelled", "媒体转码已取消")
        with tempfile.TemporaryFile() as err_file:
            proc = _spawn(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=err_file, bufsize=0)
            try:
                while proc.poll() is None:
                    if cancel_requested():
                        _terminate(proc)
                        raise MediaError("cancelled", "媒体转码已取消")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        _terminate(proc)
                        raise MediaError("timeout", "媒体转码超时")
                    try:
                        proc.wait(timeout=min(0.05, remaining))
                    except subprocess.TimeoutExpired:
                        continue
                if cancel_requested():
                    raise MediaError("cancelled", "媒体转码已取消")
                if proc.returncode:
                    err_file.seek(max(0, err_file.tell() - _MAX_ERROR_BYTES))
                    raw_error = err_file.read(_MAX_ERROR_BYTES)
                    if native:
                        raise decode_error(raw_error)
                    detail = raw_error.decode("utf-8", "replace")[-4000:]
                    raise MediaError("decode_failed", "外部 FFmpeg 转码失败", detail)
            finally:
                if proc.poll() is None:
                    _terminate(proc)
                if proc.poll() is None:
                    proc.kill()
                proc.wait()

    try:
        if mode == "ffmpeg":
            command = [ffmpeg_path(), "-nostdin", "-hide_banner", "-loglevel", "error",
                       "-y", "-i", source, "-map", "0:a:0", "-vn", "-ac", str(channels),
                       "-ar", str(rate), "-c:a", "pcm_s16le", "-f", "wav", str(staged)]
            execute(command, native=False)
        else:
            try:
                execute(native_command, native=True)
            except MediaError as error:
                if mode != "auto" or error.code != "unsupported_format":
                    raise
                staged.unlink(missing_ok=True)
                command = [ffmpeg_path(), "-nostdin", "-hide_banner", "-loglevel", "error",
                           "-y", "-i", source, "-map", "0:a:0", "-vn", "-ac", str(channels),
                           "-ar", str(rate), "-c:a", "pcm_s16le", "-f", "wav", str(staged)]
                execute(command, native=False)
        if not staged.is_file():
            raise MediaError("output_failed", "媒体 helper 未生成 WAV")
        try:
            # On Windows os.rename is atomic within the same volume and refuses an existing target.
            os.rename(staged, target)
        except OSError as exc:
            raise MediaError("output_failed", "无法发布已完成的 WAV") from exc
    finally:
        try:
            staged.unlink()
        except FileNotFoundError:
            pass
        # The helper's own GUID temp uses this unique staging filename as a prefix.
        prefix = f".{staged.name}.tmp"
        try:
            for leftover in staged.parent.iterdir():
                if leftover.name.startswith(prefix) and leftover.is_file():
                    leftover.unlink()
        except OSError:
            pass


def to_mono_16k(src: str | os.PathLike[str], dst: str | os.PathLike[str], *,
                 timeout: float = 60, cancel_requested=lambda: False) -> None:
    to_wav(src, dst, rate=16_000, channels=1, timeout=timeout,
           cancel_requested=cancel_requested)
