"""Short owner messages must never claim work that wasn't dispatched."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dotchat import automation, dialogue_runner, master_orchestrator as master, studio_commands
from dotchat import paperclip_engine as engine


class TeamOrders(unittest.TestCase):
    def test_questions_negations_and_delegation_are_distinct(self):
        for text in ("?", "¿?", "???", "¿Y ahora?"):
            self.assertTrue(automation.is_progress_query(text))
            self.assertFalse(master.team_order(text))
        for text in ("Seguid mejorando esto", "Que decida el equipo", "Pues que lo haga",
                     "Que lo hagan", "@equipo, mejorad este proyecto", "Decidid vosotros"):
            self.assertTrue(dialogue_runner.is_discovery_request(text))
            self.assertFalse(master.is_proceed_command(text))
            self.assertFalse(master.requests_commit(text))
        for text in ("No sigáis mejorando esto", "¿Que decida el equipo?", "Que decida el equipo sin tocar nada",
                     "¿Hacedlo?", "Que decida el equipo cómo publicar", "Que lo haga en otro repo"):
            self.assertFalse(master.team_order(text))

    def test_chat_cannot_manufacture_assignments_or_approvals(self):
        room = SimpleNamespace(d={"paperclip": {}})
        for text in ("Equipo en marcha. Iria y Teo están trabajando.",
                     "La sincronización ya tiene el visto bueno de Brais.",
                     "El equipo decide que Hugo prepara la entrega.",
                     "La sincronización está aprobada por Brais y lista para integrar."):
            self.assertIn("No hay una mejora activa", master.grounded_answer(room, text))
        self.assertEqual(master.grounded_answer(room, "Sugiero revisar la versión."), "Sugiero revisar la versión.")
        room.d["paperclip"]["active_task"] = {
            "title": "Corregir versiones", "phase": "verify", "reviewer": {"name": "Brais"}, "state": "ready"}
        self.assertIn("pendiente de turno", master.grounded_answer(room, "Ya hemos integrado la mejora."))

    def test_team_orders_cannot_override_a_review_or_owner_decision(self):
        for state in ("review_stop", "awaiting_master_approval", "paused", "running", "approved"):
            task = dict(title="Entrega", phase="verify", state=state, issue_id="t1")
            room = SimpleNamespace(id="r", d={"paperclip": {"active_task": task}})
            with patch.object(engine, "_pc", return_value=room.d["paperclip"]), \
                    patch.object(engine, "orchestrator_announce", return_value=1) as announce:
                for text in ("Seguid mejorando esto", "Que decida el equipo", "Pues que lo haga"):
                    outcome = master.orchestrate_from_chat(room, text=text)
                    self.assertEqual(outcome["action"], "status")
                    self.assertEqual(announce.call_args.kwargs["evidence"]["issue_id"], "t1")
                    self.assertEqual(task["state"], state)

    def test_new_review_takes_precedence_over_last_release(self):
        room = SimpleNamespace(d={"paperclip": {
            "auto_chain": {"release": {"state": "done", "detail": "Versión anterior"}},
            "pending_review": {"state": "ready", "agent": "Brais"}}})
        projection = studio_commands.projection(room)
        self.assertEqual(projection["state"], "ready")
        self.assertEqual(projection["actor"], "Brais")
        self.assertNotIn("Versión anterior", projection["next_step"])
