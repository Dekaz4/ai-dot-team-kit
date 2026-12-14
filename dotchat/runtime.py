"""Supervised model calls, dynamic agent-to-agent handoffs, @equipo rounds and live streaming."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from .store import check, safe, uid
from .providers import connection
from .gitops import source, git, apply_edits, MAX_SOURCE_BYTES
from .nvidia import NvidiaNemotronClient
from .router import consultation_output_cap, select_route
from . import automation
from . import consult
from . import tasks

TEAM_MENTIONS = {"equipo", "todos", "team", "all"}


class InvalidDelivery(ValueError):
    """A complete proposal failed a local check and can be corrected."""


def spool(room, run, kind):
    return room.store.home / (run + "." + kind)


def extract_json_object(raw):
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    elif not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            text = text[start : end + 1]
    return json.loads(text)


def extract_file_attachments(room, history, message):
    """Include only files explicitly attached to the human request being sent."""
    seen, attachments = set(), []
    refs = []
    for txt in (x["text"] for x in history if x.get("human") and x["id"] == message):
        for match in re.findall(r"(?<![\w/])#([a-zA-Z0-9_][a-zA-Z0-9_./-]{0,180}\.[a-zA-Z0-9]{1,8})", txt):
            if match not in seen:
                seen.add(match)
                refs.append(match)
    if not refs:
        return []
    try:
        target = room.status()["target"]
        head = git(room.root, "rev-parse", "refs/heads/" + target)
    except Exception:
        return []
    for rel in refs[:3]:
        try:
            body = source(room.root, head, rel)[:14000]
            safe(body, max_len=16000)
            attachments.append({"path": rel, "content": body})
        except ValueError:
            continue
    return attachments


def recipient(room, reply=None):
    """Only route within this room. A conversation never grants a kit turn."""
    members = room.d["members"]
    if reply is not None:
        row = room.db.execute("select body from events where room=? and id=?", (room.id, reply)).fetchone()
        check(row, "La respuesta pertenece a otro grupo")
        mid = json.loads(row[0]).get("member")
        if mid in members:
            return mid
    if not members:
        return None
    work = room.d["work"]
    if work:
        turn = work.get("turn") or {}
        bound = work["bindings"].get(turn.get("profile"))
        if bound in members:
            return bound
    return next(
        (mid for mid in members if room.store.members[mid]["profile"] not in ("invitado", "review")),
        members[0],
    )


def delivery_error(room, detail, **meta):
    room.event("Sistema", detail, notice=True, **meta)


def pending_retry(room):
    """Resolve the last human request by id, never by event adjacency."""
    message = room.last_human()
    if not message:
        return None
    rows = room.db.execute(
        "select body from events where room=? and id>? and "
        "(json_extract(body,'$.completed_for')=? or json_extract(body,'$.failed_for')=? or (json_extract(body,'$.reply')=? "
        "and json_extract(body,'$.member') is not null)) order by id desc limit 1",
        (room.id, message, message, message, message),
    ).fetchone()
    if not rows:
        return message, None
    event = json.loads(rows[0])
    return (message, event["failed_mid"]) if event.get("failed_mid") else None


def drop_round(room, message):
    room.d["queue"] = [
        entry
        for entry in room.d["queue"]
        if isinstance(entry, dict) and entry["message"] != message
    ]


def proposal(room, mid=None, operational=False, reply=None, consultation=None, responds_to=None, hop=0, advisor=None):
    d, w = room.d, room.d["work"]
    check(not d["job"] and not d["blocked"] and not d["pending"], "Resuelve el turno pendiente o la pausa")
    limits = d["limits"]
    if not w and not d["job"] and d["began"] and time.time() >= d["began"] + limits["seconds"]:
        # Auto-renew idle conversation window when no governed work turn is active
        d["began"] = time.time()
    check(d["count"] < limits["calls"],
          f"Límite de intervenciones de la ronda ({d['count']}/{limits['calls']}). Pulsa Nuevo debate para continuar.")
    check(
        not d["began"] or time.time() < d["began"] + limits["seconds"],
        "Tiempo de la ronda agotado. Pulsa Nuevo debate para continuar.",
    )
    s, state = room.state() if consultation or operational or advisor else (room.status(), {})
    brief = state.get("config", {}).get("brief", {})
    active = state.get("active") or {}
    check(not s["paused"], "Proyecto en pausa")
    if consultation:
        consult.validate(room, consultation, s)
        remaining = 3 - consultation["step"]
        needed_output = sum(
            min(consultation_output_cap(room.store.members[consult.participant(consultation, step)]["provider"], step,
                                        len(consultation.get("candidates", ()))),
                limits["output"])
            for step in range(consultation["step"], 3)
        )
        check(
            d["count"] + remaining <= limits["calls"]
            and d["reserved"] + needed_output <= limits["total"],
            f"La consulta necesita {remaining} intervenciones. Pulsa Nuevo debate o ajusta los límites de la ronda.",
        )
    t, phase, instruction = (
        s["task"],
        None,
        (
            "Responde en español, en una o dos frases, al mensaje indicado en reply. Usa las intervenciones recientes sobre el tema. "
            "Si piden una mejora, sugiere un enfoque concreto y cómo comprobarlo. Si necesitas la visión de otro miembro del grupo, "
            "menciónalo con @Nombre. Describe las comprobaciones propuestas en futuro. Las acciones reales se registran "
            "durante una mejora. El proyecto ya está vinculado a esta sala. El equipo puede inspeccionarlo desde "
            "el chat. No pidas adjuntar el repositorio, habilitar acceso local ni pulsar botones para revisarlo."
        ),
    )
    if w:
        t = room.current()
    if operational:
        check(w and t["phase"] in ("execute", "verify"), "Se requiere una tarea en ejecución o revisión")
        automation.check_routes(room, w)
        phase = t["phase"]
        mid = w["bindings"][t["owner"]]
    if advisor:
        check(w and advisor["task"] == t["id"] and advisor["sha"] == t["head"] and advisor["state"] == "queued"
              and advisor["mid"] not in w["bindings"].values(), "Asesor fuera del encargo")
        mid, phase = advisor["mid"], "advice"
    check(mid in d["members"] or advisor, "Selecciona un participante del grupo")
    m = room.store.members[mid]
    key = connection(m["provider"], m["alias"])
    if m["provider"] not in ("bridge", "ollama", "free"):
        check(
            room.store.has_credential(m["provider"], m["alias"], m.get("custom_url", "")),
            "Configura la clave en Conexiones API o la variable " + key + " en tu entorno",
        )
    history = room.events(24)
    if reply:
        row = room.db.execute("select body from events where room=? and id=?", (room.id, reply)).fetchone()
        check(row, "La respuesta pertenece a otro grupo")
        if not any(x["id"] == reply for x in history):
            history.append(dict(id=reply, **json.loads(row[0])))
    else:
        reply = history[-1]["id"] if history else None

    single_reply = any(e["id"] == reply and e.get("personal_dot") and e.get("single_reply") for e in history)
    full_chat = [x for x in history if x.get("member") or x.get("personal_dot")
                 or x.get("human") and not x.get("status_query")]
    if single_reply:
        full_chat = [x for x in full_chat if x["id"] == reply]
    atts = extract_file_attachments(room, history, reply) if not (consultation or operational or hop or advisor) else []
    src_code, diff_code = "", ""
    if operational:
        src_code = safe(source(room.root, t["head"], w["path"]), max_len=MAX_SOURCE_BYTES + 4000)
        if phase == "verify":
            diff_code = git(
                room.root, "diff", "--no-ext-diff", "--no-textconv", "--unified=8", t["base"], t["head"], "--", w["path"]
            )

    focus_id = responds_to or reply
    focus_msg = next((x["text"] for x in reversed(full_chat) if x["id"] == focus_id), "")
    if not focus_msg and full_chat:
        focus_msg = full_chat[-1]["text"]
    if advisor:
        focus_msg = advisor["question"]
    report = (consultation or w or {}).get("report") or {}
    needs = (advisor["skill"],) if advisor else (consultation or active).get("needs", ())

    route = select_route(
        provider=m["provider"],
        requested_model=m["model"],
        profile=m["profile"],
        phase=phase,
        consult_step=consultation["step"] if consultation else None,
        candidate_count=len((consultation or {}).get("candidates", ())),
        user_text=focus_msg,
        has_attachments=bool(atts),
        source_len=len(src_code),
        diff_len=len(diff_code),
        rejections=sum(r["decision"] == "reject" for r in active.get("reviews", [])),
        project_complexity=brief.get("complexity", "low"),
        project_risk=brief.get("risk", "medium"),
        task_needs=needs,
        finding_rule=report.get("rule"),
        limit_output=limits["output"],
    )
    retry_route = (w or {}).get("retry_route") or {}
    reuse_route = operational and (phase, t["head"]) == (retry_route.get("phase"), retry_route.get("sha"))
    if reuse_route:
        route.update({key: value for key, value in retry_route.items() if key not in ("phase", "sha") and value is not None})
    if m["provider"] == "nvidia":
        api_key, base_url, _ = room.store.get_api_key("nvidia", m["alias"])
        client = NvidiaNemotronClient(api_key=api_key, base_url=base_url)
        chosen = client.resolve_model(route["primary_model"], automatic=route["auto"] and not reuse_route)
        route.update(primary_model=chosen, candidates=[chosen])

    # Adaptive history pruning to save input tokens while keeping the replied message & latest clarifications
    sliced = full_chat[-route["history_limit"] :] if len(full_chat) > route["history_limit"] else full_chat
    if reply and not any(x["id"] == reply for x in sliced):
        target_ev = next((x for x in full_chat if x["id"] == reply), None)
        if target_ev:
            sliced = [target_ev, *sliced]
    if responds_to and not any(x["id"] == responds_to for x in sliced):
        resp_ev = next((x for x in full_chat if x["id"] == responds_to), None)
        if resp_ev:
            sliced = [*sliced, resp_ev]
    char_cap = 900 if route["tier"] == "nano" else 1600
    context = [
        dict(id=x["id"], author=x["author"], text=x["text"][:char_cap], reply=x.get("reply"))
        for x in sliced
    ]

    prompt = dict(
        project=d["name"],
        agent=m["name"],
        instructions=m["instructions"],
        profile=m["profile"],
        reply=responds_to or reply,
        conversation=context,
        task={k: t[k] for k in ("id", "title", "criteria", "head", "phase")} if t else None,
    )
    if not consultation and not operational and not advisor and not single_reply:
        prompt["team"] = [
            {
                "name": room.store.members[k]["name"],
                "profile": room.store.members[k]["profile"],
                "specialty": room.store.members[k]["instructions"][:120],
            }
            for k in d["members"]
        ]
        if atts:
            prompt["attachments"] = atts
    if operational:
        prompt["file"] = w["path"]
        if phase == "execute" or len(src_code) + len(diff_code) <= 42000:
            prompt["source"] = src_code
        if phase == "execute":
            if len(src_code.splitlines()) > 45:
                instruction = (
                    'Propón el cambio ahorrando tokens de salida: usa bloques quirúrgicos '
                    '{"text":"explicación breve","edits":[{"search":"líneas exactas actuales","replace":"líneas nuevas"}]} '
                    '(o "content" solo si reescribes casi todo el archivo).'
                )
            else:
                instruction = (
                    'Propón el cambio solicitado. Responde SOLO JSON válido con '
                    '{"text":"explicación breve","edits":[{"search":"fragmento exacto actual","replace":"nuevo fragmento"}]} '
                    'o {"text":"explicación breve","content":"archivo completo actualizado"}'
                )
        else:
            prompt["diff"] = diff_code
            instruction = (
                'Contrasta el diff con todos los criterios y la evidencia. En text indica en hasta 45 palabras '
                'la comprobación que justifica aprobar o el defecto concreto que impide hacerlo. '
                'Responde SOLO JSON válido con {"text":"motivo breve","decision":"approve o reject",'
                '"sha":"SHA completo de task.head"}.'
            )
        instruction = automation.enrich_prompt(room, t, prompt, instruction)
        if phase == "execute" and t["base"] != t["head"]:
            prompt["previous_diff"] = git(room.root, "diff", "--no-ext-diff", "--no-textconv",
                                          t["base"], t["head"], "--", w["path"])[:18000]
            instruction += (" Si el anterior cambio tocó otra función, restáurala. Puedes usar base='original' "
                            "junto con edits para aplicar el parche a la versión base, conservando solo los cambios pertinentes.")
            if w.get("compact") and (w.get("report") or {}).get("rule") == "timeout":
                prompt["source"] = source(room.root, t["base"], w["path"])
                prompt["edit_base"] = "original"
                instruction += (" El archivo source corresponde a la base original. Se aplicarán los edits a ese texto. "
                                "Limítate a la llamada sin timeout del símbolo indicado. Mantén sus comprobaciones de retorno y salida.")
    if advisor:
        prompt = dict(project=d["name"], agent=m["name"], profile=m["profile"], instructions=m["instructions"],
                      evidence={"question": advisor["question"]}, revision=t["head"][:10])
        instruction = ("Tu participación es una consulta puntual de solo lectura. Responde en español a la pregunta técnica "
                       "con una recomendación verificable y sus límites en menos de 120 palabras. No has ejecutado pruebas, "
                       "no puedes escribir código en la rama, delegar ni aprobar. No inventes resultados.")
    if consultation:
        instruction = consult.prepare(room, consultation, prompt)
        prompt["project_assessment"] = {key: brief[key] for key in ("complexity", "risk") if key in brief}
    effective_max = min(limits["output"], route["max_tokens"])
    check(d["reserved"] + effective_max <= limits["total"],
          "Límite de salida de la ronda alcanzado. Pulsa Nuevo debate para continuar.")
    prompt["format"] = instruction
    text = json.dumps(prompt, ensure_ascii=False)
    check(len(text) < 180000, "El diff completo supera el contexto de revisión. Acota la entrega." if phase == "verify"
          else "Contexto demasiado largo")
    for value in (text[i : i + 23000] for i in range(0, len(text), 23000)):
        safe(value, max_len=24000)
    if operational or advisor:
        if not w["turn"]:
            room.claim(advisor)
        check(
            w["turn"]["phase"] == t["phase"] and w["turn"].get("advice") == (advisor["id"] if advisor else None)
            and room.current()["head"] == t["head"],
            "El estado ha cambiado",
        )
    run = w["turn"]["run"] if operational or advisor else uid()
    job = dict(
        run=run,
        mid=mid,
        phase=phase,
        sha=t["head"] if t else None,
        state="calling",
        started=time.time(),
        compact_retry=bool(w and operational and w.get("compact")),
        base_edits=prompt.get("edit_base") == "original",
        reply=reply,
        responds_to=responds_to,
        hop=hop,
        human=room.last_human(),
        prompt=text,
        max_tokens=effective_max,
        provider=m["provider"],
        model=route["primary_model"] if m["provider"] != "free" else m["model"],
        model_candidates=route["candidates"] if m["provider"] != "free" else [],
        reasoning_effort=route["reasoning_effort"],
        route_tier=route["tier"],
        route_reason=route["reason"],
        alias=m["alias"],
        custom_url=m.get("custom_url", ""),
        version=m["version"],
    )
    if advisor:
        job["advisor"] = advisor["id"]
        advisor.update(state="calling", run=run)
    if single_reply:
        job["single_reply"] = True
    if consultation:
        job.update(consult=consultation, sha=consultation["sha"], responds_to=prompt["reply"])
    d["count"] += 1
    d["began"] = d["began"] or time.time()
    d["reserved"] += effective_max
    d["job"] = job
    room.save()
    return job


def _queue_agent_handoffs(room, job, text, event_id):
    """If an agent mentions @Teammate in normal chat, automatically hand off the turn within safety bounds."""
    if job.get("phase") or job.get("consult") or job.get("single_reply"):
        return
    prefs = room.store.get_prefs()
    if not prefs.get("auto_handoff", True):
        return
    hop = int(job.get("hop") or 0)
    max_hops = int(prefs.get("max_hops", 3))
    if hop >= max_hops:
        return
    d = room.d
    names = {room.store.members[k]["name"].casefold(): k for k in d["members"] if k != job["mid"]}
    mentioned_mids = []
    for raw_name in re.findall(r"(?<![\w@])@([\w-]+)", text):
        low = raw_name.casefold()
        if low in TEAM_MENTIONS:
            for k in d["members"]:
                if k != job["mid"] and k not in mentioned_mids:
                    mentioned_mids.append(k)
        elif low in names and names[low] not in mentioned_mids:
            mentioned_mids.append(names[low])
    if not mentioned_mids:
        return
    already_queued = {
        e.get("mid")
        for e in d["queue"]
        if isinstance(e, dict) and e.get("message") == job["reply"]
    }
    new_entries = []
    limits = d["limits"]
    avail_calls = limits["calls"] - d["count"] - len(d["queue"])
    for target_mid in mentioned_mids:
        if target_mid in already_queued or len(new_entries) >= avail_calls:
            continue
        if d["reserved"] + (len(d["queue"]) + len(new_entries) + 1) * limits["output"] > limits["total"]:
            break
        new_entries.append(
            dict(
                mid=target_mid,
                message=job["reply"],
                responds_to=event_id,
                hop=hop + 1,
                auto=True,
            )
        )
    if new_entries:
        d["queue"] = new_entries + d["queue"]
        room.save()


def handoff(room, peer, text, fallback):
    """Use the actual explanation, keeping assertions of execution in signed-off events."""
    clean = []
    for part in re.split(r"(?<=[.!?])\s+|\n", text):
        part = re.sub(r"^@[^\s,:]+[:,]?\s*", "", part.strip())
        if not part or part.casefold() in {"propuesta", "propuesta preparada para revisión.", "correcto", "ok"}:
            continue
        if consult.chat_text(room, None, part) != part or len(part) > 400:
            continue
        clean.append(part)
        if len(clean) == 2:
            break
    return f"@{peer}, " + (" ".join(clean) or fallback)


def account(room, job, result):
    """Charge each real receipt once, including incomplete responses."""
    if job.get("accounted"):
        return
    import math
    cost = float(result.get("cost_usd") or 0.0)
    tokens = result.get("tokens") or 0
    cached = int(result.get("cached_tokens") or 0)
    check(math.isfinite(cost) and cost >= 0 and type(tokens) is int and tokens >= 0 and cached >= 0, "Consumo inválido")
    room.d["tokens"] += tokens
    room.d["cost_usd"] = round(float(room.d.get("cost_usd") or 0.0) + cost, 6)
    job["accounted"] = True
    room.store.record_spend(cost, tokens, cached, result.get("resolved_model") or job["model"], room=room)


def receive(room, result):
    d, job = room.d, room.d["job"]
    check(job and job["state"] == "calling" and not d["blocked"], "La ejecución ya no admite respuestas")
    if job["phase"]:
        check(room.current()["head"] == job["sha"], "La versión ha cambiado")
    account(room, job, result)
    if result.get("error"):
        raise ValueError(safe(result["error"]))
    raw_text = safe(result["text"], max_len=MAX_SOURCE_BYTES + 12000)
    m = room.store.members[job["mid"]]
    if job["phase"]:
        reply = {"text":raw_text} if job.get("advisor") else extract_json_object(raw_text)
        check(isinstance(reply, dict), "Se esperaba una entrega estructurada")
        raw_exp = (reply.get("text") or reply.get("explanation") or "Propuesta preparada para revisión.").strip()
        text = safe(raw_exp)
        reply["text"] = text
        if job.get("advisor"):
            text = reply["text"] = consult.chat_text(room, None, safe(text, max_len=2400))
        elif "ask" in reply:
            ask = reply["ask"]
            check(room.d["work"].get("auto") and isinstance(ask, dict)
                  and not set(reply).intersection(("files", "edits", "content", "decision")), "Solicitud de apoyo no válida")
            text = safe(f"@Dekaz, necesito apoyo en {ask['skill']}. {ask['reason']} {ask['question']}", max_len=1200)
        elif job["phase"] == "execute":
            w = room.d["work"]
            if "edits" in reply and "content" not in reply:
                origin = w["base"] if job.get("base_edits") or reply.get("base") == "original" else job["sha"]
                base_src = source(room.root, origin, w["path"])
                reply["content"] = apply_edits(base_src, reply["edits"])
            if "files" in reply:
                files = reply.pop("files")
                check(isinstance(files, dict) and set(files) == {w["path"]}, "La entrega debe limitarse al archivo autorizado")
                reply["content"] = files[w["path"]]
            safe(reply["content"], max_len=MAX_SOURCE_BYTES + 4000)
            if w.get("auto"):
                from .evidence import validate_change
                original = source(room.root, w["base"], w["path"])
                try:
                    validate_change(w["path"], original, reply["content"], w.get("report"))
                except SyntaxError as exc:
                    raise InvalidDelivery("La propuesta tiene un error de sintaxis.") from exc
                except ValueError as exc:
                    raise InvalidDelivery(str(exc)) from exc
                reviewer = room.store.members[w["bindings"][room.current()["plan"]["verify"]]]["name"]
                focus = (w.get("report") or {}).get("symbol") or w["path"]
                text = handoff(room, reviewer, text, f"¿puedes revisar mi propuesta para {focus}?")
        else:
            check(
                reply["sha"] == job["sha"] and reply["decision"] in ("approve", "reject"),
                "Dictamen inválido",
            )
            if d["work"].get("auto"):
                owner = room.store.members[d["work"]["bindings"][room.current()["plan"]["execute"][0]]]["name"]
                text = (f"@{owner}, propongo aprobar este cambio." if reply["decision"] == "approve" else
                        handoff(room, owner, text, "necesito una corrección. Revisa los criterios pendientes."))
            else:
                text = reply["decision"] + " · " + reply["sha"] + "\n" + text
        job.update(answer=reply, state="ready")
    else:
        discussion = job.get("consult")
        if discussion and discussion["step"] == 1 and raw_text.lstrip().startswith("[REVISAR]"):
            # A review objection may stop a proposal. Conversation can never grant permission.
            discussion["review_block"] = True
            raw_text = raw_text.lstrip()[len("[REVISAR]"):].strip() or "Falta confirmar el alcance de esta propuesta."
        text = consult.chat_text(room, discussion, safe(raw_text))
        d["job"] = None
    tokens = result.get("tokens")
    rid = result.get("request")
    if rid is not None:
        check(isinstance(rid, str) and len(rid) < 256, "Identificador de petición inválido")
        safe(rid)
    turn = job.get("consult")
    if turn:
        consult.validate(room, turn, room.status())
        consult.advance(room, turn)
    used_provider = result.get("resolved_provider") or job["provider"]
    used_model = result.get("resolved_model") or job["model"]
    cost_usd = float(result.get("cost_usd") or 0.0)
    cached_tok = int(result.get("cached_tokens") or 0)
    event_id = room.event(
        m["name"],
        text,
        key="msg-" + job["run"],
        run=job["run"],
        member=m["id"],
        profile=m.get("profile", ""),
        provider=used_provider,
        model=used_model,
        route_tier=job.get("route_tier"),
        route_reason=job.get("route_reason"),
        cost_usd=cost_usd,
        cached_tokens=cached_tok,
        alias=job["alias"],
        version=job["version"],
        reply=job["reply"],
        request=rid,
        tokens=tokens,
        revision=job["sha"],
        responds_to=job.get("responds_to"),
        hop=job.get("hop", 0),
        consult_for=job["reply"] if turn else None,
        stage=("Consulta", "Revisión", "Propuesta")[turn["step"]] if turn else None,
        specialist=bool(job.get("advisor")),
        task=room.d["work"]["id"] if room.d["work"] else None,
    )
    job["event"] = event_id
    if turn and turn["step"] == 2:
        report = turn["report"]
        if d.get("draft") != turn:
            detail = ("Conservo el análisis en el chat. El archivo solo admite lectura."
                      if not report["editable"] else "Hay un mensaje posterior. No he iniciado el cambio.")
            automation.announce(room, detail, reply=turn["message"], revision=job["sha"])
        try:
            automation.draft_ready(room, turn)
        except (ValueError, RuntimeError, OSError) as exc:
            automation.announce(room, "Borrador conservado. " + (str(exc)[:300] if isinstance(exc, ValueError) else "Revisa el estado del proyecto."))
    elif not job["phase"] and not turn:
        _queue_agent_handoffs(room, job, text, event_id)


def discard(room, *, retrying=False):
    d, job = room.d, room.d["job"]
    check(job and job["state"] in ("ready", "error"), "No hay una propuesta descartable")
    if job["phase"]:
        check(not job.get("candidate"), "Hay una rama preparada. Recupera la entrega antes de continuar.")
        if not retrying:
            d["work"]["auto"] = False
            d["work"].pop("halt", None)
            room.save()
        room.finish("Propuesta retirada o error técnico. Consultar " + job["run"], action="fail")
    d.update(job=None, queue=[])
    room.save()


def _worker_python():
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.is_file():
            return str(cand)
    return str(exe)


def launch(job, output, extra_env=None):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {"SYSTEMROOT", "WINDIR", "PATH", "LANG", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA"}
    }
    key = connection(job["provider"], job["alias"])
    if job["provider"] not in ("ollama", "free", "bridge") and key in os.environ:
        env[key] = os.environ[key]
    elif job["provider"] == "free":
        for fp in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"):
            if fp in os.environ:
                env[fp] = os.environ[fp]
    if extra_env:
        env.update(extra_env)
    si = None
    if os.name == "nt" and hasattr(subprocess, "STARTUPINFO"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    with output.open("wb") as out:
        p = subprocess.Popen(
            [_worker_python(), "-I", "-B", str(Path(__file__).with_name("providers.py"))],
            env=env,
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=subprocess.DEVNULL,
            startupinfo=si,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    try:
        payload = {k: v for k, v in job.items() if k != "consult"}
        if job.get("consult"):
            payload["system"] = json.loads(job["prompt"])["format"]
        p.stdin.write(json.dumps(payload).encode("utf-8"))
        p.stdin.close()
    except OSError:
        p.kill()
        p.wait()
        raise
    return p


class Supervisor:
    def __init__(self):
        self.processes = {}

    def live_state(self, room):
        """Return real-time typing and streaming status for Telegram/WhatsApp UI."""
        job = room.d.get("job")
        queued = []
        for entry in room.d.get("queue") or []:
            mid = entry if isinstance(entry, str) else entry.get("mid")
            if mid in room.store.members:
                queued.append(room.store.members[mid]["name"])
        if not job or job.get("state") != "calling":
            return {"active": False, "queued": queued}
        m = room.store.members.get(job["mid"], {})
        partial, prov, mod = "", job.get("provider", ""), job.get("model", "")
        stream_file = spool(room, job["run"], "stream")
        if stream_file.is_file():
            try:
                pkt = json.loads(stream_file.read_text(encoding="utf-8"))
                partial = pkt.get("partial", "")
                prov = pkt.get("provider") or prov
                mod = pkt.get("model") or mod
            except Exception:
                pass
        stage_label = "escribiendo..."
        if job.get("consult"):
            stage_label = ("consultando al equipo...", "revisando el código...", "preparando propuesta...")[
                job["consult"]["step"]
            ]
        elif job.get("phase") == "execute":
            stage_label = "preparando cambios en código..."
        elif job.get("phase") == "verify":
            stage_label = "verificando diff y criterios..."
        elif job.get("provider") == "bridge":
            stage_label = "esperando al operador del puente..."
        return {
            "active": True,
            "run": job["run"],
            "mid": job["mid"],
            "name": m.get("name", "Agente"),
            "avatar": m.get("avatar", "✨"),
            "color": m.get("color", "#8b5cf6"),
            "profile": m.get("profile", ""),
            "stage": stage_label,
            "partial": partial,
            "provider": prov,
            "model": mod,
            "route_reason": job.get("route_reason", ""),
            "reply": job.get("responds_to") or job.get("reply"),
            "queued": queued,
        }

    def send(self, room, text, reply=None):
        status_message = automation.progress(room, text, reply)
        if status_message is not None:
            return status_message
        consultation = consult.conversation_request(room, text, reply)
        if consultation or tasks.requested(text):
            # A second search must not count as a clarification of a job in progress.
            check(not any(room.d.get(k) for k in ("work", "job", "queue", "pending", "blocked")),
                  "El equipo ya tiene una intervención pendiente. Se conserva el turno actual.")
            status = room.status()
            check(not (status["task"] or status["running"] or status["paused"]),
                  "Hay una tarea o una pausa en el proyecto. Se conserva el turno actual.")
        check(not (room.d.get("job") or {}).get("candidate"),
              "Recupera la entrega guardada antes de enviar otro mensaje. No se ha iniciado ninguna llamada.")
        message = room.human(text, reply)
        if text.lower().strip(" .!¡") in {"para", "pausa", "detente", "parad", "detener", "pausar", "stop"}:
            if not room.d["blocked"]:
                self.stop(room)
            return message
        w = room.d.get("work")
        if w and w.get("auto") and not w.get("presented"):
            w["clarification"] = text[:1200]
            room.event("Dekaz", "He guardado tu mensaje. Comprobaré el alcance antes de continuar.", coordination=True)
            return message
        self.route(room, message, text, reply, consultation=consultation)
        return message

    def retry(self, room, message):
        d = room.d
        check(not d["job"] and not d["blocked"] and not d["pending"], "El grupo tiene una operación pendiente")
        check(message and room.last_human() == message, "Selecciona el último mensaje del grupo")
        row = room.db.execute("select body from events where room=? and id=?", (room.id, message)).fetchone()
        original = json.loads(row[0])
        pending = pending_retry(room)
        check(pending, "El mensaje ya recibió una respuesta")
        self.route(room, message, original["text"], original.get("reply"), retry_mid=pending[1])

    def route(self, room, message, text, reply, retry_mid=None, *, consultation=None, task_request=None):
        d = room.d
        if d["blocked"]:
            if (d.get("work") or {}).get("review_stop"):
                return delivery_error(room, "Mensaje guardado. La mejora alcanzó el límite de dos rechazos. "
                                      "Puedes archivarla con «Cancelar mejora».")
            return delivery_error(room, "Mensaje guardado. El grupo está detenido. Pulsa «Reanudar» para volver a enviar.")
        directed = task_request or (task_request is None and not consultation and tasks.requested(text))
        if directed:
            try:
                check(room.store.get_prefs()["auto_work"], "La coordinación automática está desactivada.")
                names = {room.store.members[k]["name"].casefold() for k in d["members"]}
                mentions = re.findall(r"(?<![\w@])@([\w-]+)", text)
                check(all(n.casefold() in names | TEAM_MENTIONS | {"dekaz"} for n in mentions),
                      "Mención desconocida. Elige un participante de esta sala.")
                tasks.prepare(room, message, text)
                automation.start(room)
            except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
                detail = str(exc) if isinstance(exc, ValueError) else "Comprueba el estado de Git y el archivo indicado."
                delivery_error(room, "Encargo bloqueado. " + detail, failed_for=message, blocked_task=True)
            return
        if consultation is None:
            consultation = consult.conversation_request(room, text, reply, before=message)
        if not d["members"] and not consultation:
            return delivery_error(room, "No hay participantes. Pulsa Añadir agente y después Reintentar.")
        if d["pending"] or (d["job"] and (d["job"]["phase"] or d["job"]["state"] != "calling")):
            return delivery_error(room, "Intervención guardada. Resuelve el turno pendiente antes de continuar.")
        names = {room.store.members[k]["name"].casefold(): k for k in d["members"]}
        mentions = re.findall(r"(?<![\w@])@([\w-]+)", text)
        unknown = [n for n in mentions if n.casefold() not in names and n.casefold() not in TEAM_MENTIONS
                   and not (consultation and n.casefold() == "dekaz")]
        if unknown:
            return delivery_error(
                room,
                "Mención desconocida. Elige un participante de la lista o usa @equipo. No se envió el mensaje.",
            )
        turn = None
        if retry_mid:
            check(retry_mid in d["members"], "El destinatario ya no está en el grupo")
            selected = [retry_mid]
            row = room.db.execute(
                "select body from events where room=? and json_extract(body,'$.failed_for')=? "
                "order by id desc limit 1",
                (room.id, message),
            ).fetchone()
            if row:
                turn = json.loads(row[0]).get("consult")
        elif consultation and not d["work"]:
            d.update(draft=None, permission=None)
            try:
                if d.get("managed_team"):
                    from .teams import refresh_if_changed
                    refresh_if_changed(room)
                turn = consult.team(room, message)
                if turn is None:
                    return
                # Replies and mentions can request evidence, never grant permission for code work.
                direct = not reply and not mentions
                if not direct:
                    addressed = names.get(mentions[0].casefold()) if mentions else recipient(room, reply)
                    if addressed in d["members"] and addressed != turn["reviewer"]:
                        turn["lead"] = addressed
                turn["delegated_search"] = direct and automation.delegated(room) and consult.delegation_requested(text)
                turn["execute"] = direct and (turn["delegated_search"] or consult.execute_requested(text)) and room.store.get_prefs()["auto_work"]
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                return delivery_error(room, str(exc) if isinstance(exc, ValueError) else "Revisa el estado local.")
        else:
            selected = []
            for n in mentions:
                low = n.casefold()
                if low in TEAM_MENTIONS:
                    ordered = sorted(
                        d["members"],
                        key=lambda k: (1 if room.store.members[k]["profile"] == "review" else 0),
                    )
                    for k in ordered[:max(0, d["limits"]["calls"] - d["count"] - len(d["queue"]))]:
                        if k not in selected:
                            selected.append(k)
                else:
                    k = names[low]
                    if k not in selected:
                        selected.append(k)
            if not selected:
                selected = [recipient(room, reply)]
        entries = (
            [consult.entry(turn)]
            if turn
            else [dict(mid=mid, message=message, hop=0) for mid in selected]
        )
        d["queue"] = d["queue"] + entries if d["job"] else entries
        room.save()
        if not d["job"]:
            self.next(room)

    def next(self, room):
        while room.d["queue"] and not room.d["job"] and not room.d["blocked"]:
            entry = room.d["queue"].pop(0)
            if isinstance(entry, str):
                mid, message, responds_to, hop = entry, room.last_human(), None, 0
            else:
                mid = entry["mid"]
                message = entry["message"]
                responds_to = entry.get("responds_to")
                hop = entry.get("hop", 0)
            try:
                turn = entry.get("consult") if isinstance(entry, dict) else None
                self.begin(
                    room,
                    mid,
                    reply=message,
                    consultation=turn,
                    responds_to=responds_to,
                    hop=hop,
                )
            except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as e:
                drop_round(room, message)
                job = room.d["job"]
                if job and not job["phase"] and job["state"] == "error":
                    room.d["job"] = None
                detail = str(e) if isinstance(e, ValueError) else "Revisa el proyecto y la instalación de Python."
                delivery_error(
                    room,
                    f"No se pudo contactar con {room.store.members[mid]['name']}. {detail}",
                    failed_for=message,
                    failed_mid=mid,
                    consult=turn,
                )

    def begin(self, room, mid=None, operational=False, reply=None, consultation=None, responds_to=None, hop=0, advisor=None):
        job = proposal(room, mid, operational, reply, consultation, responds_to=responds_to, hop=hop, advisor=advisor)
        file = spool(room, job["run"], "request")
        stream_path = spool(room, job["run"], "stream")
        try:
            if job["provider"] == "bridge":
                file.write_text(
                    json.dumps({k: job[k] for k in ("run", "model", "prompt", "max_tokens")}, ensure_ascii=False),
                    encoding="utf8",
                )
            else:
                job_for_child = dict(job, stream_file=str(stream_path))
                extra_env = room.store.build_provider_env(job)
                # Keep 2-arg call when extra_env is empty for mock compatibility, else pass extra_env
                proc = (
                    launch(job_for_child, spool(room, job["run"], "response"), extra_env)
                    if extra_env
                    else launch(job_for_child, spool(room, job["run"], "response"))
                )
                self.processes[room.id] = proc
                job["pid"] = proc.pid
                room.save()
        except (OSError, ValueError, RuntimeError):
            job.update(state="error", error_kind="auth", error="No se pudo iniciar el proveedor. Revisa la conexión.")
            room.save()
            raise
        return job["run"]

    def tick(self, room):
        d, job = room.d, room.d["job"]
        if not job or job["state"] != "calling":
            return automation.drive(self, room)
        if time.time() >= d["began"] + d["limits"]["seconds"]:
            self.stop(room)
            return True
        proc = self.processes.get(room.id)
        if proc and proc.poll() is None:
            return False
        out = spool(room, job["run"], "response")
        if not proc and not out.exists():
            return False
        self.processes.pop(room.id, None)
        result = {}
        complete_receipt = False
        try:
            check(out.stat().st_size < 600000, "Respuesta excesiva")
            result = json.loads(out.read_text(encoding="utf8").splitlines()[-1])
            if job["provider"] == "bridge":
                check(result["run"] == job["run"] and result.get("request"), "Recibo de ejecución incorrecto")
            complete_receipt = isinstance(result, dict) and (isinstance(result.get("text"), str)
                                                             or isinstance(result.get("error"), str))
            receive(room, result)
        except Exception as e:
            job["state"] = "error"
            d["job"] = job if job["phase"] else None
            drop_round(room, job["reply"])
            agent = room.store.members[job["mid"]]["name"]
            detail = str(e)[:240] if type(e) in (ValueError, InvalidDelivery) else "Revisa formato, modelo y conexión."
            kind = result.get("error_kind") if isinstance(result, dict) else None
            if isinstance(e, InvalidDelivery):
                kind = "validation"
            if not complete_receipt:
                kind = "interrupted"
                detail = "El recibo de la ejecución está incompleto. Revisa el resultado antes de repetir la llamada."
            job.update(error=detail, error_kind=kind or ("format" if isinstance(e, (json.JSONDecodeError, KeyError)) else "unknown"))
            if job.get("advisor"):
                for item in d.get("specialists", []):
                    if item["id"] == job["advisor"]:
                        item["state"] = "blocked"
            delivery_error(
                room,
                f"{agent} no pudo responder mediante {job['provider']}. " + detail,
                run=job["run"],
                provider=job["provider"],
                failed_for=job["reply"] if not job["phase"] else None,
                failed_mid=job["mid"],
                consult=job.get("consult"),
            )
        finally:
            out.unlink(missing_ok=True)
            spool(room, job["run"], "request").unlink(missing_ok=True)
            spool(room, job["run"], "stream").unlink(missing_ok=True)
        self.next(room)
        if not d.get("pending"):
            automation.drive(self, room)
        return True

    def stop(self, room):
        d, job, w = room.d, room.d["job"], room.d["work"]
        check(not (job or {}).get("candidate"), "Recupera la entrega guardada antes de pausar")
        d.update(blocked=True, queue=[])
        if w:
            w["auto"] = False
        room.event("Sistema", "Deteniéndose · no se aceptan más acciones")
        proc = self.processes.get(room.id)
        if proc:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=4)
            self.processes.pop(room.id, None)
        remote_unknown = False
        if job and job["state"] in ("calling", "unknown"):
            out = spool(room, job["run"], "response")
            remote_unknown = True
            if job["provider"] == "lobehub" and out.exists():
                try:
                    rid = json.loads(out.read_text(encoding="utf8").splitlines()[0])["pending"]
                    receipt = spool(room, job["run"], "cancel")
                    extra_env = room.store.build_provider_env(job)
                    cancel_job = dict(provider="lobehub", alias=job["alias"], cancel=True, request=rid)
                    child = launch(cancel_job, receipt, extra_env) if extra_env else launch(cancel_job, receipt)
                    try:
                        child.wait(8)
                        remote_unknown = not json.loads(receipt.read_bytes()).get("confirmed")
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                except (OSError, KeyError, ValueError, IndexError):
                    pass
            spool(room, job["run"], "request").unlink(missing_ok=True)
            spool(room, job["run"], "stream").unlink(missing_ok=True)
            job["state"] = "unknown" if remote_unknown else "stopped"
        room.save()
        if w and not d["pending"]:
            s = room.status()
            if s["task"] and s["task"]["id"] == w["id"] and not s["paused"]:
                check(
                    not s["running"] or (w["turn"] and s["running"][0]["run"] == w["turn"]["run"]),
                    "Otro ejecutor conserva el turno",
                )
                room.operation("pause", reason="Detención solicitada desde el chat")
        room.event(
            "Sistema",
            "Proceso local detenido. Falta confirmar la parada externa."
            if remote_unknown
            else "Detenido · trabajo conservado",
        )

    def resume(self, room, confirmed=False):
        d, w, job = room.d, room.d["work"], room.d["job"]
        check(d["blocked"] and room.id not in self.processes and not d["pending"], "No se puede reanudar")
        check(not job or job["state"] != "unknown" or confirmed, "Verifica la parada externa")
        check(not room.rejection_guard(), "Dos rechazos. Límite de la tarea.")
        if w:
            s = room.status()
            check(s["task"] and s["task"]["id"] == w["id"], "La tarea cambió fuera del chat")
            if not s["paused"]:
                self.stop(room)
            room.operation("resume", reason="Parada verificada en el escritorio", stopped=True)
        if job:
            for ext in ("request", "response", "cancel", "stream"):
                spool(room, job["run"], ext).unlink(missing_ok=True)
        d.update(blocked=False, job=None, queue=[])
        room.save()
        if w:
            room.operation("reconcile")
            dispatch_validate(room)
        room.event("Sistema", "Sesión recuperada · sin reenvíos automáticos")


def dispatch_validate(room):
    from dotkit.cli import dispatch
    return dispatch(room.root, "validate", remote=room.d["remote"])
