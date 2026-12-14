"""Verify that team discussion uses Git evidence and MASTER IA closes the loop."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from demo import fixture, git
from dotchat import dialogue_runner, memory, professional_team
from dotchat import paperclip_engine as engine
from dotchat.hermes import HermesError
from dotchat.store import StoreDB
from dotkit.cli import dispatch


class MasterCoordination(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        req = fixture(self.repo)
        req.pop("task")
        dispatch(self.repo, "adopt", req)
        self.db = StoreDB(root / "private")
        self.addCleanup(self.db.close)
        self.room = self.db.register(self.repo)
        self.room.set_engine("paperclip")
        self.room.d["paperclip"].update(team_synced=True, roster_versions=engine._roster_versions(self.room), agent_map={
            "game": {"agent_id": "game", "name": "Berto", "profile_id": "game", "role_kind": "execute",
                     "instructions": "Verifica cuándo termina una oleada.", "requested_model": "gpt-6.2-sol"},
            "review": {"agent_id": "review", "name": "Brais", "profile_id": "review", "role_kind": "verify"},
            "systems": {"agent_id": "systems", "name": "Hugo", "profile_id": "systems", "role_kind": "execute"},
        })
        self.file = self.repo / "Spawner.cs"
        self.file.write_text("public class Spawner { int wave = 1; }\n", encoding="utf-8")
        git(self.repo, "add", "Spawner.cs")
        git(self.repo, "commit", "-qm", "Game source")
        self.revision = git(self.repo, "rev-parse", "HEAD")
        self.file.write_text("this uncommitted content should stay private\n", encoding="utf-8")

    def send(self, first, second, *, auto=True):
        gateway = Mock()
        gateway.chat_completion.side_effect = [
            {"state": "completed", "text": first},
            {"state": "completed", "text": second},
        ]
        reply = engine.handle_chat_message(
            self.room, text="@equipo Busca mejoras concretas de oleada", author="MASTER",
            team_discussion=True, allow_auto_execute=auto,
            paperclip_client=Mock(), hermes_client=gateway,
        )
        return reply, gateway

    def test_incomplete_debate_reports_status_and_never_chooses_an_arbitrary_file(self):
        with patch.object(engine, "submit_request") as submit:
            res, gateway = self.send("@Hugo, mejoraría OlaQueNoExiste.cs.", "Todavía no tengo evidencia.")
        submit.assert_not_called()
        self.assertEqual([r["agent"] for r in res["replies"]], ["Berto", "Brais"])
        self.assertIsNone(self.room.d["paperclip"].get("active_task"))
        start, end = [e for e in self.room.events() if (e.get("evidence") or {}).get("kind") in {"review_started", "review_inconclusive"}]
        self.assertEqual(start["evidence"]["kind"], "review_started")
        self.assertEqual(end["evidence"]["kind"], "review_inconclusive")
        self.assertEqual(end["evidence"]["revision"], self.revision)
        call = gateway.chat_completion.call_args_list[0].args
        self.assertEqual(call[1], "gpt-6.2-sol")
        self.assertIn("Verifica cuándo termina una oleada.", call[2][0]["content"])
        payload = json.loads(call[2][1]["content"])
        self.assertEqual(payload["repo_revision"], self.revision)
        self.assertTrue(any("public class Spawner" in s["content"] for s in payload["repo_evidence"]))
        self.assertNotIn("this uncommitted content", str(payload))

    def test_search_after_cancel_retries_once_on_length_and_preserves_read_only_request(self):
        pc = self.room.d["paperclip"]
        pc["history"] = [{"issue_id": "cancelled-1", "state": "cancelled", "path": "juego.html"}]
        pc["idea_board"] = {"ideas": [{"name": "Juego", "prototype": "Coches"}], "selected": 1,
                            "prototype_issue": "cancelled-1"}
        text = "Busca mejoras"
        message = self.room.human(text)
        gateway = Mock()
        gateway.chat_completion.side_effect = [
            {"state": "completed", "finish_reason": "length", "model": "primero", "usage": {"total_tokens": 5026},
             "text": '{"text":"PARCIAL","memory_note":"PARCIAL","stance":"agree"}'},
            {"state": "completed", "finish_reason": "stop", "text": "En Spawner.cs comprobaría el límite de la oleada.",
             "usage": {"total_tokens": 67}},
        ]
        call = dict(text=text, message_id=message, max_hops=0, allow_auto_execute=False,
                    paperclip_client=Mock(), hermes_client=gateway)
        with patch.object(engine, "submit_request") as submit, patch.object(engine, "advance_idea_board") as revive:
            res = engine.handle_chat_message(self.room, **call)
            self.assertTrue(engine.handle_chat_message(self.room, **call)["duplicate"])
            submit.assert_not_called()
            revive.assert_not_called()
        self.assertEqual(pc["idea_board"]["cancelled_selection"], 1)
        self.assertEqual(len(res["replies"]), 1)
        first, retry = gateway.chat_completion.call_args_list
        self.assertNotEqual(first.args[0], retry.args[0])
        self.assertEqual(first.kwargs["max_tokens"], retry.kwargs["max_tokens"])
        self.assertLess(len(str(retry.args[2])), len(str(first.args[2])))
        self.assertEqual(json.loads(retry.args[2][1]["content"])["revision"], self.revision)
        self.assertNotIn("PARCIAL", str(retry.args[2]) + str(self.room.events()))
        self.assertEqual(pc["accounted_runs"][first.args[0]]["tokens"], 5026)
        self.assertEqual(pc["accounted_runs"][retry.args[0]]["tokens"], 67)
        reply = next(e for e in self.room.events() if e.get("evidence", {}).get("kind") == "chat_reply")
        self.assertEqual(reply["evidence"]["run_id"], retry.args[0])
        self.assertEqual(reply["evidence"]["previous_run_id"], first.args[0])
        self.assertEqual(len([e for e in self.room.events() if e.get("evidence", {}).get("kind") == "compact_chat_retry"]), 1)

    def test_uncertain_free_search_does_not_repeat_after_not_found_and_replay(self):
        text = "Busca mejoras"
        message = self.room.human(text)
        gateway = Mock()
        gateway.chat_completion.side_effect = HermesError("interrupted", "sin confirmación")
        gateway.get_run.side_effect = HermesError("not_found", "Turno no localizado")
        call = dict(text=text, message_id=message, max_hops=0, allow_auto_execute=False,
                    paperclip_client=Mock(), hermes_client=gateway)
        with patch.object(engine, "submit_request") as submit:
            self.assertTrue(engine.handle_chat_message(self.room, **call)["pending_recovery"])
            self.assertTrue(engine.handle_chat_message(self.room, **call)["duplicate"])
            self.assertEqual(engine.reconcile_chat_run(self.room, hermes_client=gateway)["status"], "uncertain")
            self.assertEqual(engine.reconcile_chat_run(self.room, hermes_client=gateway)["status"], "idle")
            replay = engine.handle_chat_message(self.room, **call)
            self.assertTrue(replay["duplicate"])
            self.assertEqual(replay["status"], "uncertain")
            gateway.chat_completion.assert_called_once()
            submit.assert_not_called()

    def test_second_length_stops_the_round_with_agent_and_revision_evidence(self):
        message = self.room.human("Busca mejoras")
        gateway = Mock()
        gateway.chat_completion.return_value = {"state": "completed", "finish_reason": "length",
                                                "text": "BORRADOR INCOMPLETO", "usage": {"total_tokens": 15}}
        call = dict(text="Busca mejoras", message_id=message, max_hops=0, allow_auto_execute=False,
                    paperclip_client=Mock(), hermes_client=gateway)
        with patch.object(engine, "submit_request") as submit:
            result = engine.handle_chat_message(self.room, **call)
            self.assertEqual(result["status"], "incomplete")
            self.assertTrue(engine.handle_chat_message(self.room, **call)["duplicate"])
            self.assertEqual(gateway.chat_completion.call_count, 2)
            submit.assert_not_called()
        events = self.room.events()
        notice = next(e for e in events if e.get("evidence", {}).get("kind") == "incomplete_chat_reply")
        self.assertIn(notice["evidence"]["agent"], notice["text"])
        self.assertEqual(notice["evidence"]["revision"], self.revision)
        self.assertTrue(notice["evidence"]["compact_retry"])
        self.assertNotIn("BORRADOR INCOMPLETO", str(events))

    def test_technical_team_dialogue_uses_review_allowance_even_without_a_command_match(self):
        order = "@equipo contrastad esta propuesta para las oleadas"
        self.assertFalse(dialogue_runner.is_discovery_request(order))
        gateway = Mock()
        gateway.chat_completion.side_effect = [
            {"state": "completed", "finish_reason": "length", "text": "SALIDA DESCARTADA"},
            {"state": "completed", "text": "Falta revisar la oleada en Spawner.cs."},
        ]
        result = engine.handle_chat_message(
            self.room, text=order, message_id=self.room.human(order), max_hops=0, team_discussion=True,
            allow_auto_execute=False, paperclip_client=Mock(), hermes_client=gateway)
        first, retry = gateway.chat_completion.call_args_list
        self.assertGreater(first.kwargs["max_tokens"], 700)
        self.assertLess(len(str(retry.args[2])), len(str(first.args[2])))
        self.assertNotIn("SALIDA DESCARTADA", str(self.room.events()))
        self.assertEqual(len(result["replies"]), 1)

    def test_manual_pause_during_truncated_reply_defers_retry_until_resumed(self):
        order = "Mejóralo todo"
        gateway = Mock()

        def pause(*args, **kwargs):
            self.room.d["blocked"] = True
            return {"state": "completed", "finish_reason": "length", "text": "DESCARTADO"}

        gateway.chat_completion.side_effect = pause
        client = Mock()
        review = engine.handle_chat_message(
            self.room, text=order, message_id=self.room.human(order), max_hops=0,
            allow_auto_execute=False, paperclip_client=client, hermes_client=gateway)
        self.assertTrue(review["paused"])
        self.assertEqual(gateway.chat_completion.call_count, 1)
        self.room.d["blocked"] = False
        gateway.chat_completion.side_effect = None
        gateway.chat_completion.return_value = {"state": "completed", "text": "Comprueba Spawner.cs."}
        result = dialogue_runner.resume_review(self.room, review_id=review["review_id"],
                                               paperclip_client=client, hermes_client=gateway)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(gateway.chat_completion.call_count, 2)
        self.assertTrue(gateway.chat_completion.call_args.args[0].endswith("-compact"))
        self.assertNotIn("DESCARTADO", str(self.room.events()))

    def test_commit_review_gives_each_speaker_one_retry_and_requires_the_reviewers_verdict(self):
        order = "@equipo haced una aportación y haced un commit"
        message = self.room.human(order)
        limited = {"state": "completed", "finish_reason": "length", "text": "BORRADOR DESCARTADO"}
        proposal = {"text": "Limita la oleada en Spawner.cs.", "proposal": {
            "path": "Spawner.cs", "goal": "Limitar la oleada", "criteria": ["La oleada se detiene en 3."]}}
        gateway = Mock()
        gateway.chat_completion.side_effect = [
            limited, {"state": "completed", "text": json.dumps(proposal)},
            limited, {"state": "completed", "text": "He visto Spawner.cs."},
        ]
        call = dict(text=order, message_id=message, allow_auto_execute=True,
                    paperclip_client=Mock(), hermes_client=gateway)
        with patch.object(engine, "submit_request") as submit:
            res = engine.handle_chat_message(self.room, **call)
            self.assertEqual(res["status"], "incomplete")
            self.assertTrue(engine.handle_chat_message(self.room, **call)["duplicate"])
            submit.assert_not_called()
        self.assertEqual(gateway.chat_completion.call_count, 4)
        reviewer_request = json.loads(gateway.chat_completion.call_args_list[-1].args[2][1]["content"])
        self.assertEqual((reviewer_request["path"], reviewer_request["revision"]), ("Spawner.cs", self.revision))
        self.assertEqual(reviewer_request["criteria"], proposal["proposal"]["criteria"])
        self.assertIn("public class Spawner", reviewer_request["evidence"]["content"])
        self.assertNotIn("BORRADOR DESCARTADO", str(reviewer_request) + str(self.room.events()))
        last = self.room.events()[-1]["evidence"]
        self.assertEqual(last["finish_reason"], "missing_review_verdict")
        self.assertIsNone(self.room.d["paperclip"].get("active_task"))

    def test_legacy_recovery_follows_the_latest_owner_request_and_reply_chain(self):
        original = self.room.human("@equipo haced una aportación y haced un commit")
        first = self.room.event("Sofía", "Verifiquemos el cambio.", reply=original)
        self.room.event("MASTER IA", "El turno se cortó.", reply=first,
                        evidence={"kind": "incomplete_chat_reply", "finish_reason": "length"})
        follow = self.room.human("Sigue")
        self.assertEqual(dialogue_runner.interrupted_commit_request(self.room, follow)["id"], original)
        self.room.human("Solo revisa el estado.")
        self.room.event("MASTER IA", "El turno se cortó.", reply=first,
                        evidence={"kind": "incomplete_chat_reply", "finish_reason": "length"})
        self.assertIsNone(dialogue_runner.interrupted_commit_request(self.room, self.room.human("Sigue")))

    def test_only_a_grounded_search_can_open_an_improvement(self):
        propose = "En Spawner.cs, línea 1, probaría el límite de la oleada."
        review = "En Spawner.cs, línea 1, haría una prueba de transición de estado."
        with patch.object(engine, "submit_request", return_value={"duplicate": True}) as submit:
            self.send(propose, review, auto=False)
            submit.assert_not_called()
            self.send(propose, review)
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(submit.call_args.kwargs["path"], "Spawner.cs")

    def test_initial_readme_gets_product_help_and_a_version_pinned_step_instead_of_a_loop(self):
        repo = self.repo.parent / "pruebas"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "README.md").write_text("# pruebas\n", encoding="utf-8")
        git(repo, "add", "README.md")
        git(repo, "commit", "-qm", "README inicial")
        room = self.db.register_or_adopt(repo, attach_starter_team=False, engine="paperclip")
        room.d["paperclip"].update(team_synced=True, roster_versions={}, agent_map={
            "docs": {"agent_id": "docs", "name": "Nico", "profile_id": "docs", "role_kind": "execute"},
            "review": {"agent_id": "review", "name": "Brais", "profile_id": "review", "role_kind": "verify"},
        })
        revision = git(repo, "rev-parse", "HEAD")
        gateway = Mock()
        calls = []

        def model(_run, _model, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            prompt = messages[0]["content"]
            self.assertEqual(kwargs["toolsets"], [])
            if "evidence" in payload:
                self.assertIn("solo lectura en Producto", prompt)
                calls.append("Producto")
                reply = "Falta confirmar a quién le sirve el proyecto antes de elegir el primer hito."
            elif prompt.startswith("Eres Nico"):
                calls.append("Nico")
                self.assertEqual(payload["specialist_findings"][0]["skill"], "Producto")
                reply = "Documentaría en README.md el resultado de ejecutar src/main.py."
            else:
                self.assertTrue(prompt.startswith("Eres Brais"))
                calls.append("Brais")
                self.assertIn("src/main.py", payload["unavailable_files"])
                reply = json.dumps({"stance": "need_file", "text": "Consultando archivo src/main.py", "need_files": [{"path": "src/main.py"}]})
            return {"state": "completed", "text": reply}

        gateway.chat_completion.side_effect = model
        kwargs = dict(text="Busca mejoras", team_discussion=True, hermes_client=gateway, paperclip_client=Mock())
        with patch.object(engine, "submit_request", wraps=engine.submit_request) as submit:
            engine.handle_chat_message(room, **kwargs)
            submit.assert_not_called()
        draft = room.d["paperclip"]["last_proposal"]
        self.assertEqual((draft["kind"], draft["path"], draft["revision"]), ("readme_start", "README.md", revision))
        self.assertEqual(calls, ["Producto", "Nico", "Brais"])
        self.assertFalse(any(e["text"].startswith("Consultando archivo") for e in room.events()))
        self.assertEqual(engine.status_view(room)["specialist_profiles"][0]["role"], "Producto")
        self.assertEqual(engine.status_view(room)["proposal"]["revision"], revision)
        self.assertEqual(memory.get_room_memory(self.db, room.id)[-1]["kind"], "advice")
        gateway.chat_completion.reset_mock()
        self.assertEqual(engine.handle_chat_message(room, **kwargs)["proposal"], draft)
        gateway.chat_completion.assert_not_called()
        self.db.set_prefs(delegated=True, auto_work=True)
        with patch.object(engine, "submit_request", return_value={"duplicate": False, "task": {
            "implementer": {"name": "Nico"}, "reviewer": {"name": "Brais"},
        }}) as submit:
            engine.handle_chat_message(room, **kwargs)
            self.assertEqual(submit.call_args.kwargs["path"], "README.md")
            self.assertEqual(submit.call_args.kwargs["expected_base"], revision)
            self.assertIsNone(engine.status_view(room)["proposal"])
        gateway.chat_completion.assert_not_called()
        room.d["paperclip"]["last_proposal"] = draft  # An older panel/draft survives until a new repository revision.
        git(repo, "commit", "--allow-empty", "-qm", "Nueva versión")
        with self.assertRaisesRegex(ValueError, "cambió desde la propuesta"):
            engine.start_chat_proposal(room, revision, draft["based_on"], hermes_client=gateway, paperclip_client=Mock())

    def test_marketing_is_called_once_and_reuses_reviewer_feedback(self):
        request = "@equipo Buscad mejoras de marketing y posicionamiento"
        seen = []
        gateway = Mock()

        def model(_run, _model, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            if "evidence" in payload:
                seen.append(payload["private_agent_memory"])
                reply = "Comparar dos mensajes entre usuarios que ya completaron la primera partida."
            elif messages[0]["content"].startswith("Eres Brais"):
                self.assertEqual(len(payload["specialist_findings"]), 1)
                reply = json.dumps({"stance": "agree", "text": "De acuerdo en documentar el público en README.md.",
                                    "support_feedback": [{"skill": "Marketing", "lesson": "Mide usuarios distintos, no sesiones."}]})
            else:
                reply = json.dumps({"text": "Describir el público en README.md antes de publicar.",
                                    "proposal": {"path": "README.md", "goal": "Describir el público"},
                                    "ask_specialist": {"skill": "mercadotecnia", "reason": "Otra opinión", "question": "¿Qué medir?"}})
            return {"state": "completed", "text": reply}

        gateway.chat_completion.side_effect = model
        for i in range(2):
            engine.handle_chat_message(self.room, text=request, request_id=f"marketing-{i}", allow_auto_execute=False,
                                       paperclip_client=Mock(), hermes_client=gateway)
        self.assertEqual(len(seen), 2)
        self.assertFalse(seen[0])
        self.assertTrue(any(n["kind"] == "review_feedback" and "usuarios distintos" in n["text"] for n in seen[1]))
        self.assertEqual(len(engine.status_view(self.room)["specialist_profiles"]), 1)

    def test_specialist_remains_visible_after_provider_rejects_for_insufficient_credit(self):
        gateway = Mock()
        gateway.chat_completion.return_value = {"state": "failed", "error": {"code": 402, "message": "Insufficient credits"}}
        pc = self.room.d["paperclip"]
        states = []
        with self.assertRaisesRegex(ValueError, "saldo insuficiente"):
            engine.consult_specialist(self.room, skill="Producto", reason="Es un proyecto inicial",
                                      question="¿A quién va dirigido?", evidence_text="Solo hay README.md",
                                      on_progress=lambda: states.append(pc["specialist_profiles"]["product"]["status"]),
                                      paperclip_client=Mock(), hermes_client=gateway)
        self.assertEqual(states, ["running", "error"])
        self.assertIsNone(pc.get("specialist_run"))
        card, = engine.status_view(self.room)["specialist_profiles"]
        self.assertIn("HTTP 402", card["detail"])
        gateway.chat_completion.assert_called_once()

    def test_prepared_team_covers_project_stage_and_assigns_the_actual_file(self):
        docs = {"profile": "docs", "name": "Nico", "role_kind": "execute"}
        qa = {"profile": "review", "name": "Brais", "role_kind": "verify"}
        brief = {"objective": "Crear una aplicación para talleres", "needs": ["docs", "review"]}
        profiles = professional_team.reserve_profiles(brief, [docs, qa], [])
        self.assertEqual({p["profile_id"] for p in profiles}, {"product", "ux", "engineering", "devops", "marketing"})
        self.assertTrue(all(p["planned"] for p in profiles))
        backend_brief = {"objective": "Mantener la API de pedidos", "needs": ["backend", "data", "review"], "risk": "high"}
        self.assertEqual({p["key"] for p in professional_team.coverage(backend_brief)},
                         {"product", "engineering", "review", "devops", "data", "security"})
        frontend = {"profile_id": "frontend", "name": "Sofía", "role_kind": "execute"}
        self.assertIs(professional_team.implementer_for([docs, frontend], "src/view.html", "Construir el primer flujo"), frontend)

    def test_after_initial_readme_master_pivots_to_discovery_instead_of_another_readme_task(self):
        repo = self.repo.parent / "empezar"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "README.md").write_text("# Aplicación\n\nAlcance por definir.\n", encoding="utf-8")
        git(repo, "add", "README.md")
        git(repo, "commit", "-qm", "Documentación inicial")
        room = self.db.register_or_adopt(repo, attach_starter_team=False, engine="paperclip")
        rev = git(repo, "rev-parse", "HEAD")
        room.d["paperclip"]["history"] = [{"path": "README.md", "integrated_sha": rev, "state": "closed"}]
        self.db.set_prefs(auto_work=True, delegated=True)
        event = engine.reserve_project_discovery(room)
        self.assertIsNotNone(event)
        self.assertIsNone(engine.reserve_project_discovery(room))
        with patch.object(engine, "_discover_products", return_value=[{"name": "Un proyecto"}]) as discovery, \
                patch.object(engine, "submit_request") as submit:
            question = "¿Qué sigue?"
            self.assertFalse(engine.use_master_reply(room, question, None))
            result = engine.handle_chat_message(room, text=question, message_id=event, paperclip_client=Mock(), hermes_client=Mock())
            self.assertEqual(result["ideas"], [{"name": "Un proyecto"}])
            self.assertTrue(discovery.call_args.kwargs["engineering"])
            submit.assert_not_called()
        config = room.state()[1]["config"]
        status = engine.status_view(room, config=config, files=["README.md"])
        self.assertEqual(status["next_step"]["kind"], "discovery")
        self.assertIn("engineering", {p["profile_id"] for p in status["specialist_profiles"]})

    def test_pending_elige_tu_is_resumed_once_and_launches_the_confirmed_choice(self):
        initial = self.room.event("MASTER IA", "Comparé dos opciones para el primer prototipo.", coordination=True)
        pc = self.room.d["paperclip"]
        template = dict(audience="Diseñadores", problem="No pueden comprobar el contraste rápidamente.",
                        prototype="Introducir dos colores y comprobar su contraste.", difference="Funciona localmente.",
                        validation="Verificar un par que cumple y otro que no cumple.")
        pc["idea_board"] = dict(ideas=[dict(template, name="Otra idea"), dict(template, name="ClickCheck")],
                                selected=None, event_id=initial, next_question="¿Qué idea prefieres?")
        instruction = "Elige tú la que quieras"
        owner = self.room.human(instruction)
        self.room.event("MASTER IA", "Elijo la opción 2: ClickCheck. El flujo se puede probar en local.", reply=owner, member="master-ia")
        self.db.set_prefs(delegated=True, auto_work=True)
        self.assertEqual(engine.reserve_pending_idea(self.room)["id"], owner)
        self.assertIsNone(engine.reserve_pending_idea(self.room))

        hermes = Mock()
        hermes.chat_completion.return_value = {"state": "completed", "text": "ClickCheck es viable con dos entradas de color y una comprobación local."}
        result_task = {"issue_id": "DEK-1", "implementer": {"name": "Vega Web"}, "reviewer": {"name": "Brais"}}
        with patch.object(engine, "submit_request", return_value={"duplicate": False, "task": result_task}) as submit:
            result = engine.orchestrate_from_chat(self.room, text=instruction, message_id=owner,
                                                  paperclip_client=Mock(), hermes_client=hermes)
            self.assertEqual(result["action"], "prototype_submitted")
            self.assertEqual(pc["idea_board"]["selected"], 2)
            self.assertEqual(pc["idea_board"]["next_question"], "")
            self.assertEqual(pc["idea_board"]["prototype_issue"], "DEK-1")
            self.assertIn("ClickCheck", submit.call_args.kwargs["title"])
            self.assertEqual(submit.call_args.kwargs["path"], "prototype.html")
            self.assertTrue(submit.call_args.kwargs["prototype"])
            hermes.chat_completion.assert_called_once()
            self.assertIn("solo lectura en Ingeniería de software", hermes.chat_completion.call_args.args[2][0]["content"])
            self.assertEqual(engine.orchestrate_from_chat(self.room, text=instruction, message_id=owner)["action"], "prototype_already_planned")
            submit.assert_called_once()

    def test_master_can_resolve_a_noncritical_unknown_by_calling_one_agent(self):
        self.db.set_prefs(delegated=True, auto_work=True)
        msg = self.room.human("¿Qué dato inicial medirías sin molestarme?")
        gateway = Mock()
        gateway.chat_completion.side_effect = [{"state": "completed", "text": json.dumps({"ask_specialist": {
            "skill": "Datos", "reason": "Hace falta una señal medible.", "question": "¿Qué dato local mide el primer uso?"}})},
            {"state": "completed", "text": "Mediría si se completa el primer flujo con datos de muestra."},
            {"state": "completed", "text": "He contrastado la medida con Datos. Usaremos la finalización del primer flujo."}]
        answer = engine.reply_as_master(self.room, text="¿Qué dato inicial medirías sin molestarme?", message_id=msg,
                                        paperclip_client=Mock(), hermes_client=gateway)
        self.assertIn("primer flujo", answer["result"])
        self.assertEqual(gateway.chat_completion.call_count, 3)
        self.assertIn("datos de muestra", gateway.chat_completion.call_args.args[2][1]["content"])
        visible = [e for e in self.room.events() if e.get("reply") == msg and not e.get("internal_coordination")]
        self.assertEqual([e["author"] for e in visible], ["MASTER IA"])
        advisor = self.room.d["paperclip"]["specialist_profiles"]["data"]
        self.assertEqual(visible[0]["specialist_sources"][0]["name"], advisor["name"])
        self.assertNotIn(advisor["name"], ("Datos", "Especialista · Datos"))

    def test_utility_doubt_consults_ux_and_generic_followup_stays_on_product(self):
        self.db.set_prefs(delegated=True, auto_work=True)
        (self.repo / "prototype.html").write_text("<button>Hacer ahora</button>", encoding="utf-8")
        git(self.repo, "add", "prototype.html")
        git(self.repo, "commit", "-qm", "UI observable")
        pc = self.room.d["paperclip"]
        pc["agent_map"]["ux"] = {"agent_id": "ux", "profile_id": "ux", "name": "Sofía", "role_kind": "specialist"}
        gateway = Mock()

        def critique(_run, _model, messages, **kwargs):
            self.assertIn("Eres Sofía, especialista de solo lectura", messages[0]["content"])
            self.assertEqual(kwargs["toolsets"], [])
            context = json.loads(json.loads(messages[1]["content"])["evidence"])
            self.assertIn("ver si es util", context["solicitud"])
            self.assertTrue(any(s["path"] == "prototype.html" and "Hacer ahora" in s["content"] for s in context["muestras"]))
            return {"state": "completed", "text": "Un botón no prueba que empiecen. Compáralo con usar un temporizador."}

        gateway.chat_completion.side_effect = critique
        question = "Abnalizad el proyecto para ver si es util"
        with patch.object(engine, "submit_request") as submit:
            for text in (question, "Busca mejoras"):
                msg = self.room.human(text)
                result = engine.orchestrate_from_chat(self.room, text=text, message_id=msg,
                                                      paperclip_client=Mock(), hermes_client=gateway)
                self.assertEqual(result["action"], "product_review")
                verdict = next(e for e in self.room.events() if e["id"] == result["event_id"])
                self.assertIn("no valida la utilidad", verdict["text"])
                source, = verdict["specialist_sources"]
                self.assertEqual(source["name"], "Sofía")
                response = next(e for e in self.room.events() if e["id"] == source["event"])
                self.assertFalse(response["internal_coordination"])
                self.assertEqual(engine.orchestrate_from_chat(self.room, text=text, message_id=msg,
                                 hermes_client=gateway)["event_id"], result["event_id"])
            self.assertIsNone(engine.orchestrate_from_chat(self.room, text="Busca mejoras de código"))
            submit.assert_not_called()
        self.assertEqual(gateway.chat_completion.call_count, 2)
        self.assertIsNone(pc.get("active_task"))

    def test_failed_utility_consultation_never_claims_the_product_is_validated(self):
        gateway = Mock()
        gateway.chat_completion.side_effect = RuntimeError("Hermes no disponible")
        text = "@equipo No veo que sea útil la app"
        msg = self.room.human(text)
        result = engine.orchestrate_from_chat(self.room, text=text, message_id=msg, hermes_client=gateway)
        self.assertIn("No pude completar la consulta", result["result"])
        self.assertIn("utilidad sigue sin demostrar", result["result"])
        gateway.chat_completion.assert_called_once()
