"""Evidence-based project profiles and room-local, on-demand specialists."""
from collections import defaultdict, deque
from copy import deepcopy
from functools import lru_cache
from io import StringIO
from pathlib import PurePosixPath
import re
import tokenize
import unicodedata

from dotkit.cli import dispatch
from dotkit.config import check, digest, make_config
from dotkit.inspection import _LANG, _SENSITIVE, _SKIP, _git
from dotkit.selection import CATALOG, TeamBudgetError
from .store import AGENT_TEMPLATES, AVATAR_PALETTE, safe
from . import chat_dialogue, memory, turn_lease


def _slug(text):
    plain = unicodedata.normalize("NFKD", text.casefold()).encode("ascii", "ignore").decode()
    return re.sub("[^a-z0-9]+", "-", plain).strip("-")


# This is a lookup index. Only specialists needed for concrete work enter the solver.
_AREAS = (
    ("product", "Análisis de requisitos · procesos de negocio · métricas de producto · priorización · análisis funcional"),
    ("architecture", "Arquitectura modular · sistemas distribuidos · contratos entre servicios · modernización de sistemas · compatibilidad de versiones"),
    ("frontend", "Componentes · gestión de estado · formularios · renderizado en servidor · compatibilidad entre navegadores"),
    ("ux", "Investigación UX · diseño de interacción · accesibilidad · diseño de interfaces · redacción de interfaz"),
    ("backend", "API HTTP · tareas en segundo plano · colas · procesamiento por lotes · control de concurrencia"),
    ("backend", "Webhooks · sincronización de calendarios · pagos · importación de archivos · transmisión de eventos SSE"),
    ("data", "Modelado relacional · optimización SQL · migraciones · transacciones SQLite · cachés"),
    ("data", "Ingeniería de datos · calidad de datos · analítica de producto · visualización de datos · estadística aplicada"),
    ("backend", "Selección de modelos · evaluación de respuestas · recuperación documental · coordinación de agentes · control de consumo de IA"),
    ("mobile", "Android · iOS · desarrollo multiplataforma · sincronización sin conexión · publicación móvil"),
    ("systems", "Integración con Windows · integración con Linux · integración con macOS · empaquetado de escritorio · gestión de procesos"),
    ("systems", "Integración continua · contenedores · infraestructura como código · despliegue progresivo · gestión de versiones"),
    ("performance", "Observabilidad · pruebas de carga · perfilado de CPU · análisis de memoria · recuperación ante fallos"),
    ("security", "Identidad y acceso · gestión de secretos · revisión de dependencias · protección de datos · aislamiento de ejecuciones"),
    ("review", "Revisión técnica independiente · pruebas unitarias · pruebas de integración · pruebas de extremo a extremo · pruebas de contratos"),
    ("game", "Programación de mecánicas · navegación y rutas · física · redes multijugador · programación de motores"),
    ("performance", "Renderizado · sombreadores · perfilado de GPU · gestión de memoria de vídeo · optimización de escenas"),
    ("graphics", "Ilustración 2D · modelado 3D · animación · diseño de iconos · diseño de sonido"),
    ("docs", "Documentación de API · guías de instalación · manuales operativos · internacionalización · localización lingüística"),
    ("systems", "Automatización de escritorio · integración con ERP · flujos de aprobación · validación de pedidos · conciliación de registros"),
)
SPECIALTIES = {_slug(label): (label, family) for family, row in _AREAS for label in row.split(" · ")}
_ALIASES = {
    "sqlite": "transacciones-sqlite", "sqlite3": "transacciones-sqlite",
    "sse": "transmision-de-eventos-sse", "server-sent-events": "transmision-de-eventos-sse",
    "pathfinding": "navegacion-y-rutas", "gpu": "perfilado-de-gpu", "payments": "pagos",
    "accessibility": "accesibilidad", "webhook": "webhooks", "postgres": "modelado-relacional",
    "sql": "optimizacion-sql", "android": "android", "ios": "ios", "qa": "review",
}
_NAMES = ("Alba", "Berto", "Celia", "Dani", "Eva", "Félix", "Gael", "Helena", "Iván", "Julia", "Leo",
          "Mar", "Nico", "Olga", "Pablo", "Roi", "Sara", "Teo", "Uxía", "Valeria", "Xoel", "Zoe",
          "Amaro", "Bela", "Carla", "Darío", "Elena", "Fer", "Gala", "Hugo", "Inés", "Joel",
          "Lara", "Martín", "Nerea", "Óscar", "Paula", "Raúl", "Silvia", "Tomás", "Vera", "Xiana")
# A dependency or a filename alone is insufficient to infer a service or a paid integration.
_SIGNALS = {
    "backend": r"@(?:app|router)\.(?:get|post|put|delete)\(|\b(?:FastAPI|Flask|express|APIRouter|HTTPServer|ThreadingHTTPServer)\s*\(|\bhttp\.HandleFunc\(",
    "frontend": r"document\.(?:getElementById|querySelector)|\b(?:useState|createApp|createRoot)\(|<(?:button|input|form|main)\b",
    "systems": r"\b(?:subprocess\.(?:run|Popen|check_output|call)|Start-Process|Invoke-Command|child_process\.exec)\b",
    "game": r"\b(?:extends\s+(?:Node\w*|Control|CharacterBody\w+)|MonoBehaviour|_physics_process|pygame\.init|gd_scene)\b",
    "mobile": r"\b(?:androidx\.compose|SwiftUI|FlutterActivity|ReactNativeHost|AppCompatActivity|ActivityCompat)\b",
    "data": r"\b(?:SELECT\s+\S+.{0,100}\s+FROM|CREATE\s+TABLE|INSERT\s+INTO|psycopg\w*\.connect|create_engine\()\b",
    "transacciones-sqlite": r"\b(?:sqlite3\.connect|SQLiteDatabase\.open|SqliteConnection|better-sqlite3)\b",
    "transmision-de-eventos-sse": r"text/event-stream|new\s+EventSource\s*\(",
    "pagos": r"stripe\.(?:checkout|PaymentIntent|paymentIntents)|\bpaypal\.Buttons\(|\bcreatePaymentIntent\(",
    "webhooks": r"constructEvent\(|\bverify_webhook_signature\(|@\w+\.(?:post|route)\(['\"]/webhooks?",
    "navegacion-y-rutas": r"\b(?:NavigationAgent[23]D|NavMeshAgent|AStarGrid2D|AStar[23]D)\b",
    "colas": r"\b(?:Celery\(|BullMQ|amqplib\.connect\(|basic_consume\(|KafkaConsumer\()",
    "seleccion-de-modelos": r"\b(?:select_route|route_model|model_candidates)\b",
    "identidad-y-acceso": r"\b(?:OAuth2PasswordBearer|jwt\.decode|authorizeRedirect|login_required|RequiresAuthentication)\b",
    "coordinacion-de-agentes": r"\b(?:auto_handoff|task_profiles|select_team|agent_handoff)\b",
    "internacionalizacion": r"\b(?:i18n\.t\(|gettext\(|useTranslation\()",
}
_SIGNALS = {k: re.compile(v, re.I) for k, v in _SIGNALS.items()}
_WEB = {"html", "htm", "css", "scss", "jsx", "tsx", "vue", "svelte"}
_DOCS = {"md", "mdx", "rst", "adoc", "txt"}
_OPS = {"ps1", "sh", "bash", "cmd", "bat"}
_CODE = set(_LANG) | _WEB | _OPS | {"pyw", "gdshader", "tscn"}
_BUDGET_BYTES = 16 * 1024 * 1024
_BUDGET_FILES = 4096
_TEST = re.compile(r"(^|/)(?:tests?|spec|__tests__)/|(^|/)test_|[._](?:test|spec)\.", re.I)


