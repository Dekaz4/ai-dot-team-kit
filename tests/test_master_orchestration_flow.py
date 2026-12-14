"""Tests for MASTER IA real orchestration, visible agent dialogue, anti-silence & continuous learning."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import urllib.request

from dotchat import master_orchestrator as orchestrator, memory, paperclip_engine as engine, web_assets, webapp
from dotchat.hermes import HermesClient, profile_policy
from dotchat.paperclip import PaperclipClient, PaperclipError
from dotchat.store import DEFAULT_PREFS, StoreDB
from tests.test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo


class StudioContextTests(unittest.TestCase):
    def test_closure_verifies_starter_artifact_and_requires_matching_worktree(self):
        from types import SimpleNamespace
        from dotchat import studio_projects, studio_templates
        from dotchat.gitops import git

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            project, content = studio_templates.starter("Crea una CLI para obtener el inventario de una carpeta")
            git(root, "init", "-q", "-b", "main")
            for path, body in content.items():
                (root / path).write_bytes(body.encode())
            git(root, "add", "--", *content)
            git(root, "commit", "-qm", "Base")
            sha = git(root, "rev-parse", "HEAD")
            tests = studio_templates.verify_starter(project, content)
            self.assertTrue(tests["ok"], tests)
            project.update(sha=sha, tests=tests, status="verified", path=str(root), hashes=studio_projects._hashes(content))
            room = SimpleNamespace(root=str(root), d={"studio_project": project}, status=lambda: {"target": "main"})
            release, _ = orchestrator._release_snapshot(room, {})
            release["event_id"] = 45
            review = {"revision": sha, "release_id": 45, "inspected_paths": ["report.py"], "replies": [
                {"agent": "Vega", "text": "El inventario es estable.", "stance": "agree"},
                {"agent": "Lúa", "text": "La prueba incluye la ruta ausente.", "stance": "agree", "reviewer": True}]}
            proof = orchestrator._verified_release(room, {}, release, sha, review)
            self.assertEqual(proof["artifact"], "report.py")
            (root / "report.py").write_text("print(42)", encoding="utf-8")
            with self.assertRaises(ValueError):
                orchestrator._verified_release(room, {}, release, sha, review)

    def test_paused_release_keeps_receipt_uncertain_result_and_ignores_late_completion(self):
        from types import SimpleNamespace
        from dotchat.dialogue_runner import _suspend_release, reconcile_chat_run

        chain = {"finishing": True, "paused": True, "release": {"event_id": 7}}
        pc = {"auto_chain": chain}
        room = SimpleNamespace(d={"blocked": True, "paperclip": pc}, save=Mock())
        current = {"receipts": {"wire": {"response": {"text": "No repetir"}}}}
        review = {"release_id": 7, "review_id": "rev-7", "state": "running", "current": current}
        self.assertTrue(_suspend_release(room, pc, review)["paused"])
        self.assertIs(review["current"], current)
        review.update(state="uncertain")
        self.assertIsNone(_suspend_release(room, pc, review))
        self.assertEqual(review["state"], "uncertain")
        chain["finishing"] = False
        pc["chat_run"] = {"state": "pending_recovery", "run_id": "late", "release_id": 7}
        with patch.object(engine, "_pc", return_value=pc), patch.object(engine, "make_clients") as clients:
            self.assertEqual(reconcile_chat_run(room)["status"], "superseded")
            clients.assert_not_called()
        self.assertIsNone(pc["chat_run"])

    def test_nvidia_chat_context_requires_explicit_current_message_scope(self):
        from types import SimpleNamespace
        from dotchat.dialogue_runner import _dialogue_history

        recent = [{"text": "historial confidencial"}]
        closed = [{"title": "otra tarea"}]
        for project, combined in (({"title": "Facturación"}, False), (None, True)):
            room = SimpleNamespace(d={"studio_project": project})
            consent = {"approved": True, "data_scope": {"messages": True}}
            with patch.object(engine, "_combined", return_value=combined), \
                    patch.object(engine, "room_llm_provider", return_value="nvidia"), \
                    patch("dotchat.opencode_settings.public_settings", return_value={"consent": consent}):
                allowed = _dialogue_history(room, recent, closed, "Encargo")
                self.assertEqual(allowed["recent_thread"], recent)
                self.assertEqual(allowed["recent_closed_tasks"], closed)
                for approved, messages in ((True, False), (False, True), (True, None)):
                    consent.update(approved=approved, data_scope={"messages": messages})
                    payload = _dialogue_history(room, recent, closed, "Encargo")
                    self.assertEqual(payload, {"current_request": "Encargo", "recent_thread": [],
                                               "recent_closed_tasks": []})


class MasterOrchestrationFlowTests(unittest.TestCase):
    def test_short_status_question_uses_persisted_task_without_model(self):
        task = {"issue_id": "DEMO-2", "title": "Corregir el saludo", "phase": "execute",
                "implementer": {"name": "Vega"}, "state": "retry_pending"}
        self.room.d["paperclip"]["active_task"] = task
        message = self.room.human("¿Cómo va?")
        with patch.object(engine, "make_clients", side_effect=AssertionError("unexpected external call")):
            result = engine.orchestrate_from_chat(self.room, text="¿Cómo va?", message_id=message)
        self.assertEqual(result["action"], "status")
        status = next(e for e in self.room.events(10) if e["id"] == result["event_id"])
        self.assertIn("Vega", status["text"])
        self.assertIn("pendiente de reintento", status["text"])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.home = self.base / "home"
        self.base_sha = _init_git_repo(self.repo)
        self.hermes_srv = MockHermesServer()
        self.pc_srv = MockPaperclipServer()
        self.db = StoreDB(self.home)
        self.db.set_prefs(delegated=True, auto_work=True)
        self.room = self.db.register_or_adopt(self.repo, project_name="orch-flow", attach_starter_team=True)
        self.db.set_api_key("paperclip", "", custom_url=self.pc_srv.url)
        self.db.set_api_key("hermes", self.hermes_srv.api_key, custom_url=self.hermes_srv.url)
        self.room.set_engine("paperclip", {"base_url": self.pc_srv.url, "hermes_url": self.hermes_srv.url})
        engine.sync_team(self.room)

    def tearDown(self):
        try:
            self.db.close()
        except Exception:
            pass
        self.hermes_srv.close()
        self.pc_srv.close()
        self.tmp.cleanup()

    def _seed_ideas(self, selected=None):
        idea = {
            "name": "SwipeMicro",
            "audience": "Viajeros diarios",
            "problem": "Fricción para crear microhábitos.",
            "difference": "Deslizar una tarjeta en 2 minutos.",
            "prototype": "Un HTML offline con 3 tarjetas y swipe.",
            "validation": "Recorrer 3 tarjetas sin red.",
        }
        other = {**idea, "name": "ClickCheck", "prototype": "Un comprobador de contraste con 2 inputs."}
        pc = self.room.d["paperclip"]
        ev = self.room.event("MASTER IA", "Ideas listas", coordination=True)
        pc["idea_board"] = {"ideas": [idea, other], "selected": selected, "event_id": ev, "next_question": "" if selected else "¿1 o 2?"}
        self.room.save()
        return pc["idea_board"]

    def test_sigue_continua_reintenta_launch_blocked_prototype_without_monologue(self):
        self._seed_ideas(selected=1)
        for cmd in ("Sigue", "Continúa", "Reintenta", "avanza"):
            self.assertFalse(engine.use_master_reply(self.room, cmd, None), f"{cmd} must not go to reply_as_master")

        board = self.room.d["paperclip"]["idea_board"]
        with patch.object(engine, "submit_request", side_effect=PaperclipError("connection", "No se pudo conectar con Paperclip.")):
            res_block = engine.orchestrate_from_chat(self.room, text="Sigue", message_id=self.room.human("Sigue"))
        self.assertEqual(res_block["action"], "prototype_blocked")
        self.assertTrue(board["prototype_retry_pending"])
        self.assertEqual(engine.room_phase(self.room), "prototype_retry_pending")

        msg_id = self.room.human("Sigue")
        with patch.object(engine, "reply_as_master", side_effect=AssertionError("Must not call reply_as_master")):
            res_ok = engine.orchestrate_from_chat(self.room, text="Sigue", message_id=msg_id)
        self.assertEqual(res_ok["action"], "prototype_submitted")
        self.assertFalse(board.get("prototype_retry_pending"))
        self.assertIsNotNone(board.get("prototype_issue"))
        self.assertIsNotNone(self.room.d["paperclip"]["active_task"])
        self.assertEqual(self.room.d["paperclip"]["active_task"]["path"], "prototype.html")

    def test_background_retry_blocked_prototype_recovers_automatically(self):
        board = self._seed_ideas(selected=1)
        board["prototype_retry_pending"] = True
        board["prototype_retry_count"] = 1
        board["prototype_retry_after"] = int(time.time()) - 5
        self.room.save()
        self.assertTrue(engine.retry_blocked_prototype_due(self.room))

        res = engine.retry_blocked_prototype(self.room)
        self.assertTrue(res["retried"])
        self.assertEqual(res["result"]["action"], "prototype_submitted")
        self.assertFalse(board.get("prototype_retry_pending"))
        self.assertEqual(self.room.d["paperclip"]["active_task"]["path"], "prototype.html")

    def test_busca_mejoras_respects_selected_idea_and_visible_debate_after_prototype_exists(self):
        board = self._seed_ideas(selected=1)
        with patch.object(engine, "consult_specialist", side_effect=AssertionError("Must not re-compare ideas")):
            res = engine.handle_chat_message(self.room, text="Busca mejoras", author="MASTER", message_id=self.room.human("Busca mejoras"))
        self.assertEqual(res["action"], "prototype_submitted")
        self.assertIsNotNone(board.get("prototype_issue"))

        # Owner supplied the prototype separately. Retire the existing request and its repository lease.
        engine.cancel_task(self.room, reason="El propietario aporta el prototipo")
        (self.repo / "prototype.html").write_text("<!doctype html><h1>SwipeMicro</h1>\n", encoding="utf-8")
        from dotchat.gitops import git
        git(self.repo, "add", "prototype.html")
        git(self.repo, "-c", "user.name=Demo", "-c", "user.email=demo@localhost", "commit", "-qm", "Add prototype")
        self.room.save()

        turns = {"n": 0}

        def debate_proto(body):
            turns["n"] += 1
            if turns["n"] == 1:
                return {"state": "completed", "text": json.dumps({
                    "text": "@Brais Propongo añadir botón de reinicio en prototype.html:1.",
                    "proposal": {"path": "prototype.html", "goal": "Añadir botón de reinicio", "criteria": ["Reinicia la cola de 3 tarjetas"]},
                })}
            return {"state": "completed", "text": json.dumps({
                "stance": "agree",
                "text": "@Vega Web De acuerdo con añadir el reinicio en prototype.html.",
            })}

        self.hermes_srv.next_response = debate_proto
        msg2 = self.room.human("Busca mejoras")
        res2 = engine.handle_chat_message(self.room, text="Busca mejoras", author="MASTER", message_id=msg2, team_discussion=True)
        self.assertGreaterEqual(len(res2["replies"]), 2)
        chat_events = [e for e in self.room.events(30) if e["id"] in [r["event_id"] for r in res2["replies"]]]
        self.assertTrue(chat_events and all(not e.get("internal_coordination") for e in chat_events))
        self.assertEqual(self.room.d["paperclip"]["active_task"]["path"], "prototype.html")

    def test_anti_silence_when_advance_idea_board_engineering_consult_fails(self):
        self._seed_ideas(selected=None)
        hermes_fail = Mock()
        hermes_fail.chat_completion.side_effect = RuntimeError("Hermes timeout")
        res = engine.advance_idea_board(
            self.room,
            message_id=self.room.human("Elige tú"),
            choose_only=True,
            hermes_client=hermes_fail,
        )
        self.assertEqual(res["action"], "idea_selected")
        events = self.room.events(20)
        kinds = [(e.get("evidence") or {}).get("kind") for e in events]
        self.assertIn("coverage_assigned", kinds)
        self.assertIn("coverage_unavailable", kinds)
        self.assertEqual(kinds[-1], "idea_selected")

    def test_continuous_default_feedback_learning_and_two_inconclusive_stop(self):
        self.assertEqual(DEFAULT_PREFS["autonomous_cycles"], -1)
        self.assertEqual(self.db.get_prefs()["autonomous_cycles"], -1)

        memory.remember_room(
            self.db,
            self.room.id,
            "Aprendizaje en prototype.html: usar botones claros y atajos de teclado.",
            author="Brais",
            kind="learned_cycle",
            ref="sha001",
        )
        # Continuous (-1) chains indefinitely while not paused and injects learned feedback into team prompt
        f1 = engine.reserve_autonomous_followup(self.room, {"path": "prototype.html", "integrated_sha": "sha111"})
        self.assertIsNotNone(f1)
        self.assertEqual(f1["cycle"], 2)
        self.assertIn("Aprendizaje en prototype.html", f1["prompt"])
        self.assertTrue(self.room.d["paperclip"]["auto_chain"]["active"])

        # Pausing stops further chaining cleanly
        self.room.d["paperclip"]["auto_chain"]["paused"] = True
        self.room.d["blocked"] = True
        self.room.save()
        self.assertIsNone(engine.reserve_autonomous_followup(self.room, {"path": "prototype.html", "integrated_sha": "sha222"}))

        # Resume and verify 2 consecutive inconclusive discussions auto-pause empty loops
        self.room.d["paperclip"]["auto_chain"]["paused"] = False
        self.room.d["blocked"] = False
        self.room.save()
        self.hermes_srv.next_response = {"state": "completed", "text": "No veo cambios concretos todavía."}
        engine.handle_chat_message(self.room, text="@equipo Busca mejoras", author="MASTER", message_id=self.room.human("Busca mejoras 1"), team_discussion=True)
        self.assertEqual(self.room.d["paperclip"]["auto_chain"]["consecutive_inconclusive"], 1)
        self.assertFalse(self.room.d["paperclip"]["auto_chain"].get("paused"))
        engine.handle_chat_message(self.room, text="@equipo Busca mejoras", author="MASTER", message_id=self.room.human("Busca mejoras 2"), team_discussion=True)
        self.assertTrue(self.room.d["paperclip"]["auto_chain"]["paused"])
        self.assertIsNone(engine.reserve_autonomous_followup(self.room, {"path": "prototype.html", "integrated_sha": "sha333"}))

        # Budget 0 stops after 1 cycle; budget 3 stops with summary on 3rd integration
        self.room.d["paperclip"]["auto_chain"] = {"completed": 0, "limit": 3, "last_sha": "", "paused": False, "consecutive_inconclusive": 0}
        self.room.save()
        self.db.set_prefs(autonomous_cycles=0)
        self.assertIsNone(engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": "shaz0"}))

        self.db.set_prefs(autonomous_cycles=3)
        b1 = engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": "sha_b1"})
        b2 = engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": "sha_b2"})
        b3 = engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": "sha_b3"})
        self.assertEqual((b1["cycle"], b2["cycle"], b3), (2, 3, None))
        self.assertTrue(any((e.get("evidence") or {}).get("kind") == "auto_chain_completed" for e in self.room.events(10)))

    def test_api_stop_pauses_and_resumes_continuous_paperclip_room(self):
        backend = webapp.ChatBackend(self.db, initial_repo=self.repo, auto_shutdown=False)
        srv = webapp._DesktopHTTPServer(("127.0.0.1", 0), webapp.make_handler(backend, web_assets.render_html))
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base_url = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            def call_api(method, path, payload=None):
                data = json.dumps(payload).encode("utf-8") if payload is not None else None
                req = urllib.request.Request(
                    base_url + path,
                    data=data,
                    headers={"Content-Type": "application/json", "X-DotChat-Token": backend.token},
                    method=method,
                )
                with urllib.request.urlopen(req, timeout=8) as r:
                    return json.loads(r.read().decode("utf-8"))

            self.room.d["paperclip"]["auto_chain"] = {"completed": 1, "limit": -1, "active": True, "paused": False}
            self.room.save()

            paused = call_api("POST", "/api/stop", {"room_id": self.room.id, "action": "stop"})
            self.assertTrue(paused["room"]["blocked"])
            self.assertTrue(self.room.d["paperclip"]["auto_chain"]["paused"])
            self.assertFalse(self.room.d["paperclip"]["auto_chain"]["active"])
            self.assertTrue(any((e.get("evidence") or {}).get("kind") == "auto_chain_paused" for e in self.room.events(10)))

            with patch.object(backend, "_drive_paperclip_chat_async") as drive:
                resumed = call_api("POST", "/api/stop", {"room_id": self.room.id, "action": "resume"})
            self.assertFalse(resumed["room"]["blocked"])
            self.assertFalse(self.room.d["paperclip"]["auto_chain"]["paused"])
            drive.assert_called_once()
        finally:
            backend.shutdown()
            srv.shutdown()
            srv.server_close()

    def test_hermes_payload_disables_exec_approval_and_paperclip_skips_noop_patch(self):
        pol = profile_policy("developer", "execute", ["app.py"])
        self.assertFalse(pol["interactive"])
        self.assertEqual(pol["exec_approval"], "never")

        hc = HermesClient(self.hermes_srv.url, self.hermes_srv.api_key)
        seen_payloads = []
        with patch.object(hc, "_request_json", side_effect=lambda m, p, payload=None, **kw: (seen_payloads.append((m, p, payload)) or {"state": "completed", "text": "ok"})):
            hc.start_run("run-1", "gpt-6.2-sol", [{"role": "user", "content": "hola"}], pol)
        run_calls = [pl for m, p, pl in seen_payloads if p == "/v1/runs"]
        self.assertEqual(len(run_calls), 1)
        self.assertFalse(run_calls[0]["interactive"])
        self.assertEqual(run_calls[0]["exec_approval"], "never")
        self.assertEqual(run_calls[0]["approval_mode"], "never")
        self.assertFalse(run_calls[0]["allow_exec"])
        self.assertTrue(run_calls[0]["disable_shell"])

        import hashlib
        cid = "00000000-0000-4000-8000-000000000001"
        room_id = "room-noop"
        identity = hashlib.sha256(f"{room_id}\0profile:review".encode("utf-8")).hexdigest()
        existing = {
            "id": "ag-1",
            "name": "Brais",
            "role": "qa",
            "title": "Revisión",
            "capabilities": "Revisar",
            "adapterType": "hermes_gateway",
            "adapterConfig": {"model": "gpt-6.2-sol"},
            "metadata": {
                "source": "dotchat",
                "dotchat_room_id": room_id,
                "dotchat_identity": identity,
                "profile_id": "review",
                "role_kind": "verify",
                "dotchat_project_id": "proj-1",
                "dotchat_member_id": None,
                "dotchat_role_profile_id": "review",
                "dotchat_requested_provider": "openai",
                "dotchat_requested_model": "auto",
            },
        }
        pc = PaperclipClient("http://127.0.0.1:3100")
        calls = []

        def fake_req(method, path, body=None, **_):
            calls.append((method, path))
            if (method, path) == ("GET", f"/api/companies/{cid}/agents"):
                return {"items": [existing]}
            self.fail(f"Should not issue {method} {path}")

        with patch.object(pc, "_request_json", side_effect=fake_req):
            pc.sync_agent(cid, {
                "profile_id": "review",
                "room_id": room_id,
                "project_id": "proj-1",
                "name": "Brais",
                "role": "Revisión",
                "role_kind": "verify",
                "responsibility": "Revisar",
                "adapterType": "hermes_gateway",
                "adapterConfig": {"model": "gpt-6.2-sol", "apiKey": "secret-redacted"},
            })
        self.assertEqual(calls, [("GET", f"/api/companies/{cid}/agents")])

    def test_cancelled_prototype_and_stale_block_are_cleared_and_integrate_saves_learned_cycle(self):
        board = self._seed_ideas(selected=1)
        # Simulate cancelled prototype leaving legacy pointer + stale offline message + closed README in history
        board["prototype_issue"] = "cancelled-proto-1"
        board["prototype_block"] = "No se pudo conectar con Paperclip."
        pc = self.room.d["paperclip"]
        pc["history"].append({"issue_id": "cancelled-proto-1", "path": "prototype.html", "state": "cancelled"})
        pc["history"].append({"issue_id": "readme-1", "path": "README.md", "state": "closed", "integrated_sha": self.base_sha})
        self.room.save()

        # status_view & room_phase reconcile stale pointers cleanly
        sv = engine.status_view(self.room, config=self.room.state()[1]["config"], files=["README.md"])
        self.assertIsNone(board.get("prototype_issue"))
        self.assertIsNone(board.get("prototype_block"))
        self.assertEqual(sv["room_phase"], "idea_selected_unstarted")
        self.assertNotIn("No se pudo conectar con Paperclip", sv["next_step"]["detail"])

        # Launch real prototype and cancel it -> cancel_task must also clear prototype_issue
        res = engine.orchestrate_from_chat(self.room, text="Sigue", message_id=self.room.human("Sigue"))
        self.assertEqual(res["action"], "prototype_submitted")
        self.assertIsNotNone(board.get("prototype_issue"))
        engine.cancel_task(self.room, reason="Prueba de cancelación")
        self.assertIsNone(board.get("prototype_issue"))
        self.assertIsNone(board.get("prototype_block"))
        self.assertEqual(engine.room_phase(self.room), "idea_selected_unstarted")

        # Integrate an improvement -> verify learned_cycle memory is persisted
        sub = engine.submit_request(self.room, title="Mejorar saludo", criteria=["Ok"], path="app.py")
        self.assertFalse(sub["duplicate"])
        self.hermes_srv.next_response = {
            "state": "completed",
            "text": json.dumps({
                "text": "Saludo mejorado.",
                "path": "app.py",
                "base_sha": self.base_sha,
                "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}],
            }),
        }
        d1 = engine.run_next_turn(self.room)
        sha = d1["delivery"]["sha"]
        self.hermes_srv.next_response = {
            "state": "completed",
            "text": json.dumps({"decision": "approve", "sha": sha, "text": "Verificar casos nulos."}),
        }
        engine.run_next_turn(self.room)
        closed = engine.orchestrator_auto_close(self.room)
        self.assertTrue(closed["integration"]["integrated"])
        learned = [n for n in memory.get_room_memory(self.db, self.room.id, limit=20) if n.get("kind") == "learned_cycle"]
        self.assertTrue(any("app.py" in n["text"] and "Verificar casos nulos" in n["text"] for n in learned))

    def test_close_worker_flushes_github_deliveries_before_chaining_next_round(self):
        backend = webapp.ChatBackend(self.db, initial_repo=self.repo, auto_shutdown=False)
        try:
            self.room.d["github_deliveries"] = [{"sha": "a" * 40, "base": "b" * 40, "source_branch": "main",
                                                 "task": "T1", "writers": ["Sofia"], "grant": {"id": "g1", "repo": "sol/demo", "login": "sol"}}]
            order = []
            closed = {"path": "prototype.html", "integrated_sha": "a" * 40}
            result = {"acted": True, "integration": {"integrated": True, "closed_task": closed}}
            with (
                patch.object(engine, "orchestrator_auto_close", return_value=result),
                patch.object(backend, "_flush_github_deliveries_sync", side_effect=lambda r: order.append("flush")),
                patch.object(engine, "reserve_project_discovery", return_value=None),
                patch.object(engine, "reserve_autonomous_followup", side_effect=lambda r, ct: order.append("followup")),
            ):
                # Exercise the real worker. Running its cleanup inline deadlocks the registration lock.
                backend._drive_paperclip_async(self.room, mode="close")
                with backend._room_queue_lock:
                    workers = tuple(backend._worker_threads)
                for worker in workers:
                    worker.join(timeout=5)
                    self.assertFalse(worker.is_alive(), "The closure worker did not finish")
                self.assertNotIn(self.room.id, backend._pc_workers)
            self.assertEqual(order, ["flush", "followup"])
        finally:
            backend.shutdown()

    def test_studio_status_and_followup_never_invent_work(self):
        for command in ("Sigue, ¿no?", "sigue, no?", "Continúa, ¿no?", "@Dekaz, sigue, ¿no?"):
            self.assertTrue(engine.is_proceed_command(command))
        self.assertFalse(engine.is_proceed_command("No sigas"))
        self.room.d["studio_project"] = {"title": "Facturación", "sha": self.base_sha, "tests": {"ok": True},
                                          "objective": "Crear una factura.", "next_step": "Abrir la aplicación."}
        with patch.object(engine, "make_clients", side_effect=AssertionError("unexpected external call")):
            for command in ("¿Y ahora?", "Hola???", "sigue, ¿no?"):
                msg = self.room.human(command)
                first = engine.orchestrate_from_chat(self.room, text=command, message_id=msg)
                again = engine.orchestrate_from_chat(self.room, text=command, message_id=msg)
                self.assertEqual(first["action"], "status")
                self.assertEqual(first["event_id"], again["event_id"])
                event = next(e for e in self.room.events(10) if e["id"] == first["event_id"])
                self.assertIn("Facturación", event["text"])
                self.assertIn(self.base_sha[:10], event["text"])
                self.assertIn("Abrir la aplicación", event["text"])
        self.assertFalse(self.room.d["paperclip"].get("active_task"))

    def test_studio_release_truncation_retries_once_then_recovers_legacy_state(self):
        pc = self.room.d["paperclip"]
        chain = pc["auto_chain"] = {"finishing": True, "active": True, "release_stage": "final_polish"}
        self.assertEqual(orchestrator.release_status(self.room)["state"], "incomplete")
        seen = []

        def truncated(body):
            seen.append(body)
            return {"state": "completed", "finish_reason": "length", "text": "No publicar nunca este fragmento"}

        self.hermes_srv.next_response = truncated
        message = self.room.human("Sigue, ¿no?")
        result = engine.orchestrate_from_chat(self.room, text="Sigue, ¿no?", message_id=message)
        duplicate = engine.orchestrate_from_chat(self.room, text="Sigue, ¿no?", message_id=message)
        self.assertEqual(duplicate["result"]["action"], "already_finishing")
        self.assertEqual(result["action"], "resume_release")
        self.assertEqual(result["result"]["status"], "incomplete")
        self.assertEqual(len(seen), 2)
        self.assertNotEqual(seen[0]["run_id"], seen[1]["run_id"])
        self.assertIn("-compact", seen[1]["run_id"])
        self.assertFalse(chain["finishing"])
        self.assertFalse(chain["active"])
        self.assertEqual(chain["release"]["revision"], self.base_sha)
        self.assertEqual(chain["release_stage"], "incomplete")
        self.assertEqual(pc["pending_review"]["state"], "incomplete")
        self.assertFalse(any("nunca este fragmento" in e["text"] for e in self.room.events(15)))
        with patch.object(engine, "make_clients", side_effect=AssertionError("unexpected external call")):
            status = engine.orchestrate_from_chat(self.room, text="y ahora", message_id=self.room.human("y ahora"))
            event = next(e for e in self.room.events(10) if e["id"] == status["event_id"])
            self.assertIn("incompleta", event["text"])
        self.hermes_srv.next_response = {"state": "completed", "text": '{"text":"Todo bien.","stance":"agree"}'}
        engine.orchestrate_from_chat(self.room, text="Sigue", message_id=self.room.human("Sigue"))
        self.assertEqual(chain["release_stage"], "blocked")
        self.assertFalse(pc.get("active_task"))

    def test_studio_release_git_failure_never_claims_success(self):
        with patch("dotchat.gitops.git", side_effect=ValueError("Git unavailable")):
            result = engine.request_finish_release(self.room)
        self.assertFalse(result["released"])
        self.assertIn("Git", result["detail"])
        self.assertEqual(orchestrator.release_status(self.room)["state"], "blocked")
        self.assertFalse(any((e.get("evidence") or {}).get("kind") == "release_ready" for e in self.room.events(10)))

    def test_studio_release_requires_integrated_proof_and_independent_review(self):
        engine.submit_request(self.room, title="Mejorar saludo", criteria=["Añadir exclamación"], path="app.py")
        self.hermes_srv.next_response = {"state": "completed", "text": json.dumps({
            "text": "Saludo mejorado.", "path": "app.py", "base_sha": self.base_sha,
            "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}],
        })}
        delivery = engine.run_next_turn(self.room)["delivery"]
        sha = delivery["sha"]
        self.hermes_srv.next_response = {"state": "completed", "text": json.dumps(
            {"decision": "approve", "sha": sha, "text": "Saludo comprobado."})}
        engine.run_next_turn(self.room)
        self.assertTrue(engine.orchestrator_auto_close(self.room)["integration"]["integrated"])
        reserved = engine.request_finish_release(self.room)
        self.assertEqual(engine.request_finish_release(self.room)["action"], "already_finishing")
        self.hermes_srv.next_response = {"state": "completed", "text": '{"text":"Criterio verificado.","stance":"agree"}'}
        engine.handle_chat_message(self.room, text=reserved["prompt"], author="MASTER IA",
                                   message_id=reserved["event_id"], team_discussion=True)
        proof = orchestrator.release_status(self.room)
        self.assertEqual(proof["state"], "done", proof)
        self.assertEqual(proof["artifact"], "app.py")
        self.assertEqual(proof["tests"], delivery["tests"])
        self.assertTrue(proof["artifact_sha"])
        self.assertFalse(self.room.d["paperclip"]["auto_chain"]["active"])

    def test_finish_release_drains_active_task_polishes_and_stops_cleanly(self):
        html = web_assets.render_html("tok")
        self.assertIn('id="btnFinishRelease"', html)
        self.assertIn("Finalizar versión", html)

        backend = webapp.ChatBackend(self.db, initial_repo=self.repo, auto_shutdown=False)
        srv = webapp._DesktopHTTPServer(("127.0.0.1", 0), webapp.make_handler(backend, web_assets.render_html))
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base_url = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            def call_api(method, path, payload=None):
                data = json.dumps(payload).encode("utf-8") if payload is not None else None
                req = urllib.request.Request(
                    base_url + path,
                    data=data,
                    headers={"Content-Type": "application/json", "X-DotChat-Token": backend.token},
                    method=method,
                )
                with urllib.request.urlopen(req, timeout=8) as r:
                    return json.loads(r.read().decode("utf-8"))

            # 1. A generic model claim cannot certify an untested repository.
            with patch.object(backend, "_drive_paperclip_chat_async") as drive:
                r_idle = call_api("POST", "/api/paperclip/finish-release", {"room_id": self.room.id})
            self.assertEqual(r_idle["result"]["action"], "run_final_polish")
            chain = self.room.d["paperclip"]["auto_chain"]
            self.assertTrue(chain["finishing"])
            self.assertEqual(chain["release_stage"], "final_polish")
            drive.assert_called_once()

            self.hermes_srv.next_response = {"state": "completed", "text": "La versión ya es utilizable tal cual, no hacen falta más cambios."}
            engine.handle_chat_message(self.room, text="@equipo Cierre de versión", author="MASTER IA", message_id=r_idle["result"]["event_id"], team_discussion=True)
            self.assertFalse(chain["finishing"])
            self.assertTrue(chain["paused"])
            self.assertEqual(chain["release_stage"], "blocked")
            self.assertFalse(any((e.get("evidence") or {}).get("kind") == "release_ready" for e in self.room.events(10)))

            # 2. Paused active task -> finish-release resumes -> drains -> final_polish -> wrapup -> /api/stop cancels finishing
            sub = engine.submit_request(self.room, title="Cambio pendiente", criteria=["Ok"], path="app.py")
            engine.pause_task(self.room, reason="Pausa previa")
            r_drain = call_api("POST", "/api/paperclip/finish-release", {"room_id": self.room.id})
            self.assertEqual(r_drain["result"]["action"], "draining_active_task")
            self.assertEqual(self.room.d["paperclip"]["active_task"]["state"], "ready")
            self.assertTrue(chain["finishing"])
            self.assertEqual(chain["release_stage"], "draining")

            # After draining integrates, reserve_autonomous_followup advances to final_polish
            self.room.d["paperclip"]["active_task"] = None
            self.room.save()
            f_polish = engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": self.base_sha})
            self.assertIsNotNone(f_polish)
            self.assertEqual(chain["release_stage"], "final_polish")

            # A different unverified receipt must not complete the release.
            self.assertIsNone(engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": "sha_polish2"}))
            self.assertFalse(chain["finishing"])
            self.assertTrue(chain["paused"])
            self.assertEqual(chain["release_stage"], "blocked")

            # 3. Hard stop via /api/stop cancels an active finishing cycle immediately
            chain["finishing"] = True
            chain["active"] = True
            chain["paused"] = False
            self.room.save()
            call_api("POST", "/api/stop", {"room_id": self.room.id, "action": "stop"})
            self.assertFalse(chain["finishing"])
            self.assertTrue(chain["paused"])
        finally:
            backend.shutdown()
            srv.shutdown()
            srv.server_close()

    def test_integrate_transplants_after_same_tree_remote_merge_and_reconcile_recovers_reopened(self):
        from dotchat.gitops import git

        sub = engine.submit_request(self.room, title="Mejorar saludo lineal", criteria=["Ok"], path="app.py")
        self.assertFalse(sub["duplicate"])
        self.hermes_srv.next_response = {
            "state": "completed",
            "text": json.dumps({
                "text": "Cambio listo.",
                "path": "app.py",
                "base_sha": self.base_sha,
                "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}],
            }),
        }
        d1 = engine.run_next_turn(self.room)
        sha = d1["delivery"]["sha"]
        self.hermes_srv.next_response = {
            "state": "completed",
            "text": json.dumps({"decision": "approve", "sha": sha, "text": "Aprobado sobre rama separada."}),
        }
        engine.run_next_turn(self.room)

        # Advance local main with a merge commit keeping the exact same tree as self.base_sha (simulating remote PR #1 merge sync)
        base_tree = git(self.repo, "rev-parse", f"{self.base_sha}^{{tree}}")
        merged_main = git(
            self.repo,
            "-c", "user.name=GitHub", "-c", "user.email=noreply@github.com",
            "commit-tree", base_tree, "-p", self.base_sha, "-m", "Sync origin/main merge",
        )
        git(self.repo, "merge", "--ff-only", "--no-edit", merged_main)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), merged_main)

        # Case A: reconcile() recovers a task previously stuck in state='reopened' and integrates linearly onto merged_main!
        task = self.room.d["paperclip"]["active_task"]
        task["state"] = "reopened"
        task["phase"] = "verify"
        task["approved_sha"] = ""
        task["active_run"] = None
        self.room.save()

        self.db.set_github_push_grant(self.room.d["common"], repo="sol/demo", login="sol", merge=True)
        self.room.d["github_deliveries"] = []
        rec = engine.reconcile(self.room)
        self.assertTrue(rec["acted"], rec)
        self.assertTrue(rec["integration"]["integrated"], rec)
        self.assertIsNone(self.room.d["paperclip"]["active_task"])
        self.assertIn("return 'hola ' + name + '!'", (self.repo / "app.py").read_text(encoding="utf-8"))
        queued = self.room.d.get("github_deliveries") or []
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["base"], merged_main)
        self.assertEqual(queued[0]["sha"], rec["integration"]["closed_task"]["integrated_sha"])

        # Case B: real content divergence clears auto_chain.finishing instead of leaving spinner stuck
        sub2 = engine.submit_request(self.room, title="Segundo cambio", criteria=["Ok"], path="other.py")
        head2 = git(self.repo, "rev-parse", "HEAD")
        self.hermes_srv.next_response = {
            "state": "completed",
            "text": json.dumps({"text": "Cambio 2", "path": "other.py", "base_sha": head2, "content": "X = 99\n"}),
        }
        d2 = engine.run_next_turn(self.room)
        sha2 = d2["delivery"]["sha"]
        self.hermes_srv.next_response = {
            "state": "completed",
            "text": json.dumps({"decision": "approve", "sha": sha2, "text": "Ok."}),
        }
        engine.run_next_turn(self.room)
        self.room.d["paperclip"]["auto_chain"] = {"finishing": True, "active": True}
        self.room.save()
        bad = engine.integrate_delivery(self.room, sha2, perform_local_ff=False)
        self.assertFalse(bad["integrated"])
        self.assertTrue(bad["reopened"])
        self.assertFalse(self.room.d["paperclip"]["auto_chain"]["finishing"])


if __name__ == "__main__":
    unittest.main()
