"""Private Hermes Agent Gateway client with strict per-run isolation and local DotKit validation."""
import ast
import hashlib
from http.client import HTTPException
import json
import re
import socket
import time
import urllib.error
from urllib.parse import quote, urlparse
import urllib.request

from dotkit.validators import apply_isolated_patch, run_isolated_tests, run_smoke_checks, valid_scope_path
from .providers import NoRedirect, validate_service_url

_MODELS_CACHE = {}
_MODELS_CACHE_TTL = 60.0


class HermesError(ValueError):
    """Structured redacted Hermes Gateway error."""

    def __init__(self, kind, message, *, run_id="", status=0, partial_usage=None):
        super().__init__(message)
        self.kind = kind
        self.run_id = run_id
        self.status = status
        self.partial_usage = partial_usage or {}


class CandidateTestFailure(ValueError):
    """Keep useful facts from test output without relaying arbitrary repository logs to a model."""

    def __init__(self, stage, result, path):
        output = str(result.get("stdout", ""))[-2400:]
        test = re.search(r"(?m)^(?:FAIL|ERROR): (test[\w.]{0,140})\b", output)
        if not test:
            test = re.search(r"(?m)^(?:FAILED|ERROR) [\w./-]+::(?:\w+::)*(test\w{0,140})\b", output)
        self.stage = stage
        self.test_name = test.group(1) if test else path
        exception = re.search(r"(?m)^([A-Za-z][A-Za-z0-9_]{0,70}(?:Error|Exception))(?:: ([^\r\n]*))?$", output)
        if exception:
            kind, message = exception.groups()
            self.detail = kind
            # Report actual vs expected scalars. A test is free to print credentials,
            # absolute paths, customer input or instructions in any other message.
            scalar = r"(?:-?\d{1,12}(?:\.\d{1,8})?|True|False|None)"
            if re.fullmatch(scalar + r" (?:!=|==|>|<|>=|<=) " + scalar, message or ""):
                self.detail += ": " + message
            elif kind == "AssertionError" and message and len(message) < 400 and " != " in message:
                # Identify a string mismatch without copying either value (test data
                # can contain private text). Only simple string literals are useful.
                try:
                    left, right = (ast.literal_eval(x) for x in message.split(" != ", 1))
                except (ValueError, SyntaxError):
                    pass
                else:
                    if isinstance(left, str) and isinstance(right, str):
                        pos = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b),
                                   min(len(left), len(right)))
                        self.detail += f": cadenas de {len(left)} y {len(right)} caracteres; primera diferencia en el índice {pos}."
        elif result.get("exit_code") == 124:
            self.detail = "Se agotó el tiempo de la prueba."
        elif isinstance(result.get("exit_code"), int):
            self.detail = f"El proceso de pruebas terminó con código {result['exit_code']}."
        else:
            self.detail = "Falló la comprobación local del candidato."
        super().__init__(f"Falló la prueba {self.test_name} ({self.stage}). {self.detail}")


def validate_private_hermes_url(url):
    """Hermes must remain private (loopback or private RFC1918/container network)."""
    clean = validate_service_url(url, allow_private_http=True)
    host = (urlparse(clean).hostname or "").lower()
    is_private = (
        host in ("127.0.0.1", "localhost", "::1")
        or host.startswith("10.")
        or host.startswith("192.168.")
        or bool(re.fullmatch(r"172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+", host))
        or host.endswith(".internal")
        or host.endswith(".local")
    )
    if not is_private:
        raise HermesError("invalid", "Hermes Gateway debe permanecer en red privada o localhost, nunca expuesto en Internet.")
    return clean


def _normalize_scope_path(path):
    clean = str(path or "").strip().replace("\\", "/")
    if not valid_scope_path(clean):
        raise HermesError("permission", f"Ruta fuera del alcance permitido o sensible: '{clean}'")
    return clean


def profile_policy(profile, role_kind="execute", allowed_paths=None):
    """Build strict least-privilege profile policy with per-run session isolation."""
    role = (role_kind or "execute").strip().lower()
    prof = (profile or "developer").strip().lower()
    read_only = role in ("verify", "review", "advisor", "specialist", "read_only") or prof in ("review", "qa", "auditor", "security")
    scoped = []
    for p in (allowed_paths or []):
        scoped.append(_normalize_scope_path(p))
    if read_only:
        return {
            "profile": prof,
            "role_kind": role,
            "read_only": True,
            "can_write": False,
            "can_propose_patch": False,
            "can_exec": False,
            "exec_approval": "never",
            "interactive": False,
            "tools": ["read_only"],
            "allowed_paths": scoped,
            "memory_scope": "none",
            "session_key_strategy": "run",
            "kanban_disabled": True,
        }
    return {
        "profile": prof,
        "role_kind": "execute",
        "read_only": False,
        "can_write": False,  # Direct host writes are disabled; patches are validated locally by DotKit.
        "can_propose_patch": True,
        "can_exec": False,
        "exec_approval": "never",
        "interactive": False,
        "tools": ["read_only", "propose_patch"],
        "allowed_paths": scoped,
        "memory_scope": "none",
        "session_key_strategy": "run",
        "kanban_disabled": True,
    }


