"""Paperclip + Hermes workflow engine for Dot Chat (single queue, recovery, teams, evidence & integration)."""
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

from dotkit.validators import (
    apply_isolated_patch,
    run_isolated_tests,
    valid_scope_path,
    validate_review,
    verify_integration,
)
from .gitops import git, source
from .hermes import (
    HermesClient,
    HermesError,
    assert_profile_permissions,
    execute_patch_locally,
    profile_policy,
    validate_private_hermes_url,
)
from .paperclip import PaperclipClient, PaperclipError, hermes_gateway_adapter_config
from .router import estimate_cost_usd, select_route
from .store import check, default_paperclip_state, safe, uid
from . import memory, teams

_LOCK_GUARD = threading.Lock()
_REPO_LOCKS = {}


def _repo_lock(common_key):
    with _LOCK_GUARD:
        lock = _REPO_LOCKS.get(common_key)
        if lock is None:
            lock = threading.RLock()
            _REPO_LOCKS[common_key] = lock
        return lock


def _pc(room):
    pc = room.d.get("paperclip")
    if not isinstance(pc, dict):
        pc = default_paperclip_state()
        room.d["paperclip"] = pc
    else:
        for k, v in default_paperclip_state().items():
            pc.setdefault(k, v)
    return pc


def _port_open(host, port, timeout=0.4):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def ensure_local_services(paperclip_url="http://127.0.0.1:3100", hermes_url="http://127.0.0.1:8642"):
    """Silently start local Hermes Gateway and Paperclip in background if configured for localhost and not running."""
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    detached = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    started = []

    h_parsed = urlparse(hermes_url or "http://127.0.0.1:8642")
    if (h_parsed.hostname or "") in ("127.0.0.1", "localhost") and not _port_open("127.0.0.1", h_parsed.port or 8642):
        local_app = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        hermes_exe = local_app / "hermes" / "bin" / ("hermes.exe" if os.name == "nt" else "hermes")
        if not hermes_exe.is_file():
            found = shutil.which("hermes")
            hermes_exe = Path(found) if found else hermes_exe
        if hermes_exe.is_file():
            log_path = local_app / "hermes" / "logs" / "dotchat-auto.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                lf = open(log_path, "ab")
                subprocess.Popen(
                    [str(hermes_exe), "gateway", "run", "--replace", "--accept-hooks"],
                    stdin=subprocess.DEVNULL,
                    stdout=lf,
                    stderr=lf,
                    creationflags=no_win | detached,
                    close_fds=True,
                )
                started.append("hermes")
            except OSError:
                pass

    p_parsed = urlparse(paperclip_url or "http://127.0.0.1:3100")
    if (p_parsed.hostname or "") in ("127.0.0.1", "localhost") and not _port_open("127.0.0.1", p_parsed.port or 3100):
        npx_cmd = shutil.which("npx.cmd") if os.name == "nt" else shutil.which("npx")
        npx_cmd = npx_cmd or shutil.which("npx")
        if npx_cmd and (Path.home() / ".paperclip").exists():
            log_path = Path.home() / ".paperclip" / "dotchat-auto.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                lf = open(log_path, "ab")
                subprocess.Popen(
                    [npx_cmd, "--yes", "paperclipai", "run"],
                    stdin=subprocess.DEVNULL,
                    stdout=lf,
                    stderr=lf,
                    creationflags=no_win | detached,
                    close_fds=True,
                )
                started.append("paperclip")
            except OSError:
                pass
    return started


def make_clients(room, *, paperclip_client=None, hermes_client=None):
    pc = _pc(room)
    if paperclip_client is None:
        pk, purl, _ = room.store.get_api_key("paperclip", "DEFAULT")
        base_url = pc.get("base_url") or purl or "http://127.0.0.1:3100"
        paperclip_client = PaperclipClient(base_url=base_url, api_key=pk)
    if hermes_client is None:
        hk, hurl, _ = room.store.get_api_key("hermes", "DEFAULT")
        h_base = pc.get("hermes_url") or hurl or "http://127.0.0.1:8642"
        hermes_client = HermesClient(base_url=h_base, api_key=hk)
    return paperclip_client, hermes_client


def normalize_request_key(room, request_id=None, *, title="", path="", base_sha="", message_id=None):
    """Same original message/request ID deduplicates to 1 task; distinct messages with same text stay independent."""
    if request_id and str(request_id).strip():
        return "req-" + hashlib.sha256(f"{room.d['common']}:{str(request_id).strip()}".encode("utf-8")).hexdigest()[:24]
    if message_id is not None:
        return "req-msg-" + hashlib.sha256(f"{room.id}:{message_id}".encode("utf-8")).hexdigest()[:20]
    return "req-uniq-" + uid()[:20]


def _active_repo_task(room):
    """Return (owner_room, active_task) if ANY room sharing this repository has an active Paperclip improvement."""
    common = room.d.get("common")
    for other in room.store.rooms.values():
        if other.d.get("common") != common:
            continue
        other_pc = other.d.get("paperclip") or {}
        active = other_pc.get("active_task")
        if active and active.get("state") not in ("closed", "cancelled", "idle"):
            return other, active
    return None, None


def emit_evidence_message(room, author, text, *, kind, evidence, key=None, **extra):
    """Emit a chat message anchored strictly to real Paperclip/Git evidence."""
    ev = dict(evidence or {})
    ev["kind"] = kind
    return room.event(
        author,
        text,
        key=key,
        engine="paperclip",
        evidence=ev,
        **extra,
    )


def _record_seen_event(pc, event_id):
    if not event_id:
        return True
    seen = pc.setdefault("seen_events", [])
    if event_id in seen:
        return False
    seen.append(event_id)
    if len(seen) > 1000:
        del seen[:-1000]
    return True


def record_run_cost(room, run_id, usage=None, *, model=""):
    """Deduplicated spend accounting by run_id. Marks partial coverage if usage/cost is missing."""
    pc = _pc(room)
    rid = str(run_id or "").strip()
    usage = usage if isinstance(usage, dict) else {}
    accounted = pc.setdefault("accounted_runs", {})
    if rid and rid in accounted:
        return accounted[rid]

    prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
    cached_tokens = int(
        usage.get("cached_tokens")
        or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        or 0
    )
    cost_raw = usage.get("cost_usd")
    if cost_raw is None:
        cost_raw = usage.get("cost")
    partial = False
    if cost_raw is not None:
        cost_usd = float(cost_raw)
    elif total_tokens > 0 and model:
        estimated = estimate_cost_usd(model, prompt_tokens, completion_tokens, cached_tokens)
        cost_usd = float(estimated or 0.0)
        if cost_usd == 0.0 and total_tokens > 0:
            partial = True
    else:
        cost_usd = 0.0
        partial = True

    if usage.get("partial_usage") or total_tokens == 0:
        partial = True
    if partial:
        pc["partial_cost_coverage"] = True

    entry = {
        "run_id": rid,
        "usd": round(cost_usd, 6),
        "tokens": total_tokens,
        "cached_tokens": cached_tokens,
        "model": model or "",
        "partial": partial,
        "at": int(time.time()),
    }
    if rid:
        accounted[rid] = entry
    room.store.record_run_spend(
        rid,
        cost_usd=entry["usd"],
        tokens=entry["tokens"],
        cached_tokens=entry["cached_tokens"],
        model=entry["model"],
        partial=partial,
        room=room,
    )
    return entry


# --- Fase 1 & 3: Health, Team Sync, Onboarding & On-Demand Specialists ---

def check_health(room, *, paperclip_client=None, hermes_client=None, required_model=None):
    pc = _pc(room)
    pclient, hclient = make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
    result = {"paperclip": None, "hermes": None, "ok": False, "checked_at": int(time.time())}
    try:
        result["paperclip"] = {"ok": True, "url": pclient.base_url, "data": pclient.health()}
    except PaperclipError as exc:
        result["paperclip"] = {"ok": False, "url": pclient.base_url, "error": str(exc), "kind": exc.kind}
    try:
        hinfo = hclient.verify(required_model=required_model)
        result["hermes"] = {"ok": True, "url": hclient.base_url, "models": hinfo["models"], "capabilities": hinfo["capabilities"]}
    except HermesError as exc:
        result["hermes"] = {"ok": False, "url": hclient.base_url, "error": str(exc), "kind": exc.kind}
    result["ok"] = bool(result["paperclip"]["ok"] and result["hermes"]["ok"])
    pc["last_health"] = result
    room.save()
    return result


def render_team_markdown(project_name, profiles):
    lines = [
        f"# Equipo sincronizado · {project_name}",
        "",
        "Generado desde la configuración activa de Paperclip + Hermes (`sessionKeyStrategy: run`, concurrencia `1`).",
        "",
    ]
    for p in profiles:
        role_mode = "Solo lectura" if p["policy"]["read_only"] else "Propuesta de parches acotados"
        lines.extend([
            f"## {p['name']} (`{p['profile_id']}`)",
            f"- **Motivo**: {p['reason']}",
            f"- **Entregable**: {p['deliverable']}",
            f"- **Activación**: {p['activation']}",
            f"- **Modelo**: `{p['model']}` · **Permisos**: {role_mode}",
            f"- **Herramientas**: {', '.join(p['policy']['tools'])}",
            "",
        ])
    return "\n".join(lines).strip() + "\n"


def pin_profile(room, profile_id, pinned=True):
    """Pin or unpin a profile so adaptive team sync preserves it across analyses."""
    pc = _pc(room)
    amap = pc.setdefault("agent_map", {})
    check(profile_id in amap, f"Perfil '{profile_id}' no encontrado en el equipo sincronizado.")
    amap[profile_id]["pinned"] = bool(pinned)
    room.save()
    return dict(amap[profile_id])


