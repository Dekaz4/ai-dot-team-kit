"""Paperclip's data-only OpenCode worker. Python owns the checkout, tests and commit."""
import ctypes
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

from dotkit.validators import apply_structured_edits, valid_scope_path


_ENDPOINT = "https://integrate.api.nvidia.com/v1"
_LIMIT = 2 * 1024 * 1024
_BACKOFF = (2, 8, 24)
_SESSION = re.compile(r"ses_[a-zA-Z0-9_-]{1,120}\Z")
_MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,150}\Z")


class ExecutorError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def _binary_command(binary_path):
    selected = binary_path or shutil.which("opencode") or shutil.which("opencode.cmd")
    if not selected:
        raise ExecutorError("configuration", "OpenCode no está instalado o no figura en PATH.")
    path = Path(selected).expanduser()
    if not path.is_absolute():
        raise ExecutorError("configuration", "Selecciona la ruta absoluta del ejecutable OpenCode.")
    # Resolve the official npm shim without evaluating any shell code.
    if os.name == "nt" and path.name.lower() in ("opencode.cmd", "opencode.ps1"):
        path = path.parent / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
    if (os.name == "nt" and path.suffix.lower() != ".exe") or not path.is_file():
        raise ExecutorError("configuration", "Selecciona el binario nativo de OpenCode o su lanzador npm oficial.")
    return [str(path)]


def _private_env(home):
    home = Path(home).resolve()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = home / "tmp"
    tmp.mkdir(mode=0o700, exist_ok=True)
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "ProgramData", "LANG", "LC_ALL") if k in os.environ}
    system_path = str(Path(env.get("SystemRoot", r"C:\Windows")) / "System32") if os.name == "nt" else os.defpath
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "roaming"),
               LOCALAPPDATA=str(home / "local"), PATH=system_path, TMP=str(tmp), TEMP=str(tmp),
               TMPDIR=str(tmp), XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"),
               XDG_STATE_HOME=str(home / "state"), XDG_DATA_HOME=str(home / "data"),
               OPENCODE_DB=str(home / "sessions.sqlite"), OPENCODE_PURE="1",
               OPENCODE_DISABLE_MODELS_FETCH="1", OPENCODE_DISABLE_PROJECT_CONFIG="1",
               OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_TERMINAL_TITLE="1",
               OPENCODE_PERMISSION='{"*":"deny"}', GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", NO_COLOR="1")
    return env


