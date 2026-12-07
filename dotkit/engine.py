"""Transiciones puras salvo las comprobaciones Git en el adaptador Proof."""
import secrets
from copy import deepcopy

from .config import (PHASES, check, digest, ident, plan_for, string, strings,
                     validate_config, validate_plan)
from .proof import SHA


def check_delivery_tree(t, tree, withdrawn=()):
    """Run the same content checks before branch publication and at final receipt."""
    check(not any(rev["tree"] == tree and rev["decision"] == "reject"
                  for task in (t, *withdrawn) for rev in task["reviews"]),
          "El contenido rechazado debe cambiar")
    check(not any(rev["tree"] == tree for rev in t.get("changes", [])),
          "La entrega debe incorporar los ajustes pedidos")


def create(config, remote):
    return dict(kind="ai-dot-team-kit", schema=1, remote=remote, config=config,
                active=None, history=[], paused=None, ledger={}, decisions=[])


def task_profiles(plan):
    return list(dict.fromkeys([plan["define"], *plan["execute"], plan["verify"], plan["close"]]))


def owner(t):
    value = t["writers"] if t["phase"] == "execute" else t["plan"][t["phase"]]
    return value[t["index"]] if t["phase"] == "execute" else value


def freeze(c, t):
    return digest([c, t["id"], t["title"], t["criteria"], t["needs"], t["base"], t["plan"]])


def assignment(t):
    """A different task identifier does not reset a blocked assignment."""
    def normal(v):
        return " ".join(v.casefold().split())
    return digest([normal(t["title"]), sorted(normal(x) for x in t["criteria"])])


def start(s, task, proof):
    check(not s["active"] and not s["paused"], "Ya hay una mejora en marcha o el proyecto está en pausa")
    check(set(task) == {"id", "title", "criteria", "needs"}, "Se requieren id, title, criteria y needs")
    tid = ident(task["id"], "task")
    check(all(item["id"] != tid for item in s["history"]), "Este identificador ya se cerró")
    string(task["title"], "title")
    strings(task["criteria"], "criteria")
    check(all(old["id"] != tid and assignment(old) != assignment(task) for old in s.get("withdrawn", [])),
          "El encargo retirado conserva sus límites. Define un alcance diferente.")
    c = s["config"]
    plan = plan_for(c, task["needs"])
    base = proof.target()
    t = dict(**deepcopy(task), plan=plan, writers=plan["execute"][:], phase="define", index=0, base=base, head=base,
             cycle=1, attempts=0, runs=[], deliveries=[], revalidations=[], reviews=[], reviewer=None,
             definition=None, claim=None, approval=None)
    t["frozen"] = freeze(c, t)
    t["owner"] = owner(t)
    s["active"] = t


def pause(s, reason, kind="manual"):
    t = s["active"]
    if t and t["claim"]:
        t["runs"][-1]["outcome"] = "interrupted"
        t["claim"] = None
    s["paused"] = dict(reason=string(reason, "reason"), kind=kind)


def check_budget(s):
    t, limits = s["active"], s["config"]["limits"]
    if not t or s["paused"]:
        return
    if len(t["runs"]) >= limits["max_runs"]:
        pause(s, "Límite de ejecuciones alcanzado", "budget")
    elif t["attempts"] >= limits["max_attempts"]:
        pause(s, "Límite de intentos del turno alcanzado", "attempts")


