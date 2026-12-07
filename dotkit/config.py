"""El equipo de proyecto permanece estable hasta una revisión explícita entre tareas."""
import hashlib
import json
import re
from copy import deepcopy

from .selection import select_team

PHASES = ("define", "execute", "verify", "close")
DEFAULTS = dict(max_active=1, concurrency=1, max_attempts=3, max_cycles=3,
                max_runs=24, lease_minutes=45)
KEYS = {"project", "objective", "evidence", "constraints", "tools", "risk", "complexity",
        "needs", "task_needs", "budget", "prefer", "require", "exclude", "verify_needs", "catalog", "work"}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def string(s, field):
    check(isinstance(s, str) and s.strip() and s.strip() == s and len(s) <= 4000
          and not any(ord(c) < 32 for c in s), "Valor inválido en " + field)
    return s


def ident(s, field):
    check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@+-]{0,119}", string(s, field)),
          "Identificador inválido en " + field)
    return s


def strings(seq, field, empty=False):
    check(type(seq) is list and (empty or seq), "Falta la lista " + field)
    for item in seq:
        string(item, field)
    check(len(seq) == len(set(seq)), "Duplicados en " + field)
    return seq


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def make_config(brief, snapshot):
    check(type(brief) is dict and set(brief) <= KEYS | {"limits", "target", "commit"},
          "Campos de proyecto desconocidos")
    check(brief.get("commit") == snapshot["commit"], "Inspecciona la versión actual de la rama de destino")
    base = {k: deepcopy(v) for k, v in brief.items() if k in KEYS}
    for k in ("project", "objective"):
        string(base.get(k), k)
    for k in ("evidence", "constraints", "tools", "needs", "task_needs"):
        strings(base.get(k), k, k in ("constraints", "tools"))
    for k in ("risk", "complexity"):
        check(base.get(k) in ("low", "medium", "high"), "Falta valorar " + k)
    check(type(base.get("budget")) is int and base["budget"] > 0, "Presupuesto inválido")
    limits = DEFAULTS | brief.get("limits", {})
    check(limits.keys() == DEFAULTS.keys() and all(type(v) is int and 1 <= v <= 10080 for v in limits.values()),
          "Límites inválidos")
    check(limits["max_active"] == limits["concurrency"] == 1, "Piloto de una mejora y un turno simultáneo")
    sel = select_team(deepcopy(base))
    work = base.get("work", {})
    check(type(work) is dict and set(work) <= set(base["needs"]), "Trabajo fuera del alcance")
    for skill, item in work.items():
        check(set(item) == {"reason", "deliverable"}, "Especifica el motivo y la entrega para " + skill)
        string(item["reason"], skill)
        string(item["deliverable"], skill)
    for profile in sel["profiles"].values():
        details = [work[k] for k in profile["skills"] if k in work]
        if details and "execute" in profile["phases"]:
            profile["reason"] = " ".join(x["reason"] for x in details)
            profile["deliverable"] = " ".join(x["deliverable"] for x in details)
    check(limits["max_runs"] >= len(sel["plan"]["execute"]) + 3, "El presupuesto de turnos no cubre el ciclo")
    config = dict(brief=base, target=brief["target"], inspected=brief["commit"],
                  limits=limits, profiles=sel["profiles"], cost=sel["cost"], warnings=sel.get("warnings", []))
    validate_config(config)
    return config, sel["plan"]


def validate_config(c):
    check(c["profiles"] and type(c["profiles"]) is dict, "Equipo vacío")
    check(c["limits"].keys() == DEFAULTS.keys() and c["limits"]["max_active"] == c["limits"]["concurrency"] == 1
          and all(type(x) is int and 0 < x <= 10080 for x in c["limits"].values()), "Límites inválidos")
    for key, profile in c["profiles"].items():
        ident(key, "perfil")
        for k in ("name", "reason", "responsibility", "deliverable", "activate"):
            string(profile.get(k), k)
        phases = strings(profile["phases"], "phases")
        check(set(phases) <= set(PHASES), "Fase no válida")
        check(type(profile["cost"]) is int and profile["cost"] > 0, "Coste inválido")
        check(set(strings(profile["tools"], "tools", True)) <= set(c["brief"]["tools"]), "Faltan herramientas")
        strings(profile["skills"], "skills", True)
    check(sum(p["cost"] for p in c["profiles"].values()) == c["cost"] <= c["brief"]["budget"],
          "Consumo fuera de presupuesto")


def plan_for(c, needs):
    strings(needs, "needs")
    check(set(needs) <= set(c["brief"]["needs"]), "Nueva competencia fuera del alcance. Revisa el equipo entre tareas.")
    brief = deepcopy(c["brief"])
    brief["task_needs"] = needs
    plan = select_team(brief, profiles=deepcopy(c["profiles"]))["plan"]
    validate_plan(c, plan, needs)
    check(len(plan["execute"]) + 3 <= c["limits"]["max_runs"], "Turnos insuficientes para la tarea")
    return plan


def validate_plan(c, plan, needs):
    check(set(plan) == set(PHASES), "Plan incompleto")
    writers = strings(plan["execute"], "execute")
    check(plan["verify"] not in writers, "La verificación necesita un perfil independiente")
    for phase in PHASES:
        for name in writers if phase == "execute" else [plan[phase]]:
            check(name in c["profiles"] and phase in c["profiles"][name]["phases"],
                  f"El perfil {name} no puede actuar en {phase}")
    covered = set()
    for name in writers:
        skills = set(c["profiles"][name]["skills"])
        check(skills.intersection(needs), "Especialista sin entrega en esta tarea")
        covered.update(skills)
    check(set(needs) <= covered, "Faltan competencias para ejecutar la tarea")
