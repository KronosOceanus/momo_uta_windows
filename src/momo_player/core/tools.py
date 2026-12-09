"""外部工具解析：优先显式路径，其次包内，再其次常见安装目录。"""
from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

from momo_yomi.paths import BUNDLE


def _candidate_names(name: str) -> list[str]:
    if os.name != "nt" or Path(name).suffix:
        return [name]
    extensions = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";")
    return [name + extension.lower() for extension in extensions if extension]


def _candidates(name: str) -> list[Path]:
    names = _candidate_names(name)
    out: list[Path] = []
    for filename in names:
        bundle_bin = BUNDLE / "bin" / filename
        if bundle_bin.parent.is_dir():
            out.append(bundle_bin)
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        out.extend(root / filename for root in (
            local / "Microsoft" / "WinGet" / "Links",
            Path.home() / "scoop" / "shims",
            Path("C:/ProgramData/chocolatey/bin"),
            Path("C:/ffmpeg/bin"),
        ) for filename in names)
    else:
        for filename in names:
            out.extend((Path("/opt/homebrew/bin") / filename,
                        Path("/usr/local/bin") / filename,
                        Path.home() / ".local" / "bin" / filename,
                        Path.home() / ".pyenv" / "shims" / filename))
    found = shutil.which(name)
    if found:
        out.append(Path(found))
    return out


def _is_executable(path: Path) -> bool:
    try:
        if not path.is_file():
            return False
        if os.name == "nt":
            pathext = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD")
            return path.suffix.lower() in {ext.lower() for ext in pathext.split(";") if ext}
        return os.access(path, os.X_OK)
    except OSError:
        return False


def find_tool(name: str, env: str | None = None) -> str | None:
    """返回可执行工具路径；env 指定的路径优先。"""
    if env:
        value = os.environ.get(env)
        if value:
            p = Path(value)
            if _is_executable(p):
                return str(p)
            found = shutil.which(value)
            if found and _is_executable(Path(found)):
                return found
    for p in _candidates(name):
        if _is_executable(p):
            return str(p)
    return None


def umxhq_available() -> bool:
    weights = BUNDLE / "models" / "umxhq" / "vocals-b62c91ce.pth"
    if not weights.is_file():
        return False
    try:
        return importlib.util.find_spec("openunmix") is not None
    except (ImportError, ValueError):
        return False


def demucs_available() -> bool:
    """可用内置 UMX-HQ，或在 thin/开发环境使用外部 Demucs。"""
    if umxhq_available():
        return True
    if find_tool("demucs", "MOMO_DEMUCS"):
        return True
    try:
        return importlib.util.find_spec("demucs") is not None
    except (ImportError, ValueError):
        return False


def missing_tools() -> list[str]:
    missing = []
    if not find_tool("ffmpeg", "MOMO_FFMPEG"):
        missing.append("ffmpeg")
    if not demucs_available():
        missing.append("demucs")
    return missing
