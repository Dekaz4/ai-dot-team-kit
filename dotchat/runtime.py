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


def spool(room, run, kind):
    return room.store.home / (run + "." + kind)


def proposal(room, mid=None, operational=False, reply=None):
    d, w = room.d, room.d["work"]
    check(not d["job"] and not d["blocked"] and not d["pending"], "Resuelve el turno pendiente o la pausa")
    limits = d["limits"]
    check(d["count"] < limits["calls"] and d["reserved"] + limits["output"] <= limits["total"],
          "Se agotó el presupuesto de esta conversación")
    check(not d["began"] or time.time() < d["began"] + limits["seconds"], "Tiempo agotado")
    s = room.status()
    check(not s["paused"], "Proyecto en pausa")
    t, phase, instruction = s["task"], None, "Contesta brevemente como tú mismo. No ejecutes herramientas."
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
    context = [dict(id=x["id"], author=x["author"], text=x["text"][:1400]) for x in history
               if x["author"] not in ("Kit", "Git", "Pruebas")]
    prompt = dict(agent=m["name"], instructions=m["instructions"], profile=m["profile"], reply=reply,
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
    room.event(m["name"], text, key="msg-" + job["run"], run=job["run"], member=m["id"],
               provider=job["provider"], model=job["model"], alias=job["alias"], version=job["version"],
               reply=job["reply"], request=rid, tokens=tokens, revision=job["sha"],
               task=room.d["work"]["id"] if room.d["work"] else None)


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
        p.stdin.write(json.dumps(job).encode())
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
        room.human(text, reply)
        d = room.d
        if d["blocked"]:
            return
        names = {room.store.members[k]["name"].casefold(): k for k in d["members"]}
        selected = list(dict.fromkeys(names[n.casefold()] for n in re.findall(r"@([\w-]+)", text)
                                      if n.casefold() in names))
        if selected:
            d["queue"] = selected
            room.save()
            if not d["job"]:
                self.next(room)

    def next(self, room):
        if room.d["queue"] and not room.d["job"] and not room.d["blocked"]:
            mid = room.d["queue"].pop(0)
            self.begin(room, mid)

    def begin(self, room, mid=None, operational=False):
        job = proposal(room, mid, operational)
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
            d.update(job=job, queue=[])
            room.event("Sistema", "Respuesta no aplicable. " + (str(e)[:180] if type(e) is ValueError else "Revisa formato, modelo y conexión."))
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
