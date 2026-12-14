"""Automatic per-agent & per-task model router and token/cost optimizer.

Uses project evidence and the current assignment to choose a model, context window,
reasoning effort and completion limit without an extra model call.
"""
import re

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
NVIDIA_SUPER_MODEL = "nvidia/nemotron-3-super-120b-a12b"
# NVIDIA can still list this expired deployment in Hermes' static inventory.
# Keep the ID recognizable for explicit pins and persisted worker profiles.
NVIDIA_RETIRED_MODELS = frozenset({NVIDIA_SUPER_MODEL})
NVIDIA_NANO_MODEL = "nvidia/nemotron-3-nano-30b-a3b"
NVIDIA_NANO_OMNI_MODEL = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
_NVIDIA_CHAT_MODELS = (
    NVIDIA_DEFAULT_MODEL, NVIDIA_NANO_MODEL, NVIDIA_NANO_OMNI_MODEL,
    "nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-lightning-30b-a3b",
)

ROLE_POLICIES = {
    "frontend": {
        "title": "Frontend & UX",
        "base_tier": "mini",
        "mission": (
            "Tu función es diseñar e implementar interfaces limpias, CSS moderno, componentes "
            "responsivos y experiencia de usuario fluida. Ve directo a la solución visual o de código UI."
        ),
    },
    "ux": {
        "title": "Diseño UX/UI",
        "base_tier": "mini",
        "mission": (
            "Tu función es optimizar flujos de usuario, jerarquía visual y accesibilidad con criterios concretos."
        ),
    },
    "backend": {
        "title": "Backend & Servicios",
        "base_tier": "mini",
        "mission": (
            "Tu función es implementar lógica de negocio, APIs, persistencia y validaciones robustas con el "
            "mínimo código necesario y sin efectos colaterales."
        ),
    },
    "data": {
        "title": "Datos & Esquemas",
        "base_tier": "mini",
        "mission": (
            "Tu función es asegurar integridad de datos, consultas SQLite/SQL eficientes y transformaciones limpias."
        ),
    },
    "systems": {
        "title": "Sistemas & Automatización",
        "base_tier": "mini",
        "mission": (
            "Tu función es cuidar subprocesos, concurrencia, recuperación ante fallos y portabilidad en el sistema."
        ),
    },
    "review": {
        "title": "Revisión QA Independiente",
        "base_tier": "mini",
        "mission": (
            "Tu función es auditar cambios con rigor crítico, cazar bugs, regresiones y casos límite antes de aprobar."
        ),
    },
    "security": {
        "title": "Seguridad & Criptografía",
        "base_tier": "reasoning",
        "mission": (
            "Tu función es detectar fugas de secretos, inyecciones, permisos excesivos y riesgos de frontera."
        ),
    },
    "architecture": {
        "title": "Arquitectura de Software",
        "base_tier": "reasoning",
        "mission": (
            "Tu función es definir contratos limpios entre módulos, desacoplar responsabilidades y evitar deuda técnica."
        ),
    },
    "performance": {
        "title": "Rendimiento & Optimización",
        "base_tier": "mini",
        "mission": (
            "Tu función es eliminar cuellos de botella, reducir latencia, llamadas redundantes y consumo de memoria/tokens."
        ),
    },
    "product": {
        "title": "Producto & Coordinación",
        "base_tier": "nano",
        "mission": (
            "Tu función es sintetizar objetivos en requisitos breves, priorizar con foco y coordinar al equipo sin rodeos."
        ),
    },
    "docs": {
        "title": "Documentación Técnica",
        "base_tier": "nano",
        "mission": (
            "Tu función es redactar guías concisas, ejemplos exactos y pasos reproducibles sin relleno."
        ),
    },
    "invitado": {
        "title": "Colaborador Invitado",
        "base_tier": "nano",
        "mission": "Tu función es aportar ideas rápidas, concisas y prácticas a la conversación.",
    },
}

