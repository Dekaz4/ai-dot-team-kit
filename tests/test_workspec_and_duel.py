"""Tests for Fuzzy/AST Patcher, MASTER IA WorkSpec + Context Slicing, Role Disagreement & Live A/B Duel."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

from dotchat import duel, memory, paperclip_engine as engine, preview, router, workspec
from dotchat.gitops import git
from dotchat.store import StoreDB
from dotchat.web_assets import static_resource
from dotkit.validators import apply_structured_edits
from tests.test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo


class FuzzyPatcherAndWorkSpecTests(unittest.TestCase):
    def test_fuzzy_patcher_handles_crlf_trailing_spaces_reindent_and_ast_symbol(self):
        base = (
            "class CartService:\r\n"
            "    def compute_total(self, items):   \r\n"
            "        subtotal = sum(x['price'] for x in items)\r\n"
            "        return subtotal\r\n"
            "\r\n"
            "    def clear(self):\r\n"
            "        return []\r\n"
        )
        # 1. Model outputs LF + wrong indentation (0 spaces instead of 8) -> auto-matches & re-indents cleanly!
        edits = [{
            "search": "subtotal = sum(x['price'] for x in items)\nreturn subtotal",
            "replace": "subtotal = sum(max(0, x['price']) for x in items)\nreturn round(subtotal, 2)",
        }]
        patched = apply_structured_edits(base, edits, is_python=True)
        self.assertIn("        subtotal = sum(max(0, x['price']) for x in items)\r\n        return round(subtotal, 2)\r\n", patched)

        # 2. Explicit Python AST symbol anchor replacement preserves class method indentation
        sym_patched = apply_structured_edits(
            patched,
            [{"search": "", "symbol": "clear", "replace": "def clear(self):\n    self.cleared = True\n    return []"}],
            is_python=True,
        )
        self.assertIn("    def clear(self):\r\n        self.cleared = True\r\n        return []", sym_patched)

        # 3. Ambiguous duplicate block is still strictly rejected
        dup_code = "def a():\n    value = compute_default_item()\n\ndef b():\n    value = compute_default_item()\n"
        with self.assertRaises(ValueError):
            apply_structured_edits(dup_code, [{"search": "value = compute_default_item()", "replace": "value = 0"}], is_python=True)

    def test_context_slicing_and_mini_routing_with_workspec(self):
        funcs = [
            f"def helper_{i}(x):\n    # relleno de modulo {i}\n    return x + {i}\n"
            for i in range(280)
        ]
        funcs.insert(140, "def calculate_invoice_tax(amount, rate=0.21):\n    tax = amount * rate\n    return round(amount + tax, 2)\n")
        big_file = "\n".join(funcs)
        self.assertGreater(len(big_file), 16500)

        spec = {
            "files_scope": ["billing.py"],
            "target_anchors": [{"path": "billing.py", "symbols": ["calculate_invoice_tax"], "ranges": []}],
            "exact_changes": ["Validar que amount >= 0 en calculate_invoice_tax"],
        }
        sliced = workspec.slice_file_for_executor("billing.py", big_file, work_spec=spec, query_text="calculate_invoice_tax")
        self.assertTrue(sliced["sliced"])
        self.assertIn("calculate_invoice_tax", sliced["focus_symbols"])
        joined_windows = "\n".join(w["code"] for w in sliced["windows"])
        self.assertIn("def calculate_invoice_tax(amount, rate=0.21):", joined_windows)
        self.assertLess(len(joined_windows), len(big_file) // 3)

        # Speculative Cascade: 1st attempt ALWAYS gpt-6-luna; 1st retry -> gpt-6.2-sol; 2nd retry -> gpt-6.2-astra
        r_without = router.select_route(provider="openai", phase="execute", profile="backend", source_len=len(big_file), has_work_spec=False)
        r_with = router.select_route(provider="openai", phase="execute", profile="backend", source_len=len(big_file), has_work_spec=True)
        r_retry1 = router.select_route(provider="openai", phase="execute", profile="backend", source_len=len(big_file), rejections=1, has_work_spec=True)
        r_retry2 = router.select_route(provider="openai", phase="execute", profile="backend", source_len=len(big_file), rejections=2, has_work_spec=True)
        self.assertEqual(r_without["tier"], "flagship")
        self.assertEqual(r_with["primary_model"], "gpt-6-luna")
        self.assertEqual(r_retry1["primary_model"], "gpt-6.2-sol")
        self.assertEqual(r_retry2["primary_model"], "gpt-6.2-astra")

        # QA Risk Semaphore: normal -> gpt-6-luna; high -> gpt-6.2-sol (and Astra on security/large high-risk)
        qa_norm = router.select_route(provider="openai", phase="verify", profile="review", paperclip_worker=True, work_spec_risk="normal")
        qa_high = router.select_route(provider="openai", phase="verify", profile="review", paperclip_worker=True, work_spec_risk="high")
        qa_crit = router.select_route(provider="openai", phase="verify", profile="security", paperclip_worker=True, work_spec_risk="high")
        self.assertEqual(qa_norm["primary_model"], "gpt-6-luna")
        self.assertEqual(qa_high["primary_model"], "gpt-6.2-sol")
        self.assertEqual(qa_crit["primary_model"], "gpt-6.2-astra")


class StudioConversationAndLiveDuelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.home = self.base / "home"
        self.base_sha = _init_git_repo(self.repo)
        (self.repo / "prototype.html").write_text(
            "<!doctype html><html><body><h1>Demo</h1><main id='app'><button>Empezar</button></main></body></html>\n",
            encoding="utf-8",
        )
        git(self.repo, "add", "prototype.html")
        git(self.repo, "commit", "-qm", "initial prototype")
        self.base_sha = git(self.repo, "rev-parse", "HEAD")

        self.hermes_srv = MockHermesServer()
        self.pc_srv = MockPaperclipServer()
        self.db = StoreDB(self.home)
        self.db.set_prefs(delegated=True, auto_work=True)
        self.room = self.db.register_or_adopt(self.repo, project_name="duel-studio", attach_starter_team=True)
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

    def test_run_next_turn_eliminates_duplicate_content_and_files_payload(self):
        sub = engine.submit_request(
            self.room,
            title="Añadir subtítulo claro en prototype.html",
            criteria=["Mostrar subtítulo breve"],
            path="prototype.html",
        )
        self.assertIn("work_spec", sub["task"])
        seen_payloads = []

        def inspect_turn(body):
            user_obj = json.loads(body["messages"][1]["content"])
            seen_payloads.append(user_obj)
            return {
                "state": "completed",
                "finish_reason": "stop",
                "text": json.dumps({
                    "text": "Subtítulo listo para revisión.",
                    "path": "prototype.html",
                    "base_sha": self.base_sha,
                    "edits": [{"search": "<h1>Demo</h1>", "replace": "<h1>Demo</h1><p>Rápido</p>"}],
                }),
            }

        self.hermes_srv.next_response = inspect_turn
        res = engine.run_next_turn(self.room)
        self.assertTrue(res["accepted"])
        self.assertEqual(len(seen_payloads), 1)
        # Single small file sends 'content' ONLY (not duplicated inside 'files') + compiled 'work_spec'
        self.assertIn("content", seen_payloads[0])
        self.assertNotIn("files", seen_payloads[0])
        self.assertIn("work_spec", seen_payloads[0])

    def test_master_workspec_milestone_queue_drives_fast_two_turn_handoff(self):
        mock_hermes = Mock()
        mock_hermes.chat_completion.return_value = {
            "state": "completed",
            "model": "gpt-6.2-astra",
            "usage": {"prompt_tokens": 120, "completion_tokens": 90, "total_tokens": 210},
            "text": json.dumps({
                "director_summary": "Divido el trabajo en dos entregas limpias.",
                "files_scope": ["app.py"],
                "exact_changes": ["Normalizar espacios en greet(name) dentro de app.py"],
                "do_not_touch": ["No romper el prefijo 'hola '"],
                "acceptance_checks": ["greet(' Ana ') devuelve 'hola Ana'"],
                "next_steps": [
                    {"path": "prototype.html", "title": "Reflejar saludo limpio en cabecera", "criteria": ["Actualizar h1"]}
                ],
            }),
        }
        msg_id = self.room.human("@MASTER_IA Normaliza el nombre en #app.py y deja preparado el siguiente paso visual en la portada")
        orch = engine.orchestrate_from_chat(self.room, text="@MASTER_IA Normaliza el nombre en #app.py y deja preparado el siguiente paso visual en la portada", message_id=msg_id, hermes_client=mock_hermes)
        self.assertEqual(orch["action"], "submitted")
        pc = self.room.d["paperclip"]
        self.assertEqual(pc["active_task"]["work_spec"]["mode"], "master_architect")
        self.assertEqual(len(pc["milestone_queue"]), 1)

        # Simulate closing step 1 -> reserve_autonomous_followup pops milestone_queue with max_hops=1!
        closed_task = dict(pc["active_task"], state="closed", integrated_sha="a" * 40)
        pc["active_task"] = None
        self.room.save()
        followup = engine.reserve_autonomous_followup(self.room, closed_task)
        self.assertIsNotNone(followup)
        self.assertEqual(followup["max_hops"], 1)
        self.assertIn("prototype.html", followup["prompt"])
        self.assertEqual(pc["milestone_queue"], [])

    def test_debate_disagreement_offers_duel_and_live_ab_duel_integrates_winner(self):
        # 1. Two teammates genuinely disagree during conversation -> MASTER IA emits duel_offer!
        turn = {"n": 0}

        def spirited_debate(_body):
            turn["n"] += 1
            if turn["n"] == 1:
                return {"state": "completed", "text": json.dumps({
                    "text": "@Brais Propongo un modo minimalista de un solo botón grande en prototype.html.",
                    "proposal": {"path": "prototype.html", "goal": "Pantalla minimalista de 1 clic sin distracciones"},
                })}
            return {"state": "completed", "text": json.dumps({
                "stance": "disagree",
                "text": "No lo veo, perdemos contexto. Prefiero añadir contador de progreso visible en prototype.html.",
                "proposal": {"path": "prototype.html", "goal": "Vista guiada con barra de progreso y contador"},
            })}

        self.hermes_srv.next_response = spirited_debate
        m1 = self.room.human("@equipo ¿Cómo mejoramos la pantalla principal de prototype.html?")
        deb = engine.handle_chat_message(
            self.room,
            text="@equipo ¿Cómo mejoramos la pantalla principal de prototype.html?",
            author="MASTER",
            message_id=m1,
            team_discussion=True,
            max_hops=1,
        )
        self.assertIn("duel_offer", deb)
        self.assertIsNotNone(self.room.d["paperclip"].get("duel_offer"))
        self.assertTrue(any((e.get("evidence") or {}).get("kind") == "duel_offer" for e in self.room.events(10)))

        # 2. Owner launches Live A/B Duel -> MASTER IA plans + 2 mini builders create isolated branches A & B!
        duel_calls = {"n": 0}

        def duel_responder(_body):
            duel_calls["n"] += 1
            if duel_calls["n"] == 1:
                return {"state": "completed", "model": "gpt-6.2-astra", "text": json.dumps({
                    "title": "Minimalismo 1-clic vs Progreso guiado",
                    "option_a": {"label": "Enfoque A · 1-Clic", "approach": "Cero ruido visual", "exact_changes": ["Dejar botón directo grande"]},
                    "option_b": {"label": "Enfoque B · Guiado", "approach": "Feedback de avance", "exact_changes": ["Añadir contador 1/3 junto al botón"]},
                })}
            if duel_calls["n"] == 2:
                return {"state": "completed", "model": "gpt-6.2-sol", "text": json.dumps({
                    "text": "Mi versión 1-Clic elimina toda fricción inicial.",
                    "path": "prototype.html",
                    "base_sha": self.base_sha,
                    "edits": [{"search": "<button>Empezar</button>", "replace": "<button class='hero'> ¡Ya! </button>"}],
                })}
            return {"state": "completed", "model": "gpt-6.2-sol", "text": json.dumps({
                "text": "Mi versión guiada orienta al usuario con progreso 1/3.",
                "path": "prototype.html",
                "base_sha": self.base_sha,
                "edits": [{"search": "<button>Empezar</button>", "replace": "<span>Paso 1/3</span><button>Siguiente</button>"}],
            })}

        self.hermes_srv.next_response = duel_responder
        d_res = duel.run_duel(self.room, message_id=self.room.human("Que cada uno construya su propuesta"))
        self.assertEqual(d_res["action"], "duel_ready")
        active_duel = d_res["duel"]
        self.assertEqual(len(active_duel["contenders"]), 2)
        sha_a = active_duel["contenders"][0]["sha"]
        sha_b = active_duel["contenders"][1]["sha"]
        self.assertNotEqual(sha_a, sha_b)
        # Main branch untouched while owner compares A vs B in Split Sandbox!
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base_sha)

        # Both A and B render cleanly via preview_data(pin_sha=...)!
        prev_a = preview.preview_data(self.room, "main", path="prototype.html", pin_sha=sha_a)
        prev_b = preview.preview_data(self.room, "main", path="prototype.html", pin_sha=sha_b)
        self.assertIn("¡Ya!", prev_a["html"])
        self.assertIn("Paso 1/3", prev_b["html"])

        # 3. Owner picks Option B as winner -> cleanly integrated into main & recorded in timeline + memory!
        win = duel.choose_duel_winner(self.room, slot="B", duel_id=active_duel["duel_id"])
        self.assertTrue(win["integrated"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), sha_b)
        self.assertIn("Paso 1/3", (self.repo / "prototype.html").read_text(encoding="utf-8"))
        sv = engine.status_view(self.room)
        self.assertTrue(any(v["sha"] == sha_b for v in sv["version_timeline"]))
        prefs_notes = [n["text"] for n in memory.get_room_memory(self.db, self.room.id, limit=10) if n.get("kind") == "owner_preference"]
        self.assertTrue(any("Enfoque B" in t for t in prefs_notes))

    def test_que_mejorarias_picks_frontend_over_docs_and_never_wipes_reply_on_need_file(self):
        # Reproduce exact Dekaz4/pruebas setup: 135-line prototype.html + 67-line README.md, with 'docs' listed first in agent_map
        long_proto = "\n".join(["<!doctype html><html><body>"] + [f"<p>Linea {i}</p>" for i in range(1, 133)] + ["<button>Accion final</button></body></html>"])
        long_readme = "\n".join(["# Proyecto"] + [f"Detalle {i}" for i in range(1, 67)])
        (self.repo / "prototype.html").write_text(long_proto, encoding="utf-8")
        (self.repo / "README.md").write_text(long_readme, encoding="utf-8")
        git(self.repo, "add", "prototype.html", "README.md")
        git(self.repo, "commit", "-qm", "135-line prototype + 67-line readme")

        pc = self.room.d["paperclip"]
        old_map = dict(pc["agent_map"])
        sample_exec = next(v for v in old_map.values() if v.get("role_kind") == "execute")
        sample_rev = next(v for v in old_map.values() if v.get("role_kind") == "verify")
        # The deliberately ordered roster below is manual. A fresh repository
        # scan would replace the fixture before we can exercise turn selection.
        self.room.d["managed_team"] = False
        pc["agent_map"] = {
            "docs": dict(sample_exec, profile_id="docs", role_profile_id="docs", name="Nico", role="Documentación", role_kind="execute"),
            "frontend": dict(sample_exec, profile_id="frontend", role_profile_id="frontend", name="Sofía", role="Frontend", role_kind="execute"),
            "review": dict(sample_rev, profile_id="review", role_profile_id="review", name="Brais", role="Revisión técnica", role_kind="verify"),
        }
        self.room.save()

        calls = []

        def responder(body):
            sys_txt = body["messages"][0]["content"]
            user_obj = json.loads(body["messages"][1]["content"])
            calls.append((sys_txt.split(" (")[0], len(user_obj.get("repo_evidence") or [])))
            if len(calls) == 1:
                # Agent asks for the rest of prototype.html without start/end on first fetch_try
                return {"state": "completed", "text": json.dumps({
                    "text": "@Brais, reviso el final del prototipo antes de cerrar mi propuesta.",
                    "need_files": [{"path": "prototype.html"}],
                    "stance": "need_file",
                })}
            if len(calls) == 2:
                # Verify lines 96..135 ('Accion final') were loaded into repo_evidence on fetch_try=1!
                ev_text = "\n".join(s["content"] for s in user_obj["repo_evidence"] if s["path"] == "prototype.html")
                assert "Accion final" in ev_text, "Second chunk of prototype.html was not loaded!"
                return {"state": "completed", "text": json.dumps({
                    "text": "@Brais Mejoraría el botón 'Accion final' en prototype.html para dar feedback inmediato.",
                    "proposal": {"path": "prototype.html", "goal": "Feedback inmediato en botón final"},
                })}
            return {"state": "completed", "text": json.dumps({
                "stance": "agree",
                "text": "@Sofía Bien visto, cuidando que no dispare doble clic en prototype.html.",
            })}

        self.hermes_srv.next_response = responder
        m = self.room.human("Que mejorarias")
        res = engine.handle_chat_message(self.room, text="Que mejorarias", author="MASTER", message_id=m)
        # 1. Sofía (Frontend) opened instead of Nico (Documentación)!
        self.assertTrue(calls[0][0].startswith("Eres Sofía"), f"Expected Sofía to open, got {calls[0][0]}")
        # 2. Zero 'La evidencia disponible no basta' wipeouts!
        visible_texts = [e["text"] for e in self.room.events(10)]
        self.assertFalse(any("La evidencia disponible no basta" in t for t in visible_texts))
        self.assertTrue(any("Feedback inmediato" in t or "Accion final" in t for t in visible_texts))

    def test_paused_managed_team_never_crashes_delegation_and_luna_cascade_with_qa_risk(self):
        # 1. Synced teammates default to gpt-6-luna across the studio
        for prof in self.room.d["paperclip"]["agent_map"].values():
            self.assertEqual(prof["model"], "gpt-6-luna")

        # 2. Reproduce RTS_Oleadas_Coop scenario: managed_team=True + room paused mid-debate (blocked=True)
        self.room.d["managed_team"] = True
        self.room.d["blocked"] = True
        self.room.d["paperclip"]["auto_chain"] = {"paused": True, "active": False}
        self.room.save()

        seen_models = []
        turn = {"n": 0}

        def debate_while_paused(body):
            seen_models.append(body.get("model"))
            turn["n"] += 1
            if turn["n"] == 1:
                return {"state": "completed", "model": body.get("model"), "text": json.dumps({
                    "text": "@Brais Propongo comprobar el código de salida en app.py.",
                    "proposal": {"path": "app.py", "goal": "Comprobar salida limpia en greet"},
                })}
            return {"state": "completed", "model": body.get("model"), "text": json.dumps({
                "stance": "agree",
                "text": "@Vega De acuerdo con asegurar ese borde en app.py.",
            })}

        self.hermes_srv.next_response = debate_while_paused
        msg = self.room.human("Busca mejoras")
        res = engine.handle_chat_message(self.room, text="Busca mejoras", author="MASTER", message_id=msg, team_discussion=True)
        self.assertEqual(len(res["replies"]), 2)
        self.assertTrue(all(m == "gpt-6-luna" for m in seen_models), f"Expected gpt-6-luna in debate, got {seen_models}")
        prop = self.room.d["paperclip"]["last_proposal"]
        self.assertIsNotNone(prop)
        self.assertEqual(prop["work_spec"]["risk"], "normal")
        self.assertIsNone(self.room.d["paperclip"]["active_task"])

        # 3. Unpause & launch -> Execute Attempt 1 runs on gpt-6-luna; if local patch fails, Attempt 2 escalates to gpt-6.2-sol;
        # then normal-risk QA reviews in gpt-6-luna!
        self.room.d["blocked"] = False
        self.room.d["paperclip"]["auto_chain"]["paused"] = False
        self.room.save()
        engine.start_chat_proposal(self.room, prop["revision"], prop["based_on"])

        turn_models = []
        step_n = {"n": 0}

        def cascade_turns(body):
            turn_models.append(body.get("model"))
            step_n["n"] += 1
            if step_n["n"] == 1:
                # Simulate Luna missing the exact patch block on 1st try -> triggers free local rejection & retry
                return {"state": "completed", "model": body.get("model"), "text": json.dumps({
                    "text": "Intento 1 en Luna", "path": "app.py", "base_sha": self.base_sha,
                    "edits": [{"search": "NO_COINCIDE_BLOQUE", "replace": "x"}],
                })}
            if step_n["n"] == 2:
                # Attempt 2 automatically escalated to gpt-6.2-sol!
                return {"state": "completed", "model": body.get("model"), "text": json.dumps({
                    "text": "Resuelto limpio en Sol", "path": "app.py", "base_sha": self.base_sha,
                    "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}],
                })}
            # Step 3 is QA verify (risk='normal') -> runs in gpt-6-luna!
            head_sha = self.room.d["paperclip"]["active_task"]["head_sha"]
            return {"state": "completed", "model": body.get("model"), "text": json.dumps({
                "decision": "approve", "sha": head_sha, "criterion": "Ok", "text": "Revisado y aprobado.",
            })}

        self.hermes_srv.next_response = cascade_turns
        r1 = engine.run_next_turn(self.room)
        self.assertFalse(r1["accepted"])
        self.assertEqual(r1["reason"], "patch_retry_pending")
        r2 = engine.run_next_turn(self.room)
        self.assertTrue(r2["accepted"])
        r3 = engine.run_next_turn(self.room)
        self.assertEqual(r3["decision"], "approve")
        self.assertEqual(turn_models, ["gpt-6-luna", "gpt-6.2-sol", "gpt-6-luna"])
        engine.orchestrator_auto_close(self.room)

        # 4. High-risk changes get reasoning capacity on the first implementation and an independent QA pass.
        cur_sha = git(self.repo, "rev-parse", "HEAD")
        sub_hi = engine.submit_request(
            self.room,
            title="Validar token de autenticación y permisos en app.py",
            criteria=["Rechazar token vacío"],
            path="app.py",
        )
        self.assertEqual(sub_hi["task"]["work_spec"]["risk"], "high")
        hi_models = []

        def high_risk_turns(body):
            hi_models.append(body.get("model"))
            if len(hi_models) == 1:
                return {"state": "completed", "model": body.get("model"), "text": json.dumps({
                    "text": "Validación lista", "path": "app.py", "base_sha": cur_sha,
                    "edits": [{"search": "return 'hola ' + name + '!'", "replace": "return 'hola ' + name.strip() + '!'"}],
                })}
            head_sha = self.room.d["paperclip"]["active_task"]["head_sha"]
            return {"state": "completed", "model": body.get("model"), "text": json.dumps({
                "decision": "approve", "sha": head_sha, "criterion": "Token", "text": "Auditoría de riesgo alto superada.",
            })}

        self.hermes_srv.next_response = high_risk_turns
        self.assertTrue(engine.run_next_turn(self.room)["accepted"])
        self.assertEqual(engine.run_next_turn(self.room)["decision"], "approve")
        self.assertEqual(hi_models, ["gpt-6.2-astra", "gpt-6.2-sol"])

    @unittest.skipUnless(shutil.which("node"), "Node requerido para test UI")
    def test_ui_renders_pipeline_rail_duel_offer_and_version_capsule(self):
        _, content = static_resource("/static/workspace.js")
        script = content.decode("utf-8")
        sha = "b" * 40
        js_test = f"""
