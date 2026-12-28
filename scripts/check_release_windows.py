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
except ImportError:  # PyInstaller installs pefile for actual Windows release validation.
    pefile = None

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "win64"
MANIFEST_NS = "{http://schemas.microsoft.com/SMI/2016/WindowsSettings}"
FFMPEG_TOOL = re.compile(
    r"^(?:ffmpeg|ffprobe|ffplay)(?:[-_.].*)?\.(?:exe|dll|pyd|bin|so(?:\.\d+)*|dylib|a|lib|zip|txt)$",
    re.IGNORECASE,
)
FFMPEG_DLL = re.compile(
    r"^(?:lib)?(?:avcodec|avformat|avutil|avdevice|avfilter|swresample|swscale|postproc)"
    r"(?:-\d+)?\.(?:dll|pyd|bin|so(?:\.\d+)*|dylib|a|lib)$",
    re.IGNORECASE,
)
TORCHAUDIO_FFMPEG_NATIVE = re.compile(
    r"^(?:_(?:torchaudio|torio)_ffmpeg|lib(?:torchaudio|torio)_ffmpeg)(?:[-_.]?\d+)*"
    r"\.(?:dll|pyd|so(?:\.\d+)*|dylib)$",
    re.IGNORECASE,
)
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
    if pefile is None:
        raise SystemExit("pefile is required to validate Windows release manifests")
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
    if pefile is None:
        raise SystemExit("pefile is required to validate Windows release manifests")
    pe = pefile.PE(str(path), fast_load=True)
    if pe.FILE_HEADER.Machine != expected_machine:
        raise ValueError(f"wrong PE machine in {path}: {pe.FILE_HEADER.Machine:#x}")
    manifest = read_manifest(path)
    value = manifest.find(f".//{MANIFEST_NS}longPathAware")
    if value is None or (value.text or "").lower() != "true":
        raise ValueError(f"missing longPathAware=true in {path}")


def is_forbidden_ffmpeg_member(name: str) -> bool:
    normalized = name.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    for part in parts:
        if part.casefold() in {"ffmpeg", "ffprobe", "ffplay"} or FFMPEG_TOOL.fullmatch(part):
            return True
    return bool(parts and (
        FFMPEG_DLL.fullmatch(parts[-1]) or TORCHAUDIO_FFMPEG_NATIVE.fullmatch(parts[-1])))


def assert_no_ffmpeg_payload(names) -> None:
    forbidden = sorted(name for name in names if is_forbidden_ffmpeg_member(str(name)))
    if forbidden:
        raise ValueError("FFmpeg payload is forbidden in Windows package: " + ", ".join(forbidden[:8]))


def is_model_payload(name: str) -> bool:
    normalized = str(name).replace("\\", "/").strip("/")
    parts = [part.casefold() for part in normalized.split("/") if part]
    suffix = Path(normalized).suffix.casefold()
    if suffix in {".th", ".safetensors"}:
        return True
    if parts and parts[0] == "models":
        return True
    if any(parts[index:index + 2] == ["_internal", "models"]
           for index in range(len(parts) - 1)):
        return True
    return bool(parts and parts[0].startswith("momo-uta-")
                and len(parts) > 1 and parts[1] == "models")


def assert_no_model_payload(names) -> None:
    forbidden = sorted(name for name in names if is_model_payload(str(name)))
    if forbidden:
        raise ValueError("model checkpoint payload is forbidden in Windows package: "
                         + ", ".join(forbidden[:8]))


def assert_demo_driver(app: Path) -> None:
    path = app / "_internal" / "momo_uta_app" / "demo_driver.js"
    if not path.is_file():
        raise ValueError("frozen demo_driver.js is missing; --demo cannot start")


def current_git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    commit = result.stdout.strip()
    if result.returncode != 0 or not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
        raise ValueError("unable to resolve the full current Git commit")
    return commit.lower()


def current_git_tree_clean() -> bool:
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise ValueError("unable to inspect the current Git worktree")
    return not result.stdout.strip()