def _objective_roles(objective):
    text = " " + _slug(objective).replace("-", " ") + " "
    if not text.strip():
        return []
    # Only explicit user intent can activate creation of visual assets.
    rules = {
        "ux": r" ux | usabilidad | experiencia de usuario | flujo de usuario | interfaz intuitiva ",
        "graphics": r" (?:crear|disenar|dibujar|generar|necesito|crea|disena) (?:nuevos? |un |una |los |las )?(?:iconos?|ilustraciones?|sprites?|texturas?|logotipos?|recursos graficos|assets visuales) ",
        "performance": r" rendimiento | optimizar | fps | latencia | reducir el consumo ",
        "security": r" seguridad | vulnerabilidades | privacidad ",
        "docs": r" documentacion | documentar | guia de instalacion ",
        "frontend": r" frontend | pagina web | cliente web ",
        "backend": r" backend | servicio http ",
        "mobile": r" aplicacion movil | app movil ",
        "game": r" jugabilidad | mecanicas de juego ",
    }
    # Negative requirements are constraints, not requests to hire.
    positives = re.split(r" (?:sin(?! conexion)|excepto|excluir|evitar|no) ", text)[0] + " "
    names = [k for k in SPECIALTIES if " " + k.replace("-", " ") + " " in positives]
    names = [k for k in names if not any(k != other and k in other for other in names)]
    names.extend(k for k, pattern in rules.items() if re.search(pattern, positives))
    families = {SPECIALTIES[k][1] for k in names if k in SPECIALTIES}
    return [k for k in names if k not in families and k != "revision-tecnica-independiente"]


def _extension_role(path, game=False):
    file = PurePosixPath(path.lower())
    ext = file.suffix[1:]
    if ext in _DOCS:
        return "docs"
    if ext in _WEB:
        return "frontend"
    if ext in _OPS or file.name in ("dockerfile", "makefile") or path.startswith(".github/workflows/"):
        return "systems"
    if ext in ("gd", "gdshader") or game and ext in ("cs", "cpp", "lua"):
        return "game"
    if ext in ("swift", "dart") or ext == "kt" and "android" in path.lower():
        return "mobile"
    if ext == "sql":
        return "data"
    return None


def _tree(root, sha):
    """Breadth-first file sampling across modules. Only immutable, regular Git blobs."""
    groups, skipped = defaultdict(deque), 0
    for index, row in enumerate(_git(root, "ls-tree", "-rlz", "--full-tree", sha).split(b"\0")):
        if index >= 50000:
            skipped += 1
            break
        if not row.startswith((b"100644 blob ", b"100755 blob ")):
            continue
        meta, raw_path = row.split(b"\t", 1)
        _, _, oid, n = meta.split()
        path = raw_path.decode("utf8", "replace")
        p = PurePosixPath(path.lower())
        if (not path.isprintable() or len(path) > 200 or _SENSITIVE.search(path)
                or _SKIP.intersection(p.parts) or any(x.startswith(".") and x != ".github" for x in p.parts)
                or not re.fullmatch(r"[\w+ ./@-]+", path)):
            continue
        if p.suffix[1:] not in _CODE | _DOCS and not _extension_role(path):
            continue
        if not 0 < int(n) <= 256000:
            skipped += 1
            continue
        module = "/".join(p.parts[:-1][:2]) or "."
        groups[module].append((oid, path, module, int(n)))
    queue = deque(groups.values())
    files, cost = [], 0
    while queue and len(files) < _BUDGET_FILES:
        group = queue.popleft()
        row = group.popleft()
        if group:
            queue.append(group)
        if cost + row[-1] > _BUDGET_BYTES:
            skipped += 1
            continue
        files.append(row)
        cost += row[-1]
    return files, len(groups), skipped + sum(map(len, queue))


def _bodies(root, rows):
    for start in range(0, len(rows), 96):
        batch = rows[start:start+96]
        raw = _git(root, "cat-file", "--batch", data=b"".join(x[0] + b"\n" for x in batch))
        cursor = 0
        for oid, path, module, n in batch:
            end = raw.index(b"\n", cursor)
            check(raw[cursor:end].split() == [oid, b"blob", str(n).encode()], "Objeto Git distinto al inventariado")
            cursor = end + n + 2
            body = raw[end+1:cursor-1]
            if b"\0" not in body:
                yield path, module, body.decode("utf8", "replace")


def _profile(key, label=None):
    if key in CATALOG:
        return deepcopy(CATALOG[key])
    if key == "software" and not label:
        label = "Desarrollo de software"
    title, family = SPECIALTIES.get(key, (label or key.replace("-", " ").capitalize(), "backend"))
    # A specialist works on its own skill, never a second, implicit review authority.
    p = deepcopy(CATALOG[family])
    p.update(name=title, skills=[key], phases=["define", "execute", "close"],
             reason=f"El alcance requiere experiencia en {title}.",
             responsibility=f"Analizar y resolver el trabajo de {title} dentro del alcance autorizado.",
             deliverable=f"Cambio de {title} con un caso reproducible y una prueba de regresión.",
             activate=f"Al cambiar el comportamiento relacionado con {title}.")
    return p