def claim(s, r, now):
    t = s["active"]
    check(not t["claim"], "El turno ya está reclamado. Comprueba su vencimiento con reconcile.")
    check(t["owner"] == r["profile"] and t["phase"] == r["phase"], "Fase o perfil fuera de turno")
    actor, run = ident(r["actor"], "actor").lower(), ident(r["run"], "run")
    check(not any(x["run"] == run for x in t["runs"]), "Esta ejecución ya participó")
    check(not any(x["actor"] == actor and ("advice" in x) != ("advice" in r) for x in t["runs"]),
          "El asesor de solo lectura no puede asumir un turno operativo en la misma tarea")
    phase = t["phase"]
    advice = {}
    if "advice" in r:
        request_id = ident(r["advice"], "advice")
        check(phase in ("execute", "verify") and r.get("sha") == t["head"],
              "La consulta exige una tarea en ejecución o revisión y su versión exacta")
        check(not any(x.get("advice") == request_id for x in t["runs"]), "La consulta ya se ha tramitado")
        # Reserve one execution per outstanding writer plus verification and closure.
        pending = len(t["writers"]) - t["index"] if phase == "execute" else 0
        check(len(t["runs"]) + pending + 3 <= s["config"]["limits"]["max_runs"],
              "No quedan turnos para consultar sin comprometer la entrega")
        advice = dict(advice=request_id, topic=string(r["topic"], "topic"))
    elif phase == "verify":
        check(not any(x["actor"] == actor and x["phase"] == "execute" for x in t["runs"]),
              "La ejecución y la revisión deben ser independientes")
        check(t["reviewer"] in (None, actor), "El revisor designado no puede cambiar")
        t["reviewer"] = actor
    elif phase == "execute":
        check(t["reviewer"] != actor, "El revisor no puede implementar")
    if not advice:
        t["attempts"] += 1
    details = dict(**advice, actor=actor, run=run, phase=phase, profile=t["owner"], head=t["head"],
                   cycle=t["cycle"], started=now, expires=now + 60 * s["config"]["limits"]["lease_minutes"])
    t["runs"].append(dict(**details, outcome="running"))
    secret = r["secret"]
    check(isinstance(secret, str) and len(secret) == 64 and all(c in "0123456789abcdef" for c in secret),
          "Usa un secreto aleatorio de 32 bytes en hexadecimal")
    t["claim"] = dict(**details, token_hash=digest([secret, t["id"], run]))


def advance(t, phase, index=0):
    t.update(phase=phase, index=index, attempts=0)
    t["owner"] = owner(t)


def another_cycle(s, reason):
    t = s["active"]
    t["approval"] = None
    if t["cycle"] >= s["config"]["limits"]["max_cycles"]:
        pause(s, reason + ". Se agotaron los ciclos", "cycles")
        return False
    t["cycle"] += 1
    return True


def finish(s, r, now, proof):
    t = s["active"]
    turn = t["claim"]
    check(turn and turn["run"] == r.get("run") and
          secrets.compare_digest(turn["token_hash"], digest([r.get("token"), t["id"], turn["run"]])),
          "Reclamación ausente o caducada")
    check(now < turn["expires"], "Turno caducado. Ejecuta reconcile y comprueba que se ha detenido.")
    if "advice" in turn:
        check(set(r) <= {"op", "action", "task", "run", "token", "evidence"},
              "Una consulta es de solo lectura. No puede entregar, votar ni abrir otra consulta.")
    evidence = string(r["evidence"], "evidence")
    record = dict(profile=turn["profile"], actor=turn["actor"], run=turn["run"],
                  cycle=t["cycle"], evidence=evidence, at=now)
    t["claim"] = None
    t["runs"][-1].update(outcome=r["action"], ended=now, evidence=evidence)
    if r["action"] == "fail" or "advice" in turn:
        check_budget(s)
        return
    phase = t["phase"]
    if phase == "define":
        t["definition"] = record
        advance(t, "execute")
    elif phase == "execute":
        sha = r["sha"]
        tree = proof.delivery(t["head"], sha, t["base"])
        check_delivery_tree(t, tree, s.get("withdrawn", ()))
        t["deliveries"].append(dict(**record, sha=sha, tree=tree))
        t["head"] = sha
        if t["index"] + 1 < len(t["writers"]):
            advance(t, "execute", t["index"] + 1)
        else:
            advance(t, "verify")
    elif phase == "verify":
        check(r["sha"] == t["head"], "El dictamen no corresponde a la versión entregada")
        decision = r["decision"]
        check(decision in ("approve", "reject"), "Usa approve o reject")
        tree = proof.tree(t["head"])
        fixes = r.get("fixes", t["plan"]["execute"])
        if decision == "reject":
            strings(fixes, "fixes")
            check(set(fixes) <= set(t["plan"]["execute"]), "Corrección asignada fuera del equipo de la tarea")
        review = dict(**record, sha=t["head"], tree=tree, decision=decision,
                      fixes=fixes if decision == "reject" else [])
        t["reviews"].append(review)
        if decision == "approve":
            check_delivery_tree(t, tree, s.get("withdrawn", ()))
            t["approval"] = review
            advance(t, "close")
        elif another_cycle(s, "Rechazo de la revisión"):
            t["writers"] = fixes[:]
            advance(t, "execute")
    else:
        check(t["approval"] and t["approval"]["sha"] == t["head"], "Falta revisión de esta versión")
        check(proof.tree(t["head"]) == t["approval"]["tree"], "El árbol aprobado ha cambiado")
        integrated = proof.integrated(t["head"])
        t["closure"] = dict(**record, approved=t["head"], integrated=integrated, target=s["config"]["target"])
        t["config_hash"] = digest(s["config"])
        s["history"].append(t)
        s["active"] = None
    check_budget(s)


