"""Reglas del modo temporal al cerrar la tapa, sin tocar Windows."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import Enum

MIN_MINUTES = 1
MAX_MINUTES = 24 * 60


class Effect(Enum):
    """Qué debe hacer el sistema después de una decisión."""

    OVERRIDE = "override"
    RESTORE = "restore"
    SUSPEND = "suspend"


class Notice(Enum):
    """Aviso para el usuario, independiente del texto que se muestre."""

    ARMED = "armed"
    RESTORED = "restored"
    SUSPENDING = "suspending"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class PowerSnapshot:
    """Valores del plan de energía antes de activar el modo."""

    lid_ac: int
    lid_dc: int
    standby_ac: int
    standby_dc: int
    proc_max_ac: int
    proc_max_dc: int


@dataclass(frozen=True, slots=True)
class Session:
    """Una activación en curso."""

    expires_at: datetime
    lid_closed: bool
    saw_closed: bool
    saved: PowerSnapshot


@dataclass(frozen=True, slots=True)
class AppState:
    """Estado persistido. Sin sesión, cerrar la tapa suspende."""

    session: Session | None = None
    last_hours: float = 2.0
    welcomed: bool = False


@dataclass(frozen=True, slots=True)
class Decision:
    """Nuevo estado y efectos que el controlador debe aplicar, en orden."""

    state: AppState
    effects: tuple[Effect, ...] = ()
    restore: PowerSnapshot | None = None


def duration_hours(hours: int, minutes: int) -> float:
    """Convierte horas y minutos en horas. Entre 1 minuto y 24 horas."""
    total = hours * 60 + minutes
    if total < MIN_MINUTES or total > MAX_MINUTES:
        raise ValueError("duration must be between 1 minute and 24 hours")
    return total / 60


def format_deadline(expires_at: datetime, now: datetime) -> str:
    """Hora local a la que termina el modo. Incluye el día si no es hoy."""
    if expires_at.date() == now.date():
        return expires_at.strftime("%H:%M")
    return expires_at.strftime("%d/%m %H:%M")


def arm(state: AppState, now: datetime, hours: float, snapshot: PowerSnapshot) -> Decision:
    """Empieza o alarga el modo. Una segunda vez conserva la foto original."""
    _check_hours(hours)
    if state.session is None:
        saved = snapshot
        lid_closed = False
        saw_closed = False
    else:
        saved = state.session.saved
        lid_closed = state.session.lid_closed
        saw_closed = state.session.saw_closed
    session = Session(
        expires_at=now + timedelta(hours=hours),
        lid_closed=lid_closed,
        saw_closed=saw_closed,
        saved=saved,
    )
    return Decision(
        state=replace(state, session=session, last_hours=hours),
        effects=(Effect.OVERRIDE,),
    )


def cancel(state: AppState) -> Decision:
    """El usuario desactiva el modo. No suspende: está delante del equipo."""
    if state.session is None:
        return Decision(state)
    return Decision(
        state=replace(state, session=None),
        effects=(Effect.RESTORE,),
        restore=state.session.saved,
    )


def note_lid(state: AppState, *, closed: bool) -> Decision:
    """Registra la tapa. Al abrirla, después de haberla cerrado, termina el modo."""
    session = state.session
    if session is None:
        return Decision(state)
    if closed:
        return Decision(state=replace(state, session=replace(session, lid_closed=True, saw_closed=True)))
    if not session.saw_closed and not session.lid_closed:
        return Decision(state)
    return Decision(
        state=replace(state, session=None),
        effects=(Effect.RESTORE,),
        restore=session.saved,
    )


def tick(state: AppState, now: datetime) -> Decision:
    """Al cumplirse el plazo, restaura. Suspende solo si la tapa sigue cerrada."""
    session = state.session
    if session is None or now < session.expires_at:
        return Decision(state)
    effects: tuple[Effect, ...]
    if session.lid_closed:
        effects = (Effect.RESTORE, Effect.SUSPEND)
    else:
        effects = (Effect.RESTORE,)
    return Decision(
        state=replace(state, session=None),
        effects=effects,
        restore=session.saved,
    )


def reconcile_startup(state: AppState) -> Decision:
    """Un proceso nuevo no hereda el modo. Restaura y no suspende."""
    if state.session is None:
        return Decision(state)
    return Decision(
        state=replace(state, session=None),
        effects=(Effect.RESTORE,),
        restore=state.session.saved,
    )


def _check_hours(hours: float) -> None:
    total = round(hours * 60)
    if total < MIN_MINUTES or total > MAX_MINUTES:
        raise ValueError("duration must be between 1 minute and 24 hours")
