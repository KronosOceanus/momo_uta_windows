"""应用更新检查：只读 GitHub Release 元数据，不下载、不替换应用。"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from urllib.error import HTTPError, URLError

from momo_player.version import __version__

RELEASE_REPO = "KronosOceanus/momo_uta_windows"
RELEASE_PATH = f"/{RELEASE_REPO}/releases/"
_API = f"https://api.github.com/repos/{RELEASE_REPO}/releases/latest"
_RELEASE = f"https://github.com{RELEASE_PATH}"
_WINDOWS_TAG = re.compile(r"v([0-9]+\.[0-9]+\.[0-9]+)-win", re.ASCII)
_MAX_BODY = 1_000_000
_CACHE_TTL = 300.0
_CACHE: dict[str, object] = {"at": 0.0, "data": None}


class UpdateError(Exception):
    """Update metadata could not be fetched or parsed."""


def release_url(tag: str) -> str | None:
    """Return the canonical Windows release URL for a supported tag."""
    return _RELEASE + "tag/" + tag if _WINDOWS_TAG.fullmatch(tag) else None


def _version_parts(value: str) -> tuple[int, ...] | None:
    match = re.match(r"^[vV]?(\d+(?:\.\d+)*)", str(value or "").strip())
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _is_newer(latest: str, current: str) -> bool:
    left, right = _version_parts(latest), _version_parts(current)
    if left is None or right is None:
        raise UpdateError("版本号格式异常")
    width = max(len(left), len(right))
    return left + (0,) * (width - len(left)) > right + (0,) * (width - len(right))


def _request() -> dict:
    request = urllib.request.Request(
        _API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"momo-uta/{__version__}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            raw = response.read(_MAX_BODY + 1)
    except HTTPError as exc:
        if exc.code == 403:
            raise UpdateError("请求过于频繁，请稍后再试") from exc
        raise UpdateError("检查更新失败，请稍后重试") from exc
    except (URLError, OSError, TimeoutError) as exc:
        raise UpdateError("网络连接失败，请检查网络后重试") from exc
    if len(raw) > _MAX_BODY:
        raise UpdateError("更新信息过大")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise UpdateError("更新信息格式异常") from exc
    if not isinstance(data, dict):
        raise UpdateError("更新信息格式异常")
    return data


def check_update(*, force: bool = False) -> dict:
    now = time.monotonic()
    cached = _CACHE.get("data")
    if not force and cached is not None and now - float(_CACHE.get("at") or 0) < _CACHE_TTL:
        return dict(cached)  # type: ignore[arg-type]
    try:
        data = _request()
        tag = data.get("tag_name")
        url = release_url(tag) if isinstance(tag, str) else None
        if url is None:
            raise UpdateError("Windows 发布版本号格式异常")
        latest = tag[1:-4]
        notes = data.get("body")
        notes = notes[:6000] if isinstance(notes, str) else ""
        result = {
            "ok": True,
            "current": __version__,
            "latest": latest,
            "tag": tag,
            "has_update": _is_newer(latest, __version__),
            "url": url,
            "notes": notes,
            "published_at": data.get("published_at") if isinstance(data.get("published_at"), str) else "",
        }
    except UpdateError as exc:
        return {"ok": False, "current": __version__, "error": str(exc)}
    _CACHE.update({"at": now, "data": dict(result)})
    return result