def _check_version(command, cwd, env):
    try:
        proc = subprocess.run([*command, "--version"], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise ExecutorError("configuration", "No se pudo comprobar la versión local de OpenCode.") from None
    version = proc.stdout.strip()
    if proc.returncode or not re.fullmatch(rb"1\.19\.\d{1,5}", version):
        raise ExecutorError("configuration", "El piloto requiere un binario OpenCode 1.19.x compatible.")
    return version.decode("ascii")


def health(binary_path=""):
    try:
        with tempfile.TemporaryDirectory(prefix="dotchat-oc-health-") as temp:
            version = _check_version(_binary_command(binary_path), temp, _private_env(temp))
        return {"ok": True, "detail": f"OpenCode {version} disponible en este equipo."}
    except (ExecutorError, OSError) as exc:
        return {"ok": False, "detail": str(exc) if isinstance(exc, ExecutorError) else "No se pudo iniciar OpenCode."}


def _check_managed_config():
    # Managed policies have higher precedence. Never bypass them or run an unknown tool configuration.
    if os.name == "nt":
        managed = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "opencode"
    elif sys.platform == "darwin":
        managed = Path("/Library/Application Support/opencode")
        import pwd
        user = pwd.getpwuid(os.getuid()).pw_name
        prefs = Path("/Library/Managed Preferences")
        if any((d / "ai.opencode.managed.plist").exists() for d in (prefs, prefs / user)):
            raise ExecutorError("configuration", "Hay políticas de OpenCode administradas. El piloto requiere un entorno independiente.")
    else:
        managed = Path("/etc/opencode")
    if managed.exists() and any(managed.iterdir()):
        raise ExecutorError("configuration", "Hay configuración administrada de OpenCode. Usa un entorno independiente para el piloto.")


def _config(model):
    return {
        "enabled_providers": ["dotchat-nvidia"], "snapshot": False,
        "permission": {"*": "deny"}, "plugin": [], "mcp": {}, "autoupdate": False,
        "agent": {"dotchat": {"mode": "primary", "permission": {"*": "deny"},
                              "prompt": "Responde únicamente con el parche JSON solicitado. Trabaja con los datos del mensaje."}},
        "provider": {"dotchat-nvidia": {
            "npm": "@ai-sdk/openai-compatible", "name": "NVIDIA Build",
            "options": {"baseURL": _ENDPOINT, "apiKey": "{env:NVIDIA_API_KEY}"},
            "models": {model: {"name": model}},
        }},
    }


class _WindowsJob:
    """Keep descendants under the same kernel job even if their parent exits."""

    def __init__(self, process):
        from ctypes import wintypes as w
        self.dll = ctypes.WinDLL("kernel32", use_last_error=True)
        k = self.dll
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
        k.CreateJobObjectW.restype = w.HANDLE
        k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        k.CloseHandle.argtypes = [w.HANDLE]

        class Basic(ctypes.Structure):
            _fields_ = [("per_process", ctypes.c_int64), ("per_job", ctypes.c_int64),
                        ("flags", w.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
                        ("active", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD),
                        ("scheduling", w.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

        info = Extended()
        info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        self.handle = k.CreateJobObjectW(None, None)
        ok = (self.handle and k.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info))
              and k.AssignProcessToJobObject(self.handle, int(process._handle)))
        if not ok:
            self.close()
            raise ExecutorError("process", "Windows no permitió aislar el árbol de procesos de OpenCode.")

    def close(self):
        if self.handle:
            self.dll.CloseHandle(self.handle)
            self.handle = None


# Wait for one byte before spawning children: assignment to the Windows job cannot race with a fork.
_JOB_ENTRY = ("import os,subprocess,sys\n"
              "if os.read(0,1)!=b'!': sys.exit(2)\n"
              "sys.exit(subprocess.call(sys.argv[1:],stdin=sys.stdin.buffer,stdout=sys.stdout.buffer,"
              "stderr=sys.stderr.buffer,creationflags=subprocess.CREATE_NO_WINDOW))\n")


def _process(command, *, cwd, env, message, cancel, deadline, test_output=False):
    _check_time(cancel, deadline)
    if os.name == "nt":
        command = [sys.executable, "-I", "-B", "-S", "-c", _JOB_ENTRY, *command]
    proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=os.name != "nt",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    job = None
    threads = []
    events = queue.Queue(12)
    stopped = threading.Event()

    def post(value):
        while not stopped.is_set():
            try:
                events.put(value, timeout=0.1)
                return
            except queue.Full:
                pass

    def drain(tag, stream):
        try:
            while chunk := stream.read1(8192):
                post((tag, chunk))
        finally:
            post((tag, None))

    def feed():
        try:
            if not cancel.is_set():
                proc.stdin.write((b"!" if os.name == "nt" else b"") + message)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    try:
        if os.name == "nt":
            job = _WindowsJob(proc)
        for fn, args in [(drain, ("out", proc.stdout)), (drain, ("err", proc.stderr)), (feed, ())]:
            thread = threading.Thread(target=fn, args=args, daemon=True)
            thread.start()
            threads.append(thread)
        transcript, pending_line, stderr = _Transcript(), bytearray(), bytearray()
        stdout_tail = bytearray()
        received = 0
        eof = 0
        while eof < 2 or proc.poll() is None:
            _check_time(cancel, deadline)
            try:
                tag, chunk = events.get(timeout=0.05)
            except queue.Empty:
                continue
            if chunk is None:
                eof += 1
                continue
            if test_output:
                # Test suites may be noisy; preserve the tail for evidence without retaining the entire log.
                tail = stdout_tail if tag == "out" else stderr
                tail.extend(chunk)
                del tail[:-8192]
                continue
            received += len(chunk)
            if received > _LIMIT:
                raise ExecutorError("output", "OpenCode superó el máximo de salida del turno.")
            if tag == "err":
                # Only a missing-session diagnostic is needed. Never persist or expose child stderr.
                stderr.extend(chunk)
                del stderr[:-8192]
                continue
            lines = chunk.split(b"\n")
            for line in lines[:-1]:
                pending_line.extend(line)
                transcript.add(pending_line)
                pending_line.clear()
            pending_line.extend(lines[-1])
        if test_output:
            return proc.returncode, bytes(stdout_tail), bytes(stderr)
        transcript.add(pending_line)
        return proc.returncode, transcript, bytes(stderr)
    finally:
        stopped.set()
        if job:
            job.close()
        elif os.name != "nt":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        elif proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
        for t in threads:
            t.join(timeout=1)
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            stream.close()


def _check_time(cancel, deadline):
    if cancel.is_set():
        raise ExecutorError("cancelled", "Turno OpenCode cancelado.")
    if time.monotonic() >= deadline:
        raise ExecutorError("timeout", "Se agotó el tiempo del turno OpenCode.")


def run_test_command(command, *, cwd, env, timeout, cancel_event):
    """Run a pilot validation without passing the worker's credentials to the test process."""
    try:
        code, stdout, stderr = _process(command, cwd=cwd, env=env, message=b"", cancel=cancel_event,
                                         deadline=time.monotonic() + timeout, test_output=True)
    except ExecutorError as exc:
        if exc.kind == "timeout":
            raise subprocess.TimeoutExpired(command, timeout) from None
        raise
    return subprocess.CompletedProcess(command, code, stdout, stderr)


@contextmanager
def _workspace(session_dir):
    # OpenCode restores sessions by directory. Preserve that identity while discarding the turn's contents.
    workspace = Path(session_dir).resolve() / "workspace"
    workspace.mkdir(mode=0o700, exist_ok=True)
    if workspace.resolve() != workspace or any(workspace.iterdir()):
        raise ExecutorError("permission", "El espacio de trabajo privado de OpenCode debe estar vacío al iniciar.")
    try:
        yield workspace
    finally:
        shutil.rmtree(workspace)


class _Transcript:
    def __init__(self):
        self.text = []
        self.sid = None
        self.usage = {}
        self.failure = None
        self.finish = None

    def add(self, line):
        if not line.strip():
            return
        try:
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError()
        except (UnicodeError, ValueError):
            raise ExecutorError("format", "OpenCode devolvió un evento JSON ilegible.") from None
        incoming = event.get("sessionID")
        if not isinstance(incoming, str) or not _SESSION.fullmatch(incoming) or self.sid and self.sid != incoming:
            raise ExecutorError("format", "La salida de OpenCode no identifica una sola sesión válida.")
        self.sid = incoming
        part = event.get("part") or {}
        if not isinstance(part, dict):
            raise ExecutorError("format", "Parte de evento OpenCode no válida.")
        kind = event.get("type")
        if kind == "text" and isinstance(part.get("text"), str):
            self.text.append(part["text"])
        elif kind == "step_finish":
            self.finish = part.get("reason")
            tokens = part.get("tokens") or {}
            if isinstance(tokens, dict):
                for src, dst in (("input", "input_tokens"), ("output", "output_tokens")):
                    if type(tokens.get(src)) is int and tokens[src] >= 0:
                        self.usage[dst] = self.usage.get(dst, 0) + tokens[src]
                cache = tokens.get("cache") or {}
                if isinstance(cache, dict) and type(cache.get("read")) is int and cache["read"] > 0:
                    self.usage["cached_tokens"] = self.usage.get("cached_tokens", 0) + cache["read"]
        elif kind == "error":
            self.failure = event.get("error") or {}
        elif kind == "tool_use":
            raise ExecutorError("permission", "OpenCode solicitó herramientas durante una ejecución de solo datos.")


def _expansion_content(original, edits):
    if not isinstance(original, str) or not isinstance(edits, list) or not 1 <= len(edits) <= 4:
        raise ValueError()
    content = original
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"search", "replace"}:
            raise ValueError()
        search, replacement = edit["search"], edit["replace"]
        if (not isinstance(search, str) or not search.strip() or not isinstance(replacement, str)
                or search.strip() == content.strip() or content.count(search) != 1):
            raise ValueError()
        content = content.replace(search, replacement, 1)
    return content


def _patch(answer, files, edit_only_path=None, *, for_retry=False):
    text = answer.strip()
    if text.startswith("```json") and text.endswith("```"):
        text = text[7:-3].strip()
    try:
        payload = json.loads(text)
        changes = payload["changes"]
        if not isinstance(changes, list) or not 1 <= len(changes) <= len(files):
            raise ValueError()
        if edit_only_path is not None and (len(changes) != 1 or any(k in payload for k in ("content", "edits", "files"))):
            raise ValueError()
        seen = set()
        normalized = []
        for item in changes:
            p = item["path"]
            if not isinstance(p, str) or p not in files or p in seen:
                raise ValueError()
            if edit_only_path is not None:
                if p != edit_only_path or set(item) != {"path", "edits"}:
                    raise ValueError()
                content = _expansion_content(files[p], item["edits"])
            elif "edits" in item:
                if files[p] is None or "content" in item:
                    raise ValueError()
                content = apply_structured_edits(files[p], item["edits"], is_python=p.endswith((".py", ".pyw")))
            else:
                content = item["content"]
            if not isinstance(content, str) or content == files[p] or len(content.encode("utf-8")) > 96000:
                raise ValueError()
            seen.add(p)
            normalized.append(item if for_retry and edit_only_path is not None else {"path": p, "content": content})
        clean = {"changes": normalized}
        clean["text"] = "OpenCode preparó un cambio en " + ", ".join(sorted(seen)) + "."
        return clean
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise ExecutorError("format", "La respuesta de OpenCode carece de un parche completo para las rutas autorizadas.") from None


def _failure(error):
    details = error.get("data") if isinstance(error, dict) else None
    details = details if isinstance(details, dict) else {}
    code = str(details.get("statusCode") or "")
    if code == "429":
        headers = details.get("responseHeaders") or {}
        wait = next((str(v).strip() for k, v in headers.items() if k.lower() == "retry-after"), "") if isinstance(headers, dict) else ""
        if re.fullmatch(r"\d{1,8}", wait):
            return "quota", int(wait)
        try:
            return "quota", max(0, parsedate_to_datetime(wait).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            return "quota", 0
    if code in ("401", "403"):
        return "auth", 0
    return "connection", 0


def run_execute(*, run_id, binary_path, model, api_key, timeout_seconds, session_dir, session_id=None,
                prompt, files, cancel_event, edit_only_path=None):
    """Return one candidate patch. Session data is scoped by the caller and never routed through Git."""
    if not api_key or not isinstance(model, str) or not _MODEL.fullmatch(model):
        raise ExecutorError("configuration", "Comprueba la clave NVIDIA y el modelo configurado.")
    if session_id is not None and (not isinstance(session_id, str) or not _SESSION.fullmatch(session_id)):
        raise ExecutorError("configuration", "El identificador de sesión no es válido.")
    if not files or len(files) > 5 or any(not valid_scope_path(p) or (v is not None and not isinstance(v, str))
                                          for p, v in files.items()):
        raise ExecutorError("permission", "Faltan archivos autorizados válidos para OpenCode.")
    if edit_only_path is not None and not isinstance(files.get(edit_only_path), str):
        raise ExecutorError("permission", "La ampliación requiere un archivo autorizado que ya exista.")
    deadline = time.monotonic() + float(timeout_seconds)
    _check_time(cancel_event, deadline)
    try:
        _check_managed_config()
        command = _binary_command(binary_path)
        env = _private_env(session_dir)
        with _workspace(session_dir) as workspace:
            _check_version(command, workspace, env)
            env.update(NVIDIA_API_KEY=api_key, OPENCODE_CONFIG_CONTENT=json.dumps(_config(model)))
            request = {
                "instruccion": "Devuelve JSON con changes. Para un cambio localizado usa {path,edits:[{search,replace}]} con texto exacto. Para crear o reescribir usa {path,content} con el texto final. Incluye solo los archivos cambiados. No utilices herramientas.",
                "encargo": prompt, "archivos_autorizados": files,
            }
            if edit_only_path is not None:
                request["instruccion"] = (
                    f"Entrega JSON con changes que contenga un único objeto para {edit_only_path}, "
                    "con path y edits. Incluye entre uno y cuatro bloques search/replace literales "
                    "y localizados. Cada search debe identificar un fragmento único del texto. "
                    "Omite content y conserva el resto del archivo. No utilices herramientas."
                )
            checkpoint = None
            totals = {}
            resumed_missing = False
            for attempt in range(len(_BACKOFF) + 1):
                _check_time(cancel_event, deadline)
                args = [*command, "run", "--pure", "--agent", "dotchat", "--title", "Dot Chat",
                        "--format", "json", "-m", "dotchat-nvidia/" + model]
                if session_id:
                    args += ["--session", session_id]
                if checkpoint:
                    request["propuesta_pendiente"] = checkpoint
                    request["recuperacion"] = (
                        "Confirma o corrige los bloques edits sobre el original de archivos_autorizados."
                        if edit_only_path is not None else
                        "Confirma o corrige la propuesta y entrega los contenidos finales sin repetir la edición."
                    )
                message = json.dumps(request, ensure_ascii=False).encode("utf-8")
                if len(message) > _LIMIT:
                    raise ExecutorError("input", "El contexto autorizado supera el tamaño máximo del turno.")
                if api_key.encode("utf-8") in message:
                    raise ExecutorError("privacy", "El contexto contiene la credencial NVIDIA y se descartó.")
                code, result, err = _process(args, cwd=workspace, env=env, message=message, cancel=cancel_event, deadline=deadline)
                _check_time(cancel_event, deadline)
                if code and session_id and not resumed_missing and not result.sid and b"session not found" in err.lower():
                    # The authoritative assignment and exact input files remain in Dot Chat.
                    session_id, resumed_missing = None, True
                    continue
                answer, sid = "".join(result.text), result.sid
                if session_id and sid and sid != session_id:
                    raise ExecutorError("format", "La respuesta pertenece a otra sesión OpenCode.")
                session_id = sid or session_id
                for name, count in result.usage.items():
                    totals[name] = totals.get(name, 0) + count
                if result.failure is not None:
                    kind, delay = _failure(result.failure)
                    if kind == "quota" and attempt < len(_BACKOFF):
                        if answer:
                            try:
                                checkpoint = _patch(answer, files, edit_only_path, for_retry=True)
                            except ExecutorError:
                                pass
                        cancel_event.wait(max(0, min(deadline - time.monotonic(), max(delay, _BACKOFF[attempt]))))
                        continue
                    msg = {"auth": "NVIDIA rechazó la credencial.", "quota": "NVIDIA mantiene el límite de solicitudes."}
                    raise ExecutorError(kind, msg.get(kind, "El proveedor no completó la ejecución de OpenCode."))
                if code or result.finish not in ("stop", "end_turn") or not sid:
                    raise ExecutorError("incomplete", "OpenCode terminó sin un resultado completo verificable.")
                patch = _patch(answer, files, edit_only_path)
                if api_key in json.dumps(patch, ensure_ascii=False):
                    raise ExecutorError("privacy", "La respuesta incluía una credencial y se descartó.")
                return dict(text=json.dumps(patch, ensure_ascii=False), changes=patch["changes"], session_id=sid,
                            model=model, usage=totals, finish_reason="stop")
            raise ExecutorError("connection", "El turno no se pudo recuperar.")
    except (OSError, subprocess.SubprocessError) as exc:
        raise ExecutorError("process", "No se pudo completar el proceso de OpenCode.") from exc
