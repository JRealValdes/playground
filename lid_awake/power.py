"""Lee y escribe la acción de la tapa y el temporizador de suspensión."""

from __future__ import annotations

import ctypes
import subprocess
from ctypes import wintypes

from lid_awake.logic import PowerSnapshot

LID_GUID = "5ca83367-6e45-459f-a27b-476b1d01c936"
STANDBY_GUID = "29f6c1db-86da-48c5-9fdb-f2b67b1f44da"
PROC_MAX_GUID = "bc5038f7-23e0-4960-96da-33abaf5935ec"
CPU_CAP_PERCENT = 80
CREATE_NO_WINDOW = 0x08000000

_AC_MARKERS = ("ac power setting index", "corriente alterna actual")
_DC_MARKERS = ("dc power setting index", "corriente continua actual")
_HEADER_MARKERS = ("power setting guid", "guid de configuración de energía")


def parse_setting_indexes(text: str, guid: str) -> tuple[int, int]:
    """Saca los índices de CA y CC de un volcado de powercfg para un GUID."""
    lines = text.splitlines()
    needle = guid.lower()
    for index, line in enumerate(lines):
        if needle not in line.lower():
            continue
        window: list[str] = []
        for follower in lines[index + 1 : index + 40]:
            if _is_setting_header(follower):
                break
            window.append(follower)
        ac = _index_after(window, _AC_MARKERS)
        dc = _index_after(window, _DC_MARKERS)
        if ac is None or dc is None:
            continue
        return ac, dc
    raise ValueError(f"power setting {guid} not found")


def read_snapshot() -> PowerSnapshot:
    text = _run(["/qh", "SCHEME_CURRENT"])
    lid_ac, lid_dc = parse_setting_indexes(text, LID_GUID)
    standby_ac, standby_dc = parse_setting_indexes(text, STANDBY_GUID)
    proc_max_ac, proc_max_dc = parse_setting_indexes(text, PROC_MAX_GUID)
    return PowerSnapshot(
        lid_ac=lid_ac,
        lid_dc=lid_dc,
        standby_ac=standby_ac,
        standby_dc=standby_dc,
        proc_max_ac=proc_max_ac,
        proc_max_dc=proc_max_dc,
    )


def apply_snapshot(snapshot: PowerSnapshot) -> None:
    _set_lid(snapshot.lid_ac, snapshot.lid_dc)
    _set_standby(snapshot.standby_ac, snapshot.standby_dc)
    _set_proc_max(snapshot.proc_max_ac, snapshot.proc_max_dc)
    _activate()


def apply_override() -> None:
    """Tapa cerrada: no suspender; baja picos de calor limitando CPU temporalmente."""
    _set_lid(0, 0)
    _set_standby(0, 0)
    _set_proc_max(CPU_CAP_PERCENT, CPU_CAP_PERCENT)
    _activate()


def suspend_system() -> None:
    library = ctypes.WinDLL("powrprof", use_last_error=True)
    set_suspend = library.SetSuspendState
    set_suspend.argtypes = [wintypes.BOOL, wintypes.BOOL, wintypes.BOOL]
    set_suspend.restype = wintypes.BOOL
    if not set_suspend(False, True, False):
        error = ctypes.get_last_error()
        raise OSError(error or 1, "SetSuspendState failed")


def _set_lid(ac_value: int, dc_value: int) -> None:
    _set("setacvalueindex", "SUB_BUTTONS", "LIDACTION", ac_value)
    _set("setdcvalueindex", "SUB_BUTTONS", "LIDACTION", dc_value)


def _set_standby(ac_seconds: int, dc_seconds: int) -> None:
    _set("setacvalueindex", "SUB_SLEEP", "STANDBYIDLE", ac_seconds)
    _set("setdcvalueindex", "SUB_SLEEP", "STANDBYIDLE", dc_seconds)


def _set_proc_max(ac_percent: int, dc_percent: int) -> None:
    _set("setacvalueindex", "SUB_PROCESSOR", "PROCTHROTTLEMAX", ac_percent)
    _set("setdcvalueindex", "SUB_PROCESSOR", "PROCTHROTTLEMAX", dc_percent)


def _set(command: str, subgroup: str, setting: str, value: int) -> None:
    _run([f"/{command}", "SCHEME_CURRENT", subgroup, setting, str(value)])


def _activate() -> None:
    _run(["/setactive", "SCHEME_CURRENT"])


def _run(args: list[str]) -> str:
    completed = subprocess.run(
        ["powercfg", *args],
        check=False,
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    )
    stdout = _decode(completed.stdout)
    stderr = _decode(completed.stderr)
    if completed.returncode != 0:
        detail = (stderr or stdout).strip()
        raise OSError(completed.returncode, detail or "powercfg failed")
    return stdout


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:200]:
        return data.decode("utf-16-le", errors="replace")
    return data.decode("utf-8", errors="replace")


def _is_setting_header(line: str) -> bool:
    lowered = line.lower()
    return any(marker in lowered for marker in _HEADER_MARKERS)


def _index_after(lines: list[str], markers: tuple[str, ...]) -> int | None:
    for line in lines:
        lowered = line.lower()
        if not any(marker in lowered for marker in markers):
            continue
        _, _, raw = line.partition(":")
        token = raw.strip().split()[0]
        return int(token, 0)
    return None