def _code_signals(path, body):
    """Ignore quoted Python examples, comments and the analyser's own regexps."""
    if path.lower().endswith((".py", ".pyw")):
        tokens = []
        try:
            for token in tokenize.generate_tokens(StringIO(body).readline):
                if token.type in (tokenize.COMMENT, tokenize.STRING):
                    # Embedded views, MIME types and SQL statements may live in literals.
                    if token.type == tokenize.COMMENT or token.string.lower().startswith(("r", "fr", "rf")):
                        token = token._replace(string="\n" * token.string.count("\n"))
                    elif not re.search(r"text/event-stream|<(?:button|form|input|main)\b|\b(?:SELECT |CREATE TABLE |INSERT INTO )", token.string, re.I):
                        token = token._replace(string="\n" * token.string.count("\n"))
                tokens.append(token)
            body = tokenize.untokenize(tokens)
        except (tokenize.TokenError, SyntaxError, ValueError):
            return {}
    return {k: body.count("\n", 0, match.start()) + 1 for k, pat in _SIGNALS.items() if (match := pat.search(body))}


def _scan(root, snap):
    files, module_count, skipped = _tree(root, snap["commit"])
    hits, modules, tests, docs, scanned = {}, defaultdict(set), [], [], 0
    game = "Godot" in snap["tools"]
    for path, module, body in _bodies(root, files):
        scanned += 1
        if _TEST.search(path):
            tests.append(path)
            continue
        role = _extension_role(path, game)
        if role == "docs":
            docs.append(path)
            continue
        signals = _code_signals(path, body)
        if role:
            signals.setdefault(role, 1)
        elif not signals:
            # A library or command line utility is not automatically a web service.
            ext = PurePosixPath(path).suffix[1:].lower()
            if ext in _CODE:
                signals["software"] = 1
        for skill, line in signals.items():
            modules[module].add(skill)
            hits.setdefault(skill, (path, line))
    if len(hits) > 1:
        hits.pop("software", None)
    if "transacciones-sqlite" in hits and "data" in hits and hits["data"][0] == hits["transacciones-sqlite"][0]:
        hits.pop("data")
    if not hits:
        if docs:
            hits["docs"] = (docs[0], 1)
        elif tests:
            hits["pruebas-unitarias"] = (tests[0], 1)
    coverage_level = "parcial" if skipped or scanned != len(files) or snap.get("truncated") else "local"
    overview = [f"Inspección {coverage_level} de {scanned} archivos en {module_count} módulos. "
                f"{len(tests)} pruebas y {len(docs)} documentos. {skipped + len(files) - scanned} archivos pendientes por límites de lectura."]
    # Expose candidate interactions, never claim that a static signal is a tested flow.
    for module, skills in sorted(modules.items()):
        related = sorted(set(hits) & skills)
        if len(related) > 1:
            overview.append(f"Recorrido por comprobar en {module} · " + ", ".join(related))
            if len(overview) >= 12:
                break
    source_count = scanned - len(tests) - len(docs)
    return hits, overview, (source_count, len(modules))


def studio_implementation(objective):
    """Choose from the requested platform, never from a generated README or room title."""
    text = _slug(objective).replace("-", " ")
    if re.search(r"\b(?:movil|android|ios|iphone|swift|kotlin|flutter)\b", text):
        return "mobile"
    if re.search(r"\b(?:juego|videojuego|game|unity|godot)\b", text):
        return "game"
    if re.search(r"\b(?:web|frontend|navegador|javascript|html|react|angular|vue|typescript)\b", text):
        return "frontend"
    return "backend" if "backend" in _objective_roles(objective) else "software"


def _documentation_goal(objective):
    """Distinguish a manual for an app from an app with a manual."""
    goal = _slug(objective).replace("-", " ")
    docs = re.search(r"\b(?:documentacion|documentar|documenta(?:d)?|docs|guia|manual|readme|tutorial)\b", goal)
    product = re.search(r"\b(?:app|aplicacion|programa|software|producto|juego|videojuego|web|api|backend|frontend)\b", goal)
    return bool(docs and (not product or docs.start() < product.start()))


@lru_cache(maxsize=128)
def _studio_documents(root, revision):
    """Only immutable Git trees qualify. Never infer absence of code from a partial scan."""
    readme = False
    for row in _git(root, "ls-tree", "-rz", "--full-tree", revision + "^{commit}").split(b"\0"):
        if not row:
            continue
        meta, _, path = row.partition(b"\t")
        if not meta.startswith(b"100644 blob ") or PurePosixPath(path.decode()).suffix[1:].lower() not in _DOCS:
            return False
        if path == b"README.md":
            readme = True
    return readme


def needs_studio_implementation(room, revision=None):
    """True for a Studio product still containing only documentation on the given commit."""
    project = room.d.get("studio_project") or {}
    if (project.get("kind") != "scaffold" or project.get("path") != room.root
            or room.d.get("studio_documentation_only", _documentation_goal(project.get("objective") or ""))):
        return False
    try:
        if revision is None:
            revision = _git(room.root, "rev-parse", "--verify", "refs/heads/main").decode("ascii").strip()
        return bool(isinstance(revision, str) and re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", revision)
                    and _studio_documents(room.root, revision))
    except ValueError:
        return False


