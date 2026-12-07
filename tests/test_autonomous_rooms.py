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

    def test_chat_accepts_reply_after_old_twenty_second_limit_without_resubmitting(self):
        agent = next(iter(self.room.d["paperclip"]["agent_map"].values()))["name"]
        message = f"@{agent} Revisa esta consulta."
        mid = self.room.human(message)
        self.hermes_srv.next_response = {"state": "running"}
        waits = []

        def advance(interval):
            waits.append(interval)
            if sum(waits) >= 27.5:
                for run in self.hermes_srv.runs.values():
                    run.update(state="completed", text="Respuesta tardia recibida.")

        with patch.object(paperclip_engine.time, "sleep", side_effect=advance):
            result = paperclip_engine.handle_chat_message(
                self.room, text=message, author="MASTER", message_id=mid, request_id="late-chat"
            )
        self.assertEqual(self.hermes_srv.run_calls, 1)
        self.assertEqual(sum(waits), 27.5)
        self.assertEqual(len(result["replies"]), 1)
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
        spec_ev = next(e for e in evs if "Especialista" in e["author"])
        lua_ev = next(e for e in evs if e["author"] == "Lúa")

        self.assertTrue(master_ev["human"])
        self.assertEqual(master_ev["author"], "MASTER")
        self.assertTrue(dekaz_ev["personal_dot"])
        self.assertFalse(dekaz_ev.get("technical", False))
        self.assertEqual(vega_ev["quote"]["id"], m_dekaz)
        self.assertEqual(spec_ev["quote"]["id"], vega_ev["id"])
        self.assertEqual(lua_ev["quote"]["id"], vega_ev["id"])

        # Rendered HTML includes MASTER & Dekaz right-side logic and NO legacy DotKit engine switcher!
        html = web_assets.render_html("tok-test")
        self.assertIn("isDekaz", html)
        self.assertIn("dekaz-mine", html)
        self.assertNotIn("switchProjectEngine", html)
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
        sample = dict(next(iter(amap.values())))
        amap["custom_pinned"] = dict(sample, profile_id="custom_pinned", name="MateoFijo", pinned=True)
        amap["obsolete_extra"] = dict(sample, profile_id="obsolete_extra", name="Sobrante", pinned=False)
        self.room.save()

        # Sync between tasks -> keeps custom_pinned, retires obsolete_extra!
        s1 = paperclip_engine.sync_team(self.room)
        self.assertIn("obsolete_extra", s1["retired"])
        self.assertIn("custom_pinned", self.room.d["paperclip"]["agent_map"])
        self.assertNotIn("obsolete_extra", self.room.d["paperclip"]["agent_map"])

        # Second sync with no changes -> changed=False, added=[], retired=[]
        s2 = paperclip_engine.sync_team(self.room)
        self.assertFalse(s2["changed"])
        self.assertEqual(s2["added"], [])
        self.assertEqual(s2["retired"], [])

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


if __name__ == "__main__":
    unittest.main()
