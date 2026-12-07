"""Automatic per-agent & per-task model router and token/cost optimizer.

Zero extra LLM calls: classifies complexity deterministically in <1ms using agent role,
workflow phase, attachments, diff size and prompt signals, choosing the cheapest capable
model tier, context window slice, reasoning effort and completion cap.
"""
import re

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

# Ordered fallback chains per provider & tier so Tier-1/Tier-N accounts always succeed
PROVIDER_TIER_MODELS = {
    "openai": {
        "nano": ["gpt-5-nano", "gpt-4.1-nano", "gpt-4o-mini"],
        "mini": ["gpt-5-mini", "gpt-4.1-mini", "gpt-4o-mini"],
        "reasoning": ["o4-mini", "gpt-5-mini", "o3-mini", "gpt-4.1"],
        "flagship": ["gpt-5", "gpt-4.1", "gpt-4o"],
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
        "nano": ["google/gemma-3-27b-it:free", "openrouter/free"],
        "mini": ["qwen/qwen3-coder:free", "meta-llama/llama-3.3-70b-instruct:free", "openrouter/free"],
        "reasoning": ["deepseek/deepseek-r1-0528:free", "qwen/qwen3-coder:free", "openrouter/free"],
        "flagship": ["qwen/qwen3-coder:free", "meta-llama/llama-3.3-70b-instruct:free", "openrouter/free"],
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


def uses_max_completion_tokens(provider, model):
    if provider != "openai":
        return False
    m = (model or "").lower()
    return m.startswith(("gpt-5", "o1", "o3", "o4"))


def supports_reasoning_effort(provider, model):
    if provider != "openai":
        return False
    m = (model or "").lower()
    return m.startswith(("gpt-5", "o3", "o4"))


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


def select_route(
    *,
    provider,
    requested_model="auto",
    profile="backend",
    phase=None,
    consult_step=None,
    user_text="",
    has_attachments=False,
    source_len=0,
    diff_len=0,
    rejections=0,
    hop=0,
    limit_output=1800,
):
    """Decide model tier, candidate models, history window, completion cap and reasoning effort."""
    pol = role_policy(profile)
    is_auto = not requested_model or requested_model.strip().lower() in ("auto", "smart")

    # 1. Determine functional tier & token budget
    if consult_step is not None:
        if consult_step == 0:
            tier, cap, effort, hist, reason = "nano", 320, "minimal", 3, "Auto · coordinación"
        elif consult_step == 1:
            tier, cap, effort, hist, reason = "mini", 650, "low", 4, "Auto · inspección código"
        else:
            tier, cap, effort, hist, reason = "nano", 400, "minimal", 5, "Auto · síntesis breve"
    elif phase == "execute":
        if rejections > 0 or source_len > 16000:
            tier, cap, effort, hist, reason = "flagship", 4096, "medium", 14, "Auto · entrega compleja"
        else:
            tier, cap, effort, hist, reason = "mini", 3000, "low", 10, "Auto · edición código"
    elif phase == "verify":
        if diff_len > 2800 or rejections > 0 or profile in ("security", "architecture"):
            tier, cap, effort, hist, reason = "reasoning", 2200, "medium", 10, "Auto · auditoría QA"
        else:
            tier, cap, effort, hist, reason = "mini", 1500, "low", 8, "Auto · revisión diff"
    else:
        txt = (user_text or "").strip()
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
                tier, cap, effort, hist, reason = "mini", 1100, "low", 10, "Auto · tarea técnica"
        else:
            # Short, conversational, greeting, status check, or coordination
            tier, cap, effort, hist, reason = "nano", 550, "minimal", 6, "Auto · charla ligera"

    # Keep enough headroom for GPT-5 / o-series reasoning tokens when effort >= medium
    if effort in ("medium", "high") and cap < 1400:
        cap = 1400
    max_tokens = min(max(256, cap), max(512, int(limit_output)))
    if phase in ("execute", "verify"):
        max_tokens = max(max_tokens, min(int(limit_output), cap))

    # 2. Resolve concrete model list
    if not is_auto:
        chosen = requested_model.strip()
        candidates = [chosen]
        reason = "Modelo fijo"
    else:
        tier_map = PROVIDER_TIER_MODELS.get(provider, {})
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
