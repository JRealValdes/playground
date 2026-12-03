"""Keep the machine awake, including with the display off (Modern Standby).

Uses PowerCreateRequest(ExecutionRequired) plus SetThreadExecutionState.
ExecutionRequired is what stops connected standby when the screen is blank.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

# https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-setthreadexecutionstate
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
ES_AWAYMODE_REQUIRED = 0x00000040

# POWER_REQUEST_TYPE
PowerRequestDisplayRequired = 0
PowerRequestSystemRequired = 1
PowerRequestAwayModeRequired = 2
PowerRequestExecutionRequired = 3

POWER_REQUEST_CONTEXT_VERSION = 0
POWER_REQUEST_CONTEXT_SIMPLE_STRING = 0x1

HWND_BROADCAST = wintypes.HWND(0xFFFF)
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170
MONITOR_OFF = 2

user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = wintypes.LPARAM


class REASON_CONTEXT(ctypes.Structure):
    _fields_ = [
        ("Version", wintypes.ULONG),
        ("Flags", wintypes.DWORD),
        ("SimpleReasonString", wintypes.LPWSTR),
    ]


kernel32.PowerCreateRequest.argtypes = [ctypes.POINTER(REASON_CONTEXT)]
kernel32.PowerCreateRequest.restype = wintypes.HANDLE
kernel32.PowerSetRequest.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.PowerSetRequest.restype = wintypes.BOOL
kernel32.PowerClearRequest.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.PowerClearRequest.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


def execution_state_flags(*, keep_display: bool) -> int:
    """Flags for SetThreadExecutionState."""
    flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    if keep_display:
        flags |= ES_DISPLAY_REQUIRED
    else:
        # Helps media-style “screen off, still working” on some firmwares.
        flags |= ES_AWAYMODE_REQUIRED
    return flags


def power_request_types(*, keep_display: bool) -> frozenset[int]:
    """Power request types that must stay set while we hold awake."""
    types = {PowerRequestSystemRequired, PowerRequestExecutionRequired}
    if keep_display:
        types.add(PowerRequestDisplayRequired)
    else:
        types.add(PowerRequestAwayModeRequired)
    return frozenset(types)


class _PowerKeeper:
    """Process-wide power requests; safe to refresh from the tray tick thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._handle: int | None = None
        self._active: set[int] = set()
        # Must stay alive for the lifetime of the request handle.
        self._reason_text = ctypes.create_unicode_buffer("LidAwake keep-awake")

    def hold(self, *, keep_display: bool) -> None:
        with self._lock:
            self._ensure_handle()
            wanted = set(power_request_types(keep_display=keep_display))
            for request_type in self._active - wanted:
                self._clear(request_type)
            for request_type in wanted - self._active:
                self._set(request_type)
            self._active = wanted
            previous = kernel32.SetThreadExecutionState(execution_state_flags(keep_display=keep_display))
            if previous == 0:
                raise OSError(ctypes.get_last_error() or 1, "SetThreadExecutionState failed")

    def release(self) -> None:
        with self._lock:
            if self._handle is not None:
                for request_type in list(self._active):
                    self._clear(request_type)
                self._active.clear()
                handle = self._handle
                self._handle = None
                if not kernel32.CloseHandle(handle):
                    raise OSError(ctypes.get_last_error() or 1, "CloseHandle failed")
            previous = kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            if previous == 0:
                raise OSError(ctypes.get_last_error() or 1, "SetThreadExecutionState failed")

    def _ensure_handle(self) -> None:
        if self._handle is not None:
            return
        context = REASON_CONTEXT()
        context.Version = POWER_REQUEST_CONTEXT_VERSION
        context.Flags = POWER_REQUEST_CONTEXT_SIMPLE_STRING
        context.SimpleReasonString = ctypes.cast(self._reason_text, wintypes.LPWSTR)
        handle = kernel32.PowerCreateRequest(ctypes.byref(context))
        if not handle:
            raise OSError(ctypes.get_last_error() or 1, "PowerCreateRequest failed")
        self._handle = int(handle)

    def _set(self, request_type: int) -> None:
        assert self._handle is not None
        if not kernel32.PowerSetRequest(self._handle, request_type):
            raise OSError(ctypes.get_last_error() or 1, f"PowerSetRequest({request_type}) failed")

    def _clear(self, request_type: int) -> None:
        assert self._handle is not None
        if not kernel32.PowerClearRequest(self._handle, request_type):
            raise OSError(ctypes.get_last_error() or 1, f"PowerClearRequest({request_type}) failed")
        self._active.discard(request_type)


_keeper = _PowerKeeper()


def prevent_sleep(*, keep_display: bool = True) -> None:
    _keeper.hold(keep_display=keep_display)


def allow_sleep() -> None:
    _keeper.release()


def blank_display() -> None:
    """Turn monitors off; mouse/keyboard turn them on. System can keep running."""
    user32.SendMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, MONITOR_OFF)
