"""Supervised model calls. Only human actions can apply a proposed delivery."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from .store import check, safe, uid
from .providers import connection
from .gitops import source, git
from . import consult


def spool(room, run, kind):
    return room.store.home / (run + "." + kind)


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
    return next((mid for mid in members
                 if room.store.members[mid]["profile"] not in ("invitado", "review")), members[0])


def delivery_error(room, detail, **meta):
    room.event("Sistema", detail, notice=True, **meta)


def pending_retry(room):
    """Resolve the last human request by id, never by event adjacency."""
    message = room.last_human()
    if not message:
        return None
    rows = room.db.execute(
        "select body from events where room=? and id>? and "
        "(json_extract(body,'$.failed_for')=? or (json_extract(body,'$.reply')=? "
        "and json_extract(body,'$.member') is not null)) order by id desc limit 1",
        (room.id, message, message, message)).fetchone()
    if not rows:
        return message, None
    event = json.loads(rows[0])
    return (message, event["failed_mid"]) if event.get("failed_mid") else None


def drop_round(room, message):
    # Do not delegate the rest of a failed multi-agent round. New human requests are separate.
    room.d["queue"] = [entry for entry in room.d["queue"]
                       if isinstance(entry, dict) and entry["message"] != message]


def proposal(room, mid=None, operational=False, reply=None, consultation=None):
    d, w = room.d, room.d["work"]
    check(not d["job"] and not d["blocked"] and not d["pending"], "Resuelve el turno pendiente o la pausa")
    limits = d["limits"]
    check(d["count"] < limits["calls"] and d["reserved"] + limits["output"] <= limits["total"],
          "Se agotó el presupuesto." + ("" if w else " Pulsa Nuevo debate y vuelve a enviar."))
    check(not d["began"] or time.time() < d["began"] + limits["seconds"],
          "Tiempo agotado." + ("" if w else " Pulsa Nuevo debate y vuelve a enviar."))
    s = room.status()
    check(not s["paused"], "Proyecto en pausa")
    if consultation:
        consult.validate(room, consultation, s)
        remaining = 3 - consultation["step"]
        check(d["count"] + remaining <= limits["calls"]
              and d["reserved"] + remaining * limits["output"] <= limits["total"],
              f"La consulta necesita {remaining} intervenciones. Revisa el presupuesto o pulsa Nuevo debate.")
    t, phase, instruction = s["task"], None, (
        "Responde en español al mensaje del usuario indicado en reply, teniendo en cuenta las intervenciones posteriores. "
        "Si pide una mejora, sugiere un cambio concreto y cómo comprobarlo. Si falta contexto, pregunta. "
        "Solo estás conversando. No puedes modificar código, ejecutar herramientas ni iniciar tareas. "
        "Para realizar un cambio, el usuario debe pulsar Nueva mejora.")
    if w:
        t = room.current()
    if operational:
        check(w and t["phase"] in ("execute", "verify"), "Se requiere una tarea en ejecución o revisión")
        phase = t["phase"]
        mid = w["bindings"][t["owner"]]
    check(mid in d["members"], "Selecciona un participante del grupo")
    m = room.store.members[mid]
    key = connection(m["provider"], m["alias"])
    if m["provider"] not in ("bridge", "ollama"):
        check(os.getenv(key), "Configura la variable " + key + " en tu entorno y reinicia")
    history = room.events(24)
    if reply:
        row = room.db.execute("select body from events where room=? and id=?", (room.id, reply)).fetchone()
        check(row, "La respuesta pertenece a otro grupo")
        if not any(x["id"] == reply for x in history):
            history.append(dict(id=reply, **json.loads(row[0])))
    else:
        reply = history[-1]["id"] if history else None
    context = [dict(id=x["id"], author=x["author"], text=x["text"][:1400], reply=x.get("reply"))
               for x in history if x.get("member") or x.get("human")]
    prompt = dict(project=d["name"], agent=m["name"], instructions=m["instructions"], profile=m["profile"], reply=reply,
                  conversation=context, task={k: t[k] for k in ("id", "title", "criteria", "head", "phase")} if t else None)
    if operational:
        prompt["file"] = w["path"]
        prompt["source"] = safe(source(room.root, t["head"], w["path"]))
        if phase == "execute":
            instruction = 'Propón un cambio. Solo JSON {"text":"explicación","content":"archivo completo"}'
        else:
            prompt["diff"] = git(room.root, "diff", "--no-ext-diff", "--no-textconv",
                                 t["base"], t["head"], "--", w["path"])[:14000]
            instruction = 'Revisa el diff y los criterios. Solo JSON {"text":"pruebas y motivos","decision":"approve o reject","sha":"SHA completo de task.head"}'
    if consultation:
        instruction = consult.prepare(room, consultation, prompt)
    prompt["format"] = instruction
    text = json.dumps(prompt, ensure_ascii=False)
    check(len(text) < 66000, "Contexto demasiado largo")
    for value in (text[i:i+23000] for i in range(0, len(text), 23000)):
        safe(value)
    if operational:
        if not w["turn"]:
            room.claim()
        check(w["turn"]["phase"] == phase and room.current()["head"] == t["head"], "El estado ha cambiado")
    run = w["turn"]["run"] if operational else uid()
    job = dict(run=run, mid=mid, phase=phase, sha=t["head"] if t else None, state="calling",
               started=time.time(), reply=reply, human=room.last_human(), prompt=text, max_tokens=limits["output"],
               provider=m["provider"], model=m["model"], alias=m["alias"], version=m["version"])
    if consultation:
        job.update(consult=consultation, sha=consultation["sha"], responds_to=prompt["reply"])
    d["count"] += 1
    d["began"] = d["began"] or time.time()
    d["reserved"] += limits["output"]
    d["job"] = job
    room.save()
    return job


def receive(room, result):
    d, job = room.d, room.d["job"]
    check(job and job["state"] == "calling" and not d["blocked"], "La ejecución ya no admite respuestas")
    if job["phase"]:
        check(room.current()["head"] == job["sha"], "La versión ha cambiado")
    if result.get("error"):
        raise ValueError(safe(result["error"]))
    text = safe(result["text"])
    m = room.store.members[job["mid"]]
    if job["phase"]:
        reply = json.loads(text)
        check(isinstance(reply, dict), "Se esperaba una entrega estructurada")
        text = safe(reply["text"])
        if job["phase"] == "execute":
            safe(reply["content"])
        else:
            check(reply["sha"] == job["sha"] and reply["decision"] in ("approve", "reject"), "Dictamen inválido")
            text = reply["decision"] + " · " + reply["sha"] + "\n" + text
        job.update(answer=reply, state="ready")
    else:
        d["job"] = None
    tokens = result.get("tokens")
    if type(tokens) is int and tokens >= 0:
        d["tokens"] += tokens
    rid = result.get("request")
    if rid is not None:
        check(isinstance(rid, str) and len(rid) < 256, "Identificador de petición inválido")
        safe(rid)
    turn = job.get("consult")
    if turn:
        consult.validate(room, turn, room.status())
        consult.advance(room, turn)
    room.event(m["name"], text, key="msg-" + job["run"], run=job["run"], member=m["id"],
               provider=job["provider"], model=job["model"], alias=job["alias"], version=job["version"],
               reply=job["reply"], request=rid, tokens=tokens, revision=job["sha"],
               responds_to=job.get("responds_to"), consult_for=job["reply"] if turn else None,
               stage=("Consulta", "Revisión", "Propuesta")[turn["step"]] if turn else None,
               task=room.d["work"]["id"] if room.d["work"] else None)
    if turn and turn["step"] == 2:
        report = turn["report"]
        detail = ("Pulsa Preparar mejora para confirmar el borrador." if d.get("draft") == turn else
                  "Solo lectura. El adaptador no admite editar este archivo." if not report["editable"] else
                  "Hay un mensaje posterior. Pide otra revisión para preparar el cambio.")
        room.event("Propuesta local", f"{report['path']} · línea {report['line']} · {job['sha'][:10]}\n{detail}",
                   inspection=True, revision=job["sha"])


def discard(room):
    d, job = room.d, room.d["job"]
    check(job and job["state"] in ("ready", "error"), "No hay una propuesta descartable")
    if job["phase"]:
        check(not job.get("candidate"), "Hay una rama preparada. Recupera la entrega antes de continuar.")
        room.finish("Propuesta retirada o error técnico. Consultar " + job["run"], action="fail")
    d.update(job=None, queue=[])
    room.save()


def launch(job, output):
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"SYSTEMROOT", "WINDIR", "PATH", "LANG", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA"}}
    key = connection(job["provider"], job["alias"])
    if job["provider"] != "ollama" and key in os.environ:
        env[key] = os.environ[key]
    with output.open("wb") as out:
        p = subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).with_name("providers.py"))],
                             env=env, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        # The path and room bindings are local. The connector receives just the prepared prompt.
        payload = {k: v for k, v in job.items() if k != "consult"}
        if job.get("consult"):
            payload["system"] = json.loads(job["prompt"])["format"]
        p.stdin.write(json.dumps(payload).encode())
        p.stdin.close()
    except OSError:
        p.kill()
        p.wait()
        raise
    return p


class Supervisor:
    def __init__(self):
        self.processes = {}

    def send(self, room, text, reply=None):
        message = room.human(text, reply)
        self.route(room, message, text, reply)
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

    def route(self, room, message, text, reply, retry_mid=None):
        d = room.d
        if d["blocked"]:
            return delivery_error(room, "Mensaje guardado. El grupo está detenido. Reanuda antes de enviarlo.")
        if not d["members"]:
            return delivery_error(room, "No hay participantes. Pulsa Añadir agente y después Reintentar.")
        if d["pending"] or (d["job"] and (d["job"]["phase"] or d["job"]["state"] != "calling")):
            return delivery_error(room, "Intervención guardada. Resuelve el turno pendiente antes de continuar.")
        names = {room.store.members[k]["name"].casefold(): k for k in d["members"]}
        mentions = re.findall(r"(?<![\w@])@([\w-]+)", text)
        if any(n.casefold() not in names for n in mentions):
            return delivery_error(room, "Mención desconocida. Elige un participante de la lista. No se envió el mensaje.")
        turn = None
        if retry_mid:
            check(retry_mid in d["members"], "El destinatario ya no está en el grupo")
            selected = [retry_mid]
            row = room.db.execute("select body from events where room=? and json_extract(body,'$.failed_for')=? "
                                  "order by id desc limit 1", (room.id, message)).fetchone()
            if row:
                turn = json.loads(row[0]).get("consult")
        elif not reply and not mentions and not d["work"] and consult.requested(text):
            d["draft"] = None
            try:
                turn = consult.team(room, message)
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                return delivery_error(room, str(exc) if isinstance(exc, ValueError) else "Revisa el estado local.")
        else:
            selected = list(dict.fromkeys(names[n.casefold()] for n in mentions)) or [recipient(room, reply)]
        entries = [consult.entry(turn)] if turn else [dict(mid=mid, message=message) for mid in selected]
        d["queue"] = d["queue"] + entries if d["job"] else entries
        room.save()
        if not d["job"]:
            self.next(room)

    def next(self, room):
        while room.d["queue"] and not room.d["job"] and not room.d["blocked"]:
            entry = room.d["queue"].pop(0)
            # An older session may still have a list of member IDs.
            if isinstance(entry, str):
                mid, message = entry, room.last_human()
            else:
                mid, message = entry["mid"], entry["message"]
            try:
                turn = entry.get("consult") if isinstance(entry, dict) else None
                self.begin(room, mid, reply=message, consultation=turn)
            except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as e:
                drop_round(room, message)
                job = room.d["job"]
                if job and not job["phase"] and job["state"] == "error":
                    room.d["job"] = None
                detail = str(e) if isinstance(e, ValueError) else "Revisa el proyecto y la instalación de Python."
                delivery_error(room, f"No se pudo contactar con {room.store.members[mid]['name']}. {detail}",
                               failed_for=message, failed_mid=mid, consult=turn)

    def begin(self, room, mid=None, operational=False, reply=None, consultation=None):
        job = proposal(room, mid, operational, reply, consultation)
        file = spool(room, job["run"], "request")
        try:
            if job["provider"] == "bridge":
                file.write_text(json.dumps({k: job[k] for k in ("run", "model", "prompt", "max_tokens")},
                                           ensure_ascii=False), encoding="utf8")
            else:
                proc = launch(job, spool(room, job["run"], "response"))
                self.processes[room.id] = proc
                job["pid"] = proc.pid
                room.save()
        except OSError:
            job["state"] = "error"
            room.save()
            raise
        return job["run"]

    def tick(self, room):
        d, job = room.d, room.d["job"]
        if not job or job["state"] != "calling":
            return False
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
        try:
            check(out.stat().st_size < 300000, "Respuesta excesiva")
            result = json.loads(out.read_text(encoding="utf8").splitlines()[-1])
            if job["provider"] == "bridge":
                check(result["run"] == job["run"] and result.get("request"), "Recibo de ejecución incorrecto")
            receive(room, result)
        except Exception as e:
            job["state"] = "error"
            d["job"] = job if job["phase"] else None
            drop_round(room, job["reply"])
            agent = room.store.members[job["mid"]]["name"]
            detail = str(e)[:240] if type(e) is ValueError else "Revisa formato, modelo y conexión."
            delivery_error(room, f"{agent} no pudo responder mediante {job['provider']}. " + detail,
                           run=job["run"], provider=job["provider"],
                           failed_for=job["reply"] if not job["phase"] else None, failed_mid=job["mid"],
                           consult=job.get("consult"))
        finally:
            out.unlink(missing_ok=True)
            spool(room, job["run"], "request").unlink(missing_ok=True)
        self.next(room)
        return True

    def stop(self, room):
        d, job, w = room.d, room.d["job"], room.d["work"]
        d.update(blocked=True, queue=[])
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
                    child = launch(dict(provider="lobehub", alias=job["alias"], cancel=True, request=rid), receipt)
                    try:
                        child.wait(8)
                        remote_unknown = not json.loads(receipt.read_bytes()).get("confirmed")
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                except (OSError, KeyError, ValueError, IndexError):
                    pass
            spool(room, job["run"], "request").unlink(missing_ok=True)
            job["state"] = "unknown" if remote_unknown else "stopped"
        room.save()
        if w and not d["pending"]:
            s = room.status()
            if s["task"] and s["task"]["id"] == w["id"] and not s["paused"]:
                check(not s["running"] or (w["turn"] and s["running"][0]["run"] == w["turn"]["run"]),
                      "Otro ejecutor conserva el turno")
                room.operation("pause", reason="Detención solicitada desde el chat")
        room.event("Sistema", "Proceso local detenido. Falta confirmar la parada externa." if remote_unknown
                   else "Detenido · trabajo conservado")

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
            for ext in ("request", "response", "cancel"):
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
