#!/usr/bin/env python3
"""歌词标题排除策略。"""
from __future__ import annotations

import json
from momo_yomi.paths import curated_file

from .normalize import normalize_name


def _exclude_patterns() -> list[str]:
    try:
        path = curated_file("lyrics_exclude.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        patterns = data.get("patterns", []) if isinstance(data, dict) else []
        return [x.lower() for x in patterns if isinstance(x, str)] \
            if isinstance(patterns, list) else []
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []


_PATTERNS = None


def is_excluded(name: str) -> bool:
    """歌名/歌词名里含伴奏、卡拉OK 之类 → 排除。"""
    global _PATTERNS
    if _PATTERNS is None:
        _PATTERNS = _exclude_patterns()
    n = normalize_name(name)
    return any(normalize_name(x) in n for x in _PATTERNS)
