"""Keep the machine awake, including with a blanked screen (Modern Standby).

Uses PowerCreateRequest(ExecutionRequired) plus SetThreadExecutionState.

Important on S0 / Modern Standby PCs (e.g. this Samsung): SC_MONITORPOWER does
not merely turn the panel off — Kernel-Power event 506 records it as entering
modern standby (`motivo: SC_MONITORPOWER`), which freezes work. Blanking is
done with a black overlay instead, while keeping DisplayRequired so Windows
does not treat the session as idle-for-standby.
"""

from __future__ import annotations

import ctypes
import threading
import time
import tkinter as tk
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

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int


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


class _BlankOverlay:
    """Full-virtual-desktop black window; mouse/key dismisses it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._root: tk.Tk | None = None
        self._thread: threading.Thread | None = None

    def show(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._run,
                name="lid-awake-blank-overlay",
                daemon=True,
            )
            self._thread.start()

    def dismiss(self) -> None:
        with self._lock:
            root = self._root
        if root is None:
            return
        try:
            root.after(0, root.destroy)
        except tk.TclError:
            pass

    def _run(self) -> None:
        root = tk.Tk()
        with self._lock:
            self._root = root
        try:
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.configure(bg="black", cursor="none")
            x = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
            y = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
            width = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) or root.winfo_screenwidth()
            height = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN) or root.winfo_screenheight()
            root.geometry(f"{width}x{height}+{x}+{y}")
            # Ignore the first moments of motion so opening the overlay does not
            # immediately dismiss itself from the residual mouse move.
            armed_at = time.monotonic() + 0.6

            def wake(event: tk.Event | None = None) -> None:
                if event is not None and time.monotonic() < armed_at:
                    kind = str(event.type)
                    if kind in {"6", "Motion"}:
                        return
                root.destroy()

            root.bind("<Any-KeyPress>", wake)
            root.bind("<Button>", wake)
            root.bind("<Motion>", wake)
            root.focus_force()
            root.mainloop()
        finally:
            with self._lock:
                if self._root is root:
                    self._root = None
                self._thread = None


_keeper = _PowerKeeper()
_overlay = _BlankOverlay()


def prevent_sleep(*, keep_display: bool = True) -> None:
    _keeper.hold(keep_display=keep_display)


def allow_sleep() -> None:
    _overlay.dismiss()
    _keeper.release()


def blank_display() -> None:
    """Cover the desktop in black. Do not use SC_MONITORPOWER on Modern Standby."""
    _overlay.show()
