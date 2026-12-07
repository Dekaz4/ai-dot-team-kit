"""Paperclip orchestration client and official hermes_gateway adapter configuration."""
from http.client import HTTPException
import json
import socket
import urllib.error
from urllib.parse import quote, urlencode
import urllib.request

from .hermes import validate_private_hermes_url
from .providers import NoRedirect, validate_service_url


class PaperclipError(ValueError):
    """Structured redacted Paperclip API error."""

    def __init__(self, kind, message, *, status=0, data=None):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.data = data or {}


def hermes_gateway_adapter_config(hermes_url, model, policy, *, secret_ref="HERMES_API_KEY", concurrency=1):
    """Build Paperclip's official hermes_gateway adapter config with per-run isolation."""
    clean_hermes = validate_private_hermes_url(hermes_url)
    if not isinstance(policy, dict):
        raise PaperclipError("invalid", "Falta la política de aislamiento del perfil.")
    if int(concurrency) != 1:
        raise PaperclipError("invalid", "La concurrencia del piloto debe mantenerse en 1 por perfil.")
    return {
        "adapterType": "hermes_gateway",
        "adapterConfig": {
            "endpoint": clean_hermes,
            "authSecretRef": secret_ref,
            "model": model,
            "sessionKeyStrategy": "run",
            "kanbanDisabled": True,
            "concurrency": 1,
            "memoryScope": policy.get("memory_scope", "none"),
            "readOnly": bool(policy.get("read_only", True)),
            "tools": list(policy.get("tools", ["read_only"])),
            "allowedPaths": list(policy.get("allowed_paths", [])),
        },
    }


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


