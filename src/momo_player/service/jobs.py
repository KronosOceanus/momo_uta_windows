#!/usr/bin/env python3
"""把后台执行器接到统一的 job 表。"""
from __future__ import annotations

import math
import threading
import time

from momo_yomi.config import JOB
from ..core import jobs as JOBS
from ..core import library as LIB
from ..core import vocals as VOC
from ..core import waveform as WAVE
from ..core.tools import selected_media_backend
from ..core.lyrics import http as LYRIC_HTTP
from ..core.lyrics.sources import netease, qq as QQ
from . import lyrics as LYRICS
from . import song as SONGS

KINDS = {"vocals", "match", "rebuild", "rematch", "waveform", "pick"}
MAX_ACTIVE_REMATCH = int(JOB["max_active_rematch"])
MAX_ACTIVE_VOCALS = int(JOB.get("max_active", 2))
MAX_ACTIVE_MATCH = int(JOB.get("max_active_match", 4))


JobBusy = JOBS.Busy


def wave_request(item: dict, source: str):
    if source not in ("mix", "vocals"):
        raise ValueError("无效的波形音源")
    if source == "vocals":
        files = VOC.cache_files(str(item["uid"]))
        wav = files.get("vocals") if files else None
        if wav is not None and wav.is_file():
            return WAVE.prepare(wav, "vocals")
    return WAVE.prepare(item["file"], "mix")


def start(kind: str, uid=None, *, duration=None, source=None, candidate_id=None, version=None) -> dict:
    kind = str(kind or "")
    if kind not in KINDS:
        raise ValueError("未知任务类型：" + kind)
    if kind in {"vocals", "waveform"}:
        selected_media_backend()

    if kind == "rebuild":
        deadline = time.monotonic() + JOB["rebuild_timeout_s"]

        def run_rebuild():
            JOBS.checkpoint(deadline)
            if not LIB.missing_snapshot():
                return {"library": len(LIB.snapshot()), "missing": 0, "recovered": 0}
            JOBS.set_stage("scanning")
            return LIB.rebuild_library(checkpoint=lambda: JOBS.checkpoint(deadline),
                                       begin_commit=lambda: JOBS.begin_commit(deadline))

        return JOBS.start(kind, "library", run_rebuild, max_active=1)

    item = LIB.resolve(uid) if uid is not None else None
    if not item:
        raise ValueError("没有这首歌")
    uid = item.get("uid")

    if kind == "rematch":
        if duration is None:
            duration = 0.0
        if type(duration) not in (int, float) or duration < 0:
            raise ValueError("歌曲时长须为有限的非负数字")
        try:
            duration = float(duration)
        except OverflowError:
            raise ValueError("歌曲时长须为有限的非负数字") from None
        if not math.isfinite(duration):
            raise ValueError("歌曲时长须为有限的非负数字")
        cancel_event = threading.Event()
        deadline = time.monotonic() + JOB["rematch_timeout_s"]

        def run_rematch():
            try:
                # QQ 搜索保留为后续备用来源；正式重搜默认只查网易云。
                return LYRICS.search_manual_candidates(
                    item, duration, deadline=deadline, cancel_event=cancel_event,
                    on_stage=JOBS.set_stage,
                )
            except LYRIC_HTTP.ManualSearchCanceled as e:
                raise JOBS.JobError("canceled", str(e)) from e
            except LYRIC_HTTP.ManualSearchTimeout as e:
                raise JOBS.JobError("timeout", str(e)) from e
            except LYRIC_HTTP.ManualSearchNetworkError as e:
                raise JOBS.JobError("network_error", str(e)) from e

        return JOBS.start(kind, uid, run_rematch, cancel=cancel_event.set,
                          max_active=MAX_ACTIVE_REMATCH, dedupe=False)

    if kind == "vocals":
        uid = item["uid"]
        audio = item["file"]

        ticket_lock = threading.Lock()
        cancel_event = threading.Event()
        ticket = None

        def cancel_vocals():
            cancel_event.set()
            with ticket_lock:
                if ticket is not None:
                    VOC.cancel(uid, ticket=ticket)

        def run_vocals():
            nonlocal ticket
            job_id = JOBS.current_job_id()
            deadline = time.monotonic() + float(VOC.VC["queue_timeout_s"]) + float(VOC.VC["run_timeout_s"])
            interval = float(JOB["vocals_poll_ms"]) / 1000
            while True:
                with ticket_lock:
                    JOBS.checkpoint(deadline)
                    st = VOC.ensure(uid, audio, begin_commit=lambda: JOBS.begin_commit(
                        deadline, "committing", job_id=job_id))
                    if st.get("state") != "canceling":
                        ticket = st.pop("ticket", None)
                        break
                # If only the executor has a canceling run, defer without
                # taking ownership of that ticket or its cancellation result.
                cancel_event.wait(interval)
            while True:
                state = st.get("state")
                if state == "done":
                    return {key: value for key, value in st.items() if key != "ticket"}
                if state == "canceled":
                    raise JOBS.JobError("canceled", "已取消")
                if state == "failed":
                    raise JOBS.JobError(st.get("error_code") or "vocals_failed",
                                        st.get("error") or "人声分离失败")
                JOBS.set_stage(state or "queued")
                if cancel_event.is_set():
                    time.sleep(min(interval, 0.1))
                else:
                    cancel_event.wait(interval)
                st = VOC.status(uid, ticket=ticket)

        return JOBS.start(kind, uid, run_vocals, cancel=cancel_vocals,
                          max_active=MAX_ACTIVE_VOCALS, block_canceling=True)

    if kind == "pick":
        source = "netease" if source is None else source
        if source not in ("netease", "qq"):
            raise ValueError("无效的歌词来源")
        valid_id = QQ.valid_id if source == "qq" else netease.valid_id
        if not valid_id(candidate_id):
            raise ValueError("无效的候选 id")
        if not isinstance(version, str) or not version:
            raise ValueError("缺少候选展示时的歌词版本")
        deadline = time.monotonic() + JOB["pick_timeout_s"]
        cancel_event = threading.Event()

        def run_pick():
            try:
                result = LYRICS.pick(
                    uid, candidate_id, version, source=source, deadline=deadline,
                    cancel_event=cancel_event, on_stage=JOBS.set_stage,
                    begin_commit=lambda: JOBS.begin_commit(deadline, "saving"),
                    song_payload=SONGS.song_payload,
                )
            except LYRIC_HTTP.ManualSearchTimeout as e:
                raise JOBS.JobError("timeout", str(e)) from e
            except LYRIC_HTTP.ManualSearchCanceled as e:
                raise JOBS.JobError("canceled", str(e)) from e
            if result.get("conflict"):
                raise JOBS.JobError("version_conflict", result.get("error") or "歌词版本已变更",
                                    result=result)
            if not result.get("ok"):
                raise JOBS.JobError(result.get("error_code") or "pick_failed",
                                    result.get("error") or "匹配歌词失败")
            return result

        return JOBS.start(kind, uid, run_pick, cancel=cancel_event.set,
                          max_active=JOB["max_active_pick"], dedupe=False)

    if kind == "waveform":
        req = wave_request(item, "mix" if source is None else source)
        deadline = time.monotonic() + WAVE.TIMEOUT

        def run_wave():
            try:
                WAVE.generate(req, deadline=deadline, cancel_requested=JOBS.cancel_requested,
                              on_stage=JOBS.set_stage,
                              begin_commit=lambda: JOBS.begin_commit(deadline))
            except WAVE.WaveformError as e:
                raise JOBS.JobError(e.code, str(e)) from e
            return {"uid": str(uid), "key": req.key, "source": req.source}

        return JOBS.start(kind, req.key, run_wave, max_active=WAVE.CONCURRENT)

    deadline = time.monotonic() + JOB["match_timeout_s"]
    cancel_event = threading.Event()
    if kind == "match":
        def run_match():
            try:
                status = LYRICS.lazy_match(
                    item, deadline=deadline, cancel_event=cancel_event,
                    checkpoint=lambda: JOBS.checkpoint(deadline),
                    on_stage=JOBS.set_stage,
                    begin_commit=lambda: JOBS.begin_commit(deadline, "saving"),
                )
            except LYRIC_HTTP.ManualSearchTimeout as e:
                raise JOBS.JobError("timeout", str(e)) from e
            except LYRIC_HTTP.ManualSearchCanceled as e:
                raise JOBS.JobError("canceled", str(e)) from e
            return {"uid": str(uid), "status": status}

        return JOBS.start(kind, str(uid), run_match, cancel=cancel_event.set,
                          max_active=MAX_ACTIVE_MATCH, dedupe=True)

    raise ValueError("未知任务类型：" + kind)


