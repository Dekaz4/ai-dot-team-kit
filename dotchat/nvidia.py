"""NVIDIA-hosted Nemotron chat completions for Studio and its Paperclip workers."""
from http.client import HTTPException
import json
import urllib.error
import urllib.request

from .hermes import HermesError, _opener, _rate_limit_details, _read_completion_stream
from .router import NVIDIA_BASE_URL, NVIDIA_DEFAULT_MODEL, NVIDIA_NANO_MODEL, is_nvidia_nemotron_model


class NvidiaNemotronClient:
    provider_label = "nvidia"

    def __init__(self, api_key="", base_url=NVIDIA_BASE_URL, timeout=90.0):
        url = (base_url or NVIDIA_BASE_URL).strip().rstrip("/")
        if url not in (NVIDIA_BASE_URL, NVIDIA_BASE_URL + "/chat/completions"):
            raise HermesError("invalid", "El modo NVIDIA Nemotron requiere la URL oficial de NVIDIA.")
        self.api_key = (api_key or "").strip()
        self.base_url = NVIDIA_BASE_URL
        self.timeout = float(timeout)
        self.before_candidate = None
        self._runs = {}

    def _open(self, path, *, payload=None, stream=False, run_id="", idempotency_key=None):
        if not self.api_key:
            raise HermesError("auth", "Falta la clave de NVIDIA. Guárdala en Conexiones.", run_id=run_id)
        headers = {"Authorization": "Bearer " + self.api_key,
                   "Accept": "text/event-stream" if stream else "application/json"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        request = urllib.request.Request(self.base_url + path, data=body, headers=headers)
        try:
            return _opener().open(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            status, details = exc.code, exc.headers
            exc.close()
            if status in (401, 403):
                raise HermesError("auth", "NVIDIA rechazó la clave o el acceso al modelo.",
                                  run_id=run_id, status=status) from None
            if status == 429:
                error = HermesError("quota", "NVIDIA limitó las solicitudes (HTTP 429).", run_id=run_id, status=status)
                _, error.retry_after = _rate_limit_details(details, {})
                raise error from None
            kind = {404: "not_found", 408: "timeout"}.get(status, "unknown" if status >= 500 else "invalid")
            raise HermesError(kind, f"NVIDIA devolvió HTTP {status}.", run_id=run_id, status=status) from None
        except (OSError, HTTPException):
            raise HermesError("connection", "Se perdió la conexión con la API de NVIDIA.", run_id=run_id) from None

    @staticmethod
    def _read_json(response, run_id=""):
        try:
            data = json.loads(response.read(2 * 1024 * 1024 + 1))
        except (UnicodeError, ValueError, OSError, HTTPException):
            raise HermesError("interrupted", "NVIDIA devolvió una respuesta incompleta.", run_id=run_id) from None
        if not isinstance(data, dict):
            raise HermesError("invalid", "NVIDIA devolvió un formato de respuesta inesperado.", run_id=run_id)
        return data

    def models(self, *, force=False):
        with self._open("/models") as response:
            catalog = self._read_json(response).get("data")
        if not isinstance(catalog, list):
            raise HermesError("invalid", "El catálogo de modelos de NVIDIA no contiene una lista válida.")
        return [entry["id"] for entry in catalog if isinstance(entry, dict) and is_nvidia_nemotron_model(entry.get("id"))]

    def health(self):
        self.models()
        return {"service": "nvidia", "status": "ok"}

    def capabilities(self):
        return {"tools": ["read_only", "propose_patch"], "session_key_strategy": "run"}

    def verify(self, *, required_model=None, required_tools=None):
        models = self.models(force=True)
        target = NVIDIA_DEFAULT_MODEL if required_model in (None, "", "auto", "smart") else required_model
        if target not in models:
            raise HermesError("invalid", f"El modelo {target} no figura en el catálogo de NVIDIA.")
        caps = self.capabilities()
        if set(required_tools or ()) - set(caps["tools"]):
            raise HermesError("invalid", "El modo NVIDIA no dispone de las herramientas solicitadas.")
        return {"ok": True, "base_url": self.base_url, "models": models, "health": {"service": "nvidia", "status": "ok"},
                "capabilities": caps, "session_key_strategy": "run", "kanban_disabled": True}

    @staticmethod
    def _parse_completion(data, run_id, model):
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise HermesError("interrupted", "NVIDIA no confirmó el resultado de la generación.", run_id=run_id)
        choice = choices[0]
        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        if not choice.get("finish_reason"):
            raise HermesError("truncated", "NVIDIA no indicó el fin de la respuesta.", run_id=run_id, partial_usage=usage)
        message = choice.get("message")
        text = message.get("content") if isinstance(message, dict) else None
        if text is not None and not isinstance(text, str):
            raise HermesError("invalid", "NVIDIA devolvió contenido de un tipo inesperado.", run_id=run_id)
        return {"run_id": run_id, "state": "completed", "finish_reason": choice["finish_reason"],
                "text": text or "", "model": data.get("model") or model, "usage": usage}

    def chat_completion(self, run_id, model, messages, *, max_tokens=1500, reasoning_effort=None,
                        idempotency_key=None, toolsets=None, on_delta=None, fallback_runs=True):
        if run_id in self._runs:
            return dict(self._runs[run_id])
        target = NVIDIA_DEFAULT_MODEL if model in (None, "", "auto", "smart") else model
        if not is_nvidia_nemotron_model(target):
            raise HermesError("invalid", "Selecciona un identificador de Nemotron del catálogo de NVIDIA.", run_id=run_id)
        if type(max_tokens) is not int or max_tokens < 1:
            raise HermesError("invalid", "Presupuesto de salida de NVIDIA no válido.", run_id=run_id)
        streaming = on_delta is not None
        payload = {"model": target, "messages": messages, "max_tokens": max_tokens, "stream": streaming}
        if target in (NVIDIA_NANO_MODEL, NVIDIA_DEFAULT_MODEL) and (reasoning_effort in ("minimal", "low") or max_tokens <= 1024):
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if streaming:
            payload["stream_options"] = {"include_usage": True}
        if self.before_candidate:
            try:
                self.before_candidate(target)
            except (OSError, ValueError, RuntimeError) as exc:
                raise HermesError("profile_sync", "Paperclip no confirmó la ficha de NVIDIA.", run_id=run_id) from exc
        with self._open("/chat/completions", payload=payload, stream=streaming, run_id=run_id,
                        idempotency_key=idempotency_key or run_id) as response:
            if response.status == 202:
                raise HermesError("uncertain", "NVIDIA aceptó el turno y aún no confirmó su resultado.", run_id=run_id)
            if streaming and "text/event-stream" in response.headers.get("Content-Type", "").lower():
                result = _read_completion_stream(response, run_id, target, on_delta)
            else:
                result = self._parse_completion(self._read_json(response, run_id), run_id, target)
        self._runs[run_id] = dict(result)
        if len(self._runs) > 120:
            del self._runs[next(iter(self._runs))]
        return result

    def start_run(self, run_id, model, messages, policy, *, max_tokens=1500, idempotency_key=None,
                  reasoning_effort=None, metadata=None):
        if not isinstance(policy, dict) or policy.get("session_key_strategy") != "run":
            raise HermesError("permission", "La ejecución de NVIDIA exige aislamiento por turno.", run_id=run_id)
        return self.chat_completion(run_id, model, messages, max_tokens=max_tokens, reasoning_effort=reasoning_effort,
                                    idempotency_key=idempotency_key)

    def get_run(self, run_id):
        if run_id not in self._runs:
            raise HermesError("not_found", "No hay un recibo local del turno de NVIDIA.", run_id=run_id, status=404)
        return dict(self._runs[run_id])

    def cancel_run(self, run_id, reason="cancelled"):
        # A synchronous completion has no remote cancellation endpoint.
        return self.get_run(run_id)
