"""One request per child. Supports free-tier auto-fallback, custom APIs, streaming SSE and zero raw error leaks."""
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
import urllib.error
from urllib.parse import quote, urlparse
import urllib.request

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
        "note": "Usa automáticamente tus proveedores gratuitos activos (OpenRouter :free, Gemini Free, Groq u Ollama local) y salta al siguiente si uno está saturado.",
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
        "default_model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "help_url": "https://platform.deepseek.com/api_keys",
        "note": "API oficial de DeepSeek. No tiene capa gratuita, pero es muy económica con saldo prepago.",
    },
    "openai": {
        "label": "OpenAI API",
        "free": False,
        "needs_key": True,
        "default_model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4o", "o3-mini"],
        "help_url": "https://platform.openai.com/api-keys",
        "note": "Modelos oficiales de OpenAI con facturación por uso.",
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


def validate_custom_url(url):
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Indica la URL base del endpoint compatible con OpenAI")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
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

    # Natural multi-agent chat mode
    sys_lines = [
        f"Eres @{agent_name} (rol: {profile}) dentro del chat de equipo del proyecto «{project}».",
        f"Tus instrucciones y especialidad: {instructions}",
    ]
    team = data.get("team") or []
    peers = [t for t in team if t.get("name") and t.get("name") != agent_name]
    if peers:
        roster_txt = ", ".join(f"@{p['name']} ({p.get('profile', 'agente')})" for p in peers)
        sys_lines.append(
            f"Compañeros disponibles en este mismo chat: {roster_txt}. "
            "Si necesitas contrastar algo, delegar una revisión o pedir la opinión de un compañero concreto, "
            "menciónalo escribiendo @Nombre en tu respuesta y el coordinador le cederá el siguiente turno automáticamente. "
            "No menciones a otro compañero si ya has resuelto la duda por completo."
        )
    if data.get("task"):
        t = data["task"]
        sys_lines.append(
            f"Mejora activa en el proyecto: {t.get('id')} · «{t.get('title')}» (fase: {t.get('phase')}, criterios: {'; '.join(t.get('criteria') or [])})."
        )
    attachments = data.get("attachments") or []
    if attachments:
        att_blocks = []
        for att in attachments:
            att_blocks.append(f"--- Archivo referenciado: {att['path']} ---\n{att['content']}")
        sys_lines.append("Archivos del repositorio adjuntados para consulta de solo lectura:\n" + "\n\n".join(att_blocks))
    sys_lines.append(
        "Estilo de comunicación: Responde siempre en español de forma natural, cercana, clara y profesional, "
        "como en un chat de equipo moderno tipo Telegram o WhatsApp. Puedes usar Markdown limpio (negritas, listas cortas, "
        "bloques de código concisos). No escribas tu propio nombre como prefijo al empezar. " + fmt
    )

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


def _call_openai_compat(url, key, model, sys_msgs, turns, max_tokens, run_id, provider_name, stream_path=None):
    client = _client()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "DotChat/1.2",
    }
    if provider_name == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/Dekaz4/ai-dot-team-kit"
        headers["X-Title"] = "Dot Chat"
    if key:
        headers["Authorization"] = "Bearer " + key

    messages = [*sys_msgs, *turns]
    use_stream = bool(stream_path)

    if use_stream:
        payload = dict(model=model, messages=messages, max_tokens=max_tokens, stream=True)
        req = urllib.request.Request(url, headers=headers, data=json.dumps(payload).encode("utf-8"))
        try:
            with client.open(req, timeout=40) as response:
                ctype = (response.headers.get("Content-Type") or "").lower()
                if "text/event-stream" not in ctype:
                    raw = json.loads(response.read(524288))
                    text = raw["choices"][0]["message"]["content"] or ""
                    _write_stream(stream_path, text, provider_name, model)
                    return dict(
                        text=text,
                        request=raw.get("id"),
                        tokens=(raw.get("usage") or {}).get("total_tokens"),
                        resolved_provider=provider_name,
                        resolved_model=raw.get("model") or model,
                    )
                chunks, rid, tokens, actual_model, last_flush = [], None, None, model, 0.0
                for raw_line in response:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        pkt = json.loads(data_str)
                    except ValueError:
                        continue
                    rid = pkt.get("id") or rid
                    actual_model = pkt.get("model") or actual_model
                    if pkt.get("usage"):
                        tokens = (pkt.get("usage") or {}).get("total_tokens") or tokens
                    choices = pkt.get("choices") or []
                    if choices:
                        delta = choices[0].get("delta") or choices[0].get("message") or {}
                        piece = delta.get("content") or ""
                        if piece:
                            chunks.append(piece)
                            now = time.time()
                            if now - last_flush >= 0.06:
                                _write_stream(stream_path, "".join(chunks), provider_name, actual_model)
                                last_flush = now
                full = "".join(chunks).strip()
                if full:
                    _write_stream(stream_path, full, provider_name, actual_model)
                    return dict(
                        text=full,
                        request=rid,
                        tokens=tokens,
                        resolved_provider=provider_name,
                        resolved_model=actual_model,
                    )
        except urllib.error.HTTPError as exc:
            if exc.code not in (400, 422):
                raise

    payload = dict(model=model, messages=messages, max_tokens=max_tokens, stream=False)
    req = urllib.request.Request(url, headers=headers, data=json.dumps(payload).encode("utf-8"))
    with client.open(req, timeout=40) as response:
        data = json.loads(response.read(524288))
    msg = data["choices"][0]["message"]
    content = msg.get("content") or ""
    _write_stream(stream_path, content, provider_name, data.get("model") or model)
    return dict(
        text=content,
        request=data.get("id"),
        tokens=(data.get("usage") or {}).get("total_tokens"),
        resolved_provider=provider_name,
        resolved_model=data.get("model") or model,
    )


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


