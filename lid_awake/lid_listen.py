"""Escucha el sensor de la tapa con un callback, sin ventana propia.

Una ventana oculta con su bucle de mensajes tiraba el proceso (access violation)
y el icono desaparecía. El callback de Windows y un temporizador bastan.
"""

from __future__ import annotations

import ctypes
import queue
import threading
import uuid
from ctypes import wintypes

LID_GUID = "ba3e0f4d-b817-4094-a2d1-d56379e6a0f3"
PBT_POWERSETTINGCHANGE = 0x8013
DEVICE_NOTIFY_CALLBACK = 0x00000002

POWER_CALLBACK = ctypes.WINFUNCTYPE(
    wintypes.ULONG,
    ctypes.c_void_p,
    wintypes.ULONG,
    ctypes.c_void_p,
)


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


class POWERBROADCAST_SETTING(ctypes.Structure):
    _fields_ = [
        ("PowerSetting", GUID),
        ("DataLength", wintypes.DWORD),
        ("Data", wintypes.BYTE * 1),
    ]


class DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS(ctypes.Structure):
    _fields_ = [
        ("Callback", POWER_CALLBACK),
        ("Context", ctypes.c_void_p),
    ]


def lid_closed_from_bytes(data: bytes) -> bool | None:
    """0 es tapa cerrada, 1 es tapa abierta."""
    if not data:
        return None
    value = int.from_bytes(data[:4], "little") if len(data) >= 4 else data[0]
    if value == 0:
        return True
    if value == 1:
        return False
    return None


def _as_long_ptr(value: int) -> int:
    """Convierte un puntero al rango con signo de LPARAM."""
    value &= 0xFFFFFFFFFFFFFFFF
    if value >= 0x8000000000000000:
        value -= 0x10000000000000000
    return value


class LidListener:
    """Hilo que avisa `on_lid(closed)` y `on_tick()` una vez por segundo."""

    def __init__(self, on_lid, on_tick, log) -> None:
        self._on_lid = on_lid
        self._on_tick = on_tick
        self._log = log
        self.lid_available = False
        self._events: queue.Queue[bool] = queue.Queue()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._callback: POWER_CALLBACK | None = None
        self._params: DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS | None = None
        self._notify_handle = None
        self._user32 = None
        self._start_error: BaseException | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="lid-listener", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=5):
            raise TimeoutError("lid listener did not start")
        if self._start_error is not None:
            raise self._start_error

    def close(self) -> None:
        self._stop.set()
        handle = self._notify_handle
        user32 = self._user32
        if user32 is not None and handle:
            try:
                user32.UnregisterPowerSettingNotification(handle)
            except Exception as exc:
                self._log(f"unregister lid sensor failed: {exc}")
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)

    def _run(self) -> None:
        try:
            self._register()
        except Exception as exc:
            self._start_error = exc
            self._log(f"lid sensor failed: {exc}")
        self._ready.set()
        while not self._stop.wait(1.0):
            self._drain()
            self._safe(self._on_tick)

    def _register(self) -> None:
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32 = self._user32
        user32.RegisterPowerSettingNotification.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(GUID),
            wintypes.DWORD,
        ]
        user32.RegisterPowerSettingNotification.restype = ctypes.c_void_p
        user32.UnregisterPowerSettingNotification.argtypes = [ctypes.c_void_p]
        user32.UnregisterPowerSettingNotification.restype = wintypes.BOOL

        guid = GUID()
        ctypes.memmove(ctypes.byref(guid), uuid.UUID(LID_GUID).bytes_le, ctypes.sizeof(guid))
        self._guid = guid
        self._callback = POWER_CALLBACK(self._on_power)
        params = DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS()
        params.Callback = self._callback
        params.Context = None
        self._params = params
        handle = user32.RegisterPowerSettingNotification(
            ctypes.byref(self._params),
            ctypes.byref(self._guid),
            DEVICE_NOTIFY_CALLBACK,
        )
        self._notify_handle = handle
        self.lid_available = bool(handle)
        if not self.lid_available:
            self._log(f"lid sensor unavailable ({ctypes.get_last_error()})")

    def _on_power(self, _context, notification_type, setting):
        try:
            if notification_type != PBT_POWERSETTINGCHANGE or not setting:
                return 0
            closed = _closed_from_address(setting)
            if closed is not None:
                self._events.put(closed)
        except Exception as exc:
            self._log(f"lid callback failed: {exc}")
        return 0

    def _drain(self) -> None:
        while True:
            try:
                closed = self._events.get_nowait()
            except queue.Empty:
                return
            current = closed
            self._safe(lambda current=current: self._on_lid(current))

    def _safe(self, callback) -> None:
        try:
            callback()
        except Exception as exc:
            self._log(f"lid listener callback failed: {exc}")


def _closed_from_address(address: int) -> bool | None:
    pointer = ctypes.cast(_as_long_ptr(address), ctypes.POINTER(POWERBROADCAST_SETTING))
    setting = pointer.contents
    if setting.DataLength <= 0:
        return None
    raw = ctypes.string_at(ctypes.addressof(setting.Data), setting.DataLength)
    return lid_closed_from_bytes(raw)
