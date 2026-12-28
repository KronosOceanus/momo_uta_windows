#!/usr/bin/env python3
"""导入：扫描目录，把音频和 .lrc 配对，直接写权威 nhlrc。

不复制文件，不联网——只把本地已有的 LRC 变成这个软件的歌词来源。

公开入口只有 `import_paths`；内部按阶段拆分，阶段之间只通过下面的显式 DTO 传递：
`_collect_inputs` → `_build_candidate_graph` → `_plan_pairs` → `_select_lyrics` →
`_commit_incoming` / `_commit_pool` → `_build_import_result`。
"""
from __future__ import annotations

import os
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from momo_yomi.config import LB

from . import fingerprint as FP
from . import lrc_files as LRC
from . import safe_paths as PATHS
from .lyrics import normalize

AUDIO_EXT = set(LB["extensions"])
LYRIC_EXT = {".lrc", ".nhlrc"}
MAX_IMPORT_PATHS = int(LB.get("max_import_paths", 5000) or 5000)
MAX_SCAN_FILES = int(LB.get("max_scan_files", 5000) or 5000)


JUNK = re.compile(r"[\s._\-]*[\(（\[【]\s*(?:\d+|mqms\d*|tv\s*size|short\s*ver\.?|"
                   r"ショートサイズ)\s*[\)）\]】]$", re.I)


# ---------------------------------------------------------------------------
# 内部数据对象（只在本模块使用，不改变 import_paths 的公开 DTO）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _LyricNode:
    """歌词节点：所在目录 + 主干键；同一首歌的多个歌词文件共享一个节点。"""

    parent: str
    base: str


@dataclass(frozen=True)
class _LyricSnapshot:
    """校验时的候选歌词快照；写入阶段只使用这份正文，不重读源文件。"""

    text: str
    valid: bool
    no_lyric_document: bool
    error: str


@dataclass
class _CollectedInputs:
    """阶段 1：路径归一化、目录扫描、分类与数量限制的结果。

    `lrcs` 同时包含显式选择的歌词与扫描发现的歌词；`explicit_lrc` 标记其中
    用户直接指定的部分，供后续显式 LRC authority 规则区分。
    """

    incoming_audio: list[Path]
    lrcs: list[Path]
    rejected_lrc: list[Path]
    explicit_audio: set[str]
    explicit_lrc: set[str]
    path_conflicts: list[tuple[Path, Path]] = field(default_factory=list)
    scan_count: int = 0
    error: dict | None = None


@dataclass
class _CandidateGraph:
    """阶段 2：incoming / pool 音频与歌词节点的统一候选图。"""

    incoming: dict[str, Path]
    pool: dict[str, Path]
    lyric_nodes: dict[_LyricNode, list[Path]]
    candidate_audios: dict[str, Path]
    eligible_audio: set[str]
    allowed_lyrics: dict[str, set[_LyricNode]]
    has_lyric: dict[str, bool]
    explicit_audio: set[str]
    explicit_lrc: set[str]
    explicit_nodes: set[_LyricNode]


@dataclass(frozen=True)
class _AmbiguousComponent:
    """配对阶段无法唯一确定的一组音频/歌词。"""

    audio_ids: tuple[str, ...]
    lyric_paths: tuple[Path, ...]
    error: str


@dataclass
class _PairPlan:
    """阶段 3：确定配对与模糊组件。"""

    pairs: dict[str, _LyricNode]
    ambiguous_components: list[_AmbiguousComponent]


@dataclass(frozen=True)
class _ChosenLyric:
    """阶段 4：单个音频的歌词选择与校验快照。"""

    audio_id: str
    selected_path: Path | None
    content_snapshot: _LyricSnapshot | None
    selection_state: str
    lyric_nodes_consumed: tuple[_LyricNode, ...]


@dataclass(frozen=True)
class _CommitOutcome:
    """单个音频提交后的结果；用于调用方区分成功写入与失败记录。"""

    ok: bool
    had_lyric: bool


@dataclass
class _CommitState:
    """提交阶段累积的结果；列表顺序即最终 DTO 的输出顺序。"""

    added: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)
    consumed_lyrics: set[str] = field(default_factory=set)
    overwritten: int = 0
    ambiguous: int = 0


# ---------------------------------------------------------------------------
# 配对辅助
# ---------------------------------------------------------------------------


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