def sync_team(room, *, paperclip_client=None, hermes_client=None, write_team_md=False):
    """Adaptively reconcile Dot Chat's needed team against Paperclip: add needed, keep pinned, retire surplus between tasks."""
    pc = _pc(room)
    pclient, hclient = make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
    _, state = room.state()
    described = teams.describe_team(room, state)
    company_id = pclient.ensure_company(pc.get("company_id") or "")

    proj = pclient.ensure_project(
        company_id,
        room.d["name"],
        room.root,
        meta={"room_id": room.id, "target": state["config"]["target"]},
    )
    project_id = proj.get("id") or proj.get("project_id") or pc.get("project_id") or f"proj-{room.id[:8]}"
    pc["company_id"] = company_id
    pc["project_id"] = project_id

    _, repo_active = _active_repo_task(room)
    is_idle = repo_active is None

    old_map = dict(pc.get("agent_map") or {})
    new_map = {}
    synced_profiles = []
    pending_approvals = []
    added, retired, unchanged = [], [], []
    needed_ids = set()
    now_ts = int(time.time())

    for prof in described.get("profiles", []):
        pid = prof["id"]
        needed_ids.add(pid)
        prev_entry = old_map.get(pid)
        is_review = pid in ("review", "qa", "security") or prof.get("role_kind") == "verify"
        role_kind = "verify" if is_review else "execute"
        route = select_route(provider="openai", phase=role_kind, profile=pid)
        model = route["primary_model"]
        policy = profile_policy(pid, role_kind=role_kind)
        adapter_wire = hermes_gateway_adapter_config(
            hclient.base_url,
            model,
            policy,
            concurrency=1,
            api_key=hclient.api_key,
            paperclip_url=pclient.base_url,
        )
        # Never persist raw apiKey in room.d; store redacted adapter metadata locally
        adapter_stored = hermes_gateway_adapter_config(
            hclient.base_url,
            model,
            policy,
            concurrency=1,
            api_key="",
            paperclip_url=pclient.base_url,
        )

        mid = prof.get("mid")
        member = room.store.members.get(mid, {}) if mid else {}
        name = member.get("name") or prof.get("name") or pid.title()
        spec = {
            "profile_id": pid,
            "name": name,
            "role": prof.get("name", pid),
            "role_kind": role_kind,
            "reason": prof.get("reason", ""),
            "deliverable": prof.get("deliverable", ""),
            "activation": prof.get("activate", "Bajo demanda"),
            "responsibility": prof.get("responsibility", ""),
            "skills": list(prof.get("skills") or []),
            "model": model,
            "policy": policy,
            "concurrency": 1,
            **adapter_wire,
        }
        resp = pclient.sync_agent(company_id, spec)
        agent_id = resp.get("agent_id") or (resp.get("agent") or {}).get("id") or f"agent-{pid}"
        entry = {
            "agent_id": agent_id,
            "profile_id": pid,
            "name": name,
            "role": spec["role"],
            "role_kind": role_kind,
            "reason": spec["reason"],
            "responsibility": spec["responsibility"],
            "deliverable": spec["deliverable"],
            "activation": spec["activation"],
            "duration": "permanente",
            "pinned": bool((prev_entry or {}).get("pinned", False)),
            "added_at": (prev_entry or {}).get("added_at", now_ts),
            "model": model,
            "policy": policy,
            "adapter": adapter_stored,
            "status": resp.get("status", "active"),
            "approval_required": bool(resp.get("approval_required")),
            "approval_id": resp.get("approval_id") or "",
        }
        new_map[pid] = entry
        synced_profiles.append(entry)
        if prev_entry is None:
            added.append(pid)
            pc.setdefault("team_history", []).append({
                "action": "added",
                "profile_id": pid,
                "name": name,
                "reason": spec["reason"],
                "responsibility": spec["responsibility"],
                "deliverable": spec["deliverable"],
                "duration": "permanente",
                "at": now_ts,
            })
        else:
            unchanged.append(pid)
        if entry["approval_required"] and entry["approval_id"]:
            pending_approvals.append({
                "approval_id": entry["approval_id"],
                "profile_id": pid,
                "name": name,
            })

    # Reconcile previously existing profiles not in current needed_ids: preserve pinned, retire surplus between tasks
    for pid, prev_entry in old_map.items():
        if pid in needed_ids:
            continue
        if prev_entry.get("pinned"):
            new_map[pid] = dict(prev_entry)
            synced_profiles.append(new_map[pid])
            unchanged.append(pid)
        elif is_idle:
            retired.append(pid)
            pc.setdefault("team_history", []).append({
                "action": "retired",
                "profile_id": pid,
                "name": prev_entry.get("name", pid),
                "reason": "Perfil ya no requerido por el análisis actual del proyecto.",
                "responsibility": prev_entry.get("responsibility", ""),
                "deliverable": prev_entry.get("deliverable", ""),
                "duration": "retirado entre tareas",
                "at": now_ts,
            })
        else:
            # Active task running -> preserve until between tasks and queue retirement
            new_map[pid] = dict(prev_entry)
            synced_profiles.append(new_map[pid])
            pc.setdefault("pending_team_changes", []).append({"action": "retire", "profile_id": pid, "at": now_ts})

    # Apply any deferred permanent specialist admissions strictly between tasks
    applied_deferred = []
    if is_idle and pc.get("pending_permanent_specialists"):
        for sp in list(pc.get("pending_permanent_specialists") or []):
            sp_pid = re.sub(r"[^a-z0-9_-]+", "-", sp["skill"].lower()).strip("-") or "specialist"
            if sp_pid not in new_map:
                pol = profile_policy(sp_pid, role_kind="specialist")
                route = select_route(provider="openai", phase="advice", user_text=sp["reason"])
                adapter = hermes_gateway_adapter_config(hclient.base_url, route["primary_model"], pol, concurrency=1)
                spec = {
                    "profile_id": sp_pid,
                    "name": sp["skill"],
                    "role": sp["skill"],
                    "role_kind": "specialist",
                    "reason": sp["reason"],
                    "deliverable": sp.get("deliverable", "Diagnóstico técnico"),
                    "responsibility": f"Soporte en {sp['skill']}",
                    "model": route["primary_model"],
                    "policy": pol,
                    "concurrency": 1,
                    **adapter,
                }
                resp = pclient.sync_agent(company_id, spec)
                new_map[sp_pid] = {
                    "agent_id": resp.get("agent_id") or f"agent-{sp_pid}",
                    "profile_id": sp_pid,
                    "name": sp["skill"],
                    "role": sp["skill"],
                    "role_kind": "specialist",
                    "reason": sp["reason"],
                    "responsibility": spec["responsibility"],
                    "deliverable": spec["deliverable"],
                    "activation": "Permanente (alta entre tareas)",
                    "duration": "permanente",
                    "pinned": True,
                    "added_at": now_ts,
                    "model": route["primary_model"],
                    "policy": pol,
                    "adapter": adapter,
                    "status": resp.get("status", "active"),
                    "approval_required": bool(resp.get("approval_required")),
                    "approval_id": resp.get("approval_id") or "",
                }
                synced_profiles.append(new_map[sp_pid])
                added.append(sp_pid)
                applied_deferred.append(sp_pid)
                pc.setdefault("team_history", []).append({
                    "action": "added",
                    "profile_id": sp_pid,
                    "name": sp["skill"],
                    "reason": sp["reason"],
                    "responsibility": spec["responsibility"],
                    "deliverable": spec["deliverable"],
                    "duration": "permanente",
                    "at": now_ts,
                })
        pc["pending_permanent_specialists"] = []

    pc["agent_map"] = new_map
    pc["pending_approvals"] = pending_approvals
    pc["team_synced"] = len(pending_approvals) == 0
    team_md = render_team_markdown(room.d["name"], synced_profiles)
    if write_team_md:
        target_md = Path(room.root) / ".team" / "TEAM.md"
        target_md.parent.mkdir(parents=True, exist_ok=True)
        target_md.write_text(team_md, encoding="utf-8")

    room.save()
    changed = bool(added or retired)
    if pending_approvals:
        names = ", ".join(item["name"] for item in pending_approvals)
        room.event(
            "Sistema",
            f"Paperclip requiere una aprobación de alta para activar el equipo ({names}).",
            technical=True,
            engine="paperclip",
        )
    elif changed:
        summary_bits = []
        if added:
            summary_bits.append(f"+{len(added)} incorporados ({', '.join(added)})")
        if retired:
            summary_bits.append(f"-{len(retired)} retirados ({', '.join(retired)})")
        room.event(
            "Sistema",
            f"Equipo sincronizado en Paperclip ({len(synced_profiles)} perfiles · {'; '.join(summary_bits)}).",
            technical=True,
            engine="paperclip",
        )
    return {
        "project_id": project_id,
        "profiles": synced_profiles,
        "pending_approvals": pending_approvals,
        "added": added,
        "retired": retired,
        "unchanged": unchanged,
        "changed": changed,
        "team_markdown": team_md,
    }


def approve_pending_onboarding(room, *, paperclip_client=None):
    pc = _pc(room)
    pclient, _ = make_clients(room, paperclip_client=paperclip_client)
    company_id = pc.get("company_id") or "default"
    approved = []
    for item in list(pc.get("pending_approvals") or []):
        pclient.approve_onboarding(company_id, item["approval_id"])
        prof = (pc.get("agent_map") or {}).get(item["profile_id"])
        if prof:
            prof["approval_required"] = False
            prof["status"] = "active"
        approved.append(item)
    pc["pending_approvals"] = []
    pc["team_synced"] = True
    room.save()
    if approved:
        room.event("Sistema", f"Alta aprobada en Paperclip para {len(approved)} perfil(es).", engine="paperclip")
    return {"approved": approved, "team_synced": True}


def consult_specialist(room, *, skill, reason, question, evidence_text, deliverable="Diagnóstico técnico acotado",
                       duration="puntual", persistent=False, reply_to=None,
                       paperclip_client=None, hermes_client=None):
    """Run an isolated, strictly read-only on-demand specialist (during task or chat) and retire it immediately."""
    pc = _pc(room)
    active = pc.get("active_task")
    skill = safe(" ".join(str(skill).split()), max_len=80)
    reason = safe(" ".join(str(reason).split()), max_len=360)
    question = safe(" ".join(str(question).split()), max_len=600)
    deliverable = safe(" ".join(str(deliverable or "Diagnóstico técnico acotado").split()), max_len=240)
    bounded_evidence = safe(str(evidence_text)[:4000], max_len=4200)

    pclient, hclient = make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
    policy = profile_policy(skill, role_kind="specialist")
    assert_profile_permissions(policy, "read")

    route = select_route(provider="openai", phase="advice", user_text=question)
    run_id = "spec-" + uid()[:12]
    messages = [
        {
            "role": "system",
            "content": (
                f"Eres un especialista puntual de solo lectura en {skill}. "
                "Responde solo con base en la evidencia acotada recibida. No propongas escritura directa ni comandos."
            ),
        },
        {
            "role": "user",
            "content": json.dumps({"reason": reason, "question": question, "evidence": bounded_evidence}, ensure_ascii=False),
        },
    ]
    resp = hclient.start_run(
        run_id,
        route["primary_model"],
        messages,
        policy,
        max_tokens=min(900, route["max_tokens"]),
        idempotency_key=run_id,
        metadata={"kind": "specialist", "skill": skill, "issue_id": active["issue_id"] if active else ""},
    )
    if (resp.get("state") or "").lower() in ("queued", "running", "started"):
        remote_rid = resp.get("run_id") or run_id
        for _ in range(30):
            polled = hclient.get_run(remote_rid)
            if (polled.get("state") or "").lower() not in ("queued", "running", "started"):
                resp = polled
                break
            time.sleep(0.5)
    text = (resp.get("text") or "").strip()
    check(bool(text), "El especialista terminó sin diagnóstico utilizable.")
    cost = record_run_cost(room, run_id, resp.get("usage"), model=resp.get("model") or route["primary_model"])

    record = {
        "run_id": run_id,
        "skill": skill,
        "reason": reason,
        "responsibility": f"Consulta acotada de {skill}",
        "deliverable": deliverable,
        "duration": duration,
        "result": text[:2000],
        "read_only": True,
        "state": "terminated",
        "cost": cost,
        "at": int(time.time()),
    }
    if active:
        active.setdefault("specialists", []).append(record)
    pc.setdefault("team_history", []).append({
        "action": "specialist_consult",
        "profile_id": skill.lower(),
        "name": f"Especialista · {skill}",
        "reason": reason,
        "responsibility": record["responsibility"],
        "deliverable": deliverable,
        "duration": duration,
        "at": record["at"],
    })
    if persistent:
        pc.setdefault("pending_permanent_specialists", []).append({
            "skill": skill,
            "reason": reason,
            "deliverable": deliverable,
            "requested_from_issue": active["issue_id"] if active else room.id,
            "status": "deferred_until_between_tasks",
        })
    if active:
        pclient.post_comment(
            active["issue_id"],
            author=f"Especialista ({skill})",
            body=text[:2000],
            evidence={"kind": "specialist_advice", "run_id": run_id, "skill": skill, "read_only": True},
            idempotency_key=f"comment:{run_id}",
        )
    emit_evidence_message(
        room,
        f"Especialista · {skill}",
        text[:2000],
        kind="specialist_advice",
        evidence={
            "run_id": run_id,
            "skill": skill,
            "reason": reason,
            "deliverable": deliverable,
            "duration": duration,
            "read_only": True,
            "terminated": True,
        },
        key=f"pc-spec-{run_id}",
        reply=reply_to,
        specialist=True,
        profile=skill,
        avatar="🧠",
        color="#14b8a6",
    )
    room.save()
    return record


# --- Fase 2: Single Queue, Atomic Reservation, Idempotency, Recovery, Pause/Cancel/Resume ---

def _resolve_roles(pc, room):
    agent_map = pc.get("agent_map") or {}
    implementer = None
    reviewer = None
    for entry in agent_map.values():
        if entry.get("role_kind") == "verify" and reviewer is None:
            reviewer = entry
        elif entry.get("role_kind") != "verify" and implementer is None:
            implementer = entry
    if implementer is None:
        implementer = {
            "agent_id": "agent-implementer",
            "profile_id": "developer",
            "name": "Vega",
            "role_kind": "execute",
            "model": "gpt-6.2-sol",
            "policy": profile_policy("developer", "execute"),
        }
    if reviewer is None:
        reviewer = {
            "agent_id": "agent-reviewer",
            "profile_id": "review",
            "name": "Brais",
            "role_kind": "verify",
            "model": "gpt-6.2-astra",
            "policy": profile_policy("review", "verify"),
        }
    return implementer, reviewer


