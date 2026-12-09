# -*- mode: python ; coding: utf-8 -*-
"""Windows x64 onedir build; MOMO_VARIANT=thin for the first release line."""
import os
import re
from importlib.metadata import distributions
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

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
            "webview.platforms.android", "torchvision", "functorch", "triton"]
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
binaries = []
if VARIANT == "thin":
    excludes += ["torch", "torchaudio", "demucs", "openunmix"]
else:
    import torch
    torch_lib = Path(torch.__file__).resolve().parent / "lib"
    binaries += [(str(path), "torch/lib") for path in torch_lib.glob("*.dll")]
    datas += collect_data_files("openunmix")
    datas += [(str(ROOT / "build" / "models" / "umxhq"), "models/umxhq")]
    hiddenimports += ["torch", "torchaudio", "numpy", "openunmix"]
    hiddenimports += collect_submodules("openunmix")
    hiddenimports += ["momo_uta_app.umx_worker"]

for dist in distributions():
    dist_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", dist.metadata.get("Name", "unknown"))
    for entry in dist.files or ():
        normalized = str(entry).replace("\\", "/")
        leaf = normalized.rsplit("/", 1)[-1].lower()
        if ".dist-info/" not in normalized.lower() or not leaf.startswith(("license", "copying", "notice")):
            continue
        source = Path(dist.locate_file(entry))
        if source.is_file():
            datas.append((str(source), f"licenses/third-party/{dist_name}"))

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
