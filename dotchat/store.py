"""Private single-user session. One foreground process per store, durable events."""
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from uuid import uuid4

from dotkit.cli import dispatch
from dotkit.store import Store
from .gitops import canonical, git, source, candidate, publish, check_code
from .providers import connection
from .private import pack, unpack


def uid():
    return uuid4().hex


def check(ok, error):
    if not ok:
        raise ValueError(error)


def safe(value):
    check(isinstance(value, str) and value.strip() and len(value) <= 24000, "Texto vacío o demasiado largo")
    check(not re.search(r"(?i)(?:sk-[a-z0-9_-]{12,}|-----BEGIN .*PRIVATE KEY|Bearer\s+\S{12,})", value),
          "Posible credencial. Omite los secretos.")
    for name, val in os.environ.items():
        if name.endswith("_API_KEY") and len(val) >= 8:
            check(val not in value, "Se ha detectado una credencial")
    return value


class StoreDB:
    def __init__(self, home):
        self.home = Path(home).expanduser().resolve()
        self.home.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.lock = (self.home / "session.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.lock.seek(0)
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise ValueError("Ya hay una sesión abierta en este directorio") from None
        self.db = sqlite3.connect(self.home / "chat.sqlite")
        check(self.db.execute("pragma user_version").fetchone()[0] in (0, 1), "Versión de datos incompatible")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS rooms(id TEXT PRIMARY KEY, repo TEXT UNIQUE, data TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, room TEXT, body TEXT, key TEXT UNIQUE);
        CREATE INDEX IF NOT EXISTS by_room ON events(room,id);
        CREATE TABLE IF NOT EXISTS roster(id TEXT PRIMARY KEY, data TEXT);
        PRAGMA user_version=1;
        """)
        self.rooms = {k: Room(self, unpack(d)) for k, d in self.db.execute("select id,data from rooms")}
        self.members = {k: json.loads(d) for k, d in self.db.execute("select id,data from roster")}
        for room in self.rooms.values():
            if room.d["job"] and room.d["job"]["state"] == "calling":
                job = room.d["job"]
                if job["provider"] == "bridge" and (self.home / (job["run"] + ".response")).is_file():
                    # A completed external call can be collected once without dispatching it again.
                    continue
                room.d["blocked"] = True
                room.d["job"]["state"] = "unknown"
                room.event("Sistema", "Llamada interrumpida. Comprueba su terminación antes de recuperar.")

    def register(self, path):
        root, common = canonical(path)
        check(all(item.d["common"] != common for item in self.rooms.values()), "Proyecto ya registrado")
        check(not self.home.is_relative_to(Path(root)), "Guarda los datos fuera del repositorio")
        state = dispatch(root, "validate")
        d = dict(id=uid(), root=root, common=common, name=state["project"], remote=None, members=[],
                 work=None, job=None, pending=None, blocked=False, count=0, tokens=0, reserved=0,
                 limits=dict(calls=12, seconds=600, output=1500, total=18000), began=None,
                 tools=0, queue=[], stamp=0)
        room = Room(self, d)
        room.event("Sistema", "Grupo vinculado a " + state["project"] + " · estado Git local validado")
        if state["last_closure"]:
            room.event("Kit", "Último cambio integrado en " + state["target"] + " · "
                       + state["last_closure"]["integrated"], revision=state["last_closure"]["integrated"])
        self.rooms[d["id"]] = room
        return room

    def member(self, name, profile, provider, alias, model, instructions):
        connection(provider, alias)
        check(re.fullmatch(r"[\w-]{1,32}", name) and len(model) <= 160 and len(instructions) <= 2000
              and len(profile) <= 75, "Nombre, modelo o instrucciones no válidos")
        for field in (name, profile, model, instructions):
            safe(field)
        data = dict(id=uid(), name=name, profile=profile, provider=provider, alias=alias,
                    model=model, instructions=instructions, version=1)
        with self.db:
            self.db.execute("insert into roster values(?,?)", (data["id"], json.dumps(data)))
        self.members[data["id"]] = data
        return data["id"]

    def close(self):
        self.db.close()
        self.lock.close()


class Room:
    def __init__(self, db, data):
        self.store, self.d = db, data
        self.db, self.id, self.root = db.db, data["id"], data["root"]

    def _save(self):
        self.d["stamp"] = int(time.time())
        self.db.execute("insert into rooms values(?,?,?) on conflict(id) do update set data=excluded.data",
                        (self.id, self.d["common"], pack(self.d)))

    def save(self):
        with self.db:
            self._save()

    def event(self, author, text, *, key=None, **meta):
        body = dict(author=author, text=safe(text), at=int(time.time()), **meta)
        with self.db:
            cur = self.db.execute("insert or ignore into events(room,body,key) values(?,?,?)",
                                  (self.id, json.dumps(body), key))
            self._save()
        return cur.lastrowid

    def events(self, limit=150):
        rows = self.db.execute("select id,body from events where room=? order by id desc limit ?",
                               (self.id, limit)).fetchall()
        return [dict(id=i, **json.loads(body)) for i, body in reversed(rows)]

    def attach(self, mid):
        name = self.store.members[mid]["name"].casefold()
        check(all(self.store.members[m]["name"].casefold() != name for m in self.d["members"]),
              "Nombre repetido en el grupo")
        self.d["members"].append(mid)
        self.event("Sistema", "Se une @" + self.store.members[mid]["name"] + " · solo conversación")

    def status(self):
        check(canonical(self.root) == (self.root, self.d["common"]), "La ruta registrada ha cambiado")
        return dispatch(self.root, "status", remote=self.d["remote"])

    def state(self):
        s = self.status()
        oid, data = Store(self.root).load()
        check(oid == s["state_commit"], "Estado modificado. Vuelve a consultar.")
        return s, data

    def human(self, text, reply=None):
        if reply:
            check(self.db.execute("select 1 from events where id=? and room=?", (reply, self.id)).fetchone(),
                  "Mensaje fuera del grupo")
        return self.event("Tú", text, reply=reply, human=True)

    def limits(self, calls, seconds, output, total):
        check(not self.d["work"] and not self.d["job"], "Ajusta los límites entre tareas")
        check(1 <= calls <= 60 and 10 <= seconds <= 7200 and 64 <= output <= 4096
              and output <= total <= 100000, "Límites fuera del intervalo")
        self.d["limits"] = dict(calls=calls, seconds=seconds, output=output, total=total)
        self.save()

    def new_discussion(self):
        check(not self.d["work"] and not self.d["job"] and not self.d["blocked"]
              and not self.status()["task"], "Hay una tarea o una ejecución en curso")
        self.d.update(count=0, tokens=0, reserved=0, began=None, tools=0, queue=[], draft=None)
        self.event("Sistema", "Nuevo debate iniciado por el usuario. Se conserva el historial.")

    def operation(self, command, **data):
        check(not self.d["pending"], "Reconcilia la operación anterior")
        check(command in ("start", "step", "pause", "resume", "reconcile"), "Operación no permitida")
        if command == "step" and data["action"] == "claim":
            check(self.d["tools"] < 64, "Límite de operaciones del adaptador")
        self.d["pending"] = [command, dict(op=uid(), **data)]
        self.save()
        return self.replay()

    def replay(self):
        command, payload = self.d["pending"]
        self.status()
        try:
            result = dispatch(self.root, command, payload, remote=self.d["remote"])
        except ValueError:
            self.d["pending"] = None
            self.save()
            raise
        d, w = self.d, self.d["work"]
        run = payload.get("run")
        self.d["tools"] += 1
        label = command + " · " + payload.get("action", "") + " " + (run or "")
        if command == "start":
            w["started"] = True
            label = "Mejora " + w["id"] + " · " + w["path"]
        if command == "step":
            if payload["action"] == "claim":
                check(result["running"] and result["running"][0]["run"] == run,
                      "Turno ya no vigente. Consulta el estado.")
                w["turn"] = payload
                label = "Turno de " + payload["profile"] + " · " + payload["phase"] + " · " + run
            else:
                turn = w["turn"]
                label = turn["phase"] + " · " + payload.get("decision", payload["action"]) + " · " + run
                if "sha" in payload:
                    label += "\n" + payload["sha"]
                if turn["phase"] == "close" and payload["action"] == "finish":
                    label = "Integrado en " + result["target"] + " · " + result["last_closure"]["integrated"]
                    d["work"] = None
                w["turn"] = None
                d["job"] = None
        if command == "pause" and w:
            w["turn"] = None
        if command == "resume":
            d["blocked"] = False
            d.update(job=None, queue=[])
        d["pending"] = None
        self.event("Kit", label.strip(), key=payload["op"], tool=command, run=run,
                   revision=result["state_commit"], exit_code=0)
        return result

    def start(self, title, criteria, needs, path, bindings, draft=None):
        d = self.d
        check(not d["work"] and not d["job"] and not d["blocked"], "Hay trabajo pendiente")
        s, state = self.state()
        check(not s["task"] and not s["paused"], "Existe otra tarea o una pausa")
        from dotkit.config import plan_for
        plan = plan_for(state["config"], needs)
        roles = set(plan["execute"] + [plan["verify"]])
        check(roles == set(bindings) and len(set(bindings.values())) == len(roles),
              "Asigna un miembro diferente a cada perfil requerido")
        for role, mid in bindings.items():
            check(mid in d["members"] and self.store.members[mid]["profile"] == role,
                  "Se necesita el perfil " + role)
        base = git(self.root, "rev-parse", "refs/heads/" + s["target"])
        if draft:
            check(d.get("draft") == draft and draft["state"] == s["state_commit"]
                  and draft["sha"] == base and self.last_human() == draft["message"],
                  "La propuesta ha caducado. Pide una nueva revisión.")
        safe(source(self.root, base, path))
        tid = "CHAT-" + uid()[:10]
        task = dict(id=tid, title=safe(title), criteria=[safe(x) for x in criteria], needs=needs)
        d.update(work=dict(id=tid, path=path, bindings=bindings, turn=None, started=False,
                           ref="refs/heads/chat/" + tid, base=base),
                 count=0, tokens=0, reserved=0, began=None, tools=0, queue=[], draft=None)
        try:
            result = self.operation("start", task=task)
        except ValueError:
            if not d["pending"]:
                d["work"] = None
                self.save()
            raise
        check(result["task"]["base"] == base, "El destino cambió durante el alta. Pausa y revisa.")
        self.event("Tú", title + "\n" + "\n".join(criteria), human=True)
        return result

    def current(self):
        d, w = self.d, self.d["work"]
        s, state = self.state()
        t = s["task"]
        check(w and t and t["id"] == w["id"] and t["base"] == w["base"], "La tarea no pertenece a este chat")
        check(not d["blocked"] and not s["paused"] and not s["expired"], "Trabajo detenido o caducado")
        check(sum(r["decision"] == "reject" for r in state["active"]["reviews"]) < 2,
              "Dos rechazos. Se requiere intervención.")
        if w["turn"]:
            check(s["running"] and s["running"][0]["run"] == w["turn"]["run"], "Turno perdido")
        else:
            check(not s["running"], "Hay otro ejecutor")
        return t

    def claim(self):
        w = self.d["work"]
        t = self.current()
        check(not w["turn"], "Turno ya reclamado")
        actor = ("member-" + w["bindings"][t["owner"]] if t["phase"] in ("execute", "verify")
                 else "desktop-coordinator")
        self.operation("step", action="claim", actor=actor, run=uid(), task=t["id"],
                       profile=t["owner"], phase=t["phase"], secret=secrets.token_hex(32))
        return t

    def finish(self, evidence, action="finish", **fields):
        w = self.d["work"]
        turn = w["turn"]
        self.current()
        return self.operation("step", action=action, task=w["id"], run=turn["run"],
                              token=turn["secret"], evidence=evidence, **fields)

    def coordinate(self):
        check(not self.d["job"], "Finaliza la intervención antes de continuar")
        t = self.current()
        check(t["phase"] in ("define", "close"), "Es el turno de un agente")
        if t["phase"] == "close":
            from dotkit.proof import Proof
            Proof(self.root, None, self.status()["target"]).integrated(t["head"])
        if not self.d["work"]["turn"]:
            self.claim()
        return self.finish("Alcance y criterios confirmados desde el grupo." if t["phase"] == "define"
                           else "Integración verificada por Git desde el grupo.")

    def apply(self):
        d, w, job = self.d, self.d["work"], self.d["job"]
        check(job and job["state"] == "ready" and job["phase"], "Falta una propuesta operativa")
        t = self.current()
        check(w["turn"]["run"] == job["run"] and t["head"] == job["sha"], "La versión ha cambiado")
        check(job["human"] == self.last_human(), "Hay una intervención nueva. Descarta y repite el turno.")
        check(time.time() <= d["began"] + d["limits"]["seconds"], "Tiempo agotado. No se acepta la entrega.")
        data = job["answer"]
        if job["phase"] == "execute":
            def save(sha, result, diff):
                job["candidate"] = [sha, result, safe(diff)]
                self.save()
            if "candidate" in job:
                sha, result, diff = job["candidate"]
                self.current()
                publish(self.root, w["ref"], t["head"], sha, t["base"])
            else:
                sha, result, diff = candidate(self.root, t, w["path"], safe(data["content"]),
                                              w["ref"], self.current, save)
            self.event("Git", w["ref"][11:] + " · " + sha + "\n" + result + "\n" + diff,
                       key="diff-" + job["run"], tool="commit-tree / diff", run=job["run"],
                       revision=sha, exit_code=0)
            return self.finish("Diff y validación local en evento " + job["run"], sha=sha)
        check(data["sha"] == t["head"] and data["decision"] in ("approve", "reject"),
              "El dictamen no tiene el SHA exacto y una decisión válida")
        result = check_code(w["path"], source(self.root, t["head"], w["path"]))
        self.event("Pruebas", result, key="check-" + job["run"], tool="check_code",
                   run=job["run"], revision=t["head"], exit_code=0)
        status = self.finish("Dictamen y pruebas en evento " + job["run"], sha=t["head"], decision=data["decision"])
        if data["decision"] == "reject":
            self.rejection_guard()
        return status

    def rejection_guard(self):
        w = self.d["work"]
        if w:
            s, state = self.state()
            t = state["active"]
            if t and t["id"] == w["id"] and sum(r["decision"] == "reject" for r in t["reviews"]) >= 2:
                self.d["blocked"] = True
                self.save()
                if not s["paused"]:
                    self.operation("pause", reason="Dos rechazos independientes. Límite del chat.")
                return True
        return False

    def last_human(self):
        return self.db.execute("select max(id) from events where room=? and json_extract(body,'$.human')=1",
                               (self.id,)).fetchone()[0]