def build_brief(root, project_name, snap, branch, objective="", *, studio_kind=""):
    """Create a validated kit brief from local evidence without sending a repository to a provider."""
    name = safe((project_name or PurePosixPath(str(root).replace("\\", "/")).name or "Proyecto").strip()[:80])
    goal = safe(" ".join(objective.split())[:1000]) if objective.strip() else ""
    hits, overview, (source_count, module_count) = _scan(root, snap)
    requested = _objective_roles(goal)
    if studio_kind == "scaffold" and not set(hits).difference({"docs"}):
        if _documentation_goal(goal):
            requested = ["docs"]
        else:
            # A Studio starter's generated README is evidence of an empty product, not a writing task.
            hits = {}
            role = studio_implementation(goal)
            if not any(SPECIALTIES.get(key, (None, None))[1] == role for key in requested):
                requested.insert(0, role)
    needs = list(dict.fromkeys([*requested, *sorted(hits)]))
    if not needs:
        raise ValueError("No se identificó trabajo verificable. Indica el objetivo del proyecto para elegir los perfiles.")
    if len(needs) > 1 and "software" in needs and needs[0] != "software":
        needs.remove("software")
    evidence = [f"Rama {branch} · {snap['tracked']} archivos versionados.", *overview]
    if snap.get("dirty"):
        evidence.append("Hay cambios locales. La inspección se limita a la versión guardada en Git.")
    if snap.get("manifests"):
        evidence.append("Manifiestos detectados · " + ", ".join(snap["manifests"][:6]))
    if snap.get("signals"):
        requirements = sum(r["kind"] == "doc" for r in snap["signals"])
        if requirements:
            evidence.append(f"Documentación con {requirements} indicios de objetivos o restricciones que conviene contrastar.")
    profiles, work = {}, {}
    for skill in needs:
        profile = _profile(skill)
        if skill not in CATALOG:
            profiles[skill] = profile
        if skill in hits:
            path, line = hits[skill]
            why = f"{profile['name']} · evidencia en {path}, línea {line}."
        else:
            why = f"El objetivo solicitado requiere {profile['name']}."
        work[skill] = dict(reason=why, deliverable=profile["deliverable"])
    primary = needs[0]
    if len(needs) > 4 or source_count >= 120 or module_count >= 12:
        complexity = "high"
    elif len(needs) > 1 or source_count >= 35 or module_count >= 4:
        complexity = "medium"
    else:
        complexity = "low"
    return dict(project=name, target=branch, commit=snap["commit"],
                objective=goal or f"Mantener y comprobar las funciones versionadas de {name}.",
                evidence=evidence, constraints=["Una mejora y un turno por proyecto. Revisar la versión exacta antes de integrar."],
                tools=sorted(set(snap["tools"]) | {"Git"}), needs=needs, task_needs=[primary],
                risk="high" if set(needs) & {"pagos", "security", "identidad-y-acceso", "webhooks"} else "medium",
                complexity=complexity,
                catalog=profiles, work=work,
                budget=max(10, 1 + sum(_profile(k)["cost"] for k in needs)))


def _bound(room, profiles):
    choices = {}
    for mid in room.d["members"]:
        role = room.store.members[mid]["profile"]
        if role in profiles:
            choices.setdefault(role, mid)
    for role, mid in (room.d.get("work") or {}).get("bindings", {}).items():
        if mid in room.d["members"] and role in profiles and room.store.members[mid]["profile"] == role:
            choices[role] = mid
    return choices


_ASSIGNED = "Trabaja solo en las fases asignadas y comunica únicamente acciones verificadas."
_AVATARS = {
    "ux": ("🎨", "#db2777"), "systems": ("⚙️", "#475569"), "architecture": ("📐", "#7c3aed"),
    "mobile": ("📱", "#4f46e5"), "graphics": ("🖌️", "#b45309"), "performance": ("⚡", "#ca8a04"),
    "docs": ("📚", "#0284c7"), "data": ("📊", "#0d9488"), "game": ("🎮", "#9333ea"),
    "coordinacion-de-agentes": ("🧭", "#0369a1"), "seleccion-de-modelos": ("🧠", "#6d28d9"),
    "transacciones-sqlite": ("🗃️", "#047857"), "transmision-de-eventos-sse": ("📡", "#2563eb"),
}


def _identity(key):
    family = SPECIALTIES.get(key, (None, key))[1]
    template = next((t for t in AGENT_TEMPLATES if t["profile"] == family), None)
    fallback = (template["avatar"], template["color"]) if template else _AVATARS.get(family, ("", ""))
    return _AVATARS.get(key, fallback)


def companion_identity(key, used_names=(), previous=None):
    """Reuse a room-local identity, or pick a named, distinct companion for the role."""
    previous = previous or {}
    used = {n.casefold() for n in used_names if n}
    start = int(digest(key)[:4], 16) % len(_NAMES)
    order = _NAMES[start:] + _NAMES[:start]
    template = next((t for t in AGENT_TEMPLATES if t["profile"] == key), {})
    preferred = previous.get("name") or ""
    if (not preferred or preferred.casefold().startswith("especialista")
            or preferred == previous.get("role")):
        preferred = template.get("name") or order[0]
    name = next((n for n in (preferred, *order) if n.casefold() not in used), None)
    if name is None:
        name = preferred
        i = 2
        while name.casefold() in used:
            name = f"{preferred[:26]}{i}"
            i += 1
    avatar, color = _identity(key)
    fallback_avatar, fallback_color = AVATAR_PALETTE[start % len(AVATAR_PALETTE)]
    return dict(name=name, avatar=previous.get("avatar") or avatar or fallback_avatar,
                color=previous.get("color") or color or fallback_color)


def _instructions(profile, *, advisor=False, persona=""):
    if advisor:
        return ("Asesora solo en lectura. Devuelve un diagnóstico con evidencia. "
                "No implementes, apruebes, delegues ni solicites más agentes. "
                f"Especialidad de la consulta · {profile['name']}.")[:2000]
    if "verify" in profile["phases"]:
        mode = "Revisa de forma independiente el cambio exacto. Señala fallos reproducibles y pruebas pendientes."
    else:
        mode = _ASSIGNED
    return " ".join(filter(None, (persona, profile["responsibility"], profile["deliverable"],
                                  profile["activate"], mode)))[:2000].strip()


def _member(room, key, profile, *, advisor=False, connection=None):
    store = room.store
    template = next((t for t in AGENT_TEMPLATES if t["profile"] == key), {})
    names = {store.members[x]["name"].casefold() for x in room.d["members"]}
    names.update(x["name"].casefold() for x in room.d.get("specialists", []))
    identity = companion_identity(key, names)
    link = connection or {}
    return store.member(identity["name"], key, link.get("provider", store.preferred_agent_provider()),
                        link.get("alias", "DEFAULT"), link.get("model", "auto"),
                        _instructions(profile, advisor=advisor, persona=template.get("instructions", "")),
                        custom_url=link.get("custom_url", ""), avatar=identity["avatar"], color=identity["color"])


