"""Start the existing local Paperclip and Hermes installations without a terminal."""
from concurrent.futures import ThreadPoolExecutor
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
_READY_STATUSES = {"ok", "healthy", "ready", "up", "running", "available"}


def _health_ok(health):
    return isinstance(health, dict) and (health.get("ok") is True or (
        health.get("ok") is not False and str(health.get("status", "")).lower() in _READY_STATUSES))


def studio_gateway_problem(room):
    """Detect incompatible local Studio owners before any model can receive a turn."""
    from .paperclip_engine import _combined, room_llm_provider

    if not _combined(room):
        return ""
    pc = room.d.get("paperclip") or {}
    endpoint = pc.get("hermes_url") or room.store.get_api_key("hermes", "DEFAULT")[1] or "http://127.0.0.1:8642"
    if _local_port(endpoint, 8642) != 8642:
        return ""
    provider = room_llm_provider(room)
    for other in list(getattr(room.store, "rooms", {}).values()):
        if other is room or not _combined(other):
            continue
        url = (other.d.get("paperclip") or {}).get("hermes_url") or endpoint
        if _local_port(url, 8642) == 8642 and room_llm_provider(other) != provider:
            return "Dos salas usan proveedores distintos en el puerto 8642. Usa un gateway privado por proveedor."
    return ""


def studio_health(room):
    """Probe the three actual Studio endpoints without launching work or sending project data."""
    from . import opencode_executor
    from .hermes import HermesClient, NvidiaHermesClient
    from .paperclip import PaperclipClient
    from .paperclip_engine import _combined, room_llm_provider, room_nvidia_uses_hermes

    pc = room.d.get("paperclip") or {}
    config = room.d.get("opencode") or {}
    binary = config.get("binary_path", "")
    probes = {"opencode": lambda: opencode_executor.health(binary)}
    results = {}
    profile_issue = ""
    # Read the room settings and the store only on the calling thread.
    for service in ("paperclip", "hermes"):
        try:
            key, url, _ = room.store.get_api_key(service, "DEFAULT")
            if service == "paperclip":
                base = pc.get("base_url") or url or "http://127.0.0.1:3100"
                probes[service] = PaperclipClient(base, key, timeout=_CONNECT_TIMEOUT).health
            else:
                base = pc.get("hermes_url") or url or "http://127.0.0.1:8642"
                problem = studio_gateway_problem(room)
                if problem:
                    results[service] = {"ok": False, "detail": problem}
                    continue
                nvidia = room_llm_provider(room) == "nvidia" and room_nvidia_uses_hermes(room)
                if _combined(room) and _local_port(base, 8642) == 8642:
                    if not key:
                        profile_issue = "Falta la clave privada de Hermes. Guarda la configuración de Studio."
                    elif not room.store.get_api_key("nvidia" if nvidia else "openai", "DEFAULT")[0]:
                        from . import opencode_settings
                        if not nvidia or not opencode_settings.nvidia_key(room.store):
                            profile_issue = "Falta la clave de " + ("NVIDIA Build" if nvidia else "OpenAI") + " para Hermes."
                client = NvidiaHermesClient if nvidia else HermesClient
                # The native gateway resolves installed tools lazily on the first inventory call.
                probes[service] = client(base, key, timeout=30 if _local_port(base, 8642) else _CONNECT_TIMEOUT).verify
        except (OSError, ValueError, RuntimeError):
            results[service] = {"ok": False, "detail": "Revisa la dirección y la clave guardadas para el servicio."}

    def check(service, probe):
        labels = {"paperclip": "Paperclip", "hermes": "Hermes", "opencode": "OpenCode"}
        label = labels[service]
        try:
            answer = probe()
            if service == "opencode":
                match = re.match(r"OpenCode (\d+(?:\.\d+){1,3})\b", answer["detail"])
                return {**answer, **({"version": match[1]} if match and answer.get("ok") else {})}
            health = answer.get("health", answer)
            if not _health_ok(health):
                return {"ok": False, "detail": f"{label} no confirmó que esté disponible."}
            if service == "hermes" and not answer.get("models"):
                return {"ok": False, "detail": "Hermes está accesible, pero no anuncia modelos disponibles."}
            version = str(health.get("version") or health.get("serverVersion") or "")
            data = {"ok": True, "detail": ("Hermes responde y anuncia modelos." if service == "hermes"
                                          else "Paperclip responde.")}
            if re.fullmatch(r"v?\d+(?:\.\d+){1,3}", version):
                data["version"] = version
            return data
        except (OSError, ValueError, RuntimeError, TypeError) as exc:
            # Never include upstream payloads, configured URLs or credentials in browser diagnostics.
            reason = getattr(exc, "kind", "")
            if service == "hermes" and profile_issue:
                detail = profile_issue
            elif reason == "permission" and service == "hermes":
                detail = "Revisa el perfil de Hermes. Dot Chat necesita platform_toolsets.api_server vacío."
            elif reason == "auth":
                detail = f"Comprueba la clave y los permisos de {label}."
                if service == "hermes" and nvidia:
                    detail = "Comprueba la clave del gateway y que su perfil tenga configurado NVIDIA Build."
            elif reason == "invalid":
                detail = f"Revisa la versión, las capacidades y los modelos de {label}."
            elif service == "hermes":
                detail = "Hermes no responde. La planificación y la revisión esperan al gateway."
            else:
                detail = f"{label} no responde. Comprueba la instalación y la conexión."
            return {"ok": False, "detail": detail}

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="studio-health") as pool:
        jobs = {name: pool.submit(check, name, probe) for name, probe in probes.items()}
        results.update({name: job.result() for name, job in jobs.items()})
    return results


