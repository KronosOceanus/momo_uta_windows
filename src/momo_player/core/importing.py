#!/usr/bin/env python3
"""导入：扫描目录，把音频和 .lrc 配对，直接写权威 nhlrc。

不复制文件，不联网——只把本地已有的 LRC 变成这个软件的歌词来源。
"""
from __future__ import annotations

import os
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from momo_yomi.config import LB

from . import fingerprint as FP
from . import lrc_files as LRC
from .lyrics import normalize

AUDIO_EXT = set(LB["extensions"])
LYRIC_EXT = {".lrc", ".nhlrc"}
MAX_IMPORT_PATHS = int(LB.get("max_import_paths", 5000) or 5000)
MAX_SCAN_FILES = int(LB.get("max_scan_files", 5000) or 5000)


JUNK = re.compile(r"[\s._\-]*[\(（\[【]\s*(?:\d+|mqms\d*|tv\s*size|short\s*ver\.?|"
                   r"ショートサイズ)\s*[\)）\]】]$", re.I)


def _stem_key(s: str) -> str:
    """用来配对的主干：去扩展名式的后缀、去编号、去符号、小写。"""
    s = JUNK.sub("", s)
    s = re.sub(r"^[\s\d._\-]+", "", s)
    return normalize.normalize_name(s)


def _norm_path_key(value: str) -> str:
    return os.path.normcase(value) if os.name == "nt" else value


