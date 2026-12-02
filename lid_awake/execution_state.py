"""Impide la suspensión con SetThreadExecutionState (tapa abierta)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

# https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-setthreadexecutionstate
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

HWND_BROADCAST = wintypes.HWND(0xFFFF)
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170
MONITOR_OFF = 2

user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = wintypes.LPARAM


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


def blank_display() -> None:
    """Apaga monitores; ratón o tecla los encienden. El sistema puede seguir despierto."""
    user32.SendMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, MONITOR_OFF)