def isolate_member(room, mid):
    """Copy on write when a legacy roster identity belongs to several projects."""
    store = room.store
    check(mid in room.d["members"], "El agente no pertenece a la sala")
    if not any(mid in other.d["members"] for other in store.rooms.values() if other.id != room.id):
        return mid
    _between(room)
    member = store.members[mid]
    copy = store.member(**{k: member[k] for k in ("name", "profile", "provider", "alias", "model",
                                                   "instructions", "avatar", "color", "custom_url")})
    room.d["members"][room.d["members"].index(mid)] = copy
    managed = room.d.get("managed_members", {})
    if managed.pop(mid, None) == member.get("version"):
        managed[copy] = store.members[copy]["version"]
    memory.rebind_member(store, room.id, mid, copy)
    for x in room.d.get("specialists", []):
        if x["mid"] == mid:
            x["mid"] = copy
    room.d.update(draft=None, permission=None)
    room.save()
    return copy


def team_busy(room, status):
    """Rejections, pauses and other rooms on this repository also freeze the roster."""
    if (status.get("task") or status.get("paused") or status.get("running")
            or any(room.d.get(k) for k in ("job", "work", "queue", "blocked", "pending"))):
        return True
    for other in list(room.store.rooms.values()):
        if other.d.get("common") != room.d.get("common"):
            continue
        pc = other.d.get("paperclip") or {}
        task = pc.get("active_task")
        review = pc.get("pending_review")
        if ((task and task.get("state") not in ("idle", "closed", "cancelled"))
                or (review and review.get("state") not in ("completed", "cancelled"))
                or pc.get("chat_run") or pc.get("specialist_run")):
            return True
    return turn_lease.occupied(room)


def _between(room):
    status, state = room.state()
    check(not team_busy(room, status), "El equipo se configura entre tareas, con la sala en reposo.")
    return state["config"]


def _managed_cards(room, profiles):
    """Adopt only unedited, generated legacy cards. User-created cards remain manual."""
    if "managed_members" not in room.d:
        managed = room.d["managed_members"] = {}
        if room.d.get("managed_team"):
            for role, mid in _bound(room, profiles).items():
                member = room.store.members[mid]
                template = next((t for t in AGENT_TEMPLATES if t["profile"] == role), {})
                generated = _instructions(profiles[role], persona=template.get("instructions", ""))
                if member["version"] == 1 and member["instructions"] == generated:
                    managed[mid] = 1
    return room.d["managed_members"]


def ensure_team(store, room, *, _snapshot=None):
    """Populate missing profiles between tasks without editing another room's roster."""
    check(room.store is store, "El grupo pertenece a otra sesión")
    status, state = _snapshot or room.state()
    profiles = state["config"]["profiles"]
    chosen = _bound(room, profiles)
    if team_busy(room, status):
        return chosen
    managed = _managed_cards(room, profiles)
    reserved = room.d.setdefault("reserve_members", {})
    pc = room.d.get("paperclip") or {}
    pinned = {p.get("member_id") for p in (pc.get("agent_map") or {}).values() if p.get("pinned")}
    retired = []
    for mid in list(room.d["members"]):
        member = store.members[mid]
        role = member["profile"]
        if mid in pinned or managed.get(mid) != member["version"] or role in profiles:
            continue
        reserved[role] = mid
        room.detach(mid)
        retired.append("@" + member["name"])
    connection = None
    if len(profiles) > len(chosen) >= 2 and store.get_prefs()["default_provider"] in ("auto", "openai"):
        assigned_connections = {(store.members[mid]["provider"], store.members[mid]["alias"]) for mid in chosen.values()}
        if len(assigned_connections) == 1:
            provider, alias = next(iter(assigned_connections))
            if provider == "openai" and store.has_credential(provider, alias):
                connection = {"provider": provider, "alias": alias, "model": "auto"}
    additions = []
    for role, profile in profiles.items():
        if role in chosen:
            continue
        # Reuse an isolated provisional identity only after admission in the canonical config.
        previous = next((s for s in room.d.get("specialists", []) if s["profile"] == role
                         and s["mid"] in store.members and s.get("persistent")), None)
        reserve_mid = reserved.get(role)
        candidate = store.members.get(reserve_mid, {})
        if (candidate and candidate["profile"] == role and reserve_mid not in room.d["members"]
                and all(store.members[x]["name"].casefold() != candidate["name"].casefold()
                        for x in room.d["members"])):
            mid = reserved.pop(role)
        elif previous and previous["mid"] not in room.d["members"]:
            mid = previous["mid"]
            store.update_member(mid, instructions=_instructions(profile))
            managed[mid] = store.members[mid]["version"]
        else:
            mid = _member(room, role, profile, connection=connection)
            managed[mid] = store.members[mid]["version"]
        room.attach(mid)
        chosen[role] = mid
        additions.append(f"@{store.members[mid]['name']} · {profile['name']}. {profile['deliverable']}")
    if additions or retired:
        pc["team_synced"] = False
        room.d.update(draft=None, permission=None)
    if retired:
        room.event("Dekaz", "Pasan a reserva porque ya no hay trabajo de su especialidad en el proyecto: "
                   + ", ".join(retired) + ".", team_change=True)
    if additions:
        room.event("Dekaz", "He configurado los perfiles necesarios para este proyecto.\n" + "\n".join(additions)[:6000],
                   team_change=True)
    return chosen


def bindings_for(room, plan):
    roles = [*plan["execute"], plan["verify"]]
    chosen = _bound(room, roles)
    if set(roles) != set(chosen):
        ensure_team(room.store, room)
        chosen = _bound(room, roles)
    missing = sorted(set(roles) - set(chosen))
    check(not missing, "Faltan perfiles para esta tarea · " + ", ".join(missing))
    check(len(set(chosen.values())) == len(roles), "La revisión necesita otra identidad")
    return chosen


def task_needs(room, report):
    """Prioritise the actual finding, not the first language or every project role."""
    b = room.state()[1]["config"]["brief"]
    available = set(b["needs"])
    report = report or {}
    path = report.get("path", "")
    detail = " ".join(str(report.get(k, "")) for k in ("fact", "title", "skill", "symbol"))
    candidates = []
    if report.get("skill"):
        candidates.append(report["skill"])
    if "subprocess" in detail.casefold() or "proceso externo" in detail.casefold():
        candidates.extend(("systems", "automation"))
    if _TEST.search(path):
        candidates.extend(("pruebas-unitarias", "pruebas-de-integracion"))
    candidates.extend(_objective_roles(detail))
    candidates.append(_extension_role(path, "game" in available))
    matches = [key for key, entry in b.get("work", {}).items() if path and path + "," in entry["reason"]]
    candidates.extend(sorted(matches, key=lambda k: k in CATALOG))
    if PurePosixPath(path).suffix.lower() in (".py", ".go", ".rb", ".php", ".java"):
        candidates.extend(("backend", "software"))
    if PurePosixPath(path).suffix.lower() in (".js", ".ts"):
        candidates.extend(("frontend", "backend", "software"))
    return next(([k] for k in candidates if k in available), b["task_needs"][:])


