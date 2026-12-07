"""Selección reproducible a partir de necesidades constatadas por Dekaz."""

from copy import deepcopy


class TeamBudgetError(ValueError):
    """The available profiles cover the project above its planning capacity."""

    def __init__(self, budget, minimum):
        self.budget = budget
        self.minimum = minimum
        super().__init__(f"Presupuesto insuficiente ({budget}). Coste mínimo viable: {minimum}.")


def _specialist(name, skills, reason, responsibility, deliverable, activate, cost=2):
    return dict(name=name, skills=skills.split(), reason=reason,
                responsibility=responsibility, deliverable=deliverable,
                activate=activate, phases=["define", "execute", "close"],
                cost=cost, tools=[])


CATALOG = {
    "product": _specialist("Producto", "product", "Hay que concretar el alcance funcional.",
                           "Contrastar necesidades y priorizar requisitos.",
                           "Requisitos trazables con criterios de aceptación.",
                           "Al resolver una decisión de producto.", 1),
    "backend": _specialist("Backend", "backend", "La lógica de servicio requiere cambios.",
                           "Modificar el servicio y comprobar sus contratos.",
                           "Cambio de servicio con pruebas.", "Al cambiar una API o su lógica."),
    "frontend": _specialist("Frontend", "frontend", "Hay trabajo en el cliente web.",
                            "Implementar la vista y sus estados.", "Interfaz web probada.",
                            "Al modificar la aplicación web."),
    "mobile": _specialist("Desarrollo móvil", "mobile", "El cambio afecta a la aplicación móvil.",
                          "Adaptar el comportamiento a la plataforma.", "Cambio móvil probado.",
                          "Cuando se toque el cliente móvil."),
    "game": _specialist("Programación de videojuegos", "game", "Hay que modificar la simulación o el juego.",
                        "Implementar y probar la mecánica.", "Mecánica verificable en una escena.",
                        "Al modificar mecánicas o el motor."),
    "systems": _specialist("Sistemas y automatización", "systems automation",
                           "El alcance incluye procesos operativos o su automatización.",
                           "Automatizar el proceso y prever la recuperación.",
                           "Procedimiento reproducible con prueba de recuperación.",
                           "Cuando cambien el entorno o las automatizaciones."),
    "ux": _specialist("UX/UI", "ux", "El flujo de interacción requiere una decisión de diseño.",
                      "Definir navegación, estados y accesibilidad.", "Flujo y criterios de usabilidad.",
                      "Al cambiar la interacción con el usuario."),
    "graphics": _specialist("Diseño gráfico", "graphics", "Se necesitan recursos visuales originales.",
                            "Crear los recursos visuales especificados.", "Recursos exportados y sus fuentes.",
                            "Solo cuando se pidan recursos gráficos."),
    "performance": _specialist("Rendimiento", "performance", "El objetivo incluye una métrica de rendimiento.",
                               "Medir la referencia y optimizar el cuello de botella.",
                               "Mediciones comparables antes y después.", "Al trabajar sobre esa métrica."),
    "data": _specialist("Datos", "data", "El cambio afecta a la transformación o integridad de datos.",
                        "Validar entradas y salidas.", "Transformación probada con datos de muestra.",
                        "Al cambiar esquemas, consultas o transformaciones."),
    "security": _specialist("Seguridad", "security", "Se ha identificado un riesgo de seguridad concreto.",
                            "Corregir el riesgo y comprobar el control.", "Corrección y prueba de regresión.",
                            "Al tratar el riesgo identificado.", 3),
    "docs": _specialist("Documentación", "docs", "Hace falta actualizar la guía de uso.",
                        "Documentar y reproducir los pasos.", "Guía con ejemplos comprobados.",
                        "Al modificar la documentación.", 1),
    "architecture": _specialist("Arquitectura", "architecture", "Hay una decisión entre componentes.",
                                "Evaluar las alternativas y sus límites.", "Decisión técnica justificada.",
                                "Cuando se modifiquen los límites entre componentes.", 3),
    "review": dict(name="Revisión técnica", skills=["review"], phases=["define", "verify", "close"],
                   reason="La entrega requiere una comprobación independiente.",
                   responsibility="Acordar criterios, verificar la versión exacta y comprobar su integración.",
                   deliverable="Criterios, dictamen con pruebas y evidencia de integración.",
                   activate="Al definir, revisar o cerrar la mejora.", cost=1, tools=[]),
}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _items(obj, key, *, required=False):
    values = obj.get(key, None if required else [])
    if (not isinstance(values, list) or (required and not values)
            or not all(map(_text, values)) or len(values) != len(set(values))):
        raise ValueError(f"{key} debe ser una lista de textos distintos"
                         + (" y no puede estar vacía." if required else "."))
    return set(values)


