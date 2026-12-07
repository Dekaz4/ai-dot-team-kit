"""Desktop entrypoint for Dot Chat. Launches the modern Telegram/WhatsApp-style local app window by default."""
import argparse
from pathlib import Path
from .store import StoreDB


def show_startup_error(msg):
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("Dot Chat", str(msg)[:260])
    root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Dot Chat · AI Dot Team Kit")
    parser.add_argument("--data", type=Path, default=Path.home() / ".dotchat")
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--delegate", action="store_true",
                        help="Activar la delegación en todos los proyectos si aún no has elegido una política")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true", help="Inicia solo el servidor local sin abrir ventana")
    parser.add_argument("--keep-alive", action="store_true", help="Mantiene el servidor activo al cerrar la ventana")
    parser.add_argument("--services-only", action="store_true",
                        help="Inicia Paperclip y Hermes locales en segundo plano, sin abrir Dot Chat")
    args = parser.parse_args(argv)

    if args.services_only:
        from .local_services import ensure_local_services
        ensure_local_services(log_dir=args.data / "services")
        return 0

    try:
        db = StoreDB(args.data)
        first_delegation = args.delegate and db.get_prefs()["delegated"] is None
        if first_delegation:
            db.set_prefs(auto_work=True, delegated=True)
        if args.repo:
            room = db.register_or_adopt(args.repo, attach_starter_team=True)
            if first_delegation:
                from .automation import accept_pending
                accept_pending(room)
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
