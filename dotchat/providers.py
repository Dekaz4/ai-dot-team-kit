"""One request per child. Supports free-tier auto-fallback, custom APIs, streaming SSE and zero raw error leaks."""
import json
from http.client import HTTPException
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

if not __package__:  # The supervised worker launches this file with python -I.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "dotchat"

from .router import (
    NVIDIA_BASE_URL,
    NVIDIA_DEFAULT_MODEL,
    NVIDIA_NANO_MODEL,
    NVIDIA_NANO_OMNI_MODEL,
    NVIDIA_RETIRED_MODELS,
    is_nvidia_nemotron_model,
    TOKEN_SAVING_RULES,
    estimate_cost_usd,
    role_policy,
    select_route,
    supports_reasoning_effort,
    uses_max_completion_tokens,
)

URLS = {
    "nvidia": NVIDIA_BASE_URL + "/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "ollama": "http://127.0.0.1:11434/v1/chat/completions",
    "deepseek": "https://api.deepseek.com/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "lobehub": "http://127.0.0.1:3210/api/v1/runs",
    "paperclip": "http://127.0.0.1:3100",
    "hermes": "http://127.0.0.1:8642",
}

PROVIDER_CATALOG = {
    "nvidia": {
        "label": "NVIDIA Nemotron",
        "free": False,
        "needs_key": True,
        "default_model": "auto",
        "models": ["auto", NVIDIA_DEFAULT_MODEL, NVIDIA_NANO_MODEL, NVIDIA_NANO_OMNI_MODEL],
        "help_url": "https://build.nvidia.com/nvidia/nemotron-3-ultra-550b-a55b",
        "note": "Puedes usar la API de NVIDIA directamente o a través de Hermes Agent.",
    },
    "free": {
        "label": "Gratuito por defecto (Auto-Fallback)",
        "free": True,
        "needs_key": False,
        "default_model": "auto",
        "models": [
            "auto",
            "openrouter/free",
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "meta/muse-ember-1.1:free",
            "particle-ai/particle-1:free",
            "google/gemma-4-31b-it:free",
            "google/gemma-4-26b-a4b-it:free",
            "gemini-2.5-flash",
            "llama-3.3-70b-versatile",
        ],
        "note": "Usa modelos :free de OpenRouter y Ollama local. Gemini o Groq se incluyen al elegirlos como prioritarios con una cuenta de capa gratuita.",
    },
    "openrouter": {
        "label": "OpenRouter (Modelos :free gratuitos y catálogo)",
        "free": True,
        "needs_key": True,
        "default_model": "auto",
        "models": [
            "auto",
            "openrouter/free",
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "meta/muse-ember-1.1:free",
            "particle-ai/particle-1:free",
            "recursive/flint-v1.1:free",
            "google/gemma-4-31b-it:free",
            "google/gemma-4-26b-a4b-it:free",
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
        "label": "OpenAI API (modelo automático por tarea)",
        "free": False,
        "needs_key": True,
        "default_model": "auto",
        "models": [
            "auto",
            "gpt-6-luna",
            "gpt-6.2-sol",
            "gpt-6.2-astra",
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
        "note": "Auto elige Luna para coordinación, Sol para análisis y código y Astra para encargos complejos y revisiones de riesgo.",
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
    "paperclip": {
        "label": "Paperclip (Orquestador de tareas y equipos)",
        "free": True,
        "needs_key": False,
        "custom_url": True,
        "default_model": "paperclip-orchestrator",
        "models": ["paperclip-orchestrator"],
        "note": "Controla la cola única, perfiles, asignaciones y revisiones por proyecto (por defecto http://127.0.0.1:3100).",
    },
    "hermes": {
        "label": "Hermes Gateway (Ejecución aislada por turno)",
        "free": True,
        "needs_key": True,
        "custom_url": True,
        "default_model": "auto",
        "models": ["auto", "gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-5-mini", "gpt-5"],
        "note": "Servidor HTTP privado de Hermes Agent (por defecto http://127.0.0.1:8642) conectado con sesión por turno.",
    },
}

VALID_PROVIDERS = tuple(PROVIDER_CATALOG)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("Redirección rechazada")


class ProviderFailure(ValueError):
    """Redacted failure. Never put partial text or a raw provider body in a receipt."""

    def __init__(self, kind, message, **receipt):
        super().__init__(message)
        self.kind = kind
        self.receipt = receipt
        self.started = False


class ProviderQuota(ProviderFailure):
    def __init__(self, provider, status, headers=None):
        wait = str((headers or {}).get("Retry-After", ""))
        try:
            seconds = int(wait) if wait.isdecimal() else math.ceil(parsedate_to_datetime(wait).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, OSError):
            seconds = 0
        advice = f" Reintenta dentro de {seconds} s." if 0 < seconds <= 604800 else " Reintenta cuando se renueve la cuota."
        reason = "Cuota del proveedor agotada" if status == 429 else "Saldo del proveedor insuficiente"
        super().__init__("quota", f"{provider} · HTTP {status}. {reason}.{advice}", resolved_provider=provider)


def check_api_response(data, provider):
    if not isinstance(data, dict):
        raise ProviderFailure("unknown", "Respuesta del proveedor no válida.")
    if "error" in data:
        err = data["error"]
        err = err if isinstance(err, dict) else {}
        codes = {str(err.get(k, "")).lower() for k in ("code", "status", "type")}
        details = err.get("details")
        if isinstance(details, list):
            codes.update(str(item.get("reason", "")).lower() for item in details if isinstance(item, dict))
        if codes & {"429", "resource_exhausted", "rate_limit_exceeded", "rate_limit_error", "insufficient_quota"}:
            raise ProviderQuota(provider, 429)
        if "402" in codes:
            raise ProviderQuota(provider, 402)
        if codes & {"401", "403", "invalid_api_key", "api_key_invalid", "authentication_error", "permission_error",
                    "permission_denied", "unauthenticated", "invalid_authentication"}:
            raise ProviderFailure("auth", "El proveedor rechazó las credenciales o el acceso al modelo.")
        raise ProviderFailure("unknown", "El proveedor devolvió un error en la respuesta.")


def validate_service_url(url, *, allow_private_http=True):
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Indica una URL base válida para el servicio")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment:
        raise ValueError("URL de servicio no válida. Usa http:// o https://")
    host = parsed.hostname.lower()
    is_private = (
        host in ("127.0.0.1", "localhost", "::1")
        or host.startswith("10.")
        or host.startswith("192.168.")
        or bool(re.fullmatch(r"172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+", host))
        or host.endswith(".internal")
        or host.endswith(".local")
    )
    if parsed.scheme == "http" and not (allow_private_http and is_private):
        raise ValueError("Por seguridad, HTTP sin cifrar solo se permite en localhost o red privada local")
    return url.strip().rstrip("/")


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
    if job.get("system") and job.get("phase") not in ("execute", "verify"):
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
            sys_parts.append("Escribe una frase breve y natural en text. Distingue lo que propones de lo que se ha "
                             "ejecutado. Solo afirma resultados de pruebas respaldados por la evidencia recibida.")
            if job.get("compact_retry") and job["phase"] == "execute":
                sys_parts.append('Entrega únicamente los cambios imprescindibles en "edits" con "search" literal y '
                                 '"replace". No devuelvas el archivo completo. Conserva la indentación. '
                                 'Resume el cambio en una frase de menos de 25 palabras.')
            sys_parts.append("IMPORTANTE: Devuelve ÚNICAMENTE un objeto JSON válido, sin bloques markdown ```json ni texto adicional fuera del JSON.")
        for field in ("agent", "profile", "project", "instructions", "role_context", "format"):
            data.pop(field, None)
        return [{"role": "system", "content": "\n\n".join(p for p in sys_parts if p)}], [
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}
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
        "tipo Telegram/WhatsApp. Contesta a la última pregunta concreta y evita repetir lo ya dicho. "
        "No afirmes que ejecutaste una acción sin un resultado real que la respalde. "
        "Usa Markdown limpio sin escribir tu propio nombre como prefijo. " + fmt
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
    u = usage_obj if isinstance(usage_obj, dict) else {}

    def count(value):
        return value if type(value) is int and value >= 0 else 0

    p_tok = count(u.get("prompt_tokens")) or count(u.get("input_tokens"))
    c_tok = count(u.get("completion_tokens")) or count(u.get("output_tokens"))
    t_tok = count(u.get("total_tokens")) or p_tok + c_tok
    details = u.get("prompt_tokens_details")
    cached = count(details.get("cached_tokens")) if isinstance(details, dict) else 0
    cached = cached or count(u.get("prompt_cache_hit_tokens"))
    cost = u.get("cost_usd", u.get("cost"))
    if type(cost) not in (int, float) or not 0 <= cost < math.inf:
        cost = estimate_cost_usd(model, p_tok, c_tok, cached, t_tok)
    return {
        "tokens": t_tok or None,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "cached_tokens": cached,
        "cost_usd": cost,
    }


def _receipt(provider, model, packet, previous=None):
    """Keep cumulative usage even if the final frame reports a failure."""
    meta = dict(previous or {}, resolved_provider=provider)
    actual = packet.get("model")
    if isinstance(actual, str) and re.fullmatch(r"[\w./:@+-]{1,180}", actual):
        meta["resolved_model"] = actual
    actual = meta.setdefault("resolved_model", model)
    rid = packet.get("id")
    if isinstance(rid, str) and re.fullmatch(r"[\w./:@+-]{1,240}", rid):
        meta["request"] = rid
    if packet.get("usage"):
        meta.update(_extract_usage(packet["usage"], actual))
    return meta


def _finish(text, reason, meta, stream_path, *, done=False):
    if isinstance(reason, str):
        reason = reason.lower()
    if reason in ("length", "max_tokens", "max_output_tokens", "model_context_window_exceeded"):
        raise ProviderFailure("length", "El proveedor alcanzó el límite de salida. La respuesta se descartó.", **meta)
    if not reason and not done:
        raise ProviderFailure("interrupted", "La conexión terminó sin confirmar el fin de la respuesta.", **meta)
    if reason and reason not in ("stop", "end_turn", "stop_sequence"):
        raise ProviderFailure("unknown", "El proveedor no confirmó una respuesta de texto utilizable.", **meta)
    if not isinstance(text, str) or not text.strip():
        raise ProviderFailure("empty", "El proveedor terminó sin devolver texto.", **meta)
    text = text.strip()
    _write_stream(stream_path, text, meta["resolved_provider"], meta["resolved_model"])
    return dict(text=text, **meta)


def _read_packet(response):
    try:
        raw = response.read(524289)
        if len(raw) > 524288:
            raise ProviderFailure("interrupted", "La respuesta del proveedor es demasiado grande.")
        packet = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ProviderFailure("interrupted", "El proveedor devolvió una respuesta JSON incompleta o ilegible.") from exc
    if not isinstance(packet, dict):
        raise ProviderFailure("unknown", "El proveedor no devolvió un objeto JSON.")
    return packet


def _check_rejection(exc, provider, model):
    """A rejected HTTP request may still include billable usage or a quota signal."""
    try:
        packet = _read_packet(exc)
    except (ValueError, OSError, HTTPException):
        return
    meta = _receipt(provider, model, packet)
    failure = None
    if exc.code in (402, 429):
        failure = ProviderQuota(provider, exc.code, exc.headers)
    else:
        try:
            check_api_response(packet, provider)
        except ProviderFailure as error:
            if error.kind in ("auth", "quota"):
                failure = error
    if meta.get("tokens") or meta.get("cost_usd"):
        if not failure:
            kind = "auth" if exc.code in (401, 403) else "unknown"
            failure = ProviderFailure(kind, diagnosis(exc, provider))
        failure.started = True
    if failure:
        failure.receipt.update(meta)
        raise failure from exc


def _read_completion(response, provider, model, stream_path):
    packet = _read_packet(response)
    meta = _receipt(provider, model, packet)
    try:
        check_api_response(packet, provider)
    except ProviderFailure as failure:
        failure.receipt.update(meta)
        failure.started = bool(meta.get("tokens") or meta.get("cost_usd"))
        raise
    if provider == "anthropic":
        blocks = packet.get("content") or []
        text = "\n".join(b["text"] for b in blocks
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
        return _finish(text, packet.get("stop_reason"), meta, stream_path)
    choices = packet.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ProviderFailure("unknown", "La respuesta no incluye un resultado de texto.", **meta)
    choice = choices[0]
    msg = choice.get("message")
    text = msg.get("content") if isinstance(msg, dict) else None
    # Some local OpenAI-compatible servers only return a complete, non-streaming JSON envelope.
    complete = provider in ("custom", "ollama") and "finish_reason" not in choice
    return _finish(text, choice.get("finish_reason") or choice.get("native_finish_reason"),
                   meta, stream_path, done=complete)


def _read_stream(response, provider, model, stream_path):
    chunks, last_flush = [], 0.0
    meta = _receipt(provider, model, {})
    reason, done, corrupt = None, False, False
    try:
        for raw in response:
            if not raw.startswith(b"data:"):
                continue
            frame = raw[5:].strip()
            if frame == b"[DONE]":
                done = True
                break
            if not frame:
                continue
            try:
                packet = json.loads(frame)
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
                # Do not join pieces around a missing frame. Still collect any final usage.
                corrupt = True
                continue
            if not isinstance(packet, dict):
                corrupt = True
                continue
            meta = _receipt(provider, model, packet, meta)
            check_api_response(packet, provider)
            choices = packet.get("choices")
            if choices == [] or choices is None and packet.get("usage"):
                continue
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                corrupt = True
                continue
            choice = choices[0]
            delta = choice.get("delta") or choice.get("message") or {}
            if not isinstance(delta, dict):
                corrupt = True
                continue
            piece = delta.get("content")
            if piece:
                if reason or not isinstance(piece, str):
                    corrupt = True
                else:
                    chunks.append(piece)
                    now = time.monotonic()
                    if not corrupt and now - last_flush >= 0.06:
                        _write_stream(stream_path, "".join(chunks), provider, meta["resolved_model"])
                        last_flush = now
            end = choice.get("finish_reason") or choice.get("native_finish_reason")
            if end:
                if reason and reason != end:
                    corrupt = True
                reason = end
    except ProviderFailure as failure:
        failure.receipt.update(meta)
        failure.started = bool(chunks or corrupt or meta.get("tokens") or meta.get("cost_usd"))
        raise
    except (OSError, HTTPException) as exc:
        if reason in ("stop", "end_turn", "stop_sequence") and chunks and not corrupt:
            if not meta.get("tokens") and not meta.get("cost_usd"):
                meta["partial_usage"] = True
            return _finish("".join(chunks), reason, meta, stream_path, done=True)
        kind = "timeout" if isinstance(exc, TimeoutError) else "interrupted"
        msg = ("Se agotó la espera durante la respuesta del proveedor."
               if kind == "timeout" else "Se cortó la conexión durante la respuesta.")
        failure = ProviderFailure(kind, msg, **meta)
        failure.started = bool(chunks or corrupt or meta.get("tokens") or meta.get("cost_usd"))
        raise failure from exc
    if corrupt:
        raise ProviderFailure("interrupted", "Se recibió un fragmento de respuesta ilegible o fuera de orden.", **meta)
    return _finish("".join(chunks), reason, meta, stream_path, done=done)


def _build_chat_payload(provider_name, model, messages, max_tokens, stream=False, reasoning_effort=None, include_stream_usage=True):
    payload = dict(model=model, messages=messages, stream=stream)
    if uses_max_completion_tokens(provider_name, model):
        payload["max_completion_tokens"] = max_tokens
    else:
        payload["max_tokens"] = max_tokens
    if reasoning_effort and supports_reasoning_effort(provider_name, model):
        eff = reasoning_effort
        if eff == "minimal":
            key = model.lower()
            if key.startswith("gpt-6-luna"):
                eff = "none"
            elif key.startswith(("gpt-6", "o3", "o4")):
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
    # Retry only explicitly rejected optional parameters. Once any response bytes
    # have arrived the invocation may have been billed, so never send it again.
    attempts = [(bool(stream_path), reasoning_effort)]
    if stream_path:
        attempts.append((False, reasoning_effort))
    if reasoning_effort and supports_reasoning_effort(provider_name, model):
        attempts.append((False, None))
    for idx, (stream, effort) in enumerate(attempts):
        payload = _build_chat_payload(provider_name, model, messages, max_tokens, stream, effort)
        req = urllib.request.Request(url, headers=headers, data=json.dumps(payload).encode("utf-8"))
        try:
            response = client.open(req, timeout=45)
        except urllib.error.HTTPError as exc:
            _check_rejection(exc, provider_name, model)
            if exc.code in (400, 422) and idx + 1 < len(attempts):
                exc.close()
                continue
            raise
        with response:
            if "text/event-stream" in (response.headers.get("Content-Type") or "").lower():
                return _read_stream(response, provider_name, model, stream_path)
            return _read_completion(response, provider_name, model, stream_path)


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
    try:
        with client.open(req, timeout=40) as response:
            return _read_completion(response, "anthropic", model, stream_path)
    except urllib.error.HTTPError as exc:
        _check_rejection(exc, "anthropic", model)
        raise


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
    result = _request(job, env)
    if job.get("phase") in ("execute", "verify"):
        raw = result.get("text", "").strip()
        fence = re.fullmatch(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.S | re.I)
        if fence:
            raw = fence[1]
        try:
            valid = isinstance(json.loads(raw), dict)
        except (json.JSONDecodeError, RecursionError):
            valid = False
        if not valid:
            meta = {k: v for k, v in result.items() if k != "text"}
            raise ProviderFailure("format", "El agente no entregó un objeto JSON completo. No se aplicó ningún cambio.", **meta)
    return result


def _request(job, env=None):
    env = os.environ if env is None else env
    provider = job["provider"]
    alias = job.get("alias", "DEFAULT")
    stream_path = job.get("stream_file")
    sys_msgs, turns = build_messages(job)

    if provider == "free":
        candidates = resolve_free_candidates((job.get("model") or "").strip(), env)
        if not candidates:
            raise ProviderFailure(
                "auth", "Configura OpenRouter, elige Gemini o Groq como prioritario con tu cuenta gratuita, o inicia Ollama."
            )
        last_err, quota_err, exhausted = None, None, set()
        for prov_name, url, key, model in candidates:
            if prov_name in exhausted:
                continue
            try:
                return _call_openai_compat(
                    url, key, model, sys_msgs, turns, job["max_tokens"], job["run"], prov_name, stream_path
                )
            except (urllib.error.URLError, ProviderFailure) as exc:
                last_err = exc
                if isinstance(exc, ProviderFailure) and exc.started:
                    raise
                if isinstance(exc, urllib.error.HTTPError) and exc.code in (402, 429):
                    exc = ProviderQuota(prov_name, exc.code, exc.headers)
                if isinstance(exc, ProviderQuota):
                    quota_err = exc
                    exhausted.add(prov_name)
                elif (isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403)
                      or isinstance(exc, ProviderFailure) and exc.kind == "auth"):
                    exhausted.add(prov_name)
                elif isinstance(exc, urllib.error.HTTPError) and exc.code in (400, 404, 422):
                    pass  # Explicit refusal before generation, another free model is eligible.
                elif isinstance(getattr(exc, "reason", None), (socket.gaierror, ConnectionRefusedError)):
                    exhausted.add(prov_name)
                elif quota_err and isinstance(exc, urllib.error.URLError) and not isinstance(exc.reason, TimeoutError):
                    raise quota_err from exc
                else:
                    raise
                if stream_path:
                    Path(stream_path).unlink(missing_ok=True)
        raise quota_err or last_err or ValueError("Ningún modelo gratuito pudo responder ahora.")

    key_name = connection(provider, alias)
    key = env.get(key_name, "")
    if provider not in ("ollama", "custom") and not key:
        raise ProviderFailure("auth", "Falta la variable " + key_name)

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
                result = _read_packet(response)
            check_api_response(result, "lobehub")
            return result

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
                result = data.get("result") or {}
                meta = dict(
                    request=rid,
                    tokens=(data.get("usage") or {}).get("totalTokens"),
                    resolved_provider="lobehub",
                    resolved_model=job["model"],
                )
                return _finish(result.get("content"), result.get("finish_reason"), meta, stream_path, done=True)
            if data["status"] in {"cancelled", "failed", "abandoned"}:
                raise ProviderFailure("interrupted", "Ejecución LobeHub terminada sin respuesta.", request=rid)
            time.sleep(1)
        call(path + "/cancel", {})
        raise ProviderFailure("timeout", "No se pudo confirmar la terminación remota.", request=rid)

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
    if provider == "nvidia" and not all(is_nvidia_nemotron_model(m) for m in candidates):
        raise ProviderFailure("model", "Elige un modelo Nemotron de la API de NVIDIA.")
    if provider == "nvidia" and raw_model.lower() not in ("", "auto", "smart") and (
            raw_model in NVIDIA_RETIRED_MODELS or NVIDIA_RETIRED_MODELS.intersection(candidates)):
        raise ProviderFailure("model", "NVIDIA retiró el modelo seleccionado. Selecciona Auto u otro modelo compatible.")
    if provider == "nvidia" and raw_model.lower() in ("", "auto", "smart"):
        from .hermes import HermesError
        from .nvidia import NvidiaNemotronClient

        try:
            candidates = [NvidiaNemotronClient(key).resolve_model(candidates[0])]
        except HermesError as exc:
            raise ProviderFailure("model" if exc.kind == "invalid" else exc.kind, str(exc)) from exc

    effort = job.get("reasoning_effort")
    if job.get("compact_retry") and job.get("phase") in ("execute", "verify") and effort in ("medium", "high"):
        effort = "low"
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
            # Only retry a definitive refusal, once, inside the same OpenAI account. A fixed
            # model has a single candidate. _check_rejection guards billed errors.
            if provider == "openai" and exc.code == 404 and idx == 0 and len(candidates) > 1:
                exc.close()
                continue
            if idx + 1 < len(candidates) and exc.code == 404 and provider == "openrouter" and (
                candidates[idx + 1] == "openrouter/free" or candidates[idx + 1].endswith(":free")
            ):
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
    if isinstance(exc, ProviderFailure):
        return str(exc)[:260]
    if isinstance(exc, (HTTPException, ConnectionResetError, ConnectionAbortedError)):
        return "La conexión se interrumpió sin confirmar el resultado."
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


def failure_result(exc, provider="Proveedor"):
    """Only a complete response with a malformed operational payload uses 'format'."""
    if isinstance(exc, ProviderFailure):
        return dict(error=diagnosis(exc, provider), error_kind=exc.kind, **exc.receipt)
    reason = getattr(exc, "reason", exc)
    if isinstance(exc, urllib.error.HTTPError):
        kind = {401: "auth", 403: "auth", 402: "quota", 429: "quota", 404: "model"}.get(exc.code, "unknown")
    elif isinstance(reason, TimeoutError):
        kind = "timeout"
    elif isinstance(reason, (HTTPException, ConnectionResetError, ConnectionAbortedError)):
        kind = "interrupted"
    elif isinstance(exc, (urllib.error.URLError, OSError)):
        kind = "connection"
    else:
        kind = "unknown"
    return dict(error=diagnosis(exc, provider), error_kind=kind)


if __name__ == "__main__":
    job = {}
    try:
        job = json.load(sys.stdin.buffer)
        result = cancel_lobe(job) if job.get("cancel") else request(job)
    except Exception as exc:
        provider = job.get("provider", "") if isinstance(job, dict) else ""
        result = failure_result(exc, provider if provider in VALID_PROVIDERS else "Proveedor")
    print(json.dumps(result), flush=True)