def validate_provenance(info: dict) -> None:
    commit = info.get("build_commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("build metadata must contain a full 40-character commit")
    if info.get("build_tree_clean") is not True or info.get("build_dirty") is not False:
        raise ValueError("release package must be built from a clean worktree")
    if commit != current_git_commit():
        raise ValueError("package commit does not match the current Git HEAD")
    if not current_git_tree_clean():
        raise ValueError("current Git worktree is dirty")


def validate_tree(root: Path, variant: str) -> dict:
    if variant != "full":
        raise ValueError(f"Windows release checker supports only full (got {variant})")
    assert_no_ffmpeg_payload(path.relative_to(root).as_posix()
                             for path in root.rglob("*") if path.is_file())
    assert_no_model_payload(path.relative_to(root).as_posix()
                            for path in root.rglob("*") if path.is_file())
    version = project_version()
    name = f"momo-uta-{variant}"
    app = root / name
    main = app / f"{name}.exe"
    helper = app / "native" / "momo-audio.exe"
    media_helper = app / "native" / "momo-media.exe"
    for path in (main, helper, media_helper, app / "LICENSE", app / "THIRD_PARTY_NOTICES.md",
                 app / "README-Windows.txt", app / "BUILD-INFO.json"):
        if not path.is_file():
            raise ValueError(f"missing package file: {path}")
    verify_pe(main)
    verify_pe(helper)
    verify_pe(media_helper)
    if not (app / "_internal" / "momo_player" / "static").is_dir():
        raise ValueError("frozen Web assets are missing")
    assert_demo_driver(app)
    info = json.loads((app / "BUILD-INFO.json").read_text("utf-8-sig"))
    validate_provenance(info)
    if info.get("version") != version or info.get("variant") != variant:
        raise ValueError("build metadata version/variant mismatch")
    if info.get("media_backend") != "Media Foundation" or info.get("bundled_ffmpeg") is not False:
        raise ValueError("Windows package must use Media Foundation and omit FFmpeg")
    if any(key.startswith("ffmpeg_") for key in info):
        raise ValueError("obsolete bundled FFmpeg provenance metadata is forbidden")
    if "htdemucs_sha256" in info:
        raise ValueError("obsolete bundled model provenance metadata is forbidden")
    if info.get("torch") != TORCH_VERSION or info.get("torchaudio") != TORCH_VERSION:
        raise ValueError("full package Torch version mismatch")
    if info.get("demucs") != DEMUCS_VERSION or info.get("numpy") != NUMPY_VERSION:
        raise ValueError("full package Demucs/NumPy metadata mismatch")
    if not list((app / "_internal" / "torch" / "lib").glob("*.dll")):
        raise ValueError("full package is missing torch/lib DLLs")
    third_party_licenses = app / "_internal" / "licenses" / "third-party"
    if not third_party_licenses.is_dir() or not list(third_party_licenses.glob("**/*")):
        raise ValueError("full package is missing Python third-party licenses")
    return info


def validate_release_sidecars(archive: Path, checksums: Path, versions: Path,
                              version: str, variant: str, commit: str | None = None) -> None:
    """Verify generated release summaries bind to this exact archive."""
    if not checksums.is_file():
        raise ValueError(f"missing checksum file: {checksums}")
    if not versions.is_file():
        raise ValueError(f"missing version summary: {versions}")
    hasher = hashlib.sha256()
    with archive.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    digest = hasher.hexdigest()
    checksum_fields = checksums.read_text("ascii").strip().split()
    if checksum_fields != [digest, archive.name]:
        raise ValueError("checksum file does not match the release archive")
    summary = versions.read_text("utf-8-sig").splitlines()
    expected = {
        f"version: {version}",
        f"variant: {variant}",
        f"archive: {digest}  {archive.name}",
    }
    if commit is not None:
        expected.add(f"commit: {commit}")
    if not expected.issubset(set(summary)):
        raise ValueError("VERSIONS.txt does not bind the current version/variant/archive")


def main() -> int:
    variant = os.environ.get("MOMO_VARIANT", "full")
    if variant != "full":
        raise SystemExit(f"Windows release checker supports only MOMO_VARIANT=full (got {variant})")
    version = project_version()
    tree = DIST / variant
    archive = DIST / f"momo_uta-{version}-win-x64-{variant}.zip"
    info = validate_tree(tree, variant)
    if not archive.is_file():
        raise SystemExit(f"missing archive: {archive}")
    try:
        validate_release_sidecars(
            archive,
            DIST / f"momo_uta-{version}-checksums.txt",
            DIST / "VERSIONS.txt",
            version,
            variant,
            info["build_commit"],
        )
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    with zipfile.ZipFile(archive) as package:
        broken = package.testzip()
        if broken:
            raise SystemExit(f"corrupt zip member: {broken}")
        names = set(package.namelist())
        assert_no_ffmpeg_payload(names)
        assert_no_model_payload(names)
        prefix = f"momo-uta-{variant}/"
        required_members = [f"{prefix}momo-uta-{variant}.exe",
                            f"{prefix}native/momo-audio.exe", f"{prefix}native/momo-media.exe",
                            f"{prefix}LICENSE", f"{prefix}THIRD_PARTY_NOTICES.md",
                            f"{prefix}README-Windows.txt", f"{prefix}BUILD-INFO.json",
                            f"{prefix}_internal/momo_uta_app/demo_driver.js"]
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
