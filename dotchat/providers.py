"""One request per child. Supports free-tier auto-fallback, custom APIs, streaming SSE and zero raw error leaks."""
import json
import math
import os
from pathlib import Path
import re
import socket
import sys
import time
import urllib.error
from urllib.parse import quote, urlparse
import urllib.request
from email.utils import parsedate_to_datetime

if __package__:
    from .router import (
        TOKEN_SAVING_RULES,
        estimate_cost_usd,
        role_policy,
        select_route,
        supports_reasoning_effort,
        uses_max_completion_tokens,
    )
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from router import (
        TOKEN_SAVING_RULES,
        estimate_cost_usd,
        role_policy,
        select_route,
        supports_reasoning_effort,
        uses_max_completion_tokens,
    )

URLS = {
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "ollama": "http://127.0.0.1:11434/v1/chat/completions",
    "deepseek": "https://api.deepseek.com/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "lobehub": "http://127.0.0.1:3210/api/v1/runs",
}

PROVIDER_CATALOG = {
    "free": {
        "label": "Gratuito por defecto (Auto-Fallback)",
        "free": True,
        "needs_key": False,
        "default_model": "auto",
        "models": [
            "auto",
            "openrouter/free",
            "qwen/qwen3-coder:free",
            "meta-llama/llama-3.3-70b-instruct:free",
            "google/gemma-3-27b-it:free",
            "deepseek/deepseek-r1-0528:free",
            "gemini-2.5-flash",
            "llama-3.3-70b-versatile",
        ],
        "note": "Usa modelos :free de OpenRouter y Ollama local. Gemini o Groq se incluyen al elegirlos como prioritarios con una cuenta de capa gratuita.",
    },
    "openrouter": {
        "label": "OpenRouter (Modelos :free gratuitos y catálogo)",
        "free": True,
        "needs_key": True,
        "default_model": "openrouter/free",
        "models": [
            "openrouter/free",
            "qwen/qwen3-coder:free",
            "meta-llama/llama-3.3-70b-instruct:free",
            "google/gemma-3-27b-it:free",
            "deepseek/deepseek-r1-0528:free",
            "deepseek/deepseek-chat-v3-0324",
            "anthropic/claude-3.5-sonnet",
        ],
        "help_url": "https://openrouter.ai/keys",
        "note": "Crea una cuenta gratis sin tarjeta para usar openrouter/free y cualquier modelo con sufijo :free a coste $0.",
    },
    "gemini": {
        "label": "Google Gemini API (Capa gratuita AI Studio)",
        "free": True,
        "needs_key": True,
        "default_model": "gemini-2.5-flash",
        "models": ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-2.5-pro"],
        "help_url": "https://aistudio.google.com/apikey",
        "note": "Capa gratuita generosa en modelos Flash desde Google AI Studio.",
    },
    "groq": {
        "label": "Groq (Capa gratuita ultrarrápida)",
        "free": True,
        "needs_key": True,
        "default_model": "llama-3.3-70b-versatile",
        "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen/qwen3-32b"],
        "help_url": "https://console.groq.com/keys",
        "note": "Respuestas casi instantáneas con plan gratuito para desarrolladores.",
    },
    "ollama": {
        "label": "Ollama Local (100% gratis en tu PC)",
        "free": True,
        "needs_key": False,
        "default_model": "qwen2.5-coder:7b",
        "models": ["qwen2.5-coder:7b", "deepseek-r1:8b", "deepseek-coder-v2", "llama3.2"],
        "help_url": "https://ollama.com",
        "note": "Sin claves ni límites de red. Requiere tener Ollama ejecutándose en 127.0.0.1:11434.",
    },
    "deepseek": {
        "label": "DeepSeek API Oficial (Prepago económico)",
        "free": False,
        "needs_key": True,
        "default_model": "auto",
        "models": ["auto", "deepseek-chat", "deepseek-reasoner"],
        "help_url": "https://platform.deepseek.com/api_keys",
        "note": "En modo 'auto' alterna entre deepseek-chat y deepseek-reasoner según dificultad.",
    },
    "openai": {
        "label": "OpenAI API (Smart Auto · Ahorro de tokens)",
        "free": False,
        "needs_key": True,
        "default_model": "auto",
        "models": [
            "auto",
            "gpt-5-nano",
            "gpt-5-mini",
            "o4-mini",
            "gpt-5",
            "gpt-4.1-nano",
            "gpt-4.1-mini",
            "gpt-4.1",
            "gpt-4o-mini",
            "gpt-4o",
        ],
        "help_url": "https://platform.openai.com/api-keys",
        "note": "En modo 'auto', cada agente elige solo entre gpt-5-nano (charla/coordinación), gpt-5-mini (código), o4-mini (revisión QA) y gpt-5 (alta complejidad).",
    },
    "anthropic": {
        "label": "Anthropic Claude API",
        "free": False,
        "needs_key": True,
        "default_model": "claude-3-5-haiku-latest",
        "models": ["claude-3-5-haiku-latest", "claude-3-7-sonnet-latest"],
        "help_url": "https://console.anthropic.com/settings/keys",
        "note": "Modelos Claude mediante la API oficial Messages.",
    },
    "custom": {
        "label": "API Personalizada (Compatible OpenAI)",
        "free": False,
        "needs_key": False,
        "custom_url": True,
        "default_model": "local-model",
        "models": [],
        "note": "Conecta LM Studio, vLLM, Mistral, Together, Cerebras, GitHub Models o cualquier endpoint /v1/chat/completions.",
    },
    "lobehub": {
        "label": "LobeHub Local (Puerto 3210)",
        "free": False,
        "needs_key": True,
        "default_model": "agent/openai/gpt-4o-mini",
        "models": [],
        "note": "Conector local de runs supervisados en 127.0.0.1:3210.",
    },
    "bridge": {
        "label": "Puente Supervisado Manual",
        "free": True,
        "needs_key": False,
        "default_model": "manual",
        "models": ["manual"],
        "note": "Deposita archivos .request/.response locales para un operador externo.",
    },
}

