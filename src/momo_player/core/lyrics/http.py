"""Bounded HTTP transport shared by lyrics providers."""
from __future__ import annotations

import math
import os
import queue
import selectors
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Mapping
from threading import Event
from time import monotonic

from momo_yomi.config import LY as CFG
from ..platform_win import console as WIN_CONSOLE

_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_READ_BYTES = 64 * 1024
_CANCEL_POLL_S = 0.05


class LyricsNetworkError(RuntimeError):
    pass


class LyricsTransientError(LyricsNetworkError):
    """An interrupted transfer or a temporary upstream server failure."""


class LyricsRateLimited(LyricsNetworkError):
    """The upstream server returned HTTP 429."""


class LyricsRequestTimeout(LyricsNetworkError):
    """One transfer timed out before its parent search deadline."""


class ManualSearchCanceled(RuntimeError):
    """The search's cancel event was set."""


class ManualSearchTimeout(TimeoutError):
    """The absolute deadline for the entire search expired."""


class ManualSearchNetworkError(LyricsNetworkError):
    """No query returned a valid provider response within the search budget."""


def check_search_budget(deadline: float, cancel_event: Event | None) -> float:
    if cancel_event is not None and cancel_event.is_set():
        raise ManualSearchCanceled("歌词搜索已取消")
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ManualSearchTimeout("歌词搜索超时")
    return remaining


def _curl_env(url: str) -> dict[str, str] | None:
    # Preserve urllib's macOS SystemConfiguration fallback when the process
    # environment has no proxy settings. Apply system bypass rules to the provider.
    if sys.platform != "darwin" or urllib.request.getproxies_environment():
        return None
    proxies = urllib.request.getproxies()
    if not proxies:
        return None
    env = os.environ.copy()
    for scheme in ("http", "https"):
        if proxy := proxies.get(scheme):
            env[f"{scheme}_proxy"] = proxy
    provider = urllib.parse.urlsplit(url).hostname
    if provider and urllib.request.proxy_bypass(provider):
        env["no_proxy"] = provider
    return env


def _read_windows_pipes(transfer, body: bytearray, remaining_time, cancel_event: Event | None,
                        readers: list[threading.Thread]) -> bytes:
    assert transfer.stdout is not None and transfer.stderr is not None
    chunks: queue.Queue[tuple[str, bytes | None]] = queue.Queue(maxsize=8)
    reader_stop = threading.Event()

    def deliver(name: str, chunk: bytes | None) -> bool:
        while not reader_stop.is_set():
            try:
                chunks.put((name, chunk), timeout=_CANCEL_POLL_S)
                return True
            except queue.Full:
                continue
        return False

    def read_stream(name: str, stream) -> None:
        try:
            while not reader_stop.is_set():
                chunk = stream.read(_READ_BYTES)
                if not chunk or not deliver(name, chunk):
                    break
        except OSError:
            pass
        finally:
            deliver(name, None)

    for name, stream in (("stdout", transfer.stdout), ("stderr", transfer.stderr)):
        reader = threading.Thread(target=read_stream, args=(name, stream),
                                  name=f"curl-{name}", daemon=True)
        readers.append(reader)
        reader.start()

    open_streams = {"stdout", "stderr"}
    status = bytearray()
    try:
        while open_streams:
            wait = remaining_time()
            if cancel_event is not None:
                wait = min(wait, _CANCEL_POLL_S)
            try:
                name, chunk = chunks.get(timeout=wait)
            except queue.Empty:
                continue
            remaining_time()
            if chunk is None:
                open_streams.discard(name)
            elif name == "stdout":
                body.extend(chunk)
                if len(body) > _MAX_RESPONSE_BYTES:
                    raise LyricsNetworkError("上游响应过大")
            elif len(status) < 16384:
                status.extend(chunk[:16384 - len(status)])
    finally:
        reader_stop.set()
    return bytes(status)