def resolve_free_candidates(requested_model=""):
    """Build ordered list of free-tier candidates (provider, url, key, model) from environment."""
    candidates = []
    preferred = os.getenv("DOTCHAT_FREE_PRIMARY", "").strip()
    or_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    gem_key = os.getenv("GEMINI_API_KEY", "").strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()

    def add_openrouter():
        if not or_key:
            return
        models = []
        if requested_model and requested_model not in ("auto", "free") and ("/" in requested_model or requested_model.endswith(":free")):
            models.append(requested_model)
        for m in ("openrouter/free", "qwen/qwen3-coder:free", "meta-llama/llama-3.3-70b-instruct:free", "google/gemma-3-27b-it:free"):
            if m not in models:
                models.append(m)
        for m in models:
            candidates.append(("openrouter", URLS["openrouter"], or_key, m))

    def add_gemini():
        if not gem_key:
            return
        models = [requested_model] if requested_model.startswith("gemini-") else []
        for m in ("gemini-2.5-flash", "gemini-2.0-flash"):
            if m not in models:
                models.append(m)
        for m in models:
            candidates.append(("gemini", URLS["gemini"], gem_key, m))

    def add_groq():
        if not groq_key:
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


def request(job):
    provider = job["provider"]
    alias = job.get("alias", "DEFAULT")
    stream_path = job.get("stream_file")
    sys_msgs, turns = build_messages(job)

    if provider == "free":
        candidates = resolve_free_candidates((job.get("model") or "").strip())
        if not candidates:
            raise ValueError(
                "Configura al menos una API gratuita ($0) en 🔑 Conexiones API "
                "(OpenRouter, Google Gemini o Groq) o inicia Ollama en local."
            )
        last_err = None
        for prov_name, url, key, model in candidates:
            try:
                return _call_openai_compat(
                    url, key, model, sys_msgs, turns, job["max_tokens"], job["run"], prov_name, stream_path
                )
            except Exception as exc:
                last_err = exc
                if isinstance(exc, urllib.error.HTTPError) and exc.code in (401,):
                    continue
                continue
        raise last_err if last_err else ValueError("Ningún modelo gratuito pudo responder ahora.")

    env = connection(provider, alias)
    key = os.getenv(env, "")
    if provider not in ("ollama", "custom") and not key:
        raise ValueError("Falta la variable " + env)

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
        return _call_anthropic(key, job["model"], sys_msgs, turns, job["max_tokens"], stream_path)

    if provider == "custom":
        custom_url = validate_custom_url(os.getenv("DOTCHAT_CUSTOM_URL", "") or job.get("custom_url", ""))
        return _call_openai_compat(
            custom_url, key, job["model"], sys_msgs, turns, job["max_tokens"], job["run"], "custom", stream_path
        )

    url = URLS[provider]
    model = job["model"] or PROVIDER_CATALOG[provider]["default_model"]
    # If openrouter free model hits 429, auto-fallback to openrouter/free meta-router
    try:
        return _call_openai_compat(
            url, key, model, sys_msgs, turns, job["max_tokens"], job["run"], provider, stream_path
        )
    except urllib.error.HTTPError as exc:
        if provider == "openrouter" and exc.code in (429, 503) and model.endswith(":free") and model != "openrouter/free":
            return _call_openai_compat(
                url, key, "openrouter/free", sys_msgs, turns, job["max_tokens"], job["run"], provider, stream_path
            )
        raise


def test_provider_ping(provider, api_key="", model="", custom_url=""):
    """Quick live verification from Settings or Agent Profile without saving state."""
    t0 = time.time()
    old_env = os.environ.copy()
    try:
        if provider == "free":
            if api_key:
                os.environ["OPENROUTER_API_KEY"] = api_key
        elif provider not in ("ollama", "bridge"):
            if api_key:
                os.environ[connection(provider, "DEFAULT")] = api_key
        if custom_url:
            os.environ["DOTCHAT_CUSTOM_URL"] = custom_url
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
                max_tokens=16,
                run="ping-" + str(int(t0 * 1000)),
                custom_url=custom_url,
            )
        )
        ms = int((time.time() - t0) * 1000)
        used = f"{res.get('resolved_provider', provider)} · {res.get('resolved_model', chosen)}"
        return dict(ok=True, detail=f"Conexión verificada ({ms} ms) usando {used}: «{(res.get('text') or '')[:40].strip()}»", ms=ms)
    except Exception as exc:
        return dict(ok=False, detail=str(exc) if isinstance(exc, ValueError) else diagnosis(exc))
    finally:
        os.environ.clear()
        os.environ.update(old_env)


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


def diagnosis(exc):
    if isinstance(exc, ValueError):
        return str(exc)[:260]
    if isinstance(exc, urllib.error.HTTPError):
        reason = {
            401: "La clave API no es válida. Revísala en Conexiones API.",
            402: "La cuenta no tiene saldo para este modelo (ej. DeepSeek/OpenAI requieren saldo; usa un proveedor Gratuito).",
            403: "El proveedor rechazó el acceso a este modelo o región.",
            404: "El modelo o endpoint indicado no existe o cambió de nombre.",
            429: "Límite gratuito temporal alcanzado (HTTP 429). Prueba otro modelo :free o espera unos segundos.",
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
    try:
        job = json.load(sys.stdin.buffer)
        result = cancel_lobe(job) if job.get("cancel") else request(job)
    except Exception as exc:
        result = dict(error=diagnosis(exc))
    print(json.dumps(result), flush=True)