VALID_PROVIDERS = tuple(PROVIDER_CATALOG)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("Redirección rechazada")


class ProviderQuota(ValueError):
    def __init__(self, provider, status, headers=None):
        wait = (headers or {}).get("Retry-After", "")
        try:
            seconds = int(wait) if wait.isdecimal() else math.ceil(parsedate_to_datetime(wait).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, OSError):
            seconds = 0
        advice = f" Reintenta dentro de {seconds} s." if 0 < seconds <= 604800 else " Reintenta cuando se renueve la cuota."
        reason = "Cuota del proveedor agotada" if status == 429 else "Saldo del proveedor insuficiente"
        super().__init__(f"{provider} · HTTP {status}. {reason}.{advice}")


def check_api_response(data, provider):
    if not isinstance(data, dict):
        raise ValueError("Respuesta del proveedor no válida.")
    if "error" in data:
        err = data["error"]
        err = err if isinstance(err, dict) else {}
        codes = {str(err.get(k, "")).lower() for k in ("code", "status", "type")}
        if codes & {"429", "resource_exhausted", "rate_limit_exceeded", "rate_limit_error", "insufficient_quota"}:
            raise ProviderQuota(provider, 429)
        if "402" in codes:
            raise ProviderQuota(provider, 402)
        raise ValueError("El proveedor devolvió un error en la respuesta.")


def validate_custom_url(url):
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Indica la URL base del endpoint compatible con OpenAI")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment:
        raise ValueError("URL de API no válida. Usa http:// o https://")
    if parsed.scheme == "http" and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Por seguridad, HTTP sin cifrar solo se permite en localhost/127.0.0.1")
    clean = url.strip().rstrip("/")
    if not clean.endswith("/chat/completions"):
        if clean.endswith("/v1"):
            clean += "/chat/completions"
        elif "/v1/" not in clean:
            clean += "/v1/chat/completions"
    return clean


def connection(provider, alias="DEFAULT"):
    if provider not in VALID_PROVIDERS or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,32}", alias):
        raise ValueError("Proveedor o alias inválido")
    return provider.upper() + ("_" + alias if alias != "DEFAULT" else "") + "_API_KEY"


def _client():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def detect_ollama_models(timeout=1.5):
    try:
        req = urllib.request.Request("http://127.0.0.1:11434/api/tags")
        with _client().open(req, timeout=timeout) as resp:
            data = json.loads(resp.read(131072))
        names = [m.get("name") for m in (data.get("models") or []) if isinstance(m.get("name"), str)]
        preferred = sorted(
            names,
            key=lambda n: (
                0 if any(k in n.lower() for k in ("coder", "deepseek", "qwen", "llama")) else 1,
                n,
            ),
        )
        return preferred
    except Exception:
        return []


