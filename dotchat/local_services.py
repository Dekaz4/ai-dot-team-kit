"""Start the existing local Paperclip and Hermes installations without a terminal."""
import errno
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import threading
import time
from urllib.parse import urlparse


_START_LOCK = threading.Lock()
_STARTING = {}
_PAPERCLIP_VERSION = "2026.1202.0"
_CONNECT_TIMEOUT = 3.0
_WSAECONNREFUSED = 10061


def _port_open(host, port):
    try:
        # Windows can take longer than 400 ms to return connection refused on loopback.
        with socket.create_connection((host, port), timeout=_CONNECT_TIMEOUT):
            return True
    except ConnectionRefusedError:
        return False
    except OSError as exc:
        if exc.errno == errno.ECONNREFUSED or getattr(exc, "winerror", None) == _WSAECONNREFUSED:
            return False
        # Preserve the reason. A timeout or denied socket cannot confirm the port is free.
        raise


def _paperclip_config(home):
    return home / ".paperclip" / "instances" / "default" / "config.json"


def paperclip_command(home):
    config = _paperclip_config(home)
    if not config.is_file():
        return None
    node = shutil.which("node")
    cache_dirs = [home / "AppData" / "Local" / "npm-cache", home / ".npm"]
    if os.getenv("npm_config_cache"):
        cache_dirs.insert(0, Path(os.environ["npm_config_cache"]))
    candidates = [home / "AppData" / "Roaming" / "npm" / "node_modules" / "paperclipai"]
    for cache in cache_dirs:
        candidates.extend(cache.glob("_npx/*/node_modules/paperclipai"))
    installed = []
    for package in candidates:
        try:
            data = json.loads((package / "package.json").read_text(encoding="utf-8-sig"))
            entry = package / "dist" / "index.js"
            version = str(data.get("version", ""))
            if (data.get("name") != "paperclipai" or not entry.is_file()
                    or not re.fullmatch(r"\d+\.\d+\.\d+", version)):
                continue
            installed.append((version == _PAPERCLIP_VERSION, tuple(map(int, version.split("."))), entry))
        except (OSError, ValueError, AttributeError):
            continue
    args = ["run", "--config", str(config), "--no-repair"]
    if node and installed:
        entry = max(installed)[2]
        return [node, str(entry), *args]
    # Keep the CLI path available for managed and global installs.
    command = shutil.which("paperclipai.cmd" if os.name == "nt" else "paperclipai")
    return [command, *args] if command else None


def find_hermes(home):
    local_app = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    binary = local_app / "hermes" / "bin" / ("hermes.exe" if os.name == "nt" else "hermes")
    return str(binary) if binary.is_file() else shutil.which("hermes")


def _local_port(url, default_port):
    try:
        parsed = urlparse(url)
        if (parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1")
                and parsed.username is None and parsed.path in ("", "/") and not parsed.query and not parsed.fragment):
            return parsed.port or default_port
    except ValueError:
        pass
    return None


def _launch(name, args, home, log_dir):
    log_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    flags = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
             if os.name == "nt" else {"start_new_session": True})
    with (log_dir / (name + ".log")).open("ab") as log:
        log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Dot Chat inicia {name}\n".encode())
        log.flush()
        return subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                close_fds=True, **flags)


def _note(log_dir, service, detail):
    try:
        log_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        with (log_dir / (service + ".log")).open("a", encoding="utf-8") as log:
            log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {detail}\n")
    except OSError:
        pass


def ensure_local_services(paperclip_url="http://127.0.0.1:3100", hermes_url="http://127.0.0.1:8642", *, log_dir=None):
    """Start configured loopback services. Never replace a running instance."""
    home = Path.home()
    logs = Path(log_dir) if log_dir is not None else home / ".dotchat" / "services"
    started = []
    with _START_LOCK:
        for name, url, default_port in (("paperclip", paperclip_url, 3100), ("hermes", hermes_url, 8642)):
            port = _local_port(url, default_port)
            if port is None:
                continue
            endpoint = (name, port)
            child = _STARTING.get(endpoint)
            if child is not None and child.poll() is None:
                continue
            _STARTING.pop(endpoint, None)
            try:
                listening = _port_open("127.0.0.1", port)
            except OSError as exc:
                error = getattr(exc, "winerror", None) or exc.errno
                reason = "tiempo de espera agotado" if isinstance(exc, TimeoutError) else (
                    f"{type(exc).__name__} {error}" if error else type(exc).__name__)
                _note(logs, name, f"No se pudo comprobar 127.0.0.1:{port} ({reason}). Arranque aplazado.")
                continue
            if listening:
                continue
            if name == "paperclip":
                try:
                    server = json.loads(_paperclip_config(home).read_text(encoding="utf-8-sig"))["server"]
                    if (server.get("port", 3100) != port or server.get("bind", "loopback") != "loopback"
                            or server.get("host", "127.0.0.1") not in ("127.0.0.1", "localhost")):
                        _note(logs, name, "El puerto o la interfaz no coinciden con la configuración de Paperclip.")
                        continue
                except (OSError, ValueError, KeyError, AttributeError):
                    _note(logs, name, "No se encontró una configuración local válida de Paperclip.")
                    continue
                args = paperclip_command(home)
            else:
                if port != 8642:
                    continue  # Preserve externally managed Hermes instances on custom ports.
                binary = find_hermes(home)
                args = [binary, "gateway", "run", "--accept-hooks"] if binary else None
            if not args:
                _note(logs, name, "No se encontró el ejecutable instalado.")
                continue
            try:
                _STARTING[endpoint] = _launch(name, args, home, logs)
                started.append(name)
            except OSError as exc:
                _note(logs, name, f"No se pudo crear el proceso ({exc.errno}).")
    return started