def _lyric_node(p: Path) -> _LyricNode:
    return _LyricNode(parent=_canonical(p.parent), base=_exact_key(_lyric_base(p)))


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
        # 故意保留宽捕获：读取/解析可能来自第三方 LRC，失败应降级为 pending。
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


def _candidate_components(audios: dict[str, Path],
                          lyrics: dict[_LyricNode, list[Path]],
                          remaining_audio: set[str],
                          remaining_lyrics: set[_LyricNode],
                          *, same_dir: bool, key_fn,
                          allowed_lyrics: dict[str, set[_LyricNode]] | None = None):
    """Build connected components for one matching-priority layer."""
    audio_index = defaultdict(set)
    for aid in remaining_audio:
        audio = audios[aid]
        key = key_fn(audio.stem)
        if key:
            audio_index[(_canonical(audio.parent) if same_dir else "", key)].add(aid)
    adj_a, adj_l = defaultdict(set), defaultdict(set)
    for node in remaining_lyrics:
        for path in lyrics[node]:
            key = key_fn(_lyric_base(path))
            if not key:
                continue
            bucket = (node.parent if same_dir else "", key)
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


# ---------------------------------------------------------------------------
# 阶段 1：收集输入
# ---------------------------------------------------------------------------


def _collect_inputs(paths: list[str], with_lrc: bool) -> _CollectedInputs:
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
    path_conflicts: list[tuple[Path, Path]] = []

    def scan_error(message: str) -> _CollectedInputs:
        return _CollectedInputs(
            incoming_audio=incoming_audio,
            lrcs=lrcs,
            rejected_lrc=rejected,
            explicit_audio=set(),
            explicit_lrc=set(),
            path_conflicts=path_conflicts,
            scan_count=scanned,
            error=_too_many(incoming_audio, lrcs, message),
        )

    for directory in dirs:
        for p in sorted(PATHS.iter_tree(directory)):
            scanned += 1
            if scanned > MAX_SCAN_FILES:
                return scan_error(f"扫描文件超过 {MAX_SCAN_FILES} 个")
            if p.suffix.lower() in AUDIO_EXT:
                incoming_audio.append(p)
            elif with_lrc and p.suffix.lower() in LYRIC_EXT:
                lrcs.append(p)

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
                    return scan_error(f"扫描文件超过 {MAX_SCAN_FILES} 个")
                if p.suffix.lower() in LYRIC_EXT:
                    lrcs.append(p)
    lrcs = _unique_paths(lrcs, path_conflicts) if with_lrc else []
    rejected = _unique_paths(rejected, path_conflicts)
    if len(incoming_audio) + len(lrcs) > MAX_SCAN_FILES:
        return scan_error(f"扫描文件超过 {MAX_SCAN_FILES} 个")

    explicit_lrc = {_canonical(p) for p in lrcs if _canonical(p) in explicit_paths}
    explicit_audio = {_canonical(p) for p in files if p.suffix.lower() in AUDIO_EXT}
    return _CollectedInputs(
        incoming_audio=incoming_audio,
        lrcs=lrcs,
        rejected_lrc=rejected,
        explicit_audio=explicit_audio,
        explicit_lrc=explicit_lrc,
        path_conflicts=path_conflicts,
        scan_count=scanned,
    )


# ---------------------------------------------------------------------------
# 阶段 2：统一候选图
# ---------------------------------------------------------------------------


def _build_candidate_graph(inputs: _CollectedInputs,
                           pool_audio: list[str] | None) -> _CandidateGraph:
    incoming_ids = {_audio_key(p) for p in inputs.incoming_audio}
    incoming = {_audio_key(p): p for p in inputs.incoming_audio}
    has_lyric = {aid: LRC.exists(str(p)) for aid, p in incoming.items()}

    pool = {}
    for raw in pool_audio or []:
        p = Path(str(raw)).expanduser()
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXT:
            continue
        aid = _audio_key(p)
        if aid in incoming_ids or aid in pool:
            continue
        pool[aid] = p

    lyric_nodes: dict[_LyricNode, list[Path]] = defaultdict(list)
    for lyric in inputs.lrcs:
        lyric_nodes[_lyric_node(lyric)].append(lyric)
    all_lyric_nodes = set(lyric_nodes)
    explicit_nodes = {node for node, candidates in lyric_nodes.items()
                      if any(_canonical(path) in inputs.explicit_lrc
                             for path in candidates)}

    # Existing authority can only connect to an explicitly selected LRC; this
    # restriction is per-edge, not a global permission caused by some other LRC.
    candidate_audios = {}
    eligible_audio = set()
    allowed_lyrics = {}
    for aid, audio in incoming.items():
        if not has_lyric[aid]:
            allowed = all_lyric_nodes
        elif _canonical(audio) in inputs.explicit_audio:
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

    return _CandidateGraph(
        incoming=incoming,
        pool=pool,
        lyric_nodes=lyric_nodes,
        candidate_audios=candidate_audios,
        eligible_audio=eligible_audio,
        allowed_lyrics=allowed_lyrics,
        has_lyric=has_lyric,
        explicit_audio=inputs.explicit_audio,
        explicit_lrc=inputs.explicit_lrc,
        explicit_nodes=explicit_nodes,
    )


