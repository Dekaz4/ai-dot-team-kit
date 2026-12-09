"""Automatic per-agent & per-task model router and token/cost optimizer.

Uses project evidence and the current assignment to choose a model, context window,
reasoning effort and completion limit without an extra model call.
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
    if provider == "openai" and candidate_count > 1:
        return (1050, 2000, 1200)[min(2, step)]
    caps = (430, 2000, 850) if provider == "openai" else (320, 650, 400)
    return caps[min(2, step)]


_HIGH_IMPACT = {"security", "architecture", "identidad-y-acceso", "pagos", "webhooks",
                "transacciones-sqlite", "concurrencia", "migraciones"}
_SCOPED_FINDINGS = {"timeout", "docstring", "mutable-default"}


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
    is_openai = provider == "openai"

    # 1. Determine functional tier & token budget
    if consult_step is not None:
        if consult_step == 0:
            tier, effort, hist, reason = "nano", "minimal", 3, "Auto · coordinación"
        elif consult_step == 1:
            tier, effort, hist, reason = ("reasoning", "medium", 5, "Auto · análisis técnico complejo") if (
                is_openai and advanced
            ) else ("mini", "low", 4, "Auto · análisis de evidencias")
        else:
            tier, effort, hist, reason = ("mini", "low", 5, "Auto · síntesis del análisis") if (
                is_openai and advanced
            ) else ("nano", "minimal", 5, "Auto · síntesis breve")
        if is_openai and candidate_count > 1:
            if consult_step == 1 and (advanced or project_risk == "high" or project_complexity == "high"):
                tier, effort, reason = "reasoning", "medium", "Auto · revisión de prioridades y riesgos"
            else:
                tier, effort, reason = "mini", "low", "Auto · comparación de mejoras"
        cap = consultation_output_cap(provider, consult_step, candidate_count)
    elif phase == "execute":
        # Speculative Cascade: always try gpt-6-luna first when guided by WorkSpec / Paperclip;
        # escalate to gpt-6.2-sol ONLY after a local check failure or QA rejection (and flagship on 2+ failures).
        if (has_work_spec or paperclip_worker) and is_openai:
            if rejections == 0:
                tier, cap, effort, hist, reason = "worker", 3200, "low", 4, "Cascada · gpt-6-luna (1er intento guiado)"
            elif rejections == 1:
                tier, cap, effort, hist, reason = "mini", 4096, "medium", 8, "Cascada · escalado a Sol tras fallo previo"
            else:
                tier, cap, effort, hist, reason = "flagship", 4096, "medium", 12, "Cascada · rescate Astra tras 2 fallos"
        else:
            complex_edit = advanced if is_openai else rejections > 0 or source_len > 16000
            if complex_edit:
                tier, cap, effort, hist, reason = "flagship", 4096, "medium", 14, "Auto · entrega compleja"
            else:
                tier, cap, effort, hist, reason = "mini", 3000, "low", 10, "Auto · edición código"
    elif phase == "verify":
        # QA Risk Semaphore: MASTER IA marks risk='normal'|'high'.
        # normal -> gpt-6-luna; high (or post-rejection) -> gpt-6.2-sol (or Astra on critical security/large high-risk diff).
        is_high_risk = str(work_spec_risk or "normal").lower() == "high"
        if paperclip_worker and is_openai:
            if is_high_risk or rejections > 0 or diff_len > 4500 or profile in ("security", "architecture"):
                if (is_high_risk and (profile in ("security", "architecture") or diff_len > 6500)) or rejections > 1:
                    tier, cap, effort, hist, reason = "reasoning", 2400, "medium", 10, "Semáforo QA · riesgo crítico (Astra)"
                else:
                    tier, cap, effort, hist, reason = "mini", 2000, "medium", 10, "Semáforo QA · riesgo alto (Sol)"
            else:
                tier, cap, effort, hist, reason = "worker", 1500, "low", 6, "Semáforo QA · riesgo normal (Luna)"
        else:
            complex_review = advanced if is_openai else diff_len > 2800 or rejections > 0 or profile in ("security", "architecture")
            if complex_review:
                tier, cap, effort, hist, reason = "reasoning", 2200, "medium", 10, "Auto · auditoría QA"
            else:
                tier, cap, effort, hist, reason = "mini", 1500, "low", 8, "Auto · revisión diff"
    elif phase == "advice" and is_openai:
        if paperclip_worker:
            tier, cap, effort, hist, reason = "worker", 1200, "low", 0, "Auto · conversación/consulta en Luna"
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
                tier, cap, effort, hist, reason = ("worker" if (paperclip_worker and is_openai) else "mini"), 1100, "low", 10, "Auto · tarea técnica"
        else:
            # Short, conversational, greeting, status check, or coordination
            tier, cap, effort, hist, reason = ("worker" if (paperclip_worker and is_openai) else "nano"), 550, "minimal", 6, "Auto · charla ligera"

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
