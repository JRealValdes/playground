"""Icono de la bandeja: activa el modo un rato y lo devuelve solo."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
import winreg
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

import pystray

from lid_awake.controller import Controller
from lid_awake.dialog import ask_duration
from lid_awake.execution_state import allow_sleep, blank_display, prevent_sleep
from lid_awake.icons import image, save_ico
from lid_awake.lid_listen import LidListener
from lid_awake.logic import AppState, Notice, SessionKind, format_deadline
from lid_awake.power import apply_override, apply_snapshot, read_snapshot, suspend_system
from lid_awake.store import load_state, save_state

CREATE_NO_WINDOW = 0x08000000
_MUTEX = None


def main() -> int:
    if not _acquire_single_instance():
        return 0

    directory = _data_dir()
    state_path = directory / "state.json"
    log = _logger(directory / "lid-awake.log")
    log("starting")

    try:
        state = load_state(state_path)
    except ValueError as exc:
        log(str(exc))
        state = AppState()

    controller = Controller(
        state,
        now=lambda: datetime.now().astimezone(),
        read_snapshot=read_snapshot,
        apply_override=apply_override,
        apply_snapshot=apply_snapshot,
        suspend=suspend_system,
        save=lambda current: save_state(state_path, current),
        hold_awake=lambda keep_display: prevent_sleep(keep_display=keep_display),
        release_awake=allow_sleep,
        blank_display=blank_display,
    )

    try:
        notice = controller.recover_startup()
    except Exception as exc:
        log(f"startup recovery failed: {exc}")
        notice = Notice.FAILED

    app = TrayApp(controller, log)
    app.pending_notice = notice
    try:
        _ensure_startup_shortcut(directory)
    except Exception as exc:
        log(f"startup shortcut failed: {exc}")

    listener = LidListener(on_lid=app.on_lid, on_tick=app.on_tick, log=log)
    try:
        listener.start()
    except Exception as exc:
        log(f"lid listener failed: {exc}")
        app.lid_available = False
    else:
        app.lid_available = listener.lid_available
        app.listener = listener
        log(f"lid sensor {'available' if listener.lid_available else 'unavailable'}")

    log("ready")
    try:
        app.run()
    except Exception:
        import traceback

        log(traceback.format_exc())
        raise
    finally:
        log("stopped")
    return 0


class TrayApp:
    def __init__(self, controller: Controller, log) -> None:
        self.controller = controller
        self.log = log
        self.pending_notice: Notice | None = None
        self.lid_available = True
        self.listener: LidListener | None = None
        self._lid_warning_shown = False
        self._promote_tries = 0
        self.icon = pystray.Icon(
            "lid-awake",
            image(active=False),
            "Tapa en marcha: inactivo",
            menu=pystray.Menu(
                pystray.MenuItem(self._status_text, None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Con tapa cerrada",
                    pystray.Menu(
                        pystray.MenuItem("1 hora", self._preset_lid(1)),
                        pystray.MenuItem("2 horas", self._preset_lid(2)),
                        pystray.MenuItem("4 horas", self._preset_lid(4)),
                        pystray.MenuItem("8 horas", self._preset_lid(8)),
                        pystray.MenuItem("Otra duración…", self._custom_lid),
                    ),
                ),
                pystray.MenuItem(
                    "Mantener despierto",
                    pystray.Menu(
                        pystray.MenuItem("1 hora", self._preset_awake(1)),
                        pystray.MenuItem("2 horas", self._preset_awake(2)),
                        pystray.MenuItem("4 horas", self._preset_awake(4)),
                        pystray.MenuItem("8 horas", self._preset_awake(8)),
                        pystray.MenuItem("Otra duración…", self._custom_awake(False)),
                        pystray.Menu.SEPARATOR,
                        pystray.MenuItem(
                            "Con pantalla apagada",
                            pystray.Menu(
                                pystray.MenuItem("1 hora", self._preset_awake(1, blank=True)),
                                pystray.MenuItem("2 horas", self._preset_awake(2, blank=True)),
                                pystray.MenuItem("4 horas", self._preset_awake(4, blank=True)),
                                pystray.MenuItem("8 horas", self._preset_awake(8, blank=True)),
                                pystray.MenuItem(
                                    "Otra duración…",
                                    self._custom_awake(True),
                                ),
                            ),
                        ),
                    ),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Cancelar y restaurar", self._cancel, enabled=self._armed),
                pystray.MenuItem("Salir", self._exit),
            ),
        )

    def run(self) -> None:
        self.icon.run(self._setup)

    def on_lid(self, closed: bool) -> None:
        self.log(f"lid {'closed' if closed else 'open'}")
        notice = self.controller.on_lid(closed=closed)
        self._refresh()
        self._announce(notice)

    def on_tick(self) -> None:
        notice = self.controller.tick()
        if self._promote_tries < 8:
            self._promote_tries += 1
            if _promote_tray_icon(self.log):
                self._promote_tries = 8
        if notice is None:
            self._refresh_tooltip()
            return
        self.log(f"tick -> {notice.value}")
        if self.controller.last_error:
            self.log(self.controller.last_error)
        self._refresh()
        self._announce(notice)
        if notice is Notice.SUSPENDING:
            self._suspend()

    def _setup(self, icon: pystray.Icon) -> None:
        icon.visible = True
        self._refresh()
        self._announce(self.pending_notice)
        self.pending_notice = None
        state = self.controller.snapshot()
        if not state.welcomed:
            self._notify(
                "Tapa en marcha",
                "El icono del portátil está junto al reloj, con el volumen y la batería. "
                "Si no lo ves, abre la flecha ^ de la barra y arrástralo hacia fuera.",
            )
            self.controller.mark_welcomed()
        if not self.lid_available and not self._lid_warning_shown:
            self._lid_warning_shown = True
            self._notify(
                "Tapa en marcha",
                "No llego a ver si abres la tapa. El modo se quitará solo al cumplirse el tiempo.",
            )
        _promote_tray_icon(self.log)

    def _preset_lid(self, hours: int):
        def handler(icon, item) -> None:
            self._arm_lid(float(hours))

        return handler

    def _preset_awake(self, hours: int, *, blank: bool = False):
        def handler(icon, item) -> None:
            self._arm_awake(float(hours), blank_display=blank)

        return handler

    def _custom_lid(self, icon, item) -> None:
        self._ask_custom_duration(
            title="Tapa en marcha",
            prompt="Tiempo máximo con la tapa cerrada",
            arm=self._arm_lid,
        )

    def _custom_awake(self, blank: bool):
        def handler(icon, item) -> None:
            title = "Mantener despierto"
            prompt = (
                "Tiempo sin suspender; se apaga la pantalla"
                if blank
                else "Tiempo sin suspender (tapa abierta)"
            )
            self._ask_custom_duration(
                title=title,
                prompt=prompt,
                arm=lambda hours: self._arm_awake(hours, blank_display=blank),
            )

        return handler

    def _ask_custom_duration(self, *, title: str, prompt: str, arm) -> None:
        """Abre Tk cuando el menú de la bandeja ya ha soltado el ratón."""

        def worker() -> None:
            # Dar tiempo a que Windows cierre el menú contextual de pystray.
            time.sleep(0.2)
            state = self.controller.snapshot()
            try:
                chosen = ask_duration(state.last_hours, title=title, prompt=prompt)
            except Exception as exc:
                self.log(f"duration dialog failed: {exc}")
                return
            if chosen is None:
                return
            arm(chosen)

        threading.Thread(target=worker, name="lid-awake-duration", daemon=True).start()

    def _arm_lid(self, hours: float) -> None:
        notice = self.controller.arm(hours)
        if self.controller.last_error:
            self.log(self.controller.last_error)
        self.log(f"arm lid {hours:g}h -> {notice.value}")
        self._refresh()
        self._announce(notice)

    def _arm_awake(self, hours: float, *, blank_display: bool = False) -> None:
        notice = self.controller.arm_awake(hours, blank_display=blank_display)
        if self.controller.last_error:
            self.log(self.controller.last_error)
        self.log(f"arm awake {hours:g}h blank={blank_display} -> {notice.value}")
        self._refresh()
        self._announce(notice)

    def _cancel(self, icon, item) -> None:
        notice = self.controller.cancel()
        if self.controller.last_error:
            self.log(self.controller.last_error)
        self.log(f"cancel -> {None if notice is None else notice.value}")
        self._refresh()
        self._announce(notice)

    def _exit(self, icon, item) -> None:
        notice = self.controller.cancel()
        if notice is not None:
            self._announce(notice)
        if self.listener is not None:
            self.listener.close()
        icon.stop()

    def _status_text(self, item) -> str:
        state = self.controller.snapshot()
        if state.session is None:
            return "Inactivo. Cerrar la tapa suspende."
        deadline = format_deadline(state.session.expires_at, datetime.now().astimezone())
        if state.session.kind is SessionKind.AWAKE:
            return f"Despierto hasta {deadline}"
        return f"Tapa cerrada hasta {deadline}"

    def _armed(self, item) -> bool:
        return self.controller.snapshot().session is not None

    def _refresh(self) -> None:
        state = self.controller.snapshot()
        active = state.session is not None
        self.icon.icon = image(active=active)
        self._refresh_tooltip()
        try:
            self.icon.update_menu()
        except Exception:
            pass

    def _refresh_tooltip(self) -> None:
        state = self.controller.snapshot()
        if state.session is None:
            self.icon.title = "Tapa en marcha: inactivo"
            return
        deadline = format_deadline(state.session.expires_at, datetime.now().astimezone())
        if state.session.kind is SessionKind.AWAKE:
            self.icon.title = f"Despierto hasta {deadline}"
            return
        self.icon.title = f"Tapa en marcha hasta {deadline}"

    def _announce(self, notice: Notice | None) -> None:
        if notice is None:
            return
        title, message = _notice_text(notice, self.controller.snapshot())
        self._notify(title, message)

    def _suspend(self) -> None:
        try:
            self.controller.suspend_now()
        except Exception as exc:
            self.log(f"suspend failed: {exc}")

    def _notify(self, title: str, message: str) -> None:
        try:
            self.icon.notify(message, title)
        except Exception as exc:
            self.log(f"notify failed: {exc}")


def _notice_text(notice: Notice, state) -> tuple[str, str]:
    awake = state.session is not None and state.session.kind is SessionKind.AWAKE
    title = "Mantener despierto" if awake else "Tapa en marcha"
    if notice is Notice.ARMED and state.session is not None:
        deadline = format_deadline(state.session.expires_at, datetime.now().astimezone())
        when = f"Hasta {deadline}" if "/" in deadline else f"Hasta las {deadline}"
        if state.session.kind is SessionKind.AWAKE:
            if state.session.blank_display:
                return title, (
                    f"{when} el equipo no se suspende y la pantalla queda en negro. "
                    "Ratón o tecla quitan el negro; cerrar la tapa sí suspende."
                )
            return title, f"{when} el equipo no se suspende. Cerrar la tapa sí lo suspende."
        return title, f"{when} puedes cerrar la tapa y el equipo sigue. La pantalla se apaga."
    if notice is Notice.SUSPENDING:
        return "Tapa en marcha", (
            "Tiempo cumplido. El equipo se suspende y, al despertar, cerrar la tapa vuelve a suspender."
        )
    if notice is Notice.RESTORED:
        return "Tapa en marcha", "Modo desactivado. Al cerrar la tapa se suspende."
    return title, "No se pudo activar el modo."


def _data_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA")
    if not root:
        root = str(Path.home() / "AppData" / "Local")
    return Path(root) / "LidAwake"


def _logger(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)

    def log(message: str) -> None:
        if path.exists() and path.stat().st_size > 200_000:
            tail = path.read_bytes()[-100_000:]
            path.write_bytes(tail)
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {message}\n")

    return log


def _acquire_single_instance() -> bool:
    global _MUTEX
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.CreateMutexW(None, False, "Local\\LidAwakeTray")
    if not handle:
        return False
    if ctypes.get_last_error() == 183:
        return False
    _MUTEX = handle
    return True


def hidden_launch_script(python_exe: Path, workdir: Path) -> str:
    """Arranca el programa con la consola oculta. El 0 es la ventana escondida."""
    python = _vbs_string(python_exe)
    folder = _vbs_string(workdir)
    return "\r\n".join(
        (
            'Set shell = CreateObject("Wscript.Shell")',
            f'shell.CurrentDirectory = "{folder}"',
            f'shell.Run """{python}"" -m lid_awake", 0, False',
            "",
        )
    )


