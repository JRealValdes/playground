"""Impide la suspensión con SetThreadExecutionState (tapa abierta)."""

from __future__ import annotations

import ctypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-setthreadexecutionstate
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def prevent_sleep(*, keep_display: bool = True) -> None:
    flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    if keep_display:
        flags |= ES_DISPLAY_REQUIRED
    previous = kernel32.SetThreadExecutionState(flags)
    if previous == 0:
        raise OSError(ctypes.get_last_error() or 1, "SetThreadExecutionState failed")


def allow_sleep() -> None:
    previous = kernel32.SetThreadExecutionState(ES_CONTINUOUS)
    if previous == 0:
        raise OSError(ctypes.get_last_error() or 1, "SetThreadExecutionState failed")