def validate_profile(key, profile):
    if not _text(key) or not isinstance(profile, dict):
        raise ValueError("Cada perfil debe tener un identificador y una ficha.")
    for field in ("name", "reason", "responsibility", "deliverable", "activate"):
        if not _text(profile.get(field)):
            raise ValueError(f"Falta {field} en el perfil {key}.")
    if type(profile.get("cost")) is not int or profile["cost"] < 1:
        raise ValueError(f"El coste de {key} debe ser un entero positivo.")
    if _items(profile, "phases", required=True) - {"define", "execute", "verify", "close"}:
        raise ValueError(f"Fases no válidas para {key}.")
    if "skills" not in profile:
        raise ValueError(f"Falta skills en el perfil {key}.")
    _items(profile, "skills", required="execute" in profile["phases"])
    if "tools" not in profile:
        raise ValueError(f"Falta tools en el perfil {key}.")
    _items(profile, "tools")


def _covers(groups, initial, visits):
    """Explora coberturas por la necesidad con menos candidatos, sin depender del orden."""
    pending = [frozenset(initial)]
    seen = set()
    while pending:
        if not visits[0]:
            return
        visits[0] -= 1
        chosen = pending.pop()
        if chosen in seen:
            continue
        seen.add(chosen)
        missing = min((g for g in groups if chosen.isdisjoint(g)), key=len, default=None)
        if missing is None:
            yield chosen
        else:
            pending.extend(chosen | {k} for k in sorted(missing, reverse=True))


