#!/usr/bin/env python3
"""轻量内存任务表：长任务的统一状态源。

任务本身仍由各自的线程/队列执行；这里只负责：
  · 生成 job id
  · 可选复用同一 kind+key 的活动任务
  · 生命周期、执行阶段、取消请求与结构化结果
进程退出后清空；完成结果本身应写入各自的缓存。
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Literal, TypedDict, cast

from momo_yomi.config import JOB

from . import diag

_lock = threading.RLock()
_finished = threading.Condition(_lock)
_local = threading.local()
_jobs: dict[str, dict] = {}
_accepting = True
MAX_DONE = int(JOB["keep_done"])


class Busy(RuntimeError):
    """活动任务已达到上限，或同键任务仍在取消。"""


class JobError(RuntimeError):
    """执行器可公开的任务错误。"""

    def __init__(self, code: str, message: str, *, result=None):
        super().__init__(message)
        self.code = code
        self.result = result


JobState = Literal["queued", "running", "canceling", "done", "failed", "canceled"]


class JobSnapshot(TypedDict):
    id: str
    kind: str
    key: str
    state: JobState
    stage: str
    error: str | None
    error_code: str | None
    result: object | None
    since: float
    updated: float
    committing: bool


_ACTIVE = ("queued", "running", "canceling")
_TERMINAL = ("done", "failed", "canceled")


def _finish_locked(job, *, result=None, error=None):
    if job["_cancel_requested"] or isinstance(error, JobError) and error.code == "canceled":
        state, message, code, result = "canceled", "已取消", "canceled", None
    elif error is not None:
        state, message = "failed", str(error)[:500]
        code, result = (error.code, error.result) if isinstance(error, JobError) else (None, None)
    else:
        state, message, code = "done", None, None
    job.update(state=state, stage=state, error=message, error_code=code,
               result=result, updated=time.time(), _cancel=None)
    _finished.notify_all()
    return state


def _copy(job: dict) -> JobSnapshot:
    return cast(JobSnapshot, {k: v for k, v in job.items() if not k.startswith("_")})


def get(job_id: str) -> JobSnapshot | None:
    with _lock:
        job = _jobs.get(job_id)
        return _copy(job) if job else None


def wait(job_id: str, timeout: float, *, committing_ok=False) -> JobSnapshot | None:
    """仅供旧同步接口等待同一任务，不创建额外执行器。"""
    with _finished:
        job = _jobs.get(job_id)
        if not job:
            return None
        if job["state"] in _TERMINAL:
            return _copy(job)
        if _finished.wait_for(
                lambda: job["state"] in _TERMINAL or committing_ok and job.get("_committing"),
                timeout):
            return _copy(job)
    return None


def start(kind: str, key, runner, cancel=None, max_active=None, *, dedupe=True,
          block_canceling=False) -> dict:
    """默认复用同键活动任务；可选择在同键任务取消完毕前拒绝重试。"""
    job_id = uuid.uuid4().hex
    key = str(key)
    now = time.time()
    with _lock:
        if not _accepting:
            raise Busy("应用正在退出，不再接受任务")
        if dedupe or block_canceling:
            for job in _jobs.values():
                if job["kind"] != kind or str(job["key"]) != key:
                    continue
                if block_canceling and job["state"] == "canceling":
                    raise Busy("同一任务正在取消，请稍后再试")
                if dedupe and job["state"] in ("queued", "running"):
                    return _copy(job)
        if max_active is not None:
            active = sum(1 for job in _jobs.values()
                         if job["kind"] == kind and job["state"] in _ACTIVE)
            if active >= int(max_active):
                raise Busy("任务队列已满，请稍后再试")
        job = {"id": job_id, "kind": kind, "key": key, "state": "queued",
               "stage": "queued", "error": None, "error_code": None, "result": None,
               "since": now, "updated": now, "committing": False, "_cancel": cancel,
               "_cancel_requested": False}
        _jobs[job_id] = job
        _prune_locked()
        snapshot = _copy(job)

    def run():
        _local.job_id = job_id
        try:
            with _lock:
                if job["_cancel_requested"]:
                    _finish_locked(job)
                    return
                job.update(state="running", updated=time.time())
            try:
                result = runner()
            except Exception as e:
                with _lock:
                    state = _finish_locked(job, error=e)
                if state == "failed" and not isinstance(e, JobError):
                    diag.exception("job", e, kind=kind, key=key)
            else:
                with _lock:
                    _finish_locked(job, result=result)
        finally:
            _local.job_id = None

    try:
        threading.Thread(target=run, daemon=True, name=f"job-{kind}").start()
    except RuntimeError:
        with _finished:
            _jobs.pop(job_id, None)
            _finished.notify_all()
        raise
    return snapshot


def cancel_requested(job_id: str | None = None) -> bool:
    """查询当前/指定 job 是否已请求取消（只读，不改变状态）。"""
    jid = job_id or getattr(_local, "job_id", None)
    if not jid:
        return False
    with _lock:
        job = _jobs.get(jid)
        return bool(job and job.get("_cancel_requested"))


def checkpoint(deadline: float) -> None:
    """工作尚可取消时检查请求与运行预算。"""
    if cancel_requested():
        raise JobError("canceled", "已取消")
    if time.monotonic() >= deadline:
        raise JobError("timeout", "任务执行超时")


def current_job_id() -> str | None:
    return getattr(_local, "job_id", None)


def begin_commit(deadline: float, stage: str = "committing", *, job_id=None) -> None:
    """用同一把锁裁决取消与不可逆的提交。"""
    job_id = job_id or _local.job_id
    with _lock:
        job = _jobs[job_id]
        # The commit can run on a different worker thread from the job runner.
        if job["_cancel_requested"]:
            raise JobError("canceled", "已取消")
        if time.monotonic() >= deadline:
            raise JobError("timeout", "任务执行超时")
        job.update(_committing=True, committing=True, stage=stage, updated=time.time())
        _finished.notify_all()


def set_stage(stage: str) -> None:
    """executor 更新当前任务的实际阶段；state 仍是 job 生命周期。"""
    job_id = getattr(_local, "job_id", None)
    if not job_id:
        return
    with _lock:
        job = _jobs.get(job_id)
        if not job or job["state"] == "canceling" or job["state"] in _TERMINAL:
            return
        job["stage"] = str(stage)
        job["updated"] = time.time()


def active(kind: str | None = None) -> list[dict]:
    with _lock:
        return [_copy(j) for j in _jobs.values()
                if j["state"] in ("queued", "running", "canceling")
                and (kind is None or j["kind"] == kind)]


def cancel(job_id: str) -> dict | None:
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return None
        if job["state"] == "canceling" or job["state"] in _TERMINAL or job.get("_committing"):
            return _copy(job)
        job["_cancel_requested"] = True
        job["state"] = "canceling"
        job["stage"] = "canceling"
        job["updated"] = time.time()
        cb = job.get("_cancel")
        out = _copy(job)
    if callable(cb):
        try:
            cb()
        except Exception as e:
            diag.exception("job.cancel", e, job=job_id)
    return out


def cancel_all(kind: str | None = None) -> list[dict]:
    with _lock:
        ids = [j["id"] for j in _jobs.values()
               if j["state"] in ("queued", "running", "canceling")
               and (kind is None or j["kind"] == kind)]
    return [j for j in (cancel(i) for i in ids) if j]


def shutdown(*, grace_s: float = 5.0) -> list[dict]:
    """Close admission, cancel safe work, and wait for irreversible commits.

    The grace period limits waiting for cancelable workers to clean up. Once
    entered, a commit must finish even if a local write exceeds that period.
    Return the workers that have not finished canceling after the grace period.
    """
    global _accepting
    with _finished:
        _accepting = False
    deadline = time.monotonic() + max(0, grace_s)
    cancel_all()
    with _finished:
        _finished.wait_for(lambda: not any(
            job["state"] in _ACTIVE for job in _jobs.values()),
            timeout=max(0, deadline - time.monotonic()))
        _finished.wait_for(lambda: not any(
            job["state"] in _ACTIVE and job.get("_committing") for job in _jobs.values()))
        return [_copy(job) for job in _jobs.values() if job["state"] in _ACTIVE]


def _prune_locked() -> None:
    done = [j for j in _jobs.values() if j["state"] in ("done", "failed", "canceled")]
    if len(done) <= MAX_DONE:
        return
    done.sort(key=lambda j: j["updated"])
    for j in done[:len(done) - MAX_DONE]:
        _jobs.pop(j["id"], None)