# ---------------------------------------------------------------------------
# 阶段 3：四轮配对
# ---------------------------------------------------------------------------


def _ambiguity_error(audio_count: int, lyric_count: int) -> str:
    if audio_count > 1 and lyric_count > 1:
        return "多个歌词/音频候选，未自动配对"
    if lyric_count > 1:
        return "多个歌词候选，未自动配对"
    return "多个音频候选，未自动配对"


def _ambiguous_component(audio_ids: set[str], lyric_nodes: set[_LyricNode],
                         graph: _CandidateGraph) -> _AmbiguousComponent:
    lyric_paths = tuple(sorted(
        (path for node in lyric_nodes for path in graph.lyric_nodes[node]),
        key=_canonical))
    return _AmbiguousComponent(
        audio_ids=tuple(sorted(audio_ids)),
        lyric_paths=lyric_paths,
        error=_ambiguity_error(len(audio_ids), len(lyric_nodes)),
    )


def _plan_pairs(graph: _CandidateGraph) -> _PairPlan:
    remaining_audio = set(graph.eligible_audio)
    remaining_lyrics = set(graph.lyric_nodes)
    pairs: dict[str, _LyricNode] = {}
    ambiguous: list[_AmbiguousComponent] = []
    for same_dir, key_fn in ((True, _exact_key), (True, _stem_key),
                             (False, _exact_key), (False, _stem_key)):
        components = _candidate_components(
            graph.candidate_audios, graph.lyric_nodes,
            remaining_audio, remaining_lyrics,
            same_dir=same_dir, key_fn=key_fn,
            allowed_lyrics=graph.allowed_lyrics)
        for comp_audio, comp_lyrics in components:
            remaining_audio.difference_update(comp_audio)
            remaining_lyrics.difference_update(comp_lyrics)
            if len(comp_audio) == 1 and len(comp_lyrics) == 1:
                aid = next(iter(comp_audio))
                pairs[aid] = next(iter(comp_lyrics))
            else:
                ambiguous.append(_ambiguous_component(comp_audio, comp_lyrics, graph))
    return _PairPlan(pairs=pairs, ambiguous_components=ambiguous)


# ---------------------------------------------------------------------------
# 阶段 4：读取候选并选择歌词
# ---------------------------------------------------------------------------


class _LyricReader:
    """单次导入内的候选读取缓存与选择；写入阶段复用这里校验过的快照。"""

    def __init__(self, explicit_lrc: set[str]) -> None:
        self._explicit_lrc = explicit_lrc
        self._cache: dict[str, _LyricSnapshot] = {}

    def read(self, path: Path) -> _LyricSnapshot:
        key = _canonical(path)
        if key not in self._cache:
            try:
                raw = path.read_text(encoding="utf-8-sig", errors="strict")
                no_lyric = LRC.is_no_lyric_document(raw)
                valid, why = LRC.valid_import(raw)
                self._cache[key] = _LyricSnapshot(
                    text=raw,
                    valid=bool(valid or no_lyric),
                    no_lyric_document=no_lyric,
                    error="" if valid or no_lyric else why,
                )
            except Exception as exc:
                self._cache[key] = _LyricSnapshot(
                    text="", valid=False, no_lyric_document=False,
                    error=str(exc))
        return self._cache[key]

    def choose(self, audio_id: str, node: _LyricNode,
               candidates: list[Path]) -> _ChosenLyric:
        cands = sorted(candidates,
                       key=lambda p: (_lyric_rank(p, self._explicit_lrc),
                                      -_path_mtime(p), _canonical(p)))
        top_rank = _lyric_rank(cands[0], self._explicit_lrc)
        explicit_choice = top_rank <= 1

        def choose_snapshot(path: Path | None, snapshot: _LyricSnapshot | None,
                            state: str) -> _ChosenLyric:
            return _ChosenLyric(
                audio_id=audio_id,
                selected_path=path,
                content_snapshot=snapshot,
                selection_state=state,
                lyric_nodes_consumed=(node,),
            )

        for path in cands:
            rank = _lyric_rank(path, self._explicit_lrc)
            if explicit_choice and rank != top_rank:
                break
            result = self.read(path)
            if result.no_lyric_document:
                return choose_snapshot(path, result, "no_lyric")
            if result.valid:
                return choose_snapshot(path, result, "valid")
            if explicit_choice:
                return choose_snapshot(path, result, "invalid_explicit")
        return choose_snapshot(cands[0] if cands else None,
                               self.read(cands[0]) if cands else None,
                               "invalid_auto")


