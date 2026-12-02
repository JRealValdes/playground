"""Ventana para elegir una duración que no está en el menú.

Hay que abrirla fuera del callback del menú de la bandeja: en Windows el menú
de pystray se queda con el ratón y Tk no recibe clics ni el botón de cerrar.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from lid_awake.logic import duration_hours


def ask_duration(
    initial_hours: float,
    *,
    title: str = "Tapa en marcha",
    prompt: str = "Tiempo máximo con la tapa cerrada",
) -> float | None:
    """Devuelve las horas elegidas, o None si se cancela."""
    hours, minutes = _split(initial_hours)
    chosen: dict[str, float | None] = {"value": None}

    root = tk.Tk()
    root.title(title)
    root.resizable(False, False)
    root.attributes("-topmost", True)

    frame = ttk.Frame(root, padding=16)
    frame.grid(row=0, column=0)

    ttk.Label(frame, text=prompt).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))
    ttk.Label(frame, text="Horas").grid(row=1, column=0, sticky="w")
    hour_var = tk.IntVar(value=hours)
    # tk.Spinbox: ttk.Spinbox often ignores clicks when the dialog is shown from a tray app.
    tk.Spinbox(frame, from_=0, to=24, width=5, textvariable=hour_var).grid(
        row=1, column=1, padx=(6, 14)
    )
    ttk.Label(frame, text="Minutos").grid(row=1, column=2, sticky="w")
    minute_var = tk.IntVar(value=minutes)
    tk.Spinbox(frame, from_=0, to=59, width=5, textvariable=minute_var).grid(
        row=1, column=3, padx=(6, 0)
    )

    error = ttk.Label(frame, text="", foreground="#a1260d")
    error.grid(row=2, column=0, columnspan=4, sticky="w", pady=(8, 0))

    def accept() -> None:
        try:
            chosen["value"] = duration_hours(int(hour_var.get()), int(minute_var.get()))
        except (ValueError, tk.TclError):
            error.configure(text="Elige entre 1 minuto y 24 horas.")
            return
        root.destroy()

    def dismiss() -> None:
        root.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=3, column=0, columnspan=4, sticky="e", pady=(12, 0))
    ttk.Button(buttons, text="Cancelar", command=dismiss).grid(row=0, column=0, padx=(0, 8))
    ttk.Button(buttons, text="Activar", command=accept).grid(row=0, column=1)

    root.bind("<Return>", lambda _event: accept())
    root.bind("<Escape>", lambda _event: dismiss())
    root.protocol("WM_DELETE_WINDOW", dismiss)
    root.update_idletasks()
    width = root.winfo_width()
    height = root.winfo_height()
    x_pos = (root.winfo_screenwidth() - width) // 2
    y_pos = (root.winfo_screenheight() - height) // 2
    root.geometry(f"+{x_pos}+{y_pos}")

    def focus() -> None:
        root.lift()
        root.attributes("-topmost", True)
        root.focus_force()

    root.after(50, focus)
    root.mainloop()
    return chosen["value"]


def _split(initial_hours: float) -> tuple[int, int]:
    total = int(round(initial_hours * 60))
    total = min(max(total, 1), 24 * 60)
    return divmod(total, 60)
