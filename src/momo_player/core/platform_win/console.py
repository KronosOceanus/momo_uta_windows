"""Hidden Windows subprocess creation with kill-on-close process-tree ownership."""
from __future__ import annotations

import ctypes
import logging
import os
import signal
import subprocess
import threading
from ctypes import wintypes

_LOG = logging.getLogger(__name__)
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_SUSPENDED = 0x00000004
CREATE_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
TH32CS_SNAPTHREAD = 0x00000004
TH32CS_SNAPPROCESS = 0x00000002
THREAD_SUSPEND_RESUME = 0x0002
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
SW_HIDE = 0
STARTF_USESHOWWINDOW = 0x00000001


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _ThreadEntry32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ThreadID", wintypes.DWORD), ("th32OwnerProcessID", wintypes.DWORD),
        ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
    ]


class _ProcessEntry32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
    ]


def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _create_job() -> int | None:
    kernel = _kernel32()
    kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        return None
    info = _ExtendedLimitInformation()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel.SetInformationJobObject(
            handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)):
        kernel.CloseHandle(handle)
        return None
    return int(handle)


def _assign_job(job: int, process_handle: int) -> bool:
    kernel = _kernel32()
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    return bool(kernel.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(process_handle)))


def _close_handle(handle: int | None) -> None:
    if handle:
        kernel = _kernel32()
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle(wintypes.HANDLE(handle))


def _resume_suspended_process(pid: int) -> bool:
    kernel = _kernel32()
    kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Thread32First.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32))
    kernel.Thread32First.restype = wintypes.BOOL
    kernel.Thread32Next.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32))
    kernel.Thread32Next.restype = wintypes.BOOL
    kernel.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenThread.restype = wintypes.HANDLE
    kernel.ResumeThread.argtypes = (wintypes.HANDLE,)
    kernel.ResumeThread.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    snapshot = kernel.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return False
    try:
        entry = _ThreadEntry32()
        entry.dwSize = ctypes.sizeof(entry)
        if not kernel.Thread32First(snapshot, ctypes.byref(entry)):
            return False
        while True:
            if entry.th32OwnerProcessID == pid:
                thread = kernel.OpenThread(THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                if thread:
                    try:
                        return kernel.ResumeThread(thread) != 0xFFFFFFFF
                    finally:
                        kernel.CloseHandle(thread)
            if not kernel.Thread32Next(snapshot, ctypes.byref(entry)):
                break
        return False
    finally:
        kernel.CloseHandle(snapshot)


def _filetime(value: wintypes.FILETIME) -> int:
    return (value.dwHighDateTime << 32) | value.dwLowDateTime


def _terminate_descendants(root_pid: int, root_handle: int) -> None:
    """Last-resort tree cleanup if taskkill is unavailable or fails."""
    kernel = _kernel32()
    kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W))
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W))
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel.TerminateProcess.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    filetime_ptr = ctypes.POINTER(wintypes.FILETIME)
    kernel.GetSystemTimePreciseAsFileTime.argtypes = (filetime_ptr,)
    kernel.GetSystemTimePreciseAsFileTime.restype = None
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([filetime_ptr] * 4))
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD

    def lifetime(handle: int) -> tuple[int, int | None] | None:
        exited = kernel.WaitForSingleObject(handle, 0) == 0
        created, stopped, cpu_kernel, cpu_user = (wintypes.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(stopped),
                                      ctypes.byref(cpu_kernel), ctypes.byref(cpu_user)):
            return None
        return _filetime(created), _filetime(stopped) if exited else None

    root_lifetime = lifetime(root_handle)
    if root_lifetime is None:
        return
    snapshot_start = wintypes.FILETIME()
    kernel.GetSystemTimePreciseAsFileTime(ctypes.byref(snapshot_start))
    cutoff = _filetime(snapshot_start)
    snapshot = kernel.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return
    try:
        children: dict[int, list[int]] = {}
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        if kernel.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                children.setdefault(entry.th32ParentProcessID, []).append(entry.th32ProcessID)
                if not kernel.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
        # Reject recycled PIDs and stale parent links before keeping a handle.
        descendants: list[int] = []
        pending = [(pid, root_lifetime) for pid in children.get(root_pid, ())]
        visited = {root_pid}
        try:
            while pending:
                pid, (parent_created, parent_stopped) = pending.pop()
                if pid in visited:
                    continue
                visited.add(pid)
                handle = kernel.OpenProcess(
                    PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)
                if not handle:
                    continue
                times = lifetime(handle)
                if (times is None or not parent_created <= times[0] <= cutoff
                        or (parent_stopped is not None and times[0] > parent_stopped)):
                    kernel.CloseHandle(handle)
                    continue
                descendants.append(handle)
                pending.extend((child, times) for child in children.get(pid, ()))
            for handle in reversed(descendants):
                kernel.TerminateProcess(handle, 1)
        finally:
            for handle in descendants:
                kernel.CloseHandle(handle)
    finally:
        kernel.CloseHandle(snapshot)


