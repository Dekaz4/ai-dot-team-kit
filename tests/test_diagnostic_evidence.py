import json
from pathlib import Path
import tempfile
import unittest

from dotchat import chat_dialogue
from dotchat.gitops import git


class CompactEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        git(self.repo, "init", "-b", "main")
        (self.repo / "dotkit").mkdir()
        (self.repo / "dot.py").write_text(
            "from dotkit.cli import main\n\nif __name__ == '__main__':\n    raise SystemExit(main())\n",
            encoding="utf-8")
        self.cli = self.repo / "dotkit" / "cli.py"
        self.cli.write_text("raise AssertionError('Do not import repository code')\n\n"
                            "def main():\n    return 'old'\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "original")
        self.original = git(self.repo, "rev-parse", "HEAD")

    def resolve(self, sha, allowed=("dot.py", "dotkit/cli.py")):
        snippets, _ = chat_dialogue.load_evidence_snippets(self.repo, sha, [{"path": "dot.py"}])
        return chat_dialogue.diagnostic_evidence(self.repo, sha, snippets, allowed)

    def test_follow_main_at_selected_sha_even_after_branch_and_working_tree_change(self):
        self.cli.write_text("\n\n\ndef main():\n    return 'new'\n", encoding="utf-8")
        git(self.repo, "commit", "-qam", "new implementation")
        newer = git(self.repo, "rev-parse", "HEAD")
        self.cli.write_text("def main():\n    return 'dirty'\n", encoding="utf-8")
        old = self.resolve(self.original)
        self.assertEqual((old["path"], old["via"], old["symbol"], old["line"], old["end_line"]),
                         ("dotkit/cli.py", "dot.py", "main", 3, 4))
        self.assertEqual(old["content"], "3: def main():\n4:     return 'old'")
        current = self.resolve(newer)
        self.assertEqual(current["content"], "4: def main():\n5:     return 'new'")
        prompt = chat_dialogue.compact_diagnostic("Brais", "Busca mejoras", self.original, [old])
        context = json.loads(prompt[1]["content"])
        self.assertEqual(context["evidence"], old)
        self.assertEqual(context["revision"], self.original)
        self.assertIn("ruta:línea", prompt[0]["content"])
        self.assertIn("resultado esperado", prompt[0]["content"])

    def test_compact_proposal_preserves_the_line_and_original_test_through_reviewer_consensus(self):
        diagnostic = self.resolve(self.original)
        path = diagnostic["path"]
        criterion = "Prueba: con --help debe terminar con código 0."
        text = f"En `{path}:3` mostraría la ayuda sin cargar la configuración. {criterion}"
        ordinary = chat_dialogue.parse_dialogue_response(text, [path])
        self.assertIsNone(ordinary["proposal"])
        self.assertEqual(ordinary["stance"], "")
        proposer = chat_dialogue.parse_dialogue_response(text, [path], diagnostic=diagnostic)
        self.assertEqual(proposer["proposal"]["line"], 3)
        reviewer = {"reviewer": True, "agent": "Brais", "text": "De acuerdo con esa prueba.", "stance": "agree"}
        consensus = chat_dialogue.extract_consensus([dict(proposer, agent="Vega"), reviewer], [path], [path])
        self.assertTrue(consensus["agreed"])
        self.assertEqual(consensus["criteria"], [criterion])
        for ambiguous in (text.replace(":3", ":99"), text.replace(path, "dot.py"), text.split("Prueba:")[0],
                          text.replace("mostraría la ayuda", "no cambiaría nada"), text.replace(path + ":3", path + ":3 o dot.py:2")):
            with self.subTest(text=ambiguous):
                reply = chat_dialogue.parse_dialogue_response(ambiguous, [path], diagnostic=diagnostic)
                self.assertIsNone(reply["proposal"])
                self.assertFalse(chat_dialogue.extract_consensus([reply, reviewer], [path], [path])["agreed"])

    def test_untracked_module_external_callable_and_ambiguous_path_never_supply_implementation(self):
        # A local worktree file excluded by the committed inventory is ineligible.
        self.assertEqual(self.resolve(self.original, ("dot.py",))["path"], "dot.py")
        path = self.repo / "src" / "dotkit" / "cli.py"
        path.parent.mkdir(parents=True)
        path.write_text("def main():\n    return 'ambiguous'\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "another import root")
        sha = git(self.repo, "rev-parse", "HEAD")
        self.assertNotIn("via", self.resolve(sha, ("dot.py", "dotkit/cli.py", "src/dotkit/cli.py")))
        (self.repo / "dot.py").write_text("from external.cli import main\nmain()\n", encoding="utf-8")
        git(self.repo, "commit", "-qam", "external library")
        sha = git(self.repo, "rev-parse", "HEAD")
        snippets, _ = chat_dialogue.load_evidence_snippets(self.repo, sha, [{"path": "dot.py"}, {"path": "dotkit/cli.py"}])
        selected = chat_dialogue.diagnostic_evidence(self.repo, sha, snippets, ["dot.py", "dotkit/cli.py"])
        self.assertEqual(selected["path"], "dotkit/cli.py")
        self.assertNotIn("via", selected)

    def test_alias_and_bounds_keep_actual_displayed_line_range(self):
        (self.repo / "dot.py").write_text("import dotkit.cli as app\napp.main()\n", encoding="utf-8")
        long_function = "def main():\n" + "".join(f"    print('{str(n) * 180}')\n" for n in range(50))
        self.cli.write_text(long_function, encoding="utf-8")
        git(self.repo, "commit", "-qam", "long implementation")
        result = self.resolve(git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(result["path"], "dotkit/cli.py")
        self.assertLessEqual(len(result["content"]), 1000)
        last_line = int(result["content"].splitlines()[-1].split(":")[0])
        self.assertEqual(result["end_line"], last_line)
        self.assertLess(last_line, len(long_function.splitlines()))