TOKEN_SAVING_RULES = (
    "Reglas estrictas de eficiencia de tokens: "
    "1) Ve directo al grano, sin saludos repetitivos ni resúmenes de lo que el usuario ya sabe. "
    "2) Limita tu respuesta a lo esencial (normalmente 60-180 palabras en charla, salvo que pidan código detallado). "
    "3) Si muestras código en conversación, enseña solo el fragmento relevante, nunca archivos enteros sin cambios. "
    "4) Solo menciona a otro compañero con @Nombre cuando realmente falte su especialidad."
)

# Prices in USD per 1,000,000 tokens: (input_usd, cached_input_usd, output_usd)
MODEL_PRICING_PER_1M = {
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
    "gpt-6.2-astra": (8.00, 0.40, 40.00),
    "gpt-5-nano": (0.05, 0.005, 0.40),
    "gpt-4.1-nano": (0.10, 0.025, 0.40),
    "gpt-5-mini": (0.25, 0.025, 2.00),
    "gpt-4.1-mini": (0.40, 0.10, 1.60),
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "o4-mini": (1.10, 0.275, 4.40),
    "o3-mini": (1.10, 0.55, 4.40),
    "gpt-5": (1.25, 0.125, 10.00),
    "gpt-4.1": (2.00, 0.50, 8.00),
    "gpt-4o": (2.50, 1.25, 10.00),
    "deepseek-chat": (0.27, 0.07, 1.10),
    "deepseek-reasoner": (0.55, 0.14, 2.19),
    "claude-3-5-haiku-latest": (0.80, 0.08, 4.00),
    "claude-3-7-sonnet-latest": (3.00, 0.30, 15.00),
}

# Ordered fallbacks for accounts that lack access to a preferred model.
PROVIDER_TIER_MODELS = {
    "nvidia": {
        "nano": [NVIDIA_NANO_MODEL],
        "discovery": [NVIDIA_DEFAULT_MODEL],
        "worker": [NVIDIA_DEFAULT_MODEL],
        "mini": [NVIDIA_DEFAULT_MODEL],
        "reasoning": [NVIDIA_DEFAULT_MODEL],
        "flagship": [NVIDIA_DEFAULT_MODEL],
    },
    "openai": {
        "nano": ["gpt-6-luna", "gpt-5-nano", "gpt-5-mini"],
        "worker": ["gpt-6-luna", "gpt-5-mini", "gpt-6.2-sol"],
        "mini": ["gpt-6.2-sol", "gpt-6-luna", "gpt-5-mini"],
        "reasoning": ["gpt-6.2-astra", "gpt-5"],
        "flagship": ["gpt-6.2-astra", "gpt-5"],
    },
    "deepseek": {
        "nano": ["deepseek-chat"],
        "mini": ["deepseek-chat"],
        "reasoning": ["deepseek-reasoner", "deepseek-chat"],
        "flagship": ["deepseek-chat"],
    },
    "gemini": {
        "nano": ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"],
        "mini": ["gemini-2.5-flash", "gemini-2.0-flash"],
        "reasoning": ["gemini-2.5-flash", "gemini-2.5-pro"],
        "flagship": ["gemini-2.5-pro", "gemini-2.5-flash"],
    },
    "groq": {
        "nano": ["llama-3.1-8b-instant", "llama-3.3-70b-versatile"],
        "mini": ["llama-3.3-70b-versatile", "qwen/qwen3-32b"],
        "reasoning": ["qwen/qwen3-32b", "llama-3.3-70b-versatile"],
        "flagship": ["llama-3.3-70b-versatile"],
    },
    "anthropic": {
        "nano": ["claude-3-5-haiku-latest"],
        "mini": ["claude-3-5-haiku-latest"],
        "reasoning": ["claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"],
        "flagship": ["claude-3-7-sonnet-latest"],
    },
    "openrouter": {
        "discovery": [
            "google/gemma-4-31b-it:free",
            "google/gemma-4-26b-a4b-it:free",
            "meta/muse-ember-1.1:free",
            "openrouter/free",
        ],
        "nano": [
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "meta/muse-ember-1.1:free",
            "particle-ai/particle-1:free",
            "google/gemma-4-26b-a4b-it:free",
            "openrouter/free",
        ],
        "worker": [
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "meta/muse-ember-1.1:free",
            "particle-ai/particle-1:free",
            "google/gemma-4-26b-a4b-it:free",
            "openrouter/free",
        ],
        "mini": [
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "meta/muse-ember-1.1:free",
            "google/gemma-4-31b-it:free",
            "openrouter/free",
        ],
        "reasoning": [
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "recursive/flint-v1.1:free",
            "google/gemma-4-31b-it:free",
            "openrouter/free",
        ],
        "flagship": [
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "google/gemma-4-31b-it:free",
            "openrouter/free",
        ],
    },
}