def request_changes(s, r, now, proof):
    t = s["active"]
    check(t and not s["paused"] and not t["claim"] and t["phase"] == "close" and t["approval"],
          "Solo se pueden pedir ajustes a una versión aprobada sin turno ni pausa")
    check(r.get("task") == t["id"] and r.get("sha") == t["head"] == t["approval"]["sha"],
          "Los ajustes corresponden a otra tarea o versión")
    check(proof.target() == t["base"] and proof.tree(t["head"]) == t["approval"]["tree"],
          "El destino o la versión aprobada han cambiado. Comprueba la integración.")
    limits = s["config"]["limits"]
    check(t["cycle"] < limits["max_cycles"] and
          len(t["runs"]) + len(t["writers"]) + 2 <= limits["max_runs"],
          "No queda un ciclo completo para ajustar, revisar y cerrar")
    change = dict(sha=t["head"], tree=t["approval"]["tree"], cycle=t["cycle"], at=now,
                  reason=string(r["reason"], "reason"))
    t.setdefault("changes", []).append(change)
    another_cycle(s, "Ajustes solicitados")
    advance(t, "execute")


def rejection_limit(t):
    return bool(t and sum(review["decision"] == "reject" for review in t["reviews"]) >= 2)


def can_withdraw(s):
    """Check state eligibility. The command also confirms stoppage and the Git destination."""
    t = s["active"]
    return bool(t and s["paused"] and not t["claim"]
                and not any(run["outcome"] == "running" for run in t["runs"]))


def withdraw(s, r, now, proof):
    """Archive a stopped assignment while preserving its limits, deliveries and decisions."""
    check(can_withdraw(s) and r.get("stopped") is True,
          "Confirma la parada de una tarea en pausa que se pueda archivar")
    t = s["active"]
    check(r.get("task") == t["id"] and r.get("sha") == t["head"] and proof.target() == t["base"],
          "Comprueba la versión de la tarea y la rama de destino antes de archivar")
    last_run = t["runs"][-1]["run"] if t["runs"] else None
    t.update(withdrawal=dict(at=now, reason=string(r["reason"], "reason"), run=last_run),
             config_hash=digest(s["config"]))
    s.setdefault("withdrawn", []).append(t)
    s.update(active=None, paused=None)


def transition(s, cmd, r, now, proof):
    """La persona que llama opera sobre una copia privada y solo publica si valida."""
    t = s["active"]
    if cmd == "pause":
        check(not s["paused"], "El proyecto ya está en pausa")
        pause(s, r["reason"])
    elif cmd == "resume":
        check(s["paused"], "El proyecto no está en pausa")
        check(not rejection_limit(t), "Dos rechazos. Archiva la mejora para liberar el proyecto.")
        check(s["paused"]["kind"] not in ("budget", "cycles"), "Límite duro. Se requiere intervención fuera del piloto.")
        check(r.get("stopped") is True, "Antes de reanudar confirma que la ejecución anterior se detuvo")
        string(r["reason"], "reason")
        if t and t["attempts"] >= s["config"]["limits"]["max_attempts"]:
            t["attempts"] = 0
        s["paused"] = None
        check_budget(s)
    elif cmd == "start":
        start(s, r["task"], proof)
    elif cmd == "changes":
        request_changes(s, r, now, proof)
    elif cmd == "withdraw":
        withdraw(s, r, now, proof)
    elif cmd == "reconcile":
        check(not s["paused"], "El proyecto está en pausa")
        if t and t["claim"] and now >= t["claim"]["expires"]:
            pause(s, "El turno venció. Comprueba que el ejecutor ha parado antes de reanudar.", "expired")
        elif t and t["phase"] == "close" and not t["claim"] and r.get("revalidate") is True:
            check(r.get("task") == t["id"], "Tarea incorrecta")
            new = proof.target()
            check(new != t["head"] and proof.tree(new) != proof.tree(t["head"]), "La versión ya está revisada")
            check(proof.tree(new) != proof.tree(t["base"]), "La integración revierte la mejora")
            check_delivery_tree(t, proof.tree(new), s.get("withdrawn", ()))
            proof.git("merge-base", "--is-ancestor", proof.commit(t["head"]), new)
            if another_cycle(s, "Nueva versión integrada"):
                t["revalidations"].append(dict(previous=t["head"], sha=new, cycle=t["cycle"], at=now))
                t["head"] = new
            advance(t, "verify")
    elif cmd == "step":
        check(t and not s["paused"], "No hay tarea operativa")
        check(t["id"] == r["task"], "El turno corresponde a otra tarea")
        if r["action"] == "claim":
            claim(s, r, now)
        elif r["action"] in ("finish", "fail"):
            finish(s, r, now, proof)
        else:
            raise ValueError("Acción desconocida")
    else:
        raise ValueError("Comando de transición desconocido")


