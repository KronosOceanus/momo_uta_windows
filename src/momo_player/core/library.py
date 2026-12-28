#!/usr/bin/env python3
"""歌曲库：扫目录、读缓存、人工标签。只有文件和缓存，没有 HTTP。"""
from __future__ import annotations

import hashlib
import os
import threading
import json
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from momo_yomi.config import LB, LY as LY_CFG
from momo_yomi.paths import CURATED

from . import diag
from . import fingerprint as FP
from . import fsio as FS
from . import jobs as JOBS
from . import library_index as LI
from . import lrc_files as LRC
from . import playlists as PL
from . import safe_paths as PATHS
from .lyrics import automatic, document, normalize

MUSIC = Path.home() / "Music" / "网易云音乐"
IMPORTS = CURATED / "imports.json"     # 导入的音频路径（不在 music_dirs 里也能列）
_IS_WINDOWS = os.name == "nt"


def _path_key(path: str | Path) -> str:
    value = str(path)
    return os.path.normcase(value) if _IS_WINDOWS else value


def _distinct_path_files(first: str, second: str) -> bool:
    if first == second:
        return False
    try:
        left, right = Path(first).stat(), Path(second).stat()
        if left.st_ino and right.st_ino:
            return (left.st_dev, left.st_ino) != (right.st_dev, right.st_ino)
    except OSError:
        pass
    return True


@dataclass
class LibraryState:
    cache: dict = field(default_factory=dict)
    by_uid: dict = field(default_factory=dict)
    last_missing: list[str] = field(default_factory=list)
    lock: threading.RLock = field(default_factory=threading.RLock)
    scan_lock: threading.Lock = field(default_factory=threading.Lock)
    scan_changes: dict[str, tuple[dict | None, bool]] | None = None
    scan_match_status: dict[str, str] = field(default_factory=dict)


_STATE = LibraryState()
# Transitional aliases remain identity-stable; production code below uses _STATE.
CACHE = _STATE.cache
BY_UID = _STATE.by_uid
LAST_MISSING = _STATE.last_missing
_UNSET = object()


def _sync_legacy_state() -> None:
    """Import legacy module-level fixture replacements into the stable owner."""
    legacy_cache = globals().get("CACHE")
    legacy_by_uid = globals().get("BY_UID")
    legacy_missing = globals().get("LAST_MISSING")
    if legacy_cache is not _STATE.cache and isinstance(legacy_cache, dict):
        _STATE.cache.clear(); _STATE.cache.update(legacy_cache)
        globals()["CACHE"] = _STATE.cache
    if legacy_by_uid is not _STATE.by_uid and isinstance(legacy_by_uid, dict):
        _STATE.by_uid.clear(); _STATE.by_uid.update(legacy_by_uid)
        globals()["BY_UID"] = _STATE.by_uid
    if legacy_missing is not _STATE.last_missing and isinstance(legacy_missing, list):
        _STATE.last_missing[:] = legacy_missing
        globals()["LAST_MISSING"] = _STATE.last_missing


def reset_library_state(*, cache=_UNSET, by_uid=_UNSET, last_missing=_UNSET) -> None:
    """Reset/seed library state for tests without replacing owner containers."""
    if by_uid is not _UNSET and cache is _UNSET:
        raise ValueError("by_uid requires cache")
    if cache is _UNSET:
        new_cache = dict(_STATE.cache)
        cache_supplied = False
    else:
        if not isinstance(cache, dict):
            raise ValueError("cache must be a dict")
        new_cache = dict(cache)
        cache_supplied = True
    if by_uid is _UNSET:
        new_by_uid = {}
        for entry in new_cache.values():
            if isinstance(entry, dict) and entry.get("uid") is not None:
                new_by_uid[str(entry["uid"])] = entry
    else:
        if not isinstance(by_uid, dict):
            raise ValueError("by_uid must be a dict")
        expected_uids = {str(entry.get("uid")) for entry in new_cache.values()
                        if isinstance(entry, dict) and entry.get("uid") is not None}
        if set(map(str, by_uid)) != expected_uids:
            raise ValueError("by_uid is incomplete")
        if any(not any(entry is candidate for candidate in new_cache.values())
               or str(entry.get("uid")) != str(uid)
               for uid, entry in by_uid.items()):
            raise ValueError("by_uid does not match cache seed")
        new_by_uid = dict(by_uid)
    if last_missing is _UNSET:
        new_missing = [] if cache_supplied else list(_STATE.last_missing)
    else:
        if not isinstance(last_missing, list):
            raise ValueError("last_missing must be a list")
        new_missing = [str(uid) for uid in last_missing]
    with _STATE.lock:
        _STATE.cache.clear(); _STATE.cache.update(new_cache)
        _STATE.by_uid.clear(); _STATE.by_uid.update(new_by_uid)
        _STATE.last_missing[:] = new_missing
        _STATE.scan_changes = None
        _STATE.scan_match_status.clear()


