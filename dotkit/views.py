"""El estado es la única fuente. Las vistas se generan en la misma escritura."""
import json
import html
from .engine import task_profiles

NAMES = dict(define="Definición", execute="Ejecución", verify="Verificación", close="Cierre")
LEVEL = {"low": "bajo", "medium": "medio", "high": "alto"}


def clean(text):
    return html.escape(str(text)).replace("|", "&#124;").replace("[", "&#91;").replace("]", "&#93;")


def description(c, plan=None):
    result = []
    for k, p in c["profiles"].items():
        work = []
        if plan:
            if k == plan["define"]:
                work.append("Definir el alcance y confirmar los criterios de aceptación.")
            if k in plan["execute"]:
                work.append(p["deliverable"])
            if k == plan["verify"]:
                work.append("Revisar el cambio y registrar pruebas y dictamen sobre el SHA entregado.")
            if k == plan["close"]:
                work.append("Comprobar la integración de la versión aprobada y registrar el cierre.")
        result.append(dict(id=k, name=p["name"], why=p["reason"], task=work, deliverable=p["deliverable"]))
    return result


def status(s, now):
    c, t = s["config"], s["active"]
    claim = t["claim"] if t else None
    live = [{k: v for k, v in claim.items() if k != "token_hash"}] if claim and claim["expires"] > now else []
    task = None
    if t:
        task = {k: t[k] for k in ("id", "title", "criteria", "needs", "plan", "phase", "owner", "head",
                                    "base", "cycle", "attempts", "reviewer", "approval")}
        task.update(writers=t["writers"], runs_used=len(t["runs"]), last_review=t["reviews"][-1] if t["reviews"] else None,
                    last_run=t["runs"][-1] if t["runs"] else None)
        if t.get("changes"):
            task["last_change"] = t["changes"][-1]
    return dict(project=c["brief"]["project"], target=c["target"], paused=s["paused"],
                available=list(c["profiles"]), required=task_profiles(t["plan"] | {"execute": t["writers"]}) if t else [],
                running=live, expired=bool(claim and not live), task=task, closed=len(s["history"]),
                withdrawn=len(s.get("withdrawn", [])),
                last_closure=s["history"][-1]["closure"] if s["history"] else None,
                limits=c["limits"], warnings=c["warnings"])


def render(s):
    c, t = s["config"], s["active"]
    b = c["brief"]
    team = ["# " + clean(b["project"]) + " · Equipo del proyecto", "", clean(b["objective"]), "",
            "## Alcance y restricciones", "",
            f"Inspección en `{c['inspected']}`. Integración en `{clean(c['target'])}`.",
            "", f"Riesgo {LEVEL[b['risk']]}. Nivel de complejidad {LEVEL[b['complexity']]}. "
            f"Coste previsto de {c['cost']} sobre {b['budget']} unidades relativas.", "",
            *["- " + clean(z) for z in b["evidence"] + b["constraints"] + c["warnings"]],
            "", "Herramientas disponibles · " + (", ".join(map(clean, b["tools"])) or "Sin herramientas adicionales"),
            "", "## Perfiles disponibles", ""]
    for k, p in sorted(c["profiles"].items()):
        team.extend([f"### {clean(p['name'])} (`{k}`)", "", clean(p["reason"]), "",
                     "- **Responsabilidad** · " + clean(p["responsibility"]),
                     "- **Entrega** · " + clean(p["deliverable"]),
                     "- **Activación** · " + clean(p["activate"]),
                     "- **Fases** · " + ", ".join(NAMES[x] for x in p["phases"]),
                     "- **Competencias** · " + ", ".join(map(clean, p["skills"])),
                     "- **Coste relativo** · " + str(p["cost"]), ""])
    lim = c["limits"]
    team += ["## Límites del piloto", "", "Una mejora activa y una ejecución simultánea por proyecto.",
             f"Máximo de {lim['max_runs']} ejecuciones por mejora, {lim['max_cycles']} ciclos y "
             f"{lim['max_attempts']} intentos por turno. Cada turno dura hasta {lim['lease_minutes']} minutos.",
             "", "La composición se revisa entre tareas cuando cambia el alcance. El tablero muestra la tarea y el turno."]
    board = ["# Tablero", ""]
    if s["paused"]:
        board += ["**En pausa** · " + clean(s["paused"]["reason"]), ""]
    if t:
        board += [f"## {t['id']} · {clean(t['title'])}", "",
                  f"**Fase** · {NAMES[t['phase']]}  ", f"**Responsable** · {t['owner']}  ",
                  f"**Ciclo** · {t['cycle']}  ", f"**Versión** · `{t['head']}`", "",
                  "### Criterios de aceptación", "", *["- " + clean(x) for x in t["criteria"]],
                  "", "### Perfiles de esta tarea", ""]
        for p in description(c, t["plan"] | {"execute": t["writers"]}):
            if p["task"]:
                board.append(f"- **{p['id']}** · " + " ".join(map(clean, p["task"])))
        board += ["", "### Turno", ""]
        if t["claim"]:
            q = t["claim"]
            if "advice" in q:
                board += ["**Consulta de solo lectura** · " + clean(q["topic"]), ""]
            board.append(f"{q['actor']} · {q['run']} · Vencimiento Unix {q['expires']}. Consulta status para confirmar su vigencia.")
        else:
            board.append("Sin ejecución reclamada.")
        if t["reviews"]:
            rev = t["reviews"][-1]
            board += ["", f"Último dictamen de {rev['actor']} sobre `{rev['sha']}` · {rev['decision']}",
                      "", clean(rev["evidence"])]
        if t.get("changes"):
            change = t["changes"][-1]
            board += ["", f"Últimos ajustes solicitados sobre `{change['sha']}` · " + clean(change["reason"])]
        for run in t["runs"]:
            if "advice" in run and run.get("evidence"):
                board += ["", f"Consulta de {run['actor']} sobre `{run['head']}` · {clean(run['topic'])}",
                          "", clean(run["evidence"])]
    else:
        board.append("Sin mejora activa.")
    backlog = ["# Mejoras", "", "## En curso", "", clean(t["title"]) if t else "Ninguna.", "", "## Integradas", ""]
    backlog += [f"- {z['id']} · {clean(z['title'])} · `{z['closure']['integrated']}`" for z in s["history"]]
    if s.get("withdrawn"):
        backlog += ["", "## Retiradas sin integración", ""]
        backlog += [f"- {z['id']} · {clean(z['title'])} · {clean(z['withdrawal']['reason'])}" for z in s["withdrawn"]]
    decisions = ["# Decisiones y operaciones", ""] + [
        f"- {d['at']} · {d['cmd']} · {clean(d['detail'])}" for d in s["decisions"]]
    result = {".team/" + n + ".md": "\n".join(lines).strip() + "\n" for n, lines in
              (("TEAM", team), ("BOARD", board), ("BACKLOG", backlog), ("DECISIONS", decisions))}
    result[".team/config.json"] = json.dumps(c, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    return result