def describe_team(room, state=None):
    """Whitelisted presentation data. Never expose credentials, raw jobs or claim tokens."""
    state = state or room.state()[1]
    config = state["config"]
    brief = config["brief"]
    roles = config["profiles"]
    bound = _bound(room, roles)
    profiles = []
    for key, p in roles.items():
        member = room.store.members.get(bound.get(key), {})
        profiles.append(dict(id=key, mid=bound.get(key), agent=member.get("name", ""),
                             **{k: p[k] for k in ("name", "reason", "responsibility", "deliverable",
                                                 "activate", "skills", "phases", "tools", "cost")}))
    fields = ("id", "profile", "name", "mid", "skill", "reason", "question", "delivery", "requester",
              "evidence", "sha", "state", "persistent", "result", "admission")
    specialists = [{k: s[k] for k in fields if k in s} for s in room.d.get("specialists", [])]
    return dict(profiles=profiles, specialists=specialists, cost=config["cost"], warnings=config["warnings"],
                limits=dict(config["limits"]),
                **{k: brief[k] for k in ("evidence", "objective", "needs", "task_needs", "budget")})


def _plain(text, limit=500):
    check(isinstance(text, str), "El encargo del especialista debe ser texto")
    return safe(" ".join(text.split()), max_len=limit)

# --- planning/coverage helpers (Phase 2 unified) ---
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
    return bool(re.search(r"\b(?:busca(?:d)? (?:nuevas )?mejoras|busca(?:d)? (?:nuevas )?ideas|que sigue|que hacemos ahora|siguiente paso|como empezamos|como arrancamos|(?:empezar|arrancar|desarrollar)(?: un proyecto)? desde cero)\b", line))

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
    excluded = set((brief or {}).get("exclude") or ())
    available = [*live_profiles, *local_members]
    reserved = {p["profile_id"]: dict(p) for p in learned if p["profile_id"] not in excluded
                and not covering_agent(available, p["profile_id"])}
    used = {str((p.get("name") or "")).casefold() for p in [*live_profiles, *local_members, *reserved.values()]}
    for p in coverage(brief):
        key = p["key"]
        if key not in reserved and key not in excluded and not covering_agent(available, key):
            identity = companion_identity(key, used)
            used.add(identity["name"].casefold())
            reserved[key] = dict(profile_id=key, **identity, role=p["skill"], provider="hermes", model="auto",
                                 responsibility=p["responsibility"], deliverable=p["deliverable"],
                                 activation="Bajo demanda (se activa cuando el proyecto lo requiere)", planned=True)
    return list(reserved.values())


def complete_paperclip_roster(brief, required):
    """Dekaz handles definition and closure. Only fill uncovered delivery roles."""
    roster = list(required)
    excluded = set((brief or {}).get("exclude") or ())
    roles = coverage(brief)
    implementation = next(p["key"] for p in roles if p["key"] in {"engineering", "game", "mobile"})
    for key, kind in ((implementation, "execute"), ("review", "verify")):
        if any(p.get("role_kind") == kind for p in roster):
            continue
        role = next(p for p in roles if p["key"] == key)
        check(key not in excluded and not any(p["id"] == key for p in roster),
              "Falta cobertura autorizada para " + role["skill"] + ". Revisa las preferencias del proyecto.")
        review = kind == "verify"
        roster.append(dict(id=key, role_profile_id=key, role_kind=kind,
                           name=role["skill"], skills=[key], responsibility=role["responsibility"],
                           deliverable=role["deliverable"],
                           reason=("La entrega requiere una revisión independiente del autor." if review else
                                   "La primera entrega necesita una persona responsable de implementarla."),
                           activate="Al recibir una versión para revisar." if review else "Al aprobar los criterios."))
    return roster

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
        return None
    if board and board.get("ideas"):
        selected = board.get("selected")
        if selected and 1 <= selected <= len(board["ideas"]):
            name = board["ideas"][selected - 1]["name"]
            return dict(kind="prototype", title=f"Primer prototipo de {name}", detail=f"Escribe «crea el prototipo de la idea {selected}» para encargar un flujo real.", command=f"Crea el prototipo de la idea {selected}")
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



def prepare_specialist(room, skill, reason, question, *, requester="", evidence="", delivery="", persistent=False):
    """Stage a read-only diagnostic, without adding rights to a frozen task."""
    status, state = room.state()
    task = status["task"]
    c = state["config"]
    skill = _plain(skill, 100)
    reason, question = _plain(reason), _plain(question, 800)
    key = _slug(skill)
    key = _ALIASES.get(key, key)
    if key not in CATALOG and key not in SPECIALTIES and key not in c["profiles"]:
        key = "expert-" + (key[:47] or digest(skill)[:16])
    family = SPECIALTIES.get(key, (None, key))[1]
    check({family, key}.isdisjoint(c["brief"].get("exclude", [])), "El proyecto excluye esta especialidad")
    if family == "graphics":
        check(any(SPECIALTIES.get(k, (None, k))[1] == "graphics" for k in c["brief"]["needs"]),
              "El proyecto no contempla la entrega de recursos gráficos.")
    check(key != "review" and (key not in c["profiles"] or "verify" not in c["profiles"][key]["phases"]),
          "Una consulta especializada no sustituye la revisión")
    sha = task["head"] if task else _git(room.root, "rev-parse", "refs/heads/" + c["target"]).decode().strip()
    scope = task["id"] if task else None
    ref = digest([room.id, scope, sha, key, _slug(question)])[:28]
    records = room.d.setdefault("specialists", [])
    for item in records:
        if item["id"] == ref:
            return item
    current = _bound(room, c["profiles"])
    covered = next((role for role, p in c["profiles"].items() if key in p["skills"]
                    and role in current and "verify" not in p["phases"]), None)
    role = covered or key
    profile = c["profiles"].get(role) or _profile(key, skill)
    result = _plain(delivery, 700) if delivery else f"Diagnóstico de {profile['name']} con evidencia y una prueba reproducible."
    info = dict(id=ref, profile=role, skill=skill, reason=reason, question=question, task=scope,
                delivery=result, requester=_plain(requester, 120) if requester else "",
                evidence=_plain(evidence, 700) if evidence else "", sha=sha, state="queued",
                persistent=bool(persistent), read_only=True)
    mid = current.get(role)
    assigned = (room.d.get("work") or {}).get("bindings", {}).values()
    link = room.store.members[requester] if requester in assigned else None
    # Do not let an author consult themselves or borrow the reviewer's authority.
    if mid and (mid in assigned or requester in (mid, "member-" + mid, room.store.members[mid]["name"], "@" + room.store.members[mid]["name"])
                or task and task.get("reviewer") == "member-" + mid):
        mid = None
    if not mid:
        mid = next((x["mid"] for x in reversed(records)
                    if x["profile"] == role and x["mid"] in room.store.members
                    and x["mid"] not in room.d["members"]
                    and (not link or all(room.store.members[x["mid"]].get(k) == link.get(k)
                                         for k in ("provider", "model", "alias", "custom_url")))), None)
    if not mid:
        mid = _member(room, role, profile, advisor=True, connection=link)
    info.update(mid=mid, name=room.store.members[mid]["name"])
    records.append(info)
    room.save()
    return info


