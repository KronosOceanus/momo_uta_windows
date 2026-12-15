"""Windows/macOS project paths: immutable resources and writable state roots."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

_FROZEN = bool(getattr(sys, "frozen", False))
_DEV_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = Path(getattr(sys, "_MEIPASS", _DEV_ROOT))
BUNDLE = SOURCE_ROOT
SOURCE_DATA = SOURCE_ROOT / "data"
SOURCE_CURATED = SOURCE_DATA / "curated"

_LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
_NEW_HOME = _LOCAL_APPDATA / "momo uta"
_DEV_HOME = _LOCAL_APPDATA / "momo uta dev"
_state_override = (os.environ.get("MOMO_STATE_HOME") or os.environ.get("MOMO_HOME")
                   or os.environ.get("NIHONCO_HOME"))
STATE_ROOT = Path(_state_override).expanduser() if _state_override else (
    _NEW_HOME if _FROZEN else _DEV_HOME
)
STATE_DATA = STATE_ROOT / "data"

# Compatibility aliases: application ROOT/DATA always mean writable state.
ROOT = STATE_ROOT
DATA = STATE_DATA
TOOLS = SOURCE_ROOT / "tools"
CONFIG = SOURCE_ROOT / "config"
TABLES = SOURCE_DATA / "tables"
CORPUS = SOURCE_DATA / "corpus"
EVAL = SOURCE_ROOT / "eval"
GOLD = EVAL / "gold"
REPORTS = EVAL / "reports"

# Mutable application state. CURATED is the user-state copy; tools can use
# SOURCE_CURATED explicitly, and MOMO_CURATED_ROOT selects a subprocess source.
SOURCES = STATE_DATA / "sources"
STATE_CURATED = STATE_DATA / "curated"
CURATED = STATE_CURATED
CACHE = STATE_DATA / "cache"
LYRICS = STATE_DATA / "lyrics"
VOCALS = STATE_DATA / "vocals"
TMP = STATE_DATA / "tmp"
APP_LOCK = STATE_DATA / "app.lock"


def curated_file(name: str) -> Path:
    """Resolve a curated file from an explicit override, state copy, or resource."""
    override = os.environ.get("MOMO_CURATED_ROOT")
    if override:
        return Path(override).expanduser() / name
    candidate = CURATED / name
    if candidate.is_file():
        return candidate
    seed = SOURCE_CURATED / name
    return seed if seed.is_file() else candidate


def bootstrap() -> None:
    """Create writable state dirs and seed missing defaults; never migrate repo data."""
    for directory in (CURATED, CACHE, LYRICS, VOCALS, SOURCES, TMP, STATE_ROOT / "tmp"):
        directory.mkdir(parents=True, exist_ok=True)
    for name in ("lyrics_exclude.json", "glossary_lyrics.json", "counters.json"):
        seed = SOURCE_CURATED / name
        target = CURATED / name
        if not target.exists() and seed.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".tmp")
            try:
                shutil.copy2(seed, temporary)
                os.replace(temporary, target)
            finally:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass


# Preserve the packaged Windows initialization behavior. Development bootstrap
# is explicit from the app entry point, not an import-time filesystem side effect.
if _FROZEN:
    bootstrap()
