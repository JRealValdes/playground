"""Aplica las decisiones sobre el plan de energía o el estado de ejecución."""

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
    SessionKind,
    arm,
    arm_awake,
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
HoldAwake = Callable[[bool], None]
ReleaseAwake = Callable[[], None]
BlankDisplay = Callable[[], None]


class Controller:
    """Traduce clics, la tapa y el reloj en cambios del plan de energía o keep-awake."""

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
        hold_awake: HoldAwake,
        release_awake: ReleaseAwake,
        blank_display: BlankDisplay,
    ) -> None:
        self.state = state
        self.last_error: str | None = None
        self._now = now
        self._read_snapshot = read_snapshot
        self._apply_override = apply_override
        self._apply_snapshot = apply_snapshot
        self._suspend = suspend
        self._save = save
        self._hold_awake = hold_awake
        self._release_awake = release_awake
        self._blank_display = blank_display
        self._lock = threading.Lock()
        self._recovered = False

    def snapshot(self) -> AppState:
        with self._lock:
            return self.state

    def recover_startup(self) -> Notice | None:
        """Si el proceso anterior murió a medias, limpia el modo heredado."""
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
            if previous.session is not None and previous.session.kind is SessionKind.AWAKE:
                try:
                    self._release_awake()
                except Exception as exc:
                    self.last_error = str(exc)
                    return Notice.FAILED
            baseline = (
                previous.session.saved
                if previous.session is not None and previous.session.kind is SessionKind.LID
                else self._read_snapshot()
            )
            assert baseline is not None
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
                    elif previous.session.kind is SessionKind.LID:
                        self._apply_override()
                    else:
                        self._apply_hold(previous.session.blank_display)
                except Exception as rollback_exc:
                    self.last_error = f"{exc}; rollback: {rollback_exc}"
                return Notice.FAILED
            self.state = decision.state
            return Notice.ARMED

    def arm_awake(self, hours: float, *, blank_display: bool = False) -> Notice:
        with self._lock:
            if not self._recovered:
                notice = self._recover_unlocked()
                if notice == Notice.FAILED or not self._recovered:
                    return Notice.FAILED
            previous = self.state
            if previous.session is not None and previous.session.kind is SessionKind.LID:
                try:
                    assert previous.session.saved is not None
                    self._apply_snapshot(previous.session.saved)
                except Exception as exc:
                    self.last_error = str(exc)
                    return Notice.FAILED
            try:
                decision = arm_awake(
                    previous,
                    self._now(),
                    hours,
                    blank_display=blank_display,
                )
            except ValueError as exc:
                self.last_error = str(exc)
                return Notice.FAILED
            self._save(decision.state)
            try:
                self._apply_hold(blank_display)
            except Exception as exc:
                self.last_error = str(exc)
                self._save(previous)
                if previous.session is not None and previous.session.kind is SessionKind.LID:
                    try:
                        self._apply_override()
                    except Exception as rollback_exc:
                        self.last_error = f"{exc}; rollback: {rollback_exc}"
                return Notice.FAILED
            self.state = decision.state
            return Notice.ARMED

    def cancel(self) -> Notice | None:
        with self._lock:
            return self._apply_decision(cancel(self.state))

    def on_lid(self, *, closed: bool) -> Notice | None:
        with self._lock:
            if not self._recovered:
                return None
            return self._apply_decision(note_lid(self.state, closed=closed))

    def tick(self) -> Notice | None:
        with self._lock:
            if not self._recovered:
                return self._recover_unlocked()
            session = self.state.session
            if session is not None and session.kind is SessionKind.AWAKE and self._now() < session.expires_at:
                try:
                    # Always keep DisplayRequired. Blanking is a visual overlay;
                    # SC_MONITORPOWER would enter Modern Standby on S0 PCs.
                    self._hold_awake(True)
                except Exception as exc:
                    self.last_error = str(exc)
                    return Notice.FAILED
                return None
            decision = tick(self.state, self._now())
            if not decision.effects:
                return None
            return self._finish_decision(decision)

    def suspend_now(self) -> None:
        """Suspende después de avisar. El plan de energía ya está restaurado."""
        with self._lock:
            self._suspend()

    def _apply_hold(self, blank_display: bool) -> None:
        self._hold_awake(True)
        if blank_display:
            self._blank_display()

    def _recover_unlocked(self) -> Notice | None:
        decision = reconcile_startup(self.state)
        if not decision.effects:
            self._recovered = True
            return None
        notice = self._finish_decision(decision)
        self._recovered = notice is not Notice.FAILED
        return notice

    def _apply_decision(self, decision) -> Notice | None:
        if not decision.effects:
            self.state = decision.state
            return None
        if Effect.SUSPEND in decision.effects:
            raise RuntimeError("this path never suspends")
        return self._finish_decision(decision)

    def _finish_decision(self, decision) -> Notice | None:
        try:
            for effect in decision.effects:
                if effect is Effect.RESTORE:
                    assert decision.restore is not None
                    self._apply_snapshot(decision.restore)
                elif effect is Effect.RELEASE_AWAKE:
                    self._release_awake()
                elif effect is Effect.SUSPEND:
                    continue
                elif effect is Effect.OVERRIDE:
                    self._apply_override()
                elif effect is Effect.HOLD_AWAKE:
                    session = decision.state.session
                    blank = False if session is None else session.blank_display
                    self._apply_hold(blank)
            self._save(decision.state)
        except Exception as exc:
            self.last_error = str(exc)
            return Notice.FAILED
        self.state = decision.state
        if Effect.SUSPEND in decision.effects:
            return Notice.SUSPENDING
        if Effect.RESTORE in decision.effects or Effect.RELEASE_AWAKE in decision.effects:
            return Notice.RESTORED
        return None
