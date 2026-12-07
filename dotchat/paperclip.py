"""Paperclip orchestration client (native paperclipai 2026.1202.0 API + compatible test endpoints)."""
import hashlib
from http.client import HTTPException
import json
import re
import socket
import urllib.error
from urllib.parse import quote, urlencode
import urllib.request

from .hermes import validate_private_hermes_url
from .providers import NoRedirect, validate_service_url

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)

_ROLE_MAP = {
    "review": "qa",
    "qa": "qa",
    "verify": "qa",
    "security": "security",
    "auditor": "security",
    "frontend": "designer",
    "ux": "designer",
    "design": "designer",
    "product": "pm",
    "pm": "pm",
    "devops": "devops",
    "infra": "devops",
}

_STATUS_MAP = {
    "open": "todo",
    "ready": "todo",
    "changes_requested": "todo",
    "reopened": "todo",
    "running": "in_progress",
    "in_progress": "in_progress",
    "in_review": "in_review",
    "approved": "in_review",
    "closed": "done",
    "done": "done",
    "paused": "blocked",
    "blocked": "blocked",
    "review_stop": "blocked",
    "uncertain": "blocked",
    "cancelled": "cancelled",
}


class PaperclipError(ValueError):
    """Structured redacted Paperclip API error."""

    def __init__(self, kind, message, *, status=0, data=None):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.data = data or {}


def hermes_gateway_adapter_config(hermes_url, model, policy, *, secret_ref="HERMES_API_KEY", concurrency=1,
                                  api_key="", paperclip_url="http://127.0.0.1:3100"):
    """Build Paperclip's official hermes_gateway adapter config with per-run isolation."""
    clean_hermes = validate_private_hermes_url(hermes_url)
    if not isinstance(policy, dict):
        raise PaperclipError("invalid", "Falta la política de aislamiento del perfil.")
    if int(concurrency) != 1:
        raise PaperclipError("invalid", "La concurrencia del piloto debe mantenerse en 1 por perfil.")
    cfg = {
        "apiBaseUrl": clean_hermes,
        "paperclipApiUrl": validate_service_url(paperclip_url or "http://127.0.0.1:3100", allow_private_http=True),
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
    }
    if api_key:
        cfg["apiKey"] = str(api_key).strip()
    return {
        "adapterType": "hermes_gateway",
        "adapterConfig": cfg,
    }


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def _is_uuid(value):
    return isinstance(value, str) and bool(_UUID_RE.fullmatch(value.strip()))


def _native_role(profile_id, role_kind="execute"):
    if role_kind == "verify":
        return "qa"
    key = str(profile_id or "").strip().lower()
    for token, mapped in _ROLE_MAP.items():
        if token in key:
            return mapped
    return "engineer"


