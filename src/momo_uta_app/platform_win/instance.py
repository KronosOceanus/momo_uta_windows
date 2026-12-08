"""Windows named-mutex helper for enforcing one application instance."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

ERROR_ALREADY_EXISTS = 183
DEFAULT_MUTEX_NAME = r"Local\momo-uta-single-instance"


class InstanceMutex:
    """Own the kernel handle for the lifetime of the application."""

    def __init__(self, handle: int):
        self._handle = handle

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle:
            _kernel32().CloseHandle(handle)


def _kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def acquire(name: str = DEFAULT_MUTEX_NAME) -> InstanceMutex | None:
    """Return a held mutex, or None when another instance owns the name."""
    kernel32 = _kernel32()
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return InstanceMutex(handle)