_DEEP_REASONING_RE = re.compile(
    r"(?i)\b(?:arquitectura|vulnerabilidad|seguridad|race\s*condition|concurrencia|deadlock|"
    r"complejidad|algoritm\w*|auditor[ií]a|regresi[oó]n\s+cr[ií]tica|fuga\s+de\s+memoria|"
    r"refactor\w+\s+complet\w+|diseñ\w+\s+complet\w+|por\s+qu[eé]\s+falla|bug\s+dif[ií]cil)\b"
)
_TECH_CODE_RE = re.compile(
    r"(?i)(?:```|#[a-z0-9_./-]+\.[a-z0-9]{1,8}|\b(?:def|class|function|async|await|import|"
    r"return|select|insert|update|sql|sqlite|json|diff|commit|git|css|html|api|endpoint|"
    r"traceback|exception|valueerror|typeerror|test|unittest|pytest|implementa\w*|programa\w*|"
    r"corrige|arregla|optimiza|valida\w*|revisa\w*)\b)"
)


def is_nvidia_nemotron_model(model):
    """Direct NVIDIA model IDs exclude OpenRouter variants such as :free."""
    return isinstance(model, str) and bool(re.fullmatch(r"nvidia/[a-z0-9._-]*nemotron[a-z0-9._-]*", model))


_NVIDIA_NON_CHAT = re.compile(
    r"(?:^|[-._/])(?:embed\w*|rerank\w*|retriev\w*|asr|tts|speech|transcrib\w*|"
    r"diar\w*|ocr|parse\w*|reward\w*|guard\w*|safety|classif\w*|base|tokeniz\w*)(?:$|[-._])"
)
_NVIDIA_CHAT_LABEL = re.compile(r"(?:^|[-._/])(?:chat|instruct)(?:$|[-._])")


def is_nemotron_chat_model(model):
    """NVIDIA serves both chat and task-specific Nemotron models in the same inventory."""
    if not is_nvidia_nemotron_model(model) or model in NVIDIA_RETIRED_MODELS:
        return False
    return model in _NVIDIA_CHAT_MODELS or bool(
        _NVIDIA_CHAT_LABEL.search(model) and not _NVIDIA_NON_CHAT.search(model)
    )


def select_nemotron_model(available, preferred_model=None, *, automatic=True):
    """Resolve a fixed or automatic route strictly within the advertised chat inventory."""
    catalog = {model for model in available if is_nemotron_chat_model(model)}
    if preferred_model in catalog:
        return preferred_model
    if not automatic:
        return None
    if preferred_model in (NVIDIA_NANO_MODEL, NVIDIA_NANO_OMNI_MODEL):
        ranked = (NVIDIA_NANO_MODEL, NVIDIA_NANO_OMNI_MODEL, *_NVIDIA_CHAT_MODELS)
    else:
        ranked = _NVIDIA_CHAT_MODELS
    for model in ranked:
        if model in catalog:
            return model
    return min(catalog, default=None)


def master_model_for(provider):
    """Return the flagship architect model for MASTER IA in the selected studio mode."""
    p = (provider or "openai").strip().lower()
    if p in ("openrouter", "free"):
        return PROVIDER_TIER_MODELS["openrouter"]["flagship"][0]
    tier_map = PROVIDER_TIER_MODELS.get(p) or PROVIDER_TIER_MODELS["openai"]
    return (tier_map.get("flagship") or ["gpt-6.2-astra"])[0]


def uses_max_completion_tokens(provider, model):
    if provider != "openai":
        return False
    m = (model or "").lower()
    return m.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))