def spawn_kwargs() -> dict:
    """Hidden-window flags for APIs that need to keep using subprocess.Popen."""
    if os.name != "nt":
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= STARTF_USESHOWWINDOW
    startup.wShowWindow = SW_HIDE
    return {"creationflags": CREATE_NO_WINDOW, "startupinfo": startup}


class JobProcess:
    """Small Popen-compatible owner that closes its Job Object on teardown."""

    def __init__(self, process: subprocess.Popen, job: int | None):
        self._process = process
        self._job = job
        self._cleanup_lock = threading.Lock()
        self._tree_cleaned = False

    def __getattr__(self, name):
        return getattr(self._process, name)

    def _cleanup_tree(self, *, running: bool) -> None:
        with self._cleanup_lock:
            if self._tree_cleaned:
                return
            if self._job is not None:
                self._close_job()
            elif running:
                self._taskkill_tree()
            else:
                _terminate_descendants(self.pid, int(self._process._handle))
            self._tree_cleaned = True

    def poll(self):
        result = self._process.poll()
        if result is not None:
            self._cleanup_tree(running=False)
        return result

    def wait(self, timeout=None):
        result = self._process.wait(timeout=timeout)
        self._cleanup_tree(running=False)
        return result

    def communicate(self, *args, **kwargs):
        try:
            return self._process.communicate(*args, **kwargs)
        finally:
            if self._process.returncode is not None:
                self._cleanup_tree(running=False)

    def _taskkill_tree(self):
        try:
            result = subprocess.run(["taskkill.exe", "/F", "/T", "/PID", str(self.pid)],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, **spawn_kwargs(),
                                    check=False, timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            result = None
        if result is None or result.returncode != 0:
            try:
                self._process.kill()
            except OSError:
                pass
            _terminate_descendants(self.pid, int(self._process._handle))

    def terminate(self):
        if self.poll() is not None:
            return
        try:
            self._process.send_signal(signal.CTRL_BREAK_EVENT)
        except (OSError, ValueError):
            # A hidden process may have no console. Leave forceful cleanup to kill().
            pass

    def kill(self):
        self._cleanup_tree(running=self._process.poll() is None)

    def stop(self, grace_s: float = 0.5) -> bool:
        """Request exit, then force tree cleanup and wait for a limited time."""
        if self.poll() is not None:
            return True
        if grace_s > 0:
            self.terminate()
            try:
                self.wait(timeout=grace_s)
                return True
            except subprocess.TimeoutExpired:
                pass
        self.kill()
        try:
            self.wait(timeout=2)
            return True
        except subprocess.TimeoutExpired:
            _LOG.error("Child process %s did not exit after tree cleanup", self.pid)
            return False

    def _close_job(self):
        handle, self._job = self._job, None
        _close_handle(handle)

    def __del__(self):
        try:
            self._close_job()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.stop():
            for stream in (self.stdin, self.stdout, self.stderr):
                if stream is not None:
                    stream.close()
        elif exc_type is None:
            raise subprocess.TimeoutExpired(self.args, 2)
        return False


def popen(*args, **kwargs):
    """Create a hidden subprocess suspended, assign its kill-on-close job, resume."""
    if os.name != "nt":
        return subprocess.Popen(*args, **kwargs)
    startup = kwargs.pop("startupinfo", None) or subprocess.STARTUPINFO()
    startup.dwFlags |= STARTF_USESHOWWINDOW
    startup.wShowWindow = SW_HIDE
    flags = kwargs.pop("creationflags", 0) | CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | CREATE_SUSPENDED
    process = subprocess.Popen(*args, startupinfo=startup, creationflags=flags, **kwargs)
    job = _create_job()
    if job is not None and _assign_job(job, int(process._handle)):
        assigned = True
    else:
        assigned = False
        _close_handle(job)
        job = None
        _LOG.warning("Unable to assign child process %s to a Job Object; using taskkill fallback", process.pid)
    if not _resume_suspended_process(process.pid):
        if job is not None:
            _close_handle(job)
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise OSError(f"Unable to resume child process {process.pid}")
    if not assigned:
        _LOG.warning("Child process %s resumed outside a Job Object", process.pid)
    return JobProcess(process, job)
