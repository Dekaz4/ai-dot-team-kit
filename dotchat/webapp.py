"""Zero-dependency local HTTP+SSE backend and native chromeless desktop window launcher."""
import difflib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlparse
import webbrowser

from dotkit.config import plan_for
from dotkit.selection import CATALOG, TeamBudgetError
from .gitops import list_tracked_files, source, git
from .providers import test_provider_ping
from .runtime import Supervisor, discard, pending_retry, recipient
from .store import AGENT_TEMPLATES, StoreDB, check, safe
from . import automation, backup, chat_dialogue, dialogue_runner, dot_link, github, local_services, paperclip_engine, personal_dot, preview, teams
from .hermes import HermesClient, HermesError, NvidiaHermesClient, OpenRouterFreeClient
from .nvidia import NvidiaNemotronClient, NVIDIA_BASE_URL
from .paperclip import PaperclipClient, PaperclipError
from .web_assets import static_resource


_REVIEW_CONTINUE = re.compile(
    r"(?:@?master[\s_-]*ia[, :]+)?(?:sigue|contin[uú]a|retoma|reintenta|avanza)"
    r"(?: (?:con )?(?:la revisión|esa revisión|eso|ello))?[.! ]*", re.IGNORECASE
)


def _event_excerpt(event, limit):
    text = event.get("text") or ""
    if (event.get("evidence") or {}).get("kind") in ("chat_reply", "specialist_advice", "master_answer"):
        text = chat_dialogue.parse_dialogue_response(text)["text"]
    return text.partition("\n")[0][:limit]


def _find_app_browser():
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return str(path)
    return None


def launch_desktop_window(url, profile_dir):
    exe = _find_app_browser()
    if exe:
        profile_dir = Path(profile_dir)
        profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            exe,
            f"--app={url}",
            f"--user-data-dir={profile_dir}",
            "--window-size=1280,860",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-mode",
        ]
        try:
            return subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            pass
    webbrowser.open(url)
    return None