const assert = require("node:assert/strict");
const nodes = new Map();
const document = {{
  addEventListener() {{}},
  querySelector() {{ return {{content:"tok"}}; }},
  getElementById(k) {{
    if (!nodes.has(k)) nodes.set(k, {{
      innerHTML:"", textContent:"", value:"", dataset:{{}}, hidden:false,
      classList:{{add(){{}},remove(){{}}}}, querySelectorAll(){{return []}}, focus(){{}}, style:{{}}
    }});
    return nodes.get(k);
  }},
  querySelectorAll(){{return []}}
}};
{script}
const r = S.room = {{
  id:"r1", name:"StudioApp", engine:"paperclip", members:[], files:[{{path:"prototype.html"}}],
  kit_status:{{target:"main"}}, automation:{{delegated:true}}, usage:{{count:2,tokens:300,reserved:0,cost_usd:0.0042}},
  limits:{{calls:20,output:1800,total:30000}},
  paperclip:{{
    spend:{{usd:0.0042,tokens:300,runs:2}},
    duel:{{duel_id:"duel-1", state:"ready", title:"A vs B", contenders:[{{slot:"A",sha:"{sha}",smoke_ok:true}}]}},
    version_timeline:[{{version:"v1",sha:"{sha}",title:"Prototipo",path:"prototype.html",origin:"history"}}],
  }},
  events:[
    {{id:1, author:"MASTER IA", at:1700000000, evidence:{{kind:"duel_offer", option_a:{{agent:"Vega",goal:"1 clic"}}, option_b:{{agent:"Sofía",goal:"Guiado"}}}}, text:"Dos posturas"}},
    {{id:2, author:"Vega", member:"m1", at:1700000010, evidence:{{kind:"duel_pitch", duel_id:"duel-1", slot:"A", sha:"{sha}", file:"prototype.html", added:4, removed:1}}, text:"Mi opción A"}}
  ]
}};
renderRoom(false);
assert.match(document.getElementById("pipelineRail").innerHTML, /WorkSpec[\\s\\S]*Código[\\s\\S]*Split A\\/B listo/);
const feedHtml = document.getElementById("feedInner").innerHTML;
assert.match(feedHtml, /Que cada uno construya su propuesta/);
assert.match(feedHtml, /Elegir Opción A/);
assert.match(feedHtml, /Probar en vivo/);
"""
        proc = subprocess.run(["node", "-"], input=js_test.encode("utf-8"), capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))

    def test_one_click_openrouter_free_reconfigures_everything_with_identical_cascade_and_429_failover(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        import urllib.request
        from dotchat import webapp
        from dotchat.hermes import OpenRouterFreeClient
        from dotchat.web_assets import render_html

        # 1. Start mock OpenRouter :free server that returns 429 on 1st model and succeeds on 2nd :free model!
        or_calls = []

        class MockORHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                if self.path.endswith("/key"):
                    raw = json.dumps({"data": {"label": "fixture"}}).encode()
                    self.send_response(200 if self.headers.get("Authorization") == "Bearer sk-or-test-free-key" else 401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                if self.path.endswith("/models"):
                    raw = json.dumps({"data": [
                        {"id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"},
                        {"id": "meta/muse-ember-1.1:free"},
                        {"id": "nvidia/nemotron-3-ultra-550b-a55b:free"},
                        {"id": "openrouter/free"},
                    ]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                ln = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(ln).decode("utf-8"))
                mod = body.get("model", "")
                or_calls.append(mod)
                # Strictly verify every single call is a $0 :free model!
                assert mod == "openrouter/free" or mod.endswith(":free"), f"Non-free model called: {mod}"
                if len(or_calls) == 1:
                    err = json.dumps({"error": {"message": "Temporarily rate-limited upstream", "code": 429}}).encode("utf-8")
                    self.send_response(429)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                resp = json.dumps({
                    "model": mod,
                    "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                        "text": "Cambio aplicado con modelo gratuito tras failover automático.",
                        "path": "app.py",
                        "base_sha": git(self.server.repo, "rev-parse", "HEAD"),
                        "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola gratis ' + name"}],
                    })}}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 25, "total_tokens": 75},
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        or_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockORHandler)
        or_srv.repo = self.repo
        threading.Thread(target=or_srv.serve_forever, daemon=True).start()
        or_url = f"http://127.0.0.1:{or_srv.server_address[1]}/api/v1"
        self.db.set_api_key("openrouter", "sk-or-test-free-key", custom_url=or_url)

        backend = webapp.ChatBackend(self.db, auto_shutdown=False)
        app_srv = webapp._DesktopHTTPServer(("127.0.0.1", 0), webapp.make_handler(backend, render_html))
        threading.Thread(target=app_srv.serve_forever, daemon=True).start()
        app_url = f"http://127.0.0.1:{app_srv.server_address[1]}"
        try:
            def post_app(path, payload):
                req = urllib.request.Request(
                    app_url + path,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-DotChat-Token": backend.token},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10) as r:
                    return json.loads(r.read().decode("utf-8"))

            # 2. Click 'Activar OpenRouter Gratis ($0) en todos' -> 1 click reconfigures prefs, roster & Paperclip room!
            switched = post_app("/api/agents/apply-all", {"provider": "openrouter", "model": "auto"})
            self.assertEqual(switched["active_mode"], "openrouter")
            health = post_app("/api/connections/test", {"provider": "openrouter", "model": "auto"})
            self.assertTrue(all(health[k] for k in ("ok", "saved", "catalog_accessible", "credential_verified")))
            self.assertEqual(or_calls, [])
            self.assertEqual(self.db.get_prefs()["default_provider"], "openrouter")
            self.assertEqual(engine.room_llm_provider(self.room), "openrouter")
            self.assertEqual(engine.room_master_model(self.room), "nvidia/nemotron-3-ultra-550b-a55b:free")
            self.assertTrue(all(m["provider"] == "openrouter" and m["model"] == "auto" for m in self.db.members.values()))
            engine.apply_pending_turn_provider(self.room)
            for prof in self.room.d["paperclip"]["agent_map"].values():
                self.assertEqual(prof["provider"], "openrouter")
                self.assertEqual(prof["adapter"]["adapterType"], "process")
                self.assertFalse(prof["adapter"]["runtimeConfig"]["heartbeat"]["wakeOnDemand"])
                self.assertTrue(prof["model"].endswith(":free") or prof["model"] == "openrouter/free")

            # Verify identical cascade + QA risk semaphore on OpenRouter :free!
            r_exec1 = router.select_route(provider="openrouter", phase="execute", has_work_spec=True, rejections=0)
            r_exec2 = router.select_route(provider="openrouter", phase="execute", has_work_spec=True, rejections=1)
            r_qa_hi = router.select_route(provider="openrouter", phase="verify", paperclip_worker=True, work_spec_risk="high")
            self.assertEqual(r_exec1["primary_model"], "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free")
            self.assertEqual(r_exec2["primary_model"], "nvidia/nemotron-3-ultra-550b-a55b:free")
            self.assertEqual(r_qa_hi["primary_model"], "nvidia/nemotron-3-ultra-550b-a55b:free")

            # 3. Execute a real Paperclip turn in OpenRouter Free mode -> survives HTTP 429 via automatic :free failover at $0.00!
            _, hclient = engine.make_clients(self.room)
            self.assertIsInstance(hclient, OpenRouterFreeClient)
            engine.submit_request(self.room, title="Saludo gratuito", criteria=["Usar hola gratis"], path="app.py")
            turn_res = engine.run_next_turn(self.room)
            self.assertTrue(turn_res["accepted"])
            self.assertGreaterEqual(len(or_calls), 2)  # Candidate 1 hit 429 -> Candidate 2 succeeded!
            task = self.room.d["paperclip"]["active_task"]
            card = self.room.d["paperclip"]["agent_map"][task["implementer"]["profile_id"]]
            self.assertEqual(card["adapter"]["adapterConfig"]["model"], or_calls[-1])
            self.assertEqual(self.room.d["paperclip"]["accounted_runs"][turn_res["delivery"]["run_id"]]["usd"], 0.0)
            before = len(or_calls)
            healthy = hclient.chat_completion("healthy", "openrouter/free", [{"role": "user", "content": "OK"}])
            self.assertEqual(healthy["state"], "completed")
            self.assertEqual(len(or_calls), before + 1)

            # 4. Click 'Activar OpenAI Auto en todos' -> 1 click switches everything cleanly back to GPT-6 Luna/Sol/Astra!
            back = post_app("/api/agents/apply-all", {"provider": "openai", "model": "auto"})
            self.assertEqual(back["active_mode"], "openai")
            self.assertEqual(engine.room_llm_provider(self.room), "openai")
            self.assertEqual(engine.room_master_model(self.room), "gpt-6.2-astra")
            engine.apply_pending_turn_provider(self.room)
            for prof in self.room.d["paperclip"]["agent_map"].values():
                self.assertEqual(prof["model"], "gpt-6-luna", (prof["profile_id"], prof["provider"], prof.get("requested_model")))
        finally:
            backend.shutdown()
            app_srv.shutdown()
            app_srv.server_close()
            or_srv.shutdown()
            or_srv.server_close()

    def test_create_new_artifact_request_allows_new_file_creation_and_live_preview(self):
        # Reproduce exact user prompt: "Crea un juego de coches" -> Valeria proposes new examples/juego-coches.html,
        # Brais initially tries need_files on the new path -> engine clarifies it's a NEW file to create -> consensus -> creates file!
        step = {"n": 0}

        def create_debate(_body):
            step["n"] += 1
            if step["n"] == 1:
                return {"state": "completed", "text": json.dumps({
                    "text": "@Brais atajo limpio: un solo `examples/juego-coches.html` con canvas y JS vanilla, WASD y reinicio con R.",
                    "proposal": {"path": "examples/juego-coches.html", "goal": "Juego de coches HTML5 con canvas y WASD"},
                })}
            if step["n"] == 2:
                # Reviewer mistakenly asks to read the brand-new file first
                return {"state": "completed", "text": json.dumps({
                    "stance": "need_file",
                    "text": "Consultando archivo examples/juego-coches.html",
                    "need_files": [{"path": "examples/juego-coches.html"}],
                })}
            return {"state": "completed", "text": json.dumps({
                "stance": "agree",
                "text": "Perfecto, creamos `examples/juego-coches.html` autocontenido sin dependencias externas.",
            })}

        self.hermes_srv.next_response = create_debate
        m = self.room.human("Crea un juego de coches")
        res = engine.handle_chat_message(self.room, text="Crea un juego de coches", author="MASTER", message_id=m)
        self.assertGreaterEqual(len(res["replies"]), 2)
        task = self.room.d["paperclip"]["active_task"]
        self.assertIsNotNone(task, "Expected automatic creation task for examples/juego-coches.html")
        self.assertEqual(task["path"], "examples/juego-coches.html")
        self.assertTrue(task["create_path"])

        # Execute creation turn -> creates examples/juego-coches.html in isolated branch & renders in preview!
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Juego de coches jugable creado en examples/juego-coches.html.",
                "path": "examples/juego-coches.html",
                "base_sha": self.base_sha,
                "content": (Path(__file__).parent / "fixtures" / "juego-coches.html").read_text(encoding="utf-8"),
            }),
        }
        d1 = engine.run_next_turn(self.room)
        self.assertTrue(d1["accepted"])
        prev = preview.preview_data(self.room, "main", path="examples/juego-coches.html", pin_sha=d1["delivery"]["sha"])
        self.assertIn("Juego de Coches", prev["html"])


if __name__ == "__main__":
    unittest.main()
