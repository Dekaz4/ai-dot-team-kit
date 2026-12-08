"""Room-local coverage and next steps derived from the project brief and Git evidence."""
import re
import unicodedata
from pathlib import PurePosixPath

from . import chat_dialogue


_ROLES = {
    "product": ("Producto", "Definir el problema, el público y la prioridad antes de construir.", "Un primer hito y un criterio que valide su utilidad."),
    "ux": ("UX y accesibilidad", "Diseñar el flujo principal y anticipar problemas de uso.", "Un recorrido verificable con casos de uso y accesibilidad."),
    "engineering": ("Ingeniería de software", "Convertir el objetivo en una entrega pequeña y comprobable.", "Un diseño técnico viable, alcance y prueba de funcionamiento."),
    "game": ("Desarrollo de juegos", "Probar las mecánicas y la experiencia de juego en un primer corte.", "Una interacción jugable y una forma de evaluarla."),
    "mobile": ("Desarrollo móvil", "Ajustar el primer flujo a dispositivos, conectividad y publicación.", "Una prueba en un dispositivo objetivo y sus límites."),
    "data": ("Datos", "Identificar los datos necesarios y sus restricciones.", "Fuentes, supuestos y una comprobación de calidad y medida."),
    "review": ("Calidad y revisión", "Revisar independientemente lo entregado contra los criterios.", "Dictamen sobre el commit y comprobaciones reproducibles."),
    "devops": ("Entrega y operaciones", "Preparar comprobaciones, publicación y recuperación.", "Un recorrido de entrega verificable y sus bloqueos."),
    "marketing": ("Marketing", "Contrastar posicionamiento y llegada a usuarios cuando haya una propuesta.", "Una hipótesis de diferenciación y una prueba de interés."),
    "security": ("Privacidad y seguridad", "Revisar límites, datos sensibles y permisos del proyecto.", "Riesgos de diseño y criterios para evitarlos."),
}


def is_initial_objective(objective):
    return not objective or objective.startswith("Mantener y comprobar las funciones versionadas de ")


def _phase_terms(text):
    return unicodedata.normalize("NFKD", text.casefold()).encode("ascii", "ignore").decode()


def wants_directions(text):
    line = _phase_terms(text)
    return bool(re.search(r"\b(?:busca(?:d)? (?:nuevas )?mejoras|busca(?:d)? (?:nuevas )?ideas|que sigue|que hacemos ahora|"
                          r"siguiente paso|como empezamos|como arrancamos|(?:empezar|arrancar|desarrollar)(?: un proyecto)? desde cero)\b", line))


def coverage(brief):
    brief = brief or {}
    needs = set(brief.get("needs") or ())
    objective = brief.get("objective", "")
    new_product = not needs.difference({"docs", "review", "product"}) and (
        is_initial_objective(objective) or bool(re.search(r"\b(?:crear|desarrollar|lanzar)\b.{0,30}\b(?:app|aplicacion|producto|programa)\b", _phase_terms(objective))))
    implementation = "game" if "game" in needs else "mobile" if "mobile" in needs else "engineering"
    order = ["product", implementation, "review", "devops"]
    if new_product or needs.intersection({"frontend", "ux", "mobile", "game", "product"}):
        order.insert(1, "ux")
    if new_product or "product" in needs or "marketing" in needs:
        order.append("marketing")
    if needs.intersection({"data", "backend", "transacciones-sqlite", "analitica-de-producto"}):
        order.append("data")
    if brief.get("risk") == "high" or needs.intersection({"security", "pagos", "identidad-y-acceso"}):
        order.append("security")
    return [dict(key=key, skill=_ROLES[key][0], responsibility=_ROLES[key][1], deliverable=_ROLES[key][2]) for key in order]


_COVERED_BY = {
    "engineering": {"backend", "frontend", "software", "developer", "architecture", "prototype-web"},
    "review": {"review", "qa", "revision-tecnica", "revision-independiente"},
    "devops": {"devops", "systems", "infra", "integracion-continua", "gestion-de-versiones"},
}