def fetch_text(url: str, *, deadline: float, cancel_event: Event | None,
               headers: Mapping[str, str], https_only: bool = True, timeout_s: float = math.inf) -> str:
    """Fetch one UTF-8 response within the request and absolute search deadlines.

    macOS supplies curl. Supervising it also bounds a blocked DNS resolver or a
    server trickling bytes, and lets cancellation close the socket before we return.
    By default only HTTPS is allowed and redirects are not followed.
    """
    request_deadline = min(deadline, monotonic() + min(float(CFG["http_timeout_s"]), timeout_s))
    curl = "/usr/bin/curl" if sys.platform == "darwin" else shutil.which("curl")
    if not curl:
        raise LyricsNetworkError("找不到 curl")

    def remaining_time() -> float:
        remaining = min(check_search_budget(deadline, cancel_event), request_deadline - monotonic())
        if remaining <= 0:
            raise LyricsRequestTimeout("上游请求超时")
        return remaining

    # -q as the first option disables .curlrc. The URL and headers are provider-controlled.
    remaining_time()
    env = _curl_env(url)
    transport = (["--proto", "=https"] if https_only else
                 ["--location", "--max-redirs", "5", "--proto", "=http,https",
                  "--proto-redir", "=http,https"])
    args = [curl, "-q", "--silent", "--fail", "--write-out", "%{stderr}%{http_code}", *transport]
    for name, value in headers.items():
        args.extend(("--header", f"{name}: {value}"))
    args.extend(("--max-time", f"{max(0.001, remaining_time()):.3f}", "--globoff", "--url", url))
    body = bytearray()
    status = b""
    windows_readers: list[threading.Thread] = []
    spawn = WIN_CONSOLE.popen if os.name == "nt" else subprocess.Popen
    try:
        with spawn(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                   stderr=subprocess.PIPE, env=env, bufsize=0) as transfer:
            try:
                if os.name == "nt":
                    status = _read_windows_pipes(transfer, body, remaining_time, cancel_event, windows_readers)
                else:
                    assert transfer.stdout is not None
                    fd = transfer.stdout.fileno()
                    with selectors.DefaultSelector() as output:
                        output.register(fd, selectors.EVENT_READ)
                        while True:
                            wait = remaining_time()
                            if cancel_event is not None:
                                wait = min(wait, _CANCEL_POLL_S)
                            ready = output.select(wait)
                            remaining_time()
                            if not ready:
                                continue
                            # A single OS read does not wait for a full chunk.
                            chunk = os.read(fd, min(_READ_BYTES, _MAX_RESPONSE_BYTES - len(body) + 1))
                            remaining_time()
                            if not chunk:
                                break
                            body.extend(chunk)
                            if len(body) > _MAX_RESPONSE_BYTES:
                                raise LyricsNetworkError("上游响应过大")
                while transfer.poll() is None:
                    wait = min(remaining_time(), _CANCEL_POLL_S)
                    if cancel_event is not None:
                        cancel_event.wait(wait)
                    else:
                        time.sleep(wait)
                remaining_time()
                if transfer.returncode == 28:
                    raise LyricsRequestTimeout("上游请求超时")
                if transfer.returncode:
                    # In silent mode stderr carries only the fixed-size write-out status.
                    if os.name != "nt":
                        assert transfer.stderr is not None
                        status = transfer.stderr.read(3)
                    code = transfer.returncode
                    if code == 22:
                        if status[:3] == b"429":
                            raise LyricsRateLimited("上游请求频率受限")
                        if status[:3] in (b"500", b"502", b"503", b"504"):
                            raise LyricsTransientError(
                                f"上游请求失败 (HTTP {status[:3].decode('ascii')})")
                    if code in (18, 52, 55, 56, 92):
                        raise LyricsTransientError(f"上游连接中断 (curl {code})")
                    raise LyricsNetworkError(f"上游请求失败 (curl {code})")
            finally:
                if os.name != "nt" and transfer.poll() is None:
                    transfer.kill()
    except ManualSearchTimeout:  # Also an OSError, but never eligible for retry.
        raise
    except OSError as exc:
        check_search_budget(deadline, cancel_event)
        raise LyricsNetworkError(str(exc)) from exc
    finally:
        for reader in windows_readers:
            reader.join(timeout=1)
    text = body.decode("utf-8", "replace")
    check_search_budget(deadline, cancel_event)
    return text