def _select_lyrics(plan: _PairPlan,
                   graph: _CandidateGraph) -> dict[str, _ChosenLyric]:
    reader = _LyricReader(graph.explicit_lrc)
    return {aid: reader.choose(aid, node, graph.lyric_nodes[node])
            for aid, node in plan.pairs.items()}


# ---------------------------------------------------------------------------
# 阶段 5：提交与结果汇总
# ---------------------------------------------------------------------------


def _mark_added(state: _CommitState, audio: Path | str) -> None:
    value = str(audio)
    if value not in state.added:
        state.added.append(value)


def _mark_pending(state: _CommitState, audio: Path) -> None:
    if _needs_pending(audio) and str(audio) not in state.pending:
        state.pending.append(str(audio))


def _consume_choice(state: _CommitState, graph: _CandidateGraph,
                    choice: _ChosenLyric) -> None:
    for node in choice.lyric_nodes_consumed:
        state.consumed_lyrics.update(_canonical(p) for p in graph.lyric_nodes[node])


def _invalid_explicit_failure(audio: Path, choice: _ChosenLyric) -> dict:
    error = choice.content_snapshot.error if choice.content_snapshot else ""
    return {"audio": str(audio), "lrc": str(choice.selected_path),
            "error": error or "显式选择的歌词无效"}


def _record_ambiguous(plan: _PairPlan, graph: _CandidateGraph,
                      state: _CommitState) -> None:
    """记录模糊组件：先消费其歌词，再按既有顺序写 added / pending / failed。"""
    for component in plan.ambiguous_components:
        state.consumed_lyrics.update(_canonical(p) for p in component.lyric_paths)
        lrc_value = str(component.lyric_paths[0]) if component.lyric_paths else ""
        for aid in component.audio_ids:
            audio = graph.candidate_audios[aid]
            state.ambiguous += 1
            if aid in graph.incoming:
                _mark_added(state, audio)
                _mark_pending(state, audio)
            # One failure record per ambiguous audio keeps the existing DTO shape.
            state.failed.append({"audio": str(audio), "lrc": lrc_value,
                                 "error": component.error})


def _commit_one(audio: Path, lrc_path: Path, content: _LyricSnapshot,
                state: _CommitState, *, supplied_versions: dict[str, str],
                had_lyric: bool | None) -> _CommitOutcome:
    """尝试写入单个音频的歌词并更新公共结果。

    版本基线、前端版本校验、`LRC.import_text` 与异常到失败记录的映射集中在这里；
    成功时累计 `overwritten`，失败时追加 `failed`。`added` / `pending` 由调用方
    按 incoming / pool 的既有语义处理。`had_lyric=None` 时按 pool 的既有顺序在
    规范化歌名后现查目标文档是否存在。
    """
    artist, title = normalize.split_name(audio.stem)
    if had_lyric is None:
        had_lyric = LRC.exists(str(audio))
    try:
        baseline = LRC.current_version(str(audio))
        baseline_token = baseline if baseline is not None else LRC.VERSION_NONE
        key = _canonical(audio)
        if key in supplied_versions:
            front = supplied_versions[key]
            front_token = LRC.VERSION_NONE if front in (None, "") else str(front)
            if front_token != baseline_token:
                raise RuntimeError("歌词已更新，请重新加载")
        imported = LRC.import_text(
            str(audio), content.text, uid=FP.fingerprint(audio),
            title=title, artist=artist, expected_version=baseline_token)
    except Exception as exc:
        # 单个音频的写入/版本/指纹异常只让该音频失败，后续音频继续。
        imported = {"ok": False, "error": str(exc)}
    if imported.get("ok"):
        if had_lyric:
            state.overwritten += 1
        return _CommitOutcome(ok=True, had_lyric=had_lyric)
    state.failed.append({"audio": str(audio), "lrc": str(lrc_path),
                         "error": imported.get("error") or "歌词导入失败"})
    return _CommitOutcome(ok=False, had_lyric=had_lyric)


