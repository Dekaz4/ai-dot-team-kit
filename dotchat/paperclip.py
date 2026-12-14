"""Paperclip orchestration client (native paperclipai 2026.1202.0 API + compatible test endpoints)."""
import hashlib
from http.client import HTTPException
import json
import re
import socket
import urllib.error
from urllib.parse import quote, urlencode
import urllib.request
import uuid

from .hermes import validate_private_hermes_url
from .providers import NoRedirect, validate_service_url

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
MASTER_MODEL = "gpt-6.2-astra"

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
                                  api_key="", paperclip_url="http://127.0.0.1:3100", instructions="", direct_worker=True):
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
        # The gateway adapter forwards the model through payloadTemplate.
        "payloadTemplate": {"model": model},
    }
    if instructions:
        cfg["instructions"] = instructions
    if api_key:
        cfg["apiKey"] = str(api_key).strip()
    return {
        "adapterType": "hermes_gateway",
        "adapterConfig": cfg,
        **({"runtimeConfig": direct_worker_runtime()} if direct_worker else {}),
    }


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def direct_worker_runtime():
    return {"heartbeat": {"enabled": False, "wakeOnDemand": False, "maxConcurrentRuns": 1}}


def recording_adapter_config(endpoint, model):
    """Paperclip has no manual adapter. Keep a portable, inert process for this local worker."""
    return {
        "adapterType": "process",
        "adapterConfig": {"command": "node", "args": ["-e", "process.exit(0)"],
                          "model": model, "dotchatEndpoint": endpoint},
        "runtimeConfig": direct_worker_runtime(),
    }


def _is_uuid(value):
    return isinstance(value, str) and bool(_UUID_RE.fullmatch(value.strip()))


def _workspace_key(path):
    value = str(path or "").strip()
    if re.match(r"^[a-z]:[/\\]|^[/\\]{2}", value, re.I):
        return value.replace("\\", "/").rstrip("/").casefold()
    return value.rstrip("/") or value


def _agent_shortname_conflict(exc):
    return exc.kind == "conflict" and "shortname" in str(exc).casefold() and "already in use" in str(exc).casefold()


def _agent_update_needed(existing_agent, update_payload):
    """Compare material non-secret fields before issuing redundant PATCH calls."""
    if not isinstance(existing_agent, dict) or not isinstance(update_payload, dict):
        return True
    for field in ("name", "role", "title", "capabilities", "adapterType"):
        if field in update_payload and existing_agent.get(field) != update_payload.get(field):
            return True
    if "reportsTo" in update_payload and existing_agent.get("reportsTo") != update_payload.get("reportsTo"):
        return True
    for key, value in (update_payload.get("runtimeConfig", {}).get("heartbeat") or {}).items():
        if ((existing_agent.get("runtimeConfig") or {}).get("heartbeat") or {}).get(key) != value:
            return True
    want_meta = update_payload.get("metadata")
    have_meta = existing_agent.get("metadata")
    if isinstance(want_meta, dict):
        if not isinstance(have_meta, dict):
            return True
        for k, v in want_meta.items():
            if have_meta.get(k) != v:
                return True
    want_ac = update_payload.get("adapterConfig")
    have_ac = existing_agent.get("adapterConfig")
    if isinstance(want_ac, dict):
        if not isinstance(have_ac, dict):
            return True
        for k, v in want_ac.items():
            if k in ("apiKey", "api_key"):
                continue
            if have_ac.get(k) != v:
                return True
    return False


def _native_role(profile_id, role_kind="execute"):
    if role_kind == "coordinator":
        return "ceo"
    if role_kind == "verify":
        return "qa"
    key = str(profile_id or "").strip().lower()
    for token, mapped in _ROLE_MAP.items():
        if token in key:
            return mapped
    return "engineer"


def _company_coordinator(agents, company_id):
    return next((a for a in agents if isinstance(a, dict) and a.get("role") == "ceo" and _is_uuid(a.get("id"))
                 and (a.get("metadata") or {}).get("source") == "dotchat"
                 and (a.get("metadata") or {}).get("role_kind") == "coordinator"
                 and (a.get("metadata") or {}).get("dotchat_room_id") == f"dotchat-company:{company_id}"
                 and a.get("status") not in ("pending_approval", "terminated", "archived")), None)


