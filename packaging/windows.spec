# -*- mode: python ; coding: utf-8 -*-
"""Windows x64 onedir build; MOMO_VARIANT=thin for the first release line."""
import os
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve().parent
VERSION = re.search(r'^version = "([^\"]+)"', (ROOT / "pyproject.toml").read_text("utf-8"),
                    re.M).group(1)
VARIANT = os.environ.get("MOMO_VARIANT", "thin")
assert VARIANT in ("thin", "full"), VARIANT
NAME = f"momo-uta-{VARIANT}"

# Keep data paths relative to the frozen bundle so momo_yomi.paths.BUNDLE works.
datas = [
    (str(ROOT / "config" / "defaults.json"), "config"),
    (str(ROOT / "data" / "tables"), "data/tables"),
    (str(ROOT / "data" / "curated" / "lyrics_exclude.json"), "data/curated"),
    (str(ROOT / "data" / "curated" / "qq_lyrics_aliases.json"), "data/curated"),
    (str(ROOT / "data" / "curated" / "glossary_lyrics.json"), "data/curated"),
    (str(ROOT / "data" / "curated" / "counters.json"), "data/curated"),
    (str(ROOT / "data" / "corpus" / "ndl_reading_stats.json"), "data/corpus"),
    (str(ROOT / "src" / "momo_player" / "static"), "momo_player/static"),
    (str(ROOT / "assets" / "momo-uta-logo.png"), "assets"),
    (str(ROOT / "packaging" / "licenses"), "licenses"),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    (str(ROOT / "README.md"), "."),
]
datas += collect_data_files("sudachidict_core")
datas += collect_data_files("sudachipy")
datas += collect_data_files("pystray")
datas += collect_data_files("PIL")

excludes = ["tkinter", "pytest", "IPython", "AppKit", "Foundation", "PyObjCTools",
            "webview.platforms.cocoa", "webview.platforms.gtk", "webview.platforms.qt",
            "webview.platforms.android", "torch", "torchaudio", "torchvision", "torchgen",
            "functorch", "triton", "demucs"]
hiddenimports = [
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
    "clr_loader",
    "pythonnet",
    "pystray._win32",
    "mutagen",
    "sudachipy",
    "sudachidict_core",
    "momo_yomi.annotate",
    "momo_player.core.vocals",
]

analysis = Analysis(
    [str(ROOT / "src" / "momo_uta_app" / "__main__.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=os.environ.get("MOMO_WINDOWS_ICON") or None,
    manifest=str((ROOT / "packaging" / "windows.manifest").resolve()),
    version=str((ROOT / "build" / "windows-version.txt").resolve()),
)
COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name=NAME,
)