class PaperclipClient:
    """REST client for Paperclip (native paperclipai 2026.x + compatibility fallback)."""

    def __init__(self, base_url="http://127.0.0.1:3100", api_key="", timeout=20.0):
        self.base_url = validate_service_url(base_url, allow_private_http=True)
        self.api_key = (api_key or "").strip()
        self.timeout = float(timeout)
        self._company_id = ""

    def _headers(self, *, idempotency_key=""):
        headers = {
            "Accept": "application/json",
            "User-Agent": "DotChat-PaperclipClient/1.1",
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
            detail = ""
            if isinstance(body, dict) and isinstance(body.get("error"), str):
                detail = f": {body['error'][:180]}"
            if code in (401, 403):
                raise PaperclipError("auth", "Paperclip rechazó las credenciales o permisos.", status=code) from None
            if code == 404:
                raise PaperclipError("not_found", f"Recurso no encontrado en Paperclip ({path}).", status=code) from None
            if code == 409:
                msg = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), str) else "Conflicto en la cola de Paperclip."
                raise PaperclipError("conflict", msg, status=code, data=body if isinstance(body, dict) else {}) from None
            raise PaperclipError("unknown", f"Paperclip devolvió HTTP {code}{detail}", status=code, data=body if isinstance(body, dict) else {}) from None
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

    def ensure_company(self, company_id="", preferred_name="Dekaz"):
        """Resolve a valid Paperclip company UUID (never send literal 'default' to a real UUID server)."""
        if _is_uuid(company_id):
            self._company_id = company_id.strip()
            return self._company_id
        if _is_uuid(self._company_id):
            return self._company_id
        try:
            data = self._request_json("GET", "/api/companies")
            items = data.get("items") if isinstance(data.get("items"), list) else data.get("companies", [])
            active = [c for c in items if isinstance(c, dict) and c.get("id") and c.get("status") != "archived"]
            if active:
                self._company_id = str(active[0]["id"])
                return self._company_id
            created = self._request_json("POST", "/api/companies", {"name": preferred_name, "budgetMonthlyCents": 0})
            if created.get("id"):
                self._company_id = str(created["id"])
                return self._company_id
        except PaperclipError as exc:
            if exc.kind == "not_found":
                # Compatible mock/lightweight server without /api/companies
                return company_id or "default"
            raise
        return company_id or "default"

    def ensure_project(self, company_id, name, repo_root, meta=None):
        cid = self.ensure_company(company_id)
        # First check existing projects on native Paperclip to stay strictly idempotent
        try:
            listed = self._request_json("GET", f"/api/companies/{quote(cid, safe='')}/projects")
            items = listed.get("items") if isinstance(listed.get("items"), list) else listed.get("projects", [])
            norm_root = str(repo_root or "").strip().lower()
            for proj in items:
                if not isinstance(proj, dict):
                    continue
                workspaces = proj.get("workspaces") or []
                primary_ws = proj.get("primaryWorkspace") or {}
                cwds = [str(w.get("cwd", "")).strip().lower() for w in [*workspaces, primary_ws] if isinstance(w, dict)]
                if norm_root and (norm_root in cwds or norm_root in str(proj.get("description") or "").lower()):
                    return proj
                if proj.get("name") == name:
                    return proj
        except PaperclipError as exc:
            if exc.kind != "not_found":
                raise

        idem_hash = hashlib.sha256(f"{cid}:{repo_root}".encode("utf-8")).hexdigest()[:24]
        payload = {
            "name": name,
            "description": f"Dot Chat repo: {repo_root}",
            "status": "in_progress",
            "idempotencyKey": f"dotchat-proj-{idem_hash}",
            "workspace": {
                "name": name,
                "sourceType": "local_path",
                "cwd": repo_root,
                "isPrimary": True,
            },
            # Compatible fields for lightweight/test servers (stripped by Paperclip Zod non-strict object)
            "repo_root": repo_root,
            "meta": dict(meta or {}),
        }
        return self._request_json(
            "POST",
            f"/api/companies/{quote(cid, safe='')}/projects",
            payload,
            idempotency_key=f"project:{cid}:{idem_hash}",
        )

    def sync_agent(self, company_id, spec):
        cid = self.ensure_company(company_id)
        pid = spec.get("profile_id") or spec.get("name", "agent")
        # Try native Paperclip GET /api/companies/{cid}/agents first
        try:
            listed = self._request_json("GET", f"/api/companies/{quote(cid, safe='')}/agents")
            items = listed.get("items") if isinstance(listed.get("items"), list) else listed.get("agents", [])
            for ag in items:
                if not isinstance(ag, dict):
                    continue
                meta = ag.get("metadata") if isinstance(ag.get("metadata"), dict) else {}
                if meta.get("profile_id") == pid or str(ag.get("name", "")).casefold() == str(spec.get("name", "")).casefold():
                    # Keep existing agent's adapterConfig up to date (e.g., apiBaseUrl/apiKey/paperclipApiUrl)
                    new_cfg = dict(spec.get("adapterConfig") or {})
                    if new_cfg and ag.get("id"):
                        try:
                            updated = self._request_json(
                                "PATCH",
                                f"/api/agents/{quote(str(ag['id']), safe='')}",
                                {"adapterType": spec.get("adapterType") or "hermes_gateway", "adapterConfig": new_cfg},
                            )
                            if isinstance(updated, dict) and updated.get("id"):
                                ag = updated
                        except PaperclipError:
                            pass
                        if ag.get("lifecycleState") not in ("ready", "active", None):
                            try:
                                retried = self._request_json("POST", f"/api/agents/{quote(str(ag['id']), safe='')}/lifecycle/retry", {})
                                if isinstance(retried, dict) and retried.get("id"):
                                    ag = retried
                            except PaperclipError:
                                pass
                    return {
                        "agent_id": ag["id"],
                        "agent": ag,
                        "status": ag.get("status", "active"),
                        "approval_required": ag.get("status") == "pending_approval",
                        "approval_id": ag.get("approvalId") or "",
                    }
            # Create native Paperclip agent
            native_payload = {
                "name": spec.get("name") or pid,
                "role": _native_role(pid, spec.get("role_kind", "execute")),
                "title": spec.get("role") or pid,
                "capabilities": (spec.get("reason") or spec.get("deliverable") or f"Perfil {pid}")[:500],
                "adapterType": spec.get("adapterType") or "hermes_gateway",
                "adapterConfig": dict(spec.get("adapterConfig") or {}),
                "budgetMonthlyCents": 0,
                "metadata": {
                    "profile_id": pid,
                    "role_kind": spec.get("role_kind", "execute"),
                    "source": "dotchat",
                },
            }
            created = self._request_json(
                "POST",
                f"/api/companies/{quote(cid, safe='')}/agents",
                native_payload,
                idempotency_key=f"agent:{cid}:{pid}",
            )
            ag_obj = created.get("agent") if isinstance(created.get("agent"), dict) else created
            if ag_obj.get("id") and ag_obj.get("lifecycleState") not in ("ready", "active", None, "pending_approval"):
                try:
                    retried = self._request_json("POST", f"/api/agents/{quote(str(ag_obj['id']), safe='')}/lifecycle/retry", {})
                    if isinstance(retried, dict) and retried.get("id"):
                        ag_obj = retried
                except PaperclipError:
                    pass
            return {
                "agent_id": ag_obj.get("id") or created.get("agent_id") or f"agent-{pid}",
                "agent": ag_obj,
                "status": ag_obj.get("status", "active"),
                "approval_required": bool(created.get("approval_required") or ag_obj.get("status") == "pending_approval"),
                "approval_id": created.get("approval_id") or (created.get("approval") or {}).get("id") or "",
            }
        except PaperclipError as exc:
            if exc.kind != "not_found":
                raise
        # Fallback to /agents/sync for mock/legacy servers
        return self._request_json(
            "POST",
            f"/api/companies/{quote(cid, safe='')}/agents/sync",
            spec,
            idempotency_key=f"agent:{cid}:{pid}",
        )

    def approve_onboarding(self, company_id, approval_id, approved_by="local-operator"):
        cid = self.ensure_company(company_id)
        try:
            return self._request_json(
                "POST",
                f"/api/approvals/{quote(str(approval_id), safe='')}/approve",
                {"decisionNote": f"Aprobado desde Dot Chat ({approved_by})"},
                idempotency_key=f"approve:{approval_id}",
            )
        except PaperclipError as exc:
            if exc.kind != "not_found":
                raise
        return self._request_json(
            "POST",
            f"/api/companies/{quote(cid, safe='')}/approvals/{quote(str(approval_id), safe='')}/approve",
            {"approved_by": approved_by},
            idempotency_key=f"approve:{approval_id}",
        )

    def list_issues(self, project_id, *, company_id=""):
        cid = self.ensure_company(company_id)
        try:
            data = self._request_json(
                "GET",
                f"/api/companies/{quote(cid, safe='')}/issues",
                query={"projectId": project_id} if project_id else None,
            )
            items = data.get("items") if isinstance(data.get("items"), list) else data.get("issues", [])
            if project_id:
                items = [i for i in items if isinstance(i, dict) and (i.get("projectId") == project_id or i.get("project_id") == project_id or not (i.get("projectId") or i.get("project_id")))]
            return {"issues": items}
        except PaperclipError as exc:
            if exc.kind != "not_found":
                raise
        return self._request_json("GET", f"/api/projects/{quote(str(project_id), safe='')}/issues")

    def find_issue_by_key(self, project_id, idempotency_key, *, company_id=""):
        marker = f"[dotchat-key:{idempotency_key}]"
        cid = self.ensure_company(company_id)
        try:
            listing = self.list_issues(project_id, company_id=cid)
            for item in listing.get("issues") or []:
                if not isinstance(item, dict):
                    continue
                if item.get("idempotency_key") == idempotency_key or marker in str(item.get("description") or ""):
                    return item
            return None
        except PaperclipError as exc:
            if exc.kind != "not_found":
                raise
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
                     assignee_id=None, reviewer_id=None, metadata=None, company_id=""):
        cid = self.ensure_company(company_id)
        crit_lines = "\n".join(f"- {c}" for c in criteria)
        desc = (
            f"Archivo autorizado: `{path}`\n"
            f"Base Git: `{base_sha}`\n"
            f"Criterios:\n{crit_lines}\n\n"
            f"[dotchat-key:{idempotency_key}]"
        )
        native_payload = {
            "title": title,
            "description": desc,
            "status": "todo",
        }
        if _is_uuid(project_id):
            native_payload["projectId"] = project_id
        if _is_uuid(assignee_id):
            native_payload["assigneeAgentId"] = assignee_id

        try:
            return self._request_json(
                "POST",
                f"/api/companies/{quote(cid, safe='')}/issues",
                native_payload,
                idempotency_key=idempotency_key,
            )
        except PaperclipError as exc:
            if exc.kind != "not_found":
                raise

        compat_payload = {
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
            compat_payload,
            idempotency_key=idempotency_key,
        )

    def get_issue(self, issue_id):
        return self._request_json("GET", f"/api/issues/{quote(str(issue_id), safe='')}")

    def update_issue(self, issue_id, payload, *, idempotency_key=""):
        body = dict(payload or {})
        raw_state = str(body.get("state") or "").lower()
        if raw_state and "status" not in body and raw_state in _STATUS_MAP:
            body["status"] = _STATUS_MAP[raw_state]
        return self._request_json(
            "PATCH",
            f"/api/issues/{quote(str(issue_id), safe='')}",
            body,
            idempotency_key=idempotency_key,
        )

    def claim_issue(self, issue_id, agent_id, run_id, phase):
        try:
            return self._request_json(
                "POST",
                f"/api/issues/{quote(str(issue_id), safe='')}/claim",
                {"agent_id": agent_id, "run_id": run_id, "phase": phase},
                idempotency_key=f"claim:{issue_id}:{run_id}",
            )
        except PaperclipError as exc:
            if exc.kind == "not_found":
                # Native Paperclip tracks status directly via PATCH /api/issues/:id
                st = "in_review" if phase == "verify" else "in_progress"
                return self.update_issue(issue_id, {"status": st}, idempotency_key=f"claim:{issue_id}:{run_id}")
            raise

    def post_comment(self, issue_id, *, author, body, evidence=None, idempotency_key=""):
        ev = dict(evidence or {})
        formatted_body = f"**{author}**: {body}" if author else str(body)
        if ev:
            ev_tags = " · ".join(f"{k}={v}" for k, v in ev.items() if v and k != "kind")
            if ev_tags:
                formatted_body += f"\n\n_{ev.get('kind', 'evidencia')}: {ev_tags}_"
        payload = {"body": formatted_body, "author": author, "evidence": ev}
        return self._request_json(
            "POST",
            f"/api/issues/{quote(str(issue_id), safe='')}/comments",
            payload,
            idempotency_key=idempotency_key,
        )

    def list_events(self, issue_id, since_id=None):
        try:
            return self._request_json(
                "GET",
                f"/api/issues/{quote(str(issue_id), safe='')}/events",
                query={"since_id": since_id} if since_id is not None else None,
            )
        except PaperclipError as exc:
            if exc.kind == "not_found":
                return self._request_json("GET", f"/api/issues/{quote(str(issue_id), safe='')}/comments")
            raise

    def start_run(self, issue_id, *, agent_id, run_id, phase, idempotency_key, payload=None):
        try:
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
        except PaperclipError as exc:
            if exc.kind == "not_found":
                # Native Paperclip: Dot Chat executes Hermes directly and mirrors run start as status + comment
                st = "in_review" if phase == "verify" else "in_progress"
                self.update_issue(issue_id, {"status": st}, idempotency_key=f"st:{run_id}")
                return {"run_id": run_id, "state": "running", "issue_id": issue_id, "phase": phase}
            raise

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