def validate_versions(t):
    consults = set()
    advisors = {x["actor"] for x in t["runs"] if "advice" in x}
    check(not advisors.intersection(x["actor"] for x in t["runs"] if "advice" not in x),
          "Un asesor aparece en un turno operativo")
    for run in t["runs"]:
        if "advice" in run:
            aid = ident(run["advice"], "advice")
            string(run["topic"], "topic")
            check(aid not in consults and run["phase"] in ("execute", "verify")
                  and run["outcome"] in ("running", "fail", "finish", "interrupted")
                  and (run["outcome"] not in ("fail", "finish") or run.get("evidence")),
                  "Consulta duplicada o inválida")
            consults.add(aid)
    changes = set()
    for change in t.get("changes", []):
        string(change["reason"], "reason")
        check(change["cycle"] not in changes and 1 <= change["cycle"] < t["cycle"] and any(
            review["decision"] == "approve" and review["sha"] == change["sha"]
            and review["tree"] == change["tree"] and review["cycle"] == change["cycle"]
            for review in t["reviews"]), "Ajuste sin aprobación previa de la versión exacta")
        changes.add(change["cycle"])
    head = t["base"]
    revisions = sorted(t["deliveries"] + t["revalidations"], key=lambda x: x["cycle"])
    for entry in revisions:
        if "previous" in entry:
            check(entry["previous"] == head and any(
                x["decision"] == "approve" and x["sha"] == head and x["cycle"] == entry["cycle"] - 1
                for x in t["reviews"]), "Revalidación sin versión aprobada")
        else:
            check(any("advice" not in x and x["run"] == entry["run"] and x["phase"] == "execute" and x["head"] == head
                      and x["outcome"] == "finish" for x in t["runs"]), "Falta la ejecución de la entrega")
        head = entry["sha"]
    check(t["head"] == head, "La versión no coincide con la última entrega o revalidación")
    verified = [x for x in t["runs"] if "advice" not in x and x["phase"] == "verify" and x["outcome"] == "finish"]
    check(len(verified) == len(t["reviews"]), "Revisiones incompletas")
    for run, review in zip(verified, t["reviews"]):
        check(run["head"] == review["sha"] and run["run"] == review["run"]
              and run["actor"] == review["actor"] == t["reviewer"] and run["cycle"] == review["cycle"]
              and run["profile"] == review["profile"] == t["plan"]["verify"], "Dictamen sin ejecución independiente")