def submit_request(room, *, title, criteria, path, request_id=None, message_id=None, source_channel="master",
                   symbol="", paperclip_client=None, hermes_client=None):
    """Atomically reserve the single improvement slot for a repo (across all rooms) with strict idempotency."""
    check(room.engine() == "paperclip", "Este proyecto usa el motor DotKit. Cámbialo a Paperclip entre tareas.")
    lock = _repo_lock(room.d["common"])
    with lock:
        pc = _pc(room)
        pclient, hclient = make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
        norm_path = str(path or "").strip().replace("\\", "/")
        check(valid_scope_path(norm_path), "Ruta fuera del alcance permitido o sensible: " + norm_path)
        st = room.status()
        target = st["target"]
        base_sha = git(room.root, "rev-parse", "refs/heads/" + target)
        # Validate file exists on base_sha before admitting work
        safe(source(room.root, base_sha, norm_path), max_len=260000)

        req_key = normalize_request_key(room, request_id, title=title, path=norm_path, base_sha=base_sha, message_id=message_id)
        ledger = pc.setdefault("ledger", {})
        if req_key in ledger:
            existing = ledger[req_key]
            active = pc.get("active_task")
            if active and active.get("request_key") == req_key:
                return {"duplicate": True, "queued": False, "task": active, "request_key": req_key}
            return {"duplicate": True, "queued": existing.get("status") == "queued", "entry": existing, "request_key": req_key}
        # Cross-room idempotency check for same request_id on sibling rooms of the same repo
        if request_id:
            for other in room.store.rooms.values():
                if other.d.get("common") == room.d.get("common") and other.id != room.id:
                    other_ledger = (other.d.get("paperclip") or {}).get("ledger") or {}
                    if req_key in other_ledger:
                        return {"duplicate": True, "queued": other_ledger[req_key].get("status") == "queued",
                                "entry": other_ledger[req_key], "request_key": req_key}

        owner_room, active = _active_repo_task(room)
        if active:
            queued_item = {
                "request_key": req_key,
                "request_id": request_id or req_key,
                "title": safe(title, max_len=400),
                "criteria": [safe(c, max_len=600) for c in criteria],
                "path": norm_path,
                "symbol": symbol or "",
                "source_channel": source_channel,
                "room_id": room.id,
                "at": int(time.time()),
            }
            pc.setdefault("pending_requests", []).append(queued_item)
            ledger[req_key] = {"status": "queued", "request_key": req_key, "at": queued_item["at"]}
            room.save()
            where = f"en la sala «{owner_room.d['name']}»" if owner_room and owner_room.id != room.id else "en este repositorio"
            room.event(
                "Sistema",
                f"Ya hay una mejora activa {where} ({active['issue_id']}). Dejo en espera «{queued_item['title']}» sin abrir una ejecución paralela.",
                technical=True,
                engine="paperclip",
                key=f"pc-queue-{req_key}",
            )
            return {"duplicate": False, "queued": True, "task": active, "queued_item": queued_item, "request_key": req_key}

        if not pc.get("project_id") or not pc.get("company_id"):
            sync_team(room, paperclip_client=pclient, hermes_client=hclient)
        check(not pc.get("pending_approvals"), "Aprueba primero el alta del equipo en Paperclip antes de iniciar una mejora.")

        implementer, reviewer = _resolve_roles(pc, room)
        project_id = pc["project_id"]
        company_id = pc.get("company_id") or ""

        # Query Paperclip before creating to protect against local restarts after send
        found = pclient.find_issue_by_key(project_id, req_key, company_id=company_id)
        if found:
            issue = found
        else:
            issue = pclient.create_issue(
                project_id,
                title=safe(title, max_len=400),
                criteria=[safe(c, max_len=600) for c in criteria],
                path=norm_path,
                base_sha=base_sha,
                idempotency_key=req_key,
                assignee_id=implementer["agent_id"],
                reviewer_id=reviewer["agent_id"],
                company_id=company_id,
                metadata={
                    "room_id": room.id,
                    "target": target,
                    "source_channel": source_channel,
                    "symbol": symbol or "",
                },
            )

        issue_id = issue.get("id") or issue.get("issue_id")
        check(bool(issue_id), "Paperclip no devolvió un identificador de tarea válido.")
        branch_ref = f"refs/heads/paperclip/{issue_id}"
        task = {
            "issue_id": issue_id,
            "request_key": req_key,
            "request_id": request_id or req_key,
            "origin_message_id": message_id,
            "source_channel": source_channel,
            "title": safe(title, max_len=400),
            "criteria": [safe(c, max_len=600) for c in criteria],
            "path": norm_path,
            "allowed_paths": [norm_path],
            "symbol": symbol or "",
            "target": target,
            "base_sha": base_sha,
            "head_sha": base_sha,
            "branch_ref": branch_ref,
            "phase": "execute",
            "state": "ready",
            "implementer": {
                "agent_id": implementer["agent_id"],
                "profile_id": implementer["profile_id"],
                "name": implementer["name"],
                "model": implementer.get("model", "gpt-6.2-sol"),
            },
            "reviewer": {
                "agent_id": reviewer["agent_id"],
                "profile_id": reviewer["profile_id"],
                "name": reviewer["name"],
                "model": reviewer.get("model", "gpt-6.2-astra"),
            },
            "active_run": None,
            "attempts": 0,
            "max_attempts": 2,
            "rejections": [],
            "approvals": [],
            "deliveries": [],
            "specialists": [],
            "last_feedback": "",
            "created_at": int(time.time()),
        }
        pc["active_task"] = task
        ledger[req_key] = {"status": "active", "issue_id": issue_id, "at": task["created_at"]}
        room.save()

        emit_evidence_message(
            room,
            "Sistema",
            f"Encargo {issue_id} abierto en Paperclip para `{norm_path}` (base `{base_sha[:10]}`). "
            f"@{implementer['name']} preparará el cambio y @{reviewer['name']} lo revisará.",
            kind="localization",
            evidence={
                "issue_id": issue_id,
                "file": norm_path,
                "symbol": symbol or "(archivo completo)",
                "revision": base_sha,
                "source_channel": source_channel,
            },
            key=f"pc-open-{issue_id}",
            technical=True,
        )
        return {"duplicate": False, "queued": False, "task": task, "request_key": req_key}


def _extract_json_object(text):
    raw = (text or "").strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("La respuesta debe ser un objeto JSON.")
    return data


def _process_execution_result(room, task, run_id, resp, *, pclient, test_command=None):
    pc = _pc(room)
    if run_id in (pc.get("revoked_runs") or []):
        room.event(
            "Sistema",
            f"Resultado tardío del turno revocado `{run_id}` rechazado: no se modifica la rama `{task['branch_ref']}`.",
            engine="paperclip",
            key=f"pc-revoked-{run_id}",
        )
        return {"accepted": False, "reason": "revoked", "task": task}

    finish_reason = (resp.get("finish_reason") or "stop").lower()
    model = resp.get("model") or task["implementer"]["model"]
    record_run_cost(room, run_id, resp.get("usage"), model=model)

    text = (resp.get("text") or "").strip()
    if finish_reason in ("length", "max_tokens") or not text:
        reason = "Respuesta truncada por límite de salida." if finish_reason in ("length", "max_tokens") else "Respuesta vacía del modelo."
        task["active_run"] = None
        task["last_error"] = reason
        task["compact_retry"] = True
        if task["attempts"] >= task["max_attempts"]:
            task["state"] = "blocked"
            room.save()
            room.event("Dekaz", f"{reason} Se alcanzó el límite de reintentos del turno `{run_id}`.", coordination=True, engine="paperclip")
            return {"accepted": False, "reason": "max_attempts", "error": reason, "task": task}
        task["state"] = "retry_pending"
        room.save()
        room.event("Dekaz", f"{reason} El turno `{run_id}` terminó sin entrega vacía; listo para reintento compacto.", coordination=True, engine="paperclip")
        return {"accepted": False, "reason": "retry_pending", "error": reason, "task": task}

    try:
        payload = _extract_json_object(text)
    except Exception as exc:
        task["active_run"] = None
        task["last_error"] = f"Formato JSON no válido: {exc}"
        task["compact_retry"] = True
        task["state"] = "retry_pending" if task["attempts"] < task["max_attempts"] else "blocked"
        room.save()
        return {"accepted": False, "reason": "invalid_json", "error": task["last_error"], "task": task}

    # Check base_sha / target path enforcement strictly BEFORE writing to Git
    if payload.get("base_sha") and payload["base_sha"] != task["head_sha"]:
        task["active_run"] = None
        task["last_error"] = f"El parche apunta a una versión anterior ({payload['base_sha'][:10]} != {task['head_sha'][:10]})."
        task["state"] = "blocked"
        room.save()
        room.event("Sistema", f"Parche rechazado antes de escribir: {task['last_error']}", engine="paperclip", key=f"pc-rej-base-{run_id}")
        return {"accepted": False, "reason": "stale_base", "error": task["last_error"], "task": task}

    target_path = payload.get("path") or task["path"]
    policy = profile_policy(task["implementer"]["profile_id"], "execute", allowed_paths=task["allowed_paths"])
    try:
        applied = execute_patch_locally(
            room.root,
            task["base_sha"],
            target_path,
            payload,
            task["allowed_paths"],
            policy,
            branch_ref=task["branch_ref"],
            expected_head=task["head_sha"],
            test_command=test_command,
            commit_message=f"paperclip {task['issue_id']} {run_id}",
        )
    except (HermesError, ValueError) as exc:
        task["active_run"] = None
        task["last_error"] = str(exc)
        task["state"] = "blocked"
        room.save()
        room.event("Sistema", f"Parche rechazado antes de escribir: {exc}", engine="paperclip", key=f"pc-rej-patch-{run_id}")
        return {"accepted": False, "reason": "patch_rejected", "error": str(exc), "task": task}

    new_sha = applied["sha"]
    parent_sha = task["head_sha"]
    test_info = applied.get("tests") or {"ok": True, "summary": applied.get("summary", "Validación estática correcta")}
    diff_event = f"pc-diff-{run_id}"
    task["head_sha"] = new_sha
    task["phase"] = "verify"
    task["state"] = "ready"
    task["active_run"] = None
    task["compact_retry"] = False
    task["attempts"] = 0
    task["last_error"] = ""
    delivery = {
        "run_id": run_id,
        "sha": new_sha,
        "parent_sha": parent_sha,
        "path": applied["path"],
        "diff": applied["diff"],
        "static_check": applied.get("summary", "Validación estática correcta"),
        "tests": test_info,
        "summary": payload.get("text") or "Cambio aplicado en rama aislada.",
        "at": int(time.time()),
    }
    task.setdefault("deliveries", []).append(delivery)
    room.save()

    pclient.update_issue(
        task["issue_id"],
        {"phase": "verify", "head_sha": new_sha, "branch_ref": task["branch_ref"], "state": "in_review"},
        idempotency_key=f"upd:{run_id}",
    )
    pclient.post_comment(
        task["issue_id"],
        author=task["implementer"]["name"],
        body=delivery["summary"],
        evidence={
            "kind": "fix",
            "branch": task["branch_ref"],
            "sha": new_sha,
            "diff_event": diff_event,
            "test_ref": test_info.get("summary", ""),
        },
        idempotency_key=f"cmt:{run_id}",
    )
    # Persist optional private agent note / shared room decision from structured execution output
    if isinstance(payload.get("memory_note"), str) and payload["memory_note"].strip():
        memory.remember_agent(room.store, room.id, task["implementer"]["name"], payload["memory_note"], ref=new_sha[:10])
    if isinstance(payload.get("room_decision"), str) and payload["room_decision"].strip():
        memory.remember_room(room.store, room.id, payload["room_decision"], author=task["implementer"]["name"], ref=new_sha[:10])

    imp_mid, imp_av, imp_col, imp_role = _member_visuals(
        room, task["implementer"]["name"], task["implementer"]["profile_id"]
    )
    reviewer_name = task["reviewer"]["name"]
    handoff_text = delivery["summary"]
    if f"@{reviewer_name}".casefold() not in handoff_text.casefold():
        handoff_text = f"@{reviewer_name}, he preparado el cambio en `{applied['path']}` (`{new_sha[:10]}`): {handoff_text}"
    msg_ev_id = emit_evidence_message(
        room,
        task["implementer"]["name"],
        handoff_text,
        kind="fix",
        evidence={
            "issue_id": task["issue_id"],
            "branch": task["branch_ref"],
            "sha": new_sha,
            "diff_event": diff_event,
            "test_ref": test_info.get("summary", ""),
            "role": imp_role,
        },
        key=f"pc-msg-{run_id}",
        reply=task.get("last_review_event_id") or task.get("origin_message_id"),
        member=imp_mid or task["implementer"]["agent_id"],
        avatar=imp_av,
        color=imp_col,
        profile=imp_role,
        provider="hermes",
        model=model,
        revision=new_sha,
    )
    task["last_delivery_event_id"] = msg_ev_id
    room.event(
        "Git",
        f"{task['branch_ref'][11:]} · {new_sha}\n{test_info.get('summary', '')}\n{applied['diff']}",
        key=diff_event,
        diff_card=True,
        technical=True,
        engine="paperclip",
        revision=new_sha,
        branch=task["branch_ref"][11:],
        path=applied["path"],
        max_len=140000,
    )
    return {"accepted": True, "delivery": delivery, "task": task}


