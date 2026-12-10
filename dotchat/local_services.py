"""Start the existing local Paperclip and Hermes installations without a terminal."""
import errno
import hashlib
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


class ServiceReadiness:
    """Share in-flight probes and retry deadlines for rooms using the same API."""

    def __init__(self):
        self._lock = threading.Lock()
        self._endpoints = {}

    def probe(self, service, client, check):
        credential = hashlib.sha256(client.api_key.encode()).digest()
        key = (service, client.base_url, credential)
        with self._lock:
            endpoint = self._endpoints.setdefault(key, {"lock": threading.Lock(), "next": 0.0})
        with endpoint["lock"]:
            now = time.monotonic()
            if now < endpoint["next"]:
                return endpoint["result"], endpoint["next"] - now
            try:
                data = check()
                health = data.get("health", data) if isinstance(data, dict) else {}
                if not isinstance(health, dict):
                    raise ValueError("La API no devolvió un estado de salud válido.")
                status = str(health.get("status", "")).lower()
                if health.get("ok") is False or (health.get("ok") is not True and
                        status not in ("ok", "healthy", "ready", "up", "running", "available")):
                    raise ValueError(f"La API no está disponible ({status or 'sin confirmar'}).")
            except (OSError, ValueError, RuntimeError) as exc:
                since = endpoint.setdefault("unavailable_since", now)
                count = endpoint["failures"] = endpoint.get("failures", 0) + 1
                state = "reconnecting" if endpoint.get("seen_ready") else "starting"
                if now - since >= 120 or getattr(exc, "kind", "") in ("auth", "invalid", "permission"):
                    state = "failed"
                delay = min(30, 2 ** min(count - 1, 5))
                result = {"service": service, "state": state, "detail": str(exc)[:240]}
            else:
                endpoint["seen_ready"] = True
                endpoint.pop("unavailable_since", None)
                endpoint["failures"] = 0
                result = {"service": service, "state": "available"}
                delay = 3
            endpoint["result"] = result
            endpoint["next"] = time.monotonic() + delay
            return result, delay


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


def _launch(name, args, home, log_dir, *, nvidia_api_key=None):
    log_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    flags = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
             if os.name == "nt" else {"start_new_session": True})
    if name == "hermes" and nvidia_api_key:
        flags["env"] = {**os.environ, "NVIDIA_API_KEY": nvidia_api_key}
    elif name == "paperclip" and "NVIDIA_API_KEY" in os.environ:
        flags["env"] = os.environ.copy()
        del flags["env"]["NVIDIA_API_KEY"]
    with (log_dir / (name + ".log")).open("ab") as log:
        log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Dot Chat inicia {name}\n".encode())
        log.flush()
        return subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                close_fds=True, **flags)


def _launch_once(name, port, args, home, logs, *, child_exited, nvidia_api_key=None):
    """Coordinate separate desktop and --services-only processes during cold startup."""
    logs.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (logs / f"{name}-{port}.startup").open("a+b") as lease:
        lease.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            return None
        # Another launcher may have exited after spawning the daemon, before it bound its port.
        raw = lease.read(128).strip()
        if raw and not child_exited:
            try:
                last_start = float(raw)
            except ValueError:
                last_start = 0
            if 0 <= time.time() - last_start < 180:
                return None
        options = {"nvidia_api_key": nvidia_api_key} if nvidia_api_key else {}
        child = _launch(name, args, home, logs, **options)
        lease.seek(0)
        lease.truncate()
        lease.write(str(time.time()).encode("ascii"))
        lease.flush()
        return child


def _note(log_dir, service, detail):
    try:
        log_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        with (log_dir / (service + ".log")).open("a", encoding="utf-8") as log:
            log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {detail}\n")
    except OSError:
        pass


def ensure_local_services(paperclip_url="http://127.0.0.1:3100", hermes_url="http://127.0.0.1:8642",
                          *, log_dir=None, nvidia_api_key=None):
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
                options = {"nvidia_api_key": nvidia_api_key} if name == "hermes" and nvidia_api_key else {}
                launched = _launch_once(name, port, args, home, logs, child_exited=child is not None, **options)
                if launched is not None:
                    _STARTING[endpoint] = launched
                    started.append(name)
            except OSError as exc:
                _note(logs, name, f"No se pudo crear el proceso ({exc.errno}).")
    return started