def build_messages(job):
    """Turn dotchat's structured JSON prompt into natural multi-turn LLM messages."""
    raw_prompt = job["prompt"]
    if job.get("system"):
        return [{"role": "system", "content": job["system"]}], [{"role": "user", "content": raw_prompt}]
    try:
        data = json.loads(raw_prompt)
    except Exception:
        return [], [{"role": "user", "content": raw_prompt}]
    if not isinstance(data, dict) or "conversation" not in data:
        return [], [{"role": "user", "content": raw_prompt}]

    agent_name = data.get("agent", "Agente")
    profile = data.get("profile", "especialista")
    project = data.get("project", "Proyecto")
    instructions = data.get("instructions") or data.get("role_context") or ""
    fmt = data.get("format") or ""

    # Operational code delivery / formal review or bounded consultation: keep exact strict payload clarity
    if job.get("phase") in ("execute", "verify") or data.get("evidence") is not None:
        sys_parts = [
            f"Eres {agent_name}, perfil «{profile}» del proyecto «{project}».",
            f"Especialidad e instrucciones: {instructions}",
            fmt,
        ]
        if job.get("phase") in ("execute", "verify"):
            sys_parts.append("IMPORTANTE: Devuelve ÚNICAMENTE un objeto JSON válido, sin bloques markdown ```json ni texto adicional fuera del JSON.")
        return [{"role": "system", "content": "\n\n".join(p for p in sys_parts if p)}], [
            {"role": "user", "content": raw_prompt}
        ]

    # Natural multi-agent chat mode — static prefix FIRST to maximize OpenAI Prompt Caching hits (90% discount)
    pol = role_policy(profile)
    sys_lines = [
        TOKEN_SAVING_RULES,
        f"Proyecto: «{project}». Identidad activa: @{agent_name} (rol: {profile} · {pol['title']}).",
        f"Función principal de tu rol: {pol['mission']}",
        f"Instrucciones específicas del agente: {instructions}",
    ]
    team = data.get("team") or []
    peers = [t for t in team if t.get("name") and t.get("name") != agent_name]
    if peers:
        roster_txt = ", ".join(f"@{p['name']} ({p.get('profile', 'agente')})" for p in peers)
        sys_lines.append(
            f"Compañeros en sala: {roster_txt}. "
            "Menciona con @Nombre a otro compañero SOLO si su especialidad es imprescindible para completar la respuesta."
        )
    sys_lines.append(
        "Estilo: Responde siempre en español con naturalidad y precisión técnica, como en un chat profesional "
        "tipo Telegram/WhatsApp. Usa Markdown limpio sin escribir tu propio nombre como prefijo. " + fmt
    )
    # Dynamic context at the tail so the static prefix above stays cacheable
    if data.get("task"):
        t = data["task"]
        sys_lines.append(
            f"Mejora activa: {t.get('id')} · «{t.get('title')}» (fase: {t.get('phase')}, criterios: {'; '.join(t.get('criteria') or [])})."
        )
    attachments = data.get("attachments") or []
    if attachments:
        att_blocks = [f"--- #{att['path']} ---\n{att['content']}" for att in attachments]
        sys_lines.append("Archivos adjuntados (solo lectura):\n" + "\n\n".join(att_blocks))

    turns = []
    for item in data.get("conversation") or []:
        author = item.get("author", "Usuario")
        txt = (item.get("text") or "").strip()
        if not txt:
            continue
        if author == agent_name:
            role, content = "assistant", txt
        else:
            prefix = "Usuario" if author == "Tú" else f"@{author}"
            role, content = "user", f"[{prefix}]: {txt}"
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += "\n\n" + content
        else:
            turns.append({"role": role, "content": content})

    if not turns:
        turns = [{"role": "user", "content": raw_prompt}]
    elif turns[0]["role"] == "assistant":
        turns.insert(0, {"role": "user", "content": "[Contexto previo de la sala]"})
    if turns[-1]["role"] == "assistant":
        turns.append({"role": "user", "content": f"Continúa o responde a la intervención indicada (#{data.get('reply', '')})."})

    return [{"role": "system", "content": "\n\n".join(sys_lines)}], turns


