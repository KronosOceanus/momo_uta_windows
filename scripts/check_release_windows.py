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
FFMPEG_VERSION = "9.1"
FFMPEG_SOURCE_SHA256 = "1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433"
FORBIDDEN_FFMPEG_FLAGS = ("--enable-libx264", "--enable-libx265", "--enable-libxvid",
                          "--enable-gnutls", "--enable-libzimg", "--enable-libass",
                          "--enable-libvpx", "--enable-libaom", "--enable-libopus")
UMXHQ_SHA256 = "b62c91cedbc7a066f1778ead5b5cecb377aa3a46a31af1cce7c5c8769339d083"
TORCH_VERSION = "2.7.1+cpu"
OPENUNMIX_VERSION = "1.3.0"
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
    if info.get("ffmpeg_source_sha256") != FFMPEG_SOURCE_SHA256:
        raise ValueError("FFmpeg source provenance hash mismatch")
    binary_hash = hashlib.sha256(ffmpeg.read_bytes()).hexdigest()
    if info.get("ffmpeg_binary_sha256") != binary_hash:
        raise ValueError("bundled FFmpeg binary hash mismatch")
    result = subprocess.run([str(ffmpeg), "-hide_banner", "-version"],
                            capture_output=True, text=True, timeout=10)
    if result.returncode or f"ffmpeg version {FFMPEG_VERSION}" not in result.stdout:
        raise ValueError(f"unexpected bundled ffmpeg: {result.stdout[:200]}")
    configure = next((line.strip() for line in result.stdout.splitlines()
                      if line.strip().startswith("configuration:")), "")
    offenders = [flag for flag in FORBIDDEN_FFMPEG_FLAGS if flag in configure]
    if offenders:
        raise ValueError("bundled FFmpeg links third-party libraries: " + ", ".join(offenders))
    buildconf = (app / "licenses" / "ffmpeg-buildconf.txt").read_text("utf-8", errors="replace")
    if FFMPEG_SOURCE_SHA256 not in buildconf:
        raise ValueError("ffmpeg-buildconf.txt does not record the pinned source tarball")
    if variant == "full":
        model = app / "_internal" / "models" / "umxhq" / "vocals-b62c91ce.pth"
        if not model.is_file():
            raise ValueError("full package is missing the local UMX-HQ vocals checkpoint")
        if hashlib.sha256(model.read_bytes()).hexdigest() != UMXHQ_SHA256:
            raise ValueError("bundled UMX-HQ checkpoint hash mismatch")
        if info.get("torch") != TORCH_VERSION or info.get("torchaudio") != TORCH_VERSION:
            raise ValueError("full package Torch version mismatch")
        if info.get("openunmix") != OPENUNMIX_VERSION or info.get("numpy") != NUMPY_VERSION \
                or info.get("umxhq_sha256") != UMXHQ_SHA256:
            raise ValueError("full package Open-Unmix/NumPy/model metadata mismatch")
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
            required_members.append(
                f"{prefix}_internal/models/umxhq/vocals-b62c91ce.pth")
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