def _reconfigure(room, current, brief, snap, reason):
    """Do not alter a task, user preferences, or any existing consumption cap."""
    config, _ = make_config(brief, snap)
    if config == current:
        return False
    status, state = room.state()
    check(not team_busy(room, status) and state["config"] == current,
          "Cambió el proyecto mientras se analizaba el equipo.")
    op = "team-" + digest([status["state_commit"], brief, reason])[:28]
    dispatch(room.root, "reteam", dict(op=op, reason=reason, brief=brief), remote=room.d["remote"])
    room.d.update(draft=None, permission=None)
    if room.d.get("paperclip"):
        room.d["paperclip"]["team_synced"] = False
    room.event("Dekaz", reason, key=room.id + "-" + op, team_change=True)
    return True


def _profile_changes(member, profiles, vacancies, default_provider):
    """Repair legacy placeholders without replacing a person's custom prompt or connection."""
    current = member["profile"]
    text = member["instructions"]
    generic = not text.strip() or text == f"Especialista con perfil {current}. Colabora de forma clara y rigurosa."
    template = next((t for t in AGENT_TEMPLATES if text == t["instructions"]
                     or generic and _slug(member["name"]) == _slug(t["name"])), None)
    role = current
    # Older rooms put several unrelated starter templates under the same compound kit role.
    # Correct their specialties before filling vacancies, otherwise a second Sofia is created.
    if current in ("chat-local", "invitado", ""):
        if template:
            role = template["profile"]
        elif generic and current not in profiles:
            role = next((r for r in vacancies if "execute" in profiles[r]["phases"]), current)
    profile = profiles.get(role) or CATALOG.get(role)
    if not profile and role in SPECIALTIES:
        profile = _profile(role)
    updates = {"profile": role, "provider": member.get("provider") or default_provider,
               "model": member.get("model") or "auto", "alias": member.get("alias") or "DEFAULT"}
    if profile:
        original = " ".join((profile["responsibility"], profile["deliverable"], profile["activate"]))
        managed = generic or text in (original, (_ASSIGNED + " " + original)[:2000])
        if managed or (template and template["profile"] == role):
            persona = template["instructions"] if template else ""
            updates["instructions"] = _instructions(profile, persona=persona)
        avatar, color = _identity(role)
        previous = (member.get("avatar"), member.get("color"))
        replace_defaults = (managed or template is not None) and previous in AVATAR_PALETTE
        if avatar and (replace_defaults or not member.get("avatar")):
            updates["avatar"] = avatar
        if color and (replace_defaults or not re.fullmatch(r"#[0-9a-fA-F]{6}", member.get("color") or "")):
            updates["color"] = color
    return {k: v for k, v in updates.items() if v != member.get(k)}


def _configure_agents(room, revision):
    """Only a deliberate team analysis may revise existing room-local cards."""
    profiles = _between(room)["profiles"]
    store = room.store
    existing = list(room.d["members"])
    vacancies = dict.fromkeys(profiles)
    for key in _bound(room, profiles):
        vacancies.pop(key)
    default_provider = store.preferred_agent_provider()
    changed = []
    for mid in existing:
        updates = _profile_changes(store.members[mid], profiles, vacancies, default_provider)
        if not updates:
            continue
        local = isolate_member(room, mid)
        managed = room.d.get("managed_members", {})
        automatic = managed.get(local) == store.members[local]["version"]
        member = store.update_member(local, **updates)
        if automatic:
            managed[local] = member["version"]
        vacancies.pop(member["profile"], None)
        changed.append("@" + member["name"])
    before_fill = set(room.d["members"])
    ensure_team(store, room)
    total = len(room.d["members"])
    created = len(set(room.d["members"]) - before_fill)
    retired = len(before_fill - set(room.d["members"]))
    if changed or created or retired:
        room.d["permission"] = None
    room.d["agent_setup"] = dict(total=total, updated=len(changed), created=created,
                                 preserved=total - created - len(changed), retired=retired, revision=revision)
    if changed:
        room.event("Dekaz", "He actualizado las fichas de " + ", ".join(changed)[:4000] + ".",
                   team_change=True)