def missing_snapshot() -> list[str]:
    _sync_legacy_state()
    with _STATE.lock:
        return list(_STATE.last_missing)


def music_dirs() -> list[Path]:
    from momo_yomi.config import PL
    dirs = PL.get("music_dirs") or [str(MUSIC)]
    return [Path(str(d)).expanduser() for d in dirs]


def roots_available() -> bool:
    """音乐根目录存在且可读时，才允许把缺失路径当成永久删除。"""
    roots = music_dirs()
    if not roots:
        return False
    try:
        return all(p.is_dir() and os.access(p, os.R_OK) for p in roots)
    except OSError:
        return False


def load_imports() -> list[dict]:
    """读导入历史；坏行丢弃，不因为一行坏数据丢掉全部。"""
    try:
        raw = json.loads(IMPORTS.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: dict[str, str] = {}
    for row in raw:
        if not isinstance(row, dict):
            continue
        audio = row.get("audio")
        if not isinstance(audio, str) or not audio:
            continue
        key = _path_key(audio)
        if key in seen:
            previous = seen[key]
            if _IS_WINDOWS and _distinct_path_files(previous, audio):
                diag.log("library", f"Windows import path case conflict: {previous} <> {audio}")
            continue
        seen[key] = audio
        out.append({
            "audio": audio,
            "title": row.get("title") if isinstance(row.get("title"), str) else "",
            "artist": row.get("artist") if isinstance(row.get("artist"), str) else "",
        })
    return out


def save_import(audio: str, title: str, artist: str) -> None:
    lock = IMPORTS.with_suffix(".lock")
    with FS.locked(lock):
        rows = load_imports()
        for row in rows:
            existing = row.get("audio") or ""
            if _path_key(existing) == _path_key(audio):
                if _IS_WINDOWS and _distinct_path_files(existing, audio):
                    diag.log("library", f"Windows import path case conflict: {existing} <> {audio}")
                return
        rows.append({"audio": audio, "title": title, "artist": artist})
        FS.atomic_write_json(IMPORTS, rows, indent=1)


@contextmanager
def _scan_journal(checkpoint):
    changes: dict[str, tuple[dict | None, bool]] = {}
    if checkpoint is None:
        _STATE.scan_lock.acquire()
    else:
        while not _STATE.scan_lock.acquire(timeout=0.1):
            checkpoint()
    try:
        with _STATE.lock:
            _STATE.scan_changes = changes
            _STATE.scan_match_status.clear()
        try:
            yield changes
        finally:
            with _STATE.lock:
                _STATE.scan_changes = None
                _STATE.scan_match_status.clear()
    finally:
        _STATE.scan_lock.release()


def _note_scan_change(path: str, entry: dict | None, *, replace: bool = True) -> None:
    # 调用者持有 _STATE.lock。None 表示已删除，不能被旧扫描结果恢复。
    if _STATE.scan_changes is not None:
        if replace:
            _STATE.scan_changes[path] = (entry, True)
        else:
            _STATE.scan_changes.setdefault(path, (entry, False))


def _publish(entries: list[dict]) -> None:
    _sync_legacy_state()
    """一次性发布新曲库：不先清空 _STATE.cache，uid 索引同步更新。"""
    new = {str(i): e for i, e in enumerate(entries)}
    by_uid = {str(e["uid"]): e for e in entries if e.get("uid")}
    with _STATE.lock:
        old = set(_STATE.cache)
        _STATE.cache.update(new)
        for k in old - set(new):
            _STATE.cache.pop(k, None)
        _STATE.by_uid.clear()
        _STATE.by_uid.update(by_uid)


def resolve(uid) -> dict | None:
    _sync_legacy_state()
    """按 uid 返回条目快照，不暴露曲库持有的可变对象。"""
    if uid is None:
        return None
    with _STATE.lock:
        entry = _STATE.by_uid.get(str(uid))
        return dict(entry) if entry is not None else None


def set_match_status(uid: str, status: str) -> None:
    _sync_legacy_state()
    """在曲库锁下更新当前条目的匹配状态，包括同 uid 的副本。"""
    uid = str(uid)
    with _STATE.lock:
        entry = _STATE.by_uid.get(uid)
        if entry is None:
            return
        if _STATE.scan_changes is not None:
            _STATE.scan_match_status[uid] = status
        entry["match_status"] = status
        for item in _STATE.cache.values():
            if item is not entry and str(item.get("uid")) == uid:
                item["match_status"] = status


def idx_for(uid) -> str | None:
    """uid → 当前列表 idx，仅用于展示。"""
    if uid is None:
        return None
    uid = str(uid)
    with _STATE.lock:
        target = _STATE.by_uid.get(uid)
        if target is not None:
            for k, v in _STATE.cache.items():
                if v is target:
                    return k
        for k, v in _STATE.cache.items():
            if str(v.get("uid")) == uid:
                return k
    return None


def snapshot() -> list[tuple[str, dict]]:
    _sync_legacy_state()
    with _STATE.lock:
        return [(idx, dict(entry)) for idx, entry in _STATE.cache.items()]


def _resolve_uid(uid: str) -> tuple[Path, str] | None:
    """按已有索引/imports 找 uid；找不到返回 None，绝不扫全库。"""
    paths = []
    for p in (FP.paths_for_uids([uid]).get(uid) or []) + (LI.paths_by_uid().get(uid) or []):
        paths.append(Path(p))
    for row in load_imports():
        if row.get("audio"):
            paths.append(Path(str(row["audio"])).expanduser())
    seen = set()
    for p in paths:
        if _path_key(p) in seen or not p.is_file():
            continue
        seen.add(_path_key(p))
        imported = {_path_key(Path(str(r.get("audio") or "")).expanduser())
                    for r in load_imports() if r.get("audio")}
        e = _entry(p, "导入" if _path_key(p) in imported else (p.parent.name or "曲库"))
        if e and str(e["uid"]) == str(uid):
            return p, e.get("group", "")
    return None


def refresh(uid: str | None = None, *, force_fp: bool = False,
            flush: bool = True) -> int:
    _sync_legacy_state()
    """重建 _STATE.cache。uid 不在 _STATE.cache 时只尝试已有索引，不扫全库。

    保存歌词时用 flush=False：只更新内存，退出/扫描时统一落盘。
    """
    if uid is None:
        return _rescan()
    with _STATE.lock:
        lost: set[str] = set()
        stored = LRC.store_index({str(uid)})
        for k, v in list(_STATE.cache.items()):
            if str(v.get("uid")) == str(uid):
                e = _entry(Path(v["file"]), v.get("group", ""), stored=stored,
                           force_fp=force_fp)
                old_uid = str(v.get("uid") or "")
                _note_scan_change(v["file"], e)
                if e:
                    new_uid = str(e["uid"])
                    _STATE.cache[k] = e
                    if old_uid:
                        _STATE.by_uid.pop(old_uid, None)
                        remaining = _live_copy(old_uid, exclude=v["file"])
                        if remaining:
                            _STATE.by_uid[old_uid] = remaining
                        elif old_uid != new_uid:
                            lost.add(old_uid)
                    _STATE.by_uid[new_uid] = e
                else:
                    # 文件已经不在：删掉内存条目，避免库列表显示幽灵歌。
                    _STATE.cache.pop(k, None)
                    if old_uid:
                        _STATE.by_uid.pop(old_uid, None)
                        remaining = _live_copy(old_uid, exclude=v["file"])
                        if remaining:
                            _STATE.by_uid[old_uid] = remaining
                        else:
                            lost.add(old_uid)
                    LI.prune_paths([v["file"]])
                    FP.prune_paths([v["file"]])
                if lost:
                    _STATE.last_missing[:] = sorted(set(_STATE.last_missing) | lost)
                if flush:
                    LI.flush()
                    FP.flush()
                return len(_STATE.cache)
        found = _resolve_uid(str(uid))
        if found:
            p, group = found
            e = _entry(p, group, stored=stored, force_fp=force_fp)
            _note_scan_change(str(p), e)
            if e:
                nums = [int(k) for k in _STATE.cache if str(k).isdigit()]
                _STATE.cache[str(max(nums) + 1 if nums else 0)] = e
                old_uid = str(uid)
                new_uid = str(e["uid"])
                _STATE.by_uid.pop(old_uid, None)
                remaining = _live_copy(old_uid, exclude=str(p))
                if remaining:
                    _STATE.by_uid[old_uid] = remaining
                elif old_uid != new_uid:
                    lost.add(old_uid)
                _STATE.by_uid[new_uid] = e
            else:
                lost.add(str(uid))
                LI.prune_paths([str(p)])
                FP.prune_paths([str(p)])
        if lost:
            _STATE.last_missing = sorted(set(_STATE.last_missing) | lost)
        if flush:
            LI.flush()
            FP.flush()
        return len(_STATE.cache)


def add_paths(paths, group: str = "导入") -> list[dict]:
    _sync_legacy_state()
    """只把指定文件加进 _STATE.cache，不动已有 idx，也不扫全库。"""
    out: list[dict] = []
    with _STATE.lock:
        seen = {v["file"]: v for v in _STATE.cache.values()}
        nums = [int(k) for k in _STATE.cache if str(k).isdigit()]
        nxt = max(nums) + 1 if nums else 0
        for raw in paths:
            p = Path(str(raw)).expanduser()
            if p.suffix.lower() not in tuple(LB["extensions"]) or not p.is_file():
                continue
            if str(p) in seen:
                # 路径可能刚登记进 imports，但已在 _STATE.cache；同样保护它不被裁剪。
                _note_scan_change(str(p), seen[str(p)], replace=False)
                continue
            e = _entry(p, group)
            if not e or e["file"] in seen:
                continue
            _STATE.cache[str(nxt)] = e
            _STATE.by_uid[str(e["uid"])] = e
            _note_scan_change(e["file"], e)
            nxt += 1
            seen[e["file"]] = e
            out.append(dict(e))
    LI.flush()
    FP.flush()
    return out


def _has_lyric(title: str, artist: str, uid=None, stored=None) -> bool:
    if uid is not None and stored is not None and str(uid) in stored:
        return bool(stored[str(uid)])
    hit = automatic.get_lrc(title, artist, use_cache=True, network=False) or {}
    if hit.get("miss"):
        return False
    lrc = hit.get("lrc") or ""
    return (document.content_lines(lrc) >= int(LY_CFG["min_content_lines"]) and document.has_timed(lrc))


def _live_copy(uid: str, exclude: str | None = None) -> dict | None:
    """找出仍然真实持有 uid 的副本；必须验证文件存在且指纹匹配。"""
    for x in list(_STATE.cache.values()):
        if str(x.get("uid")) != str(uid):
            continue
        f = str(x.get("file") or "")
        if not f or (exclude and f == exclude):
            continue
        p = Path(f)
        if not p.is_file():
            continue
        e = _entry(p, x.get("group", ""), force_fp=True)
        if e and str(e.get("uid")) == str(uid):
            return e
    return None


def _entry(p: Path, group: str, stored=None, force_fp: bool = False, *,
           pending_fingerprints: dict | None = None,
           pending_entries: dict | None = None) -> dict | None:
    if not p.is_file():
        return None
    stem = p.stem
    # 不再按"像不像日文歌"过滤：进了歌单就应该看得见。
    # 歌词匹配时再按候选标题和时长筛选。
    rec = LI.get(p)
    forced_uid = FP.fingerprint(p, force=True) if force_fp else None
    if forced_uid and rec and str(rec.get("uid")) != forced_uid:
        rec = None
    if rec:
        rec_artist, rec_title = normalize.split_name(rec.get("stem") or stem)
        return {"key": rec.get("key") or hashlib.md5(stem.encode()).hexdigest()[:12],
                "uid": rec["uid"], "file": str(p), "stem": rec.get("stem") or stem,
                "orig": rec.get("orig") or rec.get("title") or stem,
                "group": group or rec.get("group", ""),
                "title": rec.get("title") or stem,
                "artist": normalize.format_artist(rec.get("artist", "")),
                "source": rec.get("source", ""),
                "lang": rec.get("lang") or "unknown",
                "has_lyric": _has_lyric(rec_title, rec_artist,
                                        uid=rec["uid"], stored=stored),
                "suspect": bool(rec.get("suspect"))}
    artist, title = normalize.split_name(stem)
    uid = forced_uid or (FP.fingerprint(p) if pending_fingerprints is None else
                         FP.fingerprint(p, pending=pending_fingerprints))
    if stored is None:
        stored = LRC.store_index({uid})
    if not _has_lyric(title, artist, uid, stored):
        e = {"key": hashlib.md5(stem.encode()).hexdigest()[:12],
             "uid": uid,
             "file": str(p), "stem": stem, "orig": title, "group": group,
             "title": title, "artist": artist, "source": "", "lang": "unknown",
             "has_lyric": False, "suspect": False}
    else:
        hit = automatic.get_lrc(title, artist, use_cache=True, network=False) or {}
        e = {"key": hashlib.md5(stem.encode()).hexdigest()[:12],
             "uid": uid,
             "has_lyric": True,
             "file": str(p), "stem": stem, "orig": title, "group": group,
             "title": hit.get("name") or title,
             "artist": normalize.format_artist(hit.get("artist") or artist),
             "source": hit.get("source") or "",
             "lang": hit.get("lang") or "unknown",
             "suspect": (hit.get("lang") == "other" and bool(document.JP.search(stem)))}
    if pending_entries is not None:
        pending_entries.setdefault(e["file"], e)
    elif pending_fingerprints is None:
        LI.put(e)
    return e


def load_for_playlists() -> list[dict]:
    _sync_legacy_state()
    """启动只加载歌单引用的歌；索引失效时用 imports 补查。"""

    uids = list(dict.fromkeys(PL.all_uids()))
    wanted = set(uids)
    if not wanted:
        _STATE.last_missing[:] = []
        return []

    resolved = FP.paths_for_uids(uids)
    indexed = LI.paths_by_uid()
    stored = LRC.store_index(uids)
    chosen: dict[str, Path] = {}
    stale_paths: list[str] = []
    for uid in uids:
        paths = [Path(x) for x in (resolved.get(uid) or []) + (indexed.get(uid) or [])]
        for p in paths:
            if p.is_file():
                if uid not in chosen:
                    chosen[uid] = p
            else:
                stale_paths.append(str(p))

    if stale_paths and roots_available():
        LI.prune_paths(stale_paths)
        FP.prune_paths(stale_paths)
    elif stale_paths:
        LI.set_meta({**LI.meta(), "last_offline": True})

    import_paths = {_path_key(Path(str(r.get("audio") or "")).expanduser())
                    for r in load_imports() if r.get("audio")}

    def fill_from_imports(missing: set[str]) -> bool:
        """用 imports 里仍存在的路径补 missing；返回是否补了条目。"""
        if not missing:
            return False
        added = False
        for row in load_imports():
            if not missing:
                break
            p = Path(str(row.get("audio") or "")).expanduser()
            if not p.is_file():
                continue
            e = _entry(p, "导入", stored)
            if e and str(e["uid"]) in missing:
                chosen[str(e["uid"])] = p
                missing.discard(str(e["uid"]))
                added = True
        return added

    def collect() -> tuple[list[dict], set[str]]:
        out: list[dict] = []
        seen: set[str] = set()
        loaded: set[str] = set()
        for uid, p in sorted(chosen.items(), key=lambda x: str(x[1])):
            e = _entry(p, "导入" if _path_key(p) in import_paths else (p.parent.name or "曲库"), stored)
            # 索引路径可能已经被替换成另一段音频；不能把新 uid 当成旧歌。
            if not e or str(e.get("uid")) != str(uid):
                continue
            key = _path_key(e["file"])
            if key in seen:
                continue
            seen.add(key)
            loaded.add(str(uid))
            out.append(e)
        return out, loaded

    missing = wanted - set(chosen)
    fill_from_imports(missing)
    out, loaded_uids = collect()

    # 第一次补查时 chosen 里可能已有“存在但 uid 已变”的路径。
    # 校验后再补一次，避免直接掉到全量重建。
    missing = wanted - loaded_uids
    if missing and fill_from_imports(missing):
        out, loaded_uids = collect()
        missing = wanted - loaded_uids

    _STATE.last_missing[:] = sorted(str(u) for u in missing)
    diag.log("library", f"loaded {len(out)}/{len(uids)} missing={len(missing)}")
    LI.flush()
    FP.flush()
    return out


def should_auto_rebuild() -> bool:
    _sync_legacy_state()
    """有缺失才重建；离线后恢复、或缺失集合变化时重试。"""
    if not roots_available():
        return False
    with _STATE.lock:
        if not _STATE.last_missing:
            return False
        m = LI.meta()
        return bool(m.get("last_offline") or m.get("last_missing") != _STATE.last_missing)


def rebuild_library(*, checkpoint=None, begin_commit=None) -> dict:
    _sync_legacy_state()
    """全量扫描并裁剪索引；只由缺失触发的自动维护调用。"""
    return _rescan(rebuild=True, checkpoint=checkpoint, begin_commit=begin_commit)


def _rebuild_status(old_missing: set[str]) -> dict:
    """在发布扫描结果的同一个 _STATE.lock 区间内更新维护状态。"""
    _STATE.last_missing[:] = sorted(set(PL.all_uids()) - set(_STATE.by_uid))
    recovered = len(old_missing - set(_STATE.last_missing))
    meta = {"last_missing": _STATE.last_missing, "last_rebuild": time.time(),
            "last_recovered": recovered}
    result = {"ok": True, "library": len(_STATE.cache), "missing": len(_STATE.last_missing),
              "recovered": recovered}
    if not roots_available():
        meta["last_offline"] = result["offline"] = True
    LI.set_meta(meta)
    if not LI.flush() or not FP.flush():
        raise JOBS.JobError("cache_write_failed", "曲库索引写入失败")
    if not result.get("offline"):
        diag.log("library", f"rebuild loaded={len(_STATE.cache)} missing={len(_STATE.last_missing)} recovered={recovered}")
    return result


def flush_indexes() -> None:
    """把延迟的索引/指纹更新落盘；应用退出和全量扫描时调用。"""
    LI.flush()
    FP.flush()


def load_cache_for_playlists() -> int:
    _sync_legacy_state()
    lib = load_for_playlists()
    _publish(lib)
    return len(_STATE.cache)


def _rescan(*, rebuild=False, checkpoint=None, begin_commit=None):
    with _scan_journal(checkpoint) as changes:
        with _STATE.lock:
            old_missing = set(_STATE.last_missing)
        return _scan_and_commit(None, changes, checkpoint=checkpoint, begin_commit=begin_commit,
                                publish=True, old_missing=old_missing if rebuild else None)


def scan_library(folder: Path | None = None, *, checkpoint=None, begin_commit=None) -> list[dict]:
    _sync_legacy_state()
    with _scan_journal(checkpoint) as changes:
        return _scan_and_commit(folder, changes, checkpoint=checkpoint, begin_commit=begin_commit)


def _scan_and_commit(folder, changes, *, checkpoint, begin_commit, publish=False, old_missing=None):
    entries: dict[str, dict] = {}
    fingerprints: dict = {}
    pending_entries: dict = {}
    check = checkpoint if checkpoint is not None else lambda: None
    check()
    stored = LRC.store_index()

    def add(p: Path, group: str) -> None:
        check()
        if p.suffix.lower() not in tuple(LB["extensions"]) or str(p) in entries:
            return
        e = _entry(p, group, stored, pending_fingerprints=fingerprints,
                   pending_entries=pending_entries)
        if e:
            entries.setdefault(e["file"], e)

    for root in ([folder] if folder else music_dirs()):
        paths = []
        for p in PATHS.iter_tree(root):
            check()
            paths.append(p)
        for p in sorted(paths):
            add(p, root.name)

    for row in load_imports():                 # 导入过、但不在 music_dirs 里的歌
        check()
        p = Path(str(row.get("audio") or "")).expanduser()
        if p.is_file():
            add(p, "导入")

    prune = folder is None and roots_available()
    check()
    if begin_commit is not None:
        begin_commit()

    with _STATE.lock:
        # 用扫描期间的新条目/删除覆盖旧快照；不让旧指纹/索引反向覆盖这些更新。
        for path, (entry, replace) in changes.items():
            if not replace:
                # 去重的导入只补全快照，扫描已找到该路径时不覆盖扫描结果。
                if folder is None and entry is not None:
                    entries.setdefault(path, entry)
                continue
            fingerprints.pop(path, None)
            pending_entries.pop(path, None)
            if entry is None:
                entries.pop(path, None)
            elif folder is None or path in entries:
                entries[path] = entry
        FP.store_records(fingerprints)
        index_entries = entries if begin_commit is not None else pending_entries
        for path, entry in index_entries.items():
            if path not in changes or not changes[path][1]:
                LI.put(entry)
        if prune:
            LI.prune(entries)
            FP.prune(entries)
        if not LI.flush() or not FP.flush():
            raise JOBS.JobError("cache_write_failed", "曲库索引写入失败")
        out = list(entries.values())
        if not publish:
            return [dict(e) for e in out]
        for entry in out:
            status = _STATE.scan_match_status.get(str(entry.get("uid")))
            if status is not None:
                entry["match_status"] = status
        _publish(out)
        if old_missing is not None:
            return _rebuild_status(old_missing)
        return len(_STATE.cache)
