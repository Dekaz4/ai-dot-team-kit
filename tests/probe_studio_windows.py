"""Opt-in Windows smoke test: python -B -m tests.probe_studio_windows

Requires the installed Hermes and OpenCode and a live local Paperclip. Only GET
/api/health is sent to Paperclip. Both inference endpoints use a loopback fixture.
No application database, user credentials or checkout is opened.
"""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from dotchat import local_services as services, opencode_executor as oc
from dotchat.hermes import NvidiaHermesClient, profile_policy
from dotchat.router import NVIDIA_DEFAULT_MODEL


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, body, mime="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.respond(json.dumps({"object": "list", "data": [{"id": NVIDIA_DEFAULT_MODEL}]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = body.get("model")
        if self.path != "/v1/chat/completions":
            self.respond(b"{}")
            return
        self.server.calls.append((model, bool(body.get("tools"))))
        answer = "RECIBIDO-MOTOR"
        if model == "studio-code":
            answer = json.dumps({"changes": [{"path": "app.py", "content": "print('RECIBIDO-MOTOR')\n"}]})
        meta = {"id": "chatcmpl-demo", "model": model, "created": int(time.time())}
        usage = {"prompt_tokens": 125, "completion_tokens": 20, "total_tokens": 145}
        message = {"role": "assistant", "content": answer}
        if body.get("stream"):
            meta["object"] = "chat.completion.chunk"
            chunks = [dict(meta, choices=[dict(index=0, delta=message, finish_reason=None)]),
                      dict(meta, choices=[dict(index=0, delta={}, finish_reason="stop")]),
                      dict(meta, choices=[], usage=usage)]
            self.respond(b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks)
                         + b"data: [DONE]\n\n", "text/event-stream")
        else:
            self.respond(json.dumps(dict(meta, object="chat.completion", usage=usage,
                                         choices=[dict(index=0, message=message, finish_reason="stop")])).encode())


def exercise(home, server, gateway, key, endpoint):
    room = SimpleNamespace(
        store=SimpleNamespace(get_api_key=lambda svc, _: (key if svc == "hermes" else "", "", None)),
        d={"paperclip": {"hermes_url": gateway, "llm_provider": "nvidia"},
           "opencode": {"enabled": True, "use_hermes": True}}, engine=lambda: "paperclip")
    report = services.studio_health(room)
    print(json.dumps(report, ensure_ascii=False), flush=True)
    assert all(row["ok"] for row in report.values())
    with patch.object(oc, "_ENDPOINT", endpoint):
        result = oc.run_execute(run_id="studio-probe", binary_path="", model="studio-code", api_key="fixture-only",
                                timeout_seconds=90, session_dir=home / "opencode", prompt="Muestra RECIBIDO-MOTOR",
                                files={"app.py": "pass\n"}, cancel_event=threading.Event())
    text = result["changes"][0]["content"]
    assert "RECIBIDO-MOTOR" in text
    reviewer = NvidiaHermesClient(gateway, key)
    model = reviewer.verify()["selected_model"]
    messages = [{"role": "user", "content": "Revisa este cambio de prueba: " + text}]
    receipt = reviewer.start_run("review-1", model, messages, profile_policy("review", "verify"))
    until = time.monotonic() + 90
    while receipt["state"] in ("running", "queued") and time.monotonic() < until:
        time.sleep(0.5)
        receipt = reviewer.get_run(receipt["run_id"])
    assert receipt["state"] == "completed" and receipt["text"] == "RECIBIDO-MOTOR"
    assert receipt["model"] == model and receipt["usage"]["total_tokens"] == 145
    for mode, callback in (("chat", None), ("stream", lambda *_: None)):
        reply = reviewer.chat_completion("probe-" + mode, model, messages, toolsets=[], on_delta=callback)
        assert reply["state"] == "completed" and reply["text"] == "RECIBIDO-MOTOR"
    assert {model, "studio-code"} <= {name for name, _ in server.calls}
    assert not any(tools for _, tools in server.calls)
    print(f"OK. OpenCode + Hermes ({model}). Turno, chat y streaming con inferencia simulada.")


def main():
    if os.name != "nt":
        raise SystemExit("Este ensayo prueba el arranque en Windows.")
    binary = services.find_hermes(Path.home())
    if not binary:
        raise SystemExit("No se encontró la instalación local de Hermes.")
    cmd = services._studio_gateway_command(binary)
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server, tempfile.TemporaryDirectory() as temp:
        home, key = Path(temp), secrets.token_urlsafe(32)
        env = services._studio_environment(home / "hermes", key, "synthetic-only")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        endpoint = f"http://127.0.0.1:{server.server_port}/v1"
        env.update(HOME=temp, USERPROFILE=temp, APPDATA=str(home / "roaming"), LOCALAPPDATA=str(home / "local"),
                   TMP=temp, TEMP=temp, NVIDIA_BASE_URL=endpoint, API_SERVER_PORT=str(port),
                   NO_PROXY="localhost,127.0.0.1", HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9",
                   UV_OFFLINE="1", HF_HUB_OFFLINE="1")
        server.calls = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        child = subprocess.Popen(cmd, cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        job = None
        try:
            job = oc._WindowsJob(child)
            deadline = time.monotonic() + 120
            while not services._port_open("127.0.0.1", port):
                if child.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Hermes no inició el perfil de ensayo.")
                time.sleep(0.25)
            exercise(home, server, f"http://127.0.0.1:{port}", key, endpoint)
        finally:
            if job:
                job.close()
            if child.poll() is None:
                child.kill()
            child.wait(timeout=20)
            server.shutdown()


if __name__ == "__main__":
    main()