class ServiceReadiness:
    """Share in-flight probes and retry deadlines for rooms using the same API."""

    def __init__(self):
        self._lock = threading.Lock()
        self._endpoints = {}

    def probe(self, service, client, check):
        credential = hashlib.sha256(client.api_key.encode()).digest()
        key = (service, client.base_url, credential)
        return self._cached_probe(service, key, check)

    def probe_opencode(self, binary_path):
        from . import opencode_executor

        def check():
            result = opencode_executor.health(binary_path)
            if not result["ok"]:
                raise ValueError(result["detail"])
            return result

        return self._cached_probe("OpenCode", ("OpenCode", binary_path), check)

    def _cached_probe(self, service, key, check):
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
                if not _health_ok(health):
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


def _studio_gateway_command(binary):
    """Use the Windows installation's committed venv when HERMES_HOME is a new profile."""
    root = Path(binary).resolve().parent.parent
    gateway = ["gateway", "run", "--accept-hooks"]
    if os.name == "nt" and (root / "hermes-agent" / "install-stamp.json").is_file():
        # Hermes' launcher looks for the dependency record inside HERMES_HOME. A clean
        # profile has none. Resolve only the recorded interpreter for this exact install.
        for facts in (root / "installs").glob("*/facts.json"):
            try:
                project = (facts.parent / "inputs" / ".project-root").read_text(encoding="utf-8-sig").strip()
                if Path(project).resolve() != root / "hermes-agent":
                    continue
                packages = json.loads(facts.read_text(encoding="utf-8-sig"))["packages"]
                venv = Path(packages["venv"]["environment"]).resolve()
                interpreter = (venv / "Scripts" / "python.exe").resolve()
                if (venv.parent.parent == facts.parent / "environments" and venv.name == "venv"
                        and interpreter.parent == venv / "Scripts" and interpreter.is_file()
                        and (venv.parent / "workspace" / "hermes_cli" / "main.py").is_file()):
                    return [str(interpreter), "-I", "-B", "-m", "hermes_cli.main", *gateway]
            except (KeyError, OSError, TypeError, ValueError):
                continue
    return [binary, *gateway]