def pick_directory_native():
    exe = Path(sys.executable)
    py = str(exe.with_name("python.exe")) if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file() else str(exe)
    script = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "try:\n"
        "    root.attributes('-topmost', True)\n"
        "except Exception:\n"
        "    pass\n"
        "p = filedialog.askdirectory(title='Selecciona la carpeta del proyecto Git')\n"
        "sys.stdout.buffer.write((p or '').encode('utf-8'))\n"
        "root.destroy()\n"
    )
    p = subprocess.run(
        [py, "-I", "-B", "-c", script],
        capture_output=True,
        timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return p.stdout.decode("utf-8", "replace").strip()


class ChatBackend:
    def __init__(self, db, initial_repo=None, auto_shutdown=True):
        self.db = db
        self.sv = Supervisor()
        self.lock = threading.RLock()
        self.github_write = threading.Lock()
        self.github_login = None
        self.dot_channels = {}
        self.token = secrets.token_urlsafe(24)
        self.auto_shutdown = auto_shutdown
        self.active_room_id = None
        saved_room_id = (db.get_prefs().get("last_room_id") or "").strip()
        if saved_room_id and saved_room_id in db.rooms:
            self.active_room_id = saved_room_id
        if not self.active_room_id and initial_repo:
            resolved = Path(initial_repo).resolve()
            match = next((r.id for r in db.rooms.values() if Path(r.root) == resolved), None)
            self.active_room_id = match
        if not self.active_room_id and db.rooms:
            self.active_room_id = next(iter(db.rooms))
        self.sse_clients = []
        self.sse_lock = threading.Lock()
        self.client_seen = False
        self.last_heartbeat = time.time()
        self.closing_at = None
        self._session_file = db.home / "session.json"
        self.running = True
        self.server = None
        self._last_live_sig = {}
        self._status_cache = {}
        self._state_cache = {}
        self._files_cache = {}
        self._review_target_cache = {}
        app_path = Path(__file__).resolve().parents[1]
        try:
            root = Path(git(app_path, "rev-parse", "--show-toplevel")).resolve()
            self._application_checkout = (str(root), git(root, "rev-parse", "HEAD")) if root == app_path else ("", "")
        except (OSError, ValueError, subprocess.SubprocessError):
            self._application_checkout = ("", "")
        self._pc_workers = set()
        self._pc_retries = {}
        self._pc_worker_lock = threading.Lock()
        self._service_observers = set()
        self._room_queues = {}
        self._room_workers = set()
        self._queued_review_sources = {}
        self._room_queue_lock = threading.Lock()
        self._checked_pending_ideas = set()
        self._service_readiness = local_services.ServiceReadiness()
        self._service_status = {}
        self._service_stop = threading.Event()
        self._services_next_check = time.monotonic() + 30
        self._maybe_autostart_services()
        for room in db.rooms.values():
            pc = room.d.get("paperclip") or {}
            for request in list((pc.get("service_chat_queue") or {}).values()):
                self._drive_paperclip_chat_async(room, **request)
            for record in list((pc.get("service_waits") or {}).values()):
                turn = record["turn"]
                if turn not in (pc.get("service_chat_queue") or {}) and turn not in {
                        self._service_turn(room, mode) for mode in ("poll", "poll_chat", "step")}:
                    self._observe_service_recovery(room, turn)
            try:
                link = dot_link.registered(room)
                if link:
                    self.dot_channels[room.id] = personal_dot.Channel(room, link, paperclip_chat=self._drive_paperclip_chat_async)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError):
                # A moved or unavailable project must not prevent the other rooms opening.
                continue

    def _maybe_autostart_services(self):
        """Check the services for the configured rooms without blocking the chat."""
        _, configured_paperclip_url, _ = self.db.get_api_key("paperclip", "DEFAULT")
        hkey, hurl, _ = self.db.get_api_key("hermes", "DEFAULT")
        purl = configured_paperclip_url or "http://127.0.0.1:3100"
        hurl = hurl or "http://127.0.0.1:8642"
        endpoints = set()
        nvidia_gateways = set()
        for room in self.db.rooms.values():
            if room.engine() != "paperclip":
                continue
            pc = room.d.get("paperclip") or {}
            mode = paperclip_engine.room_llm_provider(room)
            nvidia_gateway = mode == "nvidia" and paperclip_engine.room_nvidia_uses_hermes(room)
            gateway_url = (pc.get("hermes_url") or hurl) if mode == "openai" or nvidia_gateway else ""
            if nvidia_gateway:
                nvidia_gateways.add(gateway_url)
            endpoints.add((pc.get("base_url") or purl, gateway_url))
        if not endpoints and (configured_paperclip_url or hkey):
            endpoints.add((purl, hurl))
        for pair in endpoints:
            options = {"log_dir": self.db.home / "services"}
            if pair[1] in nvidia_gateways:
                key, _, _ = self.db.get_api_key("nvidia", "DEFAULT")
                if key:
                    options["nvidia_api_key"] = key
            threading.Thread(target=local_services.ensure_local_services, args=pair,
                             kwargs=options, daemon=True).start()

    def _service_turn(self, room, mode):
        pc = room.d.get("paperclip") or {}
        task = pc.get("active_task") or {}
        if mode == "poll_chat":
            return (pc.get("chat_run") or {}).get("run_id") or mode
        run = task.get("active_run") or {}
        return run.get("run_id") or ":".join(str(v) for v in (
            mode, task.get("issue_id", ""), task.get("phase", ""), task.get("head_sha", ""), task.get("attempts", 0)))

    def _observe_service_recovery(self, room, turn):
        key = (room.id, turn)
        with self._pc_worker_lock:
            if key in self._service_observers:
                return
            self._service_observers.add(key)

        def watch():
            try:
                self._services_ready(room, turn, wait=True)
            finally:
                with self._pc_worker_lock:
                    self._service_observers.discard(key)

        threading.Thread(target=watch, daemon=True).start()

    def _close_unused_service_waits(self, room, turn, required=()):
        changed = False
        for row in list((room.d["paperclip"].get("service_waits") or {}).values()):
            if row["turn"] == turn and row["service"] not in required:
                changed |= bool(room.service_notice(turn, row["service"], "superseded", ""))
        if changed:
            self.broadcast("room_update", {"room_id": room.id})

    def _services_ready(self, room, turn, *, wait=False, current=None, remember_chat=None, mode=None):
        """Only GET health/capability endpoints while a service is starting or reconnecting."""
        while self.running:
            with self.lock:
                if current is not None and not current():
                    self._close_unused_service_waits(room, turn)
                    return False
                pc = room.d["paperclip"]
                saved = pc.get("turn_receipt") or {}
                run = (pc.get("active_task") or {}).get("active_run") or {}
                if mode == "poll" and run.get("run_id") and run["run_id"] == saved.get("run_id"):
                    self._close_unused_service_waits(room, turn)
                    return True  # A durable receipt can be applied without contacting the provider.
                try:
                    paperclip, worker = paperclip_engine.make_clients(room)
                except HermesError as exc:
                    if mode == "poll" and exc.kind == "endpoint_changed":
                        self._close_unused_service_waits(room, turn)
                        return True  # Reconciliation records the mismatch without sending credentials.
                    raise
                worker_names = {"openrouter": "OpenRouter", "nvidia": "NVIDIA Nemotron"}
                worker_name = worker_names.get(worker.provider_label, "Hermes")
                local_recovery = mode == "poll" and (worker.provider_label == "openrouter"
                                                     or isinstance(worker, NvidiaNemotronClient)
                                                     or run.get("state") == "preparing")
                services = [("Paperclip", paperclip, paperclip.health)]
                if mode != "sync" and not local_recovery:
                    services.append((worker_name, worker, worker.verify))
                summary = self._service_status.setdefault(room.id, {})
                for other in {"Hermes", *worker_names.values()} - {worker_name}:
                    summary.pop(other, None)
            for name, client, probe in services:
                client.timeout = min(client.timeout, 5)
                result, delay = self._service_readiness.probe(name, client, probe)
                with self.lock:
                    if not self.running:
                        return False
                    summary[name] = {"state": result["state"], "checked_at": int(time.time())}
                    pc = room.d["paperclip"]
                    if remember_chat and result["state"] != "available":
                        pc.setdefault("service_chat_queue", {})[turn] = remember_chat
                    if room.service_notice(turn, name, result["state"], result.get("detail", "")):
                        self.broadcast("room_update", {"room_id": room.id})
                if result["state"] != "available":
                    if not wait:
                        return False
                    self._service_stop.wait(delay)
                    break
            else:
                with self.lock:
                    if not self.running:
                        return False
                    self._close_unused_service_waits(room, turn, {service[0] for service in services})
                    if (pc.get("service_chat_queue") or {}).pop(turn, None):
                        room.save()
                    return current is None or current()
        return False

    def _live_state(self, room):
        """Show 'working' strictly when a real Paperclip/Hermes run or supervisor job is active."""
        if room.engine() == "paperclip":
            pc = room.d.get("paperclip") or {}
            waits = pc.get("service_waits") or {}
            if waits:
                record = next(reversed(waits.values()))
                label = {"starting": "Iniciando", "reconnecting": "Reconectando con", "failed": "Fallo de conexión con"}
                return {"active": False, "name": record["service"], "phase": "waiting_service",
                        "stage": f"{label.get(record['state'], 'Esperando')} {record['service']}",
                        "service_state": record["state"], "detail": record["detail"]}
            if pc.get("specialist_run"):
                support = pc["specialist_run"]
                coordinator = support.get("coordinator")
                return {**support, "agent": support["name"], "active": True, "phase": "chat" if coordinator else "advice",
                        "partial": support.get("partial_text", ""),
                        "stage": "respondiendo..." if support.get("partial_text") else "preparando respuesta..." if coordinator else "aportando diagnóstico...",
                        "member": "master-ia" if coordinator else support.get("member")}
            chat_run = pc.get("chat_run")
            if chat_run and chat_run.get("state") == "running":
                started = chat_run.get("started_at") or 0
                if started and time.time() - started > 180 and not chat_run.get("dispatch_id"):
                    pc["chat_run"] = None
                    try:
                        room.save()
                    except Exception:
                        pass
                else:
                    agent_name = chat_run.get("agent", "Agente")
                    mid, av, col, profile = paperclip_engine._member_visuals(room, agent_name, chat_run.get("profile_id", ""))
                    partial = (chat_run.get("partial_text") or "")[-1800:]
                    return {
                        "active": True,
                        "agent": agent_name,
                        "name": agent_name,
                        "role": chat_run.get("role") or "Agente",
                        "phase": "chat",
                        "run_id": chat_run.get("run_id"),
                        "stage": "respondiendo..." if partial else "pensando...",
                        "avatar": av,
                        "color": col,
                        "provider": chat_run.get("provider", ""),
                        "model": chat_run.get("route_model") or "",
                        "model_confirmed": False,
                        "member": mid,
                        "profile": profile,
                        "reply": chat_run.get("reply"),
                        "partial": partial,
                    }
            task = pc.get("active_task")
            active_run = (task or {}).get("active_run")
            if task and task.get("state") == "running" and active_run and active_run.get("state") in (
                "preparing", "dispatching", "running", "received"
            ):
                agent_name = active_run.get("actor_name", "Agente")
                phase = active_run.get("phase", task.get("phase", ""))
                stage_map = {
                    "execute": "ejecutando…",
                    "verify": "revisando…",
                    "close": "integrando…",
                }
                actor = task.get("reviewer" if phase == "verify" else "implementer") or {}
                mid, av, col, profile = paperclip_engine._member_visuals(room, agent_name, actor.get("routing_profile", ""))
                accepted = active_run["state"] == "running" and bool(active_run.get("remote_run_id"))
                stage = stage_map.get(phase, "ejecutando…") if accepted else {
                    "dispatching": "esperando confirmación del proveedor…",
                    "received": "comprobando la respuesta…",
                }.get(active_run["state"], "preparando el turno…")
                return {
                    "active": True,
                    "agent": agent_name,
                    "name": agent_name,
                    "member": mid,
                    "profile": profile,
                    "phase": phase,
                    "stage": stage,
                    "confirmed": accepted,
                    "avatar": av,
                    "color": col,
                    "reply": None,
                    "provider": active_run.get("provider") or task.get("llm_provider") or "",
                    "model": active_run.get("effective_model") or active_run.get("route_model") or "",
                    "model_confirmed": bool(active_run.get("effective_model")),
                    "text": "",
                    "run_id": active_run.get("run_id", ""),
                }
            duel_live = pc.get("active_duel")
            if isinstance(duel_live, dict) and duel_live.get("state") == "running":
                return {
                    "active": True,
                    "agent": "MASTER IA",
                    "name": "Duelo A/B",
                    "member": "master-ia",
                    "profile": "Duelo en vivo",
                    "phase": "duel",
                    "stage": "construyendo variantes A y B…",
                    "avatar": "⚔️",
                    "color": "#f59e0b",
                    "reply": None,
                    "provider": duel_live.get("provider") or "",
                    "model": duel_live.get("model") or "",
                    "text": "",
                    "run_id": duel_live.get("duel_id", ""),
                }
            return {"active": False}
        return self.sv.live_state(room)

    def check_project_action(self, room):
        """A pending Hermes reply is not an idle interval between tasks."""
        if room.engine() == "paperclip":
            pc = room.d.get("paperclip") or {}
            with self._room_queue_lock:
                chatting = room.id in self._room_workers
            check(not (chatting or pc.get("specialist_run") or pc.get("chat_run") or pc.get("active_task")),
                  "Espera a que termine la conversación o la tarea antes de continuar.")

    def _enqueue_room_job(self, room_id, fn):
        """Run chat/orchestration tasks sequentially per room outside backend.lock so rooms never block each other."""
        with self._room_queue_lock:
            q = self._room_queues.setdefault(room_id, [])
            q.append(fn)
            if room_id in self._room_workers:
                return
            self._room_workers.add(room_id)

        def _runner():
            try:
                while True:
                    with self._room_queue_lock:
                        items = self._room_queues.get(room_id) or []
                        if not items:
                            self._room_workers.discard(room_id)
                            return
                        job = items.pop(0)
                    job()
            finally:
                with self._room_queue_lock:
                    if not (self._room_queues.get(room_id) or []):
                        self._room_workers.discard(room_id)

        threading.Thread(target=_runner, daemon=True).start()

    def _resume_paperclip_review_async(self, room, review):
        self._drive_paperclip_chat_async(
            room, text=review["text"], author="MASTER IA", origin_channel="master",
            message_id=review["message_id"], request_id=None, review_id=review["review_id"],
        )

    def _check_pending_review(self, room):
        pc = room.d.get("paperclip") or {}
        if room.d.get("blocked") or pc.get("active_task") or not dialogue_runner.review_due(room):
            return False
        with self._room_queue_lock:
            if room.id in self._room_workers:
                return False
        review = dialogue_runner.pending_review(room)
        if review is None:
            return False
        self._resume_paperclip_review_async(room, review)
        return True

    def _drive_paperclip_chat_async(self, room, *, text, author, origin_channel, message_id, request_id,
                                    team_discussion=False, allow_auto_execute=None, max_hops=None, try_orchestrate=False,
                                    review_id=None):
        follows_review = try_orchestrate and bool(_REVIEW_CONTINUE.fullmatch(text.strip()))
        starts_review = review_id is None and message_id is not None and dialogue_runner.is_discovery_request(text)

        def pending_followup():
            if not follows_review:
                return None
            if (room.d.get("paperclip") or {}).get("active_task"):
                return None
            review = dialogue_runner.pending_review(room)
            return review["review_id"] if review else None

        # Bind queued continuations to this review even if a preceding worker finishes it.
        with self.lock:
            queued_review_id = review_id or pending_followup()
            queued_review_source = (self._queued_review_sources.get(room.id)
                                    if follows_review and not (room.d.get("paperclip") or {}).get("active_task") else None)
            duplicate_search = False
            if starts_review:
                previous = dialogue_runner.pending_review(room)
                if previous and previous["state"] not in ("stale", "incomplete"):
                    queued_review_id = previous["review_id"]
                    duplicate_search = previous.get("dedup_key") == dialogue_runner.chat_request_key(room, message_id, request_id)
                else:
                    self._queued_review_sources[room.id] = message_id

        def _on_delta(_delta, total):
            partial = chat_dialogue.visible_chat_partial(total)
            if partial.casefold().startswith("consultando archivo"):
                partial = ""
            # Replace incomplete Unicode surrogate pairs from escaped JSON fragments.
            partial = partial[:2400].encode("utf-8", "replace").decode("utf-8")
            with self.lock:
                pc = room.d.get("paperclip") or {}
                run = pc.get("specialist_run") or pc.get("chat_run")
                if not run or run.get("partial_text") == partial:
                    return
                run["partial_text"] = partial
                live = self._live_state(room)
            self.broadcast("live_delta", {"room_id": room.id, "live": live})

        def _worker():
            progress = lambda: self.broadcast("room_update", {"room_id": room.id})
            try:
                if duplicate_search:
                    return
                selected_review_id = queued_review_id
                if selected_review_id is None and queued_review_source is not None:
                    review = (room.d.get("paperclip") or {}).get("pending_review") or {}
                    if review.get("message_id") != queued_review_source:
                        return
                    selected_review_id = review["review_id"]
                selected_review_id = selected_review_id or pending_followup()
                if selected_review_id:
                    def current():
                        review = dialogue_runner.pending_review(room)
                        return (review and review["review_id"] == selected_review_id
                                and not room.d.get("blocked")
                                and not (room.d.get("paperclip") or {}).get("active_task")
                                and dialogue_runner.review_due(room))

                    if current() and self._services_ready(room, f"review:{selected_review_id}", wait=True, current=current):
                        dialogue_runner.resume_review(
                            room, review_id=selected_review_id, message_id=message_id, request_id=request_id,
                            on_progress=progress, on_delta=_on_delta,
                        )
                    return

                request = dict(text=text, author=author, origin_channel=origin_channel, message_id=message_id,
                               request_id=request_id, team_discussion=team_discussion,
                               allow_auto_execute=allow_auto_execute, max_hops=max_hops, try_orchestrate=try_orchestrate)
                if not self._services_ready(room, f"chat:{message_id}", wait=True, remember_chat=request):
                    return
                orch = None
                if try_orchestrate:
                    orch = paperclip_engine.orchestrate_from_chat(
                        room,
                        text=text,
                        author=author,
                        origin_channel=origin_channel,
                        message_id=message_id,
                        request_id=request_id,
                        on_progress=lambda: self.broadcast("room_update", {"room_id": room.id}),
                        on_delta=_on_delta,
                    )
                if orch is None and try_orchestrate and origin_channel == "master" and paperclip_engine.use_master_reply(room, text, message_id):
                    paperclip_engine.reply_as_master(room, text=text, message_id=message_id,
                                                     on_progress=lambda: self.broadcast("room_update", {"room_id": room.id}),
                                                     on_delta=_on_delta)
                elif orch is None:
                    proceed_followup = bool(try_orchestrate and paperclip_engine.is_proceed_command(text))
                    paperclip_engine.handle_chat_message(
                        room,
                        text=text,
                        author=author,
                        origin_channel=origin_channel,
                        message_id=message_id,
                        request_id=request_id,
                        team_discussion=team_discussion or proceed_followup,
                        allow_auto_execute=(automation.delegated(room) if (allow_auto_execute is None and proceed_followup) else allow_auto_execute),
                        max_hops=max_hops,
                        on_progress=lambda: self.broadcast("room_update", {"room_id": room.id}),
                        on_delta=_on_delta,
                    )
            except Exception as exc:
                try:
                    with self.lock:
                        if dialogue_runner.is_free_rate_limit(exc):
                            dialogue_runner.report_free_rate_limit(
                                room, exc, reply_to=message_id,
                                dedup_key=dialogue_runner.chat_request_key(room, message_id, request_id),
                            )
                            return
                        room.event("Sistema", f"El turno de chat falló: {str(exc)[:240]}", technical=True, engine="paperclip")
                        if origin_channel == "master":
                            paperclip_engine.orchestrator_announce(
                                room,
                                f"No pude completar este turno: {str(exc)[:200]}",
                                reply=message_id,
                                evidence={"kind": "turn_error"},
                            )
                except Exception:
                    pass
            finally:
                if starts_review:
                    with self.lock:
                        if self._queued_review_sources.get(room.id) == message_id:
                            self._queued_review_sources.pop(room.id)
                self.broadcast("room_update", {"room_id": room.id})

        self._enqueue_room_job(room.id, _worker)

    def _drive_paperclip_async(self, room, *, mode="step"):
        turn = self._service_turn(room, mode)
        with self._pc_worker_lock:
            if room.id in self._pc_workers:
                return
            previous, deadline, _ = self._pc_retries.get(room.id, (None, 0, 0))
            if previous == turn and time.monotonic() < deadline:
                return
            self._pc_workers.add(room.id)

        def current():
            if turn != self._service_turn(room, mode):
                return False
            task = (room.d.get("paperclip") or {}).get("active_task") or {}
            if mode == "step":
                return task.get("state") in ("ready", "retry_pending")
            return mode != "poll" or task.get("state") == "running"

        def _worker():
            try:
                if mode != "close" and not self._services_ready(room, turn, wait=True, current=current, mode=mode):
                    return
                if mode == "poll":
                    time.sleep(1.5)
                    paperclip_engine.reconcile(room)
                elif mode == "poll_chat":
                    time.sleep(5.0)
                    paperclip_engine.reconcile_chat_run(room)
                elif mode == "close":
                    result = paperclip_engine.orchestrator_auto_close(room)
                    if (result.get("integration") or {}).get("integrated"):
                        if room.d.get("github_deliveries"):
                            self._flush_github_deliveries_sync(room)
                        event = paperclip_engine.reserve_project_discovery(room)
                        if event:
                            self._drive_paperclip_chat_async(room, text="Busca ideas para empezar este proyecto desde cero",
                                                             author="MASTER IA", origin_channel="master", message_id=event,
                                                             request_id=f"next-project-stage-{event}", allow_auto_execute=False)
                        else:
                            followup = paperclip_engine.reserve_autonomous_followup(
                                room,
                                (result.get("integration") or {}).get("closed_task"),
                            )
                            if followup:
                                self._drive_paperclip_chat_async(
                                    room,
                                    text=followup["prompt"],
                                    author="MASTER IA",
                                    origin_channel="master",
                                    message_id=followup["event_id"],
                                    request_id=f"auto-chain-{followup['event_id']}",
                                    team_discussion=True,
                                    allow_auto_execute=True,
                                    max_hops=followup.get("max_hops"),
                                )
                elif mode == "sync":
                    if room.engine() == "paperclip" and room.engine_idle_check()[0]:
                        paperclip_engine.sync_team(room)
                else:
                    paperclip_engine.run_next_turn(room)
                with self._pc_worker_lock:
                    self._pc_retries.pop(room.id, None)
            except Exception as exc:
                with self._pc_worker_lock:
                    previous, _, delay = self._pc_retries.get(room.id, (None, 0, 0))
                    delay = min(30, 2 * delay) if previous == turn else 1
                    self._pc_retries[room.id] = (turn, time.monotonic() + delay, delay)
                try:
                    with self.lock:
                        room.event("Sistema", f"Paperclip detuvo el turno: {str(exc)[:240]}", technical=True,
                                   engine="paperclip", key=f"worker-error:{room.id}:{turn}:{mode}:{str(exc)[:160]}")
                except Exception:
                    pass
            finally:
                with self._pc_worker_lock:
                    self._pc_workers.discard(room.id)
                self.broadcast("room_update", {"room_id": room.id})

        threading.Thread(target=_worker, daemon=True).start()

    def _run_one_github_delivery(self, room, delivery):
        """Publish, optionally merge, and sync local branch under self.github_write."""
        grant = delivery["grant"]
        sha = delivery["sha"]

        def authorized():
            with self.lock:
                current = self.db.github_push_grant(room.d["common"]) if self.running else None
                if not current or current["id"] != grant["id"]:
                    raise ValueError("El permiso para publicar esta entrega ya no está activo.")
                return current

        def merge_authorized():
            check(authorized().get("merge"), "El permiso de merge del equipo ya no está activo.")

        try:
            result = github.publish_delivery(room.root, repo=grant["repo"], login=grant["login"],
                                             sha=sha, base=delivery["base"], source_branch=delivery["source_branch"],
                                             authorized=authorized)
            receipt = {"repo": result["repo"], "branch": result["branch"], "sha": sha, "ok": True}
            receipt.update(base=delivery["base"], source_branch=delivery["source_branch"], grant_id=grant["id"])
            detail = f"{', '.join(delivery['writers'])}: entrega {sha[:10]} publicada en {result['branch']}."
            try:
                if authorized().get("merge"):
                    merged = github.merge_reviewed_delivery(room.root, repo=grant["repo"], login=grant["login"],
                                                            sha=sha, base=delivery["base"], source_branch=delivery["source_branch"],
                                                            authorized=merge_authorized)
                    receipt["merge"] = merged
                    detail += f" PR #{merged['number']} {'integrado en GitHub.' if merged['merged'] else 'pendiente: ' + merged['detail']}"
                    merge_sha = merged.get("merge_commit_sha") if merged.get("merged") else ""
                    if merge_sha:
                        try:
                            with paperclip_engine._repo_lock(room.d["common"]):
                                if not (room.d.get("paperclip") or {}).get("active_task"):
                                    synced = github.sync_merged_branch(
                                        room.root,
                                        repo=grant["repo"],
                                        login=grant["login"],
                                        branch=delivery["source_branch"],
                                        expected_sha=sha,
                                        merge_commit_sha=merge_sha,
                                    )
                                    if synced.get("synced"):
                                        receipt["local_synced_sha"] = synced["sha"]
                        except (ValueError, OSError, subprocess.SubprocessError):
                            pass
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                why = str(exc)[:210] if isinstance(exc, ValueError) else "GitHub no confirmó el merge."
                receipt["merge"] = {"merged": False, "detail": why}
                detail += " Merge pendiente: " + why
        except Exception as exc:
            detail = str(exc)[:260] if isinstance(exc, ValueError) else "No se pudo completar la publicación."
            receipt = {"repo": grant["repo"], "branch": github.delivery_branch(sha), "sha": sha,
                       "ok": False, "detail": detail}
            detail = f"La entrega {sha[:10]} sigue guardada localmente. {detail}"
        finally:
            with self.lock:
                if self.running:
                    deliveries = room.d.get("github_deliveries") or []
                    if delivery in deliveries:
                        deliveries.remove(delivery)
                    room.d["github_last_push"] = receipt
                    room.event("GitHub", detail, key=f"github-delivery-{room.id}-{sha}", coordination=True,
                               revision=sha, task=delivery["task"], github_delivery=receipt)
                    self.broadcast("room_update", {"room_id": room.id})

    def _flush_github_deliveries_sync(self, room):
        """Synchronously drain pending GitHub deliveries before starting the next continuous round."""
        if not self.github_write.acquire(timeout=60):
            return
        try:
            while self.running:
                with self.lock:
                    waiting = list(room.d.get("github_deliveries") or [])
                if not waiting:
                    break
                self._run_one_github_delivery(room, waiting[0])
        finally:
            self.github_write.release()

    def _push_reviewed_delivery(self, room):
        """Run a previously closed delivery outside the chat lock, one GitHub write at a time."""
        waiting = room.d.get("github_deliveries") or []
        if not waiting or not self.github_write.acquire(blocking=False):
            return
        delivery = waiting[0]

        def worker():
            try:
                self._run_one_github_delivery(room, delivery)
            finally:
                self.github_write.release()

        threading.Thread(target=worker, daemon=True).start()

    def github_request(self, action, body):
        # Never hold the chat supervisor's lock while running network requests.
        if action == "login":
            with self.lock:
                check(self.github_login is None or self.github_login.poll() is not None,
                      "Termina la conexión en la ventana de GitHub CLI que ya está abierta.")
                self.github_login = github.start_login()
            return {"ok": True}
        if action == "repos":
            return github.repositories(body.get("query", ""), body.get("page", 1))
        if action == "status":
            with self.lock:
                room = self.db.rooms.get(body.get("room_id"))
            account, project = github.account(), None
            if room and account["connected"]:
                try:
                    project = github.project(room.root)
                except (ValueError, OSError, subprocess.TimeoutExpired):
                    project = {"detail": "No pude comprobar el origen de esta sala. Revisa origin y el acceso de tu cuenta."}
            response = {"account": account, "project": project}
            if room:
                with self.lock:
                    grant = self.db.github_push_grant(room.d["common"])
                    last = room.d.get("github_last_push")
                response["team_push"] = {"enabled": bool(grant), "repo": (grant or {}).get("repo", ""),
                                         "login": (grant or {}).get("login", ""),
                                         "merge": bool((grant or {}).get("merge")),
                                         "last": last if last and (not (project or {}).get("repo")
                                                                    or last["repo"] == project["repo"]) else None}
            return response

        if action == "team-push":
            enabled = body.get("enabled")
            check(type(enabled) is bool, "Indica si quieres permitir el push del equipo.")
            with self.lock:
                room = self.db.rooms.get(body.get("room_id"))
                check(room, "Elige el proyecto al que vas a dar acceso.")
                common = room.d["common"]
                if not enabled:
                    self.db.set_github_push_grant(common)
                    return {"enabled": False}
                before = self.db.github_push_grant(common)
            project = github.project(room.root)
            if not project or not project["can_push"]:
                raise ValueError("Tu cuenta conectada necesita permiso de escritura en el repositorio.")
            check(project["repo"] == body.get("repo") and project["login"] == body.get("login"),
                  "Cambió el repositorio o la cuenta. Vuelve a comprobar la conexión.")
            with self.lock:
                check(self.running and before == self.db.github_push_grant(common), "El permiso cambió. Vuelve a comprobarlo.")
                if not before or (before["repo"], before["login"]) != (project["repo"], project["login"]):
                    self.db.set_github_push_grant(common, repo=project["repo"], login=project["login"])
            return {"enabled": True}

        if action == "team-merge":
            enabled = body.get("enabled")
            check(type(enabled) is bool, "Indica si quieres permitir el merge del equipo.")
            with self.lock:
                room = self.db.rooms.get(body.get("room_id"))
                check(room, "Selecciona el proyecto de GitHub.")
                common = room.d["common"]
                grant = self.db.github_push_grant(common)
                check(grant, "Primero permite que el equipo publique entregas en GitHub.")
                if not enabled:
                    self.db.set_github_push_grant(common, repo=grant["repo"], login=grant["login"], grant_id=grant["id"])
                    return {"merge": False}
            project = github.project(room.root)
            check(project and project["can_push"] and (project["repo"], project["login"]) == (grant["repo"], grant["login"]),
                  "Vuelve a comprobar la cuenta y el repositorio de GitHub.")
            with self.lock:
                check(self.running and self.db.github_push_grant(common) == grant, "El permiso cambió. Vuelve a comprobarlo.")
                self.db.set_github_push_grant(common, repo=grant["repo"], login=grant["login"], grant_id=grant["id"], merge=True)
            return {"merge": True}

        if action == "retry-merge":
            if not self.github_write.acquire(blocking=False):
                raise ValueError("Hay otra operación de GitHub en curso.")
            try:
                with self.lock:
                    room = self.db.rooms.get(body.get("room_id"))
                    check(room, "Selecciona el proyecto de GitHub.")
                    last = room.d.get("github_last_push") or {}
                    grant = self.db.github_push_grant(room.d["common"]) or {}
                    check(grant.get("merge") and last.get("ok") and last.get("sha") == body.get("sha")
                          and last.get("grant_id") == grant["id"], "El permiso o la entrega cambió. Abre GitHub de nuevo.")

                def recheck():
                    with self.lock:
                        check(self.running and self.db.github_push_grant(room.d["common"]) == grant,
                              "Se revocó el permiso de merge del equipo.")

                result = github.merge_reviewed_delivery(room.root, repo=grant["repo"], login=grant["login"],
                                                        sha=last["sha"], base=last["base"], source_branch=last["source_branch"],
                                                        authorized=recheck)
                with self.lock:
                    if self.running:
                        last["merge"] = result
                        room.event("GitHub", f"PR #{result['number']} " + ("integrado." if result["merged"] else result["detail"]),
                                   coordination=True, revision=last["sha"])
                        self.broadcast("room_update", {"room_id": room.id})
                return {"merge": result}
            finally:
                self.github_write.release()

        check(action in ("clone", "publish"), "Acción de GitHub desconocida")
        login = body.get("login")
        check(isinstance(login, str) and login, "Vuelve a comprobar la cuenta de GitHub.")
        check(self.github_write.acquire(blocking=False), "Hay otra operación de GitHub en curso.")
        try:
            if action == "clone":
                objective = (body.get("objective") or "").strip()
                if objective:
                    safe(objective, max_len=1600)
                path = github.clone(body["repo"], self.db.home / "github", login=login)
                with self.lock:
                    check(self.running, "La sesión se ha cerrado.")
                    room = self.db.register_or_adopt(path, project_name=path.parent.name + "/" + path.name,
                                                     attach_starter_team=True, objective=objective)
                    self.broadcast("room_update", {"room_id": room.id})
                    return self.bootstrap(room.id)

            with self.lock:
                room = self.db.rooms.get(body.get("room_id"))
                check(room, "Elige el proyecto que quieres publicar.")
                st = room.status()
                check(not (st["task"] or st["paused"] or st["running"] or
                           any(room.d.get(k) for k in ("work", "job", "queue", "pending", "blocked"))),
                      "Resuelve la tarea o la pausa antes de publicar.")
                check(body["source_branch"] == st["target"], "Selecciona la rama de destino del proyecto.")
            return github.publish(room.root, repo=body["repo"], sha=body["sha"], branch=body["branch"],
                                  source_branch=body["source_branch"], login=login)
        finally:
            self.github_write.release()

    def dot_request(self, action, room_id):
        with self.lock:
            room = self.db.rooms.get(room_id)
            check(room, "Selecciona primero un proyecto.")
            check(action in ("enable", "disable", "status", "persist"), "Acción de coordinación desconocida.")
            channel = self.dot_channels.get(room_id)
            if action == "enable" and not channel:
                channel = personal_dot.Channel(
                    room, dot_link.registered(room), paperclip_chat=self._drive_paperclip_chat_async)
                self.dot_channels[room_id] = channel
            if action == "persist":
                check(channel, "Activa primero el canal en esta sala.")
                if not channel.link:
                    link = dot_link.enable(self.db.home, room_id, room.root, room.status()["target"])
                    try:
                        permanent = personal_dot.Channel(room, link, paperclip_chat=self._drive_paperclip_chat_async)
                    except Exception:
                        (dot_link.folder(room_id) / "link.json").unlink(missing_ok=True)
                        raise
                    channel.close()
                    self.dot_channels[room_id] = channel = permanent
            if action == "disable":
                dot_link.revoke(room_id)
                if channel:
                    self.dot_channels.pop(room_id).close()
                channel = None
            if action != "status":
                self.broadcast("room_update", {"room_id": room_id})
            if channel:
                return channel.info()
            if (dot_link.folder(room_id) / "link.json").exists():
                return {"enabled": True, "persistent": True, "prompt": dot_link.instruction(room_id),
                        "detail": "Dot Chat no ha podido leer el proyecto. El canal sigue habilitado."}
            return {"enabled": False, "prompt": "", "detail": ""}

    def broadcast(self, event_type, payload):
        msg = f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
        dead = []
        with self.sse_lock:
            for q in self.sse_clients:
                try:
                    q.append(msg)
                except Exception:
                    dead.append(q)
            for q in dead:
                if q in self.sse_clients:
                    self.sse_clients.remove(q)

    def room_summary(self, room):
        d = room.d
        evs = room.events(15)
        last_msg = next((e for e in reversed(evs) if e.get("human") or e.get("member")
                         or e.get("personal_dot") or e.get("notice")), None)
        if not last_msg and evs:
            last_msg = evs[-1]
        live = self._live_state(room)
        members = [self.db.members[m] for m in d["members"] if m in self.db.members]
        task_badge = None
        now = time.time()
        cached = self._status_cache.get(room.id)
        if cached and cached[0] == d.get("stamp") and now - cached[1] < 4.0:
            task_badge = cached[2]
        else:
            if room.engine() == "paperclip":
                pc_active = (d.get("paperclip") or {}).get("active_task")
                if pc_active and pc_active.get("state") not in ("closed", "cancelled"):
                    task_badge = f"PC {pc_active['issue_id']} · {pc_active['phase']}"
                else:
                    task_badge = "Paperclip"
            else:
                try:
                    st = room.status()
                    if st.get("task"):
                        task_badge = f"{st['task']['id']} · {st['task']['phase']}"
                    elif st.get("paused"):
                        task_badge = "En pausa"
                except Exception:
                    task_badge = "Revisar Git"
            self._status_cache[room.id] = (d.get("stamp"), now, task_badge)
        return {
            "id": room.id,
            "name": d["name"],
            "root": room.root,
            "engine": room.engine(),
            "blocked": d["blocked"],
            "member_count": len(members),
            "avatars": [{"name": m["name"], "avatar": m.get("avatar", "✨"), "color": m.get("color", "#8b5cf6")} for m in members[:4]],
            "last_author": last_msg["author"] if last_msg else "",
            "last_text": (_event_excerpt(last_msg, 75) if last_msg else "Sin mensajes aún"),
            "last_at": last_msg["at"] if last_msg else d.get("stamp", 0),
            "task_badge": task_badge,
            "pending_provider_sync": (d.get("paperclip") or {}).get("pending_provider_sync"),
            "live": live,
        }

    def _cached_room_state(self, room):
        stamp = room.d.get("stamp")
        now = time.time()
        cached = self._state_cache.get(room.id)
        if cached and cached[0] == stamp and (now - cached[1]) < 2.5:
            return cached[2], cached[3]
        kit_status, state_full = room.state()
        self._state_cache[room.id] = (stamp, now, kit_status, state_full)
        return kit_status, state_full

    def _enrich_events(self, evs, live, *, all_evs=None):
        ref_pool = all_evs if all_evs is not None else evs
        event_by_id = {e["id"]: e for e in ref_pool}
        diffs = {e["revision"]: e for e in ref_pool if e.get("diff_card") and e.get("revision")}
        combined = {ev.get("sha") for e in ref_pool for ev in (e.get("evidence") or {},) if ev.get("kind") == "fix"}
        agent_replies = {}
        failed_msgs = set()
        completed_locally = set()
        for e in ref_pool:
            if (e.get("member") or e.get("specialist")) and e.get("reply") and not e.get("internal_coordination"):
                agent_replies.setdefault(e["reply"], []).append(e["author"])
            if e.get("failed_for"):
                failed_msgs.add(e["failed_for"])
            if e.get("completed_for"):
                completed_locally.add(e["completed_for"])

        enriched = []
        for e in evs:
            item = dict(e)
            evidence = item.get("evidence") or {}
            if evidence.get("kind") in ("chat_reply", "specialist_advice", "master_answer"):
                # Project old replies at read time so the saved conversation remains intact.
                visible = chat_dialogue.parse_dialogue_response(item["text"])
                item["text"] = visible["text"]
                item["evidence"] = {**evidence, **{k: visible[k] for k in (
                    "proposal", "stance", "incomplete_metadata") if visible.get(k)}}
            if evidence.get("kind") == "fix" and (diff := diffs.get(evidence.get("sha"))):
                parts = diff["text"].split("\n", 2)
                if len(parts) == 3:
                    item["diff_preview"] = parts[2][:20000]
                    item["diff_truncated"] = len(parts[2]) > 20000
                    item["diff_event_id"] = diff["id"]
            elif item.get("diff_card") and item.get("revision") in combined:
                # The normal chat already shows this diff under the message's evidence.
                if len(item["text"].split("\n", 2)) == 3 and len(item["text"]) <= 20000:
                    item["folded_into_message"] = True
            ref_id = e.get("responds_to") or e.get("reply")
            if ref_id and ref_id in event_by_id:
                ref_ev = event_by_id[ref_id]
                item["quote"] = {
                    "id": ref_id,
                    "author": ref_ev["author"],
                    "text": _event_excerpt(ref_ev, 110),
                }
            if e.get("member") and e["member"] in self.db.members:
                m = self.db.members[e["member"]]
                item["avatar"] = m.get("avatar", "✨")
                item["color"] = m.get("color", "#8b5cf6")
                item.setdefault("profile", m.get("profile", ""))
            if e.get("human"):
                readers = agent_replies.get(e["id"], [])
                if e["id"] in failed_msgs and not readers:
                    item["receipt"] = "failed"
                elif readers:
                    item["receipt"] = "read"
                    item["read_by"] = readers
                elif e["id"] in completed_locally:
                    item["receipt"] = "local"
                elif live.get("active") and live.get("reply") == e["id"]:
                    item["receipt"] = "typing"
                else:
                    item["receipt"] = "sent"
            enriched.append(item)
        return enriched

    def _review_target(self, room, branch, pending_review):
        app_path, app_revision = self._application_checkout
        revision = (pending_review or {}).get("revision", "")
        if not revision or (pending_review or {}).get("state") in ("stale", "incomplete"):
            now = time.monotonic()
            key = (room.id, branch)
            cached = self._review_target_cache.get(key)
            if cached and now - cached[0] < 2.5:
                revision = cached[1]
            else:
                try:
                    revision = git(room.root, "rev-parse", "refs/heads/" + branch if branch else "HEAD")
                except (OSError, ValueError, subprocess.SubprocessError):
                    revision = ""
                self._review_target_cache[key] = (now, revision)
        return {
            "path": room.root, "branch": branch, "revision": revision,
            "application_path": app_path, "application_revision": app_revision,
            "matches_application": bool(app_path and os.path.normcase(app_path) == os.path.normcase(room.root)),
        }

    def _room_runtime_meta(self, room, *, include_files=True):
        d = room.d
        kit_status, conf, state_full = None, None, None
        try:
            kit_status, state_full = self._cached_room_state(room)
            conf = state_full.get("config")
        except Exception as exc:
            kit_status = {"error": str(exc), "task": None, "paused": False, "available": ["backend", "frontend", "review"]}

        job = d.get("job")
        job_card = None
        if job and job.get("state") in ("ready", "error") and job.get("phase"):
            diff_txt = ""
            if job["state"] == "ready" and job["phase"] == "execute" and d.get("work"):
                w = d["work"]
                try:
                    if isinstance(job["answer"].get("files"), dict):
                        parts = []
                        for fp, fc in job["answer"]["files"].items():
                            old = source(room.root, job["sha"], fp)
                            parts.extend(difflib.unified_diff(old.splitlines(), fc.splitlines(), "a/" + fp, "b/" + fp, lineterm=""))
                        diff_txt = "\n".join(parts)
                    else:
                        old = source(room.root, job["sha"], w["path"])
                        diff_txt = "\n".join(
                            difflib.unified_diff(
                                old.splitlines(),
                                job["answer"]["content"].splitlines(),
                                "a/" + w["path"],
                                "b/" + w["path"],
                                lineterm="",
                            )
                        )
                except Exception:
                    diff_txt = ""
            m_owner = self.db.members.get(job["mid"], {})
            job_card = {
                "run": job["run"],
                "state": job["state"],
                "candidate": bool(job.get("candidate")),
                "phase": job["phase"],
                "sha": job.get("sha", ""),
                "agent": m_owner.get("name", "Agente"),
                "avatar": m_owner.get("avatar", "✨"),
                "path": (d.get("work") or {}).get("path", ""),
                "text": (job.get("answer") or {}).get("text", ""),
                "decision": (job.get("answer") or {}).get("decision", ""),
                "diff": diff_txt,
            }

        draft = d.get("draft")
        valid_draft = None
        if (
            draft
            and not kit_status.get("task")
            and draft.get("message") == room.last_human()
            and draft.get("state") == kit_status.get("state_commit")
        ):
            valid_draft = draft

        default_mid = recipient(room) if d["members"] else None
        default_agent = self.db.members.get(default_mid) if default_mid else None
        retry_info = None
        if not job and not d["blocked"] and not d["pending"] and d["members"]:
            pr = pending_retry(room)
            if pr:
                retry_info = {
                    "message_id": pr[0],
                    "mid": pr[1],
                    "agent_name": self.db.members[pr[1]]["name"] if pr[1] in self.db.members else "",
                }

        tracked_files = None
        if include_files:
            try:
                head_ref = "refs/heads/" + kit_status["target"] if kit_status.get("target") else "HEAD"
                fc = self._files_cache.get(room.id)
                if fc and fc[0] == kit_status.get("state_commit") and time.time() - fc[1] < 12.0:
                    tracked_files = fc[2]
                else:
                    tracked_files = list_tracked_files(room.root, head_ref, limit=220)
                    self._files_cache[room.id] = (kit_status.get("state_commit"), time.time(), tracked_files)
            except Exception:
                tracked_files = []

        info, team = automation.presentation(room, kit_status, state_full)
        pc_status = paperclip_engine.status_view(
            room, config=conf,
            files=[f["path"] for f in (tracked_files if tracked_files is not None
                                     else (self._files_cache.get(room.id) or (None, None, []))[2])],
        )
        review = dialogue_runner.pending_review(room) if room.engine() == "paperclip" else None
        if pc_status is not None and review:
            pc_status["pending_review"] = {
                "id": review["review_id"], "state": review["state"], "revision": review["revision"],
                "retry_at": review.get("retry_after_until"), "agent": review.get("agent"),
            }
        return {
            "automation": info,
            "engine": room.engine(),
            "service_status": dict(self._service_status.get(room.id) or {}),
            "paperclip": pc_status,
            "review_target": self._review_target(room, kit_status.get("target", ""), review),
            "personal_dot_enabled": room.id in self.dot_channels,
            "team": team,
            "agent_setup": d.get("agent_setup"),
            "team_assessment": {"revision": conf["inspected"], "risk": conf["brief"]["risk"],
                                "complexity": conf["brief"]["complexity"]} if conf else None,
            "id": room.id,
            "name": d["name"],
            "root": room.root,
            "blocked": d["blocked"],
            "pending": bool(d["pending"]),
            "limits": d["limits"],
            "usage": {
                "count": d["count"],
                "tokens": d["tokens"],
                "reserved": d["reserved"],
                "tools": d["tools"],
                "cost_usd": round(float(d.get("cost_usd") or 0.0), 5),
            },
            "members": [self.db.members[m] for m in d["members"] if m in self.db.members],
            "default_recipient": {"id": default_mid, "name": default_agent["name"], "provider": default_agent["provider"]}
            if default_agent
            else None,
            "kit_status": kit_status,
            "task_needs": conf["brief"]["task_needs"] if conf else ["backend"],
            "project_needs": conf["brief"]["needs"] if conf else ["backend"],
            "work": {"path": d["work"]["path"]} if d["work"] else None,
            "draft": valid_draft,
            "job_card": job_card,
            "retry": retry_info,
            "files": tracked_files,
        }

    def serialize_room(self, room):
        evs = room.events(180)
        live = self._live_state(room)
        enriched_events = self._enrich_events(evs, live)
        payload = self._room_runtime_meta(room, include_files=True)
        # Resolve origin on a full room load, not on every streamed update.
        payload["github_repo"] = github.linked_repository(room.root)
        payload["events"] = enriched_events
        payload["live"] = live
        return payload

    def serialize_room_delta(self, room, after_id=0):
        evs = room.events(180)
        live = self._live_state(room)
        enriched = self._enrich_events(evs, live)
        new_events = [item for item in enriched if int(item.get("id") or 0) > int(after_id or 0)]
        receipts = {item["id"]: item.get("receipt") for item in enriched if item.get("human") and item.get("receipt")}
        meta = self._room_runtime_meta(room, include_files=False)
        meta.pop("files", None)
        meta["room_id"] = room.id
        meta["after_id"] = int(after_id or 0)
        meta["events"] = new_events
        meta["updated_events"] = [item for item in enriched if item.get("service_incident")
                                  and item["id"] <= meta["after_id"]]
        meta["receipts"] = receipts
        meta["live"] = live
        meta["room_summary"] = self.room_summary(room)
        meta["budget"] = self.db.get_budget_summary()
        return meta

    def bootstrap(self, room_id=None):
        with self.lock:
            if room_id and room_id in self.db.rooms:
                self.active_room_id = room_id
                if self.db.get_prefs().get("last_room_id") != room_id:
                    self.db.set_prefs(last_room_id=room_id)
            elif self.active_room_id not in self.db.rooms:
                self.active_room_id = next(iter(self.db.rooms), None)
            if self.active_room_id and not self.db.get_prefs().get("last_room_id"):
                self.db.set_prefs(last_room_id=self.active_room_id)
            active = self.db.rooms.get(self.active_room_id) if self.active_room_id else None
            attached = {mid for r in self.db.rooms.values() for mid in r.d["members"]}
            provisional = {item["mid"] for r in self.db.rooms.values() for item in r.d.get("specialists", [])} - attached
            data = self.serialize_room(active) if active else None
            names = {k: v["name"] for k, v in CATALOG.items()}
            if data:
                names.update({p["profile"]: p["role_name"] for p in data["team"]})
            return {
                "prefs": self.db.get_prefs(),
                "budget": self.db.get_budget_summary(),
                "preferred_provider": self.db.preferred_agent_provider(),
                "connections": self.db.list_connections(check_ollama=False),
                "templates": AGENT_TEMPLATES,
                "roster": [m for mid, m in self.db.members.items() if mid not in provisional],
                "catalog_profiles": names,
                "rooms": [self.room_summary(r) for r in self.db.rooms.values()],
                "active_room": data,
            }

    def loop(self, browser_proc=None):
        boot_time = time.time()
        while self.running:
            time.sleep(0.14)
            with self.lock:
                if self.running and time.monotonic() >= self._services_next_check:
                    self._services_next_check = time.monotonic() + 30
                    self._maybe_autostart_services()
                for room in list(self.db.rooms.values()):
                    finished = self.sv.tick(room)
                    self._push_reviewed_delivery(room)
                    channel = self.dot_channels.get(room.id)
                    if channel and channel.poll(self.sv):
                        finished = True
                    if room.engine() == "paperclip":
                        if self.client_seen and room.id == self.active_room_id and room.id not in self._checked_pending_ideas:
                            with self._room_queue_lock:
                                idle = room.id not in self._room_workers
                            if idle:
                                self._checked_pending_ideas.add(room.id)
                                owner = paperclip_engine.reserve_pending_idea(room)
                                if owner:
                                    self._drive_paperclip_chat_async(room, text=owner["text"], author="MASTER", origin_channel="master",
                                                                     message_id=owner["id"], request_id=f"resume-idea-{owner['id']}",
                                                                     try_orchestrate=True)
                        with self._room_queue_lock:
                            room_idle = room.id not in self._room_workers
                        if room_idle and self._check_pending_review(room):
                            room_idle = False
                        if room_idle and paperclip_engine.retry_blocked_prototype_due(room):
                            self._enqueue_room_job(
                                room.id,
                                lambda r=room: self._services_ready(r, "prototype", wait=True,
                                                                   current=lambda: paperclip_engine.retry_blocked_prototype_due(r))
                                and paperclip_engine.retry_blocked_prototype(
                                    r, on_progress=lambda rid=r.id: self.broadcast("room_update", {"room_id": rid})
                                ),
                            )
                        pc_block = room.d.get("paperclip") or {}
                        pc_chat = pc_block.get("chat_run")
                        if isinstance(pc_chat, dict) and pc_chat.get("state") == "pending_recovery":
                            self._drive_paperclip_async(room, mode="poll_chat")
                        pc_task = pc_block.get("active_task")
                        if pc_task and pc_task.get("state") == "running" and pc_task.get("active_run"):
                            self._drive_paperclip_async(room, mode="poll")
                        elif pc_task and pc_task.get("state") == "approved" and pc_task.get("phase") == "close":
                            self._drive_paperclip_async(room, mode="close")
                        elif (pc_task and pc_task.get("state") in ("ready", "retry_pending")
                                and pc_task.get("phase") in ("execute", "verify")
                                and (pc_task.get("retry_after_until") or 0) <= time.time()
                                and not pc_task.get("active_run")):
                            self._drive_paperclip_async(room, mode="step")
                    live = self._live_state(room)
                    sig = json.dumps(live, sort_keys=True, ensure_ascii=False)
                    if finished:
                        self._last_live_sig[room.id] = sig
                        self.broadcast("room_update", {"room_id": room.id})
                    elif sig != self._last_live_sig.get(room.id):
                        self._last_live_sig[room.id] = sig
                        self.broadcast("live_typing", {"room_id": room.id, "live": live})

            if self.auto_shutdown:
                if self.closing_at is not None and time.time() - self.closing_at >= 0.8:
                    self.shutdown()
                    break
                if browser_proc is not None and browser_proc.poll() is not None:
                    # Short grace in case browser handed off to existing daemon, check SSE/heartbeat
                    with self.sse_lock:
                        has_sse = len(self.sse_clients) > 0
                    if not has_sse and (self.client_seen or time.time() - boot_time > 5) and time.time() - self.last_heartbeat > 1.5:
                        self.shutdown()
                        break
                elif self.client_seen:
                    with self.sse_lock:
                        has_sse = len(self.sse_clients) > 0
                    if not has_sse and time.time() - self.last_heartbeat > 3.5:
                        self.shutdown()
                        break

    def shutdown(self):
        if not self.running:
            return
        self.running = False
        self._service_stop.set()
        try:
            self._session_file.unlink(missing_ok=True)
        except OSError:
            pass
        with self.lock:
            for channel in self.dot_channels.values():
                channel.close()
            self.dot_channels.clear()
            for room in self.db.rooms.values():
                if room.d.get("job") and room.d["job"].get("state") == "calling":
                    try:
                        self.sv.stop(room)
                    except Exception:
                        pass
                pc = room.d.get("paperclip")
                if isinstance(pc, dict) and pc.get("chat_run") and pc["chat_run"].get("state") != "pending_recovery":
                    if pc["chat_run"].get("dispatch_id"):
                        pc["chat_run"]["state"] = "pending_recovery"
                    else:
                        pc["chat_run"] = None
                    try:
                        room.save()
                    except Exception:
                        pass
            try:
                self.db.close()
            except Exception:
                pass
        if self.server:
            threading.Thread(target=self.server.shutdown, daemon=True).start()


