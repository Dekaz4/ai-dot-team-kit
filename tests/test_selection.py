import unittest
from copy import deepcopy

from dotkit.selection import CATALOG, select_team


def brief(**fields):
    return dict(dict(project="Inventario", objective="Evitar altas duplicadas.",
                     evidence=["src/api.py contiene la ruta de alta."],
                     constraints=["Mantener el contrato actual."], tools=["git"],
                     risk="medium", complexity="low",
                     needs=["backend"], task_needs=["backend"]), **fields)


def role(source, **changes):
    return dict(deepcopy(CATALOG[source]), **changes)


class SelectionTests(unittest.TestCase):
    def test_two_profiles_cover_four_duties(self):
        info = brief(project="Juego gráfico para móviles", prefer=["graphics"])
        before = deepcopy(info)
        result = select_team(info)
        self.assertEqual(info, before)
        self.assertEqual(set(result["profiles"]), {"backend", "review"})
        self.assertEqual(result["plan"], dict(define="review", execute=["backend"],
                                              verify="review", close="review"))
        self.assertEqual(result["cost"], 3)
        self.assertIn("graphics", result["warnings"][0])
        self.assertIn(info["objective"].rstrip("."), result["profiles"]["backend"]["reason"])
        self.assertNotIn(info["objective"], CATALOG["backend"]["reason"])

    def test_project_and_task_scopes_are_distinct(self):
        info = brief(needs=["backend", "performance", "graphics"], prefer=["graphics"])
        first = select_team(info)
        self.assertEqual(set(first["profiles"]), {"backend", "review", "performance", "graphics"})
        self.assertEqual((first["cost"], first["active_cost"]), (7, 3))
        self.assertEqual(first["plan"]["execute"], ["backend"])
        for need in ("performance", "graphics", "backend"):
            info["task_needs"] = [need]
            result = select_team(info, first["profiles"])
            self.assertEqual(result["profiles"], first["profiles"])
            self.assertEqual(result["plan"], dict(define="review", execute=[need],
                                                  verify="review", close="review"))

    def test_ux_does_not_add_graphic_assets(self):
        info = brief(needs=["ux", "frontend"], task_needs=["ux"], prefer=["graphics"])
        self.assertEqual(set(select_team(info)["profiles"]), {"ux", "frontend", "review"})
        with self.assertRaisesRegex(ValueError, "graphics"):
            select_team(dict(info, require=["graphics"]))

    def test_graphic_specialist_in_reserve_cannot_claim_unrelated_work(self):
        info = brief(needs=["graphics", "backend"], prefer=["illustrator"], exclude=["graphics"],
                     catalog={"illustrator": role("graphics", phases=["define", "execute", "verify", "close"])})
        selected = select_team(info)
        self.assertIn("illustrator", selected["profiles"])
        self.assertEqual(selected["plan"], dict(define="review", execute=["backend"],
                                                verify="review", close="review"))

    def test_product_only_if_product_work_is_scoped(self):
        info = brief(needs=["product", "backend"], task_needs=["product"])
        result = select_team(info)
        self.assertEqual(result["plan"]["execute"], ["product"])
        self.assertNotIn("product", select_team(brief())["profiles"])

    def test_reusable_and_custom_skills(self):
        info = brief(needs=["automation", "systems"], task_needs=["automation", "systems"])
        self.assertEqual(select_team(info)["plan"]["execute"], ["systems"])
        info.update(needs=["backend", "telemetry"], task_needs=["backend", "telemetry"],
                    catalog={"observability": role("backend", skills=["backend", "telemetry"], cost=4)})
        self.assertEqual(select_team(info)["plan"]["execute"], ["observability"])

    def test_tool_and_cost_constraints(self):
        info = brief(catalog={"service": role("backend", cost=3, tools=["python"])},
                     prefer=["service"])
        result = select_team(info)
        self.assertEqual(result["plan"]["execute"], ["backend"])
        self.assertIn("python", result["warnings"][0])
        with self.assertRaisesRegex(ValueError, "python"):
            select_team(dict(info, require=["service"]))
        info["tools"].append("python")
        self.assertEqual(select_team(info)["plan"]["execute"], ["service"])
        self.assertEqual(select_team(dict(info, budget=3))["plan"]["execute"], ["backend"])
        with self.assertRaisesRegex(ValueError, "mínimo viable: 3"):
            select_team(dict(info, budget=2))

    def test_fixed_team_cannot_be_expanded_or_repriced(self):
        team = select_team(brief())["profiles"]
        info = brief(needs=["mobile"], task_needs=["mobile"])
        with self.assertRaisesRegex(ValueError, "mobile"):
            select_team(info, team)
        original = deepcopy(team)
        changed = select_team(brief(catalog={"backend": role("backend", cost=67)}), team)
        changed["profiles"]["backend"]["cost"] = 90
        self.assertEqual(team, original)
        self.assertEqual(changed["cost"], 3)

    def test_implementer_cannot_self_review_even_with_both_permissions(self):
        dual = role("backend", phases=["define", "execute", "verify", "close"])
        with self.assertRaisesRegex(ValueError, "independiente"):
            select_team(brief(), {"solo": dual})
        result = select_team(brief(), {"uno": dual, "dos": dual})
        self.assertNotIn(result["plan"]["verify"], result["plan"]["execute"])

    def test_specialized_review_and_exclusions(self):
        info = brief(catalog={"audit": role("review", skills=["security", "backend"], cost=3)})
        self.assertEqual(select_team(info)["plan"]["verify"], "review")
        elevated = select_team(dict(info, risk="high"))
        self.assertEqual(elevated["plan"]["verify"], "audit")
        self.assertIn("adversos", elevated["profiles"]["audit"]["deliverable"])
        self.assertEqual(select_team(dict(info, verify_needs=["security"]))["plan"]["verify"], "audit")
        with self.assertRaisesRegex(ValueError, "security"):
            select_team(dict(info, verify_needs=["security"], exclude=["audit"]))
        with self.assertRaisesRegex(ValueError, "backend"):
            select_team(dict(info, exclude=["backend"]))

    def test_no_specialists_outside_scope_or_without_evidence(self):
        for invalid in (dict(evidence=[]), dict(task_needs=["frontend"]), dict(needs=[]),
                        dict(budget=True), dict(risk="unknown"), dict(exclude=["backend"], require=["backend"]),
                        dict(catalog={"ops": role("systems", phases=["PM"])}),
                        dict(catalog={"ops": role("systems", cost=0)}),
                        dict(catalog={"ops": role("systems", deliverable="   ")})):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                select_team(brief(**invalid))

    def test_separate_coordination_when_mandatory_by_phases(self):
        frozen = {
            "coord": role("review", phases=["define", "close"], skills=["planning"]),
            "dev": role("backend", phases=["execute"]),
            "checker": role("review", phases=["verify"]),
        }
        plan = select_team(brief(), frozen)["plan"]
        self.assertEqual(plan, dict(define="coord", execute=["dev"], verify="checker", close="coord"))


if __name__ == "__main__":
    unittest.main()