def _write_stream(stream_path, text, provider, model):
    if not stream_path:
        return
    try:
        tmp = Path(str(stream_path) + ".tmp")
        tmp.write_text(json.dumps({"partial": text, "provider": provider, "model": model}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(stream_path)
    except OSError:
        pass


def _extract_usage(usage_obj, model):
    u = usage_obj or {}
    p_tok = int(u.get("prompt_tokens") or 0)
    c_tok = int(u.get("completion_tokens") or 0)
    t_tok = int(u.get("total_tokens") or (p_tok + c_tok) or 0)
    details = u.get("prompt_tokens_details") or {}
    cached = int(details.get("cached_tokens") or u.get("prompt_cache_hit_tokens") or 0)
    cost = estimate_cost_usd(model, p_tok, c_tok, cached, t_tok)
    return {
        "tokens": t_tok or None,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "cached_tokens": cached,
        "cost_usd": cost,
    }


def _build_chat_payload(provider_name, model, messages, max_tokens, stream=False, reasoning_effort=None, include_stream_usage=True):
    payload = dict(model=model, messages=messages, stream=stream)
    if uses_max_completion_tokens(provider_name, model):
        payload["max_completion_tokens"] = max_tokens
    else:
        payload["max_tokens"] = max_tokens
    if reasoning_effort and supports_reasoning_effort(provider_name, model):
        eff = reasoning_effort
        if model.lower().startswith(("o3", "o4")) and eff == "minimal":
            eff = "low"
        payload["reasoning_effort"] = eff
    if stream and include_stream_usage and provider_name in ("openai", "deepseek", "openrouter"):
        payload["stream_options"] = {"include_usage": True}
    return payload


def _call_openai_compat(url, key, model, sys_msgs, turns, max_tokens, run_id, provider_name, stream_path=None, reasoning_effort=None):
    client = _client()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "DotChat/1.3",
    }
    if provider_name == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/Dekaz4/ai-dot-team-kit"
        headers["X-Title"] = "Dot Chat"
    if key:
        headers["Authorization"] = "Bearer " + key

    messages = [*sys_msgs, *turns]
    use_stream = bool(stream_path)

    if use_stream:
        payload = _build_chat_payload(provider_name, model, messages, max_tokens, True, reasoning_effort, True)
        req = urllib.request.Request(url, headers=headers, data=json.dumps(payload).encode("utf-8"))
        try:
            with client.open(req, timeout=45) as response:
                ctype = (response.headers.get("Content-Type") or "").lower()
                if "text/event-stream" not in ctype:
                    raw = json.loads(response.read(524288))
                    check_api_response(raw, provider_name)
                    text = (raw["choices"][0]["message"]["content"] or "").strip()
                    if not text:
                        raise ValueError("El proveedor no devolvió texto dentro del límite de salida.")
                    actual_m = raw.get("model") or model
                    _write_stream(stream_path, text, provider_name, actual_m)
                    return dict(
                        text=text,
                        request=raw.get("id"),
                        resolved_provider=provider_name,
                        resolved_model=actual_m,
                        **_extract_usage(raw.get("usage"), actual_m),
                    )
                chunks, rid, usage_raw, actual_model, last_flush = [], None, None, model, 0.0
                completed = False
                for raw_line in response:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        completed = True
                        break
                    try:
                        pkt = json.loads(data_str)
                    except ValueError:
                        continue
                    check_api_response(pkt, provider_name)
                    rid = pkt.get("id") or rid
                    actual_model = pkt.get("model") or actual_model
                    if pkt.get("usage"):
                        usage_raw = pkt.get("usage")
                    choices = pkt.get("choices") or []
                    if choices:
                        completed |= bool(choices[0].get("finish_reason"))
                        delta = choices[0].get("delta") or choices[0].get("message") or {}
                        piece = delta.get("content") or ""
                        if piece:
                            chunks.append(piece)
                            now = time.time()
                            if now - last_flush >= 0.06:
                                _write_stream(stream_path, "".join(chunks), provider_name, actual_model)
                                last_flush = now
                full = "".join(chunks).strip()
                if full and completed:
                    _write_stream(stream_path, full, provider_name, actual_model)
                    return dict(
                        text=full,
                        request=rid,
                        resolved_provider=provider_name,
                        resolved_model=actual_model,
                        **_extract_usage(usage_raw, actual_model),
                    )
                raise ValueError("El proveedor no completó la respuesta dentro del límite de salida.")
        except urllib.error.HTTPError as exc:
            if exc.code not in (400, 422):
                raise

    # Non-streaming call (or automatic fallback if an optional parameter like reasoning_effort was rejected)
    eff_chain = []
    for item in ([reasoning_effort, "low", None] if reasoning_effort else [None]):
        if item not in eff_chain:
            eff_chain.append(item)
    for eff_try in eff_chain:
        try:
            payload = _build_chat_payload(provider_name, model, messages, max_tokens, False, eff_try, False)
            req = urllib.request.Request(url, headers=headers, data=json.dumps(payload).encode("utf-8"))
            with client.open(req, timeout=45) as response:
                data = json.loads(response.read(524288))
            check_api_response(data, provider_name)
            msg = data["choices"][0]["message"]
            content = (msg.get("content") or "").strip()
            if not content:
                raise ValueError("El proveedor no devolvió texto dentro del límite de salida.")
            actual_m = data.get("model") or model
            _write_stream(stream_path, content, provider_name, actual_m)
            return dict(
                text=content,
                request=data.get("id"),
                resolved_provider=provider_name,
                resolved_model=actual_m,
                **_extract_usage(data.get("usage"), actual_m),
            )
        except urllib.error.HTTPError as exc:
            if eff_try is not None and exc.code in (400, 422):
                continue
            raise


def _call_anthropic(key, model, sys_msgs, turns, max_tokens, stream_path=None):
    client = _client()
    headers = {
        "Content-Type": "application/json",
        "x-api-key": key,
        "anthropic-version": "2023-06-01",
    }
    system_txt = "\n\n".join(m["content"] for m in sys_msgs if m.get("content"))
    payload = dict(model=model, messages=turns, max_tokens=max_tokens)
    if system_txt:
        payload["system"] = system_txt
    req = urllib.request.Request(URLS["anthropic"], headers=headers, data=json.dumps(payload).encode("utf-8"))
    with client.open(req, timeout=40) as response:
        data = json.loads(response.read(524288))
    blocks = data.get("content") or []
    text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
    usage = data.get("usage") or {}
    total = (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)
    _write_stream(stream_path, text, "anthropic", model)
    return dict(text=text, request=data.get("id"), tokens=total or None,
                resolved_provider="anthropic", resolved_model=data.get("model") or model)


def resolve_free_candidates(requested_model="", env=None):
    """Build ordered list of free-tier candidates (provider, url, key, model) from environment."""
    candidates = []
    env = os.environ if env is None else env
    preferred = env.get("DOTCHAT_FREE_PRIMARY", "").strip()
    or_key = env.get("OPENROUTER_API_KEY", "").strip()
    gem_key = env.get("GEMINI_API_KEY", "").strip()
    groq_key = env.get("GROQ_API_KEY", "").strip()

    def add_openrouter():
        if not or_key:
            return
        models = []
        if requested_model == "openrouter/free" or requested_model.endswith(":free"):
            models.append(requested_model)
        for m in ("openrouter/free", "qwen/qwen3-coder:free", "meta-llama/llama-3.3-70b-instruct:free", "google/gemma-3-27b-it:free"):
            if m not in models:
                models.append(m)
        for m in models:
            candidates.append(("openrouter", URLS["openrouter"], or_key, m))

    def add_gemini():
        if preferred != "gemini" or not gem_key:
            return
        models = []
        for m in ("gemini-2.5-flash", "gemini-2.5-flash-lite"):
            if m not in models:
                models.append(m)
        for m in models:
            candidates.append(("gemini", URLS["gemini"], gem_key, m))

    def add_groq():
        if preferred != "groq" or not groq_key:
            return
        models = [requested_model] if requested_model in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen/qwen3-32b") else []
        for m in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
            if m not in models:
                models.append(m)
        for m in models:
            candidates.append(("groq", URLS["groq"], groq_key, m))

    def add_ollama():
        local_models = detect_ollama_models()
        if requested_model and requested_model not in ("auto", "free", "openrouter/free") and requested_model in local_models:
            candidates.append(("ollama", URLS["ollama"], "", requested_model))
        for m in local_models[:2]:
            if ("ollama", URLS["ollama"], "", m) not in candidates:
                candidates.append(("ollama", URLS["ollama"], "", m))

    order = {"openrouter": add_openrouter, "gemini": add_gemini, "groq": add_groq, "ollama": add_ollama}
    if preferred in order:
        order[preferred]()
    for name, fn in order.items():
        if name != preferred:
            fn()
    return candidates


def request(job, env=None):
    env = os.environ if env is None else env
    provider = job["provider"]
    alias = job.get("alias", "DEFAULT")
    stream_path = job.get("stream_file")
    sys_msgs, turns = build_messages(job)

    if provider == "free":
        candidates = resolve_free_candidates((job.get("model") or "").strip(), env)
        if not candidates:
            raise ValueError(
                "Configura OpenRouter, elige Gemini o Groq como prioritario con tu cuenta gratuita, o inicia Ollama."
            )
        last_err, quota_err, exhausted = None, None, set()
        for prov_name, url, key, model in candidates:
            if prov_name in exhausted:
                continue
            try:
                return _call_openai_compat(
                    url, key, model, sys_msgs, turns, job["max_tokens"], job["run"], prov_name, stream_path
                )
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as exc:
                last_err = exc
                if isinstance(exc, urllib.error.HTTPError) and exc.code in (402, 429):
                    exc = ProviderQuota(prov_name, exc.code, exc.headers)
                if isinstance(exc, ProviderQuota):
                    quota_err = exc
                    exhausted.add(prov_name)
                elif isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403):
                    exhausted.add(prov_name)
                if stream_path:
                    Path(stream_path).unlink(missing_ok=True)
        raise quota_err or last_err or ValueError("Ningún modelo gratuito pudo responder ahora.")

    key_name = connection(provider, alias)
    key = env.get(key_name, "")
    if provider not in ("ollama", "custom") and not key:
        raise ValueError("Falta la variable " + key_name)

    if provider == "lobehub":
        client = _client()
        headers = {"Content-Type": "application/json", "Idempotency-Key": job["run"], "Authorization": "Bearer " + key}

        def call(path="", payload=None):
            req = urllib.request.Request(
                URLS["lobehub"] + path,
                headers=headers,
                data=None if payload is None else json.dumps(payload).encode("utf-8"),
            )
            with client.open(req, timeout=25) as response:
                return json.loads(response.read(262145))

        agent, vendor, model = job["model"].split("/", 2)
        data = call(
            "",
            dict(
                agentId=agent,
                provider=vendor,
                model=model,
                input=job["prompt"],
                runtimePrompt="none",
                toolChoice="none",
                approvalMode="manual",
            ),
        )["data"]
        rid = data["id"]
        path = "/" + quote(rid, safe="")
        print(json.dumps({"pending": rid}), flush=True)
        for _ in range(60):
            data = call(path)["data"]
            if data["status"] == "completed":
                return dict(
                    text=data["result"]["content"],
                    request=rid,
                    tokens=(data.get("usage") or {}).get("totalTokens"),
                    resolved_provider="lobehub",
                    resolved_model=job["model"],
                )
            if data["status"] in {"cancelled", "failed", "abandoned"}:
                raise ValueError("Ejecución LobeHub terminada sin respuesta")
            time.sleep(1)
        call(path + "/cancel", {})
        raise ValueError("No se pudo confirmar la terminación remota")

    if provider == "anthropic":
        chosen_m = (job.get("model_candidates") or [job["model"]])[0]
        if chosen_m in ("auto", ""):
            chosen_m = "claude-3-5-haiku-latest"
        return _call_anthropic(key, chosen_m, sys_msgs, turns, job["max_tokens"], stream_path)

    if provider == "custom":
        custom_url = validate_custom_url(env.get("DOTCHAT_CUSTOM_URL", "") or job.get("custom_url", ""))
        return _call_openai_compat(
            custom_url, key, job["model"], sys_msgs, turns, job["max_tokens"], job["run"], "custom", stream_path
        )

    url = URLS[provider]
    raw_model = (job.get("model") or "").strip()
    candidates = list(job.get("model_candidates") or [])
    if not candidates:
        if not raw_model or raw_model.lower() in ("auto", "smart"):
            auto_route = select_route(provider=provider, requested_model="auto", limit_output=job.get("max_tokens", 1200))
            candidates = auto_route["candidates"]
        else:
            candidates = [raw_model]
            if provider == "openrouter" and raw_model.endswith(":free") and raw_model != "openrouter/free":
                candidates.append("openrouter/free")

    effort = job.get("reasoning_effort")
    last_exc = None
    for idx, cand_model in enumerate(candidates):
        try:
            return _call_openai_compat(
                url,
                key,
                cand_model,
                sys_msgs,
                turns,
                job["max_tokens"],
                job["run"],
                provider,
                stream_path,
                reasoning_effort=effort,
            )
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if idx + 1 < len(candidates) and exc.code in (403, 404, 503):
                continue
            raise
    raise last_exc


