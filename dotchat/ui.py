"""Desktop entrypoint for Dot Chat. Launches the modern Telegram/WhatsApp-style local app window by default."""
import argparse
from pathlib import Path
import tkinter as tk
from tkinter import messagebox

from .store import StoreDB


def show_startup_error(msg):
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("Dot Chat", str(msg)[:260])
    root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Dot Chat · AI Dot Team Kit")
    parser.add_argument("--data", type=Path, default=Path.home() / ".dotchat")
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true", help="Inicia solo el servidor local sin abrir ventana")
    parser.add_argument("--keep-alive", action="store_true", help="Mantiene el servidor activo al cerrar la ventana")
    args = parser.parse_args(argv)

    try:
        db = StoreDB(args.data)
        if args.repo:
            db.register_or_adopt(args.repo, attach_starter_team=True)
    except Exception as exc:
        show_startup_error(exc)
        return 1

    from .webapp import serve_desktop

    serve_desktop(
        db,
        initial_repo=args.repo,
        open_window=not args.no_browser,
        auto_shutdown=not (args.keep_alive or args.no_browser),
        port=args.port,
    )
    return 0
