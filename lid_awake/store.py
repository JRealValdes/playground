"""Estado en disco. La sesión se guarda antes de cambiar el plan de energía."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from lid_awake.logic import AppState, PowerSnapshot, Session, SessionKind


def load_state(path: Path) -> AppState:
    if not path.exists():
        return AppState()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError(f"unreadable state file: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("state file is not an object")
    return state_from_dict(data)


def save_state(path: Path, state: AppState) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state_to_dict(state), indent=2)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(payload + "\n", encoding="utf-8")
    temporary.replace(path)


def state_to_dict(state: AppState) -> dict:
    session = None
    if state.session is not None:
        current = state.session
        saved = None
        if current.saved is not None:
            saved = {
                "lid_ac": current.saved.lid_ac,
                "lid_dc": current.saved.lid_dc,
                "standby_ac": current.saved.standby_ac,
                "standby_dc": current.saved.standby_dc,
                "proc_max_ac": current.saved.proc_max_ac,
                "proc_max_dc": current.saved.proc_max_dc,
            }
        session = {
            "kind": current.kind.value,
            "expires_at": current.expires_at.isoformat(),
            "lid_closed": current.lid_closed,
            "saw_closed": current.saw_closed,
            "blank_display": current.blank_display,
            "saved": saved,
        }
    return {
        "last_hours": state.last_hours,
        "welcomed": state.welcomed,
        "session": session,
    }


def state_from_dict(data: dict) -> AppState:
    raw_session = data.get("session")
    session = None
    if raw_session is not None:
        if not isinstance(raw_session, dict):
            raise ValueError("session is not an object")
        kind = SessionKind(raw_session.get("kind", SessionKind.LID.value))
        raw_saved = raw_session.get("saved")
        saved = None
        if raw_saved is not None:
            saved = PowerSnapshot(
                lid_ac=int(raw_saved["lid_ac"]),
                lid_dc=int(raw_saved["lid_dc"]),
                standby_ac=int(raw_saved["standby_ac"]),
                standby_dc=int(raw_saved["standby_dc"]),
                proc_max_ac=int(raw_saved.get("proc_max_ac", 100)),
                proc_max_dc=int(raw_saved.get("proc_max_dc", 100)),
            )
        if kind is SessionKind.LID and saved is None:
            raise ValueError("lid session is missing saved power snapshot")
        session = Session(
            expires_at=datetime.fromisoformat(raw_session["expires_at"]),
            lid_closed=bool(raw_session["lid_closed"]),
            saw_closed=bool(raw_session["saw_closed"]),
            saved=saved,
            kind=kind,
            blank_display=bool(raw_session.get("blank_display", False)),
        )
    return AppState(
        session=session,
        last_hours=float(data.get("last_hours", 2.0)),
        welcomed=bool(data.get("welcomed", False)),
    )
