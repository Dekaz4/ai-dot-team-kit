"""Private Hermes Agent Gateway client with strict per-run isolation and local DotKit validation."""
import ast
import hashlib
import ipaddress
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import math
import re
import socket
import threading
import time
import urllib.error
from urllib.parse import quote, urlparse
import urllib.request

from dotkit.validators import apply_isolated_patch, run_isolated_tests, run_smoke_checks, valid_scope_path
from .providers import NoRedirect, validate_service_url
from .router import NVIDIA_RETIRED_MODELS, is_nemotron_chat_model, select_nemotron_model

_MODELS_CACHE = {}
_MODELS_CACHE_TTL = 60.0
# urllib applies this to each blocking I/O operation, including the first token.
MODEL_RESPONSE_TIMEOUT = 300.0
_CONTROL_TIMEOUT = 30.0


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
    is_private = host == "localhost" or host.endswith((".internal", ".local"))
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        is_private = address.is_loopback or any(
            address in ipaddress.ip_network(block)
            for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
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


def _hermes_usage(usage):
    """Translate the native API fields without counting cached input twice."""
    data = dict(usage) if isinstance(usage, dict) else {}
    if "cached_tokens" not in data and "cache_read_tokens" in data:
        data["cached_tokens"] = data["cache_read_tokens"]
    if data.get("actual_cost_usd") is not None and data.get("cost_usd") is None:
        data["cost_usd"] = data["actual_cost_usd"]
    return data


def _read_completion_stream(response, run_id, model, on_delta, *, check_event=None):
    parts, usage = [], {}
    finish = None
    try:
        for raw in response:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            if not data:
                continue
            event = json.loads(data)
            if not isinstance(event, dict):
                raise HermesError("truncated", "Paquete de streaming no válido.", run_id=run_id, partial_usage=usage)
            if check_event:
                check_event(event, run_id, model)
            if event.get("error"):
                error = event["error"]
                code = str(error.get("code") or "") if isinstance(error, dict) else ""
                status = int(code) if code.isdigit() and len(code) <= 3 else 0
                label = f" (HTTP {status})" if status else ""
                failure = HermesError("stream_error", f"El proveedor devolvió un error durante el streaming{label}.",
                                      run_id=run_id, partial_usage=event.get("usage") or usage, status=status)
                if status == 429:
                    failure.rate_limit_scope, failure.retry_after = _rate_limit_details({}, event)
                raise failure
            model = event.get("model") or model
            if isinstance(event.get("usage"), dict):
                usage = dict(event["usage"])
            choices = event.get("choices") or []
            if not isinstance(choices, list) or (choices and not isinstance(choices[0], dict)):
                raise HermesError("truncated", "Paquete de streaming no válido.", run_id=run_id, partial_usage=usage)
            choice = choices[0] if choices else {}
            delta = choice.get("delta") or {}
            text = delta.get("content") if isinstance(delta, dict) else None
            if text is not None and not isinstance(text, str):
                raise HermesError("truncated", "Fragmento de texto no válido.", run_id=run_id, partial_usage=usage)
            if text:
                parts.append(text)
                on_delta(text, "".join(parts))
            finish = choice.get("finish_reason") or finish
    except (OSError, HTTPException, UnicodeDecodeError, json.JSONDecodeError):
        if not finish:
            raise HermesError("truncated", "Se cortó la respuesta durante el streaming.", run_id=run_id, partial_usage=usage) from None
        usage["partial_usage"] = True
    if not finish:
        raise HermesError("truncated", "El proveedor cerró el flujo sin confirmar el final.", run_id=run_id, partial_usage=usage)
    return {"run_id": run_id, "state": "completed", "finish_reason": finish,
            "text": "".join(parts), "usage": usage, "model": model}


class HermesClient:
    """HTTP client for Hermes Agent API server (health, capabilities, models, per-run executions)."""
    provider_label = "hermes"
    requested_provider = ""

    def __init__(self, base_url="http://127.0.0.1:8642", api_key="", timeout=MODEL_RESPONSE_TIMEOUT):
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
        # A native run is submitted asynchronously. Only chat waits for the full answer.
        timeout = self.timeout if path == "/v1/chat/completions" else min(_CONTROL_TIMEOUT, self.timeout)
        try:
            with _opener().open(req, timeout=timeout) as resp:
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

    def _check_server_tools(self, caps):
        """Native Hermes uses the server profile, not the toolsets in our JSON body."""
        runtime = caps.get("runtime") or {}
        if not isinstance(runtime, dict):
            raise HermesError("invalid", "Hermes no pudo confirmar el modo de ejecución.")
        if runtime.get("tool_execution") != "server" and runtime.get("mode") != "server_agent":
            return  # Compatibility gateways enforce the per-request policy themselves.
        endpoints = caps.get("endpoints")
        route = endpoints.get("toolsets") if isinstance(endpoints, dict) else None
        if not (isinstance(route, dict) and route.get("method") == "GET" and route.get("path") == "/v1/toolsets"):
            raise HermesError("permission", "Hermes no permite comprobar las herramientas de su perfil de servidor.")
        inventory = self._request_json("GET", "/v1/toolsets")
        items = inventory.get("data")
        if (inventory.get("platform") != "api_server" or not isinstance(items, list)
                or any(not isinstance(item, dict) or item.get("enabled") is not False for item in items)):
            raise HermesError("permission", "Usa un perfil de Hermes exclusivo para Dot Chat con "
                              "platform_toolsets.api_server vacío y reinicia el gateway.")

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
        self._check_server_tools(caps)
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
        if "usage" in data:
            data["usage"] = _hermes_usage(data["usage"])
        if data.get("partial") or data.get("interrupted"):
            data["finish_reason"] = "truncated"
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

    def _model_fields(self, model):
        return {"model": model, "provider": self.requested_provider} if self.requested_provider else {"model": model}

    def start_run(self, run_id, model, messages, policy, *, max_tokens=1500, idempotency_key=None, reasoning_effort=None, metadata=None):
        """Launch an isolated per-run execution on Hermes Gateway (native /v1/runs + chat/completions fallback)."""
        if not isinstance(policy, dict) or policy.get("session_key_strategy") != "run":
            raise HermesError("permission", "La ejecución en Hermes exige aislamiento por turno (sessionKeyStrategy=run).", run_id=run_id)
        idem = str(idempotency_key or run_id)
        effective_model = self._resolve_available_model(model)
        self._check_server_tools(self.capabilities())

        # Build plain text input for native Hermes 0.23.x POST /v1/runs while preserving messages for compat servers
        parts = []
        for msg in (messages or []):
            if isinstance(msg, dict) and msg.get("content"):
                role = str(msg.get("role") or "user").upper()
                parts.append(f"[{role}]\n{msg['content']}")
        combined_input = "\n\n".join(parts).strip() or "Ejecuta el turno asignado."

        payload = {
            "run_id": run_id,
            **self._model_fields(effective_model),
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
        self._check_server_tools(self.capabilities())
        payload = {
            **self._model_fields(model),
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
                **self._model_fields(model),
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
            try:
                resp = self._request_json("POST", "/v1/runs", run_payload, run_id=run_id, idempotency_key=idem)
            except HermesError as exc:
                exc.native_run = True
                raise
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
            "usage": _hermes_usage(resp.get("usage")),
            "model": resp.get("model") or model,
        }

    def _stream_chat_completion(self, payload, *, run_id, fallback_model, idempotency_key, on_delta):
        stream_payload = dict(payload)
        stream_payload["stream"] = True
        stream_payload.setdefault("stream_options", {"include_usage": True})
        req = urllib.request.Request(self.base_url + "/v1/chat/completions", data=json.dumps(stream_payload).encode("utf-8"), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "text/event-stream")
        for key, value in self._headers(run_id=run_id, idempotency_key=idempotency_key).items():
            if key != "Accept":
                req.add_header(key, value)
        try:
            with _opener().open(req, timeout=self.timeout) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/event-stream" not in ctype:
                    raw = resp.read().decode("utf-8", "replace")
                    data = json.loads(raw) if raw.strip() else {}
                    return self._normalize_chat_response(data, run_id, fallback_model)
                answer = _read_completion_stream(resp, run_id, fallback_model, on_delta,
                                                 check_event=getattr(self, "_check_runtime", None))
                answer["usage"] = _hermes_usage(answer.get("usage"))
                return answer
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
        if resp.get("run_id") and resp["run_id"] != run_id:
            raise HermesError("invalid", "El recibo de Hermes corresponde a otro turno.", run_id=run_id)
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


def retired_nvidia_model(model, run_id=""):
    """Provide an actionable error without reflecting arbitrary gateway diagnostics."""
    identifier = f" {model}" if is_nemotron_chat_model(model) or (
        isinstance(model, str) and model in NVIDIA_RETIRED_MODELS) else ""
    return HermesError("model_retired", f"NVIDIA retiró el modelo{identifier} (HTTP 410). "
                       "Selecciona Auto u otro modelo compatible antes de reintentar.",
                       run_id=run_id, status=410)


_RETIRED_REPLY = re.compile(r"^(?:NVIDIA NIM [\s\S]{0,800}?\n\s*)?Provider said:\s*HTTP 410\b", re.I)


class NvidiaHermesClient(HermesClient):
    """Route Nemotron turns through a private Hermes Agent using its NVIDIA credentials."""

    provider_label = "nvidia"
    requested_provider = "nvidia"

    def _configured_inventory(self, *, force=False):
        now = time.monotonic()
        if not force and getattr(self, "_inventory_expires", 0) > now:
            return self._inventory
        self._inventory_expires = 0
        caps = self.capabilities()
        endpoints, features = caps.get("endpoints"), caps.get("features")
        endpoint = endpoints.get("model_options") if isinstance(endpoints, dict) else None
        if (caps.get("object") != "hermes.api_server.capabilities" or caps.get("platform") != "hermes-agent"
                or not isinstance(features, dict) or features.get("model_options") is not True
                or not isinstance(endpoint, dict)
                or endpoint.get("method") != "GET" or endpoint.get("path") != "/api/model/options"):
            raise HermesError("invalid", "El gateway no anuncia el catálogo de proveedores de Hermes Agent.")
        data = self._request_json("GET", "/api/model/options?include_unconfigured=false&refresh=false")
        provider = next((p for p in (data.get("providers") or []) if isinstance(p, dict)
                         and p.get("slug") == "nvidia" and not p.get("is_user_defined")), None)
        if not provider:
            raise HermesError("auth", "Configura NVIDIA_API_KEY en el perfil de Hermes que ejecuta el gateway.")
        listed = provider.get("models")
        if not isinstance(listed, list):
            raise HermesError("invalid", "Hermes no devolvió el catálogo de modelos NVIDIA.")
        names = list(dict.fromkeys(name for name in listed if is_nemotron_chat_model(name)))
        self._inventory = caps, names
        self._inventory_expires = now + _MODELS_CACHE_TTL
        return self._inventory

    def models(self, *, force=False):
        _, names = self._configured_inventory(force=force)
        return list(names)

    def resolve_model(self, preferred_model=None, *, automatic=True, force=False):
        if not automatic and preferred_model in NVIDIA_RETIRED_MODELS:
            raise retired_nvidia_model(preferred_model)
        names = self.models(force=force)
        selected = select_nemotron_model(names, preferred_model, automatic=automatic)
        if selected:
            return selected
        if not automatic:
            raise HermesError("invalid", f"Hermes no anuncia el modelo NVIDIA seleccionado '{preferred_model}'.")
        raise HermesError("invalid", "Hermes no anuncia ningún NVIDIA Nemotron apto para chat.")

    def _resolve_available_model(self, model):
        return self.resolve_model(model, automatic=model in (None, "", "auto", "smart"))

    def verify(self, *, required_model=None, required_tools=None):
        health = self.health()
        caps, names = self._configured_inventory(force=True)
        self._check_server_tools(caps)
        selected = self._resolve_available_model(required_model)
        if required_tools and not set(required_tools).issubset(caps.get("tools") or []):
            raise HermesError("invalid", "Hermes no anuncia las herramientas requeridas para el turno.")
        return {"ok": True, "base_url": self.base_url, "provider": "nvidia", "transport": "hermes",
                "health": health, "capabilities": caps, "model": selected, "models": list(names), "selected_model": selected,
                "session_key_strategy": "run", "kanban_disabled": True}

    @staticmethod
    def _check_runtime(data, run_id, expected_model=""):
        error = data.get("error")
        if isinstance(error, dict) and str(error.get("status") or error.get("code")) == "410":
            raise retired_nvidia_model(expected_model, run_id)
        runtime = data.get("runtime") or {}
        if not isinstance(runtime, dict):
            raise HermesError("invalid", "Hermes devolvió un identificador de proveedor ilegible.", run_id=run_id)
        requested = runtime.get("requested") or {}
        if not expected_model and isinstance(requested, dict):
            expected_model = requested.get("model")
        provider = runtime.get("provider") or data.get("provider")
        model = runtime.get("model") or data.get("model")
        if (provider and provider != "nvidia"
                or model and not is_nemotron_chat_model(model)
                or expected_model and model and model != expected_model
                or "fallback" in str(data.get("kind") or "").lower()):
            raise HermesError("provider_mismatch", "Hermes informó de una ruta distinta de NVIDIA Nemotron.",
                              run_id=run_id)

    def _normalize_run_response(self, resp, fallback_run_id="", fallback_model=""):
        self._check_runtime(resp, fallback_run_id, fallback_model)
        return self._checked_response(super()._normalize_run_response(resp, fallback_run_id, fallback_model))

    def _normalize_chat_response(self, resp, run_id, model):
        self._check_runtime(resp, run_id, model)
        return self._checked_response(super()._normalize_chat_response(resp, run_id, model))

    @staticmethod
    def _checked_response(result):
        # Hermes may wrap the upstream HTTP 410 inside an otherwise successful completion.
        text = result.get("text")
        if isinstance(text, str) and _RETIRED_REPLY.match(text.strip()):
            raise retired_nvidia_model(result.get("model"), result.get("run_id"))
        return result

    def _stream_chat_completion(self, payload, *, run_id, fallback_model, idempotency_key, on_delta):
        def guarded(delta, text):
            if not text.lstrip().lower().startswith(("nvidia nim ", "provider said:")):
                on_delta(delta, text)
        result = super()._stream_chat_completion(payload, run_id=run_id, fallback_model=fallback_model,
                                                 idempotency_key=idempotency_key, on_delta=guarded)
        return self._checked_response(result)


_OR_FREE_CACHE = {}
_OR_FREE_CACHE_TTL = 600.0
_OR_RATE_LIMITS = {}
_OR_RATE_LOCK = threading.Lock()


def _rate_limit_details(headers, body):
    """Classify explicit limits only. A 429 or an upstream name alone has no scope."""
    error = body.get("error") if isinstance(body, dict) else None
    error = error if isinstance(error, dict) else {}
    metadata = error.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    embedded = metadata.get("headers")
    hints = {str(k).lower(): str(v)[:160] for k, v in (embedded if isinstance(embedded, dict) else {}).items()}
    hints.update({str(k).lower(): str(v)[:160] for k, v in (headers or {}).items()})
    declared = str(hints.get("x-ratelimit-scope") or metadata.get("rate_limit_scope")
                   or metadata.get("scope") or "").strip().lower()
    message = str(error.get("message") or "")[:2048].lower()
    raw = str(metadata.get("raw") or "")[:4096].lower()
    account = re.search(
        r"free[ -]models?[- ]per[- ](?:day|minute)|(?:account|api[ -]?key|user)[ -]+(?:rate[ -]?)?(?:limit|quota)|"
        r"(?:rate limit|quota) (?:exceeded )?for (?:your |this )?(?:account|api[ -]?key)", message)
    if declared in ("account", "key", "user", "api_key") or account:
        scope = "account"
    elif declared in ("model", "upstream", "provider") or re.search(
            r"rate[ -]?limited upstream|upstream (?:provider )?(?:is )?(?:rate[ -]?limited|at capacity|overloaded)|"
            r"model (?:is )?(?:temporarily )?(?:at capacity|overloaded)",
            message + " " + raw):
        scope = "upstream"
    else:
        scope = "unknown"
    delays = []
    now = time.time()
    for field in ("retry-after", "x-ratelimit-reset"):
        value = hints.get(field, "").strip()
        if not value:
            continue
        try:
            number = float(value)
            if field == "x-ratelimit-reset":
                number = (number / 1000 if number >= 1e12 else number) - now
        except ValueError:
            try:
                number = parsedate_to_datetime(value).timestamp() - now
            except (TypeError, ValueError, OverflowError, OSError):
                continue
        if math.isfinite(number) and 0 < number <= 10 * 366 * 86400:
            delays.append(math.ceil(number))
    # When a reset was omitted, impose a local backoff, without claiming a provider reset time.
    return scope, max(delays, default=60)


def _quota_error(identity, scope, model, until, run_id=""):
    seconds = max(1, math.ceil(until - time.time()))
    cause = {"upstream": f"El proveedor del modelo {model} ha limitado las solicitudes",
             "account": "OpenRouter ha limitado las solicitudes de esta cuenta o clave",
             "unknown": "OpenRouter ha limitado las solicitudes sin indicar el alcance"}[scope]
    wait = f"{seconds} s" if seconds < 120 else f"{math.ceil(seconds / 60)} min"
    error = HermesError("quota", f"{cause} (HTTP 429). Espera {wait} antes de volver a intentarlo.", status=429, run_id=run_id)
    error.rate_limit_identity, error.rate_limit_scope = identity, scope
    error.retry_after, error.model, error.candidate_attempts = seconds, model, []
    error.retry_after_until = until
    return error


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
        if (urlparse(clean).hostname or "").lower().rstrip(".") == "api.openai.com":
            raise HermesError("invalid", "El destino de OpenRouter apunta a OpenAI. Corrige la URL en Conexiones.")
        if clean.endswith("/chat/completions"):
            clean = clean[:-len("/chat/completions")]
        self.base_url = clean
        self.api_key = (api_key or "").strip()
        self.timeout = float(timeout)
        self._runs = {}
        self.before_candidate = None
        self.rate_limit_identity = hashlib.sha256((self.base_url + "\0" + self.api_key).encode()).hexdigest()

    def restore_rate_limit(self, scope, model, deadline):
        if scope not in ("account", "unknown", "upstream"):
            return
        if scope == "upstream" and (not isinstance(model, str) or not model):
            return
        try:
            until = float(deadline)
        except (OverflowError, TypeError, ValueError):
            return
        key = (self.rate_limit_identity, model if scope == "upstream" else "")
        if not math.isfinite(until) or until <= time.time():
            return
        with _OR_RATE_LOCK:
            if until > (_OR_RATE_LIMITS.get(key) or {}).get("retry_after_until", 0):
                _OR_RATE_LIMITS[key] = {"scope": scope, "model": model or "", "retry_after_until": until}
            return _OR_RATE_LIMITS[key]["retry_after_until"]

    def rate_limit_snapshot(self):
        now = time.time()
        with _OR_RATE_LOCK:
            for key in [key for key, entry in _OR_RATE_LIMITS.items() if entry["retry_after_until"] <= now]:
                del _OR_RATE_LIMITS[key]
            return [dict(entry) for (identity, _), entry in _OR_RATE_LIMITS.items() if identity == self.rate_limit_identity]

    def raise_if_rate_limited(self):
        self._eligible_candidates(None)

    def _eligible_candidates(self, candidates, run_id=""):
        snapshot = self.rate_limit_snapshot()
        blocked = next((e for e in snapshot if e["scope"] != "upstream"), None)
        if not blocked:
            if candidates is None:
                return
            waits = {e["model"]: e for e in snapshot}
            ready = [model for model in candidates if model not in waits]
            if ready or not candidates:
                return ready
            blocked = min((waits[m] for m in candidates), key=lambda e: e["retry_after_until"])
        raise _quota_error(self.rate_limit_identity, blocked["scope"], blocked["model"], blocked["retry_after_until"], run_id)

    def _rate_rejection(self, headers, body, model, run_id):
        scope, delay = _rate_limit_details(headers, body)
        until = self.restore_rate_limit(scope, model, time.time() + delay)
        return _quota_error(self.rate_limit_identity, scope, model, until, run_id)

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

    def _read_endpoint(self, endpoint, *, authenticated=False):
        headers = self._headers() if authenticated else {"Accept": "application/json"}
        req = urllib.request.Request(self.base_url + endpoint, headers=headers)
        try:
            with _opener().open(req, timeout=min(8.0, self.timeout)) as response:
                data = json.loads(response.read(4 * 1024 * 1024))
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            if authenticated and status in (401, 403):
                raise HermesError("auth", "OpenRouter rechazó la clave.", status=status) from None
            raise HermesError("connection", f"OpenRouter {endpoint} devolvió HTTP {status}.", status=status) from None
        except (OSError, ValueError, HTTPException):
            raise HermesError("connection", f"No se pudo leer OpenRouter {endpoint}.") from None
        if not isinstance(data, dict) or data.get("error"):
            raise HermesError("invalid", f"Respuesta no válida de OpenRouter {endpoint}.")
        return data.get("data")

    def health(self):
        self.models(force=True)
        return {"status": "ok", "service": "openrouter-free", "free_only": True, "catalog_accessible": True}

    def capabilities(self):
        return {"tools": ["read_only", "propose_patch"], "session_key_strategy": "run", "free_only": True}

    def models(self, *, force=False):
        now = time.monotonic()
        cached = _OR_FREE_CACHE.get(self.base_url)
        if not force and cached and (now - cached[0]) < _OR_FREE_CACHE_TTL:
            return list(cached[1])
        _OR_FREE_CACHE.pop(self.base_url, None)
        catalog = self._read_endpoint("/models")
        if not isinstance(catalog, list):
            raise HermesError("invalid", "El catálogo de OpenRouter no contiene una lista de modelos.")
        discovered = [row["id"] for row in catalog if isinstance(row, dict) and isinstance(row.get("id"), str)
                      and (row["id"] == "openrouter/free" or row["id"].endswith(":free"))
                      and not row["id"].startswith("~")
                      and "text" in ((row.get("architecture") or {}).get("output_modalities") or ["text"])]
        ordered = list(dict.fromkeys([m for m in _OR_BACKUP_FREE_MODELS if m in discovered] + discovered))
        parameters = {row["id"]: frozenset(p for p in row["supported_parameters"] if isinstance(p, str))
                      for row in catalog if isinstance(row, dict) and row.get("id") in ordered
                      and isinstance(row.get("supported_parameters"), list)}
        _OR_FREE_CACHE[self.base_url] = (now, ordered, parameters)
        return list(ordered)

    def connection_status(self, *, required_model=None):
        status = dict(configured=bool(self.api_key), catalog_accessible=False, credential_verified=False,
                      models=[], base_url=self.base_url, capabilities=self.capabilities(),
                      session_key_strategy="run", kanban_disabled=True)
        errors = []
        try:
            status["models"] = self.models(force=True)
            status["catalog_accessible"] = True
            if not status["models"] or required_model and required_model not in status["models"]:
                raise HermesError("model", "El modelo solicitado no está disponible en el catálogo gratuito.")
        except HermesError as exc:
            errors.append(exc)
        try:
            key = self._read_endpoint("/key", authenticated=True)
            if not isinstance(key, dict) or not key:
                raise HermesError("invalid", "OpenRouter no confirmó la credencial.")
            status["credential_verified"] = True
        except HermesError as exc:
            errors.append(exc)
        status["ok"] = not errors
        status["kind"] = errors[0].kind if errors else ""
        status["detail"] = " ".join(str(exc) for exc in errors) or f"Clave comprobada. {len(status['models'])} modelos gratuitos disponibles."
        return status

    def verify(self, *, required_model=None, required_tools=None):
        status = self.connection_status(required_model=required_model)
        if not status["ok"]:
            raise HermesError(status["kind"], status["detail"])
        return status

    def discovery_candidates(self, route, *, previous=None):
        """Prefer available text models that advertise JSON output for short reviews."""
        self.raise_if_rate_limited()
        available = self.models()
        if not available:
            raise HermesError("invalid", "El catálogo no ofrece modelos gratuitos para buscar mejoras.")
        if not route.get("auto"):
            if route["primary_model"] not in available:
                raise HermesError("invalid", "El modelo gratuito seleccionado ya no aparece en el catálogo.")
            return self._eligible_candidates([route["primary_model"]])
        parameters = _OR_FREE_CACHE.get(self.base_url, (0, (), {}))[2]
        ordered = dict.fromkeys([*route["candidates"], *available])
        def rank(model):
            advertised = parameters.get(model, ())
            return (model == previous, not bool({"response_format", "structured_outputs"}.intersection(advertised)),
                    "reasoning" in model.lower(), model == "openrouter/free")
        return self._eligible_candidates(sorted((m for m in ordered if m in available), key=rank))

    def _candidate_chain(self, primary_model, *, allowed=None, preferred_models=None):
        first = ensure_openrouter_free_model(primary_model)
        available = self.models()
        preferred = dict.fromkeys(preferred_models if preferred_models is not None else (first, *_OR_BACKUP_FREE_MODELS, *available))
        return [model for model in preferred if model in available and
                (allowed is None or model in allowed) and
                (model.endswith(":free") or model == "openrouter/free")]

    def _call_single_candidate(self, candidate, messages, *, max_tokens, reasoning_effort, run_id, idempotency_key, on_delta=None,
                               discovery=False, discovery_json=True):
        eff_max = int(max_tokens)
        if eff_max < 1:
            raise HermesError("invalid", "Presupuesto de salida agotado.", run_id=run_id)
        eff_effort = "low" if reasoning_effort in (None, "", "minimal") else str(reasoning_effort)
        payload = {
            "model": candidate,
            "messages": messages,
            "max_tokens": eff_max,
            "reasoning": {"effort": eff_effort},
        }
        if discovery:
            advertised = _OR_FREE_CACHE.get(self.base_url, (0, (), {}))[2].get(candidate, ())
            if "reasoning" not in advertised:
                payload.pop("reasoning")
            if discovery_json and {"response_format", "structured_outputs"}.intersection(advertised):
                payload["response_format"] = {"type": "json_object"}
        if on_delta:
            stream_payload = dict(payload, stream=True, stream_options={"include_usage": True})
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
                result = _read_completion_stream(resp, run_id, candidate, on_delta)
                result["usage"]["cost_usd"] = 0.0
                return result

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
            if code == 429:
                raise self._rate_rejection({}, data, fallback_model, run_id)
            raise HermesError("quota" if code == 402 else "unknown", f"OpenRouter devolvió el error {code}.", run_id=run_id, status=code)
        choices = data.get("choices") or []
        text = ""
        finish = None
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            text = msg.get("content") or ""
            finish = choices[0].get("finish_reason")
        if not finish:
            raise HermesError("truncated", "Falta la confirmación de fin de la respuesta.", run_id=run_id, partial_usage=data.get("usage"))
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
                        toolsets=None, on_delta=None, fallback_runs=True, allowed_models=None, candidate_limit=2,
                        discovery_candidates=None, discovery_json=True):
        _ = (toolsets, fallback_runs)
        idem = str(idempotency_key or run_id)
        self._eligible_candidates(None, run_id)
        chain = self._candidate_chain(model, allowed=allowed_models, preferred_models=discovery_candidates)
        if candidate_limit is None:
            candidate_limit = len(chain)
        attempts = []
        while chain and len(attempts) < candidate_limit:
            try:
                candidate = self._eligible_candidates(chain, run_id)[0]
            except HermesError as exc:
                exc.candidate_attempts = attempts
                raise
            chain.remove(candidate)
            idx = len(attempts)
            if self.before_candidate:
                try:
                    self.before_candidate(candidate)
                except ValueError as exc:
                    # Card synchronization is a control-plane call before this candidate's inference.
                    error = HermesError("profile_sync", str(exc), run_id=run_id, status=getattr(exc, "status", 0))
                    error.candidate_attempts = list(attempts)
                    raise error from exc
            entry = {"candidate": candidate, "model": candidate, "max_tokens": int(max_tokens)}
            attempts.append(entry)
            try:
                res = self._call_single_candidate(
                    candidate,
                    messages,
                    max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort,
                    run_id=run_id,
                    idempotency_key=f"{idem}:{idx}" if idx else idem,
                    on_delta=on_delta,
                    discovery=discovery_candidates is not None,
                    discovery_json=discovery_json,
                )
                entry.update(model=res.get("model") or candidate, status=res.get("finish_reason"), usage=dict(res.get("usage") or {}))
                res["candidate_attempts"] = attempts
                res["usage"] = dict(res.get("usage") or {}, candidate_attempts=attempts)
                self._runs[run_id] = dict(res)
                if len(self._runs) > 120:
                    del self._runs[next(iter(self._runs))]
                return res
            except HermesError as exc:
                error = exc
                if error.kind == "stream_error" and error.status == 429:
                    error.retry_after_until = self.restore_rate_limit(error.rate_limit_scope, candidate, time.time() + error.retry_after)
                    error.model, error.rate_limit_identity = candidate, self.rate_limit_identity
            except urllib.error.HTTPError as exc:
                code = exc.code
                try:
                    if code == 429:
                        try:
                            body = json.loads(exc.read(16384))
                        except (TypeError, ValueError, OSError, HTTPException):
                            body = {}
                        error = self._rate_rejection(exc.headers, body, candidate, run_id)
                    else:
                        kind = "auth" if code in (401, 403) else "quota" if code == 402 else "unknown"
                        if 500 <= code < 600:
                            kind = "uncertain"
                        error = HermesError(kind, f"OpenRouter ({candidate}) devolvió HTTP {code}.", run_id=run_id, status=code)
                finally:
                    exc.close()
            except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, HTTPException, json.JSONDecodeError):
                error = HermesError("interrupted", f"Se perdió la respuesta de {candidate}.", run_id=run_id)
            entry.update(status=error.kind, http_status=error.status, usage=error.partial_usage)
            scope = getattr(error, "rate_limit_scope", "")
            if scope:
                entry.update(rate_limit_scope=scope, retry_after=error.retry_after)
            error.candidate_attempts = attempts
            can_failover = (error.status == 404 or scope == "upstream") and error.kind not in ("truncated", "stream_error")
            if not can_failover or not chain or len(attempts) >= candidate_limit:
                raise error from None
        raise HermesError("invalid", "No quedan modelos gratuitos disponibles dentro del presupuesto del encargo.", run_id=run_id)

    def start_run(self, run_id, model, messages, policy, *, max_tokens=1500, idempotency_key=None, reasoning_effort=None, metadata=None):
        options = metadata or {}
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
            allowed_models=options.get("allowed_models"),
            candidate_limit=options.get("candidate_limit", 2),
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


def execute_patch_locally(repo, base_sha, path, patch_payload, allowed_paths, policy, *, checkpoint=None,
                          branch_ref=None, expected_head=None, test_command=None, commit_message="hermes isolated patch",
                          create=False, focal_tests=None, goal="", intermediate=False, test_runner=None):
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
                                 goal=goal, intermediate=intermediate, test_runner=test_runner)
        applied["smoke"] = smoke
        if not smoke["ok"]:
            stage = "unit" if "unitario focal" in smoke["summary"] else "smoke"
            raise CandidateTestFailure(stage, smoke, norm_path)
        if test_command:
            tests = run_isolated_tests(repo, applied["sha"], test_command, test_runner=test_runner)
            if not tests["ok"]:
                raise CandidateTestFailure("unit", tests, norm_path)
            applied["tests"] = tests
            if smoke.get("behavior"):
                tests["behavior"] = smoke["behavior"]
                tests["summary"] += " · " + smoke["summary"]
        else:
            applied["tests"] = smoke
        if checkpoint:
            checkpoint(applied)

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
