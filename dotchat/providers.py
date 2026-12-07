"""One request per child. No SDK tools, ambient proxy, redirects or raw error logs."""
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
from urllib.parse import quote

URLS = {
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
    "ollama": "http://127.0.0.1:11434/v1/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "lobehub": "http://127.0.0.1:3210/api/v1/runs",
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("Redirección rechazada")


def connection(provider, alias):
    if provider not in (*URLS, "bridge") or not re.fullmatch("[A-Z][A-Z0-9_]{0,32}", alias):
        raise ValueError("Proveedor o alias inválido")
    return provider.upper() + ("_" + alias if alias != "DEFAULT" else "") + "_API_KEY"


def request(job):
    provider = job["provider"]
    env = connection(provider, job["alias"])
    key = os.getenv(env, "")
    if provider != "ollama" and not key:
        raise ValueError("Falta la variable " + env)
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    headers = {"Content-Type": "application/json", "Idempotency-Key": job["run"]}
    if provider != "ollama":
        headers["Authorization"] = "Bearer " + key

    def call(path="", payload=None):
        req = urllib.request.Request(URLS[provider] + path, headers=headers,
                                     data=None if payload is None else json.dumps(payload).encode())
        with client.open(req, timeout=25) as response:
            return json.loads(response.read(262145))

    if provider == "lobehub":
        agent, vendor, model = job["model"].split("/", 2)
        data = call("", dict(agentId=agent, provider=vendor, model=model,
                             input=job["prompt"], runtimePrompt="none", toolChoice="none",
                             approvalMode="manual"))["data"]
        rid = data["id"]
        path = "/" + quote(rid, safe="")
        print(json.dumps({"pending": rid}), flush=True)
        for _ in range(60):
            data = call(path)["data"]
            if data["status"] == "completed":
                return dict(text=data["result"]["content"], request=rid,
                            tokens=(data.get("usage") or {}).get("totalTokens"))
            if data["status"] in {"cancelled", "failed", "abandoned"}:
                raise ValueError("Ejecución LobeHub terminada sin respuesta")
            time.sleep(1)
        call(path + "/cancel", {})
        raise ValueError("No se pudo confirmar la terminación remota")
    data = call("", dict(model=job["model"], messages=[dict(role="user", content=job["prompt"])],
                         max_tokens=job["max_tokens"], stream=False))
    return dict(text=data["choices"][0]["message"]["content"], request=data.get("id"),
                tokens=(data.get("usage") or {}).get("total_tokens"))


def cancel_lobe(job):
    rid = quote(job["request"], safe="")
    key = os.environ[connection("lobehub", job["alias"])]
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    for i in range(6):
        url = URLS["lobehub"] + "/" + rid + ("" if i else "/cancel")
        req = urllib.request.Request(url, data=None if i else b"{}",
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with client.open(req, timeout=4) as response:
            data = json.loads(response.read(262145))
            if (data.get("data") or {}).get("status") in {"cancelled", "completed", "failed", "abandoned"}:
                return dict(confirmed=True)
        time.sleep(.5)
    return dict(confirmed=False)


if __name__ == "__main__":
    try:
        job = json.load(sys.stdin.buffer)
        result = cancel_lobe(job) if job.get("cancel") else request(job)
    except urllib.error.HTTPError as e:
        result = dict(error="El proveedor devolvió HTTP " + str(e.code))
    except Exception:
        result = dict(error="Sin respuesta válida. Comprueba red, conexión y modelo.")
    print(json.dumps(result), flush=True)