def covering_agent(profiles, key):
    accepted = {key} | _COVERED_BY.get(key, set())
    for row in profiles:
        if row.get("role_kind") == "verify":
            if key == "review":
                return row
            continue
        labels = (row.get("role_profile_id"), row.get("profile_id"), row.get("profile"), *(row.get("skills") or []))
        if any(chat_dialogue.specialist_identity(label)[0] in accepted for label in labels if isinstance(label, str)):
            return row
    return None


def reserve_profiles(brief, live_profiles, local_members, learned=()):
    reserved = {p["profile_id"]: dict(p) for p in learned}
    for p in coverage(brief):
        key = p["key"]
        if key not in reserved and not covering_agent([*live_profiles, *local_members], key):
            reserved[key] = dict(profile_id=key, name=f"Especialista · {p['skill']}", role=p["skill"], provider="hermes", model="auto",
                                 responsibility=p["responsibility"], deliverable=p["deliverable"],
                                 activation="Bajo demanda · se activa cuando el proyecto lo requiere", planned=True, color="#19786b")
    return list(reserved.values())


def requested_reserve(text, brief):
    aliases = {"producto": "product", "ingenieria": "engineering", "datos": "data", "operaciones": "devops",
               "móvil": "mobile", "movil": "mobile", "juegos": "game", "seguridad": "security"}
    names = {aliases.get(n.casefold(), n.casefold()) for n in re.findall(r"(?<![\w@])@([\w-]+)", text)}
    return next((p for p in coverage(brief) if p["key"] != "review" and p["key"] in names), None)


def next_seed_step(brief, files, board, last_closed):
    readme = chat_dialogue.initial_readme(files)
    if not readme:
        return None
    if last_closed and last_closed.get("path") != readme:
        return None  # The prototype or other source has already been integrated.
    if board and board.get("ideas"):
        selected = board.get("selected")
        if selected and 1 <= selected <= len(board["ideas"]):
            name = board["ideas"][selected - 1]["name"]
            return dict(kind="prototype", title=f"Primer prototipo de {name}", detail=f"Escribe «crea el prototipo de la idea {selected}» para encargar un flujo real.",
                        command=f"Crea el prototipo de la idea {selected}")
        return dict(kind="choose", title="Elegir el primer producto", detail=board.get("next_question") or "Selecciona una de las ideas o pide otras para comparar.")
    if last_closed and last_closed.get("path") == readme and is_initial_objective((brief or {}).get("objective", "")):
        return dict(kind="discovery", title="Descubrir qué construir", detail="Producto, Marketing e Ingeniería concretarán opciones antes de otro cambio de documentación.")
    return None


def implementer_for(profiles, path, goal):
    suffix = PurePosixPath(path.casefold()).suffix
    disciplines = (
        ({".md", ".txt", ".rst"}, {"docs"}),
        ({".html", ".css", ".scss", ".js", ".ts", ".jsx", ".tsx", ".vue", ".svelte"}, {"frontend", "prototype-web", "ux"}),
        ({".py", ".pyw", ".go", ".rb", ".php", ".rs"}, {"backend", "software", "developer"}),
        ({".gd", ".gdshader"}, {"game"}),
        ({".swift", ".kt", ".dart"}, {"mobile"}),
        ({".sql"}, {"data", "transacciones-sqlite"}),
        ({".sh", ".ps1", ".yml", ".yaml"}, {"systems", "devops"}),
    )
    relevant = next((roles for suffixes, roles in disciplines if suffix in suffixes), set())
    pool = [p for p in profiles if p.get("role_kind") == "execute"]
    matching = [p for p in pool if {p.get("profile_id"), p.get("role_profile_id"), *(p.get("skills") or [])} & relevant]
    usable = matching or ([p for p in pool if p.get("profile_id") != "docs"] if path and suffix not in (".md", ".txt", ".rst") else []) or pool
    return chat_dialogue.pick_opening_agent(usable, goal, [path] if path else [])
