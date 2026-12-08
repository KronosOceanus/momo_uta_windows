# -*- mode: python ; coding: utf-8 -*-
"""Minimal PyInstaller probe for the pinned CPU Torch runtime."""
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
analysis = Analysis(
    [str(ROOT / "packaging" / "torch_probe.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[],
    hiddenimports=["torch", "torchaudio"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["torchvision", "functorch", "triton", "pytest"],
    noarchive=False,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="torch-probe",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
COLLECT(exe, analysis.binaries, analysis.datas, strip=False, upx=False, name="torch-probe")