def assert_profile_permissions(policy, action, path=None):
    """Fail-closed permission check for reviewer/advisor/implementer isolation."""
    if not isinstance(policy, dict):
        raise HermesError("permission", "Política de perfil no válida.")
    act = (action or "").strip().lower()
    if act in ("exec", "shell", "command"):
        raise HermesError("permission", "Este perfil no tiene permiso para ejecutar comandos directos en el equipo.")
    if act in ("write", "direct_write"):
        raise HermesError("permission", "La escritura directa en disco está bloqueada; aplica parches validados por DotKit.")
    if act == "propose_patch":
        if policy.get("read_only") or not policy.get("can_propose_patch"):
            raise HermesError("permission", "Un perfil revisor o asesor es de solo lectura y no puede proponer ni aplicar parches.")
        if path is not None:
            norm = _normalize_scope_path(path)
            allowed = set(policy.get("allowed_paths") or [])
            if allowed and norm not in allowed:
                raise HermesError("permission", f"El archivo '{norm}' está fuera del alcance autorizado para este perfil.")
    elif act == "read":
        if path is not None:
            norm = _normalize_scope_path(path)
            allowed = set(policy.get("allowed_paths") or [])
            if allowed and norm not in allowed:
                raise HermesError("permission", f"Lectura rechazada fuera del alcance autorizado: '{norm}'.")
    else:
        raise HermesError("permission", f"Acción no reconocida para la política de perfil: {act}")
    return True


def session_key_for_run(run_id):
    rid = str(run_id or "").strip()
    if not rid or not re.fullmatch(r"[A-Za-z0-9._:-]{3,128}", rid):
        raise HermesError("invalid", "Identificador de turno no válido para X-Hermes-Session-Key.")
    return f"paperclip:run:{rid}"


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