def test_provider_ping(provider, api_key="", model="", custom_url="", extra_env=None):
    """Quick live verification from Settings or Agent Profile without saving state."""
    t0 = time.time()
    env = {**os.environ, **(extra_env or {})}
    try:
        if provider == "free":
            if api_key:
                env["OPENROUTER_API_KEY"] = api_key
        elif provider not in ("ollama", "bridge"):
            if api_key:
                env[connection(provider, "DEFAULT")] = api_key
        if custom_url:
            env["DOTCHAT_CUSTOM_URL"] = custom_url
        if provider == "bridge":
            return dict(ok=True, detail="Modo puente manual listo (sin conexión de red).", ms=0)
        chosen = model or PROVIDER_CATALOG.get(provider, {}).get("default_model") or "auto"
        res = request(
            dict(
                provider=provider,
                alias="DEFAULT",
                model=chosen,
                prompt="Responde únicamente con la palabra OK.",
                system="Responde solo OK.",
                max_tokens=256,
                reasoning_effort="minimal",
                run="ping-" + str(int(t0 * 1000)),
                custom_url=custom_url,
            ),
            env,
        )
        ms = int((time.time() - t0) * 1000)
        used = f"{res.get('resolved_provider', provider)} · {res.get('resolved_model', chosen)}"
        return dict(ok=True, detail=f"Conexión verificada ({ms} ms) usando {used}: «{(res.get('text') or '')[:40].strip()}»", ms=ms)
    except Exception as exc:
        return dict(ok=False, detail=diagnosis(exc, provider))