def _process_review_result(room, task, run_id, resp, *, pclient):
    pc = _pc(room)
    if run_id in (pc.get("revoked_runs") or []):
        room.event(
            "Sistema",
            f"Dictamen tardío del turno revocado `{run_id}` rechazado.",
            engine="paperclip",
            key=f"pc-revoked-{run_id}",
        )
        return {"accepted": False, "reason": "revoked", "task": task}

    model = resp.get("model") or task["reviewer"]["model"]
    record_run_cost(room, run_id, resp.get("usage"), model=model)
    text = (resp.get("text") or "").strip()
    try:
        verdict = _extract_json_object(text)
    except Exception as exc:
        task["active_run"] = None
        task["last_error"] = f"Dictamen JSON no válido: {exc}"
        task["state"] = "retry_pending" if task["attempts"] < task["max_attempts"] else "blocked"
        room.save()
        return {"accepted": False, "reason": "invalid_json", "error": task["last_error"], "task": task}

    # Reviewer MUST be strictly read-only: reject any attempt to sneak code writes into a review
    if any(k in verdict for k in ("edits", "content", "files")):
        policy = profile_policy(task["reviewer"]["profile_id"], "verify")
        try:
            assert_profile_permissions(policy, "propose_patch", task["path"])
        except HermesError as exc:
            task["active_run"] = None
            task["last_error"] = str(exc)
            task["state"] = "blocked"
            room.save()
            return {"accepted": False, "reason": "permission", "error": str(exc), "task": task}

    try:
        check(verdict.get("sha") == task["head_sha"],
              f"El dictamen apunta a otra versión ({str(verdict.get('sha', ''))[:10]} != {task['head_sha'][:10]}).")
        checked = validate_review(
            room.root,
            task["base_sha"],
            task["head_sha"],
            task["reviewer"]["agent_id"],
            [task["implementer"]["agent_id"]],
            verdict.get("decision"),
            task["allowed_paths"],
        )
        checked["text"] = safe(str(verdict.get("text") or "Dictamen registrado."), max_len=3000)
    except ValueError as exc:
        task["active_run"] = None
        task["last_error"] = str(exc)
        task["state"] = "blocked"
        room.save()
        room.event("Sistema", f"Dictamen descartado: {exc}", engine="paperclip", key=f"pc-badrev-{run_id}")
        return {"accepted": False, "reason": "invalid_review", "error": str(exc), "task": task}

    task["active_run"] = None
    task["attempts"] = 0
    latest_delivery = (task.get("deliveries") or [{}])[-1]
    test_summary = (latest_delivery.get("tests") or {}).get("summary", "Validación estática correcta")

    if checked["decision"] == "approve":
        approval = {
            "run_id": run_id,
            "sha": checked["sha"],
            "reviewer_id": task["reviewer"]["agent_id"],
            "reviewer_name": task["reviewer"]["name"],
            "decision": "approve",
            "text": checked["text"],
            "test_results": test_summary,
            "at": int(time.time()),
        }
        task.setdefault("approvals", []).append(approval)
        task["approved_sha"] = checked["sha"]
        task["phase"] = "close"
        task["state"] = "approved"
        room.save()
        pclient.update_issue(
            task["issue_id"],
            {"phase": "close", "state": "approved", "approved_sha": checked["sha"]},
            idempotency_key=f"upd:{run_id}",
        )
        pclient.post_comment(
            task["issue_id"],
            author=task["reviewer"]["name"],
            body=checked["text"],
            evidence={
                "kind": "approval",
                "decision": "approve",
                "sha": checked["sha"],
                "reviewer": task["reviewer"]["name"],
                "test_results": test_summary,
            },
            idempotency_key=f"cmt:{run_id}",
        )
        rev_mid, rev_av, rev_col, rev_role = _member_visuals(
            room, task["reviewer"]["name"], task["reviewer"]["profile_id"]
        )
        imp_name = task["implementer"]["name"]
        appr_text = checked["text"]
        if f"@{imp_name}".casefold() not in appr_text.casefold():
            appr_text = f"@{imp_name}, apruebo `{checked['sha'][:10]}`: {appr_text} ({test_summary})"
        rev_ev_id = emit_evidence_message(
            room,
            task["reviewer"]["name"],
            appr_text,
            kind="approval",
            evidence={
                "issue_id": task["issue_id"],
                "decision": "approve",
                "sha": checked["sha"],
                "reviewer": task["reviewer"]["name"],
                "test_results": test_summary,
                "role": rev_role,
            },
            key=f"pc-appr-{run_id}",
            reply=task.get("last_delivery_event_id"),
            member=rev_mid or task["reviewer"]["agent_id"],
            avatar=rev_av,
            color=rev_col,
            profile=rev_role,
            provider="hermes",
            model=model,
            revision=checked["sha"],
            verified_decision=True,
        )
        task["last_review_event_id"] = rev_ev_id
        room.save()
        return {"accepted": True, "decision": "approve", "approval": approval, "task": task}

    # Rejection: preserve same reviewer & frozen criteria; stop cleanly on 2nd rejection
    rejection = {
        "cycle": len(task.get("rejections") or []) + 1,
        "run_id": run_id,
        "sha": checked["sha"],
        "reviewer_id": task["reviewer"]["agent_id"],
        "reviewer_name": task["reviewer"]["name"],
        "criterion": verdict.get("criterion") or (task["criteria"][0] if task["criteria"] else "criterio principal"),
        "text": checked["text"],
        "at": int(time.time()),
    }
    task.setdefault("rejections", []).append(rejection)
    task["last_feedback"] = checked["text"]
    pclient.post_comment(
        task["issue_id"],
        author=task["reviewer"]["name"],
        body=checked["text"],
        evidence={"kind": "objection", "sha": checked["sha"], "criterion": rejection["criterion"]},
        idempotency_key=f"cmt:{run_id}",
    )
    rev_mid, rev_av, rev_col, rev_role = _member_visuals(
        room, task["reviewer"]["name"], task["reviewer"]["profile_id"]
    )
    imp_name = task["implementer"]["name"]
    obj_text = checked["text"]
    if f"@{imp_name}".casefold() not in obj_text.casefold():
        obj_text = f"@{imp_name}, objeción en `{checked['sha'][:10]}` ({rejection['criterion']}): {obj_text}"
    rev_ev_id = emit_evidence_message(
        room,
        task["reviewer"]["name"],
        obj_text,
        kind="objection",
        evidence={
            "issue_id": task["issue_id"],
            "sha": checked["sha"],
            "criterion": rejection["criterion"],
            "cycle": rejection["cycle"],
            "role": rev_role,
        },
        key=f"pc-obj-{run_id}",
        reply=task.get("last_delivery_event_id"),
        member=rev_mid or task["reviewer"]["agent_id"],
        avatar=rev_av,
        color=rev_col,
        profile=rev_role,
        provider="hermes",
        model=model,
        revision=checked["sha"],
    )
    task["last_review_event_id"] = rev_ev_id

    if len(task["rejections"]) >= 2:
        task["state"] = "review_stop"
        task["phase"] = "verify"
        motives = [f"Rechazo {r['cycle']} ({r['sha'][:10]}): {r['text']}" for r in task["rejections"]]
        task["review_stop_reason"] = "Dos rechazos independientes. Requiere decisión humana o cancelación.\n" + "\n".join(motives)
        room.save()
        pclient.update_issue(
            task["issue_id"],
            {"state": "review_stop", "reason": task["review_stop_reason"]},
            idempotency_key=f"stop:{run_id}",
        )
        room.event(
            "Dekaz",
            task["review_stop_reason"],
            coordination=True,
            engine="paperclip",
            key=f"pc-2rej-{task['issue_id']}",
        )
        return {"accepted": True, "decision": "reject", "stopped": True, "task": task}

    # First rejection -> back to execute keeping same reviewer & frozen criteria
    task["phase"] = "execute"
    task["state"] = "ready"
    room.save()
    pclient.update_issue(
        task["issue_id"],
        {"phase": "execute", "state": "changes_requested", "feedback": checked["text"]},
        idempotency_key=f"chg:{run_id}",
    )
    return {"accepted": True, "decision": "reject", "stopped": False, "task": task}


def run_next_turn(room, *, paperclip_client=None, hermes_client=None, test_command=None):
    """Execute one phase turn (execute or verify) through Paperclip + Hermes with disconnect safety."""
    lock = _repo_lock(room.d["common"])
    with lock:
        pc = _pc(room)
        task = pc.get("active_task")
        check(task and task.get("state") not in ("closed", "cancelled", "idle"), "No hay una mejora activa.")
        check(task.get("state") not in ("uncertain", "paused", "review_stop", "blocked"),
              f"La tarea está detenida ({task.get('state')}). Reconcilia o reanuda antes de lanzar otro turno.")
        check(not task.get("active_run"), "Ya hay un turno activo en curso.")
        check(task["phase"] in ("execute", "verify"), f"La fase actual ({task['phase']}) no requiere turno de agente.")

        pclient, hclient = make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
        phase = task["phase"]
        actor = task["implementer"] if phase == "execute" else task["reviewer"]
        policy = profile_policy(actor["profile_id"], phase, allowed_paths=task["allowed_paths"])
        run_id = f"run-{task['issue_id']}-{phase}-{uid()[:8]}"
        idem_key = f"turn:{task['issue_id']}:{phase}:{task['head_sha']}:{task['attempts'] + 1}"

        task["attempts"] = int(task.get("attempts") or 0) + 1
        task["active_run"] = {
            "run_id": run_id,
            "phase": phase,
            "actor_id": actor["agent_id"],
            "actor_name": actor["name"],
            "sha": task["head_sha"],
            "idempotency_key": idem_key,
            "state": "running",
            "started_at": int(time.time()),
        }
        task["state"] = "running"
        room.save()

        # Build bounded prompt for Hermes including strictly isolated room & private agent memory
        file_content = source(room.root, task["head_sha"], task["path"])
        mem_bundle = memory.build_context_bundle(room.store, room.id, actor["name"])
        prompt_payload = {
            "issue_id": task["issue_id"],
            "phase": phase,
            "title": task["title"],
            "criteria": task["criteria"],
            "path": task["path"],
            "base_sha": task["head_sha"],
            "content": file_content,
            "compact_retry": bool(task.get("compact_retry")),
            "room_memory": mem_bundle["room_memory"],
            "private_memory": mem_bundle["private_agent_memory"],
        }
        if task.get("last_feedback"):
            prompt_payload["last_feedback"] = task["last_feedback"]
        if phase == "verify" and task.get("deliveries"):
            prompt_payload["diff"] = task["deliveries"][-1]["diff"]
            prompt_payload["tests"] = task["deliveries"][-1]["tests"]
        messages = [
            {
                "role": "system",
                "content": (
                    f"Eres {actor['name']} en fase {phase} de Paperclip. "
                    + ("Devuelve solo JSON con text, path, base_sha y edits o content."
                       if phase == "execute"
                       else "Solo lectura. Devuelve solo JSON con decision (approve|reject), sha, criterion y text.")
                ),
            },
            {"role": "user", "content": json.dumps(prompt_payload, ensure_ascii=False)},
        ]

        try:
            pclient.claim_issue(task["issue_id"], actor["agent_id"], run_id, phase)
            pclient.start_run(
                task["issue_id"],
                agent_id=actor["agent_id"],
                run_id=run_id,
                phase=phase,
                idempotency_key=idem_key,
                payload={"path": task["path"], "base_sha": task["head_sha"]},
            )
            resp = hclient.start_run(
                run_id,
                actor["model"],
                messages,
                policy,
                max_tokens=1500,
                idempotency_key=idem_key,
                metadata={"issue_id": task["issue_id"], "phase": phase},
            )
        except (HermesError, PaperclipError) as exc:
            if exc.kind in ("interrupted", "timeout", "uncertain", "connection"):
                task["state"] = "uncertain"
                if task.get("active_run"):
                    task["active_run"]["state"] = "uncertain"
                task["last_error"] = str(exc)
                room.save()
                room.event(
                    "Sistema",
                    f"Conexión interrumpida tras enviar el turno `{run_id}`. No se repite el trabajo; usa reconciliar para comprobar si terminó.",
                    engine="paperclip",
                    key=f"pc-unc-{run_id}",
                )
                return {"uncertain": True, "run_id": run_id, "error": str(exc), "task": task}
            task["active_run"] = None
            task["state"] = "blocked"
            task["last_error"] = str(exc)
            room.save()
            raise

        # If Hermes returned an async in-progress run, keep running state (with server remote_run_id) until poll/reconcile fetches it
        remote_rid = resp.get("run_id") or run_id
        if task.get("active_run"):
            task["active_run"]["remote_run_id"] = remote_rid
        if (resp.get("state") or resp.get("status") or "").lower() in ("queued", "running", "started"):
            room.save()
            return {"running": True, "run_id": run_id, "remote_run_id": remote_rid, "task": task}

        return ingest_run_result(room, run_id, resp, paperclip_client=pclient, test_command=test_command)


