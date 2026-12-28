#!/usr/bin/env python3
"""歌词缓存层：键值、文件路径、命中判断、写入（含本地 lrc）。"""
from __future__ import annotations

import hashlib
import json
import time
import unicodedata
from pathlib import Path

from momo_yomi.config import LY as CFG
from momo_yomi.paths import CACHE as STATE_CACHE

from .. import fsio as FS
from .document import valid_lrc
from .normalize import format_artist


CACHE = STATE_CACHE / "lyrics"


def _key(title: str, artist: str) -> str:
    t = unicodedata.normalize("NFKC", title or "").lower()
    a = format_artist(unicodedata.normalize("NFKC", artist or "")).lower()
    return hashlib.md5(f"{t}|{a}".encode()).hexdigest()[:16]


def cache_path(title: str, artist: str) -> Path:
    return CACHE / f"{_key(title, artist)}.json"


def _negative_fresh(old: dict, path: Path) -> bool:
    ttl = float(CFG.get("negative_ttl_days", 7) or 0) * 86400
    if ttl <= 0 or not old.get("miss"):
        return False
    checked = old.get("checked_at")
    if checked is None:
        try:
            checked = path.stat().st_mtime
        except OSError:
            return False
    try:
        return time.time() - float(checked) < ttl
    except (TypeError, ValueError):
        return False


def read_match(path: Path, duration: float) -> dict | None:
    """Read a reusable match result, including a fresh negative entry."""
    if not path.exists():
        return None
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(old, dict):
            return None
        old_lrc = old.get("lrc") or ""
        cached_ok = not old_lrc or valid_lrc(old_lrc)
        if cached_ok and (not duration or old.get("duration") or old.get("miss")):
            if not old.get("miss") or _negative_fresh(old, path):
                return old
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass
    return None


def write_match(path: Path, title: str, artist: str, hit: dict | None, status: str) -> None:
    """Persist a completed match or a definitive miss using the existing cache format."""
    FS.atomic_write_json(path, {**hit, "title": title, "artist_q": artist} if hit else {
        "miss": True, "reason": status, "checked_at": time.time()}, indent=None)