def make_handler(backend, html_renderer):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _check_auth(self, parsed):
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in ("127.0.0.1", "localhost"):
                return False
            hdr = self.headers.get("X-DotChat-Token", "")
            q = parse_qs(parsed.query).get("token", [""])[0]
            return secrets.compare_digest(hdr or q, backend.token)

        def _json(self, data, status=HTTPStatus.OK):
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            check(0 <= length <= 524288, "Carga HTTP fuera de límite")
            return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path.startswith("/static/"):
                host = (self.headers.get("Host") or "").split(":")[0]
                if host not in ("127.0.0.1", "localhost"):
                    return self.send_error(HTTPStatus.FORBIDDEN)
                asset = static_resource(parsed.path)
                if asset is None:
                    return self.send_error(HTTPStatus.NOT_FOUND)
                content_type, content = asset
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(content)
                return
            if parsed.path == "/":
                q_tok = parse_qs(parsed.query).get("token", [""])[0]
                if not self._check_auth(parsed) or not secrets.compare_digest(q_tok, backend.token):
                    self.send_error(HTTPStatus.FORBIDDEN, "Sesion local protegida")
                    return
                backend.client_seen = True
                backend.closing_at = None
                backend.last_heartbeat = time.time()
                with backend.lock:
                    saved_theme = backend.db.get_prefs().get("theme", "pastel")
                try:
                    page = html_renderer(backend.token, theme=saved_theme).encode("utf-8")
                except TypeError:
                    page = html_renderer(backend.token).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Length", str(len(page)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(page)
                return

            if not self._check_auth(parsed):
                self._json({"error": "No autorizado"}, HTTPStatus.FORBIDDEN)
                return

            backend.client_seen = True
            backend.closing_at = None
            backend.last_heartbeat = time.time()
            qs = parse_qs(parsed.query)

            if parsed.path == "/api/stream":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                queue = []
                with backend.sse_lock:
                    backend.sse_clients.append(queue)
                try:
                    self.wfile.write(b"event: ready\ndata: {}\n\n")
                    self.wfile.flush()
                    last_ping = time.time()
                    while backend.running:
                        if backend.closing_at is None:
                            backend.last_heartbeat = time.time()
                        batch = []
                        with backend.sse_lock:
                            if queue:
                                batch = queue[:]
                                queue.clear()
                        if batch:
                            for chunk in batch:
                                self.wfile.write(chunk)
                            self.wfile.flush()
                        elif time.time() - last_ping > 3.0:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            last_ping = time.time()
                        time.sleep(0.08)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    with backend.sse_lock:
                        if queue in backend.sse_clients:
                            backend.sse_clients.remove(queue)
                return

            try:
                if parsed.path == "/api/bootstrap":
                    rid = qs.get("room_id", [None])[0]
                    return self._json(backend.bootstrap(rid))
                if parsed.path == "/api/room/delta":
                    rid = qs.get("room_id", [""])[0]
                    after_id = int(qs.get("after_id", ["0"])[0] or 0)
                    with backend.lock:
                        room = backend.db.rooms[rid]
                        return self._json(backend.serialize_room_delta(room, after_id=after_id))
                if parsed.path == "/api/connections":
                    with backend.lock:
                        return self._json(
                            {
                                "connections": backend.db.list_connections(check_ollama=True),
                                "prefs": backend.db.get_prefs(),
                                "budget": backend.db.get_budget_summary(),
                            }
                        )
                if parsed.path == "/api/file":
                    rid = qs.get("room_id", [""])[0]
                    fpath = qs.get("path", [""])[0]
                    with backend.lock:
                        room = backend.db.rooms[rid]
                        st = room.status()
                        head = git(room.root, "rev-parse", "refs/heads/" + st["target"])
                        content = source(room.root, head, fpath)
                        return self._json({"path": fpath, "content": content, "sha": head[:10]})
                if parsed.path == "/api/preview":
                    rid = qs.get("room_id", [""])[0]
                    with backend.lock:
                        room = backend.db.rooms[rid]
                        target = backend._cached_room_state(room)[0]["target"]
                    return self._json(preview.preview_data(room, target,
                                                          revision=qs.get("revision", [""])[0],
                                                          origin=qs.get("origin", [""])[0],
                                                          path=qs.get("path", [""])[0],
                                                          pin_sha=qs.get("pin_sha", [""])[0]))
                self._json({"error": "Ruta no encontrada"}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._json({"error": str(exc)[:300]}, HTTPStatus.BAD_REQUEST)

        def do_POST(self):
            parsed = urlparse(self.path)
            if not self._check_auth(parsed):
                self._json({"error": "No autorizado"}, HTTPStatus.FORBIDDEN)
                return
            backend.client_seen = True
            if parsed.path not in ("/api/closing", "/api/shutdown"):
                backend.closing_at = None
                backend.last_heartbeat = time.time()
            try:
                if parsed.path == "/api/closing":
                    if backend.auto_shutdown:
                        backend.closing_at = time.time()
                    return self._json({"ok": True})
                if parsed.path == "/api/shutdown":
                    threading.Thread(target=backend.shutdown, daemon=True).start()
                    return self._json({"ok": True})
                body = self._body()
                if parsed.path == "/api/heartbeat":
                    return self._json({"ok": True})

                if parsed.path.startswith("/api/github/"):
                    return self._json(backend.github_request(parsed.path.removeprefix("/api/github/"), body))

                if parsed.path == "/api/dot/open":
                    check(webbrowser.open("https://chatgpt.com/dots"), "Abre https://chatgpt.com/dots en tu navegador.")
                    return self._json({"ok": True})

                if parsed.path.startswith("/api/dot/"):
                    return self._json(backend.dot_request(parsed.path.removeprefix("/api/dot/"), body["room_id"]))

                if parsed.path == "/api/pick-folder":
                    chosen = pick_directory_native()
                    return self._json({"path": chosen})

                if parsed.path == "/api/connections/test":
                    prov = body.get("provider", "free")
                    alias = (body.get("alias") or "DEFAULT").strip().upper()
                    typed_key = (body.get("api_key") or "").strip()
                    custom_url = (body.get("custom_url") or "").strip()
                    model = (body.get("model") or "").strip()
                    saved_env = {}
                    with backend.lock:
                        if prov == "nvidia" and body.get("nvidia_transport", backend.db.get_prefs().get("nvidia_transport", "direct")) == "hermes":
                            hk, hurl, _ = backend.db.get_api_key("hermes", "DEFAULT")
                            selected = backend.db.rooms.get(body.get("room_id") or backend.active_room_id)
                            pc = (selected.d.get("paperclip") or {}) if selected else {}
                            nvidia_client = NvidiaHermesClient(pc.get("hermes_url") or hurl or "http://127.0.0.1:8642", hk, timeout=6)
                        elif prov == "nvidia":
                            saved_key, _, _ = backend.db.get_api_key(prov, alias)
                            nvidia_client = NvidiaNemotronClient(typed_key or saved_key, custom_url or NVIDIA_BASE_URL, timeout=6)
                        elif prov == "openrouter":
                            saved_key, saved_url, key_source = backend.db.get_api_key(prov, alias)
                            typed_key = typed_key or saved_key
                            custom_url = custom_url or saved_url
                        elif not typed_key and prov not in ("free", "ollama", "bridge"):
                            typed_key, saved_url, _ = backend.db.get_api_key(prov, alias)
                            custom_url = custom_url or saved_url
                        elif prov == "free":
                            saved_env = backend.db.build_provider_env({"provider": "free", "alias": "DEFAULT"})
                    if prov == "nvidia":
                        try:
                            required_model = None if model.lower() in ("auto", "smart", "") else model
                            info = nvidia_client.verify(required_model=required_model)
                            models = info.get("models", [])
                            selected_model = info.get("selected_model") or required_model
                            transport = "Hermes Agent" if isinstance(nvidia_client, NvidiaHermesClient) else "API de NVIDIA"
                            reply = f"Catálogo Nemotron disponible en {transport}."
                            if selected_model:
                                label = "Modelo solicitado" if required_model else "Selección automática"
                                reply += f" {label}: {selected_model}."
                            return self._json({"ok": True, "provider": "nvidia", "models": models,
                                               "selected_model": selected_model, "reply": reply, "detail": reply})
                        except HermesError as exc:
                            return self._json({"ok": False, "error": str(exc), "detail": str(exc)})
                    if prov == "openrouter":
                        client = OpenRouterFreeClient(typed_key, custom_url or "https://openrouter.ai/api/v1", timeout=6)
                        status = client.connection_status(required_model=None if model.lower() in ("auto", "smart", "") else model)
                        status["saved"] = bool(key_source == "vault" and typed_key == saved_key)
                        source = "guardada" if status["saved"] else ("del entorno" if key_source == "env" and typed_key == saved_key
                                                                   else "introducida" if typed_key else "ausente")
                        parts = [f"Clave {source}", "catálogo accesible" if status["catalog_accessible"] else "catálogo inaccesible",
                                 "credencial comprobada" if status["credential_verified"] else "credencial sin confirmar"]
                        status["detail"] = " · ".join(parts) + ". " + (status["detail"] if not status["ok"] else
                                                                        f"{len(status['models'])} modelos gratuitos.")
                        return self._json(status)
                    if prov == "paperclip":
                        t0 = time.monotonic()
                        try:
                            info = PaperclipClient(custom_url or "http://127.0.0.1:3100", typed_key, timeout=6.0).health()
                            ms = int((time.monotonic() - t0) * 1000)
                            return self._json({"ok": True, "ms": ms, "provider": "paperclip", "model": "paperclip",
                                               "reply": f"Paperclip operativo ({info.get('status', 'ok')})"})
                        except PaperclipError as exc:
                            return self._json({"ok": False, "error": str(exc)})
                    if prov == "hermes":
                        t0 = time.monotonic()
                        try:
                            info = HermesClient(custom_url or "http://127.0.0.1:8642", typed_key, timeout=6.0).verify(
                                required_model=model or None
                            )
                            ms = int((time.monotonic() - t0) * 1000)
                            return self._json({"ok": True, "ms": ms, "provider": "hermes",
                                               "model": (info["models"][0] if info["models"] else "hermes"),
                                               "reply": f"Hermes verificado ({len(info['models'])} modelos)"})
                        except HermesError as exc:
                            return self._json({"ok": False, "error": str(exc)})
                    return self._json(test_provider_ping(prov, typed_key, model, custom_url, saved_env))

                with backend.lock:
                    p = parsed.path
                    if p == "/api/projects/link":
                        room = backend.db.register_or_adopt(
                            body["path"],
                            project_name=body.get("project_name", ""),
                            attach_starter_team=body.get("starter_team", True),
                            objective=(body.get("objective") or "").strip()[:1600],
                        )
                        backend.active_room_id = room.id
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json(backend.bootstrap(room.id))

                    if p == "/api/prefs":
                        old_prefs = backend.db.get_prefs()
                        was_delegated = old_prefs.get("delegated") is True
                        previous_modes = {rm.id: paperclip_engine.room_llm_provider(rm) for rm in backend.db.rooms.values()
                                          if rm.engine() == "paperclip"}
                        prefs = backend.db.set_prefs(**body)
                        transport_changed = old_prefs.get("nvidia_transport", "direct") != prefs.get("nvidia_transport", "direct")
                        new_default = prefs.get("default_provider") if "default_provider" in body else None
                        change_all = new_default in ("openai", "openrouter", "free", "nvidia")
                        for rid, previous in previous_modes.items():
                            rm = backend.db.rooms[rid]
                            configured = (rm.d.get("paperclip") or {}).get("llm_provider") or previous
                            target = ("openrouter" if new_default == "free" else new_default) if change_all else configured
                            if configured != target or (target == "nvidia" and transport_changed):
                                paperclip_engine.set_room_provider(rm, target, previous_provider=previous)
                                if rm.engine_idle_check()[0]:
                                    backend._drive_paperclip_async(rm, mode="sync")
                        if transport_changed and prefs.get("nvidia_transport") == "hermes":
                            backend._maybe_autostart_services()
                        current = backend.db.rooms.get(body.get("room_id"))
                        if current and not was_delegated and prefs["delegated"] is True:
                            automation.accept_pending(current)
                        for rid in backend.db.rooms:
                            backend.broadcast("room_update", {"room_id": rid})
                        return self._json({
                            "prefs": prefs,
                            "preferred_provider": backend.db.preferred_agent_provider(),
                            "budget": backend.db.get_budget_summary(),
                            "connections": backend.db.list_connections(check_ollama=False),
                        })

                    if p == "/api/agents/apply-all":
                        prov = (body.get("provider") or "openai").strip().lower()
                        mod = (body.get("model") or "auto").strip() or "auto"
                        nvidia_transport = body.get("nvidia_transport", backend.db.get_prefs().get("nvidia_transport", "direct"))
                        previous_modes = {rm.id: paperclip_engine.room_llm_provider(rm) for rm in backend.db.rooms.values()
                                          if rm.engine() == "paperclip"}
                        if prov in ("openrouter", "free"):
                            orkey, _, _ = backend.db.get_api_key("openrouter", "DEFAULT")
                            check(bool(orkey), "Guarda primero tu clave gratuita de OpenRouter más abajo (es gratis, sin tarjeta) y vuelve a pulsar el botón.")
                            target_prov = "openrouter"
                        elif prov == "nvidia":
                            check(nvidia_transport in ("direct", "hermes"), "Elige la API de NVIDIA o Hermes Agent.")
                            if nvidia_transport == "direct":
                                check(bool(backend.db.get_api_key("nvidia", "DEFAULT")[0]),
                                      "Guarda la clave de NVIDIA en Conexiones o elige Hermes Agent si ya la tienes configurada allí.")
                            target_prov = "nvidia"
                        else:
                            target_prov = prov
                        count = backend.db.apply_provider_to_all(target_prov, mod)
                        if target_prov == "openrouter":
                            backend.db.set_prefs(default_provider="openrouter", free_primary="openrouter")
                        elif target_prov == "nvidia":
                            backend.db.set_prefs(default_provider="nvidia", nvidia_transport=nvidia_transport)
                        elif target_prov == "openai":
                            backend.db.set_prefs(default_provider="openai")
                        reconfigured_rooms = 0
                        for r_id, rm in backend.db.rooms.items():
                            if rm.engine() == "paperclip":
                                paperclip_engine.set_room_provider(rm, target_prov if target_prov in ("nvidia", "openrouter") else "openai",
                                                                  requested_model=mod, previous_provider=previous_modes[r_id])
                                reconfigured_rooms += 1
                                if rm.engine_idle_check()[0]:
                                    backend._drive_paperclip_async(rm, mode="sync")
                            backend.broadcast("room_update", {"room_id": r_id})
                        if target_prov == "nvidia" and nvidia_transport == "hermes":
                            backend._maybe_autostart_services()
                        data = backend.bootstrap(backend.active_room_id)
                        data["updated_agents"] = count
                        data["updated_rooms"] = reconfigured_rooms
                        data["active_mode"] = target_prov
                        return self._json(data)

                    if p == "/api/connections":
                        prov = body["provider"]
                        alias = (body.get("alias") or "DEFAULT").strip().upper()
                        if body.get("clear"):
                            backend.db.clear_api_key(prov, alias)
                        else:
                            backend.db.set_api_key(
                                prov,
                                api_key=body.get("api_key", ""),
                                alias=alias,
                                custom_url=body.get("custom_url", ""),
                            )
                        return self._json(
                            {
                                "connections": backend.db.list_connections(check_ollama=True),
                                "prefs": backend.db.get_prefs(),
                                "budget": backend.db.get_budget_summary(),
                            }
                        )

                    if p == "/api/agents/save":
                        rid = body.get("room_id")
                        room = backend.db.rooms.get(rid) if rid else None
                        if body.get("attach_existing"):
                            check(room, "Selecciona primero un proyecto")
                            room.attach(body["attach_existing"])
                        elif body.get("mid"):
                            mid = body["mid"]
                            if room:
                                check(mid in room.d["members"], "El agente pertenece a otra sala")
                                mid = teams.isolate_member(room, mid)
                            backend.db.update_member(
                                mid,
                                name=body["name"],
                                profile=body["profile"],
                                provider=body["provider"],
                                alias=body.get("alias", "DEFAULT"),
                                model=body.get("model", "auto"),
                                instructions=body.get("instructions", ""),
                                avatar=body.get("avatar", "✨"),
                                color=body.get("color", "#8b5cf6"),
                                custom_url=body.get("custom_url", ""),
                            )
                        else:
                            mid = backend.db.member(
                                body["name"],
                                body["profile"],
                                body.get("provider", "free"),
                                body.get("alias", "DEFAULT"),
                                body.get("model", "auto"),
                                body.get("instructions", ""),
                                avatar=body.get("avatar", ""),
                                color=body.get("color", ""),
                                custom_url=body.get("custom_url", ""),
                            )
                            if room:
                                room.attach(mid)
                        if room:
                            if room.engine() == "paperclip":
                                room.d["paperclip"]["team_synced"] = False
                                room.save()
                            backend.broadcast("room_update", {"room_id": room.id})
                        return self._json(backend.bootstrap(room.id if room else None))

                    if p == "/api/backup/create":
                        res = backup.create_backup(backend.db, output_dir=body.get("output_dir"))
                        return self._json(res)

                    if p == "/api/backup/verify":
                        res = backup.verify_backup(body["archive_path"])
                        return self._json(res)

                    if p == "/api/agents/detach":
                        room = backend.db.rooms[body["room_id"]]
                        room.detach(body["mid"])
                        if room.engine() == "paperclip":
                            room.d["paperclip"]["team_synced"] = False
                            room.save()
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json(backend.bootstrap(room.id))

                    room = backend.db.rooms[body["room_id"]]

                    if p in ("/api/paperclip/step", "/api/paperclip/reconcile") or (
                             p == "/api/paperclip/duel/start" and body.get("sync") is True):
                        mode = {"step": "step", "reconcile": "poll"}.get(p.rsplit("/", 1)[-1], p)
                        turn = backend._service_turn(room, mode)
                        if not backend._services_ready(room, turn, mode=mode):
                            backend._observe_service_recovery(room, turn)
                            raise ValueError("Esperando al servicio. Consulta el estado de conexión en la sala.")

                    if p.startswith("/api/work/") and p.rsplit("/", 1)[-1] in {
                            "retry", "discard", "apply", "auto", "turn", "replay", "integrate", "changes", "cancel", "withdraw", "team"}:
                        status = room.status()
                        d = room.d
                        job = d["job"] or {}
                        observed_run = job.get("run") if job.get("phase") and job.get("state") in ("ready", "error") else None
                        check(body.get("expected_state") == status["state_commit"]
                              and body.get("expected_task") == (status["task"] or {}).get("id")
                              and body.get("expected_run") == observed_run
                              and body.get("expected_op") == (d.get("pending") or [None, {}])[1].get("op")
                              and body.get("expected_message") == (d.get("draft") or {}).get("message"),
                              "Esta tarjeta ya no corresponde al turno actual. Se ha actualizado la sala.")

                    if p == "/api/send":
                        text = (body.get("text") or "").strip()
                        check(text, "Escribe un mensaje")
                        if room.adopt_preferred_engine():
                            backend._maybe_autostart_services()
                        if room.engine() == "paperclip":
                            pc_d = room.d.setdefault("paperclip", {})
                            chain = pc_d.get("auto_chain")
                            should_unpause = bool(
                                paperclip_engine.is_proceed_command(text)
                                or (
                                    paperclip_engine._AUTONOMOUS_ACTION_RE.search(text)
                                    and not paperclip_engine._PURE_QUESTION_RE.search(text)
                                    and not text.lstrip().startswith("¿")
                                    and not text.rstrip().endswith("?")
                                )
                            )
                            if isinstance(chain, dict):
                                chain["completed"] = 0
                                chain["consecutive_inconclusive"] = 0
                                if should_unpause:
                                    chain["paused"] = False
                                    room.d["blocked"] = False
                                room.save()
                            elif should_unpause and room.d.get("blocked"):
                                room.d["blocked"] = False
                                room.save()
                            req_id = body.get("request_id")
                            msg_id = room.human(text, body.get("reply"), request_id=req_id)
                            backend._drive_paperclip_chat_async(
                                room,
                                text=text,
                                author="MASTER",
                                origin_channel="master",
                                message_id=msg_id,
                                request_id=req_id,
                                allow_auto_execute=automation.delegated(room),
                                try_orchestrate=True,
                            )
                        else:
                            backend.sv.send(room, text, body.get("reply"))
                    elif p == "/api/consult":
                        mode = body.get("mode", "inspect")
                        check(mode in ("team", "search", "inspect"), "Consulta desconocida.")
                        if room.adopt_preferred_engine():
                            backend._maybe_autostart_services()
                        prompt_text = (
                            "@equipo Revisemos juntos el estado actual y propongamos mejoras concretas."
                            if mode == "team"
                            else "Busca mejoras"
                            if mode == "search"
                            else "Revisa el código"
                        )
                        if room.engine() == "paperclip":
                            review = dialogue_runner.pending_review(room) if mode == "search" else None
                            expected_review = body.get("pending_review_id")
                            if mode == "search" and (expected_review or (review and review["state"] not in ("stale", "incomplete"))):
                                if review and (not expected_review or expected_review == review["review_id"]):
                                    backend._resume_paperclip_review_async(room, review)
                                return self._json({
                                    "room": backend.serialize_room(room),
                                    "rooms": [backend.room_summary(r) for r in backend.db.rooms.values()],
                                    "budget": backend.db.get_budget_summary(),
                                })
                            pc_d = room.d.setdefault("paperclip", {})
                            chain = pc_d.setdefault("auto_chain", {})
                            chain["completed"] = 0
                            chain["consecutive_inconclusive"] = 0
                            chain["paused"] = False
                            room.d["blocked"] = False
                            room.save()
                            if mode != "team":
                                backend.check_project_action(room)
                            msg_id = room.human(prompt_text)
                            backend._drive_paperclip_chat_async(
                                room,
                                text=prompt_text,
                                author="MASTER",
                                origin_channel="master",
                                message_id=msg_id,
                                request_id=None,
                                team_discussion=True,
                                allow_auto_execute=mode == "search" and automation.delegated(room),
                            )
                        else:
                            backend.sv.send(room, prompt_text)
                    elif p == "/api/retry":
                        backend.sv.retry(room, int(body["message_id"]))
                    elif p == "/api/stop":
                        action = body.get("action") or ("resume" if room.d.get("blocked") else "stop")
                        if room.engine() == "paperclip":
                            pc_d = room.d.setdefault("paperclip", {})
                            chain = pc_d.setdefault("auto_chain", {})
                            task = pc_d.get("active_task")
                            if action == "stop":
                                room.d["blocked"] = True
                                chain["paused"] = True
                                chain["active"] = False
                                chain["finishing"] = False
                                if task and task.get("state") in ("running", "ready", "retry_pending"):
                                    paperclip_engine.pause_task(room, reason="Pausado por MASTER")
                                else:
                                    room.save()
                                paperclip_engine.orchestrator_announce(
                                    room,
                                    "Ciclo autónomo pausado. Pulsa «Reanudar» o escribe «Sigue» cuando quieras que el equipo continúe.",
                                    evidence={"kind": "auto_chain_paused"},
                                )
                            elif action == "resume":
                                if task and task.get("state") in ("paused", "blocked", "retry_pending"):
                                    result = paperclip_engine.resume_task(room)
                                    check(result.get("resumed") is not False,
                                          result.get("error") or "El encargo sigue detenido.")
                                room.d["blocked"] = False
                                chain["paused"] = False
                                chain["consecutive_inconclusive"] = 0
                                room.save()
                                review = dialogue_runner.pending_review(room) if not task else None
                                if review:
                                    backend._resume_paperclip_review_async(room, review)
                                elif not task and automation.delegated(room):
                                    prop = pc_d.get("last_proposal") or {}
                                    started_prop = False
                                    if prop.get("path") and prop.get("revision") and prop.get("based_on") and not prop.get("important"):
                                        try:
                                            paperclip_engine.start_chat_proposal(room, prop["revision"], prop["based_on"])
                                            started_prop = True
                                        except ValueError:
                                            started_prop = False
                                    if not started_prop:
                                        chain["active"] = True
                                        room.save()
                                        ev_id = paperclip_engine.orchestrator_announce(
                                            room,
                                            "Reanudo el ciclo continuo con el equipo para revisar lo aprendido y proponer la siguiente mejora.",
                                            evidence={"kind": "auto_chain_resumed"},
                                        )
                                        backend._drive_paperclip_chat_async(
                                            room,
                                            text="@equipo Reanudamos el ciclo continuo. Revisad los aprendizajes previos del chat y proponed la siguiente mejora concreta sobre el código.",
                                            author="MASTER IA",
                                            origin_channel="master",
                                            message_id=ev_id,
                                            request_id=f"auto-resume-{ev_id}",
                                            team_discussion=True,
                                            allow_auto_execute=True,
                                        )
                        else:
                            if action == "resume" and room.d["blocked"]:
                                backend.sv.resume(room, confirmed=body.get("confirmed") is True)
                            elif action == "stop" and not room.d["blocked"]:
                                backend.sv.stop(room)
                    elif p == "/api/new-discussion":
                        room.new_discussion()
                    elif p == "/api/limits":
                        room.limits(
                            int(body["calls"]),
                            int(body["seconds"]),
                            int(body["output"]),
                            int(body["total"]),
                        )
                    elif p == "/api/work/auto":
                        automation.start(room, authorize=body.get("authorize") is True, sha=body.get("sha"), path=body.get("path"))
                    elif p == "/api/work/team":
                        backend.check_project_action(room)
                        objective = (body.get("objective") or "").strip()[:1600]
                        try:
                            teams.reassess(room, objective, capacity=body.get("capacity"), configure_agents=True)
                        except TeamBudgetError as exc:
                            if not automation.delegated(room):
                                return self._json({"team_budget": {"current": exc.budget, "minimum": exc.minimum}})
                            # Planning points only. Keep the provider, round limits and user keys unchanged.
                            teams.reassess(room, objective, capacity=exc.minimum, configure_agents=True)
                        if room.engine() == "paperclip":
                            room.d["paperclip"]["team_synced"] = False
                            room.save()
                            backend._drive_paperclip_async(room, mode="sync")
                    elif p == "/api/work/cancel":
                        automation.cancel_permission(room, body["sha"], body["path"])
                    elif p == "/api/work/retry":
                        automation.retry(room)
                    elif p == "/api/work/integrate":
                        automation.integrate(room, body["sha"])
                    elif p == "/api/work/changes":
                        automation.changes(room, body["sha"], body["reason"])
                    elif p == "/api/work/withdraw":
                        check(room.id not in backend.sv.processes, "Hay una ejecución local en curso")
                        automation.withdraw(room, body["sha"], body["reason"], body.get("stopped"))
                    elif p == "/api/work/plan":
                        _, state = room.state()
                        needs = [x.strip() for x in body.get("needs", []) if x.strip()]
                        plan = plan_for(state["config"], needs)
                        return self._json({"plan": plan, "roles": [*plan["execute"], plan["verify"]]})
                    elif p == "/api/work/start":
                        draft = room.d.get("draft") if body.get("use_draft") else None
                        criteria = [x.strip() for x in body["criteria"] if x.strip()]
                        needs = [x.strip() for x in body["needs"] if x.strip()]
                        room.start(body["title"].strip(), criteria, needs, body["path"].strip(), body["bindings"], draft)
                    elif p == "/api/work/turn":
                        check(not (room.d.get("work") or {}).get("auto"), "El equipo ya coordina los turnos")
                        st = room.status()
                        t = st["task"]
                        check(t, "No hay ninguna tarea activa")
                        if t["phase"] in ("define", "close"):
                            room.coordinate()
                        else:
                            backend.sv.begin(room, operational=True)
                    elif p == "/api/work/apply":
                        check(not (room.d.get("work") or {}).get("auto"), "El equipo ya está validando la entrega")
                        room.apply()
                    elif p == "/api/work/discard":
                        check(not (room.d["job"] or {}).get("candidate"), "Hay una entrega que recuperar")
                        discard(room)
                    elif p == "/api/work/replay":
                        room.replay()
                    elif p == "/api/engine":
                        room.set_engine(body["engine"], body.get("config"), explicit=True)
                        if body["engine"] == "paperclip":
                            backend._maybe_autostart_services()
                    elif p == "/api/paperclip/health":
                        res = paperclip_engine.check_health(room, required_model=body.get("model"))
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"health": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/sync":
                        if room.engine() != "paperclip":
                            room.set_engine("paperclip", explicit=True)
                            backend._maybe_autostart_services()
                        res = paperclip_engine.sync_team(room, write_team_md=body.get("write_team_md") is True)
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"sync": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/coordinator":
                        res = paperclip_engine.configure_coordinator(room)
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"coordinator": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/start-proposal":
                        res = paperclip_engine.start_chat_proposal(room, body.get("revision"), body.get("event_id"))
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/approve-onboarding":
                        res = paperclip_engine.approve_pending_onboarding(room)
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"approved": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/submit":
                        extra_paths = body.get("extra_paths", [])
                        check(isinstance(extra_paths, list) and len(extra_paths) <= 4 and all(isinstance(path, str) for path in extra_paths),
                              "Selecciona hasta cuatro archivos adicionales.")
                        res = paperclip_engine.submit_request(
                            room,
                            title=body["title"],
                            criteria=body.get("criteria") or [body["title"]],
                            path=body["path"],
                            request_id=body.get("request_id"),
                            source_channel=body.get("source_channel", "chat"),
                            symbol=body.get("symbol", ""),
                            extra_paths=extra_paths,
                        )
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/step":
                        res = paperclip_engine.run_next_turn(room, test_command=body.get("test_command"))
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room),
                                           "budget": backend.db.get_budget_summary()})
                    elif p == "/api/paperclip/reconcile":
                        res = paperclip_engine.reconcile(room)
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/pause":
                        res = paperclip_engine.pause_task(room, reason=body.get("reason", "Pausado desde Dot Chat"))
                        pc_d = room.d.setdefault("paperclip", {})
                        chain = pc_d.setdefault("auto_chain", {})
                        chain["paused"] = True
                        chain["active"] = False
                        chain["finishing"] = False
                        room.d["blocked"] = True
                        room.save()
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/resume":
                        res = paperclip_engine.resume_task(room)
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/finish-release":
                        check(room.engine() == "paperclip", "Usa una sala de Paperclip para cerrar la versión.")
                        res = paperclip_engine.request_finish_release(room)
                        if res.get("action") == "run_final_polish":
                            backend._drive_paperclip_chat_async(
                                room,
                                text=res["prompt"],
                                author="MASTER IA",
                                origin_channel="master",
                                message_id=res["event_id"],
                                request_id=f"finish-release-{res['event_id']}",
                                team_discussion=True,
                                allow_auto_execute=True,
                            )
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/cancel":
                        res = paperclip_engine.cancel_task(room, reason=body.get("reason", "Cancelada desde Dot Chat"))
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/rooms/new-chat":
                        new_room = backend.db.create_chat_for_project(
                            room.root,
                            title=(body.get("title") or "").strip(),
                            engine="paperclip",
                        )
                        backend.active_room_id = new_room.id
                        backend.broadcast("room_update", {"room_id": new_room.id})
                        return self._json(backend.bootstrap(new_room.id))
                    elif p == "/api/paperclip/pin":
                        res = paperclip_engine.pin_profile(room, body["profile_id"], pinned=body.get("pinned", True))
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"profile": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/approve-large":
                        res = paperclip_engine.approve_large_change(room, body["sha"], origin_channel="master")
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"approved": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/integrate":
                        res = paperclip_engine.integrate_delivery(
                            room,
                            body["sha"],
                            test_command=body.get("test_command"),
                            github_pr_checks_pending=body.get("github_pr_checks_pending") is True,
                            perform_local_ff=body.get("perform_local_ff", True),
                            origin_channel="master",
                            publish_external=body.get("publish_external") is True,
                        )
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/rebuild":
                        res = paperclip_engine.rebuild_cache(room)
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/cleanup-orphans":
                        res = paperclip_engine.cleanup_orphan_agents(backend.db)
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"cleanup": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/duel/start":
                        if room.engine() != "paperclip":
                            room.set_engine("paperclip", explicit=True)
                            backend._maybe_autostart_services()
                        prompt_txt = (body.get("prompt") or "").strip()
                        req_path = (body.get("path") or "").strip()
                        extra_p = body.get("extra_paths") if isinstance(body.get("extra_paths"), list) else []
                        if body.get("sync") is True:
                            res = paperclip_engine.run_duel(
                                room,
                                prompt=prompt_txt,
                                path=req_path,
                                extra_paths=extra_p,
                                on_progress=lambda: backend.broadcast("room_update", {"room_id": room.id}),
                            )
                            backend.broadcast("room_update", {"room_id": room.id})
                            return self._json({"result": res, "room": backend.serialize_room(room)})
                        msg_id = room.human(prompt_txt or "⚔️ Lanza un Duelo A/B con dos enfoques del equipo")
                        def _duel_job(r=room, pt=prompt_txt, rp=req_path, ep=extra_p, mid=msg_id):
                            try:
                                if not backend._services_ready(r, f"duel:{mid}", wait=True):
                                    return
                                paperclip_engine.run_duel(
                                    r,
                                    prompt=pt,
                                    path=rp,
                                    extra_paths=ep,
                                    message_id=mid,
                                    on_progress=lambda: backend.broadcast("room_update", {"room_id": r.id}),
                                )
                            except Exception as exc:
                                r.event("Sistema", f"No se pudo completar el Duelo A/B: {str(exc)[:220]}", technical=True, engine="paperclip")
                            finally:
                                backend.broadcast("room_update", {"room_id": r.id})
                        backend._enqueue_room_job(room.id, _duel_job)
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"started": True, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/duel/choose":
                        res = paperclip_engine.choose_duel_winner(
                            room,
                            slot=body["slot"],
                            duel_id=body.get("duel_id", ""),
                            origin_channel="master",
                        )
                        if room.d.get("github_deliveries"):
                            backend._flush_github_deliveries_sync(room)
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/duel/discard":
                        res = paperclip_engine.discard_duel(room, duel_id=body.get("duel_id", ""))
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"result": res, "room": backend.serialize_room(room)})
                    elif p == "/api/paperclip/pairing":
                        res = paperclip_engine.configure_external_pairing(
                            room,
                            public_paperclip_url=body["public_url"],
                            channel=body.get("channel", "chatgpt-dot"),
                        )
                        backend.broadcast("room_update", {"room_id": room.id})
                        return self._json({"pairing": res, "room": backend.serialize_room(room)})
                    else:
                        return self._json({"error": "Acción desconocida"}, HTTPStatus.NOT_FOUND)

                    backend.broadcast("room_update", {"room_id": room.id})
                    if p == "/api/work/team":
                        fresh = backend.bootstrap(room.id)
                        return self._json({"room": fresh["active_room"], "rooms": fresh["rooms"],
                                           "roster": fresh["roster"], "catalog_profiles": fresh["catalog_profiles"],
                                           "budget": fresh["budget"]})
                    return self._json({
                        "room": backend.serialize_room(room),
                        "rooms": [backend.room_summary(r) for r in backend.db.rooms.values()],
                        "budget": backend.db.get_budget_summary(),
                    })
            except Exception as exc:
                self._json({"error": str(exc)[:320]}, HTTPStatus.BAD_REQUEST)

    return Handler


class _DesktopHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve_desktop(db, initial_repo=None, open_window=True, auto_shutdown=True, port=0):
    from .web_assets import render_html

    backend = ChatBackend(db, initial_repo=initial_repo, auto_shutdown=auto_shutdown)
    server = _DesktopHTTPServer(("127.0.0.1", port), make_handler(backend, render_html))
    backend.server = server
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/?token={backend.token}"
    try:
        (db.home / "session.json").write_text(
            json.dumps({"url": url, "pid": os.getpid(), "port": actual_port, "started": int(time.time())}),
            encoding="utf-8",
        )
    except OSError:
        pass

    browser_proc = None
    if open_window:
        browser_proc = launch_desktop_window(url, db.home / "app-window")

    watcher = threading.Thread(target=backend.loop, args=(browser_proc,), daemon=True)
    watcher.start()
    try:
        server.serve_forever(poll_interval=0.15)
    except KeyboardInterrupt:
        pass
    finally:
        backend.shutdown()
        try:
            (db.home / "session.json").unlink(missing_ok=True)
        except OSError:
            pass
        server.server_close()
    return url
