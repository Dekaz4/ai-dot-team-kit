"""Diálogos con campos y selección de opciones del operador."""
import tkinter as tk
from tkinter import ttk


def form(parent, title, fields, note=""):
    modal = tk.Toplevel(parent)
    modal.configure(bg="white", padx=24, pady=20)
    modal.title(title)
    modal.transient(parent)
    modal.grab_set()
    modal.resizable(False, False)
    tk.Label(modal, text=title, bg="white", fg="#132e45",
             font=("Segoe UI", 16, "bold")).pack(anchor="w")
    if note:
        tk.Label(modal, text=note, wraplength=470, justify="left", bg="white",
                 fg="#506373", font=("Segoe UI", 10)).pack(anchor="w", pady=(6, 8))
    values, result = [], []
    for label, value in fields:
        tk.Label(modal, text=label, bg="white", fg="#23465d", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(9, 3))
        if isinstance(value, list):
            widget = ttk.Combobox(modal, values=value, width=55, state="readonly")
            if value:
                widget.current(0)
        else:
            widget = ttk.Entry(modal, width=58)
            widget.insert(0, value)
        widget.pack(fill="x")
        values.append(widget)

    def accept():
        result.extend(w.get().strip() for w in values)
        modal.destroy()

    bar = tk.Frame(modal, bg="white", pady=14)
    bar.pack(fill="x")
    ttk.Button(bar, text="Continuar", command=accept).pack(side="right")
    ttk.Button(bar, text="Cancelar", command=modal.destroy).pack(side="right", padx=7)
    modal.bind("<Escape>", lambda _: modal.destroy())
    values[0].focus_set()
    modal.wait_window()
    return result
