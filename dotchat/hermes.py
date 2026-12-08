"""Private Hermes Agent Gateway client with strict per-run isolation and local DotKit validation."""
import hashlib
from http.client import HTTPException
import json
import re
import socket
import time
import urllib.error
from urllib.parse import quote, urlparse
import urllib.request

from dotkit.validators import apply_isolated_patch, run_isolated_tests, valid_scope_path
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

    def start_run(self, run_id, model, messages, policy, *, max_tokens=1500, idempotency_key=None, reasoning_effort=None, metadata=None):
        """Launch an isolated per-run execution on Hermes Gateway (native /v1/runs + chat/completions fallback)."""
        if not isinstance(policy, dict) or policy.get("session_key_strategy") != "run":
            raise HermesError("permission", "La ejecución en Hermes exige aislamiento por turno (sessionKeyStrategy=run).", run_id=run_id)
        idem = str(idempotency_key or run_id)
        effective_model = model
        try:
            avail = self.models()
            if avail and effective_model not in avail:
                effective_model = avail[0]
        except HermesError:
            pass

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
                chat_payload = {
                    "model": effective_model,
                    "messages": messages,
                    "max_tokens": int(max_tokens),
                }
                resp = self._request_json("POST", "/v1/chat/completions", chat_payload, run_id=run_id, idempotency_key=idem)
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
                    "model": resp.get("model") or effective_model,
                }
            raise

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
                normalized.append({"search": search, "replace": replace})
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


def execute_patch_locally(repo, base_sha, path, patch_payload, allowed_paths, policy, *,
                          branch_ref=None, expected_head=None, test_command=None, commit_message="hermes isolated patch", create=False):
    """Validate profile policy, apply patch via DotKit validators without host writes, and optionally run isolated tests."""
    norm_path = _normalize_scope_path(path)
    assert_profile_permissions(policy, "propose_patch", norm_path)
    raw_edits = patch_payload.get("edits") if isinstance(patch_payload, dict) else None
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
    applied = apply_isolated_patch(
        repo,
        base_sha,
        norm_path,
        allowed_paths=allowed_paths,
        content=patch_payload.get("content") if isinstance(patch_payload, dict) else None,
        edits=edits,
        branch_ref=branch_ref,
        expected_head=expected_head,
        commit_message=commit_message,
        create=create,
    )
    if test_command:
        applied["tests"] = run_isolated_tests(repo, applied["sha"], test_command)
    return applied