def _refresh_scope(config, analysis, *, new_goal):
    """Replace inferred work on a fresh scan. Keep explicit needs and private preferences."""
    old = config["brief"]
    new = deepcopy(old)
    new.update(target=config["target"], commit=analysis["commit"], limits=config["limits"],
               objective=analysis["objective"])
    inferred = set()
    partial = any(e.startswith("Inspección parcial ") for e in analysis["evidence"])
    for skill, item in old.get("work", {}).items():
        reason = item["reason"]
        automatic = reason.startswith("El objetivo solicitado requiere ") or (
            " · evidencia en " in reason and not partial)
        if automatic and item["deliverable"] == _profile(skill)["deliverable"]:
            inferred.add(skill)
    keep = set(old["needs"]) - inferred
    for key in old.get("require", ()):
        skills = set(config["profiles"][key]["skills"])
        if skills.isdisjoint(analysis["needs"]):
            keep.update(skills.intersection(old["needs"]))
    new["needs"] = list(dict.fromkeys([*analysis["needs"], *(k for k in old["needs"] if k in keep)]))
    new["work"] = {**analysis["work"], **{k: v for k, v in old.get("work", {}).items() if k in keep}}
    new["catalog"] = {**analysis["catalog"], **{k: v for k, v in old.get("catalog", {}).items()
                      if k in new["needs"] or k not in inferred or k in old.get("require", ())}}
    new["task_needs"] = (analysis["task_needs"] if new_goal or set(old["task_needs"]) - set(new["needs"])
                         else old["task_needs"])
    new["constraints"] = list(dict.fromkeys([*old["constraints"], *analysis["constraints"]]))
    new["tools"] = (list(dict.fromkeys([*old["tools"], *analysis["tools"]])) if partial or keep
                    else analysis["tools"])
    generated = ("Rama ", "Inspección ", "Recorrido por comprobar en ", "Hay cambios locales.",
                 "Manifiestos detectados ", "Documentación con ")
    new["evidence"] = list(dict.fromkeys([*analysis["evidence"],
                                        *(e for e in old["evidence"] if not e.startswith(generated))]))
    levels = ("low", "medium", "high")
    for field in ("risk", "complexity"):
        new[field] = (max(old[field], analysis[field], key=levels.index) if partial or keep
                      else analysis[field])
    return new


def reassess(room, objective="", *, capacity=None, configure_agents=False):
    """Refresh the project scope and honor an explicit approval of the computed minimum."""
    c = _between(room)
    _managed_cards(room, c["profiles"])
    old = c["brief"]
    snap = dispatch(room.root, "inspect", remote=room.d["remote"], target=c["target"])
    project = room.d.get("studio_project") or {}
    # A documentation-only integration moves main without implementing the Studio product.
    kind = project.get("kind") if project.get("path") == room.root else ""
    analysis = build_brief(room.root, old["project"], snap, c["target"], objective or old["objective"],
                           studio_kind=kind)
    brief = _refresh_scope(c, analysis, new_goal=bool(objective))
    if c["inspected"] != snap["commit"] or any(brief[k] != old[k] for k in ("needs", "objective", "risk", "complexity")):
        reason = "He actualizado los perfiles y la evaluación técnica del proyecto."
        try:
            _reconfigure(room, c, brief, snap, reason)
        except TeamBudgetError as exc:
            if type(capacity) is not int or capacity != exc.minimum:
                raise
            brief["budget"] = capacity
            _reconfigure(room, c, brief, snap, reason)
    if configure_agents:
        _configure_agents(room, snap["commit"])
    else:
        ensure_team(room.store, room)
    room.d.update(managed_team=True, team_scan=snap["commit"])
    if kind == "scaffold":
        room.d["studio_documentation_only"] = _documentation_goal(brief["objective"])
    room.save()
    result = describe_team(room)
    if configure_agents:
        result["agent_setup"] = room.d["agent_setup"]
    return result


def refresh_if_changed(room, *, _snapshot=None):
    """Rescan a managed project at task boundaries, once per target revision. Skip quietly if paused or busy."""
    if not room.d.get("managed_team"):
        return
    status, state = _snapshot or room.state()
    if team_busy(room, status):
        return
    current = state["config"]
    head = _git(room.root, "rev-parse", "refs/heads/" + current["target"]).decode("ascii").strip()
    brief = current["brief"]
    changed = head != (room.d.get("team_scan") or brief.get("commit"))
    # Repair rooms scanned by older versions even when main has not moved again.
    repair = (not changed and "studio_documentation_only" not in room.d and "docs" in brief["task_needs"]
              and needs_studio_implementation(room, head)
              and studio_implementation(brief["objective"]) not in set(brief["needs"]) | set(brief.get("exclude", ())))
    if changed or repair:
        try:
            reassess(room)
        except TeamBudgetError as exc:
            room.d["team_scan"] = head
            if (room.d.get("studio_project") or {}).get("kind") == "scaffold":
                room.d["studio_documentation_only"] = _documentation_goal(brief["objective"])
            room.event("Dekaz", f"El equipo actual sigue disponible. El nuevo alcance requiere {exc.minimum} "
                       f"unidades de planificación y el límite actual es {exc.budget}. Abre Analizar equipo para decidir.",
                       key="team-capacity-" + digest([room.id, head, exc.budget, exc.minimum]),
                       team_change=True)
            ensure_team(room.store, room)
    else:
        ensure_team(room.store, room, _snapshot=(status, state))


def apply_pending(room):
    """Apply justified persistent specialists between tasks. Never silently reprice a project."""
    pending = [x for x in room.d.get("specialists", []) if x.get("persistent")
               and x["state"] == "done" and x.get("admission") != "active"]
    if not pending:
        return []
    c = _between(room)
    snap = dispatch(room.root, "inspect", remote=room.d["remote"], target=c["target"])
    brief = deepcopy(c["brief"])
    brief.update(target=c["target"], commit=snap["commit"], limits=c["limits"])
    roles = []
    for request in pending:
        key = request["profile"]
        if key in c["profiles"]:
            roles.append(key)
            continue
        if key in brief.get("exclude", []):
            request["admission"] = "excluded"
            continue
        if key in roles:
            continue
        # Private messages, provider settings, names and prompts never enter the shared Git state.
        template = _profile(key)
        if key not in CATALOG:
            brief.setdefault("catalog", {}).setdefault(key, template)
        if key not in brief["needs"]:
            brief["needs"].append(key)
        brief.setdefault("work", {})[key] = dict(
            reason=f"Consulta técnica registrada en {request['sha'][:10]} sobre {template['name']}.",
            deliverable=template["deliverable"])
        roles.append(key)
    if set(roles) - set(c["profiles"]):
        brief["require"] = list(dict.fromkeys([*brief.get("require", []), *roles]))
        try:
            _reconfigure(room, c, brief, snap, "He incorporado los perfiles con trabajo posterior confirmado.")
        except ValueError as exc:
            for x in pending:
                x["admission"] = "pending"
            room.event("Dekaz", "Incorporación pendiente. " + str(exc)[:220],
                       key="pending-team-" + digest([room.id, roles, c["cost"], c["brief"]["budget"]]))
            return []
    ensure_team(room.store, room)
    for x in pending:
        if x["profile"] in roles:
            x["admission"] = "active"
    room.save()
    return list(dict.fromkeys(roles))