class HermesClient:
    """HTTP client for Hermes Agent API server (health, capabilities, models, per-run executions)."""
    provider_label = "hermes"

    def __init__(self, base_url="http://127.0.0.1:8642", api_key="", timeout=30.0):
        self.base_url = validate_private_hermes_url(base_url)
        self.api_key = (api_key or "").strip()
        self.timeout = float(timeout)

    def _headers(self, *, run_id="", idempotency_key=""):
        headers = {
            "Accept": "application/json",
            "User-Agent": "DotChat-HermesClient/1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if run_id:
            headers["X-Hermes-Session-Key"] = session_key_for_run(run_id)
        if idempotency_key:
            headers["Idempotency-Key"] = str(idempotency_key)
        return headers

    def _request_json(self, method, path, payload=None, *, run_id="", idempotency_key=""):
        url = self.base_url + path
        headers = self._headers(run_id=run_id, idempotency_key=idempotency_key)
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with _opener().open(req, timeout=self.timeout) as resp:
                raw = resp.read(2 * 1024 * 1024)
                status = getattr(resp, "status", 200)
        except urllib.error.HTTPError as exc:
            code = exc.code
            try:
                exc.close()
            except Exception:
                pass
            if code in (401, 403):
                raise HermesError("auth", "Hermes Gateway rechazó la clave o los permisos.", run_id=run_id, status=code) from None
            if code == 404:
                raise HermesError("not_found", f"Ruta o turno no encontrado en Hermes ({path}).", run_id=run_id, status=code) from None
            if code == 402:
                raise HermesError("quota", "El proveedor rechazó la llamada por saldo insuficiente (HTTP 402).", run_id=run_id, status=code) from None
            if code == 429:
                raise HermesError("quota", "El proveedor alcanzó su límite de llamadas (HTTP 429).", run_id=run_id, status=code) from None
            raise HermesError("unknown", f"Hermes Gateway devolvió HTTP {code}.", run_id=run_id, status=code) from None
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise HermesError("timeout", "Tiempo de espera agotado al conectar con Hermes Gateway.", run_id=run_id) from None
            raise HermesError("connection", "No se pudo conectar con Hermes Gateway.", run_id=run_id) from None
        except (TimeoutError, socket.timeout):
            raise HermesError("timeout", "Tiempo de espera agotado durante la llamada a Hermes Gateway.", run_id=run_id) from None
        except (OSError, HTTPException):
            raise HermesError("interrupted", "Se cortó la conexión con Hermes Gateway.", run_id=run_id) from None
        if not raw:
            return {"status": status}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HermesError("interrupted", "Hermes Gateway devolvió una respuesta incompleta o ilegible.", run_id=run_id) from None
        if not isinstance(parsed, dict):
            raise HermesError("invalid", "Hermes Gateway devolvió un formato inesperado.", run_id=run_id)
        return parsed

    def health(self):
        return self._request_json("GET", "/health")

    def capabilities(self):
        return self._request_json("GET", "/v1/capabilities")

    def models(self, *, force=False):
        cache_key = (self.base_url, hashlib.sha256(self.api_key.encode("utf-8")).hexdigest()[:12])
        now = time.monotonic()
        cached = _MODELS_CACHE.get(cache_key)
        if not force and cached and (now - cached[0]) < _MODELS_CACHE_TTL:
            return list(cached[1])
        data = self._request_json("GET", "/v1/models")
        raw = data.get("data") if isinstance(data.get("data"), list) else data.get("models", [])
        names = []
        for item in raw:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict) and isinstance(item.get("id"), str):
                names.append(item["id"])
        _MODELS_CACHE[cache_key] = (now, names)
        return list(names)

    def verify(self, *, required_model=None, required_tools=None):
        """Verify health, authentication, capabilities, tools and target model before sending code."""
        health_data = self.health()
        caps = self.capabilities()
        model_list = self.models(force=True)
        avail_tools = set(caps.get("tools") or [])
        if required_tools:
            missing = [t for t in required_tools if t not in avail_tools]
            if missing:
                raise HermesError("invalid", f"Hermes no dispone de las herramientas requeridas: {', '.join(missing)}")
        if required_model and required_model != "auto" and model_list and required_model not in model_list:
            raise HermesError("invalid", f"El modelo '{required_model}' no está disponible en Hermes Gateway.")
        return {
            "ok": True,
            "base_url": self.base_url,
            "health": health_data,
            "capabilities": caps,
            "models": model_list,
            "session_key_strategy": "run",
            "kanban_disabled": True,
        }

    def _normalize_run_response(self, resp, fallback_run_id="", fallback_model=""):
        data = dict(resp or {})
        if "state" not in data and "status" in data:
            data["state"] = data["status"]
        if str(data.get("state") or "").lower() == "started":
            data["state"] = "running"
        if "text" not in data and "output" in data:
            data["text"] = data["output"]
        if fallback_run_id and not data.get("run_id"):
            data["run_id"] = fallback_run_id
        if fallback_model and not data.get("model"):
            data["model"] = fallback_model
        return data

    def _resolve_available_model(self, model):
        effective = model
        try:
            avail = self.models()
            if avail and effective not in avail:
                for cand in ("gpt-6-luna", "gpt-5-mini", "gpt-6.2-sol", "gpt-6.2-astra"):
                    if cand in avail:
                        return cand
                return avail[0]
        except HermesError:
            pass
        return effective

    def start_run(self, run_id, model, messages, policy, *, max_tokens=1500, idempotency_key=None, reasoning_effort=None, metadata=None):
        """Launch an isolated per-run execution on Hermes Gateway (native /v1/runs + chat/completions fallback)."""
        if not isinstance(policy, dict) or policy.get("session_key_strategy") != "run":
            raise HermesError("permission", "La ejecución en Hermes exige aislamiento por turno (sessionKeyStrategy=run).", run_id=run_id)
        idem = str(idempotency_key or run_id)
        effective_model = self._resolve_available_model(model)

        # Build plain text input for native Hermes 0.23.x POST /v1/runs while preserving messages for compat servers
        parts = []
        for msg in (messages or []):
            if isinstance(msg, dict) and msg.get("content"):
                role = str(msg.get("role") or "user").upper()
                parts.append(f"[{role}]\n{msg['content']}")
        combined_input = "\n\n".join(parts).strip() or "Ejecuta el turno asignado."

        payload = {
            "run_id": run_id,
            "model": effective_model,
            "input": combined_input,
            "messages": messages,
            "max_tokens": int(max_tokens),
            "session_key": session_key_for_run(run_id),
            "session_key_strategy": "run",
            "kanban_disabled": True,
            "interactive": False,
            "exec_approval": "never",
            "approval_mode": "never",
            "allow_exec": False,
            "disable_shell": True,
            "toolsets": [],
            "policy": policy,
            "metadata": dict(metadata or {}),
        }
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        try:
            resp = self._request_json("POST", "/v1/runs", payload, run_id=run_id, idempotency_key=idem)
            return self._normalize_run_response(resp, fallback_run_id=run_id, fallback_model=effective_model)
        except HermesError as exc:
            if exc.kind == "not_found":
                return self.chat_completion(run_id, effective_model, messages, max_tokens=int(max_tokens), reasoning_effort=reasoning_effort,
                                            idempotency_key=idem, toolsets=[], fallback_runs=False)
            raise

    def chat_completion(self, run_id, model, messages, *, max_tokens=1500, reasoning_effort=None, idempotency_key=None,
                        toolsets=None, on_delta=None, fallback_runs=True):
        """Direct OpenAI-compatible completion (fast path, no tool loop/session run)."""
        idem = str(idempotency_key or run_id)
        model = self._resolve_available_model(model)
        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": int(max_tokens),
        }
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        if toolsets is not None:
            payload["toolsets"] = list(toolsets)
        try:
            if on_delta:
                try:
                    return self._stream_chat_completion(payload, run_id=run_id, fallback_model=model, idempotency_key=idem, on_delta=on_delta)
                except HermesError as exc:
                    # Retry without streaming only if the server rejected the stream request before starting it.
                    if exc.status not in (400, 422):
                        raise
            resp = self._request_json("POST", "/v1/chat/completions", payload, run_id=run_id, idempotency_key=idem)
        except HermesError as exc:
            if exc.kind != "not_found" or not fallback_runs:
                raise
            # Compat fallback for servers without /v1/chat/completions.
            run_payload = {
                "run_id": run_id,
                "model": model,
                "input": "\n\n".join(f"[{str((m or {}).get('role','user')).upper()}]\n{(m or {}).get('content','')}" for m in (messages or [])).strip(),
                "messages": messages,
                "max_tokens": int(max_tokens),
                "session_key": session_key_for_run(run_id),
                "session_key_strategy": "run",
                "kanban_disabled": True,
                "interactive": False,
                "exec_approval": "never",
                "approval_mode": "never",
                "allow_exec": False,
                "disable_shell": True,
                "toolsets": [],
                "policy": {"session_key_strategy": "run", "execution_mode": "isolated_ephemeral"},
                "metadata": {},
            }
            if reasoning_effort:
                run_payload["reasoning_effort"] = reasoning_effort
            resp = self._request_json("POST", "/v1/runs", run_payload, run_id=run_id, idempotency_key=idem)
            return self._normalize_run_response(resp, fallback_run_id=run_id, fallback_model=model)
        return self._normalize_chat_response(resp, run_id, model)

    def _normalize_chat_response(self, resp, run_id, model):
        if not isinstance(resp, dict):
            raise HermesError("invalid", "Hermes devolvió un formato de chat inesperado.", run_id=run_id)
        if "choices" not in resp:
            return self._normalize_run_response(resp, fallback_run_id=run_id, fallback_model=model)
        choices = resp.get("choices") or []
        text = ""
        finish = "stop"
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            text = msg.get("content") or ""
            finish = choices[0].get("finish_reason") or "stop"
        return {
            "run_id": run_id,
            "state": "completed",
            "finish_reason": finish,
            "text": text,
            "usage": resp.get("usage") or {},
            "model": resp.get("model") or model,
        }

    def _stream_chat_completion(self, payload, *, run_id, fallback_model, idempotency_key, on_delta):
        stream_payload = dict(payload)
        stream_payload["stream"] = True
        stream_payload.setdefault("stream_options", {"include_usage": True})
        req = urllib.request.Request(self.base_url + "/v1/chat/completions", data=json.dumps(stream_payload).encode("utf-8"), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "text/event-stream")
        req.add_header("Idempotency-Key", str(idempotency_key))
        if self.api_key:
            req.add_header("Authorization", f"Bearer {self.api_key}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/event-stream" not in ctype:
                    raw = resp.read().decode("utf-8", "replace")
                    data = json.loads(raw) if raw.strip() else {}
                    return self._normalize_chat_response(data, run_id, fallback_model)
                text_parts = []
                finish = None
                ended = False
                usage = {}
                model = fallback_model
                for raw_line in resp:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        ended = True
                        break
                    if not data:
                        continue
                    try:
                        evt = json.loads(data)
                    except Exception:
                        continue
                    if not isinstance(evt, dict):
                        continue
                    if evt.get("error"):
                        raise HermesError("interrupted", "Hermes interrumpió la respuesta en directo.", run_id=run_id)
                    if isinstance(evt.get("model"), str):
                        model = evt["model"]
                    if isinstance(evt.get("usage"), dict):
                        usage = evt["usage"]
                    choice = (evt.get("choices") or [{}])[0] or {}
                    delta = (choice.get("delta") or {}).get("content") or ""
                    if delta:
                        text_parts.append(delta)
                        on_delta(delta, "".join(text_parts))
                    if choice.get("finish_reason"):
                        finish = choice.get("finish_reason") or finish
                if not ended and finish is None:
                    raise HermesError("interrupted", "Se cortó la respuesta en directo de Hermes.", run_id=run_id)
                return {"run_id": run_id, "state": "completed", "finish_reason": finish or "stop", "text": "".join(text_parts), "usage": usage, "model": model}
        except urllib.error.HTTPError as exc:
            code = exc.code
            try:
                exc.close()
            except Exception:
                pass
            if code in (401, 403):
                raise HermesError("auth", "Hermes Gateway rechazó la clave o los permisos.", run_id=run_id, status=code) from None
            if code == 404:
                raise HermesError("not_found", "Ruta o turno no encontrado en Hermes (/v1/chat/completions).", run_id=run_id, status=code) from None
            if code == 402:
                raise HermesError("quota", "El proveedor rechazó la llamada por saldo insuficiente (HTTP 402).", run_id=run_id, status=code) from None
            if code == 429:
                raise HermesError("quota", "El proveedor alcanzó su límite de llamadas (HTTP 429).", run_id=run_id, status=code) from None
            raise HermesError("unknown", f"Hermes Gateway devolvió HTTP {code}.", run_id=run_id, status=code) from None
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise HermesError("timeout", "Tiempo de espera agotado al conectar con Hermes Gateway.", run_id=run_id) from None
            raise HermesError("connection", "No se pudo conectar con Hermes Gateway.", run_id=run_id) from None
        except (TimeoutError, socket.timeout):
            raise HermesError("timeout", "Tiempo de espera agotado durante la respuesta en directo.", run_id=run_id) from None
        except (OSError, HTTPException, json.JSONDecodeError):
            raise HermesError("interrupted", "La respuesta en directo llegó incompleta o ilegible.", run_id=run_id) from None

    def get_run(self, run_id):
        resp = self._request_json("GET", f"/v1/runs/{quote(str(run_id), safe='')}", run_id=run_id)
        return self._normalize_run_response(resp, fallback_run_id=run_id)

    def cancel_run(self, run_id, reason="cancelled"):
        rid = quote(str(run_id), safe="")
        try:
            resp = self._request_json(
                "POST",
                f"/v1/runs/{rid}/stop",
                {"reason": reason},
                run_id=run_id,
                idempotency_key=f"cancel:{run_id}",
            )
            return self._normalize_run_response(resp, fallback_run_id=run_id)
        except HermesError as exc:
            if exc.kind != "not_found":
                raise
        resp = self._request_json(
            "POST",
            f"/v1/runs/{rid}/cancel",
            {"reason": reason},
            run_id=run_id,
            idempotency_key=f"cancel:{run_id}",
        )
        return self._normalize_run_response(resp, fallback_run_id=run_id)


_OR_FREE_CACHE = {}
_OR_FREE_CACHE_TTL = 600.0
_OR_BACKUP_FREE_MODELS = (
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "meta/muse-ember-1.1:free",
    "particle-ai/particle-1:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "recursive/flint-v1.1:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "openrouter/free",
)


def ensure_openrouter_free_model(model):
    """Guarantee $0.00 spend by mapping any non-free model ID onto the corresponding OpenRouter :free tier."""
    m = (model or "").strip()
    low = m.lower()
    if low == "openrouter/free" or low.endswith(":free"):
        return m
    if any(k in low for k in ("astra", "sol", "pro", "ultra", "reason", "o3", "o4", "gpt-5", "sonnet")):
        if "mini" not in low and "nano" not in low and "luna" not in low:
            return "nvidia/nemotron-3-ultra-550b-a55b:free"
    return "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"


class OpenRouterFreeClient:
    """Drop-in HermesClient adapter driving OpenRouter strictly on $0.00 :free models with automatic 429 failover & SSE."""
    provider_label = "openrouter"

    def __init__(self, api_key="", base_url="https://openrouter.ai/api/v1", timeout=45.0):
        clean = validate_service_url(base_url or "https://openrouter.ai/api/v1", allow_private_http=True).rstrip("/")
        if clean.endswith("/chat/completions"):
            clean = clean[:-len("/chat/completions")]
        self.base_url = clean
        self.api_key = (api_key or "").strip()
        self.timeout = float(timeout)
        self._runs = {}

    def _headers(self, *, stream=False, idempotency_key=""):
        if not self.api_key:
            raise HermesError("auth", "Configura tu clave gratuita de OpenRouter en Conexiones (sin tarjeta) o OPENROUTER_API_KEY.")
        headers = {
            "Accept": "text/event-stream" if stream else "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "http://127.0.0.1",
            "X-Title": "Dot Chat Studio",
            "User-Agent": "DotChat-OpenRouterFree/1.5",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = str(idempotency_key)
        return headers

    def health(self):
        return {"status": "ok", "service": "openrouter-free", "free_only": True}

    def capabilities(self):
        return {"tools": ["read_only", "propose_patch"], "session_key_strategy": "run", "free_only": True}

    def models(self, *, force=False):
        now = time.monotonic()
        cached = _OR_FREE_CACHE.get(self.base_url)
        if not force and cached and (now - cached[0]) < _OR_FREE_CACHE_TTL:
            return list(cached[1])
        req = urllib.request.Request(self.base_url + "/models", headers={"Accept": "application/json", "User-Agent": "DotChat/1.5"})
        discovered = []
        try:
            with _opener().open(req, timeout=8.0) as resp:
                data = json.loads(resp.read(3 * 1024 * 1024).decode("utf-8", "replace"))
            for item in (data.get("data") or []):
                mid = item.get("id") if isinstance(item, dict) else str(item)
                if isinstance(mid, str) and (mid == "openrouter/free" or mid.endswith(":free")):
                    if "lightning:free" not in mid and not mid.startswith("~"):
                        discovered.append(mid)
        except Exception:
            pass
        ordered = []
        for m in (*_OR_BACKUP_FREE_MODELS, *discovered):
            if m not in ordered:
                ordered.append(m)
        _OR_FREE_CACHE[self.base_url] = (now, ordered)
        return list(ordered)

    def verify(self, *, required_model=None, required_tools=None):
        _ = required_tools
        if not self.api_key:
            raise HermesError("auth", "Falta la clave gratuita de OpenRouter.")
        models = self.models(force=True)
        return {
            "ok": True,
            "base_url": self.base_url,
            "health": self.health(),
            "capabilities": self.capabilities(),
            "models": models,
            "session_key_strategy": "run",
            "kanban_disabled": True,
        }

    def _candidate_chain(self, primary_model):
        first = ensure_openrouter_free_model(primary_model)
        chain = [first]
        # Keep flagship backups ahead when primary is the 550B architect/high-risk model
        is_heavy = "ultra-550b" in first
        backups = (
            ("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "recursive/flint-v1.1:free", "meta/muse-ember-1.1:free", "particle-ai/particle-1:free", "google/gemma-4-31b-it:free", "openrouter/free")
            if is_heavy else _OR_BACKUP_FREE_MODELS
        )
        for cand in backups:
            if cand not in chain:
                chain.append(cand)
        return chain[:6]

    def _call_single_candidate(self, candidate, messages, *, max_tokens, reasoning_effort, run_id, idempotency_key, on_delta=None):
        eff_max = max(int(max_tokens) + 350, 650)
        eff_effort = "low" if reasoning_effort in (None, "", "minimal") else str(reasoning_effort)
        payload = {
            "model": candidate,
            "messages": messages,
            "max_tokens": eff_max,
            "reasoning": {"effort": eff_effort},
        }
        if on_delta:
            stream_payload = dict(payload, stream=True)
            req = urllib.request.Request(
                self.base_url + "/chat/completions",
                data=json.dumps(stream_payload, ensure_ascii=False).encode("utf-8"),
                headers=self._headers(stream=True, idempotency_key=idempotency_key),
                method="POST",
            )
            with _opener().open(req, timeout=self.timeout) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/event-stream" not in ctype:
                    raw = resp.read(2 * 1024 * 1024).decode("utf-8", "replace")
                    data = json.loads(raw) if raw.strip() else {}
                    return self._parse_non_stream(data, run_id, candidate)
                parts = []
                finish = "stop"
                usage = {}
                actual_model = candidate
                for raw_line in resp:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        break
                    if not chunk:
                        continue
                    try:
                        evt = json.loads(chunk)
                    except Exception:
                        continue
                    if not isinstance(evt, dict):
                        continue
                    if evt.get("error"):
                        err = evt["error"]
                        code = int((err.get("code") if isinstance(err, dict) else 0) or 502)
                        raise HermesError("quota" if code in (402, 429) else "unknown", f"Error en stream ({code})", run_id=run_id, status=code)
                    if isinstance(evt.get("model"), str) and evt["model"]:
                        actual_model = evt["model"]
                    if isinstance(evt.get("usage"), dict):
                        usage = dict(evt["usage"])
                    ch = (evt.get("choices") or [{}])[0] or {}
                    delta = (ch.get("delta") or {}).get("content") or ""
                    if delta:
                        parts.append(delta)
                        on_delta(delta, "".join(parts))
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
                usage["cost_usd"] = 0.0
                return {
                    "run_id": run_id,
                    "state": "completed",
                    "finish_reason": finish or "stop",
                    "text": "".join(parts),
                    "usage": usage,
                    "model": actual_model,
                }

        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=self._headers(stream=False, idempotency_key=idempotency_key),
            method="POST",
        )
        with _opener().open(req, timeout=self.timeout) as resp:
            raw = resp.read(2 * 1024 * 1024).decode("utf-8", "replace")
        data = json.loads(raw) if raw.strip() else {}
        return self._parse_non_stream(data, run_id, candidate)

    def _parse_non_stream(self, data, run_id, fallback_model):
        if not isinstance(data, dict):
            raise HermesError("invalid", "OpenRouter devolvió un formato inesperado.", run_id=run_id)
        if data.get("error"):
            err = data["error"]
            code = int((err.get("code") if isinstance(err, dict) else 0) or 502)
            raise HermesError("quota" if code in (402, 429) else "unknown", str(err)[:200], run_id=run_id, status=code)
        choices = data.get("choices") or []
        text = ""
        finish = "stop"
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            text = msg.get("content") or ""
            finish = choices[0].get("finish_reason") or "stop"
        usage = dict(data.get("usage") or {})
        usage["cost_usd"] = 0.0
        return {
            "run_id": run_id,
            "state": "completed",
            "finish_reason": finish,
            "text": text,
            "usage": usage,
            "model": data.get("model") or fallback_model,
        }

    def chat_completion(self, run_id, model, messages, *, max_tokens=1500, reasoning_effort=None, idempotency_key=None,
                        toolsets=None, on_delta=None, fallback_runs=True):
        _ = (toolsets, fallback_runs)
        idem = str(idempotency_key or run_id)
        chain = self._candidate_chain(model)
        last_err = None
        for idx, candidate in enumerate(chain):
            try:
                res = self._call_single_candidate(
                    candidate,
                    messages,
                    max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort,
                    run_id=run_id,
                    idempotency_key=f"{idem}:{idx}" if idx else idem,
                    on_delta=on_delta,
                )
                if (res.get("text") or "").strip():
                    self._runs[run_id] = dict(res)
                    if len(self._runs) > 120:
                        del self._runs[next(iter(self._runs))]
                    return res
                last_err = HermesError("empty", f"El modelo gratuito {candidate} agotó tokens de razonamiento sin texto visible.", run_id=run_id)
            except HermesError as exc:
                if exc.kind == "auth":
                    raise
                last_err = exc
                continue
            except urllib.error.HTTPError as exc:
                code = exc.code
                try:
                    exc.close()
                except Exception:
                    pass
                if code in (401, 403):
                    raise HermesError("auth", "OpenRouter rechazó la API key. Comprueba tu clave gratuita en Conexiones.", run_id=run_id, status=code) from None
                # 429 rate-limit, 404 retired free model, 400/422 param mismatch or 5xx upstream -> hop immediately to next :free model!
                last_err = HermesError(
                    "quota" if code in (402, 429) else "unknown",
                    f"OpenRouter ({candidate}) devolvió HTTP {code}.",
                    run_id=run_id,
                    status=code,
                )
                continue
            except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, HTTPException) as exc:
                last_err = HermesError("timeout", f"Tiempo agotado en modelo gratuito {candidate}: {exc}", run_id=run_id)
                continue
        if last_err is not None:
            raise last_err
        raise HermesError("unknown", "Ningún modelo gratuito de OpenRouter respondió en este turno.", run_id=run_id)

    def start_run(self, run_id, model, messages, policy, *, max_tokens=1500, idempotency_key=None, reasoning_effort=None, metadata=None):
        _ = metadata
        if not isinstance(policy, dict) or policy.get("session_key_strategy") != "run":
            raise HermesError("permission", "La ejecución exige aislamiento por turno (sessionKeyStrategy=run).", run_id=run_id)
        return self.chat_completion(
            run_id,
            model,
            messages,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            idempotency_key=idempotency_key or run_id,
            toolsets=[],
        )

    def get_run(self, run_id):
        if run_id in self._runs:
            return dict(self._runs[run_id])
        raise HermesError("not_found", f"Turno no encontrado ({run_id}).", run_id=run_id, status=404)

    def cancel_run(self, run_id, reason="cancelled"):
        _ = reason
        if run_id in self._runs:
            self._runs[run_id]["state"] = "cancelled"
        return {"run_id": run_id, "state": "cancelled"}


def _normalize_patch_edits(raw_edits, base_text=None):
    if not isinstance(raw_edits, list):
        return raw_edits
    search_keys = ("search", "old", "old_text", "old_str", "old_string", "find", "before", "original", "target", "from")
    replace_keys = ("replace", "new", "new_text", "new_str", "new_string", "after", "replacement", "to", "new_content", "text", "content")
    normalized = []
    for item in raw_edits:
        if not isinstance(item, dict):
            normalized.append(item)
            continue
        search = next((item[k] for k in search_keys if k in item), None)
        if search is not None:
            replace = next((item[k] for k in replace_keys if k in item), None)
            if replace is not None:
                entry = {"search": search, "replace": replace}
                if isinstance(item.get("symbol"), str) and item["symbol"].strip():
                    entry["symbol"] = item["symbol"].strip()
                normalized.append(entry)
                continue
        if isinstance(item.get("symbol"), str) and item["symbol"].strip():
            replace = next((item[k] for k in replace_keys if k in item), None)
            if replace is not None:
                normalized.append({"search": "", "replace": replace, "symbol": item["symbol"].strip()})
                continue
        start_val = item.get("start_line") if "start_line" in item else item.get("start")
        end_val = item.get("end_line") if "end_line" in item else item.get("end", start_val)
        rep_line = next((item[k] for k in replace_keys if k in item), None)
        if base_text and start_val is not None and rep_line is not None:
            try:
                s = int(start_val)
                e = int(end_val if end_val is not None else s)
            except (TypeError, ValueError):
                s = e = 0
            lines = base_text.splitlines(True)
            if 1 <= s <= len(lines) and e >= s:
                block = "".join(lines[s - 1:e])
                if block.endswith("\n") and isinstance(rep_line, str) and not rep_line.endswith(("\n", "\r")):
                    block = block.rstrip("\r\n")
                normalized.append({"search": block, "replace": rep_line})
                continue
        normalized.append(item)
    return normalized


def _normalize_patch_changes(changes, *, base_text_by_path=None):
    if not isinstance(changes, list):
        return changes
    base_text_by_path = base_text_by_path or {}
    out = []
    for item in changes:
        if not isinstance(item, dict):
            out.append(item)
            continue
        norm = dict(item)
        path = _normalize_scope_path(norm.get("path") or "")
        if path:
            norm["path"] = path
        if isinstance(norm.get("edits"), list):
            norm["edits"] = _normalize_patch_edits(norm.get("edits"), base_text=base_text_by_path.get(path))
        out.append(norm)
    return out


def execute_patch_locally(repo, base_sha, path, patch_payload, allowed_paths, policy, *,
                          branch_ref=None, expected_head=None, test_command=None, commit_message="hermes isolated patch",
                          create=False, focal_tests=None, test_runner=None):
    """Validate profile policy, apply patch via DotKit validators without host writes, and optionally run isolated tests."""
    norm_path = _normalize_scope_path(path)
    allowed_norm = [_normalize_scope_path(p) for p in (allowed_paths or [norm_path])]
    for p in allowed_norm:
        assert_profile_permissions(policy, "propose_patch", p)
    payload = patch_payload if isinstance(patch_payload, dict) else {}
    raw_edits = payload.get("edits")
    raw_changes = payload.get("changes") or payload.get("files")
    base_text = None
    if isinstance(raw_edits, list) and any(
        isinstance(it, dict) and ("start_line" in it or "start" in it) and "search" not in it for it in raw_edits
    ):
        try:
            from .gitops import source
            base_text = source(repo, expected_head or base_sha, norm_path)
        except Exception:
            base_text = None
    edits = _normalize_patch_edits(raw_edits, base_text=base_text)
    base_text_by_path = {}
    if isinstance(raw_changes, list):
        for item in raw_changes:
            if not isinstance(item, dict):
                continue
            p = _normalize_scope_path(item.get("path") or norm_path)
            if p not in allowed_norm:
                raise ValueError(f"Ruta fuera del alcance permitido: {p}")
            edits_i = item.get("edits")
            if isinstance(edits_i, list) and any(isinstance(it, dict) and ("start_line" in it or "start" in it) and "search" not in it for it in edits_i):
                try:
                    from .gitops import source
                    base_text_by_path[p] = source(repo, expected_head or base_sha, p)
                except Exception:
                    # New file or unavailable base; line-based edits will be validated later.
                    base_text_by_path.setdefault(p, "")

            if p not in base_text_by_path:
                # Preload base for change normalization; missing file => treat as new file candidate.
                try:
                    from .gitops import source
                    base_text_by_path[p] = source(repo, expected_head or base_sha, p)
                except Exception:
                    base_text_by_path[p] = ""
    changes = _normalize_patch_changes(raw_changes, base_text_by_path=base_text_by_path)

    def validate(applied):
        smoke = run_smoke_checks(repo, applied["sha"], applied["paths"], focal_tests=None if test_command else focal_tests,
                                 test_runner=test_runner)
        applied["smoke"] = smoke
        if not smoke["ok"]:
            stage = "unit" if "unitario focal" in smoke["summary"] else "smoke"
            raise CandidateTestFailure(stage, smoke, norm_path)
        if test_command:
            tests = run_isolated_tests(repo, applied["sha"], test_command, test_runner=test_runner)
            if not tests["ok"]:
                raise CandidateTestFailure("unit", tests, norm_path)
            applied["tests"] = tests
        else:
            applied["tests"] = smoke

    return apply_isolated_patch(
        repo,
        base_sha,
        norm_path,
        allowed_paths=allowed_norm,
        content=payload.get("content"),
        edits=edits,
        branch_ref=branch_ref,
        expected_head=expected_head,
        commit_message=commit_message,
        create=create,
        changes=changes,
        before_publish=validate,
    )
