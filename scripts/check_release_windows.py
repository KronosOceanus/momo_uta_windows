#!/usr/bin/env python3
"""Validate the Windows x64 onedir package and bundled PE manifests."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    import pefile
except ImportError as exc:  # PyInstaller installs pefile as a dependency.
    raise SystemExit("pefile is required to validate Windows release manifests") from exc

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "win64"
MANIFEST_NS = "{http://schemas.microsoft.com/SMI/2016/WindowsSettings}"
FFMPEG_ARCHIVE_SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
HTDEMUCS_SHA256 = "8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4"
TORCH_VERSION = "2.7.1+cpu"
DEMUCS_VERSION = "4.1.0"
NUMPY_VERSION = "1.26.4"


def project_version() -> str:
    match = re.search(r'^version\s*=\s*"([^"]+)"',
                      (ROOT / "pyproject.toml").read_text("utf-8"), re.M)
    if not match:
        raise SystemExit("pyproject.toml version missing")
    return match.group(1)


def read_manifest(path: Path) -> ET.Element:
    pe = pefile.PE(str(path), fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
    resource_directory = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
    if resource_directory is None:
        raise ValueError(f"missing RT_MANIFEST: {path}")
    for resource_type in resource_directory.entries:
        if resource_type.id != pefile.RESOURCE_TYPE["RT_MANIFEST"]:
            continue
        for resource_id in resource_type.directory.entries:
            for language in resource_id.directory.entries:
                data = language.data.struct
                return ET.fromstring(pe.get_data(data.OffsetToData, data.Size))
    raise ValueError(f"missing RT_MANIFEST: {path}")


def verify_pe(path: Path, expected_machine: int = 0x8664) -> None:
    pe = pefile.PE(str(path), fast_load=True)
    if pe.FILE_HEADER.Machine != expected_machine:
        raise ValueError(f"wrong PE machine in {path}: {pe.FILE_HEADER.Machine:#x}")
    manifest = read_manifest(path)
    value = manifest.find(f".//{MANIFEST_NS}longPathAware")
    if value is None or (value.text or "").lower() != "true":
        raise ValueError(f"missing longPathAware=true in {path}")


def validate_tree(root: Path, variant: str) -> None:
    version = project_version()
    name = f"momo-uta-{variant}"
    app = root / name
    main = app / f"{name}.exe"
    helper = app / "native" / "momo-audio.exe"
    ffmpeg = app / "bin" / "ffmpeg.exe"
    for path in (main, helper, ffmpeg, app / "LICENSE", app / "THIRD_PARTY_NOTICES.md",
                 app / "README-Windows.txt", app / "licenses" / "ffmpeg-GPLv3.txt",
                 app / "licenses" / "ffmpeg-buildconf.txt", app / "BUILD-INFO.json"):
        if not path.is_file():
            raise ValueError(f"missing package file: {path}")
    verify_pe(main)
    verify_pe(helper)
    if not (app / "_internal" / "momo_player" / "static").is_dir():
        raise ValueError("frozen Web assets are missing")
    info = json.loads((app / "BUILD-INFO.json").read_text("utf-8-sig"))
    if info.get("version") != version or info.get("variant") != variant:
        raise ValueError("build metadata version/variant mismatch")
    if info.get("ffmpeg_archive_sha256") != FFMPEG_ARCHIVE_SHA256:
        raise ValueError("FFmpeg archive provenance hash mismatch")
    binary_hash = hashlib.sha256(ffmpeg.read_bytes()).hexdigest()
    if info.get("ffmpeg_binary_sha256") != binary_hash:
        raise ValueError("bundled FFmpeg binary hash mismatch")
    result = subprocess.run([str(ffmpeg), "-version"], capture_output=True, text=True, timeout=10)
    if result.returncode or "ffmpeg version 9.1" not in result.stdout:
        raise ValueError(f"unexpected bundled ffmpeg: {result.stdout[:200]}")
    if variant == "full":
        model_repo = app / "_internal" / "models" / "htdemucs"
        checkpoint = model_repo / "955717e8-8726e21a.th"
        model_yaml = model_repo / "htdemucs.yaml"
        if not checkpoint.is_file() or not model_yaml.is_file():
            raise ValueError("full package is missing the local htdemucs repository")
        if hashlib.sha256(checkpoint.read_bytes()).hexdigest() != HTDEMUCS_SHA256:
            raise ValueError("bundled HTDemucs checkpoint hash mismatch")
        if "955717e8" not in model_yaml.read_text("ascii"):
            raise ValueError("invalid local htdemucs.yaml signature")
        if info.get("torch") != TORCH_VERSION or info.get("torchaudio") != TORCH_VERSION:
            raise ValueError("full package Torch version mismatch")
        if info.get("demucs") != DEMUCS_VERSION or info.get("numpy") != NUMPY_VERSION \
                or info.get("htdemucs_sha256") != HTDEMUCS_SHA256:
            raise ValueError("full package Demucs/NumPy/model metadata mismatch")
        if not list((app / "_internal" / "torch" / "lib").glob("*.dll")):
            raise ValueError("full package is missing torch/lib DLLs")
        third_party_licenses = app / "_internal" / "licenses" / "third-party"
        if not third_party_licenses.is_dir() or not list(third_party_licenses.glob("**/*")):
            raise ValueError("full package is missing Python third-party licenses")
    elif (app / "_internal" / "torch").exists():
        raise ValueError("thin package unexpectedly contains Torch")


def main() -> int:
    variant = os.environ.get("MOMO_VARIANT", "thin")
    if variant not in ("thin", "full"):
        raise SystemExit(f"unsupported MOMO_VARIANT: {variant}")
    version = project_version()
    tree = DIST / variant
    archive = DIST / f"Taoge-{version}-win-x64-{variant}.zip"
    validate_tree(tree, variant)
    if not archive.is_file():
        raise SystemExit(f"missing archive: {archive}")
    with zipfile.ZipFile(archive) as package:
        broken = package.testzip()
        if broken:
            raise SystemExit(f"corrupt zip member: {broken}")
        names = set(package.namelist())
        prefix = f"momo-uta-{variant}/"
        required_members = [f"{prefix}momo-uta-{variant}.exe",
                            f"{prefix}native/momo-audio.exe", f"{prefix}bin/ffmpeg.exe",
                            f"{prefix}LICENSE", f"{prefix}THIRD_PARTY_NOTICES.md",
                            f"{prefix}README-Windows.txt", f"{prefix}licenses/ffmpeg-buildconf.txt"]
        if variant == "full":
            required_members.extend([
                f"{prefix}_internal/models/htdemucs/955717e8-8726e21a.th",
                f"{prefix}_internal/models/htdemucs/htdemucs.yaml",
            ])
        for relpath in required_members:
            if relpath not in names:
                raise SystemExit(f"missing archive member: {relpath}")
        if variant == "full" and not any(
                name.startswith(f"{prefix}_internal/licenses/third-party/") for name in names):
            raise SystemExit("missing archived Python third-party licenses")
    print(f"Windows {variant} x64 package verified: {archive}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