def _studio_environment(profile, hermes_api_key, nvidia_api_key, openai_api_key=None):
    """Use a dedicated Dot Chat profile. Credentials exist only in the child environment."""
    from .router import NVIDIA_DEFAULT_MODEL

    if not hermes_api_key:
        raise ValueError("Configura la clave privada de Hermes para iniciar Studio.")
    if nvidia_api_key and openai_api_key:
        raise ValueError("Hay dos proveedores de Studio en el puerto de Hermes. Asigna un puerto privado a cada uno.")
    if not (nvidia_api_key or openai_api_key):
        raise ValueError("Falta la clave del proveedor de modelos seleccionado para Hermes.")
    profile = Path(profile).resolve()
    profile.mkdir(parents=True, mode=0o700, exist_ok=True)
    config = profile / "config.yaml"
    settings = {
        "platform_toolsets": {"api_server": []},
        "memory": {"memory_enabled": False, "user_profile_enabled": False},
        "gateway": {"multiplex_profiles": False},
    }
    settings["model"] = ({"provider": "nvidia", "default": NVIDIA_DEFAULT_MODEL} if nvidia_api_key
                         else {"provider": "openai-api", "default": "gpt-5-mini"})
    if config.exists():
        try:
            matches = json.loads(config.read_text(encoding="utf-8")) == settings
        except ValueError:
            matches = False
        if not matches:
            raise ValueError("El perfil de Studio contiene otra configuración de Hermes. No se ha modificado.")
    else:
        with config.open("x", encoding="utf-8") as handle:
            json.dump(settings, handle)
    env = {k: os.environ[k] for k in (
        "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "SystemDrive", "ProgramData", "PATH",
        "APPDATA", "LOCALAPPDATA", "HOME", "USERPROFILE", "LANG", "LC_ALL", "TEMP", "TMP", "TMPDIR",
    ) if k in os.environ}
    env.update(HERMES_HOME=str(profile), API_SERVER_ENABLED="true", API_SERVER_HOST="127.0.0.1",
               API_SERVER_PORT="8642", API_SERVER_KEY=hermes_api_key, HERMES_NO_UPDATE_CHECK="1")
    if nvidia_api_key:
        env["NVIDIA_API_KEY"] = nvidia_api_key
    elif openai_api_key:
        env["OPENAI_API_KEY"] = openai_api_key
    return env


def _local_port(url, default_port):
    try:
        parsed = urlparse(url)
        if (parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1")
                and parsed.username is None and parsed.path in ("", "/") and not parsed.query and not parsed.fragment):
            return parsed.port or default_port
    except ValueError:
        pass
    return None


def _launch(name, args, home, log_dir, *, nvidia_api_key=None, studio_profile=None, hermes_api_key=None,
            openai_api_key=None):
    log_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    flags = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
             if os.name == "nt" else {"start_new_session": True})
    if name == "hermes" and studio_profile is not None:
        home = Path(studio_profile).resolve()
        if openai_api_key:
            home = home.with_name(home.name + "-openai")
        flags["env"] = _studio_environment(home, hermes_api_key, nvidia_api_key, openai_api_key)
    elif name == "hermes" and nvidia_api_key:
        flags["env"] = {**os.environ, "NVIDIA_API_KEY": nvidia_api_key}
    elif name == "paperclip" and "NVIDIA_API_KEY" in os.environ:
        flags["env"] = os.environ.copy()
        del flags["env"]["NVIDIA_API_KEY"]
    with (log_dir / (name + ".log")).open("ab") as log:
        log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Dot Chat inicia {name}\n".encode())
        log.flush()
        return subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                close_fds=True, **flags)


def _launch_once(name, port, args, home, logs, *, child_exited, **options):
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
                          *, log_dir=None, nvidia_api_key=None, studio_profile=None, hermes_api_key=None,
                          openai_api_key=None):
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
                if name == "hermes" and studio_profile is not None:
                    options.update(studio_profile=studio_profile, hermes_api_key=hermes_api_key,
                                   openai_api_key=openai_api_key)
                    args = _studio_gateway_command(binary)
                launched = _launch_once(name, port, args, home, logs, child_exited=child is not None, **options)
                if launched is not None:
                    _STARTING[endpoint] = launched
                    started.append(name)
            except OSError as exc:
                _note(logs, name, f"No se pudo crear el proceso ({exc.errno}).")
            except ValueError as exc:
                _note(logs, name, str(exc))
    return started
