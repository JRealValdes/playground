"""Aplica las decisiones sobre el plan de energía, en un orden que se puede deshacer."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime

from lid_awake.logic import (
    AppState,
    Effect,
    Notice,
    PowerSnapshot,
    arm,
    cancel,
    note_lid,
    reconcile_startup,
    tick,
)

Now = Callable[[], datetime]
ReadSnapshot = Callable[[], PowerSnapshot]
ApplyOverride = Callable[[], None]
ApplySnapshot = Callable[[PowerSnapshot], None]
Suspend = Callable[[], None]
SaveState = Callable[[AppState], None]


class Controller:
    """Traduce clics, la tapa y el reloj en cambios del plan de energía."""

    def __init__(
        self,
        state: AppState,
        *,
        now: Now,
        read_snapshot: ReadSnapshot,
        apply_override: ApplyOverride,
        apply_snapshot: ApplySnapshot,
        suspend: Suspend,
        save: SaveState,
    ) -> None:
        self.state = state
        self.last_error: str | None = None
        self._now = now
        self._read_snapshot = read_snapshot
        self._apply_override = apply_override
        self._apply_snapshot = apply_snapshot
        self._suspend = suspend
        self._save = save
        self._lock = threading.Lock()
        self._recovered = False

    def snapshot(self) -> AppState:
        with self._lock:
            return self.state

    def recover_startup(self) -> Notice | None:
        """Si el proceso anterior murió a medias, devuelve el plan guardado."""
        with self._lock:
            return self._recover_unlocked()

    def mark_welcomed(self) -> None:
        with self._lock:
            if self.state.welcomed:
                return
            self.state = replace(self.state, welcomed=True)
            self._save(self.state)

    def arm(self, hours: float) -> Notice:
        with self._lock:
            if not self._recovered:
                notice = self._recover_unlocked()
                if notice == Notice.FAILED or not self._recovered:
                    return Notice.FAILED
            previous = self.state
            baseline = previous.session.saved if previous.session is not None else self._read_snapshot()
            try:
                decision = arm(previous, self._now(), hours, baseline)
            except ValueError as exc:
                self.last_error = str(exc)
                return Notice.FAILED
            self._save(decision.state)
            try:
                self._apply_override()
            except Exception as exc:
                self.last_error = str(exc)
                self._save(previous)
                try:
                    if previous.session is None:
                        self._apply_snapshot(baseline)
                    else:
                        self._apply_override()
                except Exception as rollback_exc:
                    self.last_error = f"{exc}; rollback: {rollback_exc}"
                return Notice.FAILED
            self.state = decision.state
            return Notice.ARMED

    def cancel(self) -> Notice | None:
        with self._lock:
            return self._restore_only(cancel(self.state))

    def on_lid(self, *, closed: bool) -> Notice | None:
        with self._lock:
            if not self._recovered:
                return None
            return self._restore_only(note_lid(self.state, closed=closed))

    def tick(self) -> Notice | None:
        with self._lock:
            if not self._recovered:
                return self._recover_unlocked()
            decision = tick(self.state, self._now())
            if Effect.RESTORE not in decision.effects:
                return None
            try:
                self._apply_snapshot(decision.restore)  # type: ignore[arg-type]
                self._save(decision.state)
            except Exception as exc:
                self.last_error = str(exc)
                return Notice.FAILED
            self.state = decision.state
            if Effect.SUSPEND in decision.effects:
                return Notice.SUSPENDING
            return Notice.RESTORED

    def suspend_now(self) -> None:
        """Suspende después de avisar. El plan de energía ya está restaurado."""
        with self._lock:
            self._suspend()

    def _recover_unlocked(self) -> Notice | None:
        decision = reconcile_startup(self.state)
        if Effect.RESTORE not in decision.effects:
            self._recovered = True
            return None
        try:
            self._apply_snapshot(decision.restore)  # type: ignore[arg-type]
            self._save(decision.state)
        except Exception as exc:
            self.last_error = str(exc)
            return Notice.FAILED
        self.state = decision.state
        self._recovered = True
        return Notice.RESTORED

    def _restore_only(self, decision) -> Notice | None:
        if Effect.RESTORE not in decision.effects:
            self.state = decision.state
            return None
        if Effect.SUSPEND in decision.effects:
            raise RuntimeError("this path never suspends")
        try:
            self._apply_snapshot(decision.restore)
            self._save(decision.state)
        except Exception as exc:
            self.last_error = str(exc)
            return Notice.FAILED
        self.state = decision.state
        return Notice.RESTORED
