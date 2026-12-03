from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from lid_awake.app import hidden_launch_script
from lid_awake.controller import Controller
from lid_awake.execution_state import (
    ES_AWAYMODE_REQUIRED,
    ES_DISPLAY_REQUIRED,
    PowerRequestAwayModeRequired,
    PowerRequestDisplayRequired,
    PowerRequestExecutionRequired,
    PowerRequestSystemRequired,
    execution_state_flags,
    power_request_types,
)
from lid_awake.lid_listen import lid_closed_from_bytes
from lid_awake.logic import (
    AppState,
    Effect,
    Notice,
    PowerSnapshot,
    Session,
    SessionKind,
    arm,
    arm_awake,
    duration_hours,
    format_deadline,
    note_lid,
    tick,
)
from lid_awake.power import PROC_MAX_GUID, STANDBY_GUID, parse_setting_indexes
from lid_awake.store import load_state, save_state

NOW = datetime(2026, 11, 28, 13, 0, tzinfo=timezone(timedelta(hours=1)))
SAVED = PowerSnapshot(lid_ac=1, lid_dc=1, standby_ac=300, standby_dc=180, proc_max_ac=100, proc_max_dc=100)


class Recorder:
    def __init__(self) -> None:
        self.calls: list[object] = []
        self.saved: list[AppState] = []
        self.snapshot = SAVED
        self.fail_override = False
        self.fail_hold = False

    def read_snapshot(self) -> PowerSnapshot:
        self.calls.append("read")
        return self.snapshot

    def apply_override(self) -> None:
        self.calls.append("override")
        if self.fail_override:
            raise OSError("boom")

    def apply_snapshot(self, snapshot: PowerSnapshot) -> None:
        self.calls.append(("restore", snapshot))

    def suspend(self) -> None:
        self.calls.append("suspend")

    def hold_awake(self, keep_display: bool = True) -> None:
        self.calls.append(("hold", keep_display))
        if self.fail_hold:
            raise OSError("hold boom")

    def release_awake(self) -> None:
        self.calls.append("release")

    def blank_display(self) -> None:
        self.calls.append("blank")

    def save(self, state: AppState) -> None:
        self.saved.append(state)
        self.calls.append("save")


def make(state: AppState | None = None) -> tuple[Controller, Recorder, list[datetime]]:
    recorder = Recorder()
    times = [NOW]

    controller = Controller(
        state or AppState(),
        now=lambda: times[0],
        read_snapshot=recorder.read_snapshot,
        apply_override=recorder.apply_override,
        apply_snapshot=recorder.apply_snapshot,
        suspend=recorder.suspend,
        save=recorder.save,
        hold_awake=recorder.hold_awake,
        release_awake=recorder.release_awake,
        blank_display=recorder.blank_display,
    )
    return controller, recorder, times


def test_hidden_launch_has_no_console_window() -> None:
    script = hidden_launch_script(
        Path(r"C:\Program Files\Python\python.exe"),
        Path(r"C:\work\playground"),
    )
    assert ', 0, False' in script
    assert '""C:\\Program Files\\Python\\python.exe""' in script
    assert 'pythonw' not in script


def test_duration_bounds() -> None:
    assert duration_hours(0, 1) == pytest.approx(1 / 60)
    assert duration_hours(24, 0) == 24
    with pytest.raises(ValueError):
        duration_hours(0, 0)
    with pytest.raises(ValueError):
        duration_hours(24, 1)


def test_deadline_shows_the_day_after_midnight() -> None:
    later = NOW + timedelta(hours=2)
    assert format_deadline(later, NOW) == "15:00"
    tomorrow = NOW + timedelta(hours=12)
    assert format_deadline(tomorrow, NOW) == "29/11 01:00"


def test_arm_saves_the_original_plan_before_changing_it() -> None:
    controller, recorder, _times = make()

    assert controller.arm(2) is Notice.ARMED

    assert recorder.calls.index("save") < recorder.calls.index("override")
    assert controller.state.session is not None
    assert controller.state.session.saved == SAVED
    assert controller.state.session.expires_at == NOW + timedelta(hours=2)
    assert controller.state.last_hours == 2


def test_failed_arm_rolls_back_and_leaves_sleep_on_lid_close() -> None:
    controller, recorder, _times = make()
    recorder.fail_override = True

    assert controller.arm(1) is Notice.FAILED

    assert controller.state.session is None
    assert ("restore", SAVED) in recorder.calls
    assert recorder.calls[-1] == ("restore", SAVED)


def test_rearm_keeps_the_original_snapshot() -> None:
    controller, recorder, times = make()
    controller.arm(1)
    recorder.snapshot = PowerSnapshot(0, 0, 0, 0, 80, 80)
    recorder.calls.clear()
    times[0] = NOW + timedelta(minutes=10)

    assert controller.arm(4) is Notice.ARMED

    assert "read" not in recorder.calls
    session = controller.state.session
    assert session is not None
    assert session.saved == SAVED
    assert session.expires_at == times[0] + timedelta(hours=4)