def ingest_run_result(room, run_id, resp, *, paperclip_client=None, test_command=None):
    """Ingest a run result (sync, polled, or late callback), rejecting revoked runs."""
    lock = _repo_lock(room.d["common"])
    with lock:
        pc = _pc(room)
        if run_id in (pc.get("revoked_runs") or []):
            room.event(
                "Sistema",
                f"Se rechazó un resultado tardío del turno revocado `{run_id}`. La rama Git no se ha tocado.",
                engine="paperclip",
                key=f"pc-late-rev-{run_id}",
            )
            return {"accepted": False, "reason": "revoked"}

        task = pc.get("active_task")
        check(task is not None, "No hay una mejora activa para recibir el resultado.")
        active_run = task.get("active_run") or {}
        if active_run and active_run.get("run_id") != run_id:
            return {"accepted": False, "reason": "stale_run"}

        pclient, _ = make_clients(room, paperclip_client=paperclip_client)
        phase = active_run.get("phase") or task["phase"]
        if phase == "execute":
            return _process_execution_result(room, task, run_id, resp, pclient=pclient, test_command=test_command)
        return _process_review_result(room, task, run_id, resp, pclient=pclient)


def reconcile(room, *, paperclip_client=None, hermes_client=None, test_command=None):
    """Recover after disconnect or restart by querying Hermes/Paperclip before ever repeating work."""
    lock = _repo_lock(room.d["common"])
    with lock:
        pc = _pc(room)
        task = pc.get("active_task")
        if not task:
            return {"status": "idle"}
        active_run = task.get("active_run")
        if not active_run:
            return {"status": task.get("state", "idle"), "task": task}

        run_id = active_run["run_id"]
        remote_run_id = active_run.get("remote_run_id") or run_id
        if run_id in (pc.get("revoked_runs") or []):
            task["active_run"] = None
            room.save()
            return {"status": "revoked", "run_id": run_id, "task": task}

        pclient, hclient = make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
        remote = None
        try:
            remote = hclient.get_run(remote_run_id)
        except HermesError as exc:
            if exc.kind == "not_found":
                # Not admitted in Hermes; check Paperclip as well
                try:
                    remote = pclient.get_run(run_id)
                except PaperclipError as pexc:
                    if pexc.kind == "not_found":
                        task["active_run"] = None
                        task["state"] = "ready"
                        task["attempts"] = max(0, int(task.get("attempts") or 1) - 1)
                        room.save()
                        room.event(
                            "Sistema",
                            f"Confirmado que el turno `{run_id}` no llegó a ejecutarse. Puedes continuar sin duplicados.",
                            engine="paperclip",
                            key=f"pc-notadmit-{run_id}",
                        )
                        return {"status": "not_admitted", "run_id": run_id, "task": task}
                    raise
            else:
                return {"status": "uncertain", "error": str(exc), "run_id": run_id, "task": task}

        rstate = (remote.get("state") or "").lower()
        if rstate in ("running", "queued", "started"):
            return {"status": "running", "run_id": run_id, "task": task}
        if rstate == "cancelled":
            pc.setdefault("revoked_runs", []).append(run_id)
            task["active_run"] = None
            task["state"] = "paused"
            room.save()
            return {"status": "cancelled", "run_id": run_id, "task": task}
        if rstate in ("completed", "done", "succeeded"):
            room.event(
                "Sistema",
                f"Recuperado el resultado exacto del turno `{run_id}` tras el corte, sin repetir trabajo.",
                engine="paperclip",
                key=f"pc-recov-{run_id}",
            )
            return ingest_run_result(room, run_id, remote, paperclip_client=pclient, test_command=test_command)

        # Failed remotely
        record_run_cost(room, run_id, remote.get("usage"), model=remote.get("model") or "")
        task["active_run"] = None
        task["last_error"] = remote.get("error") or "El turno terminó con error remoto."
        task["state"] = "retry_pending" if task["attempts"] < task["max_attempts"] else "blocked"
        room.save()
        return {"status": "failed", "error": task["last_error"], "task": task}


def pause_task(room, *, reason="Pausado por el operador", paperclip_client=None, hermes_client=None):
    """Stop new turns, cancel active remote run, revoke its run_id so late results never touch Git."""
    lock = _repo_lock(room.d["common"])
    with lock:
        pc = _pc(room)
        task = pc.get("active_task")
        check(task and task.get("state") not in ("closed", "cancelled"), "No hay una mejora activa para pausar.")
        pclient, hclient = make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
        revoked = None
        active_run = task.get("active_run")
        if active_run:
            run_id = active_run["run_id"]
            remote_run_id = active_run.get("remote_run_id") or run_id
            revoked = run_id
            if run_id not in pc.setdefault("revoked_runs", []):
                pc["revoked_runs"].append(run_id)
            for fn in (lambda: hclient.cancel_run(remote_run_id, reason=reason), lambda: pclient.cancel_run(run_id, reason=reason)):
                try:
                    fn()
                except (HermesError, PaperclipError):
                    pass
            task["active_run"] = None
        task["state"] = "paused"
        task["pause_reason"] = reason
        room.save()
        try:
            pclient.update_issue(task["issue_id"], {"state": "paused", "reason": reason})
        except PaperclipError:
            pass
        room.event("Sistema", f"Mejora `{task['issue_id']}` pausada. {reason}", engine="paperclip")
        return {"paused": True, "revoked_run": revoked, "task": task}


def cancel_task(room, *, reason="Cancelada por el operador", paperclip_client=None, hermes_client=None):
    """Cancel task safely: revoke active run, preserve branch/history/verdicts, free queue."""
    lock = _repo_lock(room.d["common"])
    with lock:
        pc = _pc(room)
        task = pc.get("active_task")
        check(task is not None, "No hay una mejora activa para cancelar.")
        if task.get("active_run") or task.get("state") not in ("paused", "review_stop", "blocked", "approved", "ready"):
            pause_task(room, reason=reason, paperclip_client=paperclip_client, hermes_client=hermes_client)
        pclient, _ = make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
        task["state"] = "cancelled"
        task["cancel_reason"] = reason
        task["closed_at"] = int(time.time())
        try:
            pclient.update_issue(task["issue_id"], {"state": "cancelled", "reason": reason})
        except PaperclipError:
            pass
        pc.setdefault("history", []).append(dict(task))
        pc["active_task"] = None
        room.save()
        room.event(
            "Sistema",
            f"Mejora `{task['issue_id']}` cancelada. Se conservan la rama `{task['branch_ref']}`, el historial y los dictámenes.",
            engine="paperclip",
        )
        return {"cancelled": True, "archived": task}


def resume_task(room, *, paperclip_client=None):
    """Verify stop, reload state from Paperclip + Git, and resume from the last pending step."""
    lock = _repo_lock(room.d["common"])
    with lock:
        pc = _pc(room)
        task = pc.get("active_task")
        check(task and task.get("state") in ("paused", "blocked", "retry_pending"),
              "No hay una mejora pausada para reanudar.")
        check(not task.get("active_run"), "Confirma primero la parada del turno en curso.")
        pclient, _ = make_clients(room, paperclip_client=paperclip_client)
        remote = pclient.get_issue(task["issue_id"])
        if remote.get("head_sha"):
            task["head_sha"] = remote["head_sha"]
        if remote.get("phase") in ("execute", "verify", "close"):
            task["phase"] = remote["phase"]
        task["state"] = "ready"
        task.pop("pause_reason", None)
        room.save()
        room.event("Sistema", f"Mejora `{task['issue_id']}` reanudada en fase `{task['phase']}` (`{task['head_sha'][:10]}`).", engine="paperclip")
        return {"resumed": True, "task": task}


def rebuild_cache(room, *, paperclip_client=None):
    """Rebuild local Paperclip room cache from Paperclip API + Git branches."""
    pc = _pc(room)
    pclient, _ = make_clients(room, paperclip_client=paperclip_client)
    check(bool(pc.get("project_id")), "Falta project_id de Paperclip en la sala.")
    listing = pclient.list_issues(pc["project_id"], company_id=pc.get("company_id") or "")
    issues = listing.get("issues") or listing.get("items") or []
    active_found = None
    history = []
    for item in issues:
        st = (item.get("state") or "").lower()
        branch_ref = item.get("branch_ref") or f"refs/heads/paperclip/{item.get('id')}"
        head_sha = item.get("head_sha") or item.get("base_sha") or ""
        try:
            git_head = git(room.root, "rev-parse", "--verify", branch_ref)
            if git_head:
                head_sha = git_head
        except Exception:
            pass
        rebuilt = {
            "issue_id": item.get("id"),
            "request_key": item.get("idempotency_key", ""),
            "title": item.get("title", ""),
            "criteria": list(item.get("criteria") or []),
            "path": item.get("path", ""),
            "allowed_paths": [item.get("path", "")] if item.get("path") else [],
            "target": (item.get("metadata") or {}).get("target") or room.status()["target"],
            "base_sha": item.get("base_sha", ""),
            "head_sha": head_sha,
            "branch_ref": branch_ref,
            "phase": item.get("phase", "execute"),
            "state": st or "ready",
            "approved_sha": item.get("approved_sha", ""),
            "active_run": None,
            "attempts": 0,
            "max_attempts": 2,
            "rejections": list(item.get("rejections") or []),
            "approvals": list(item.get("approvals") or []),
            "deliveries": list(item.get("deliveries") or []),
        }
        if st in ("closed", "cancelled"):
            history.append(rebuilt)
        else:
            active_found = rebuilt
    pc["active_task"] = active_found
    pc["history"] = history
    room.save()
    return {"rebuilt": True, "active_task": active_found, "history_count": len(history)}


# --- Fase 4: Experimental External Pairing ---