def _vbs_string(path: Path) -> str:
    return str(path).replace('"', '""')


def _ensure_startup_shortcut(data_dir: Path) -> None:
    workdir = Path(__file__).resolve().parents[1]
    python_exe = workdir / ".venv" / "Scripts" / "python.exe"
    if not python_exe.exists():
        python_exe = Path(sys.executable)
    launcher = data_dir / "start.vbs"
    launcher.write_text(hidden_launch_script(python_exe, workdir), encoding="utf-8")
    icon_path = data_dir / "lid-awake.ico"
    save_ico(icon_path)
    startup = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    shortcut = startup / "Tapa en marcha.lnk"
    wscript = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "wscript.exe"
    arguments = f'//B //Nologo "{launcher}"'
    script = f"""
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut('{_ps_quote(shortcut)}')
$shortcut.TargetPath = '{_ps_quote(wscript)}'
$shortcut.Arguments = '{arguments.replace("'", "''")}'
$shortcut.WorkingDirectory = '{_ps_quote(workdir)}'
$shortcut.WindowStyle = 7
$shortcut.Description = 'Tapa en marcha'
$shortcut.IconLocation = '{_ps_quote(icon_path)}'
$shortcut.Save()
"""
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        check=False,
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise OSError(completed.returncode, detail or "could not create startup shortcut")


def _ps_quote(path: Path) -> str:
    return str(path).replace("'", "''")


def _module_filename() -> str:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    kernel32.GetModuleFileNameW.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    copied = kernel32.GetModuleFileNameW(None, buffer, len(buffer))
    if not copied:
        return ""
    return buffer.value


def _promote_tray_icon(log) -> bool:
    candidates = {str(Path(sys.executable).resolve()).lower()}
    module = _module_filename()
    if module:
        candidates.add(str(Path(module).resolve()).lower())
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\NotifyIconSettings") as root:
            count = winreg.QueryInfoKey(root)[0]
            for index in range(count):
                name = winreg.EnumKey(root, index)
                with winreg.OpenKey(root, name, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as subkey:
                    try:
                        registered, _kind = winreg.QueryValueEx(subkey, "ExecutablePath")
                    except FileNotFoundError:
                        continue
                    if str(Path(registered).resolve()).lower() not in candidates:
                        continue
                    winreg.SetValueEx(subkey, "IsPromoted", 0, winreg.REG_DWORD, 1)
                    log(f"tray icon promoted for {registered}")
                    return True
        return False
    except FileNotFoundError:
        return False
    except OSError as exc:
        log(f"tray promote skipped: {exc}")
        return False
