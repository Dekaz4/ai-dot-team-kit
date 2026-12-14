"""Behavioural acceptance for a self-contained HTML driving game in an opaque browser frame."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import threading


def is_driving_game(path, goal=""):
    label = Path(path).stem.replace("-", " ").replace("_", " ") + " " + str(goal)
    return bool(re.search(r"\b(?:juego|game|simulador)\b", label, re.I)
                and re.search(r"\b(?:coches?|carreras?|autos?|car|cars|racing|driving)\b", label, re.I))


def browser_path():
    for binary in ("google-chrome", "chromium", "chromium-browser", "msedge", "chrome"):
        found = shutil.which(binary)
        if found:
            return found
    for suffix in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
        for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            if os.environ.get(root):
                exe = Path(os.environ[root]) / suffix
                if exe.is_file():
                    return str(exe)
    return None


def check_game(source, *, timeout=20, goal="", intermediate=False, test_runner=None):
    browser = browser_path()
    if not browser:
        return {"ok": False, "tested": False, "summary": "Prueba de conducción pendiente: instala Chromium, Chrome o Edge."}
    encoded = base64.b64encode(source.encode("utf-8")).decode("ascii")
    probe = files("dotkit").joinpath("canvas_probe.js").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="dotkit-canvas-", ignore_cleanup_errors=True) as folder:
        page_id, latch, receipt = ("/" + secrets.token_hex(24) for _ in range(3))
        done = threading.Event()
        evidence = []
        encoded_goal = base64.b64encode(str(goal).encode("utf-8")).decode("ascii")
        page = (
            '<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
            f'<link rel="icon" href="data:,"><img hidden src="{latch}">'
            f'<script id="goal" type="application/octet-stream">{encoded_goal}</script>'
            f'<script id="subject" type="application/octet-stream">{encoded}</script>'
            f'<script>const receiptPath={json.dumps(receipt)}, intermediate={json.dumps(bool(intermediate))};'
            f'{probe}</script>'
        ).encode("utf-8")

        class Handler(BaseHTTPRequestHandler):
            def handle(self):
                try:
                    super().handle()
                except ConnectionError:
                    pass  # The headless browser closes outstanding requests on exit.

            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == page_id:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(page)
                elif self.path == latch:
                    # Keep --dump-dom alive until all independently sandboxed frames settle.
                    done.wait(timeout)
                    self.send_response(204)
                    self.end_headers()
                else:
                    self.send_error(404)

            def do_POST(self):
                if self.path != receipt or self.headers.get("Origin") != origin:
                    return self.send_error(403)
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length < 12000:
                    return self.send_error(400)
                report = json.loads(self.rfile.read(length))
                if isinstance(report, dict) and isinstance(report.get("ok"), bool):
                    evidence.append(report)
                    done.set()
                self.send_response(204)
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        endpoint = "127.0.0.1:" + str(server.server_port)
        origin = "http://" + endpoint
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        # The test origin is the only proxy exception. The candidate runs in an opaque
        # child with its own CSP. Chromium's native process sandbox stays enabled.
        args = [browser, "--headless", "--disable-gpu", "--no-first-run", "--disable-extensions",
                "--disable-crashpad-for-testing", "--disable-breakpad", "--noerrdialogs",
                "--disable-background-networking", "--disable-sync", "--proxy-server=http://127.0.0.1:9",
                "--proxy-bypass-list=<-loopback>;" + endpoint, "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--user-data-dir=" + str(Path(folder) / "profile"), "--dump-dom", origin + page_id]
        # Chromium needs its platform runtime but not the operator's provider credentials.
        browser_vars = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "LANG", "LC_ALL",
                        "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
                        "PROGRAMFILES(X86)", "TEMP", "TMP", "TMPDIR", "XDG_RUNTIME_DIR"}
        env = {k: v for k, v in os.environ.items() if k.upper() in browser_vars}
        try:
            if test_runner is None:
                subprocess.run(args, cwd=folder, env=env, input=b"", capture_output=True, timeout=timeout,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                test_runner(args, cwd=folder, env=env, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            done.set()
            server.shutdown()
            server.server_close()
            worker.join()
        if evidence:
            return evidence[0]
        return {"ok": False, "tested": False, "summary": "Chromium no devolvió evidencia de la sesión de conducción."}