def wait_legacy(kind: str, uid=None, *, candidate_id=None, version=None) -> dict:
    """兼容旧入口的同步返回；执行、并发限制与新入口共享。"""
    if kind == "pick" and version is None:
        try:
            version = SONGS.song_payload(uid).get("version")
        except KeyError:
            pass
    try:
        job = start(kind, uid, candidate_id=candidate_id, version=version)
    except JobBusy as e:
        return {"ok": False, "error": str(e), "error_code": "job_busy"}
    done = JOBS.wait(job["id"], JOB[f"{kind}_timeout_s"], committing_ok=True)
    if done is None:
        done = JOBS.get(job["id"])
    if done is None:
        return {"ok": False, "error": "任务结果已过期", "error_code": "job_missing"}
    if done.get("committing") and done["state"] not in ("done", "failed", "canceled"):
        return {"ok": True, "pending": True, "job_id": done["id"], "stage": done["stage"]}
    if done["state"] not in ("done", "failed", "canceled"):
        JOBS.cancel(job["id"])
        return {"ok": False, "error": "等待任务结果超时", "error_code": "timeout"}
    if done["state"] == "done":
        return {"ok": True, **(done["result"] or {})}
    if kind == "pick" and done["error_code"] == "version_conflict":
        return done.get("result") or {"ok": False, "conflict": True, "error": done["error"]}
    if kind == "pick" and done["error_code"] == "network_error":
        return {"ok": False, "error": done["error"] or "网络请求失败"}
    if kind == "match" and done["error_code"] == "network_error":
        return {"ok": True}  # 旧 action 只返回歌单，不把网络失败作为请求错误。
    return {"ok": False, "error": done["error"], "error_code": done["error_code"]}


def active_vocals() -> list[dict]:
    return JOBS.active("vocals")


def cancel_job(job_id: str) -> dict | None:
    return JOBS.cancel(job_id)


def cancel_all_vocals() -> list[dict]:
    return JOBS.cancel_all("vocals")