def supports_reasoning_effort(provider, model):
    if provider != "openai":
        return False
    m = (model or "").lower()
    return m.startswith(("gpt-5", "gpt-6", "o3", "o4"))


def estimate_cost_usd(model, prompt_tokens=0, completion_tokens=0, cached_tokens=0, total_tokens=0):
    if not model:
        return 0.0
    low = model.lower()
    if low.endswith(":free") or low == "openrouter/free":
        return 0.0
    rates = None
    for prefix, val in sorted(MODEL_PRICING_PER_1M.items(), key=lambda x: -len(x[0])):
        if low == prefix or low.startswith(prefix + "-"):
            rates = val
            break
    if not rates:
        return 0.0
    in_rate, cache_rate, out_rate = rates
    if prompt_tokens == 0 and completion_tokens == 0 and total_tokens > 0:
        prompt_tokens = int(total_tokens * 0.78)
        completion_tokens = total_tokens - prompt_tokens
    uncached_in = max(0, int(prompt_tokens) - int(cached_tokens))
    cached_in = max(0, int(cached_tokens))
    out_tok = max(0, int(completion_tokens))
    return round((uncached_in * in_rate + cached_in * cache_rate + out_tok * out_rate) / 1_000_000.0, 6)


def role_policy(profile):
    return ROLE_POLICIES.get(
        profile,
        {
            "title": profile.capitalize() if profile else "Especialista",
            "base_tier": "mini",
            "mission": f"Actúa como especialista responsable del área «{profile}» con respuestas claras y verificables.",
        },
    )


def consultation_output_cap(provider, step, candidate_count=0):
    if provider in ("openai", "nvidia") and candidate_count > 1:
        return (1050, 2000, 1200)[min(2, step)]
    caps = (430, 2000, 850) if provider in ("openai", "nvidia") else (320, 650, 400)
    return caps[min(2, step)]


_HIGH_IMPACT = {"security", "architecture", "identidad-y-acceso", "pagos", "webhooks",
                "transacciones-sqlite", "concurrencia", "migraciones"}
_SCOPED_FINDINGS = {"timeout", "docstring", "mutable-default"}


def bound_free_turn(route, history, phase):
    """Keep up to three free candidates and four switches throughout one assignment."""
    used = []
    successful, failed = set(), set()
    previous, switches = None, 0
    for run in history.values():
        if run.get("provider") != "openrouter":
            continue
        for attempt in run.get("candidate_attempts") or []:
            name = attempt.get("candidate") or attempt.get("model")
            if not name:
                continue
            switches += int(previous is not None and previous != name)
            previous = name
            if name not in used:
                used.append(name)
            if run.get("phase") == phase:
                if attempt.get("status") == "stop" and run.get("state") == "applied":
                    successful.add(name)
                else:
                    failed.add(name)
    if route["auto"] and route["primary_model"] in failed - successful:
        route["primary_model"] = next((m for m in route["candidates"] if m in successful or m not in failed),
                                      route["primary_model"])
    limits = {"candidate_limit": 1 if len(used) == 2 or switches >= 3 else 2}
    if switches >= 4:
        limits["allowed_models"] = [previous]
    elif len(used) >= 3:
        limits["allowed_models"] = used
    allowed = limits.get("allowed_models")
    if allowed and route["primary_model"] not in allowed:
        route["primary_model"] = next((name for name in route["candidates"] if name in allowed), allowed[-1])
    return limits