def test_opening_the_lid_after_a_close_restores_without_suspending() -> None:
    controller, recorder, _times = make()
    controller.arm(2)
    recorder.calls.clear()

    assert controller.on_lid(closed=True) is None
    assert controller.state.session is not None
    assert controller.on_lid(closed=False) is Notice.RESTORED

    assert controller.state.session is None
    assert ("restore", SAVED) in recorder.calls
    assert "suspend" not in recorder.calls


def test_an_open_event_before_any_close_does_not_cancel_the_mode() -> None:
    controller, _recorder, _times = make()
    controller.arm(2)

    assert controller.on_lid(closed=False) is None
    assert controller.state.session is not None


def test_expiry_with_the_lid_open_restores_without_suspending() -> None:
    controller, recorder, times = make()
    controller.arm(1)
    times[0] = NOW + timedelta(hours=1)
    recorder.calls.clear()

    assert controller.tick() is Notice.RESTORED

    assert controller.state.session is None
    assert "suspend" not in recorder.calls


def test_expiry_with_the_lid_closed_restores_then_suspends() -> None:
    controller, recorder, times = make()
    controller.arm(1)
    controller.on_lid(closed=True)
    times[0] = NOW + timedelta(hours=1)
    recorder.calls.clear()

    assert controller.tick() is Notice.SUSPENDING
    assert controller.state.session is None
    assert recorder.calls == [("restore", SAVED), "save"]

    controller.suspend_now()
    assert recorder.calls[-1] == "suspend"


def test_tick_before_expiry_does_nothing() -> None:
    controller, recorder, times = make()
    controller.arm(1)
    recorder.calls.clear()
    times[0] = NOW + timedelta(minutes=59)

    assert controller.tick() is None
    assert controller.state.session is not None
    assert recorder.calls == []


def test_startup_restores_a_leftover_session_and_does_not_suspend() -> None:
    leftover = AppState(
        session=Session(
            expires_at=NOW + timedelta(minutes=30),
            lid_closed=True,
            saw_closed=True,
            saved=SAVED,
        )
    )
    controller, recorder, _times = make(leftover)

    assert controller.recover_startup() is Notice.RESTORED

    assert controller.state.session is None
    assert recorder.calls == [("restore", SAVED), "save"]


def test_startup_without_a_session_does_not_touch_power() -> None:
    controller, recorder, _times = make()

    assert controller.recover_startup() is None
    assert recorder.calls == []


def test_cancel_restores_without_suspending() -> None:
    controller, recorder, _times = make()
    controller.arm(2)
    recorder.calls.clear()

    assert controller.cancel() is Notice.RESTORED
    assert controller.state.session is None
    assert "suspend" not in recorder.calls


def test_snapshot_survives_a_restart(tmp_path) -> None:
    path = tmp_path / "state.json"
    armed = arm(AppState(), NOW, 2, SAVED).state
    save_state(path, armed)

    controller, recorder, _times = make(load_state(path))
    assert controller.recover_startup() is Notice.RESTORED
    assert ("restore", SAVED) in recorder.calls


def test_lid_bytes() -> None:
    assert lid_closed_from_bytes((0).to_bytes(4, "little")) is True
    assert lid_closed_from_bytes((1).to_bytes(4, "little")) is False
    assert lid_closed_from_bytes(b"") is None


def test_pointer_sized_params_fit_in_lparam() -> None:
    from lid_awake.lid_listen import _as_long_ptr

    assert _as_long_ptr(5) == 5
    assert _as_long_ptr(0xFFFFFFFFFFFFFFFF) == -1
    assert _as_long_ptr(-1) == -1


def test_power_parser_stops_at_the_next_setting() -> None:
    text = """
    GUID de configuración de energía: 5ca83367-6e45-459f-a27b-476b1d01c936  (Acción al cerrar la tapa)
      Índice de configuración de corriente alterna actual: 0x00000001
      Índice de configuración de corriente continua actual: 0x00000001
    GUID de configuración de energía: 7648efa3-dd9c-4e3e-b566-50f929386280  (botón)
      Índice de configuración de corriente alterna actual: 0x00000003
      Índice de configuración de corriente continua actual: 0x00000003
    Power Setting GUID: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da  (Sleep after)
      Current AC Power Setting Index: 0x0000012c
      Current DC Power Setting Index: 0x000000b4
    GUID de configuración de energía: bc5038f7-23e0-4960-96da-33abaf5935ec  (Estado máximo del procesador)
      Índice de configuración de corriente alterna actual: 0x00000064
      Índice de configuración de corriente continua actual: 0x00000064
    """
    assert parse_setting_indexes(text, "5ca83367-6e45-459f-a27b-476b1d01c936") == (1, 1)
    assert parse_setting_indexes(text, STANDBY_GUID) == (300, 180)
    assert parse_setting_indexes(text, PROC_MAX_GUID) == (100, 100)


