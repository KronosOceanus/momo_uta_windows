#!/usr/bin/env python3
"""LRC / nhlrc 文件层：路径、读写、备份、恢复、与歌词缓存同步。

标注文件统一放在 data/lyrics/<歌名> - <歌手>.<指纹>.nhlrc（不进音乐目录）。
身份只用音频指纹。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from momo_yomi.config import LY as LY_CFG
from momo_yomi.paths import LYRICS

from . import diag
from . import fsio as FS
from . import fingerprint as FP
from .lyrics import automatic, document, normalize
from .platform_win.paths import safe_filename
from .lyric_rows import parse_rows as parse_v2_rows, render_rows as render_v2_rows
from .lrc_doc import (NHLRC_MARK, GEN, _split_nhlrc,
                      new_token_ids, tokens_with_spans,
                      translations_from_lrc)

# 同一首歌的"读-改-写"串行化（HTTP 是多线程的）
LOCK = threading.RLock()
VERSION_NONE = "none"


def uid_of(audio: str | Path) -> str:
    """和 library 里一致的 uid：音频指纹（读不了文件时退回路径哈希）。"""
    return FP.fingerprint(audio)


BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
MAX_NAME_BYTES = int(LY_CFG.get("max_name_bytes", 120) or 120)


def _version(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def _atomic_write(path: Path, text: str) -> None:
    FS.atomic_write_text(path, text)


def _read_original(path: Path) -> tuple[str, bool]:
    if not path.is_file():
        return "", False
    text = path.read_text(encoding="utf-8-sig", errors="ignore")
    # 0 字节/纯空白文件视为不存在，否则版本是 sha1("")，会永久 409。
    return (text, True) if text.strip() else ("", False)


def _version_conflict(original: str, exists: bool,
                      expected_version: str | None) -> tuple[str, dict | None]:
    current = _version(original) if exists else VERSION_NONE
    if expected_version is not None and current != str(expected_version):
        return current, {"ok": False, "conflict": True,
                         "error": "歌词已更新，请重新加载", "version": current}
    return current, None


def _write_v2(path: Path, backup: Path, rows: list[dict],
              trans_lang: str) -> tuple[str, bool]:
    text = render_v2_rows(rows, trans_lang)
    backed = _backup_once(path, backup)
    _atomic_write(path, text)
    return text, backed


def _has_document_content(rows: list[dict]) -> bool:
    return any(row.get("kind") in ("lyric", "metadata")
               and (row.get("text") or "").strip() for row in rows)


def _row_ids(rows: list[dict]) -> list[dict]:
    """保存后回传行身份，供前端合并服务端生成的 lid/tid。"""
    return [{"i": i, "text": row.get("text") or "", "lid": row.get("lid"),
             "tokens": row.get("tokens") or []}
            for i, row in enumerate(rows) if row.get("kind") == "lyric"]


def lock_path() -> Path:
    return LYRICS / ".lock"


def _is_disabled_text(text: str) -> bool:
    _body, tail = _split_nhlrc(text)
    return bool(tail and tail.get("v") == 2 and tail.get("disabled"))


SNAPSHOT_KEEP = 5


def _snapshot(sp: Path) -> Path | None:
    """破坏性覆盖前保存带时间戳的快照；disabled 不是可恢复内容。"""
    if not sp.is_file():
        return None
    text = sp.read_text(encoding="utf-8-sig", errors="ignore")
    if _is_disabled_text(text):
        return None
    bak_dir = sp.parent / "bak"
    bak_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    out = bak_dir / f"{sp.name}.{stamp}.bak"
    shutil.copy2(sp, out)
    os.utime(out, None)                 # 状态显示快照创建时间，而不是源文件 mtime
    snapshots = sorted(bak_dir.glob(f"{sp.name}.*.bak"),
                       key=lambda p: p.name, reverse=True)
    for old in snapshots[SNAPSHOT_KEEP:]:
        try:
            old.unlink()
        except OSError:
            pass
    return out


def _backup_once(sp: Path, bak: Path) -> bool:
    if sp.is_file() and not bak.exists():
        text = sp.read_text(encoding="utf-8-sig", errors="ignore")
        if not text.strip() or _is_disabled_text(text):
            return False
        bak.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sp, bak)
        return True
    return False


def _disabled_text() -> str:
    return (NHLRC_MARK + " 2\n" +
            json.dumps({"v": 2, "gen": GEN, "disabled": True},
                       ensure_ascii=False, indent=1) + "\n")


def _safe_name(text: str) -> str:
    return re.sub(r"\s+", " ", BAD_CHARS.sub("_", text or "")).strip().strip(".")


def _truncate_bytes(text: str, limit: int) -> str:
    while text and len(text.encode("utf-8")) > limit:
        text = text[:-1]
    return text.rstrip(" .")


def _find(uid: str, suffix: str) -> Path | None:
    """按 uid 找已有文件（前缀可读，uid 在后）。"""
    for p in LYRICS.glob(f"*.{uid}{suffix}"):
        return p
    return None


def store_name(title: str, artist: str, uid: str) -> str:
    parts = [x.strip() for x in (title, artist) if x and x.strip()]
    base = _safe_name(" - ".join(parts)) or "untitled"
    base = _truncate_bytes(base, MAX_NAME_BYTES)
    if os.name == "nt":
        base = safe_filename(base)
    return f"{base}.{uid}.nhlrc"


def store_path(audio: str | Path, uid: str | None = None,
               title: str | None = None, artist: str | None = None) -> Path:
    u = uid or uid_of(audio)
    found = _find(u, ".nhlrc")
    if found:
        return found
    if title is None or artist is None:
        a_artist, a_title = normalize.split_name(Path(audio).stem)
        title = title if title is not None else a_title
        artist = artist if artist is not None else a_artist
    return LYRICS / store_name(title or "", artist or "", u)


def store_backup(audio: str | Path, uid: str | None = None,
                 title: str | None = None, artist: str | None = None) -> Path:
    u = uid or uid_of(audio)
    bak_dir = LYRICS / "bak"
    for p in bak_dir.glob(f"*.{u}.nhlrc.bak"):
        return p
    return bak_dir / (store_path(audio, u, title, artist).name + ".bak")


def exists(audio: str | Path, uid: str | None = None) -> bool:
    return store_path(audio, uid or uid_of(audio)).is_file()


def is_no_lyric_document(text: str) -> bool:
    """V2 文档合法但没有 lyric 行：明确无歌词，不是空文件。"""
    _body, tail = _split_nhlrc(text)
    if tail is None or tail.get("v") != 2:
        return False
    try:
        rows = parse_v2_rows(text)
    except ValueError:
        return False
    return not any(row.get("kind") == "lyric"
                   and (row.get("text") or "").strip() for row in rows)


def _has_lyric_text(full: str, body: str, tail: dict | None) -> bool:
    """V2 只数 lyric 行；plain/legacy 用旧正文扫描。"""
    if tail and tail.get("v") == 2:
        try:
            return any(row.get("kind") == "lyric"
                       and (row.get("text") or "").strip()
                       for row in parse_v2_rows(full))
        except ValueError:
            return False
    try:
        rows = parse_v2_rows(body)
    except ValueError:
        return False
    return any(row.get("kind") == "lyric" and (row.get("text") or "").strip()
               for row in rows)


def store_index(uids=None) -> dict[str, bool]:
    """nhlrc 是否有非空正文；只查给定 uid 时按 uid glob。"""
    out: dict[str, bool] = {}
    if uids is not None:
        wanted = {str(u) for u in uids}
        for u in wanted:
            for p in LYRICS.glob(f"*.{u}.nhlrc"):
                try:
                    full = p.read_text(encoding="utf-8-sig", errors="ignore")
                    body, tail = _split_nhlrc(full)
                    has_text = _has_lyric_text(full, body, tail)
                    if tail and tail.get("v") == 2 and tail.get("disabled"):
                        out[u] = False
                    elif tail is not None:
                        # 有 NHLRC 结构但没歌词行：这是权威的空文档，不读缓存。
                        out[u] = out.get(u, False) or has_text
                    elif has_text:
                        out[u] = True
                    # 纯空文件（没有 NHLRC 结构）不写 key，让缓存继续可用。
                except OSError:
                    out[u] = False
                if out.get(u):
                    break
        return out
    for p in LYRICS.glob("*.nhlrc"):
        u = p.name.rsplit(".", 2)[-2]
        try:
            full = p.read_text(encoding="utf-8-sig", errors="ignore")
            body, tail = _split_nhlrc(full)
            has_text = _has_lyric_text(full, body, tail)
            if tail and tail.get("v") == 2 and tail.get("disabled"):
                out[u] = False
            elif tail is not None:
                # 有 NHLRC 结构但没歌词行：这是权威的空文档，不读缓存。
                out[u] = out.get(u, False) or has_text
            elif has_text:
                out[u] = True
            # 纯空文件（没有 NHLRC 结构）不写 key，让缓存继续可用。
        except OSError:
            out.setdefault(u, False)
    return out


def _split_v2_tail(text: str) -> tuple[str, dict | None]:
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith(NHLRC_MARK):
            try:
                return "\n".join(lines[:i]), json.loads("\n".join(lines[i + 1:]) or "{}")
            except json.JSONDecodeError:
                return "\n".join(lines[:i]), None
    return text, None


def load_rows(audio: str | Path, uid: str | None = None,
              title: str | None = None, artist: str | None = None,
              network: bool = False) -> dict:
    """唯一读取入口：V2 / plain / cache / V1 都返回 rows。"""
    audio = Path(audio)
    u = uid or uid_of(audio)
    sp = store_path(audio, u, title, artist)
    full = sp.read_text(encoding="utf-8-sig", errors="ignore") if sp.is_file() else ""
    version = _version(full) if full.strip() else VERSION_NONE

    if full.strip():
        body, tail = _split_nhlrc(full)
        if tail and tail.get("v") == 2 and tail.get("disabled"):
            return {"ok": True, "rows": [], "exists": True,
                    "kind": "nhlrc", "source": "disabled", "disabled": True,
                    "version": version, "trans_lang": "zh"}
        if tail and tail.get("v") == 2:
            try:
                rows = parse_v2_rows(full)
            except ValueError as e:
                # 坏 V2 不阻塞播放：按没有本地文档处理，回退缓存。
                diag.log("lrc", f"nhlrc 解析失败，回退缓存：{sp}：{e}")
            else:
                return {"ok": True, "rows": rows,
                        "exists": True, "kind": "nhlrc", "source": "local",
                        "disabled": False, "version": version,
                        "trans_lang": (tail or {}).get("trans_lang") or "zh"}
        else:
            rows = plain_lrc_rows(body, annotate=False)
            return {"ok": True, "rows": rows,
                    "exists": True, "kind": "lrc", "source": "local",
                    "disabled": False, "version": version,
                    "trans_lang": "zh"}

    # 没有本地文档，或 V2 损坏：走歌词缓存。
    artist, title = normalize.split_name(audio.stem)
    hit = automatic.get_lrc(title, artist, network=network) or {}
    text = hit.get("lrc") or ""
    rows = plain_lrc_rows(text, annotate=False)
    if hit.get("tlyric"):
        attach_translations(rows, hit.get("tlyric") or "")
    return {"ok": True, "rows": rows,
            "exists": False, "kind": "cache",
            "source": hit.get("source") or "", "disabled": False,
            "version": VERSION_NONE, "trans_lang": "zh"}


def save_rows(audio: str | Path, rows: list[dict],
              uid: str | None = None, title: str | None = None,
              artist: str | None = None, expected_version: str | None = None,
              trans_lang: str | None = None) -> dict:
    """写 v2 rows；版本校验、首次备份、原子替换。"""
    if not rows:
        return {"ok": False, "error": "没有歌词行"}
    if not _has_document_content(rows):
        return {"ok": True, "skipped": True, "rows": 0, "ids": [],
                "backed_up": False}
    audio = Path(audio)
    u = uid or uid_of(audio)
    sp = store_path(audio, u, title, artist)
    bak = store_backup(audio, u, title, artist)
    with LOCK, FS.locked(lock_path()):
        original, exists = _read_original(sp)
        _, conflict = _version_conflict(original, exists, expected_version)
        if conflict:
            return conflict
        if trans_lang is None:
            _body, tail = _split_v2_tail(original)
            trans_lang = (tail or {}).get("trans_lang") or "zh"
        _annotate_missing_tokens(rows)
        text, backed = _write_v2(sp, bak, rows, trans_lang)
        return {"ok": True, "path": str(sp), "rows": len(rows),
                "ids": _row_ids(rows),
                "backed_up": backed, "version": _version(text)}


def current_version(audio: str | Path, uid: str | None = None,
                    title: str | None = None, artist: str | None = None) -> str | None:
    """返回当前 nhlrc 版本；不存在或为空时返回 None。"""
    sp = store_path(audio, uid, title, artist)
    text, exists = _read_original(sp)
    return _version(text) if exists else None


def snapshot_candidates(audio: str | Path, uid: str | None = None,
                        title: str | None = None, artist: str | None = None) -> list[Path]:
    """只返回时间戳快照，按文件名时间戳从新到旧。"""
    u = uid or uid_of(audio)
    sp = store_path(audio, u, title, artist)
    return sorted((sp.parent / "bak").glob(f"{sp.name}.*.bak"),
                  key=lambda p: p.name, reverse=True)


def snapshot_current(audio: str | Path, uid: str | None = None,
                     title: str | None = None, artist: str | None = None,
                     reason: str = "") -> dict:
    """在破坏性操作前显式创建当前文档快照。"""
    audio = Path(audio)
    u = uid or uid_of(audio)
    sp = store_path(audio, u, title, artist)
    with LOCK, FS.locked(lock_path()):
        out = _snapshot(sp)
    if not out:
        return {"ok": False, "error": "没有可快照的歌词"}
    if reason:
        diag.log("lrc", f"snapshot {reason} {sp.name}")
    return {"ok": True, "path": str(out), "size": out.stat().st_size,
            "mtime": out.stat().st_mtime}


def backup_candidates(audio: str | Path, uid: str | None = None,
                      title: str | None = None, artist: str | None = None) -> list[Path]:
    u = uid or uid_of(audio)
    original = store_backup(audio, u, title, artist)
    return snapshot_candidates(audio, uid, title, artist) + ([original] if original.is_file() else [])


def _backup_lines(text: str) -> int:
    try:
        rows = parse_v2_rows(text)
    except ValueError:
        body, _tail = _split_nhlrc(text)
        try:
            rows = plain_lrc_rows(body, annotate=False)
        except ValueError:
            return 0
        return sum(1 for r in rows
                   if r.get("kind") == "lyric" and (r.get("text") or "").strip())
    return sum(1 for r in rows
               if r.get("kind") == "lyric" and (r.get("text") or "").strip())


def backup_status(audio: str | Path, uid: str | None = None,
                  title: str | None = None, artist: str | None = None,
                  snapshots_only: bool = False) -> dict:
    cands = (snapshot_candidates(audio, uid, title, artist)
             if snapshots_only else backup_candidates(audio, uid, title, artist))
    b = next((x for x in cands if x.is_file()), None)
    if not b:
        return {"exists": False}
    text = b.read_text(encoding="utf-8-sig", errors="ignore")
    if _is_disabled_text(text):
        return {"exists": False, "disabled": True}
    return {"exists": True, "path": str(b), "lines": _backup_lines(text),
            "mtime": b.stat().st_mtime, "size": b.stat().st_size}


def attach_translations(rows: list[dict], trans_text: str) -> None:
    """把 tlyric 按时间对齐到 rows；metadata / blank 不占下标。"""
    lyric_rows = [row for row in rows
                  if row.get("kind") == "lyric"
                  and row.get("t") is not None
                  and str(row.get("text") or "").strip()]
    if not lyric_rows or not (trans_text or "").strip():
        return
    trans = translations_from_lrc(
        trans_text, [{"t": row.get("t"), "text": row.get("text") or ""}
                     for row in lyric_rows])
    for li, text in trans.items():
        if 0 <= li < len(lyric_rows):
            lyric_rows[li]["trans"] = text


def _annotate_missing_tokens(rows: list[dict]) -> None:
    """普通 LRC 没有读音尾部；导入时按正文生成一次 token。"""
    from .annotation import annotate_line_with_notes, segs_of
    for row in rows:
        if row.get("kind") != "lyric" or row.get("tokens"):
            continue
        text = row.get("text") or ""
        try:
            result = annotate_line_with_notes(text)
            segs = segs_of(result)
            row["tokens"] = tokens_with_spans(segs, new_token_ids(len(segs)), text)
        except Exception:
            # Reading generation is optional; preserve the imported lyric text.
            continue


def plain_lrc_rows(text: str, annotate: bool = True) -> list[dict]:
    """外部普通 LRC → V2 rows；保留 metadata/blank 的原始顺序。"""
    body, _tail = _split_nhlrc(text)
    rows = parse_v2_rows(body)
    # 网易云等来源会带“空文本 + 时间倒序”的占位行；只清这一类。
    cleaned = []
    last_t = None
    for row in rows:
        t = row.get("t")
        empty = not str(row.get("text") or "").strip()
        if t is not None and empty and last_t is not None and t < last_t:
            continue
        cleaned.append(row)
        if t is not None:
            last_t = t
    rows = cleaned
    if annotate:
        _annotate_missing_tokens(rows)
    return rows


def restore_backup(audio: str | Path, uid: str | None = None,
                   title: str | None = None, artist: str | None = None,
                   expected_version: str | None = None,
                   snapshots_only: bool = False) -> dict:
    """用备份原子恢复权威文档；恢复成功即重新启用歌词。"""
    audio = Path(audio)
    u = uid or uid_of(audio)
    with LOCK, FS.locked(lock_path()):
        cands = (snapshot_candidates(audio, u, title, artist)
                 if snapshots_only else backup_candidates(audio, u, title, artist))
        b = next((x for x in cands if x.is_file()), None)
        if not b:
            return {"ok": False, "error": "没有快照" if snapshots_only else "没有备份文件"}
        sp = store_path(audio, u, title, artist)
        original, exists = _read_original(sp)
        _, conflict = _version_conflict(original, exists, expected_version)
        if conflict:
            return conflict
        _snapshot(sp)
        text = b.read_text(encoding="utf-8-sig", errors="ignore")
        if _is_disabled_text(text):
            return {"ok": False, "error": "没有可恢复的歌词备份"}
        try:
            parse_v2_rows(text)
        except ValueError:
            return {"ok": False, "error": "不支持的 nhlrc 版本"}
        _atomic_write(sp, text)
        return {"ok": True, "path": str(sp), "lines": _backup_lines(text),
                "version": _version(text)}


def delete_store(audio: str | Path, uid: str | None = None,
                 title: str | None = None, artist: str | None = None,
                 expected_version: str | None = None) -> dict:
    """把“不要歌词”写成权威 disabled 文档；保留备份，便于恢复。"""
    audio = Path(audio)
    u = uid or uid_of(audio)
    sp = store_path(audio, u, title, artist)
    bak = store_backup(audio, u, title, artist)
    with LOCK, FS.locked(lock_path()):
        original, exists = _read_original(sp)
        _, conflict = _version_conflict(original, exists, expected_version)
        if conflict:
            return conflict
        _snapshot(sp)
        if sp.is_file():
            _backup_once(sp, bak)
        text = _disabled_text()
        _atomic_write(sp, text)
        return {"ok": True, "disabled": True, "path": str(sp),
                "version": _version(text), "backed_up": bak.is_file()}


def valid_import(text: str) -> tuple[bool, str]:
    """导入前的统一校验：空、乱码、或普通 LRC 的有效行数不足都拒绝。

    带读音/翻译尾部的 nhlrc 允许少于普通 LRC 行数，因为它是已整理文档。
    """
    text = str(text or "")
    if not text.strip():
        return False, "文件是空的"
    if "\ufffd" in text:
        return False, "文件不是有效的 UTF-8 文本"
    body, tail = _split_nhlrc(text)
    v2 = bool(tail and tail.get("v") == 2)
    if v2 and tail.get("disabled"):
        return True, ""
    if v2 and (tail.get("lines") or tail.get("trans")):
        return True, ""
    # 非 V2（含 V1、坏尾部）按普通 LRC 校验正文。
    n = document.content_lines(body)
    if n < int(LY_CFG["min_content_lines"]):
        return False, f"有效歌词不足 {LY_CFG['min_content_lines']} 行"
    return True, ""


def import_text(audio: str | Path, text: str, uid: str | None = None,
                title: str | None = None, artist: str | None = None,
                expected_version: str | None = None,
                translations: dict[int, str] | None = None,
                trans_lang: str | None = None, *, begin_commit=None) -> dict:
    """用户导入：直接原子写权威 v2 nhlrc，不写共享缓存。"""
    ok, why = valid_import(text)
    if not ok:
        return {"ok": False, "error": why}
    audio = Path(audio)
    u = uid or uid_of(audio)
    sp = store_path(audio, u, title, artist)
    bak = store_backup(audio, u, title, artist)
    with LOCK, FS.locked(lock_path()):
        original, exists = _read_original(sp)
        _, conflict = _version_conflict(original, exists, expected_version)
        if conflict:
            return conflict
        body, tail = _split_nhlrc(text)
        v2 = bool(tail and tail.get("v") == 2)
        if v2 and tail.get("disabled"):
            if begin_commit is not None:
                begin_commit()
            _snapshot(sp)
            out = _disabled_text()
            backed = _backup_once(sp, bak)
            _atomic_write(sp, out)
            return {"ok": True, "disabled": True, "path": str(sp),
                    "lines": 0, "annotated": 0, "backed_up": backed,
                    "version": _version(out)}
        try:
            rows = parse_v2_rows(text) if v2 else plain_lrc_rows(body)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        lyric_rows = [row for row in rows if row.get("kind") == "lyric"]
        for i, row in enumerate(lyric_rows):
            if translations is not None and i in translations:
                row["trans"] = str(translations[i] or "")
        if begin_commit is not None:
            begin_commit()
        _snapshot(sp)
        out, backed = _write_v2(sp, bak, rows,
                                trans_lang or (tail or {}).get("trans_lang") or "zh")
        return {"ok": True, "path": str(sp), "lines": len(lyric_rows),
                "annotated": sum(1 for row in lyric_rows if row.get("tokens")),
                "backed_up": backed, "version": _version(out)}