def configure_external_pairing(room, *, public_paperclip_url, channel="chatgpt-dot", paperclip_client=None):
    """Configure optional external Dot pairing over HTTPS Paperclip while keeping Hermes & DB private."""
    pc = _pc(room)
    parsed = urlparse((public_paperclip_url or "").strip())
    check(parsed.scheme == "https" and bool(parsed.hostname),
          "El enlace externo exige HTTPS público hacia Paperclip.")
    # Ensure Hermes remains strictly private
    validate_private_hermes_url(pc.get("hermes_url") or "http://127.0.0.1:8642")
    pclient, _ = make_clients(room, paperclip_client=paperclip_client)
    handshake = pclient.test_pairing_event(channel=channel, room_id=room.id)
    check(bool(handshake.get("ok")), "El evento de prueba de enlace externo no confirmó recepción.")
    pc["pairing"] = {
        "enabled": True,
        "experimental": True,
        "channel": channel,
        "public_url": public_paperclip_url.strip().rstrip("/"),
        "hermes_private": True,
        "db_private": True,
        "single_input_channel": True,
        "verified_at": int(time.time()),
    }
    room.save()
    room.event(
        "Sistema",
        f"Enlace experimental `{channel}` verificado por HTTPS sobre Paperclip (Hermes y base de datos siguen privados).",
        engine="paperclip",
    )
    return pc["pairing"]


# --- Unified Conversational Dispatch via Hermes + Isolated Memory (No legacy Supervisor fallback) ---

def _resolve_chat_targets(room, text):
    pc = _pc(room)
    profiles = list((pc.get("agent_map") or {}).values())
    if not profiles:
        # Build lightweight profile descriptors from room members if team hasn't synced yet
        for mid in room.d.get("members") or []:
            m = room.store.members.get(mid)
            if m:
                profiles.append({
                    "agent_id": mid,
                    "profile_id": m.get("profile", "developer"),
                    "name": m["name"],
                    "role": m.get("profile", "developer"),
                    "role_kind": "verify" if m.get("profile") in ("review", "qa", "security") else "execute",
                    "model": m.get("model", "gpt-5-mini"),
                    "avatar": m.get("avatar", "✨"),
                    "color": m.get("color", "#8b5cf6"),
                })
    if not profiles:
        profiles = [{
            "agent_id": "agent-default",
            "profile_id": "developer",
            "name": "Vega",
            "role": "Código",
            "role_kind": "execute",
            "model": "gpt-5-mini",
            "avatar": "✨",
            "color": "#8b5cf6",
        }]

    mentions = re.findall(r"(?<![\w@])@([\w-]+)", text or "")
    matched = []
    if mentions:
        for name in mentions:
            if name.casefold() in ("equipo", "team", "all", "todos"):
                return profiles[:3]
            found = next((p for p in profiles if p["name"].casefold() == name.casefold()), None)
            if found and found not in matched:
                matched.append(found)
    if not matched:
        # Check bare name addressing like "Vega, revisa..." or "Lúa, comprueba..."
        low = (text or "").casefold()
        for p in profiles:
            if re.search(rf"\b{re.escape(p['name'].casefold())}\b", low):
                matched.append(p)
    return matched[:2] if matched else [profiles[0]]


def _member_visuals(room, agent_name, profile_id):
    for mid in room.d.get("members") or []:
        m = room.store.members.get(mid)
        if m and m["name"].casefold() == str(agent_name).casefold():
            return mid, m.get("avatar", "✨"), m.get("color", "#8b5cf6"), m.get("profile", profile_id)
    return None, "✨", "#8b5cf6", profile_id


ORCHESTRATOR_NAME = "MASTER IA"
_PROCEED_RE = re.compile(
    r"^(?:@?master[\s_-]*ia[,:\s]+)?(?:dale|hazlo|adelante|aplica(?: eso|lo| los cambios)?|implementa(?: eso|lo| los cambios)?|ejecuta(?: eso|lo| lo acordado)?|ponlo en marcha|procede|sigue adelante|adelante con ello)[.!?\s]*$",
    re.I,
)
_AUTONOMOUS_ACTION_RE = re.compile(
    r"(?i)\b(?:busca mejoras|mejora(?:r|lo|s)?|arregla(?:r|lo)?|corrige|corregir|actualiza(?:r|lo)?|optimiza(?:r|lo)?|a[ñn]ade|a[ñn]adir|implementa(?:r|lo)?|aplica(?:r|lo)?|limpia(?:r|lo)?|refactoriza(?:r)?)\b"
)
_PURE_QUESTION_RE = re.compile(
    r"(?i)^\s*¿?(?:c[oó]mo|d[oó]nde|por qu[eé]|cu[aá]l(?:es)?|qu[eé] hace|qu[eé] pasa|expl[ií]came)\b"
)


def assess_proposal_importance(path, title, criteria=None):
    """Decide before starting whether a planned improvement is 'important/large' and needs MASTER approval first."""
    reasons = []
    combined = " ".join([str(path or ""), str(title or ""), " ".join(str(c) for c in (criteria or []))])
    if _PERMISSION_PATTERNS.search(str(path or "")) or _PERMISSION_PATTERNS.search(combined):
        reasons.append("Afecta a permisos, autenticación, seguridad o credenciales.")
    if _DESTRUCTIVE_PATTERNS.search(combined) or re.search(r"(?i)\b(?:borra(?:r)? datos|eliminar tabla|reset --hard|force push|destruir)\b", combined):
        reasons.append("Puede implicar pérdida de datos u operación destructiva.")
    if re.search(r"(?i)\b(?:publica(?:r)? en github|git push|sube a github|haz push|despliega|deploy|release p[úu]blico)\b", combined):
        reasons.append("Implica publicación externa o despliegue.")
    if re.search(r"(?i)\b(?:varios archivos|todo el repositorio|arquitectura completa|reescribir todo)\b", combined):
        reasons.append("Implica una ampliación sustancial del alcance.")
    return bool(reasons), reasons


def orchestrator_announce(room, text, *, reply=None, evidence=None, key=None):
    """Post a visible coordination message from MASTER IA (local orchestrator)."""
    ev = dict(evidence or {})
    ev.setdefault("role", "Orquestador local")
    return emit_evidence_message(
        room,
        ORCHESTRATOR_NAME,
        text,
        kind=ev.get("kind", "orchestration"),
        evidence=ev,
        key=key,
        reply=reply,
        member="master-ia",
        avatar="🤖",
        color="#f59e0b",
        profile="Orquestador local",
        provider="paperclip",
        model="local-orchestrator",
        orchestrator=True,
    )


def _detect_mentioned_file(text, repo_files):
    """Find the most likely authorized repo file referenced in a discussion or request."""
    m = re.search(r"#([^\s#]+)", text or "")
    if m and valid_scope_path(m.group(1)):
        return m.group(1)
    low = (text or "").casefold()
    # Sort longest path first so README.md matches before a shorter basename
    for f in sorted(repo_files or [], key=len, reverse=True):
        if not valid_scope_path(f):
            continue
        base = f.rsplit("/", 1)[-1].casefold()
        if f.casefold() in low or (len(base) >= 4 and base in low):
            return f
    for f in (repo_files or []):
        if valid_scope_path(f):
            return f
    return ""


def _repo_tracked_files(room):
    try:
        raw_ls = git(room.root, "ls-files")
        return [f for f in raw_ls.splitlines() if f.strip()][:60]
    except Exception:
        return []


def orchestrator_auto_close(room, *, paperclip_client=None, test_command=None):
    """Called automatically by MASTER IA once independent review approves a delivery."""
    lock = _repo_lock(room.d["common"])
    with lock:
        pc = _pc(room)
        task = pc.get("active_task")
        if not task or task.get("state") != "approved" or task.get("phase") != "close":
            return {"acted": False}
        sha = task.get("approved_sha") or task.get("head_sha")
        is_large, large_reasons = assess_large_change(room, task)
        if is_large and task.get("master_approved_sha") != sha:
            task["state"] = "awaiting_master_approval"
            task["large_change_reasons"] = large_reasons
            room.save()
            orchestrator_announce(
                room,
                f"Revisión completada sobre `{task['path']}` (`{sha[:10]}`), pero detecté un cambio grande: "
                + " ".join(large_reasons)
                + " Necesito tu aprobación explícita como **MASTER** para integrarlo.",
                reply=task.get("last_review_event_id"),
                evidence={"kind": "large_change_gate", "sha": sha, "file": task["path"]},
                key=f"pc-orch-large-{sha}",
            )
            return {"acted": True, "state": "awaiting_master_approval", "large_change_reasons": large_reasons}

        # Small verified change -> MASTER IA integrates and verifies automatically!
        orchestrator_announce(
            room,
            f"@{task['reviewer']['name']} aprobó `{sha[:10]}` en `{task['path']}` y el cambio es acotado. "
            f"Integro y verifico en `{task['target']}` automáticamente.",
            reply=task.get("last_review_event_id"),
            evidence={"kind": "auto_integrate", "sha": sha, "file": task["path"]},
            key=f"pc-orch-int-{sha}",
        )
        res = integrate_delivery(
            room,
            sha,
            paperclip_client=paperclip_client,
            test_command=test_command,
            origin_channel="master",
        )
        return {"acted": True, "integration": res}


def orchestrate_from_chat(room, *, text, author="MASTER", origin_channel="master", message_id=None,
                          request_id=None, on_progress=None, paperclip_client=None, hermes_client=None):
    """Local MASTER IA orchestrator: detects execution orders ('dale', 'hazlo', 'MASTER IA ...') and launches Paperclip tasks."""
    pc = _pc(room)
    clean = (text or "").strip()
    is_proceed = bool(_PROCEED_RE.match(clean))
    mentions_orch = bool(re.search(r"(?i)(?:^|\s)@?master[\s_-]*ia\b", clean))
    m_hash = re.search(r"#([^\s#]+)", clean)

    if not (is_proceed or mentions_orch or m_hash):
        return None  # Regular chat conversation -> handle_chat_message

    active = pc.get("active_task")
    # If task is awaiting MASTER approval and MASTER says 'dale'/'aprueba'
    if active and active.get("state") == "awaiting_master_approval" and is_proceed and origin_channel == "master":
        sha = active.get("approved_sha") or active.get("head_sha")
        approve_large_change(room, sha, origin_channel="master")
        res = integrate_delivery(room, sha, paperclip_client=paperclip_client, origin_channel="master")
        return {"orchestrated": True, "action": "integrated_large", "result": res}

    # If task is paused/blocked and MASTER says 'dale'/'reanuda'
    if active and active.get("state") in ("paused", "blocked", "retry_pending") and is_proceed:
        res = resume_task(room, paperclip_client=paperclip_client)
        orchestrator_announce(
            room,
            f"Reanudo el encargo `{active['issue_id']}` sobre `{active['path']}` en fase `{active['phase']}`.",
            reply=message_id,
            evidence={"kind": "resume", "issue_id": active["issue_id"], "file": active["path"]},
        )
        return {"orchestrated": True, "action": "resumed", "result": res}

    # Determine target file + objective from #file, last_proposal, or recent thread
    repo_files = _repo_tracked_files(room)
    proposal = pc.get("last_proposal") or {}
    target_path = ""
    title = ""
    criteria = []

    if m_hash and valid_scope_path(m_hash.group(1)):
        target_path = m_hash.group(1)
        goal = re.sub(r"#[^\s#]+", "", clean).strip()
        goal = re.sub(r"(?i)^@?master[\s_-]*ia[,:\s]*", "", goal).strip()
        title = goal[:240] or f"Mejora acotada en {target_path}"
        criteria = [title]
    elif is_proceed and proposal.get("path") and valid_scope_path(proposal["path"]):
        target_path = proposal["path"]
        title = proposal.get("title") or f"Aplicar mejora acordada en {target_path}"
        criteria = list(proposal.get("criteria") or [title])
    else:
        recent_text = "\n".join(e["text"] for e in room.events(8) if not e.get("technical"))
        target_path = _detect_mentioned_file(clean + "\n" + recent_text, repo_files)
        goal = re.sub(r"(?i)^@?master[\s_-]*ia[,:\s]*", "", clean).strip()
        if not goal or is_proceed:
            goal = proposal.get("title") or f"Aplicar la mejora prioritaria acordada en {target_path}"
        title = goal[:240]
        criteria = list(proposal.get("criteria") or [title])

    if not target_path:
        orchestrator_announce(
            room,
            "No he podido identificar qué archivo concreto editar. Indícamelo con `#archivo` o pide primero `@equipo` para acordar el alcance.",
            reply=message_id,
            evidence={"kind": "clarification"},
        )
        return {"orchestrated": True, "action": "needs_file"}

    sub = submit_request(
        room,
        title=title,
        criteria=criteria,
        path=target_path,
        request_id=request_id,
        message_id=message_id,
        source_channel=origin_channel,
        paperclip_client=paperclip_client,
        hermes_client=hermes_client,
    )
    if callable(on_progress):
        try:
            on_progress()
        except Exception:
            pass
    if not sub.get("duplicate") and not sub.get("queued"):
        task = sub["task"]
        pc["last_proposal"] = None
        room.save()
        orchestrator_announce(
            room,
            f"Encargo en marcha sobre `{target_path}` (`{task['issue_id'][:8]}`). "
            f"Coordino el flujo: **@{task['implementer']['name']}** prepara el cambio y **@{task['reviewer']['name']}** hace la revisión independiente del SHA exacto.",
            reply=message_id,
            evidence={"kind": "orchestration", "issue_id": task["issue_id"], "file": target_path, "revision": task["base_sha"]},
            key=f"pc-orch-start-{task['issue_id']}",
        )
        if callable(on_progress):
            try:
                on_progress()
            except Exception:
                pass
    return {"orchestrated": True, "action": "submitted", "result": sub}