def _file_identity(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
        return (stat.st_dev, stat.st_ino) if stat.st_ino else None
    except OSError:
        return None


def _unique_paths(items, conflicts: list[tuple[Path, Path]] | None = None):
    unique: dict[str, Path] = {}
    conflicted: set[str] = set()
    for path in items:
        key = _canonical(path)
        if key in conflicted:
            continue
        previous = unique.get(key)
        if previous is None:
            unique[key] = path
        elif (conflicts is not None and str(previous) != str(path)
              and _file_identity(previous) != _file_identity(path)):
            conflicts.append((previous, path))
            del unique[key]
            conflicted.add(key)
    return list(unique.values())


def _canonical(p: str | Path) -> str:
    try:
        return _norm_path_key(str(Path(p).resolve(strict=False)))
    except OSError:
        return _norm_path_key(str(Path(p).absolute()))


def _lyric_base(p: Path) -> str:
    return p.name[:-len(p.suffix)]


def _lyric_node(p: Path) -> tuple[str, str]:
    return (_canonical(p.parent), _exact_key(_lyric_base(p)))


def _exact_key(s: str) -> str:
    return unicodedata.normalize("NFKC", str(s)).strip().casefold()


def _audio_key(p: Path) -> str:
    return _canonical(p)


def _path_mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _needs_pending(audio: str | Path) -> bool:
    """本地权威文档没有可用歌词时才需要待匹配；缓存不替代导入文档。"""
    try:
        if not LRC.exists(str(audio)):
            return True
        doc = LRC.load_rows(str(audio), network=False)
    except Exception:
        # 无法确认目标有可用歌词时，保守地保留待匹配状态。
        return True
    if doc.get("disabled"):
        return False
    if not doc.get("exists"):
        return True
    return not any(row.get("kind") == "lyric" and (row.get("text") or "").strip()
                   for row in doc.get("rows") or [])


def _lyric_rank(p: Path, explicit: set[str]) -> int:
    key = _canonical(p)
    if key in explicit:
        return 0 if p.suffix.lower() == ".nhlrc" else 1
    return 2 if p.suffix.lower() == ".nhlrc" else 3


def _candidate_components(audios: dict[str, Path], lyrics: dict[tuple[str, str], list[Path]],
                          remaining_audio: set[str], remaining_lyrics: set[tuple[str, str]],
                          *, same_dir: bool, key_fn,
                          allowed_lyrics: dict[str, set[tuple[str, str]]] | None = None):
    """Build connected components for one matching-priority layer."""
    audio_index = defaultdict(set)
    for aid in remaining_audio:
        audio = audios[aid]
        key = key_fn(audio.stem)
        if key:
            audio_index[( _canonical(audio.parent) if same_dir else "", key)].add(aid)
    adj_a, adj_l = defaultdict(set), defaultdict(set)
    for node in remaining_lyrics:
        parent, _base = node
        for path in lyrics[node]:
            key = key_fn(_lyric_base(path))
            if not key:
                continue
            bucket = (parent if same_dir else "", key)
            for aid in audio_index.get(bucket, ()):
                if allowed_lyrics is not None and node not in allowed_lyrics.get(aid, set()):
                    continue
                adj_a[aid].add(node)
                adj_l[node].add(aid)
    components = []
    seen_a, seen_l = set(), set()
    for start in sorted(adj_a):
        if start in seen_a:
            continue
        todo_a, todo_l = [start], []
        comp_a, comp_l = set(), set()
        while todo_a or todo_l:
            while todo_a:
                aid = todo_a.pop()
                if aid in comp_a:
                    continue
                comp_a.add(aid); seen_a.add(aid)
                todo_l.extend(adj_a[aid] - comp_l)
            while todo_l:
                node = todo_l.pop()
                if node in comp_l:
                    continue
                comp_l.add(node); seen_l.add(node)
                todo_a.extend(adj_l[node] - comp_a)
        components.append((comp_a, comp_l))
    return components


def _too_many(audios, lrcs, msg: str) -> dict:
    return {"ok": False, "error": msg, "added": [], "pending": [],
            "overwritten": 0, "unpaired": 0, "ambiguous": 0,
            "rejected_lrc": 0, "failed": [], "failed_count": 0,
            "audio_found": len(audios), "lrc_found": len(lrcs)}


def audio_versions(paths: list[str]) -> dict[str, str]:
    """导入前取当前歌词版本；只处理仍存在的音频，不联网。"""
    out: dict[str, str] = {}
    seen = set()
    for raw in paths:
        p = Path(str(raw)).expanduser()
        if p.is_dir():
            for f in p.rglob("*"):
                if f.suffix.lower() not in AUDIO_EXT or f in seen:
                    continue
                seen.add(f)
                v = LRC.current_version(str(f))
                if v:
                    out[str(f)] = v
        elif p.is_file() and p.suffix.lower() in AUDIO_EXT:
            v = LRC.current_version(str(p))
            if v:
                out[str(p)] = v
    return out


def import_paths(paths: list[str], pool_audio: list[str] | None = None,
                 with_lrc: bool = False, versions: dict[str, str] | None = None) -> dict:
    """导入音频及可选的本地 LRC/NHLRC，采用统一配对计划和版本保护。"""
    if len(paths) > MAX_IMPORT_PATHS:
        return _too_many([], [], f"一次最多导入 {MAX_IMPORT_PATHS} 个路径")

    dirs, files = [], []
    for raw in paths:
        p = Path(str(raw)).expanduser()
        if p.is_dir():
            dirs.append(p)
        elif p.is_file():
            files.append(p)

    explicit_paths = {_canonical(p) for p in files}
    incoming_audio = [p for p in files if p.suffix.lower() in AUDIO_EXT]
    rejected = [p for p in files if not with_lrc and p.suffix.lower() in LYRIC_EXT]
    lrcs = [p for p in files if with_lrc and p.suffix.lower() in LYRIC_EXT]
    scanned = 0
    for directory in dirs:
        for p in sorted(directory.rglob("*")):
            scanned += 1
            if scanned > MAX_SCAN_FILES:
                return _too_many(incoming_audio, lrcs,
                                 f"扫描文件超过 {MAX_SCAN_FILES} 个")
            if p.suffix.lower() in AUDIO_EXT:
                incoming_audio.append(p)
            elif with_lrc and p.suffix.lower() in LYRIC_EXT:
                lrcs.append(p)

    path_conflicts: list[tuple[Path, Path]] = []
    incoming_audio = _unique_paths(incoming_audio, path_conflicts)
    if with_lrc:
        seen_dirs = set()
        for audio in incoming_audio:
            d = audio.parent
            dkey = _canonical(d)
            if dkey in seen_dirs:
                continue
            seen_dirs.add(dkey)
            for p in d.glob("*"):
                scanned += 1
                if scanned > MAX_SCAN_FILES:
                    return _too_many(incoming_audio, lrcs,
                                     f"扫描文件超过 {MAX_SCAN_FILES} 个")
                if p.suffix.lower() in LYRIC_EXT:
                    lrcs.append(p)
    lrcs = _unique_paths(lrcs, path_conflicts) if with_lrc else []
    rejected = _unique_paths(rejected)
    if len(incoming_audio) + len(lrcs) > MAX_SCAN_FILES:
        return _too_many(incoming_audio, lrcs, f"扫描文件超过 {MAX_SCAN_FILES} 个")

    explicit_lrc = {_canonical(p) for p in lrcs if _canonical(p) in explicit_paths}
    incoming_ids = {_audio_key(p) for p in incoming_audio}
    incoming = {_audio_key(p): p for p in incoming_audio}
    has_lyric = {aid: LRC.exists(str(p)) for aid, p in incoming.items()}
    explicit_audio = {_canonical(p) for p in files if p.suffix.lower() in AUDIO_EXT}

    pool = {}
    for raw in pool_audio or []:
        p = Path(str(raw)).expanduser()
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXT:
            continue
        aid = _audio_key(p)
        if aid in incoming_ids or aid in pool:
            continue
        pool[aid] = p

    lyric_nodes: dict[tuple[str, str], list[Path]] = defaultdict(list)
    for lyric in lrcs:
        lyric_nodes[_lyric_node(lyric)].append(lyric)
    all_lyric_nodes = set(lyric_nodes)
    explicit_nodes = {node for node, candidates in lyric_nodes.items()
                      if any(_canonical(path) in explicit_lrc for path in candidates)}

    # Existing authority can only connect to an explicitly selected LRC; this
    # restriction is per-edge, not a global permission caused by some other LRC.
    candidate_audios = {}
    eligible_audio = set()
    allowed_lyrics = {}
    for aid, audio in incoming.items():
        if not has_lyric[aid]:
            allowed = all_lyric_nodes
        elif _canonical(audio) in explicit_audio:
            allowed = explicit_nodes
        else:
            allowed = set()
        if allowed:
            candidate_audios[aid] = audio
            eligible_audio.add(aid)
            allowed_lyrics[aid] = allowed
    for aid, audio in pool.items():
        if not LRC.exists(str(audio)):
            allowed = all_lyric_nodes
        else:
            allowed = explicit_nodes
        if allowed:
            candidate_audios[aid] = audio
            eligible_audio.add(aid)
            allowed_lyrics[aid] = allowed

    remaining_audio = set(eligible_audio)
    remaining_lyrics = set(lyric_nodes)
    pairs: dict[str, tuple[str, str]] = {}
    ambiguous_components = []
    for same_dir, key_fn in ((True, _exact_key), (True, _stem_key),
                             (False, _exact_key), (False, _stem_key)):
        components = _candidate_components(candidate_audios, lyric_nodes,
                                           remaining_audio, remaining_lyrics,
                                           same_dir=same_dir, key_fn=key_fn,
                                           allowed_lyrics=allowed_lyrics)
        for comp_audio, comp_lyrics in components:
            remaining_audio.difference_update(comp_audio)
            remaining_lyrics.difference_update(comp_lyrics)
            if len(comp_audio) == 1 and len(comp_lyrics) == 1:
                aid = next(iter(comp_audio))
                pairs[aid] = next(iter(comp_lyrics))
            else:
                ambiguous_components.append((comp_audio, comp_lyrics))

    added, pending = [], []
    failed = [{"audio": str(first), "lrc": str(second),
               "error": f"路径大小写冲突，已跳过：{first} ↔ {second}"}
              for first, second in path_conflicts]
    overwritten = ambiguous = 0
    consumed_lyrics: set[str] = set()
    pair_content = {}
    # 写入使用校验时的源歌词快照；即使源文件随后变化，也不重读未校验的正文。
    cache: dict[str, dict] = {}

    def read_candidate(path: Path) -> dict:
        key = _canonical(path)
        if key not in cache:
            try:
                raw = path.read_text(encoding="utf-8-sig", errors="ignore")
                no_lyric = LRC.is_no_lyric_document(raw)
                valid, why = LRC.valid_import(raw)
                cache[key] = {"text": raw, "valid": bool(valid or no_lyric),
                              "no_lyric_document": no_lyric,
                              "error": "" if valid or no_lyric else why}
            except Exception as exc:
                cache[key] = {"text": "", "valid": False,
                              "no_lyric_document": False, "error": str(exc)}
        return cache[key]

    def choose_lyric(node: tuple[str, str]):
        cands = sorted(lyric_nodes[node],
                       key=lambda p: (_lyric_rank(p, explicit_lrc),
                                      -_path_mtime(p), _canonical(p)))
        top_rank = _lyric_rank(cands[0], explicit_lrc)
        explicit_choice = top_rank <= 1
        for path in cands:
            rank = _lyric_rank(path, explicit_lrc)
            if explicit_choice and rank != top_rank:
                break
            result = read_candidate(path)
            if result["no_lyric_document"]:
                return path, result, "no_lyric"
            if result["valid"]:
                return path, result, "valid"
            if explicit_choice:
                return path, result, "invalid_explicit"
        return (cands[0] if cands else None,
                read_candidate(cands[0]) if cands else None, "invalid_auto")

    for comp_audio, comp_lyrics in ambiguous_components:
        lyric_paths = sorted((p for node in comp_lyrics for p in lyric_nodes[node]),
                             key=_canonical)
        consumed_lyrics.update(_canonical(p) for p in lyric_paths)
        for aid in sorted(comp_audio):
            audio = candidate_audios[aid]
            ambiguous += 1
            if aid in incoming:
                if str(audio) not in added:
                    added.append(str(audio))
                if _needs_pending(audio) and str(audio) not in pending:
                    pending.append(str(audio))
            # One failure record per ambiguous audio keeps the existing DTO shape.
            lrc_value = str(lyric_paths[0]) if lyric_paths else ""
            failed.append({"audio": str(audio), "lrc": lrc_value,
                           "error": ("多个歌词/音频候选，未自动配对"
                                     if len(comp_audio) > 1 and len(comp_lyrics) > 1
                                     else "多个歌词候选，未自动配对"
                                     if len(comp_lyrics) > 1
                                     else "多个音频候选，未自动配对")})

    for aid, node in pairs.items():
        selected, content, state = choose_lyric(node)
        consumed_lyrics.update(_canonical(p) for p in lyric_nodes[node])
        if selected is None:
            continue
        pair_content[aid] = (selected, content, state)

    # Normalize incoming optimistic versions once; absent targets use server baseline.
    supplied_versions = {}
    if isinstance(versions, dict):
        supplied_versions = {_canonical(key): value for key, value in versions.items()}

    for aid, audio in incoming.items():
        pair = pair_content.get(aid)
        if pair is None:
            if str(audio) not in added:
                added.append(str(audio))
            # Existing local lyrics remain usable; otherwise the audio awaits matching.
            if _needs_pending(audio) and str(audio) not in pending:
                pending.append(str(audio))
            continue
        lrc, content, state = pair
        if state == "no_lyric":
            if str(audio) not in added:
                added.append(str(audio))
            continue
        if state in ("invalid_explicit", "invalid_auto"):
            if str(audio) not in added:
                added.append(str(audio))
            if _needs_pending(audio) and str(audio) not in pending:
                pending.append(str(audio))
            if state == "invalid_explicit":
                failed.append({"audio": str(audio), "lrc": str(lrc),
                               "error": content.get("error") or "显式选择的歌词无效"})
            continue
        artist, title = normalize.split_name(audio.stem)
        had = has_lyric[aid]
        try:
            baseline = LRC.current_version(str(audio))
            baseline_token = baseline if baseline is not None else LRC.VERSION_NONE
            key = _canonical(audio)
            if key in supplied_versions:
                front = supplied_versions[key]
                front_token = LRC.VERSION_NONE if front in (None, "") else str(front)
                if front_token != baseline_token:
                    raise RuntimeError("歌词已更新，请重新加载")
            imported = LRC.import_text(str(audio), content["text"], uid=FP.fingerprint(audio),
                                       title=title, artist=artist,
                                       expected_version=baseline_token)
        except Exception as exc:
            imported = {"ok": False, "error": str(exc)}
        if imported.get("ok"):
            if had:
                overwritten += 1
            if str(audio) not in added:
                added.append(str(audio))
        else:
            if str(audio) not in added:
                added.append(str(audio))
            if _needs_pending(audio) and str(audio) not in pending:
                pending.append(str(audio))
            failed.append({"audio": str(audio), "lrc": str(lrc),
                           "error": imported.get("error") or "歌词导入失败"})

    for aid, node in pairs.items():
        if aid in incoming:
            continue
        audio = candidate_audios[aid]
        selected, content, state = pair_content.get(aid, (None, None, "invalid_auto"))
        if selected is None:
            continue
        if state == "no_lyric":
            consumed_lyrics.update(_canonical(p) for p in lyric_nodes[node])
            continue
        if state in ("invalid_explicit", "invalid_auto"):
            consumed_lyrics.update(_canonical(p) for p in lyric_nodes[node])
            if state == "invalid_explicit":
                failed.append({"audio": str(audio), "lrc": str(selected),
                               "error": content.get("error") or "显式选择的歌词无效"})
            continue
        artist, title = normalize.split_name(audio.stem)
        had = LRC.exists(str(audio))
        try:
            baseline = LRC.current_version(str(audio))
            baseline_token = baseline if baseline is not None else LRC.VERSION_NONE
            key = _canonical(audio)
            if key in supplied_versions:
                front = supplied_versions[key]
                front_token = LRC.VERSION_NONE if front in (None, "") else str(front)
                if front_token != baseline_token:
                    raise RuntimeError("歌词已更新，请重新加载")
            imported = LRC.import_text(str(audio), content["text"], uid=FP.fingerprint(audio),
                                       title=title, artist=artist,
                                       expected_version=baseline_token)
        except Exception as exc:
            imported = {"ok": False, "error": str(exc)}
        consumed_lyrics.update(_canonical(p) for p in lyric_nodes[node])
        if imported.get("ok"):
            if had:
                overwritten += 1
            else:
                added.append(str(audio))
        else:
            failed.append({"audio": str(audio), "lrc": str(selected),
                           "error": imported.get("error") or "歌词导入失败"})

    unpaired = sum(1 for lyric in lrcs if _canonical(lyric) not in consumed_lyrics)
    return {"added": added, "pending": pending, "overwritten": overwritten,
            "unpaired": unpaired, "ambiguous": ambiguous,
            "rejected_lrc": len(rejected), "failed": failed,
            "failed_count": len(failed), "audio_found": len(incoming_audio),
            "lrc_found": len(lrcs)}