def cancel_lobe(job):
    rid = quote(job["request"], safe="")
    key = os.environ[connection("lobehub", job["alias"])]
    client = _client()
    for i in range(6):
        url = URLS["lobehub"] + "/" + rid + ("" if i else "/cancel")
        req = urllib.request.Request(
            url,
            data=None if i else b"{}",
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        with client.open(req, timeout=4) as response:
            data = json.loads(response.read(262145))
            if (data.get("data") or {}).get("status") in {"cancelled", "completed", "failed", "abandoned"}:
                return dict(confirmed=True)
        time.sleep(0.5)
    return dict(confirmed=False)


def diagnosis(exc, provider="Proveedor"):
    if isinstance(exc, ValueError):
        return str(exc)[:260]
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (402, 429):
            return str(ProviderQuota(provider, exc.code, exc.headers))
        reason = {
            401: "La clave API no es válida. Revísala en Conexiones API.",
            403: "El proveedor rechazó el acceso a este modelo o región.",
            404: "El modelo o endpoint indicado no existe o cambió de nombre.",
            503: "El modelo está saturado temporalmente. Vuelve a intentarlo en unos segundos.",
        }.get(exc.code, "El proveedor no ha podido completar la solicitud.")
        return f"HTTP {exc.code}. {reason}"
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, socket.gaierror):
        return "No se pudo resolver el servidor. Comprueba la conexión a Internet y el DNS."
    if isinstance(reason, TimeoutError):
        return "Se agotó el tiempo de espera del proveedor. Comprueba la conexión."
    if isinstance(reason, PermissionError):
        return "El entorno bloqueó la conexión. Abre la aplicación desde el Explorador de Windows."
    if isinstance(reason, ConnectionRefusedError):
        return "Conexión rechazada. Si usas Ollama o servidor local, comprueba que esté iniciado."
    if isinstance(exc, urllib.error.URLError):
        return "No se pudo conectar al proveedor. Revisa la red y la configuración del servicio."
    return "El proveedor no devolvió un mensaje válido. Comprueba el modelo y la conexión."


if __name__ == "__main__":
    job = {}
    try:
        job = json.load(sys.stdin.buffer)
        result = cancel_lobe(job) if job.get("cancel") else request(job)
    except Exception as exc:
        provider = job.get("provider", "") if isinstance(job, dict) else ""
        result = dict(error=diagnosis(exc, provider if provider in VALID_PROVIDERS else "Proveedor"))
    print(json.dumps(result), flush=True)