def handle_chat_message(room, *, text, author="MASTER", origin_channel="master", message_id=None,
                        request_id=None, max_hops=1, team_discussion=False, on_progress=None,
                        paperclip_client=None, hermes_client=None):
    """Handle any non-file conversation turn through Hermes Gateway with visible agent-to-agent dialogue."""
    pc = _pc(room)
    chat_ledger = pc.setdefault("chat_ledger", {})
    if request_id:
        dedup_key = f"chat-{room.id}-{str(request_id).strip()}"
        if dedup_key in chat_ledger:
            return {"duplicate": True, "replies": chat_ledger[dedup_key].get("replies", [])}
    else:
        dedup_key = None

    _, hclient = make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
    all_profiles = list((pc.get("agent_map") or {}).values())
    if not all_profiles:
        all_profiles = _resolve_chat_targets(room, "@equipo")

    low_txt = (text or "").casefold()
    is_team_ask = bool(
        team_discussion
        or "@equipo" in low_txt
        or any(k in low_txt for k in ("busca mejoras", "mejorar", "revisad", "revisa el", "qué mejorar", "que mejorar", "debat"))
    )
    targets = _resolve_chat_targets(room, text)
    if is_team_ask and len(targets) > 1:
        targets = [targets[0]]

    recent = [
        {"id": e["id"], "author": e["author"], "text": e["text"][:500], "reply": e.get("reply")}
        for e in room.events(14)
        if not e.get("technical")
    ]
    # Ground agents with tracked files list of this repo so discussion is concrete
    repo_files = []
    try:
        raw_ls = git(room.root, "ls-files")
        repo_files = [f for f in raw_ls.splitlines() if f.strip()][:40]
    except Exception:
        pass

    replies = []
    visited = set()
    queue = [(t, message_id, text, author, 0) for t in targets]

    while queue:
        agent, reply_to_id, prompt_text, prompt_author, hop = queue.pop(0)
        akey = agent["name"].casefold()
        if akey in visited:
            continue
        visited.add(akey)

        peers = [p["name"] for p in all_profiles if p["name"].casefold() != akey]
        peer_hint = (
            f" Tus compañeros en esta sala son: {', '.join('@' + n for n in peers)}. "
            + (f"Si propones algo o detectas una duda, dirígete directamente a @{peers[0]} para contrastarlo." if hop == 0 and peers else "")
            if peers else ""
        )

        run_id = f"chat-{room.id[:8]}-{uid()[:8]}"
        pc["chat_run"] = {
            "run_id": run_id,
            "agent": agent["name"],
            "role": agent.get("role") or agent.get("profile_id", "agente"),
            "state": "running",
            "reply": reply_to_id,
            "started_at": int(time.time()),
        }
        room.save()
        if callable(on_progress):
            try:
                on_progress()
            except Exception:
                pass

        try:
            policy = profile_policy(agent["profile_id"], "verify")  # Chat turns are strictly read-only
            mem = memory.build_context_bundle(room.store, room.id, agent["name"])
            route = select_route(provider="openai", phase="chat", profile=agent["profile_id"], user_text=prompt_text)
            messages = [
                {
                    "role": "system",
                    "content": (
                        f"Eres {agent['name']} (rol: {agent.get('role') or agent['profile_id']}) en la sala «{room.d['name']}». "
                        f"Respondes a {prompt_author} (canal: {origin_channel}).{peer_hint} "
                        "Responde en español, claro, concreto y conversacional (2-4 frases). "
                        "Si quieres guardar una nota privada para ti en esta sala o una decisión compartida de sala, "
                        "o pedir ayuda a un especialista puntual, puedes devolver JSON con "
                        '{"text":"...", "memory_note":"opcional", "room_decision":"opcional", '
                        '"ask_specialist":{"skill":"...","reason":"...","question":"...","delivery":"..."}}; '
                        "si no, responde en texto normal."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps({
                        "room": room.d["name"],
                        "origin_channel": origin_channel,
                        "author": prompt_author,
                        "message": prompt_text,
                        "repo_files": repo_files,
                        "recent_thread": recent,
                        "room_memory": mem["room_memory"],
                        "private_agent_memory": mem["private_agent_memory"],
                    }, ensure_ascii=False),
                },
            ]
            resp = hclient.start_run(
                run_id,
                route["primary_model"],
                messages,
                policy,
                max_tokens=min(900, route["max_tokens"]),
                idempotency_key=run_id,
                metadata={"kind": "chat", "room_id": room.id, "agent": agent["name"], "origin_channel": origin_channel},
            )
            if (resp.get("state") or "").lower() in ("queued", "running", "started"):
                remote_rid = resp.get("run_id") or run_id
                for _ in range(40):
                    polled = hclient.get_run(remote_rid)
                    if (polled.get("state") or "").lower() not in ("queued", "running", "started"):
                        resp = polled
                        break
                    time.sleep(0.5)

            record_run_cost(room, run_id, resp.get("usage"), model=resp.get("model") or route["primary_model"])
            raw_text = (resp.get("text") or "").strip()
            check(bool(raw_text), f"@{agent['name']} terminó sin respuesta.")

            reply_text = raw_text
            ask_spec = None
            try:
                parsed = _extract_json_object(raw_text)
                if isinstance(parsed.get("text"), str) and parsed["text"].strip():
                    reply_text = parsed["text"].strip()
                if isinstance(parsed.get("memory_note"), str) and parsed["memory_note"].strip():
                    memory.remember_agent(room.store, room.id, agent["name"], parsed["memory_note"], ref=run_id)
                if isinstance(parsed.get("room_decision"), str) and parsed["room_decision"].strip():
                    memory.remember_room(room.store, room.id, parsed["room_decision"], author=agent["name"], ref=run_id)
                if isinstance(parsed.get("ask_specialist"), dict):
                    ask_spec = parsed["ask_specialist"]
            except Exception:
                pass

            mid, avatar, color, role_label = _member_visuals(room, agent["name"], agent.get("role") or agent["profile_id"])
            ev_id = emit_evidence_message(
                room,
                agent["name"],
                reply_text[:4000],
                kind="chat_reply",
                evidence={"run_id": run_id, "origin_channel": origin_channel, "role": role_label},
                key=f"pc-chat-{run_id}",
                reply=reply_to_id,
                member=mid or agent["agent_id"],
                avatar=avatar,
                color=color,
                profile=role_label,
                provider="hermes",
                model=resp.get("model") or route["primary_model"],
            )
            replies.append({"event_id": ev_id, "agent": agent["name"], "run_id": run_id, "text": reply_text})
            recent.append({"id": ev_id, "author": agent["name"], "text": reply_text[:500], "reply": reply_to_id})
            if callable(on_progress):
                try:
                    on_progress()
                except Exception:
                    pass

            # If agent recommended a specialist in chat, invoke read-only specialist citing this message
            if ask_spec and ask_spec.get("skill") and ask_spec.get("question"):
                consult_specialist(
                    room,
                    skill=ask_spec["skill"],
                    reason=ask_spec.get("reason") or f"Solicitado por @{agent['name']} en el chat",
                    question=ask_spec["question"],
                    evidence_text=ask_spec.get("evidence") or reply_text[:1500],
                    deliverable=ask_spec.get("delivery") or "Diagnóstico puntual",
                    duration="puntual",
                    persistent=ask_spec.get("persistent") is True,
                    reply_to=ev_id,
                    paperclip_client=paperclip_client,
                    hermes_client=hclient,
                )

            # Bounded agent-to-agent follow-up: explicit @mention OR automatic peer review in team discussions!
            if hop < max_hops:
                next_peer = None
                peer_mentions = re.findall(r"(?<![\w@])@([\w-]+)", reply_text)
                for pname in peer_mentions:
                    peer = next((p for p in all_profiles if p["name"].casefold() == pname.casefold()), None)
                    if peer and peer["name"].casefold() not in visited:
                        next_peer = peer
                        break
                if next_peer is None and is_team_ask:
                    next_peer = next((p for p in all_profiles if p["name"].casefold() not in visited), None)
                if next_peer is not None:
                    queue.append((next_peer, ev_id, reply_text, agent["name"], hop + 1))
        finally:
            pc["chat_run"] = None
            room.save()

    if dedup_key:
        chat_ledger[dedup_key] = {"at": int(time.time()), "replies": [r["event_id"] for r in replies]}
        room.save()

    # After a multi-agent team discussion, MASTER IA decides autonomously whether to launch immediately or ask MASTER
    wants_auto_exec = bool(
        (team_discussion or (_AUTONOMOUS_ACTION_RE.search(text or "") and not _PURE_QUESTION_RE.search(text or "")))
        and not pc.get("active_task")
    )
    if is_team_ask and replies and not pc.get("active_task"):
        combined_replies = "\n".join(r["text"] for r in replies)
        detected = _detect_mentioned_file(text + "\n" + combined_replies, repo_files)
        if detected:
            summary_line = replies[0]["text"].splitlines()[0][:200]
            prop_title = f"Aplicar mejora prioritaria acordada en {detected}: {summary_line}"
            prop_criteria = [
                f"Aplicar los cambios prioritarios acordados sobre {detected}",
                "Mantener intacto el contenido ajeno al encargo y pasar validación independiente",
            ]
            pc["last_proposal"] = {
                "path": detected,
                "title": prop_title,
                "criteria": prop_criteria,
                "based_on": replies[-1]["event_id"],
                "at": int(time.time()),
            }
            room.save()
            imp, rev = _resolve_roles(pc, room)
            is_important, imp_reasons = assess_proposal_importance(detected, text + " " + prop_title, prop_criteria)

            if wants_auto_exec and not is_important:
                sub = submit_request(
                    room,
                    title=prop_title[:240],
                    criteria=prop_criteria,
                    path=detected,
                    message_id=message_id,
                    source_channel=origin_channel,
                    paperclip_client=paperclip_client,
                    hermes_client=hclient,
                )
                if not sub.get("duplicate") and not sub.get("queued"):
                    task = sub["task"]
                    pc["last_proposal"] = None
                    room.save()
                    orchestrator_announce(
                        room,
                        f"He evaluado el acuerdo sobre `{detected}` como **cambio pequeño y seguro**. "
                        f"Lanzo el encargo automáticamente (`{task['issue_id'][:8]}`, **@{imp['name']}** → **@{rev['name']}**) hasta la integración verificada.",
                        reply=replies[-1]["event_id"],
                        evidence={"kind": "auto_launch", "issue_id": task["issue_id"], "file": detected, "revision": task["base_sha"]},
                        key=f"pc-orch-auto-{task['issue_id']}",
                    )
            elif is_important:
                orchestrator_announce(
                    room,
                    f"El cambio propuesto sobre `{detected}` es **importante**: {' '.join(imp_reasons)} "
                    "Me detengo aquí y espero tu aprobación explícita como **👑 MASTER** (escribe **«dale»** si quieres que lo ejecute).",
                    reply=replies[-1]["event_id"],
                    evidence={"kind": "proposal_needs_master", "file": detected},
                    key=f"pc-orch-imp-{replies[-1]['event_id']}",
                )
            else:
                orchestrator_announce(
                    room,
                    f"Acuerdo listo sobre `{detected}` entre **@{imp['name']}** y **@{rev['name']}**. "
                    "Si quieres que lo aplique de forma autónoma, di **«dale»** o pídeme directamente que mejore el archivo.",
                    reply=replies[-1]["event_id"],
                    evidence={"kind": "proposal_ready", "file": detected},
                    key=f"pc-orch-prop-{replies[-1]['event_id']}",
                )
            if callable(on_progress):
                try:
                    on_progress()
                except Exception:
                    pass
    return {"duplicate": False, "replies": replies}


# --- Large Change Gate Reserved Strictly to MASTER ---

_DESTRUCTIVE_PATTERNS = re.compile(
    r"(?i)\b(?:DROP\s+TABLE|TRUNCATE\s+TABLE|DELETE\s+FROM\s+\w+\s*;|shutil\.rmtree|rm\s+-rf|os\.remove|unlink\()"
)
_PERMISSION_PATTERNS = re.compile(
    r"(?i)(?:\b(?:auth|permission|acl|rbac|secret|vault|token|password|credential|private_key|oauth|sudo)\b|\.env\b)"
)


def assess_large_change(room, task, *, diff_text="", publish_external=False):
    """Determine if a change is 'large' and therefore requires explicit MASTER approval."""
    reasons = []
    if publish_external:
        reasons.append("Publicación externa (push/PR o despliegue fuera del repositorio local).")

    path = str(task.get("path") or "")
    changed_files = []
    try:
        raw_files = git(room.root, "diff", "--name-only", task["base_sha"], task["head_sha"])
        changed_files = [f for f in raw_files.splitlines() if f.strip()]
    except Exception:
        changed_files = [path] if path else []

    if len(changed_files) > 1:
        reasons.append(f"Ampliación sustancial del alcance ({len(changed_files)} archivos modificados).")

    if not diff_text and task.get("deliveries"):
        diff_text = task["deliveries"][-1].get("diff", "")
    added_or_removed = [
        ln for ln in (diff_text or "").splitlines()
        if (ln.startswith("+") and not ln.startswith("+++")) or (ln.startswith("-") and not ln.startswith("---"))
    ]
    if len(added_or_removed) > 250:
        reasons.append(f"Ampliación sustancial del cambio ({len(added_or_removed)} líneas modificadas).")

    added_lines = "\n".join(ln[1:] for ln in added_or_removed if ln.startswith("+"))
    if _DESTRUCTIVE_PATTERNS.search(added_lines):
        reasons.append("Posible pérdida de datos u operación destructiva detectada en el diff.")

    if _PERMISSION_PATTERNS.search(path) or _PERMISSION_PATTERNS.search(added_lines):
        reasons.append("Cambio relacionado con permisos, autenticación, seguridad o credenciales.")

    return bool(reasons), reasons


def approve_large_change(room, sha, *, origin_channel="master"):
    """Explicit approval for large changes — strictly reserved to MASTER."""
    check(origin_channel == "master", "Solo MASTER puede aprobar cambios grandes o de alto impacto.")
    pc = _pc(room)
    task = pc.get("active_task")
    check(task is not None and task.get("head_sha") == sha, "La versión pendiente de aprobación ha cambiado.")
    task["master_approved_sha"] = sha
    task["master_approved_at"] = int(time.time())
    if task.get("state") == "awaiting_master_approval":
        task["state"] = "approved"
    room.save()
    room.event(
        "Sistema",
        f"MASTER aprobó explícitamente el cambio grande `{sha[:10]}`.",
        technical=True,
        engine="paperclip",
        key=f"pc-master-appr-{sha}",
    )
    return {"approved": True, "sha": sha, "task": task}


# --- Fase 5: Verified Integration, GitHub PR Gate Separation & Squash Recheck ---

def integrate_delivery(room, sha, *, paperclip_client=None, test_command=None,
                       github_pr_checks_pending=False, perform_local_ff=True,
                       origin_channel="master", publish_external=False):
    """Integrate approved SHA or verify post-merge/squash state; enforce MASTER approval on large changes."""
    lock = _repo_lock(room.d["common"])
    with lock:
        pc = _pc(room)
        task = pc.get("active_task")
        check(task is not None, "No hay una mejora activa para integrar.")
        check(task.get("approved_sha") == sha and task.get("head_sha") == sha,
              "Solo la aprobación de la última versión entregada habilita la integración.")

        is_large, large_reasons = assess_large_change(room, task, publish_external=publish_external)
        if is_large and task.get("master_approved_sha") != sha:
            if origin_channel != "master":
                task["state"] = "awaiting_master_approval"
                task["large_change_reasons"] = large_reasons
                room.save()
                room.event(
                    "Sistema",
                    "Cambio grande reservado a MASTER: " + " ".join(large_reasons),
                    technical=True,
                    engine="paperclip",
                    key=f"pc-need-master-{sha}",
                )
                return {
                    "integrated": False,
                    "state": "awaiting_master_approval",
                    "large_change_reasons": large_reasons,
                    "sha": sha,
                }
            # Direct explicit MASTER call in the app counts as MASTER approval
            task["master_approved_sha"] = sha
            task["large_change_reasons"] = large_reasons

        if github_pr_checks_pending:
            task["state"] = "awaiting_pr_checks"
            room.save()
            room.event(
                "Dekaz",
                f"Versión `{sha[:10]}` aprobada técnicamente, pero la integración espera las comprobaciones del PR en GitHub.",
                coordination=True,
                engine="paperclip",
            )
            return {"integrated": False, "state": "awaiting_pr_checks", "sha": sha}

        pclient, _ = make_clients(room, paperclip_client=paperclip_client)
        target = task["target"]
        target_ref = "refs/heads/" + target
        current_head = git(room.root, "rev-parse", target_ref)

        # If target is still at base_sha and local fast-forward is requested, apply clean ff-only merge
        if perform_local_ff and current_head == task["base_sha"]:
            check(git(room.root, "symbolic-ref", "HEAD") == target_ref, "Selecciona primero la rama de destino.")
            check(not git(room.root, "status", "--porcelain"), "Hay cambios locales sin guardar antes de integrar.")
            git(room.root, "merge", "--ff-only", "--no-edit", sha)

        verification = verify_integration(
            room.root,
            target,
            sha,
            base_sha=task["base_sha"],
            allow_squash_recheck=True,
            test_command=test_command,
        )

        if not verification["ok"]:
            # Squash diverged or post-squash tests failed -> reopen review automatically!
            task["phase"] = "verify"
            task["state"] = "reopened"
            task["approved_sha"] = ""
            task["last_feedback"] = verification["reason"]
            room.save()
            pclient.update_issue(
                task["issue_id"],
                {"phase": "verify", "state": "reopened", "reason": verification["reason"]},
                idempotency_key=f"reopen:{sha}",
            )
            emit_evidence_message(
                room,
                "Sistema",
                f"Se reabre la revisión porque el contenido integrado en `{target}` no coincide o fallaron las pruebas: {verification['reason']}",
                kind="integration_reopen",
                evidence={
                    "issue_id": task["issue_id"],
                    "target": target,
                    "approved_sha": sha,
                    "verified_sha": verification.get("target_sha", ""),
                    "mode": verification.get("mode", "diverged"),
                },
                key=f"pc-reopen-{sha}",
                technical=True,
            )
            return {"integrated": False, "reopened": True, "verification": verification, "task": task}

        verified_sha = verification["target_sha"]
        task["state"] = "closed"
        task["integrated_sha"] = verified_sha
        task["integration_mode"] = verification["mode"]
        task["closed_at"] = int(time.time())
        pclient.update_issue(
            task["issue_id"],
            {"state": "closed", "integrated_sha": verified_sha, "integration_mode": verification["mode"]},
            idempotency_key=f"close:{verified_sha}",
        )
        pc.setdefault("history", []).append(dict(task))
        pc["active_task"] = None
        room.save()

        emit_evidence_message(
            room,
            "Sistema",
            f"Integración verificada en `{target}` · `{verified_sha[:10]}` (modo `{verification['mode']}`).",
            kind="integration",
            evidence={
                "issue_id": task["issue_id"],
                "target": target,
                "approved_sha": sha,
                "verified_sha": verified_sha,
                "mode": verification["mode"],
            },
            key=f"pc-int-{verified_sha}",
            revision=verified_sha,
            technical=True,
        )
        return {"integrated": True, "verification": verification, "closed_task": task}


# --- Fase 3 & 4: Separated Status View (Available vs Participants vs Active Execution) ---

def status_view(room):
    pc = _pc(room)
    task = pc.get("active_task")
    available_profiles = list((pc.get("agent_map") or {}).values())
    participants = []
    if task:
        participants.append({"role": "execute", **task["implementer"]})
        participants.append({"role": "verify", **task["reviewer"]})
        for sp in task.get("specialists") or []:
            participants.append({"role": "specialist", "name": sp["skill"], "state": sp["state"], "read_only": True})
    active_execution = None
    if task:
        active_run = task.get("active_run")
        active_execution = {
            "issue_id": task["issue_id"],
            "title": task["title"],
            "path": task["path"],
            "phase": task["phase"],
            "state": task["state"],
            "owner": task["implementer"]["name"] if task["phase"] == "execute" else task["reviewer"]["name"],
            "head_sha": task["head_sha"],
            "approved_sha": task.get("approved_sha", ""),
            "branch_ref": task["branch_ref"],
            "run_id": active_run["run_id"] if active_run else "",
            "run_state": active_run["state"] if active_run else "",
            "last_error": task.get("last_error", ""),
            "large_change_reasons": list(task.get("large_change_reasons") or []),
            "awaiting_master_approval": task.get("state") == "awaiting_master_approval",
            "rejections": len(task.get("rejections") or []),
            "can_integrate": bool(task.get("approved_sha") and task["approved_sha"] == task["head_sha"] and task["state"] in ("approved", "awaiting_master_approval")),
        }
    accounted = pc.get("accounted_runs") or {}
    spend = {
        "usd": round(sum(float(x.get("usd", 0.0)) for x in accounted.values()), 6),
        "tokens": sum(int(x.get("tokens", 0)) for x in accounted.values()),
        "runs": len(accounted),
        "partial_coverage": bool(pc.get("partial_cost_coverage")),
        "internal_cap_disabled": True,
    }
    chat_run = pc.get("chat_run")
    ok_switch, switch_reason = room.engine_idle_check()
    return {
        "engine": room.engine(),
        "can_switch_engine": ok_switch,
        "switch_block_reason": switch_reason,
        "base_url": pc.get("base_url", "http://127.0.0.1:3100"),
        "hermes_url": pc.get("hermes_url", "http://127.0.0.1:8642"),
        "project_id": pc.get("project_id", ""),
        "team_synced": bool(pc.get("team_synced")),
        "pending_approvals": list(pc.get("pending_approvals") or []),
        "available_profiles": available_profiles,
        "task_participants": participants,
        "active_execution": active_execution,
        "chat_run": chat_run if (chat_run and chat_run.get("state") == "running") else None,
        "team_history": list(pc.get("team_history") or [])[-20:],
        "memory": memory.summary_for_room(room.store, room.id),
        "pending_requests": list(pc.get("pending_requests") or []),
        "history_count": len(pc.get("history") or []),
        "spend": spend,
        "pairing": pc.get("pairing"),
        "last_health": pc.get("last_health"),
    }