class PaperclipClient:
    """REST client for Paperclip (single queue, projects, agent sync, issues, runs, events, costs)."""

    def __init__(self, base_url="http://127.0.0.1:3100", api_key="", timeout=20.0):
        self.base_url = validate_service_url(base_url, allow_private_http=True)
        self.api_key = (api_key or "").strip()
        self.timeout = float(timeout)

    def _headers(self, *, idempotency_key=""):
        headers = {
            "Accept": "application/json",
            "User-Agent": "DotChat-PaperclipClient/1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if idempotency_key:
            headers["Idempotency-Key"] = str(idempotency_key)
        return headers

    def _request_json(self, method, path, payload=None, *, query=None, idempotency_key=""):
        qs = ("?" + urlencode({k: v for k, v in query.items() if v is not None})) if query else ""
        url = self.base_url + path + qs
        headers = self._headers(idempotency_key=idempotency_key)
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
            body = {}
            try:
                raw_err = exc.read(65536)
                if raw_err:
                    body = json.loads(raw_err.decode("utf-8"))
            except Exception:
                body = {}
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            if code in (401, 403):
                raise PaperclipError("auth", "Paperclip rechazó las credenciales o permisos.", status=code) from None
            if code == 404:
                raise PaperclipError("not_found", f"Recurso no encontrado en Paperclip ({path}).", status=code) from None
            if code == 409:
                msg = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), str) else "Conflicto en la cola de Paperclip."
                raise PaperclipError("conflict", msg, status=code, data=body if isinstance(body, dict) else {}) from None
            raise PaperclipError("unknown", f"Paperclip devolvió HTTP {code}.", status=code) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise PaperclipError("timeout", "Tiempo de espera agotado al conectar con Paperclip.") from None
            raise PaperclipError("connection", "No se pudo conectar con Paperclip.") from None
        except (TimeoutError, socket.timeout):
            raise PaperclipError("timeout", "Tiempo de espera agotado durante la operación con Paperclip.") from None
        except (OSError, HTTPException):
            raise PaperclipError("uncertain", "Se cortó la conexión con Paperclip tras enviar la petición.") from None
        if not raw:
            return {"status": status}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise PaperclipError("uncertain", "Paperclip devolvió una respuesta incompleta o ilegible.") from None
        if not isinstance(parsed, dict):
            return {"items": parsed}
        return parsed

    def health(self):
        try:
            return self._request_json("GET", "/api/health")
        except PaperclipError as exc:
            if exc.kind == "not_found":
                return self._request_json("GET", "/health")
            raise

    def ensure_project(self, company_id, name, repo_root, meta=None):
        cid = company_id or "default"
        payload = {
            "name": name,
            "repo_root": repo_root,
            "meta": dict(meta or {}),
        }
        return self._request_json(
            "POST",
            f"/api/companies/{quote(cid, safe='')}/projects",
            payload,
            idempotency_key=f"project:{cid}:{repo_root}",
        )

    def sync_agent(self, company_id, spec):
        cid = company_id or "default"
        return self._request_json(
            "POST",
            f"/api/companies/{quote(cid, safe='')}/agents/sync",
            spec,
            idempotency_key=f"agent:{cid}:{spec.get('profile_id', spec.get('name', 'agent'))}",
        )

    def approve_onboarding(self, company_id, approval_id, approved_by="local-operator"):
        cid = company_id or "default"
        return self._request_json(
            "POST",
            f"/api/companies/{quote(cid, safe='')}/approvals/{quote(str(approval_id), safe='')}/approve",
            {"approved_by": approved_by},
            idempotency_key=f"approve:{approval_id}",
        )

    def list_issues(self, project_id):
        return self._request_json("GET", f"/api/projects/{quote(str(project_id), safe='')}/issues")

    def find_issue_by_key(self, project_id, idempotency_key):
        data = self._request_json(
            "GET",
            f"/api/projects/{quote(str(project_id), safe='')}/issues",
            query={"idempotency_key": idempotency_key},
        )
        items = data.get("issues") or data.get("items") or []
        for item in items:
            if isinstance(item, dict) and item.get("idempotency_key") == idempotency_key:
                return item
        return data.get("issue") if isinstance(data.get("issue"), dict) else None

    def create_issue(self, project_id, *, title, criteria, path, base_sha, idempotency_key,
                     assignee_id=None, reviewer_id=None, metadata=None):
        payload = {
            "title": title,
            "criteria": list(criteria),
            "path": path,
            "base_sha": base_sha,
            "idempotency_key": idempotency_key,
            "assignee_id": assignee_id,
            "reviewer_id": reviewer_id,
            "metadata": dict(metadata or {}),
        }
        return self._request_json(
            "POST",
            f"/api/projects/{quote(str(project_id), safe='')}/issues",
            payload,
            idempotency_key=idempotency_key,
        )

    def get_issue(self, issue_id):
        return self._request_json("GET", f"/api/issues/{quote(str(issue_id), safe='')}")

    def update_issue(self, issue_id, payload, *, idempotency_key=""):
        return self._request_json(
            "PATCH",
            f"/api/issues/{quote(str(issue_id), safe='')}",
            payload,
            idempotency_key=idempotency_key,
        )

    def claim_issue(self, issue_id, agent_id, run_id, phase):
        return self._request_json(
            "POST",
            f"/api/issues/{quote(str(issue_id), safe='')}/claim",
            {"agent_id": agent_id, "run_id": run_id, "phase": phase},
            idempotency_key=f"claim:{issue_id}:{run_id}",
        )

    def post_comment(self, issue_id, *, author, body, evidence=None, idempotency_key=""):
        return self._request_json(
            "POST",
            f"/api/issues/{quote(str(issue_id), safe='')}/comments",
            {"author": author, "body": body, "evidence": dict(evidence or {})},
            idempotency_key=idempotency_key,
        )

    def list_events(self, issue_id, since_id=None):
        return self._request_json(
            "GET",
            f"/api/issues/{quote(str(issue_id), safe='')}/events",
            query={"since_id": since_id} if since_id is not None else None,
        )

    def start_run(self, issue_id, *, agent_id, run_id, phase, idempotency_key, payload=None):
        return self._request_json(
            "POST",
            f"/api/issues/{quote(str(issue_id), safe='')}/runs",
            {
                "agent_id": agent_id,
                "run_id": run_id,
                "phase": phase,
                "idempotency_key": idempotency_key,
                "payload": dict(payload or {}),
            },
            idempotency_key=idempotency_key,
        )

    def get_run(self, run_id):
        return self._request_json("GET", f"/api/runs/{quote(str(run_id), safe='')}")

    def cancel_run(self, run_id, reason="cancelled"):
        return self._request_json(
            "POST",
            f"/api/runs/{quote(str(run_id), safe='')}/cancel",
            {"reason": reason},
            idempotency_key=f"cancel:{run_id}",
        )

    def get_run_cost(self, run_id):
        return self._request_json("GET", f"/api/runs/{quote(str(run_id), safe='')}/cost")

    def test_pairing_event(self, *, channel="chatgpt-dot", room_id=""):
        return self._request_json(
            "POST",
            "/api/pairing/test",
            {"channel": channel, "room_id": room_id},
            idempotency_key=f"pairing-test:{channel}:{room_id}",
        )
