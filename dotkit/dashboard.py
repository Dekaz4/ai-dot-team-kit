"""Read-only, offline HTML snapshot. Render an allowlist, never serialize raw state."""
import base64
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .engine import validate
from .panel_assets import CSS, SCRIPT
from .views import NAMES, status

PRIVATE = re.compile(r"(?i)(?:[a-z]:[\\/]|\\\\|(?:^|\s)[~/][^ ]*/|://|\b[0-9a-f]{32,}\b|"
                     r"(?:password|token|secret|api[_-]?key|contraseña)\s*[:=])")
LABEL = dict(live="En ejecución", ready="Turno pendiente", expired="Turno vencido",
             paused="En pausa", closed="Integrada", idle="Sin mejora activa")
PAUSE = dict(manual="Pausa manual", expired="Turno vencido", cycles="Límite de ciclos",
             budget="Límite de ejecuciones", attempts="Límite de intentos")


def safe(value):
    value = str(value)
    return "[dato omitido]" if PRIVATE.search(value) else escape(value, quote=True)


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%d/%m/%Y · %H:%M UTC")


class SourceUnavailable(ValueError):
    """A repository could not supply a locally readable state."""


def load_local(repo, remote=None):
    """Use tracking refs only. Disable lazy fetch even for a partial clone."""
    if remote and not re.fullmatch(r"[A-Za-z0-9_][\w.-]*", remote):
        raise ValueError("Nombre de remoto inválido")
    ref = f"refs/remotes/{remote}/team-state" if remote else "refs/heads/team-state"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_NO_REPLACE_OBJECTS="1",
               GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", ref + ":.team/state.json"],
                                capture_output=True, env=env, timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise ValueError("No se encuentra Git") from None
    except (OSError, subprocess.TimeoutExpired):
        raise SourceUnavailable("No se pudo leer el estado local") from None
    if result.returncode:
        raise SourceUnavailable("No se encuentra el estado local")
    try:
        s = json.loads(result.stdout.decode("utf-8"))
        validate(s)
        if s["remote"] != remote:
            raise ValueError("Origen de estado distinto")
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
        raise SourceUnavailable("No se pudo validar el estado local") from None
    return s


def mode(v):
    if v["paused"]:
        return "paused"
    if v["expired"]:
        return "expired"
    if v["running"]:
        return "live"
    if v["task"]:
        return "ready"
    return "closed" if v["closed"] else "idle"


def pill(key, text=None):
    return f'<span class="pill {key}"><i></i>{text or LABEL[key]}</span>'


def roster(s, v, key):
    t = v["task"]
    rows = []
    for pid, profile in sorted(s["config"]["profiles"].items(),
                               key=lambda p: (not t or p[0] != t["owner"], p[0] not in v["required"], p[0])):
        label = pill("idle", "En reserva")
        extra = ""
        if t and pid == t["owner"]:
            label = pill(key)
            extra = NAMES[t["phase"]]
            if key == "live":
                live = v["running"][0]
                extra += " · " + safe(live["actor"]) + " · Vence el " + stamp(live["expires"])
        elif pid in v["required"]:
            label = pill("ready", "En espera")
        name = safe(profile["name"])
        rows.append(f'<li><span class="avatar">{safe(profile["name"][:1].upper())}</span>'
                    f'<div><strong>{name}</strong><small>{extra or safe(pid)}</small></div>{label}</li>')
    return "".join(rows)


def timeline(task, now):
    results = dict(finish="Completado", interrupted="Interrumpido", fail="Fallido", running="En ejecución")
    output = []
    for run in reversed(task["runs"][-10:]):
        outcome = results[run["outcome"]]
        if run["outcome"] == "running" and run["expires"] <= now:
            outcome = "Vencido"
        when = datetime.fromtimestamp(run["started"], timezone.utc).strftime("%d/%m · %H:%M")
        output.append(f'<li><time>{when}</time><div><strong>{NAMES[run["phase"]]}</strong>'
                      f'<small>{safe(run["actor"])} · {safe(run["profile"])}</small></div>'
                      f'<span class="outcome">{outcome}</span></li>')
    return "".join(output) or '<li>Sin turnos registrados.</li>'


