"""Acceptance tests for Plan-Dot-Chat-Salas-Autonomas (unified dispatch, visible thread, isolated memory, adaptive team & MASTER gate)."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from dotchat import dot_link, memory, paperclip_engine, personal_dot, web_assets, webapp
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo


class AutonomousRoomsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.home = self.base / "home"
        self.base_sha = _init_git_repo(self.repo)
        self.hermes_srv = MockHermesServer()
        self.pc_srv = MockPaperclipServer()
        self.db = StoreDB(self.home)
        self.room = self.db.register_or_adopt(self.repo, project_name="salas-demo", attach_starter_team=True)
        self.db.set_api_key("paperclip", "", custom_url=self.pc_srv.url)
        self.db.set_api_key("hermes", self.hermes_srv.api_key, custom_url=self.hermes_srv.url)
        self.room.set_engine("paperclip", {"base_url": self.pc_srv.url, "hermes_url": self.hermes_srv.url})
        paperclip_engine.sync_team(self.room)

    def tearDown(self):
        try:
            self.db.close()
        except Exception:
            pass
        self.hermes_srv.close()
        self.pc_srv.close()
        self.tmp.cleanup()

    # 1. Unified input & dispatch + multi-room per repo sharing 1-active-improvement limit
    def test_1_unified_dispatch_idempotency_distinct_texts_and_multi_room_repo_limit(self):
        # Same original request_id from MASTER & Dekaz (with desktop OPEN via Channel._receive!) -> 1 task
        msg_m = self.room.human("Mejora #app.py añadir saludo", request_id="orig-100")
        r1 = paperclip_engine.submit_request(
            self.room,
            title="Añadir saludo",
            criteria=["Mantener hola"],
            path="app.py",
            request_id="orig-100",
            message_id=msg_m,
            source_channel="master",
        )
        self.assertFalse(r1["duplicate"])
        self.assertEqual(len(self.pc_srv.issues), 1)

        # Re-delivery of SAME original request_id via open Dekaz Channel -> deduplicates to same task (no DotKit!)
        ch = personal_dot.Channel(self.room)
        try:
            dot_link.write(
                ch.inbox,
                {"turno": ch.turn, "accion": "encargar", "texto": "#app.py Añadir saludo", "id": "orig-100"},
                exclusive=True,
            )
            # Even with active task, Channel._receive routes encargar to Paperclip without creating a 2nd issue
            ch.next_check = 0
            # Re-test directly via submit_request with same request_id from dekaz channel
            r_dup = paperclip_engine.submit_request(
                self.room,
                title="Añadir saludo",
                criteria=["Mantener hola"],
                path="app.py",
                request_id="orig-100",
                source_channel="dekaz",
            )
            self.assertTrue(r_dup["duplicate"])
            self.assertEqual(len(self.pc_srv.issues), 1)
        finally:
            ch.close()

        # Multi-room on SAME repository: create 2nd independent chat room -> shares 1-active-task-per-repo limit!
        room2 = self.db.create_chat_for_project(self.repo, title="Salas Demo · Investigación", engine="paperclip")
        room2.set_engine("paperclip", {"base_url": self.pc_srv.url, "hermes_url": self.hermes_srv.url})
        self.assertNotEqual(room2.id, self.room.id)
        self.assertEqual(room2.d["common"], self.room.d["common"])

        # Two distinct messages with IDENTICAL text (no shared request_id) stay independent (distinct request_keys)
        m2a = room2.human("Revisar #other.py")
        m2b = room2.human("Revisar #other.py")
        self.assertNotEqual(m2a, m2b)
        q1 = paperclip_engine.submit_request(room2, title="Revisar other", criteria=["Ok"], path="other.py", message_id=m2a)
        q2 = paperclip_engine.submit_request(room2, title="Revisar other", criteria=["Ok"], path="other.py", message_id=m2b)
        # Both are queued because room1 holds the repo's single active improvement, and NEITHER collapsed the other!
        self.assertTrue(q1["queued"])
        self.assertFalse(q1["duplicate"])
        self.assertTrue(q2["queued"])
        self.assertFalse(q2["duplicate"])
        self.assertNotEqual(q1["request_key"], q2["request_key"])

    def test_open_order_relayed_by_dekaz_with_a_new_message_id_keeps_both_authors(self):
        text = "Corrige el saludo #app.py"
        master = self.room.human(text, request_id="master-1")
        first = paperclip_engine.orchestrate_from_chat(self.room, text=text, message_id=master, request_id="master-1")
        issue_id = first["result"]["task"]["issue_id"]
        channel = personal_dot.Channel(self.room)
        self.addCleanup(channel.close)
        self.assertIn("encargar", channel.snapshot["acciones"])
        dot_link.write(channel.inbox, {"turno": channel.turn, "accion": "encargar", "texto": text, "id": "dekaz-1"},
                       exclusive=True)
        channel._receive(None, channel.snapshot)
        pc = self.room.d["paperclip"]
        self.assertEqual(len(self.pc_srv.issues), 1)
        self.assertEqual(pc["active_task"]["issue_id"], issue_id)
        self.assertFalse(pc.get("pending_requests"))
        senders = [e["author"] for e in self.room.events() if e["text"] == text]
        self.assertEqual(senders, ["MASTER", "Dekaz"])

    def test_chat_accepts_reply_after_old_twenty_second_limit_without_resubmitting(self):
        agent = next(iter(self.room.d["paperclip"]["agent_map"].values()))["name"]
        message = f"@{agent} Revisa esta consulta."
        mid = self.room.human(message)
        self.hermes_srv.next_response = {"state": "running"}

        result = paperclip_engine.handle_chat_message(
            self.room, text=message, author="MASTER", message_id=mid, request_id="late-chat"
        )
        self.assertEqual(self.hermes_srv.run_calls, 1)
        self.assertTrue(result.get("pending_recovery"))
        cr = self.room.d["paperclip"]["chat_run"]
        self.assertEqual(cr["state"], "pending_recovery")

        self.hermes_srv.runs[cr["remote_run_id"]] = {
            "run_id": cr["remote_run_id"],
            "state": "completed",
            "text": "Respuesta tardia recibida.",
            "usage": {},
        }
        rec = paperclip_engine.reconcile_chat_run(self.room)
        self.assertEqual(rec["status"], "recovered")
        self.assertTrue(any(event["text"] == "Respuesta tardia recibida." for event in self.room.events()))

    # 2. Visible thread: MASTER & Dekaz on right, technical notices distinct, agents on left with quotes/evidence, live working state
    def test_2_visible_thread_roles_quotes_agent_handoff_and_clean_live_state(self):
        # Add Vega & Lua in synced team
        amap = self.room.d["paperclip"]["agent_map"]
        amap["developer"] = {
            **next(iter(amap.values())),
            "agent_id": "ag-vega",
            "profile_id": "developer",
            "name": "Vega",
            "role": "Código",
            "role_kind": "execute",
        }
        amap["qa_lua"] = {
            **next(iter(amap.values())),
            "agent_id": "ag-lua",
            "profile_id": "review",
            "name": "Lúa",
            "role": "Pruebas",
            "role_kind": "verify",
        }
        self.room.save()

        backend = webapp.ChatBackend(self.db, initial_repo=self.repo, auto_shutdown=False)
        # Idle -> live.active MUST be False
        self.assertFalse(backend._live_state(self.room)["active"])

        # MASTER writes a message, then Dekaz writes a personal message
        m_master = self.room.human("Revisad por qué se repite un mensaje al reconectar.", request_id="m-1")
        m_master_dup = self.room.human("Revisad por qué se repite un mensaje al reconectar.", request_id="m-1")
        self.assertEqual(m_master, m_master_dup)  # Re-delivery never duplicates event!

        m_dekaz = self.room.dekaz_message("Vega, revisa el envío.", request_id="d-1")

        # Hermes responds as Vega -> mentions @Lúa AND asks a SQLite specialist -> Lúa responds quoting Vega!
        call_seq = {"n": 0}
        def fake_hermes(body):
            call_seq["n"] += 1
            if call_seq["n"] == 1:
                return {
                    "state": "completed",
                    "finish_reason": "stop",
                    "text": json.dumps({
                        "text": "@Lúa ¿se repite también al recargar el historial?",
                        "memory_note": "Vega: el envío reusa request_id en reconnect.",
                        "room_decision": "Cada envío debe deduplicarse por request_id.",
                        "ask_specialist": {
                            "skill": "Datos",
                            "reason": "Comprobar clave única en SQLite",
                            "question": "¿La columna key impide duplicados?",
                            "delivery": "Diagnóstico de escritura SQLite",
                        },
                    }),
                    "usage": {"total_tokens": 45, "cost_usd": 0.002},
                }
            if call_seq["n"] == 2:
                return {
                    "state": "completed",
                    "finish_reason": "stop",
                    "text": "He revisado la escritura: el segundo intento sin key crea otra entrada.",
                    "usage": {"total_tokens": 30, "cost_usd": 0.001},
                }
            return {
                "state": "completed",
                "finish_reason": "stop",
                "text": "Sí, aparecen dos entradas si falta key.",
                "usage": {"total_tokens": 25, "cost_usd": 0.001},
            }

        self.hermes_srv.next_response = fake_hermes
        res = paperclip_engine.handle_chat_message(
            self.room,
            text="Vega, revisa el envío.",
            author="Dekaz",
            origin_channel="dekaz",
            message_id=m_dekaz,
            request_id="d-1",
        )
        self.assertFalse(res["duplicate"])
        self.assertEqual(len(res["replies"]), 2)  # Vega + Lúa peer follow-up

        # Still idle after turn finishes
        self.assertFalse(backend._live_state(self.room)["active"])

        # Inspect serialized room events: MASTER, Dekaz, Vega, Specialist, Lúa all linked with quotes!
        ser = backend.serialize_room(self.room)
        evs = ser["events"]
        master_ev = next(e for e in evs if e["id"] == m_master)
        dekaz_ev = next(e for e in evs if e["id"] == m_dekaz)
        vega_ev = next(e for e in evs if e["author"] == "Vega")
        spec_ev = next(e for e in evs if e.get("specialist"))
        lua_ev = next(e for e in evs if e["author"] == "Lúa")
        handoff = next(e for e in evs if (e.get("evidence") or {}).get("kind") == "team_handoff")

        self.assertTrue(master_ev["human"])
        self.assertEqual(master_ev["author"], "MASTER")
        self.assertTrue(dekaz_ev["personal_dot"])
        self.assertFalse(dekaz_ev.get("technical", False))
        self.assertEqual(vega_ev["quote"]["id"], m_dekaz)
        self.assertEqual(spec_ev["quote"]["id"], vega_ev["id"])
        self.assertEqual(lua_ev["quote"]["id"], vega_ev["id"])
        self.assertEqual(handoff["quote"]["id"], vega_ev["id"])
        self.assertEqual(handoff["evidence"]["to"], "Lúa")
        advisor = self.room.d["paperclip"]["specialist_profiles"]["data"]
        self.assertEqual(spec_ev["author"], advisor["name"])
        self.assertNotIn(spec_ev["author"], ("Datos", "Especialista · Datos"))

        # Rendered HTML includes MASTER & Dekaz right-side logic and NO legacy DotKit engine switcher!
        html = web_assets.render_html("tok-test")
        self.assertIn('/static/workspace.js', html)
        _, script = web_assets.static_resource("/static/workspace.js")
        self.assertIn(b"isDekaz", script)
        self.assertIn(b"dekaz-mine", script)
        self.assertNotIn(b"switchProjectEngine", script)
        self.assertNotIn("Volver a DotKit", html)

    # 3. Isolated room memory & per-agent private memory across app restarts
    def test_3_isolated_memory_per_room_and_per_agent_survives_restart(self):
        room2 = self.db.create_chat_for_project(self.repo, title="Sala 2 Independiente", engine="paperclip")
        room2.set_engine("paperclip", {"base_url": self.pc_srv.url, "hermes_url": self.hermes_srv.url})

        memory.remember_room(self.db, self.room.id, "Decisión compartida Sala 1: usar UUID", author="MASTER")
        memory.remember_agent(self.db, self.room.id, "Vega", "Nota privada de Vega en Sala 1: vigilar WAL")
        memory.remember_agent(self.db, self.room.id, "Lúa", "Nota privada de Lúa en Sala 1")
        memory.remember_room(self.db, room2.id, "Decisión Sala 2: solo pruebas", author="MASTER")

        r1_id, r2_id = self.room.id, room2.id
        # Simulate full app restart (close & reopen SQLite)
        self.db.close()
        self.db = StoreDB(self.home)
        self.room = self.db.rooms[r1_id]

        # Vega in Room 1 recovers her private note + Room 1 shared context
        vega_r1 = memory.build_context_bundle(self.db, r1_id, "Vega")
        self.assertTrue(any("vigilar WAL" in n["text"] for n in vega_r1["private_agent_memory"]))
        self.assertTrue(any("usar UUID" in n["text"] for n in vega_r1["room_memory"]))
        self.assertFalse(any("Lúa" in n["text"] for n in vega_r1["private_agent_memory"]))

        # Lúa in Room 1 NEVER sees Vega's private notes
        lua_r1 = memory.build_context_bundle(self.db, r1_id, "Lúa")
        self.assertFalse(any("vigilar WAL" in n["text"] for n in lua_r1["private_agent_memory"]))

        # Vega in Room 2 NEVER sees Vega's private notes from Room 1 OR Room 1's shared decisions
        vega_r2 = memory.build_context_bundle(self.db, r2_id, "Vega")
        self.assertEqual(vega_r2["private_agent_memory"], [])
        self.assertFalse(any("usar UUID" in n["text"] for n in vega_r2["room_memory"]))
        self.assertTrue(any("solo pruebas" in n["text"] for n in vega_r2["room_memory"]))

    # 4. Adaptive team: adds needed, keeps pinned, retires surplus between tasks, 2nd analysis is no-op
    def test_4_adaptive_team_pin_retire_and_idempotent_second_sync(self):
        # Inject one pinned extra profile and one unpinned surplus profile
        amap = self.room.d["paperclip"]["agent_map"]
        self.assertEqual(set(amap), set(self.room.state()[1]["config"]["profiles"]))
        self.assertEqual({p["role_kind"] for p in amap.values()}, {"execute", "verify"})
        self.assertEqual(len({p["agent_id"] for p in amap.values()}), len(amap))
        initial = {pid: p["agent_id"] for pid, p in amap.items()}
        self.assertEqual(len({p["name"].casefold() for p in amap.values()}), len(amap))
        self.assertTrue(all(p["agent_id"] and p["avatar"] and p["role"] for p in amap.values()))
        self.assertEqual({e["author"] for e in self.room.events()
                          if (e.get("evidence") or {}).get("kind") == "team_join"},
                         {p["name"] for p in amap.values()})
        sample = dict(next(iter(amap.values())))
        amap["custom_pinned"] = dict(sample, profile_id="custom_pinned", name="MateoFijo", pinned=True)
        amap["obsolete_extra"] = dict(sample, profile_id="obsolete_extra", name="Sobrante", pinned=False)
        self.room.save()

        # Sync between tasks -> keeps custom_pinned, retires obsolete_extra!
        s1 = paperclip_engine.sync_team(self.room)
        self.assertEqual({pid: self.room.d["paperclip"]["agent_map"][pid]["agent_id"] for pid in initial},
                         initial)
        self.assertIn("obsolete_extra", s1["retired"])
        self.assertIn("custom_pinned", self.room.d["paperclip"]["agent_map"])
        self.assertNotIn("obsolete_extra", self.room.d["paperclip"]["agent_map"])
        notices = [e for e in self.room.events() if (e.get("evidence") or {}).get("kind") == "team_retired"]
        self.assertEqual(len(notices), 1)
        self.assertIn("Sobrante", notices[0]["text"])

        # Second sync with no changes -> changed=False, added=[], retired=[]
        s2 = paperclip_engine.sync_team(self.room)
        self.assertFalse(s2["changed"])
        self.assertEqual(s2["added"], [])
        self.assertEqual(s2["retired"], [])
        self.assertEqual([p["agent_id"] for p in s2["profiles"]], [p["agent_id"] for p in s1["profiles"]])
        self.assertIn("Responsabilidad", s2["team_markdown"])
        self.assertIn("Límites del kit", s2["team_markdown"])

    def test_team_snapshot_stays_frozen_during_corrections_and_separates_live_runs(self):
        pc = self.room.d["paperclip"]
        paperclip_engine.submit_request(self.room, title="Saludo", criteria=["Probar saludo"],
                                        path="app.py", request_id="team-frozen")
        task = pc["active_task"]
        frozen = {key: p["agent_id"] for key, p in pc["agent_map"].items()}
        reviewer = task["reviewer"]["agent_id"]
        task["state"] = "review_stop"
        pc["pending_permanent_specialists"] = [dict(skill="SQLite", reason="Verificar bloqueo")]
        paperclip_engine.sync_team(self.room)
        self.assertEqual(frozen, {key: p["agent_id"] for key, p in pc["agent_map"].items()})
        self.assertEqual(task["reviewer"]["agent_id"], reviewer)
        self.assertEqual(len(pc["pending_permanent_specialists"]), 1)
        cfg = self.room.state()[1]["config"]
        view = paperclip_engine.status_view(self.room, config=cfg)
        self.assertEqual(view["running_executions"], [])
        self.assertEqual(set(view["task_responsibilities"]), {"define", "execute", "verify", "close"})
        self.assertEqual(view["task_responsibilities"]["verify"], task["reviewer"]["name"])
        self.assertTrue(set(frozen).isdisjoint(p["profile_id"] for p in view["reserve_profiles"]))
        pc["specialist_run"] = dict(run_id="consult", name="Elena")
        self.assertEqual(paperclip_engine.status_view(self.room)["running_executions"], [
            dict(run_id="consult", name="Elena", phase="advice", state="running")])

    # 5. Large changes strictly reserved to MASTER (Dekaz cannot bypass)
    def test_5_large_change_gate_reserved_strictly_to_master(self):
        paperclip_engine.submit_request(
            self.room,
            title="Cambiar política de permisos",
            criteria=["Actualizar validación"],
            path="app.py",
            request_id="large-1",
            source_channel="dekaz",
        )
        # Delivery introduces destructive/security pattern -> triggers large change gate
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Cambio de seguridad y permisos con borrado",
                "path": "app.py",
                "base_sha": self.base_sha,
                "edits": [{"search": "return 'hola ' + name", "replace": "token_auth = 'rbac'\n    return 'hola ' + name"}],
            }),
            "usage": {"total_tokens": 40, "cost_usd": 0.002},
        }
        d1 = paperclip_engine.run_next_turn(self.room, test_command=[sys.executable, "-m", "unittest", "test_app.py"])
        sha = d1["delivery"]["sha"]

        # Reviewer approves technically
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({"decision": "approve", "sha": sha, "text": "Correcto técnicamente."}),
            "usage": {"total_tokens": 20, "cost_usd": 0.001},
        }
        paperclip_engine.run_next_turn(self.room)

        # Dekaz tries to integrate -> BLOCKED awaiting MASTER approval!
        blocked = paperclip_engine.integrate_delivery(self.room, sha, origin_channel="dekaz")
        self.assertFalse(blocked["integrated"])
        self.assertEqual(blocked["state"], "awaiting_master_approval")
        self.assertTrue(len(blocked["large_change_reasons"]) >= 1)

        # Dekaz CANNOT self-approve a large change
        with self.assertRaises(ValueError):
            paperclip_engine.approve_large_change(self.room, sha, origin_channel="dekaz")

        # MASTER approves explicitly -> integration succeeds and is verified!
        paperclip_engine.approve_large_change(self.room, sha, origin_channel="master")
        ok = paperclip_engine.integrate_delivery(
            self.room,
            sha,
            origin_channel="master",
            test_command=[sys.executable, "-m", "unittest", "test_app.py"],
        )
        self.assertTrue(ok["integrated"])

    # 6. MASTER IA autonomous orchestrator: auto-launches small improvements without 'dale', stops for MASTER on important ones
    def test_6_master_ia_orchestrator_proposal_dale_and_auto_close(self):
        # Case A: Important proposal (mentions auth/permissions/external push) -> stops and waits for MASTER!
        m_imp = self.room.human("Actualiza permisos de auth y haz push a GitHub")
        seq = {"n": 0}
        def debate_imp(body):
            seq["n"] += 1
            return {"state": "completed", "finish_reason": "stop", "text": "Cambiaría permisos de auth en app.py y haría git push.", "usage": {"total_tokens": 20}}

        self.hermes_srv.next_response = debate_imp
        paperclip_engine.handle_chat_message(self.room, text="Actualiza permisos de auth y haz push a GitHub", author="MASTER", message_id=m_imp, team_discussion=True)
        self.assertIsNone(self.room.d["paperclip"]["active_task"])
        self.assertTrue(any(e["author"] == "MASTER IA" and "importante" in e["text"].lower() for e in self.room.events(20)))

        # Case B: Small safe improvement -> MASTER IA auto-launches WITHOUT waiting for 'dale'!
        m_small = self.room.human("Busca mejoras en este proyecto")
        seq2 = {"n": 0}
        def debate_small(body):
            seq2["n"] += 1
            if seq2["n"] == 1:
                return {"state": "completed", "finish_reason": "stop", "text": "Mejoraría el saludo en app.py añadiendo exclamación.", "usage": {"total_tokens": 20}}
            return {"state": "completed", "finish_reason": "stop", "text": "De acuerdo, cambio limpio y acotado en app.py.", "usage": {"total_tokens": 20}}

        self.hermes_srv.next_response = debate_small
        paperclip_engine.handle_chat_message(self.room, text="Busca mejoras en este proyecto", author="MASTER", message_id=m_small, team_discussion=True)
        # Task was auto-launched immediately without needing 'dale'!
        self.assertIsNotNone(self.room.d["paperclip"]["active_task"])
        self.assertEqual(self.room.d["paperclip"]["active_task"]["path"], "app.py")

        # Execute -> Approve -> MASTER IA auto-closes small verified change!
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Añadida exclamación al saludo.",
                "path": "app.py",
                "base_sha": self.base_sha,
                "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}],
            }),
            "usage": {"total_tokens": 35, "cost_usd": 0.001},
        }
        d1 = paperclip_engine.run_next_turn(self.room, test_command=[sys.executable, "-m", "unittest", "test_app.py"])
        sha = d1["delivery"]["sha"]
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({"decision": "approve", "sha": sha, "text": "Correcto y probado."}),
            "usage": {"total_tokens": 20, "cost_usd": 0.001},
        }
        paperclip_engine.run_next_turn(self.room)
        closed = paperclip_engine.orchestrator_auto_close(self.room, test_command=[sys.executable, "-m", "unittest", "test_app.py"])
        self.assertTrue(closed["acted"])
        self.assertTrue(closed["integration"]["integrated"])

    # 7. Dynamic file reading between turns, need_files read-only loop, refine->agree multi-turn, auto room_memory
    def test_owner_conversation_routes_to_master_astra_instead_of_documents(self):
        backend = webapp.ChatBackend(self.db, auto_shutdown=False)
        text = "Esto es el comienzo de una aplicación. ¿Necesitamos más agentes?"
        mid = self.room.human(text)
        observed = []

        def answer(body):
            observed.append(body["model"])
            return {"state": "completed", "model": "hermes-agent",
                    "text": "Coordino el arranque con Producto. ¿Qué problema quieres resolver primero?"}

        self.hermes_srv.next_response = answer
        with patch.object(backend, "_enqueue_room_job", side_effect=lambda room_id, work: work()):
            backend._drive_paperclip_chat_async(self.room, text=text, author="MASTER", origin_channel="master",
                                                message_id=mid, request_id="coord-question", try_orchestrate=True)
        event = self.room.events()[-1]
        self.assertEqual(observed, ["gpt-6.2-astra"])
        self.assertEqual((event["author"], event["model"], event["reply"]), ("MASTER IA", "gpt-6.2-astra", mid))
        agent = next(iter(self.room.d["paperclip"]["agent_map"].values()))["name"]
        self.assertFalse(paperclip_engine.use_master_reply(self.room, f"@{agent} ¿Qué opinas?", None))

    def test_product_ideas_become_a_reviewed_prototype_only_on_explicit_request(self):
        fields = dict(audience="Talleres de barrio", problem="Se pierden los presupuestos enviados por mensajes.",
                      difference="Vista cronológica con el siguiente paso por cliente.",
                      prototype="Añadir un presupuesto de ejemplo y pasarlo a aceptado.",
                      validation="Cinco talleres completan el flujo sin instrucciones.")

        def discover(body):
            prompt = " ".join(m.get("content", "") for m in body.get("messages", []))
            if "exactamente tres objetos" in prompt:
                text = json.dumps({"ideas": [dict(fields, name=name) for name in ("Envío", "TallerClaro", "Relevo")]})
            else:
                self.assertIn("TallerClaro", prompt)
                text = "Recomiendo la idea 2. Validad si cinco talleres pueden recuperar un presupuesto sin abrir el chat."
            return {"state": "completed", "text": text}

        self.hermes_srv.next_response = discover
        request = "Quiero desarrollar algún programa revolucionario"
        first = self.room.human(request)
        ideas = paperclip_engine.handle_chat_message(self.room, text=request, message_id=first)["ideas"]
        self.assertEqual([i["name"] for i in ideas], ["Envío", "TallerClaro", "Relevo"])
        self.assertEqual(self.room.events()[-1]["author"], "MASTER IA")
        self.assertIn("**2. TallerClaro**", self.room.events()[-1]["text"])
        self.assertEqual(len(self.room.events()[-1]["specialist_sources"]), 2)
        self.assertEqual(len([e for e in self.room.events() if e.get("internal_coordination") and e.get("specialist")]), 2)
        follow = "¿Y qué quieres que te diga?"
        answer = paperclip_engine.reply_as_master(self.room, text=follow, message_id=self.room.human(follow))
        self.assertIn("Dime 1, 2 o 3", answer["result"])
        self.assertTrue(any(n["kind"] == "owner_preference" and request in n["text"] for n in memory.get_room_memory(self.db, self.room.id)))
        self.assertIsNone(self.room.d["paperclip"]["active_task"])
        self.assertEqual(paperclip_engine.orchestrate_from_chat(self.room, text="Me gusta la 2")["action"], "idea_selected")
        action = "Crea el prototipo de la idea 2"
        msg = self.room.human(action)
        result = paperclip_engine.orchestrate_from_chat(self.room, text=action, message_id=msg)
        task = result["result"]["task"]
        self.assertTrue(task["create_path"])
        self.assertEqual(task["implementer"]["name"], "Vega Web")
        self.assertNotEqual(task["implementer"]["agent_id"], task["reviewer"]["agent_id"])

        self.hermes_srv.next_response = {"state": "completed", "text": json.dumps({
            "path": "prototype.html", "base_sha": self.base_sha, "text": "Prototipo listo para revisión.",
            "content": "<!doctype html><title>TallerClaro</title><button>Aceptar presupuesto</button>",
        })}
        delivered = paperclip_engine.run_next_turn(self.room)
        self.assertTrue(delivered.get("accepted"), delivered.get("error") or delivered.get("reason"))
        delivery = delivered["delivery"]
        self.assertFalse((self.repo / "prototype.html").exists())
        self.hermes_srv.next_response = {"state": "completed", "text": json.dumps({
            "decision": "approve", "sha": delivery["sha"], "text": "Revisé el archivo separado.",
        })}
        paperclip_engine.run_next_turn(self.room)
        response = paperclip_engine.orchestrator_auto_close(self.room)
        self.assertTrue(response["integration"]["integrated"])
        self.assertIn("TallerClaro", (self.repo / "prototype.html").read_text(encoding="utf-8"))

    def test_7_dynamic_file_reading_need_files_refine_loop_and_auto_memory(self):
        from dotchat.gitops import git as run_git

        # Commit an extra module outside the initial top-3 snippets (e.g. docs/extra.py and extras.py)
        for idx in range(5):
            (self.repo / f"mod_{idx}.py").write_bytes(f"VAL_{idx} = {idx}\n".encode("utf-8"))
        (self.repo / "target_extra.py").write_bytes(b"def compute(x):\n    return x + 1\n")
        run_git(self.repo, "add", ".")
        run_git(self.repo, "-c", "user.name=Demo", "-c", "user.email=demo@localhost", "commit", "-qm", "Extra modules")
        head2 = run_git(self.repo, "rev-parse", "HEAD")

        # Verify that initial _chat_evidence might not include target_extra.py unless requested or need_files is used;
        # Dialogue flow:
        # Call 1 (Implementer): uses need_files to read target_extra.py:1-2 -> engine loads snippet & recalls her!
        # Call 2 (Implementer): proposes concrete improvement in target_extra.py:1-2.
        # Call 3 (Reviewer): says stance="refine" asking whether x could be None (does not close inconclusively!).
        # Call 4 (Implementer): clarifies handling None cleanly in target_extra.py.
        # Call 5 (Reviewer): stance="agree" on target_extra.py -> consensus triggers auto_launch!
        seq = {"n": 0, "seen_extra_in_reviewer": False}

        def multi_turn(body):
            seq["n"] += 1
            raw_msgs = " ".join(m.get("content", "") for m in body.get("messages", []))
            if seq["n"] == 1:
                return {
                    "state": "completed",
                    "finish_reason": "stop",
                    "text": json.dumps({
                        "need_files": [{"path": "target_extra.py", "start": 1, "end": 5}],
                        "stance": "need_file",
                        "text": "Consultando target_extra.py antes de proponer.",
                    }),
                    "usage": {"total_tokens": 15},
                }
            if seq["n"] == 2:
                self.assertIn("def compute(x):", raw_msgs)
                return {
                    "state": "completed",
                    "finish_reason": "stop",
                    "text": json.dumps({
                        "text": "En target_extra.py:1-2 añadiría validación de tipo antes de sumar 1.",
                        "proposal": {"path": "target_extra.py", "goal": "Validar x en compute", "criteria": ["Controlar None"]},
                    }),
                    "usage": {"total_tokens": 25},
                }
            if seq["n"] == 3:
                seq["seen_extra_in_reviewer"] = "def compute(x):" in raw_msgs
                return {
                    "state": "completed",
                    "finish_reason": "stop",
                    "text": json.dumps({
                        "stance": "refine",
                        "text": "Sobre target_extra.py, ¿devolvemos ValueError si x es None o 0 por defecto?",
                    }),
                    "usage": {"total_tokens": 20},
                }
            if seq["n"] == 4:
                return {
                    "state": "completed",
                    "finish_reason": "stop",
                    "text": json.dumps({
                        "text": "Mejor lanzar ValueError si x is None en target_extra.py:2.",
                        "proposal": {"path": "target_extra.py", "goal": "Validar None con ValueError", "criteria": ["Lanzar ValueError si x es None"]},
                    }),
                    "usage": {"total_tokens": 20},
                }
            return {
                "state": "completed",
                "finish_reason": "stop",
                "text": json.dumps({
                    "stance": "agree",
                    "text": "De acuerdo en target_extra.py con ValueError si x es None.",
                }),
                "usage": {"total_tokens": 20},
            }

        self.hermes_srv.next_response = multi_turn
        m_id = self.room.human("Busca mejoras en este proyecto")
        res = paperclip_engine.handle_chat_message(
            self.room, text="Busca mejoras en este proyecto", author="MASTER", message_id=m_id, team_discussion=True
        )
        self.assertTrue(seq["seen_extra_in_reviewer"])
        self.assertEqual(len(res["replies"]), 4)
        active = self.room.d["paperclip"]["active_task"]
        self.assertIsNotNone(active)
        self.assertEqual(active["path"], "target_extra.py")

        # Complete execute -> approve -> integrate and verify MASTER IA records integration in room_memory!
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Validación añadida.",
                "path": "target_extra.py",
                "base_sha": head2,
                "edits": [{"search": "def compute(x):\n    return x + 1", "replace": "def compute(x):\n    if x is None:\n        raise ValueError('x requerido')\n    return x + 1"}],
            }),
            "usage": {"total_tokens": 30},
        }
        d1 = paperclip_engine.run_next_turn(self.room)
        sha = d1["delivery"]["sha"]
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({"decision": "approve", "sha": sha, "text": "Correcto."}),
            "usage": {"total_tokens": 15},
        }
        paperclip_engine.run_next_turn(self.room)
        paperclip_engine.orchestrator_auto_close(self.room)
        room_mem = memory.get_room_memory(self.db, self.room.id, limit=10)
        self.assertTrue(any(n.get("kind") == "integration" and "target_extra.py" in n.get("text", "") for n in room_mem))

    # 8. Slow chat_run recovery, automatic patch retry on format mismatch, and code+test 2-file scope
    def test_8_slow_chat_recovery_patch_auto_retry_and_code_plus_test(self):
        from unittest.mock import patch
        import time

        # A. Simulate slow Hermes run (>wait window) -> transitions to pending_recovery, then reconcile_chat_run recovers cleanly
        self.hermes_srv.next_response = {
            "state": "running",
            "status": "started",
        }
        m_slow = self.room.human("Explica brevemente el flujo", request_id="slow-1")
        with patch.object(paperclip_engine, "_CHAT_RUN_WAIT_SECONDS", 0.2), patch.object(paperclip_engine, "_CHAT_RUN_POLL_INTERVAL", 0.05):
            wait_res = paperclip_engine.handle_chat_message(
                self.room, text="Explica brevemente el flujo", author="MASTER", message_id=m_slow, request_id="slow-1"
            )
        self.assertTrue(wait_res.get("pending_recovery"))
        cr = self.room.d["paperclip"]["chat_run"]
        self.assertEqual(cr["state"], "pending_recovery")
        self.assertEqual(cr["remote_run_id"], cr["run_id"])

        # Simulate Hermes completing later -> reconcile_chat_run posts reply and clears chat_run
        self.hermes_srv.runs[cr["remote_run_id"]] = {
            "run_id": cr["remote_run_id"],
            "state": "completed",
            "text": "Flujo explicado tras espera larga.",
            "usage": {"total_tokens": 18, "cost_usd": 0.001},
        }
        rec = paperclip_engine.reconcile_chat_run(self.room)
        self.assertEqual(rec["status"], "recovered")
        self.assertIsNone(self.room.d["paperclip"]["chat_run"])
        self.assertEqual(len([e for e in self.room.events(30) if "Flujo explicado tras espera larga" in e["text"]]), 1)
        # Re-calling reconcile is safe no-op
        self.assertEqual(paperclip_engine.reconcile_chat_run(self.room)["status"], "idle")

        # B. Code + test 2-file request: retry_pending on first patch mismatch, then succeeds cleanly on compact retry
        sub = paperclip_engine.submit_request(
            self.room,
            title="Saludo y prueba unitaria",
            criteria=["Actualiza greet y su test"],
            path="app.py",
            extra_paths=["test_app.py"],
            request_id="code-test-1",
        )
        task = sub["task"]
        self.assertEqual(task["allowed_paths"], ["app.py", "test_app.py"])

        # First attempt returns non-matching search -> triggers retry_pending + compact_retry instead of blocking immediately
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Intento 1",
                "path": "app.py",
                "base_sha": self.base_sha,
                "edits": [{"search": "ESTE_TEXTO_NO_EXISTE", "replace": "otra_cosa"}],
            }),
            "usage": {"total_tokens": 15},
        }
        r1 = paperclip_engine.run_next_turn(self.room)
        self.assertFalse(r1["accepted"])
        self.assertEqual(r1["reason"], "patch_retry_pending")
        self.assertEqual(self.room.d["paperclip"]["active_task"]["state"], "retry_pending")
        self.assertTrue(self.room.d["paperclip"]["active_task"]["compact_retry"])

        # Second attempt succeeds cleanly! Also verify execute system prompt specifies search & replace on first attempt
        seen_sys = []
        def second_turn(body):
            seen_sys.append(body.get("messages", [{}])[0].get("content", ""))
            return {
                "state": "completed",
                "finish_reason": "stop",
                "text": json.dumps({
                    "text": "Intento 2 exacto",
                    "path": "app.py",
                    "base_sha": self.base_sha,
                    "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}],
                }),
                "usage": {"total_tokens": 20},
            }
        self.hermes_srv.next_response = second_turn
        r2 = paperclip_engine.run_next_turn(self.room, test_command=[sys.executable, "-m", "unittest", "test_app.py"])
        self.assertTrue(r2["accepted"])
        self.assertTrue(seen_sys and '"search"' in seen_sys[0] and '"replace"' in seen_sys[0])

        from dotchat.hermes import _normalize_patch_edits
        self.assertEqual(
            _normalize_patch_edits([
                {"old_str": "a", "new_str": "b"},
                {"target": "c", "replacement": "d"},
                {"start_line": 2, "end_line": 2, "new_content": "line2_new"},
            ], base_text="line1\nline2\nline3\n"),
            [
                {"search": "a", "replace": "b"},
                {"search": "c", "replace": "d"},
                {"search": "line2", "replace": "line2_new"},
            ],
        )

        # C. assess_large_change allows 1 code + 1 test file as bounded (non-large)
        self.assertEqual(
            paperclip_engine.assess_large_change(self.room, self.room.d["paperclip"]["active_task"])[0],
            False,
        )

    # 9. Performance & hygiene: SQLite WAL, Hermes models() TTL cache, non-blocking /api/send, /api/room/delta, cleanup_orphan_agents
    def test_9_wal_hermes_models_cache_nonblocking_send_and_room_delta(self):
        from http.server import ThreadingHTTPServer
        from unittest.mock import patch
        import urllib.request
        from dotchat.hermes import HermesClient, _MODELS_CACHE

        # A. SQLite WAL enabled
        jmode = self.db.db.execute("PRAGMA journal_mode").fetchone()[0].lower()
        self.assertIn(jmode, ("wal", "memory"))

        # B. HermesClient.models() caches within 60s and force=True refreshes
        _MODELS_CACHE.clear()
        hc = HermesClient(self.hermes_srv.url, self.hermes_srv.api_key)
        with patch.object(hc, "_request_json", wraps=hc._request_json) as spy:
            m1 = hc.models()
            m2 = hc.models()
            self.assertEqual(m1, m2)
            self.assertEqual(spy.call_count, 1)
            hc.models(force=True)
            self.assertEqual(spy.call_count, 2)

        # C. HTTP server: non-blocking POST /api/send + incremental GET /api/room/delta
        backend = webapp.ChatBackend(self.db, initial_repo=self.repo, auto_shutdown=False)
        srv = webapp._DesktopHTTPServer(("127.0.0.1", 0), webapp.make_handler(backend, web_assets.render_html))
        import threading
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base_url = f"http://127.0.0.1:{srv.server_address[1]}"
        allow_reply = threading.Event()
        provider_wait_expired = threading.Event()
        try:
            def call_api(method, path, payload=None):
                data = json.dumps(payload).encode("utf-8") if payload is not None else None
                req = urllib.request.Request(
                    base_url + path, data=data,
                    headers={"Content-Type": "application/json", "X-DotChat-Token": backend.token},
                    method=method,
                )
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read().decode("utf-8"))

            def answer(_request):
                # The send endpoint must return before the provider is allowed to answer.
                if not allow_reply.wait(25):
                    provider_wait_expired.set()
                return {"state": "completed", "finish_reason": "stop", "text": "Respuesta rápida."}

            self.hermes_srv.next_response = answer
            boot = call_api("GET", "/api/bootstrap")
            last_id = max(e["id"] for e in boot["active_room"]["events"])

            send_res = call_api("POST", "/api/send", {"room_id": self.room.id, "text": "Hola equipo", "request_id": "http-fast-1"})
            human_ev = next(e for e in send_res["room"]["events"] if e["id"] > last_id and e.get("human"))
            self.assertEqual(human_ev["text"], "Hola equipo")

            self.assertFalse(provider_wait_expired.is_set())
            self.assertFalse(any(e["text"] == "Respuesta rápida." for e in send_res["room"]["events"]))
            allow_reply.set()
            # A sentinel in the same FIFO observes the real worker's completion.
            drained = threading.Event()
            backend._enqueue_room_job(self.room.id, drained.set)
            self.assertTrue(drained.wait(45), "Room worker did not finish")
            delta = call_api("GET", f"/api/room/delta?room_id={self.room.id}&after_id={last_id}")
            self.assertEqual([e["text"] for e in delta["events"]].count("Respuesta rápida."), 1)
            self.assertTrue(all(e["id"] > last_id for e in delta["events"]))
            self.assertIn("receipts", delta)
            self.assertNotIn("files", delta)
        finally:
            allow_reply.set()
            backend.shutdown()
            srv.shutdown()
            srv.server_close()

        # D. cleanup_orphan_agents skips active room agents and pauses removed ones
        cid = "00000000-0000-4000-8000-000000000001"
        from dotchat.paperclip import PaperclipClient
        pc_client = PaperclipClient(self.pc_srv.url)
        with patch.object(pc_client, "_request_json") as req_mock:
            active_id = next(iter(self.room.d["paperclip"]["agent_map"].values()))["agent_id"]
            req_mock.side_effect = [
                {"items": [
                    {"id": active_id, "name": "Activo", "status": "idle", "adapterType": "hermes_gateway", "metadata": {"source": "dotchat"}},
                    {"id": "orphan-1", "name": "Fantasma", "status": "idle", "adapterType": "hermes_gateway", "metadata": {"source": "dotchat"}},
                ]},
                {"id": "orphan-1", "status": "paused"},
            ]
            clean_res = paperclip_engine.cleanup_orphan_agents(self.db, company_id=cid, paperclip_client=pc_client)
        self.assertEqual([p["id"] for p in clean_res["paused"]], ["orphan-1"])


if __name__ == "__main__":
    unittest.main()
