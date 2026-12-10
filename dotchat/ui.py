"""Desktop entrypoint for Dot Chat. Launches the modern Telegram/WhatsApp-style local app window by default."""
import argparse
import json
from pathlib import Path
import time
from urllib.parse import parse_qs, urlparse
import urllib.request
from .store import StoreDB, nvidia_key_for_service_start


def show_startup_error(msg):
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("Dot Chat", str(msg)[:260])
    root.destroy()


def _probe_live_session(data_dir):
    """If another Dot Chat backend is genuinely alive for data_dir, return its local URL."""
    session_file = Path(data_dir).expanduser().resolve() / "session.json"
    if not session_file.is_file():
        return None
    try:
        meta = json.loads(session_file.read_text(encoding="utf-8"))
        url = str(meta.get("url") or "")
        parsed = urlparse(url)
        if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost") or not parsed.port:
            return None
        token = parse_qs(parsed.query).get("token", [""])[0]
        if not token:
            return None
        req = urllib.request.Request(
            f"http://127.0.0.1:{parsed.port}/api/heartbeat",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-DotChat-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=0.8) as resp:
            if resp.status == 200:
                return url
    except Exception:
        return None
    return None


def _open_store_with_retry(data_dir, timeout=2.5):
    """Wait briefly if a previous Dot Chat instance is finishing its clean shutdown."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return StoreDB(data_dir)
        except ValueError as exc:
            if "Ya hay una sesión abierta" not in str(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(0.15)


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
        nvidia_key = nvidia_key_for_service_start(args.data)
        options = {"nvidia_api_key": nvidia_key} if nvidia_key else {}
        ensure_local_services(log_dir=args.data / "services", **options)
        return 0

    from .webapp import launch_desktop_window, serve_desktop

    try:
        try:
            db = _open_store_with_retry(args.data)
        except ValueError as exc:
            if "Ya hay una sesión abierta" in str(exc) and not args.no_browser:
                live_url = _probe_live_session(args.data)
                if live_url:
                    launch_desktop_window(live_url, Path(args.data).expanduser().resolve() / "app-window")
                    return 0
            raise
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

    serve_desktop(
        db,
        initial_repo=args.repo,
        open_window=not args.no_browser,
        auto_shutdown=not (args.keep_alive or args.no_browser),
        port=args.port,
    )
    return 0