def project(s, now, n):
    v = status(s, now)
    key = mode(v)
    t = s["active"]
    last = s["history"][-1] if s["history"] else None
    task = t or last
    title = safe(v["project"])
    branch = safe(v["target"])
    roster_html = roster(s, v, key)
    header = f'<div class="row"><h2>{title}</h2>{pill(key)}</div>'
    if v["paused"]:
        header += f'<p class="alert">{PAUSE[v["paused"]["kind"]]} · Revisa la pausa antes de reanudar.</p>'
    elif v["expired"]:
        header += '<p class="alert">Turno vencido. Comprueba que el proceso se detuvo antes de reasignar.</p>'
    focus = ""
    history = ""
    if task:
        version = task["head"] if t else task["closure"]["integrated"]
        heading = "Mejora activa" if t else "Última mejora integrada"
        position = list(NAMES).index(task["phase"]) if t else len(NAMES)
        flow = []
        for i, (stage, label) in enumerate(NAMES.items()):
            state = "done" if i < position else ("current" if i == position else "")
            hint = ' aria-current="step"' if state == "current" else ""
            num = "✓" if state == "done" else str(i + 1)
            flow.append(f'<li class="{state}"{hint}><b>{num}</b>{label}</li>')
        meta = f'Ciclo {task["cycle"]} · {len(task["runs"])} de {s["config"]["limits"]["max_runs"]} turnos' if t else (
            f'Integrada el {stamp(task["closure"]["at"])}')
        criteria = "".join(f'<li>{safe(x)}</li>' for x in task["criteria"])
        focus = f"""<section class="focus"><div class="row"><div class="eyebrow">{heading} · {safe(task['id'])}</div>
        <code>{branch} <span>·</span> {safe(version[:10])}</code></div>
        <h3>{safe(task['title'])}</h3><p>{meta}</p><ol class="flow">{''.join(flow)}</ol>
        <details><summary>Criterios de aceptación ({len(task['criteria'])})</summary><ul>{criteria}</ul></details></section>"""
        history = f'<section class="box"><div class="row"><h3>Actividad reciente</h3><small>UTC</small></div><ol class="history">{timeline(task, now)}</ol></section>'
    else:
        focus = '<section class="focus"><h3>Proyecto preparado</h3><p>Aún no se ha iniciado una mejora.</p></section>'
    article = f"""<article id="p{n}">{header}{focus}
    <div class="grid"><section class="box"><h3>Equipo del proyecto</h3>
    <p>{len(v['available'])} disponibles · {len(v['required'])} en la tarea · {len(v['running'])} en ejecución</p>
    <ul class="people">{roster_html}</ul></section>{history}</div>
    <footer>Mejoras integradas · {v['closed']}<span>Destino · {branch}</span></footer></article>"""
    link = f'<a href="#p{n}"><strong>{title}</strong>{pill(key)}</a>'
    return link, article


def render_dashboard(states, now, remote=None, *, omitted=0):
    if not states:
        raise ValueError("Indica al menos un proyecto")
    entries = [project(s, now, i) for i, s in enumerate(states)]
    script_hash = base64.b64encode(sha256(SCRIPT.encode()).digest()).decode()
    origin = "Copia local de " + safe(remote) if remote else "Estado local"
    coverage = ""
    if omitted:
        coverage = (f'<p class="alert" role="status">Vista parcial: {len(entries)} '
                    f'de {len(entries) + omitted} proyectos disponibles. '
                    f'Proyectos omitidos: {omitted}.</p>')
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{script_hash}'; base-uri 'none'; form-action 'none'">
<title>Actividad de equipos · Dekaz</title><style>{CSS}</style></head>
<body><header><div class="bar"><div class="brand"><span class="logo" aria-hidden="true"><i></i><i></i><i></i><i></i></span>Dekaz <span>Equipos</span></div>
<div class="meta">{origin} · Instantánea del {stamp(now)}</div></div></header>
<main><aside><h1>Proyectos <span>{len(entries)}</span></h1>
<label hidden id="filter"><input type="search" placeholder="Buscar proyecto o perfil" aria-label="Buscar proyecto, tarea o perfil"></label>
<nav aria-label="Proyectos">{''.join(x for x, _ in entries)}</nav>
<p id="empty" role="status" hidden>Sin coincidencias. Prueba con otro nombre.</p></aside>
<div id="projects">{coverage}{''.join(x for _, x in entries)}</div></main>
<script>{SCRIPT}</script></body></html>"""


def export(repos, output, remote=None):
    path = Path(output)
    if path.suffix.lower() != ".html" or path.is_symlink() or ".git" in (s.lower() for s in path.resolve().parts):
        raise ValueError("Elige un archivo .html fuera de los metadatos de Git")
    repos = list(dict.fromkeys(Path(r).resolve() for r in repos))
    states = []
    omitted = 0
    for repo in repos:
        try:
            states.append(load_local(repo, remote))
        except SourceUnavailable:
            omitted += 1
    if not states:
        raise ValueError("No se pudo leer un estado local válido en ningún proyecto")
    now = int(time.time())
    body = render_dashboard(states, now, remote, omitted=omitted)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
        try:
            tmp.write(body.encode("utf-8"))
            tmp.close()
            os.replace(temp_path, path)
        finally:
            temp_path.unlink(missing_ok=True)
    return {"projects": len(states), "omitted": omitted, "generated": now, "output": path.name}