def validate(s):
    check(s["kind"] == "ai-dot-team-kit" and s["schema"] == 1, "Estado desconocido")
    c = s["config"]
    validate_config(c)
    check(type(s["ledger"]) is dict and type(s["decisions"]) is list, "Registro de operaciones inválido")
    check(s["paused"] is None or s["paused"]["kind"] in ["manual", "expired", "attempts", "budget", "cycles"],
          "Pausa desconocida")
    ids = set()
    for old in s.get("withdrawn", []):
        validate_versions(old)
        last_run = old["runs"][-1]["run"] if old["runs"] else None
        approval = old["approval"]
        check(old["id"] not in ids and old["claim"] is None and "closure" not in old
              and not any(run["outcome"] == "running" for run in old["runs"])
              and old["withdrawal"]["run"] == last_run
              and (approval is None or approval in old["reviews"] and approval["decision"] == "approve"
                   and approval["sha"] == old["head"] and approval["actor"] == old["reviewer"]),
              "Archivo sin parada ni evidencia verificable")
        string(old["withdrawal"]["reason"], "reason")
        ids.add(old["id"])
    for old in s["history"]:
        validate_versions(old)
        check(old["id"] not in ids and old["claim"] is None, "Historial incoherente")
        ids.add(old["id"])
        a = old["approval"]
        check(a and a == old["reviews"][-1] and a["decision"] == "approve" and
              a["sha"] == old["head"] == old["closure"]["approved"] and
              SHA.fullmatch(old["closure"]["integrated"]) and old["definition"] and old["deliveries"]
              and a["actor"] == old["reviewer"] and not any(
                  run["phase"] == "execute" and run["actor"] == a["actor"] for run in old["runs"]),
              "Faltan pruebas del cierre independiente")
    t = s["active"]
    if t is None:
        return
    validate_versions(t)
    check(t["id"] not in ids and t["frozen"] == freeze(c, t), "Configuración o alcance modificado durante la mejora")
    prior_fixes = [rev["fixes"] for rev in t["reviews"] if rev["decision"] == "reject" and rev["cycle"] < t["cycle"]]
    check(t["writers"] == (prior_fixes[-1] if prior_fixes else t["plan"]["execute"])
          and set(t["writers"]) <= set(t["plan"]["execute"]), "Correcciones no solicitadas por el revisor")
    check(t["phase"] in PHASES and type(t["index"]) is int and 0 <= t["index"] < len(t["writers"])
          and (t["index"] == 0 or t["phase"] == "execute"), "Fase o posición inválida")
    validate_plan(c, t["plan"], t["needs"])
    check(t["owner"] == owner(t) and t["phase"] in c["profiles"][t["owner"]]["phases"],
          "Responsable incorrecto para el turno")
    strings(t["criteria"], "criteria")
    limits = c["limits"]
    check(1 <= t["cycle"] <= limits["max_cycles"] and 0 <= t["attempts"] <= limits["max_attempts"]
          and len(t["runs"]) <= limits["max_runs"], "Límites excedidos")
    check(SHA.fullmatch(t["base"]) and SHA.fullmatch(t["head"]), "Versión inválida")
    check((t["phase"] == "define") == (t["definition"] is None), "Falta definición o se ha repetido")
    runs = {r["run"]: r for r in t["runs"]}
    check(len(runs) == len(t["runs"]), "Ejecución duplicada")
    running = [r for r in t["runs"] if r["outcome"] == "running"]
    claim_data = t["claim"]
    if claim_data:
        check(not s["paused"] and running == [t["runs"][-1]]
              and {k: v for k, v in claim_data.items() if k != "token_hash"}
                  == {k: v for k, v in running[0].items() if k != "outcome"}
              and len(claim_data["token_hash"]) == 64
              and claim_data["profile"] == t["owner"] and claim_data["head"] == t["head"]
              and claim_data["phase"] == t["phase"] and claim_data["cycle"] == t["cycle"],
              "Reclamación inválida o solapada")
    else:
        check(not running, "Ejecución sin turno")
        check(s["paused"] or (len(runs) < limits["max_runs"] and t["attempts"] < limits["max_attempts"]),
              "La tarea debe entrar en pausa")
    for r in t["runs"]:
        phase = r["phase"]
        check(phase in PHASES and r["profile"] in (
            t["plan"][phase] if phase == "execute" else [t["plan"][phase]]), "Ejecución fuera del plan")
        if "advice" in r:
            continue
        if phase == "execute":
            check(r["actor"] != t["reviewer"], "Revisión propia")
        if phase == "verify":
            check(r["actor"] == t["reviewer"], "Cambio de revisor")
    for rec, phase in ([(x, "execute") for x in t["deliveries"]] + [(x, "verify") for x in t["reviews"]]
                       + ([(t["definition"], "define")] if t["definition"] else [])):
        r = runs[rec["run"]]
        check(r["phase"] == phase and r["outcome"] == "finish"
              and all(r[k] == rec[k] for k in ("actor", "profile", "cycle", "evidence")), "Entrega sin autor válido")
        if phase == "verify":
            check(rec["sha"] == r["head"] and rec["actor"] == t["reviewer"], "Revisión de otra versión")
    if t["phase"] in ("verify", "close"):
        check(t["deliveries"] and t["head"] != t["base"], "Falta entrega")
    if t["approval"]:
        a = t["approval"]
        check(t["phase"] == "close" and a == t["reviews"][-1] and a["decision"] == "approve"
              and a["sha"] == t["head"] and a["cycle"] == t["cycle"], "Aprobación inválida")
    elif t["phase"] == "close":
        raise ValueError("Cierre sin aprobación")

