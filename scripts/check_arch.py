#!/usr/bin/env python3
"""架构边界检查：违反依赖规则就退出码 1。

规则（见 docs/architecture.md §2）：
  1. momo_yomi 不能 import 任何 momo_player*
  2. core 不能 import service / http
  3. service 不能 import http
  4. http 不能 import momo_uta_app
  5. 歌词实现按职责依赖子模块，兼容入口只供调用方使用
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RULES = {
    "src/momo_yomi": ("momo_player", "momo_uta_app"),
    "src/momo_player/core": ("momo_player.service", "momo_player.http",
                                "momo_uta_app"),
    "src/momo_player/service": ("momo_player.http", "momo_uta_app"),
    "src/momo_player/http": ("momo_uta_app",),
}

LYRICS = "momo_player.core.lyrics"
LYRICS_CORE_HELPERS = {"cache": "momo_player.core.fsio", "sources": "momo_player.core.lrc_doc"}
LYRICS_PLATFORM_HELPERS = {
    "http": {"momo_player.core.platform_win.console"},
}
LYRICS_DEPS = {
    "audio": (),
    "normalize": (),
    "document": (),
    "http": (),
    "types": ("normalize",),
    "matching": ("normalize", "types"),
    "cache": ("document", "normalize"),
    "text": ("document", "matching", "normalize", "types"),
    "sources": ("document", "http", "matching", "normalize", "text", "types"),
    "automatic": ("cache", "http", "matching", "sources", "text", "types"),
}


def module_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[0] == "src":
        parts = parts[1:]
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def imports_of(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    module = module_name(path)
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:                      # 相对导入 → 绝对
                parts = package.split(".")
                base = parts[: len(parts) - node.level + 1] if node.level <= len(parts) else []
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            for alias in node.names:
                child = f"{mod}.{alias.name}"
                target = ROOT / "src" / child.replace(".", "/")
                if alias.name != "*" and (target.with_suffix(".py").is_file()
                                          or (target / "__init__.py").is_file()):
                    out.append(child)
                else:
                    out.append(mod)
    return list(dict.fromkeys(m for m in out if m))


def lyrics_violations(path: Path, here: str, imports: list[str]) -> list[str]:
    layer = here.removeprefix(LYRICS + ".").partition(".")[0]
    if here == "momo_player.service.lyrics":
        layer = "service"
        allowed = LYRICS_DEPS.keys()
    elif here.startswith(LYRICS + "."):
        allowed = LYRICS_DEPS.get(layer, ())
    else:
        return []
    bad = []
    for mod in imports:
        if mod == LYRICS:
            bad.append(f"{path}: import {mod}（请直接引用实现子模块）")
        elif mod.startswith(LYRICS + "."):
            dependency = mod.removeprefix(LYRICS + ".").partition(".")[0]
            if dependency not in allowed:
                bad.append(f"{path}: import {mod}（超出 {layer} 的歌词模块依赖范围）")
        elif (here.startswith(LYRICS + ".")
              and (mod == "momo_player.core" or mod.startswith("momo_player.core."))
              and mod != LYRICS_CORE_HELPERS.get(layer)
              and mod not in LYRICS_PLATFORM_HELPERS.get(layer, set())):
            bad.append(f"{path}: import {mod}（超出 {layer} 的核心模块依赖范围）")
    return bad


def main() -> int:
    bad = []
    for pkg_dir, forbidden in RULES.items():
        d = ROOT / pkg_dir
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*.py")):
            here = module_name(f)
            for mod in imports_of(f):
                if here == mod or mod.startswith(here + "."):
                    continue
                for f_ in forbidden:
                    if mod == f_ or mod.startswith(f_ + "."):
                        bad.append(f"{f.relative_to(ROOT)}: import {mod}（禁止：{f_}）")
    lyrics_paths = sorted((ROOT / "src/momo_player/core/lyrics").rglob("*.py"))
    lyrics_paths.append(ROOT / "src/momo_player/service/lyrics.py")
    for path in lyrics_paths:
        if path.is_file():
            bad.extend(lyrics_violations(path.relative_to(ROOT), module_name(path), imports_of(path)))
    if bad:
        print("架构越界：")
        for b in bad:
            print("  " + b)
        return 1
    print("架构检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