class PaperclipClient:
    """REST client for Paperclip (native paperclipai 2026.x + compatibility fallback)."""

    def __init__(self, base_url="http://127.0.0.1:3100", api_key="", timeout=20.0, *, record_only=False):
        self.base_url = validate_service_url(base_url, allow_private_http=True)
        self.api_key = (api_key or "").strip()
        self.timeout = float(timeout)
        self._company_id = ""
        self.record_only = record_only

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
        norm_root = _workspace_key(repo_root)
        description_prefix = "Dot Chat repo: "
        # First check existing projects on native Paperclip to stay strictly idempotent
        try:
            listed = self._request_json("GET", f"/api/companies/{quote(cid, safe='')}/projects")
            items = listed.get("items") if isinstance(listed.get("items"), list) else listed.get("projects", [])
            for proj in items:
                if not isinstance(proj, dict):
                    continue
                workspaces = proj.get("workspaces") or []
                primary_ws = proj.get("primaryWorkspace") or {}
                cwds = [_workspace_key(w.get("cwd")) for w in [*workspaces, primary_ws] if isinstance(w, dict)]
                description = str(proj.get("description") or "")
                described_cwd = description.removeprefix(description_prefix) if description.startswith(description_prefix) else ""
                if norm_root and (norm_root in cwds or norm_root == _workspace_key(described_cwd)):
                    return proj
                if not norm_root and proj.get("name") == name:
                    return proj
        except PaperclipError as exc:
            if exc.kind != "not_found":
                raise

        idem_hash = hashlib.sha256(f"{cid}:{norm_root}".encode("utf-8")).hexdigest()[:24]
        payload = {
            "name": name,
            "description": description_prefix + str(repo_root),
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
        pid = spec["profile_id"]
        room_id = spec.get("room_id")
        if not isinstance(room_id, str) or not room_id:
            raise PaperclipError("invalid", "Falta la identidad de la sala para sincronizar este agente.")
        member_id = spec.get("member_id")
        scoped_role = f"member:{member_id}" if member_id else f"profile:{pid}"
        identity = hashlib.sha256(f"{room_id}\0{scoped_role}".encode("utf-8")).hexdigest()
        idem_key = f"agent:{cid}:{identity}"
        capabilities = "\n".join(filter(None, (
            spec.get("responsibility"), spec.get("deliverable"),
            ", ".join(spec.get("skills") or []),
        ))) or spec.get("reason") or f"Perfil {pid}"
        metadata = {
            "profile_id": pid,
            "role_kind": spec.get("role_kind", "execute"),
            "source": "dotchat",
            "dotchat_room_id": room_id,
            "dotchat_project_id": spec.get("project_id"),
            "dotchat_member_id": member_id,
            "dotchat_role_profile_id": spec.get("role_profile_id") or pid,
            "dotchat_requested_provider": spec.get("provider", "openai"),
            "dotchat_identity": identity,
            "dotchat_requested_model": spec.get("requested_model", "auto"),
        }
        fields = {
            "name": spec.get("name") or pid,
            "role": _native_role(spec.get("role_profile_id") or pid, spec.get("role_kind", "execute")),
            "title": spec.get("role") or pid,
            "capabilities": capabilities[:500],
            "adapterType": spec.get("adapterType") or "hermes_gateway",
            "adapterConfig": dict(spec.get("adapterConfig") or {}),
        }
        if spec.get("runtimeConfig"):
            fields["runtimeConfig"] = dict(spec["runtimeConfig"])
        if spec.get("model"):
            metadata["dotchat_model"] = spec["model"]
            metadata["dotchat_execution"] = "direct" if spec.get("adapterType") == "process" else "gateway"
        collection = f"/api/companies/{quote(cid, safe='')}/agents"
        try:
            listed = self._request_json("GET", collection)
        except PaperclipError as exc:
            if exc.kind != "not_found":
                raise
            # Lightweight servers can key this endpoint by profile_id instead of the request header.
            synced = self._request_json(
                "POST", collection + "/sync",
                {**spec, "profile_id": "dotchat-" + identity[:32], "metadata": metadata},
                idempotency_key=idem_key,
            )
            if not (synced.get("agent_id") or (synced.get("agent") or {}).get("id")):
                raise PaperclipError("uncertain", "Paperclip no devolvió la identidad del agente de la sala.")
            return synced

        items = listed.get("items") if isinstance(listed.get("items"), list) else listed.get("agents", [])
        coordinator = _company_coordinator(items, cid)
        is_coordinator = spec.get("role_kind") == "coordinator"
        for ag in items:
            if not isinstance(ag, dict):
                continue
            meta = ag.get("metadata") if isinstance(ag.get("metadata"), dict) else {}
            if (meta.get("source") == "dotchat" and meta.get("dotchat_room_id") == room_id
                    and meta.get("dotchat_identity") == identity and ag.get("id")):
                agent_path = f"/api/agents/{quote(str(ag['id']), safe='')}"
                update = {**fields, "metadata": {**meta, **metadata}}
                if "runtimeConfig" in fields:
                    prior = ag.get("runtimeConfig") or {}
                    desired = fields["runtimeConfig"]
                    update["runtimeConfig"] = {**prior, **desired}
                    if "heartbeat" in desired:
                        update["runtimeConfig"]["heartbeat"] = {**(prior.get("heartbeat") or {}), **desired["heartbeat"]}
                if is_coordinator:
                    update["reportsTo"] = None
                elif coordinator and not ag.get("reportsTo"):
                    update["reportsTo"] = coordinator["id"]
                if not _agent_update_needed(ag, update):
                    return self._synced_agent(ag)
                try:
                    updated = self._request_json("PATCH", agent_path, update)
                except PaperclipError as exc:
                    if not _agent_shortname_conflict(exc):
                        raise
                    # Keep the existing native name and identity; Dot Chat shows its own display name.
                    update = {key: value for key, value in update.items() if key != "name"}
                    updated = self._request_json("PATCH", agent_path, update)
                agent = updated if isinstance(updated, dict) and updated.get("id") else ag
                return self._synced_agent(agent)

        create = {**fields, "budgetMonthlyCents": 0, "metadata": metadata}
        if is_coordinator and "runtimeConfig" not in create:
            create["runtimeConfig"] = {"heartbeat": {"enabled": False, "maxConcurrentRuns": 1}}
        elif coordinator:
            create["reportsTo"] = coordinator["id"]
        try:
            created = self._request_json("POST", collection, create, idempotency_key=idem_key)
        except PaperclipError as exc:
            if not _agent_shortname_conflict(exc):
                raise
            # A different agent owns that short name; never take over its record.
            create = {**create, "name": f"{fields['name'][:80].rstrip()} {identity[:12]}"}
            created = self._request_json("POST", collection, create, idempotency_key=idem_key + ":alias")
        agent = created.get("agent") if isinstance(created.get("agent"), dict) else created
        return self._synced_agent(agent, created)

    def configure_dotchat_coordinator(self, *, company_id="", hermes_url="http://127.0.0.1:8642", hermes_key="",
                                      model=MASTER_MODEL, worker_endpoint=None, worker_provider=None):
        """Represent the local coordinator in native Paperclip and select it for the current board user."""
        cid = self.ensure_company(company_id)
        if not _is_uuid(cid):
            raise PaperclipError("invalid", "Se necesita una compañía de Paperclip nativo para configurar MASTER IA.")
        root = f"/api/companies/{cid}"
        preference = self._request_json("GET", root + "/primary-agent/me")
        listed = self._request_json("GET", root + "/agents")
        agents = listed.get("items") if isinstance(listed.get("items"), list) else listed.get("agents", [])
        coordinator = _company_coordinator(agents, cid)
        adapter_type = "process" if self.record_only else "hermes_gateway"
        provider = worker_provider or ("openrouter" if self.record_only else "openai")
        config = (coordinator or {}).get("adapterConfig") or {}
        if (not coordinator or coordinator.get("adapterType") != adapter_type
                or config.get("model") != model
                or (self.record_only and worker_endpoint and config.get("dotchatEndpoint") != worker_endpoint)):
            spec = dict(profile_id="master-ia", room_id=f"dotchat-company:{cid}", name="MASTER IA",
                        role_kind="coordinator", role="Coordinación de Dot Chat",
                        responsibility="Coordina las asignaciones, consultas y relevos. Los revisores conservan su dictamen independiente.",
                        provider=provider, model=model,
                        **(recording_adapter_config(worker_endpoint or "https://openrouter.ai/api/v1", model)
                           if self.record_only else hermes_gateway_adapter_config(
                            hermes_url, model, {"read_only": True, "tools": ["read_only"]},
                            api_key=hermes_key, paperclip_url=self.base_url, direct_worker=False,
                            instructions=("Representas a MASTER IA en Paperclip. Explica el flujo y consulta el contexto disponible. "
                                          "Los turnos y cambios de los repositorios se coordinan desde Dot Chat; no crees tareas "
                                          "paralelas ni afirmes que se ha ejecutado trabajo."))))
            synced = self.sync_agent(cid, spec)
            if synced.get("approval_required"):
                raise PaperclipError("approval", "Paperclip dejó el alta de MASTER IA pendiente. Apruébala en Paperclip y vuelve a intentarlo.")
            coordinator = synced.get("agent") or {}
            coordinator["id"] = synced["agent_id"]
        coordinator_id = coordinator["id"]
        if not _is_uuid(coordinator_id):
            raise PaperclipError("uncertain", "Paperclip no confirmó la identidad nativa de MASTER IA.")
        assigned = 0
        for agent in agents:
            meta = agent.get("metadata") or {}
            if (agent.get("id") != coordinator_id and _is_uuid(agent.get("id")) and meta.get("source") == "dotchat"
                    and (meta.get("dotchat_room_id") or meta.get("profile_id")) and meta.get("role_kind") != "coordinator" and not agent.get("reportsTo")
                    and agent.get("status") not in ("terminated", "archived")):
                self._request_json("PATCH", f"/api/agents/{agent['id']}", {"reportsTo": coordinator_id})
                assigned += 1
        if preference.get("primaryAgentId") != coordinator_id:
            updated = self._request_json("PUT", root + "/primary-agent/me", {"primaryAgentId": coordinator_id})
            if updated.get("primaryAgentId") != coordinator_id:
                raise PaperclipError("uncertain", "Paperclip no confirmó el agente principal.")
        return {"id": coordinator_id, "name": "MASTER IA", "assigned": assigned, "primary": True}

    def _synced_agent(self, agent, response=None):
        response = response or {}
        agent_id = agent.get("id") or response.get("agent_id")
        if not agent_id:
            raise PaperclipError("uncertain", "Paperclip no devolvió la identidad del agente de la sala.")
        status = agent.get("status", "active")
        pending = status == "pending_approval" or bool(response.get("approval_required"))
        if not pending and agent.get("lifecycleState") not in ("ready", "active", None, "pending_approval"):
            try:
                retried = self._request_json("POST", f"/api/agents/{quote(str(agent_id), safe='')}/lifecycle/retry", {})
                if isinstance(retried, dict) and retried.get("id") == agent_id:
                    agent = retried
                    status = agent.get("status", status)
            except PaperclipError:
                pass
        return {
            "agent_id": agent_id,
            "agent": agent,
            "status": status,
            "approval_required": pending,
            "approval_id": response.get("approval_id") or (response.get("approval") or {}).get("id")
            or agent.get("approvalId") or "",
        }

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
        # Native Paperclip wakes an agent assigned during creation. Assign the
        # actual phase owner when Dot Chat claims the turn, with the wake deferred.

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
            "assignee_id": None if self.record_only else assignee_id,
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

    def prepare_legacy_evidence(self, issue_id, room_id):
        """Stop a native issue update or board comment from waking a pre-migration worker."""
        if not _is_uuid(issue_id):
            return
        issue = self.get_issue(issue_id)
        if issue.get("id") != issue_id:
            raise PaperclipError("uncertain", "Paperclip no confirmó la incidencia de la evidencia pendiente.")
        assignee = issue.get("assigneeAgentId")
        if not assignee:
            return
        path = f"/api/agents/{quote(str(assignee), safe='')}"
        agent = self._request_json("GET", path)
        if agent.get("id") != assignee:
            raise PaperclipError("uncertain", "Paperclip no confirmó el responsable de la incidencia.")
        runtime = agent.get("runtimeConfig") or {}
        heartbeat = runtime.get("heartbeat") or {}
        if heartbeat.get("wakeOnDemand") is False:
            return
        metadata = agent.get("metadata") or {}
        if (metadata.get("source") != "dotchat"
                or metadata.get("dotchat_room_id") != room_id or metadata.get("role_kind") == "coordinator"):
            raise PaperclipError("conflict", "El responsable de la incidencia no es un trabajador de esta sala.")
        changed = self._request_json("PATCH", path, {
            "runtimeConfig": {**runtime, "heartbeat": {**heartbeat, "wakeOnDemand": False}},
        })
        if (changed.get("id") != assignee or
                ((changed.get("runtimeConfig") or {}).get("heartbeat") or {}).get("wakeOnDemand") is not False):
            raise PaperclipError("uncertain", "Paperclip no confirmó la protección de la ficha heredada.")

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

    def _confirmed_handoff(self, issue_id, agent_id, payload, key):
        """A missing PATCH response is ambiguous. Read back the issue before any dispatch."""
        try:
            result = self.update_issue(issue_id, payload, idempotency_key=key)
        except PaperclipError as exc:
            if (exc.kind in ("conflict", "auth", "permission", "invalid", "not_found") or
                    exc.status and exc.status < 500 and exc.status != 408):
                raise
            result = None
        expected = _STATUS_MAP.get(payload.get("state"))
        if not result or "assigneeAgentId" not in result or (expected and not result.get("status")):
            result = self.get_issue(issue_id)
        if result.get("id") != issue_id or result.get("assigneeAgentId") != agent_id or result.get("assigneeUserId"):
            raise PaperclipError("conflict", "Paperclip no confirmó al responsable de este turno.")
        if expected and result.get("status") != expected:
            raise PaperclipError("uncertain", "Paperclip no confirmó la fase de este turno.")
        return result

    def claim_issue(self, issue_id, agent_id, run_id, phase, *, room_id=None):
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise PaperclipError("invalid", "El turno necesita un agente asignado en Paperclip.")
        key = f"claim:{issue_id}:{run_id}"
        if not self.record_only:
            try:
                result = self._request_json(
                    "POST", f"/api/issues/{quote(str(issue_id), safe='')}/claim",
                    {"agent_id": agent_id, "run_id": run_id, "phase": phase},
                    idempotency_key=key,
                )
                if (result.get("ok") is False or result.get("agent_id", agent_id) != agent_id
                        or result.get("run_id", run_id) != run_id or result.get("phase", phase) != phase):
                    raise PaperclipError("conflict", "Paperclip asignó este turno a otra ejecución.")
                return result
            except PaperclipError as exc:
                if exc.kind != "not_found":
                    raise
        # deferWakeForGoal accepts an assignment-only PATCH. An in_progress
        # status needs an assignee, so confirm the handoff before updating status.
        self._confirmed_handoff(issue_id, agent_id,
                                {"assigneeAgentId": agent_id, "assigneeUserId": None, "deferWakeForGoal": True},
                                f"{key}:assignee")
        if room_id:
            self.prepare_legacy_evidence(issue_id, room_id)
        return self._confirmed_handoff(issue_id, agent_id,
                                       {"state": "in_review" if phase == "verify" else "running"},
                                       f"{key}:status")

    def post_comment(self, issue_id, *, author, body, evidence=None, idempotency_key=""):
        ev = dict(evidence or {})
        formatted_body = f"**{author}**: {body}" if author else str(body)
        if ev:
            ev_tags = " · ".join(f"{k}={v}" for k, v in ev.items() if v and k != "kind")
            if ev_tags:
                formatted_body += f"\n\n_{ev.get('kind', 'evidencia')}: {ev_tags}_"
        payload = {"body": formatted_body, "author": author, "evidence": ev}
        if idempotency_key:
            # Native Paperclip deduplicates board comments by UUID in the body.
            payload["clientRequestId"] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"dotchat:{issue_id}:{idempotency_key}"))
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
        if self.record_only:
            # The issue status was recorded by claim_issue. Only Dot Chat calls the provider.
            return {"run_id": run_id, "state": "recorded", "issue_id": issue_id, "phase": phase}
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
        if self.record_only:
            return {"run_id": run_id, "state": "recorded"}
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
