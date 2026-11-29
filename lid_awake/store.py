"""Estado en disco. La sesión se guarda antes de cambiar el plan de energía."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from lid_awake.logic import AppState, PowerSnapshot, Session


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
        session = {
            "expires_at": current.expires_at.isoformat(),
            "lid_closed": current.lid_closed,
            "saw_closed": current.saw_closed,
            "saved": {
                "lid_ac": current.saved.lid_ac,
                "lid_dc": current.saved.lid_dc,
                "standby_ac": current.saved.standby_ac,
                "standby_dc": current.saved.standby_dc,
                "proc_max_ac": current.saved.proc_max_ac,
                "proc_max_dc": current.saved.proc_max_dc,
            },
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
        saved = raw_session["saved"]
        session = Session(
            expires_at=datetime.fromisoformat(raw_session["expires_at"]),
            lid_closed=bool(raw_session["lid_closed"]),
            saw_closed=bool(raw_session["saw_closed"]),
            saved=PowerSnapshot(
                lid_ac=int(saved["lid_ac"]),
                lid_dc=int(saved["lid_dc"]),
                standby_ac=int(saved["standby_ac"]),
                standby_dc=int(saved["standby_dc"]),
                proc_max_ac=int(saved.get("proc_max_ac", 100)),
                proc_max_dc=int(saved.get("proc_max_dc", 100)),
            ),
        )
    return AppState(
        session=session,
        last_hours=float(data.get("last_hours", 2.0)),
        welcomed=bool(data.get("welcomed", False)),
    )