def select_route(
    *,
    provider,
    requested_model="auto",
    profile="backend",
    phase=None,
    consult_step=None,
    candidate_count=0,
    user_text="",
    has_attachments=False,
    source_len=0,
    diff_len=0,
    rejections=0,
    project_complexity="low",
    project_risk="medium",
    task_needs=(),
    finding_rule=None,
    limit_output=1800,
    has_work_spec=False,
    paperclip_worker=False,
    work_spec_risk="normal",
):
    """Decide model tier, candidate models, history window, completion cap and reasoning effort."""
    pol = role_policy(profile)
    is_auto = not requested_model or requested_model.strip().lower() in ("auto", "smart")
    txt = (user_text or "").strip()
    scoped = finding_rule in _SCOPED_FINDINGS
    advanced = (
        bool(_HIGH_IMPACT.intersection((*task_needs, profile)))
        or bool(_DEEP_REASONING_RE.search(txt))
        or rejections > 0 or len(task_needs) > 1 or diff_len > 6500
        or not scoped and (project_complexity == "high" or project_risk == "high" or source_len > 16000)
    )
    eff_provider = "openrouter" if provider == "free" else provider
    requested = str(requested_model or "").strip().lower()
    free_model = requested.endswith(":free") or requested == "openrouter/free"
    direct_nemotron = is_nvidia_nemotron_model(requested)
    if ((eff_provider == "nvidia" and not direct_nemotron)
            or paperclip_worker and ((eff_provider == "openai" and (free_model or direct_nemotron)) or
                                     (eff_provider == "openrouter" and not free_model))):
        is_auto = True
    is_cascade_provider = eff_provider in ("openai", "openrouter", "nvidia")
    project_aware = eff_provider in ("openai", "nvidia")

    # 1. Determine functional tier & token budget
    if consult_step is not None:
        if consult_step == 0:
            tier, effort, hist, reason = "nano", "minimal", 3, "Auto · coordinación"
        elif consult_step == 1:
            tier, effort, hist, reason = ("reasoning", "medium", 5, "Auto · análisis técnico complejo") if (
                is_cascade_provider and advanced
            ) else ("mini", "low", 4, "Auto · análisis de evidencias")
        else:
            tier, effort, hist, reason = ("mini", "low", 5, "Auto · síntesis del análisis") if (
                is_cascade_provider and advanced
            ) else ("nano", "minimal", 5, "Auto · síntesis breve")
        if project_aware and candidate_count > 1:
            if consult_step == 1 and (advanced or project_risk == "high" or project_complexity == "high"):
                tier, effort, reason = "reasoning", "medium", "Auto · revisión de prioridades y riesgos"
            else:
                tier, effort, reason = "mini", "low", "Auto · comparación de mejoras"
        cap = consultation_output_cap(provider, consult_step, candidate_count)
    elif (eff_provider == "nvidia" and phase in ("discovery", "advice", "execute", "verify")
          and (advanced or work_spec_risk == "high")):
        # A difficult assignment keeps its model across discovery, implementation and QA.
        tier, effort, reason = "reasoning", "medium", "Nemotron Ultra para análisis complejo o de alto riesgo"
        cap, hist = {"discovery": (2400, 4), "advice": (2400, 4),
                     "execute": (4096, 8), "verify": (2400, 10)}[phase]
    elif phase == "execute":
        # A scoped first patch uses a worker. High-risk changes need a stronger first pass.
        if (has_work_spec or paperclip_worker) and is_cascade_provider:
            if rejections == 0 and (work_spec_risk == "high" or profile in ("architecture", "security")):
                tier, cap, effort, hist, reason = "reasoning", 4000, "medium", 8, "Arquitectura o cambio de alto riesgo"
            elif rejections == 0:
                tier, cap, effort, hist, reason = "worker", 3200, "low", 4, "Cascada · 1er intento rápido guiado"
            elif rejections == 1:
                tier, cap, effort, hist, reason = "mini", 4096, "medium", 8, "Cascada · escalado tras fallo previo"
            else:
                tier, cap, effort, hist, reason = "flagship", 4096, "medium", 12, "Cascada · rescate flagship tras 2 fallos"
        else:
            complex_edit = advanced if project_aware else rejections > 0 or source_len > 16000
            if complex_edit:
                tier, cap, effort, hist, reason = "flagship", 4096, "medium", 14, "Auto · entrega compleja"
            else:
                tier, cap, effort, hist, reason = "mini", 3000, "low", 10, "Auto · edición código"
    elif phase == "verify":
        # QA Risk Semaphore (identical across OpenAI GPT-6 & OpenRouter :free):
        # normal -> fast worker; high (or post-rejection) -> mini / reasoning flagship.
        is_high_risk = str(work_spec_risk or "normal").lower() == "high"
        if paperclip_worker and is_cascade_provider:
            if is_high_risk or rejections > 0 or diff_len > 4500 or profile in ("security", "architecture"):
                if (is_high_risk and (profile in ("security", "architecture") or diff_len > 6500)) or rejections > 1:
                    tier, cap, effort, hist, reason = "reasoning", 2400, "medium", 10, "Semáforo QA · riesgo crítico"
                else:
                    tier, cap, effort, hist, reason = "mini", 2000, "medium", 10, "Semáforo QA · riesgo alto"
            else:
                tier, cap, effort, hist, reason = "worker", 1500, "low", 6, "Semáforo QA · riesgo normal"
        else:
            complex_review = advanced if project_aware else diff_len > 2800 or rejections > 0 or profile in ("security", "architecture")
            if complex_review:
                tier, cap, effort, hist, reason = "reasoning", 2200, "medium", 10, "Auto · auditoría QA"
            else:
                tier, cap, effort, hist, reason = "mini", 1500, "low", 8, "Auto · revisión diff"
    elif phase == "discovery" and eff_provider in ("openrouter", "nvidia"):
        tier, cap, effort, hist, reason = "discovery", 1600, "low", 3, "Diagnóstico breve con evidencia y propuesta JSON"
    elif phase in ("advice", "discovery") and is_cascade_provider:
        if paperclip_worker and advanced and profile in ("architecture", "security", "review"):
            tier, cap, effort, hist, reason = "reasoning", 2400, "medium", 4, "Análisis especializado de alto impacto"
        elif paperclip_worker:
            tier, cap, effort, hist, reason = "worker", 1200, "low", 0, "Auto · conversación/consulta rápida"
        elif advanced:
            tier, cap, effort, hist, reason = "reasoning", 2400, "medium", 0, "Auto · diagnóstico especializado"
        else:
            tier, cap, effort, hist, reason = "mini", 1500, "low", 0, "Auto · consulta técnica"
    else:
        deep = bool(_DEEP_REASONING_RE.search(txt)) or txt.count("```") >= 2 or len(txt) > 1100
        tech = has_attachments or bool(_TECH_CODE_RE.search(txt)) or len(txt) > 220

        if deep:
            if profile in ("review", "security", "architecture", "performance"):
                tier, cap, effort, hist, reason = "reasoning", 1600, "medium", 14, "Auto · razonamiento profundo"
            elif has_attachments and len(txt) > 500:
                tier, cap, effort, hist, reason = "flagship", 1800, "medium", 16, "Auto · diseño complejo"
            else:
                tier, cap, effort, hist, reason = "mini", 1300, "low", 12, "Auto · análisis técnico"
        elif tech:
            if pol["base_tier"] == "nano" and not has_attachments:
                tier, cap, effort, hist, reason = "nano", 700, "minimal", 8, "Auto · síntesis rápida"
            else:
                tier, cap, effort, hist, reason = ("worker" if (paperclip_worker and is_cascade_provider) else "mini"), 1100, "low", 10, "Auto · tarea técnica"
        else:
            # Short, conversational, greeting, status check, or coordination
            tier, cap, effort, hist, reason = ("worker" if (paperclip_worker and eff_provider in ("openai", "openrouter")) else "nano"), 550, "minimal", 6, "Auto · charla ligera"

    # Reasoning and visible text share the response allowance. Leave room for
    # the patch on small budgets instead of raising the user's output ceiling.
    max_tokens = min(cap, int(limit_output))
    if effort == "medium" and (phase == "execute" and max_tokens * 2 < cap
                              or (phase in ("verify", "advice") or consult_step is not None) and max_tokens < cap):
        effort = "low"

    # 2. Resolve concrete model list
    if not is_auto:
        chosen = requested_model.strip()
        candidates = [chosen]
        reason = "Modelo fijo"
    else:
        tier_map = PROVIDER_TIER_MODELS.get(eff_provider, {})
        candidates = list(tier_map.get(tier) or [requested_model or "auto"])

    return {
        "auto": is_auto,
        "tier": tier,
        "reason": reason,
        "primary_model": candidates[0],
        "candidates": candidates,
        "max_tokens": max_tokens,
        "reasoning_effort": effort,
        "history_limit": hist,
        "role_title": pol["title"],
        "role_mission": pol["mission"],
    }