def _commit_incoming(graph: _CandidateGraph, chosen: dict[str, _ChosenLyric],
                     supplied_versions: dict[str, str],
                     state: _CommitState) -> None:
    for aid, audio in graph.incoming.items():
        choice = chosen.get(aid)
        if choice is not None:
            _consume_choice(state, graph, choice)
        if choice is None or choice.selected_path is None:
            _mark_added(state, audio)
            _mark_pending(state, audio)
            continue
        if choice.selection_state == "no_lyric":
            _mark_added(state, audio)
            continue
        if choice.selection_state in ("invalid_explicit", "invalid_auto"):
            _mark_added(state, audio)
            _mark_pending(state, audio)
            if choice.selection_state == "invalid_explicit":
                state.failed.append(_invalid_explicit_failure(audio, choice))
            continue
        outcome = _commit_one(audio, choice.selected_path,
                              choice.content_snapshot, state,
                              supplied_versions=supplied_versions,
                              had_lyric=graph.has_lyric[aid])
        # Incoming audio always enters added; a failed write also awaits matching.
        _mark_added(state, audio)
        if not outcome.ok:
            _mark_pending(state, audio)


def _commit_pool(graph: _CandidateGraph, chosen: dict[str, _ChosenLyric],
                 supplied_versions: dict[str, str],
                 state: _CommitState) -> None:
    for aid, choice in chosen.items():
        if aid in graph.incoming:
            continue
        audio = graph.candidate_audios[aid]
        _consume_choice(state, graph, choice)
        if choice.selected_path is None:
            continue
        if choice.selection_state == "no_lyric":
            continue
        if choice.selection_state in ("invalid_explicit", "invalid_auto"):
            if choice.selection_state == "invalid_explicit":
                state.failed.append(_invalid_explicit_failure(audio, choice))
            continue
        outcome = _commit_one(audio, choice.selected_path,
                              choice.content_snapshot, state,
                              supplied_versions=supplied_versions,
                              had_lyric=None)
        # Pool audio only enters added when it had no prior authority and succeeded.
        if outcome.ok and not outcome.had_lyric:
            state.added.append(str(audio))


def _build_import_result(inputs: _CollectedInputs,
                         state: _CommitState) -> dict:
    unpaired = sum(1 for lyric in inputs.lrcs
                   if _canonical(lyric) not in state.consumed_lyrics)
    return {"added": state.added, "pending": state.pending,
            "overwritten": state.overwritten, "unpaired": unpaired,
            "ambiguous": state.ambiguous,
            "rejected_lrc": len(inputs.rejected_lrc), "failed": state.failed,
            "failed_count": len(state.failed),
            "audio_found": len(inputs.incoming_audio),
            "lrc_found": len(inputs.lrcs)}


def _normalize_versions(versions: dict[str, str] | None) -> dict[str, str]:
    """Normalize incoming optimistic versions once; absent targets use server baseline."""
    if not isinstance(versions, dict):
        return {}
    return {_canonical(key): value for key, value in versions.items()}


def audio_versions(paths: list[str]) -> dict[str, str]:
    """导入前取当前歌词版本；只处理仍存在的音频，不联网。"""
    out: dict[str, str] = {}
    seen = set()
    for raw in paths:
        p = Path(str(raw)).expanduser()
        if p.is_dir():
            for f in PATHS.iter_tree(p):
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

    inputs = _collect_inputs(paths, with_lrc)
    if inputs.error is not None:
        return inputs.error
    graph = _build_candidate_graph(inputs, pool_audio)
    plan = _plan_pairs(graph)
    state = _CommitState()
    state.failed.extend(
        {"audio": str(first), "lrc": str(second),
         "error": f"路径大小写冲突，已跳过：{first} ↔ {second}"}
        for first, second in inputs.path_conflicts)
    _record_ambiguous(plan, graph, state)
    chosen = _select_lyrics(plan, graph)
    supplied_versions = _normalize_versions(versions)
    _commit_incoming(graph, chosen, supplied_versions, state)
    _commit_pool(graph, chosen, supplied_versions, state)
    return _build_import_result(inputs, state)