def test_closing_then_opening_before_expiry_does_not_suspend_later() -> None:
    state = arm(AppState(), NOW, 1, SAVED).state
    state = note_lid(state, closed=True).state
    decision = note_lid(state, closed=False)
    assert decision.restore == SAVED
    later = tick(decision.state, NOW + timedelta(hours=2))
    assert later.effects == ()


def test_arm_awake_holds_without_touching_power() -> None:
    controller, recorder, _times = make()

    assert controller.arm_awake(2) is Notice.ARMED

    assert controller.state.session is not None
    assert controller.state.session.kind is SessionKind.AWAKE
    assert controller.state.session.saved is None
    assert "override" not in recorder.calls
    assert ("hold", True) in recorder.calls
    assert "blank" not in recorder.calls


def test_awake_tick_before_expiry_refreshes_hold() -> None:
    controller, recorder, times = make()
    controller.arm_awake(1)
    recorder.calls.clear()
    times[0] = NOW + timedelta(minutes=30)

    assert controller.tick() is None
    assert controller.state.session is not None
    assert recorder.calls == [("hold", True)]


def test_awake_expiry_releases_without_suspend() -> None:
    controller, recorder, times = make()
    controller.arm_awake(1)
    times[0] = NOW + timedelta(hours=1)
    recorder.calls.clear()

    assert controller.tick() is Notice.RESTORED
    assert controller.state.session is None
    assert recorder.calls == ["release", "save"]
    assert "suspend" not in recorder.calls


def test_lid_events_are_ignored_during_awake_mode() -> None:
    controller, recorder, _times = make()
    controller.arm_awake(2)
    recorder.calls.clear()

    assert controller.on_lid(closed=True) is None
    assert controller.on_lid(closed=False) is None
    assert controller.state.session is not None
    assert controller.state.session.kind is SessionKind.AWAKE
    assert recorder.calls == []


def test_switching_from_lid_to_awake_restores_power_first() -> None:
    controller, recorder, _times = make()
    controller.arm(1)
    recorder.calls.clear()

    assert controller.arm_awake(2) is Notice.ARMED
    assert recorder.calls[0] == ("restore", SAVED)
    assert ("hold", True) in recorder.calls
    assert controller.state.session is not None
    assert controller.state.session.kind is SessionKind.AWAKE


def test_switching_from_awake_to_lid_releases_then_overrides() -> None:
    controller, recorder, _times = make()
    controller.arm_awake(1)
    recorder.calls.clear()

    assert controller.arm(2) is Notice.ARMED
    assert recorder.calls[0] == "release"
    assert "override" in recorder.calls
    assert controller.state.session is not None
    assert controller.state.session.kind is SessionKind.LID


def test_startup_clears_leftover_awake_without_power_restore() -> None:
    leftover = AppState(
        session=Session(
            expires_at=NOW + timedelta(minutes=30),
            lid_closed=False,
            saw_closed=False,
            saved=None,
            kind=SessionKind.AWAKE,
        )
    )
    controller, recorder, _times = make(leftover)

    assert controller.recover_startup() is Notice.RESTORED
    assert controller.state.session is None
    assert recorder.calls == ["release", "save"]


def test_arm_awake_decision_effect() -> None:
    decision = arm_awake(AppState(), NOW, 3)
    assert decision.effects == (Effect.HOLD_AWAKE,)
    assert decision.state.session is not None
    assert decision.state.session.kind is SessionKind.AWAKE
    assert decision.state.session.blank_display is False


def test_arm_awake_with_blank_display() -> None:
    controller, recorder, _times = make()

    assert controller.arm_awake(2, blank_display=True) is Notice.ARMED

    assert controller.state.session is not None
    assert controller.state.session.blank_display is True
    # Display stays required; blanking is an overlay (SC_MONITORPOWER = Modern Standby).
    assert ("hold", True) in recorder.calls
    assert "blank" in recorder.calls


def test_awake_blank_tick_keeps_display_required() -> None:
    controller, recorder, times = make()
    controller.arm_awake(1, blank_display=True)
    recorder.calls.clear()
    times[0] = NOW + timedelta(minutes=10)

    assert controller.tick() is None
    assert recorder.calls == [("hold", True)]


def test_blank_mode_requests_execution_not_display() -> None:
    types = power_request_types(keep_display=False)
    assert PowerRequestExecutionRequired in types
    assert PowerRequestSystemRequired in types
    assert PowerRequestAwayModeRequired in types
    assert PowerRequestDisplayRequired not in types
    flags = execution_state_flags(keep_display=False)
    assert flags & ES_AWAYMODE_REQUIRED
    assert not (flags & ES_DISPLAY_REQUIRED)


def test_display_on_mode_requests_display() -> None:
    types = power_request_types(keep_display=True)
    assert PowerRequestDisplayRequired in types
    assert PowerRequestExecutionRequired in types
    assert PowerRequestAwayModeRequired not in types
    flags = execution_state_flags(keep_display=True)
    assert flags & ES_DISPLAY_REQUIRED
    assert not (flags & ES_AWAYMODE_REQUIRED)