def select_team(brief: dict, profiles: dict | None = None) -> dict:
    """Minimiza primero el equipo y luego la activación. Un equipo fijado se conserva."""
    if not isinstance(brief, dict) or not all(_text(brief.get(k)) for k in ("project", "objective")):
        raise ValueError("Indica el proyecto y su objetivo.")
    _items(brief, "evidence", required=True)
    _items(brief, "constraints")
    tools = _items(brief, "tools")
    levels = {"low": "bajo", "medium": "medio", "high": "alto"}
    if any(brief.get(k) not in ("low", "medium", "high") for k in ("risk", "complexity")):
        raise ValueError("Indica risk y complexity como low, medium o high.")
    needs = _items(brief, "needs", required=True)
    task = _items(brief, "task_needs", required=True)
    if task - needs:
        raise ValueError("Competencias fuera del proyecto: " + ", ".join(sorted(task - needs)))
    verify = _items(brief, "verify_needs")
    prefer, exclude, require = (_items(brief, k) for k in ("prefer", "exclude", "require"))
    if (require | prefer) & exclude:
        raise ValueError("Preferencias incompatibles: " + ", ".join(sorted((require | prefer) & exclude)))
    budget = brief.get("budget")
    if "budget" in brief and (type(budget) is not int or budget < 1):
        raise ValueError("El presupuesto debe ser un entero positivo.")
    extra = brief.get("catalog", {})
    if not isinstance(extra, dict) or (profiles is not None and not isinstance(profiles, dict)):
        raise ValueError("El catálogo y los perfiles deben ser diccionarios.")
    pool = profiles if profiles is not None else {**CATALOG, **extra}
    blocked = {}
    graphic_only = set()
    for key, p in pool.items():
        validate_profile(key, p)
        if key == "graphics" or ("graphics" in p["skills"] and set(p["skills"]) <= {"graphics", "review"}):
            graphic_only.add(key)
        if key in exclude:
            blocked[key] = "excluido"
        elif absent := set(p["tools"]) - tools:
            blocked[key] = "faltan herramientas " + ", ".join(sorted(absent))
        elif "execute" in p["phases"] and not needs.intersection(p["skills"]) and "verify" not in p["phases"]:
            blocked[key] = "sin responsabilidad en el alcance"
        elif key in graphic_only and "graphics" not in needs:
            blocked[key] = "no se requieren recursos gráficos"
    eligible = set(pool) - blocked.keys()
    if require - eligible:
        raise ValueError("Perfiles obligatorios sin cobertura: " + ", ".join(
            f"{k} ({blocked.get(k, 'no disponible')})" for k in sorted(require - eligible)))

    # Equivalent optional executors cover the same groups. The cheaper one wins
    # every tie. Preserve preferred, mandatory, dual-role and already fixed identities.
    if profiles is None:
        representatives = {}
        for k in sorted(eligible - require - prefer, key=lambda k: (pool[k]["cost"], k)):
            p = pool[k]
            if "verify" not in p["phases"] and "execute" in p["phases"]:
                signature = (frozenset(p["skills"]), frozenset(p["phases"]), k in graphic_only)
                if signature in representatives:
                    eligible.remove(k)
                else:
                    representatives[signature] = k

    def supports(phase, candidates):
        return {k for k in candidates if phase in pool[k]["phases"]}

    def in_scope(scope):
        # Un especialista en reserva no asume definición o cierre por mera disponibilidad.
        return {k for k in eligible if (k not in graphic_only or "graphics" in scope)
                and ("execute" not in pool[k]["phases"] or scope.intersection(pool[k]["skills"])
                     or "verify" in pool[k]["phases"])}

    def cost(keys):
        return sum(pool[k]["cost"] for k in keys)

    def can_review(candidates):
        return {k for k in supports("verify", candidates) if verify.issubset(pool[k]["skills"])}

    active = in_scope(task)
    reviewers = can_review(active)
    if not reviewers:
        details = ", ".join(sorted(verify)) or "verify"
        gaps = [f"{k} ({why})" for k, why in blocked.items() if k in can_review({k})]
        raise ValueError(f"Falta revisión independiente con competencias de {details}. " + ", ".join(gaps))
    definers, closers = (supports(phase, active) for phase in ("define", "close"))
    if not definers or not closers:
        raise ValueError("Falta un perfil habilitado para " + ("define" if not definers else "close"))
    makers = {s: {k for k in supports("execute", eligible) if s in pool[k]["skills"]}
              for s in sorted(needs)}
    for skill, ids in makers.items():
        if not ids:
            detail = [f"{k} ({why})" for k, why in blocked.items() if skill in pool[k]["skills"]]
            raise ValueError(f"Falta ejecución para {skill}. " + ", ".join(detail))

    best = None
    min_cost = None
    # A deterministic work allowance keeps a user-defined catalogue from
    # enumerating an exponential number of combinations. Never truncate a team.
    visits = [20000]
    high = "high" in (brief["complexity"], brief["risk"])
    for reviewer in sorted(reviewers):
        if not visits[0]:
            break
        # El revisor de esta mejora nunca figura entre sus implementadores.
        jobs = [(makers[s] & active) - {reviewer} for s in sorted(task)]
        groups = [definers, closers, *jobs]
        for skill in sorted(needs):
            # Cada competencia ha de poder constituir por sí sola una tarea posterior.
            scope = in_scope({skill})
            options = makers[skill] & scope
            auditors = can_review(scope)
            for phase in ("define", "close"):
                choices = supports(phase, scope)
                if not choices:
                    raise ValueError(f"Falta un perfil para {phase} en una tarea de {skill}.")
                groups.append(choices)
            groups.extend([options, auditors])
            # La unión debe contener al menos dos perfiles diferentes.
            for common in options & auditors:
                groups.append((options | auditors) - {common})
        fixed = set(pool) if profiles is not None else require
        for team in _covers(groups, fixed | {reviewer}, visits):
            if best and len(team) > best[0][0]:
                continue
            total = cost(team)
            min_cost = total if min_cost is None else min(min_cost, total)
            if budget is not None and total > budget:
                continue
            for workers in _covers([g & team for g in jobs], set(), visits):
                for define in sorted(definers & team):
                    if not visits[0]:
                        break
                    for close in sorted(closers & team):
                        if not visits[0]:
                            break
                        visits[0] -= 1
                        live = workers | {reviewer, define, close}
                        score = (len(team), len(live), len(workers), -len(prefer & team),
                                 -len((prefer | require) & live),
                                 -len(task.intersection(pool[reviewer]["skills"])) if high else 0,
                                 total, cost(live), int(define != reviewer) + int(close != reviewer),
                                 sorted(team), reviewer, sorted(workers), define, close)
                        if best is None or score < best[0]:
                            plan = dict(define=define, execute=sorted(workers), verify=reviewer, close=close)
                            best = score, team, plan, live
    if best is None:
        if not visits[0]:
            raise ValueError("Búsqueda de equipo incompleta. Acota la tarea o las alternativas de perfiles.")
        if min_cost is not None:
            raise TeamBudgetError(budget, min_cost)
        raise ValueError("Falta un revisor independiente de quienes ejecutan la mejora.")
    _, team, plan, live = best
    selected = {k: deepcopy(pool[k]) for k in sorted(team)}
    if profiles is None:
        for profile in selected.values():
            profile["reason"] += " Contribuye al objetivo «" + brief["objective"].rstrip(".") + "»."
            if "verify" in profile["phases"]:
                profile["reason"] += (f" El riesgo es {levels[brief['risk']]} y "
                                      f"el nivel de complejidad es {levels[brief['complexity']]}.")
                if high:
                    profile["deliverable"] += " Incluir regresiones y casos adversos."
    warnings = [f"Preferencia {k} sin aplicar: {blocked.get(k, 'sin función necesaria o viable')}."
                for k in sorted(prefer - (team & eligible))]
    if not visits[0]:
        warnings.append("Se alcanzó el límite de búsqueda. El equipo cubre los requisitos, pero podría haber otras combinaciones.")
    return dict(profiles=selected, plan=plan, cost=cost(team), active_cost=cost(live), warnings=warnings)
