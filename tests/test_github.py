"""Keep the GitHub API offline and exercise clone and push against a real local bare Git server."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from dotchat import github
from dotchat.gitops import git


URL = "https://github.com/sol/demo.git"
REPO = dict(full_name="sol/demo", description="Ejemplo", private=True, default_branch="main",
            permissions={"push": True})


class AccountTests(unittest.TestCase):
    def test_header_identity_uses_only_a_single_recognized_local_origin(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(github, "_api") as network:
            git(folder, "init", "-q")
            self.assertIsNone(github.linked_repository(folder))
            git(folder, "remote", "add", "origin", URL)
            for url, expected in ((URL, "sol/demo"), ("git@github.com:otra/sala.git", "otra/sala"),
                                  ("https://gitlab.com/sol/demo", None), ("https://user:pw@github.com/sol/demo", None)):
                git(folder, "remote", "set-url", "origin", url)
                self.assertEqual(github.linked_repository(folder), expected)
            git(folder, "remote", "set-url", "origin", URL)
            git(folder, "remote", "set-url", "--add", "origin", "https://github.com/sol/otro.git")
            self.assertIsNone(github.linked_repository(folder))
            network.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "La ventana interactiva está disponible en Windows")
    def test_interactive_cli_owns_login_and_receives_no_provider_tokens(self):
        with patch.object(github.shutil, "which", return_value="gh.exe"), \
             patch.dict(os.environ, {"GH_TOKEN": "private", "OPENAI_API_KEY": "private"}), \
             patch.object(subprocess, "Popen") as start:
            self.assertIs(github.start_login(), start.return_value)
            self.assertEqual(start.call_args.args[0], ["gh.exe", "auth", "login", "--hostname", "github.com",
                                                       "--web", "--git-protocol", "https"])
            self.assertEqual(start.call_args.kwargs["creationflags"], subprocess.CREATE_NEW_CONSOLE)
            self.assertFalse({"GH_TOKEN", "OPENAI_API_KEY", "GH_PROMPT_DISABLED"} &
                             start.call_args.kwargs["env"].keys())

    def test_account_is_verified_and_no_token_or_trace_is_inherited(self):
        with patch.object(github.shutil, "which", return_value="gh"), \
             patch.dict(os.environ, {"GH_TOKEN": "external", "OPENAI_API_KEY": "private",
                                     "GITHUB_TOKEN": "private", "GIT_TRACE": "debug"}), \
             patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, b'{"login":"sol"}')
            self.assertEqual(github.account(), dict(installed=True, connected=True, login="sol", detail=""))
            self.assertEqual(run.call_args.args[0], ["gh", "api", "--hostname", "github.com",
                                                    "--method", "GET", "user", "--jq", "{login}"])
            env = run.call_args.kwargs["env"]
            self.assertFalse({"GH_TOKEN", "OPENAI_API_KEY", "GITHUB_TOKEN", "GIT_TRACE"}.intersection(env))
            self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")
            self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
            run.return_value = subprocess.CompletedProcess([], 1, b"", b"401: private credentials")
            state = github.account()
            self.assertFalse(state["connected"])
            self.assertNotIn("private", str(state))
            self.assertIn("gh auth login", state["detail"])
            run.return_value = subprocess.CompletedProcess([], 0, b"invalid JSON")
            self.assertFalse(github.account()["connected"])
        with patch.object(github.shutil, "which", return_value=None):
            self.assertFalse(github.account()["installed"])

    def test_personal_and_org_repositories_are_paginated_and_searchable(self):
        first = [dict(REPO, full_name=f"sol/test{i}") for i in range(100)]
        with patch.object(github, "_api", side_effect=[first, [dict(REPO, archived=True)]]) as api:
            data = github.repositories("demo")
            self.assertFalse(data["has_more"])
            self.assertFalse(data["repos"][0]["can_push"])
            self.assertTrue(data["repos"][0]["private"])
            self.assertIn("affiliation=owner,collaborator,organization_member", api.call_args.args[0])
            self.assertIn("page=2", api.call_args.args[0])
        with patch.object(github, "_api", return_value=first):
            page = github.repositories(page=2)
            self.assertEqual(page["repos"][0]["repo"], "sol/test30")
            self.assertTrue(page["has_more"])
        with patch.object(github, "_api", return_value=REPO) as api:
            self.assertTrue(github.repositories(URL)["repos"][0]["can_push"])
            self.assertEqual(api.call_args.args[0], "repos/sol/demo")
            with self.assertRaisesRegex(ValueError, "cambió"):
                github.metadata("sol/otro")

    def test_rejects_untrusted_paths_and_credentials_before_network(self):
        with patch.object(github, "_api") as api:
            for repo in ("../file", "sol/..", "sol/.git", "sol/x?token=abc", "https://token@github.com/a/b",
                         "https://github.com.evil/sol/demo", "file://sol/demo", "sol/name:stream", "-o/repo"):
                with self.subTest(repo=repo), self.assertRaises(ValueError):
                    github.metadata(repo)
            api.assert_not_called()


class GitHubGitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.local, self.server = self.root / "local", self.root / "remote.git"
        git(self.root, "init", "-q", "--initial-branch=main", self.local)
        git(self.root, "init", "-q", "--bare", "--initial-branch=main", self.server)
        git(self.local, "remote", "add", "origin", "git@github.com:sol/demo.git")
        self.base = self.commit("module.py", "value = 1\n")
        # Native Git pack commands over a pipe, without a shell, daemon or network.
        pipe = "ext::git %s " + self.server.as_posix().replace("%", "%%").replace(" ", "% ")
        self.offline_url = pipe
        git(self.local, "-c", "protocol.ext.allow=always", "push", pipe, "HEAD:refs/heads/main",
            "HEAD:refs/heads/team-state")
        self.sha = self.commit("module.py", "value = 2\n")
        self.params = dict(repo="sol/demo", sha=self.sha, branch="dotchat/mejora", source_branch="main", login="sol")
        self.meta = REPO.copy()
        self.calls = []
        self.race = False

        def api(endpoint, fields):
            if endpoint == "user":
                return {"login": "sol"}
            self.assertEqual(endpoint, "repos/sol/demo")
            return self.meta

        run, env = github._run, github._env

        def offline(args, cwd, **kwargs):
            self.assertEqual(args[0], "git")
            self.assertNotEqual(Path(cwd), self.local)
            self.assertIn("credential.https://github.com.helper=!gh auth git-credential", args)
            self.assertIn("core.hooksPath=" + os.devnull, args)
            if "init" not in args:
                self.assertIn(URL, args)
            self.calls.append(args)
            if self.race and "push" in args:
                git(self.server, "update-ref", "refs/heads/dotchat/mejora", self.base)
            with patch.object(github, "_env", return_value=dict(env(), GIT_ALLOW_PROTOCOL="ext")):
                result = run([pipe if a == URL else a for a in args], cwd, **kwargs)
            if "clone" in args:
                git(args[-1], "remote", "set-url", "origin", URL)
            return result

        for name, fake in [("_api", api), ("_run", offline)]:
            stub = patch.object(github, name, side_effect=fake)
            stub.start()
            self.addCleanup(stub.stop)

    def commit(self, name, text):
        file = self.local / name
        file.parent.mkdir(exist_ok=True, parents=True)
        if text is None:
            file.unlink()
        else:
            file.write_bytes(text.encode("utf-8"))
        git(self.local, "add", "--", name)
        git(self.local, "commit", "-qm", "Cambio local")
        return git(self.local, "rev-parse", "HEAD")

    def test_clone_only_default_branch_and_reuse_without_overwriting(self):
        dest = self.root / "github"
        with self.assertRaisesRegex(ValueError, "cuenta"):
            github.clone("sol/demo", dest, login="other")
        self.assertFalse(dest.exists())
        checkout = github.clone("sol/demo", dest, login="sol")
        self.assertEqual(checkout, dest / "sol" / "demo")
        self.assertEqual(git(checkout, "rev-parse", "HEAD"), self.base)
        self.assertNotIn("team-state", git(checkout, "show-ref"))
        (checkout / "draft.txt").write_text("sin guardar")
        self.assertEqual(github.clone(URL, dest, login="sol"), checkout)
        self.assertEqual((checkout / "draft.txt").read_text(), "sin guardar")
        self.assertEqual(len(self.calls), 1)
        git(checkout, "remote", "set-url", "origin", "https://github.com/other/demo")
        with self.assertRaisesRegex(ValueError, "otra copia"):
            github.clone("sol/demo", dest, login="sol")

    def test_existing_ssh_clone_publishes_only_the_pinned_head(self):
        info = github.project(self.local)
        self.assertEqual((info["repo"], info["sha"], info["dirty"]), ("sol/demo", self.sha, False))
        self.assertEqual(info["suggested_branch"], "dotchat/" + self.sha[:10])
        # The existing clone's transport settings must never participate in a publication.
        git(self.local, "config", "remote.origin.mirror", "true")
        git(self.local, "branch", "team-state", self.sha)
        result = github.publish(self.local, **self.params)
        self.assertEqual(result["sha"], self.sha)
        self.assertEqual(result["url"], "https://github.com/sol/demo/tree/dotchat/mejora")
        self.assertEqual(git(self.server, "rev-parse", "dotchat/mejora"), self.sha)
        self.assertEqual(git(self.server, "rev-parse", "main"), self.base)
        self.assertEqual(git(self.server, "rev-parse", "team-state"), self.base)
        with self.assertRaisesRegex(ValueError, "ya existe"):
            github.publish(self.local, **self.params)

    def test_concurrent_creation_cannot_even_be_fast_forwarded(self):
        self.race = True
        with self.assertRaisesRegex(ValueError, "confirmar"):
            github.publish(self.local, **self.params)
        self.assertEqual(git(self.server, "rev-parse", "dotchat/mejora"), self.base)

    def test_delivery_publishes_pinned_commit_and_can_build_on_a_published_delivery(self):
        later = self.commit("module.py", "value = 3\n")
        args = dict(repo="sol/demo", source_branch="main", login="sol", authorized=lambda: None)
        branch = github.delivery_branch(self.sha)
        with self.assertRaisesRegex(ValueError, "base revisada"):
            github.publish_delivery(self.local, sha=later, base=self.sha, **args)
        (self.local / "draft.txt").write_text("Trabajo sin confirmar", encoding="utf-8")
        result = github.publish_delivery(self.local, sha=self.sha, base=self.base, **args)
        self.assertEqual(result["branch"], branch)
        self.assertEqual(git(self.server, "rev-parse", branch), self.sha)
        self.assertEqual(github.publish_delivery(self.local, sha=self.sha, base=self.base, **args), result)
        self.assertEqual(sum("push" in call for call in self.calls), 1)
        following = github.publish_delivery(self.local, sha=later, base=self.sha, **args)
        self.assertEqual(git(self.server, "rev-parse", following["branch"]), later)
        self.assertEqual(git(self.server, "rev-parse", "main"), self.base)
        self.assertEqual(git(self.server, "rev-parse", "team-state"), self.base)

    def test_delivery_rechecks_permission_immediately_before_push(self):
        def authorize():
            if any("ls-remote" in call for call in self.calls):
                raise ValueError("Permiso revocado")

        with self.assertRaisesRegex(ValueError, "revocado"):
            github.publish_delivery(self.local, repo="sol/demo", sha=self.sha, base=self.base,
                                    source_branch="main", login="sol", authorized=authorize)
        self.assertFalse(any("push" in call for call in self.calls))

    def test_native_merge_pins_reviewed_head_base_and_rules(self):
        branch = github.delivery_branch(self.sha)
        endpoint = "repos/sol/demo/pulls/11"
        pr = {"head": {"sha": self.sha, "ref": branch, "repo": "sol/demo"},
              "base": {"ref": "main", "repo": "sol/demo"}, "state": "open", "merged": False,
              "draft": False, "mergeable_state": "blocked"}
        head = self.base
        real = github._api

        def api(path, fields):
            if "pulls?" in path:
                return [11]
            if path == endpoint:
                return pr
            if path.endswith("/git/ref/heads/main"):
                return {"sha": head}
            if "/compare/" in path:
                return {"status": "ahead" if head == "f" * 40 else "behind",
                        "ancestor": self.sha if head == "f" * 40 else self.base}
            return real(path, fields)

        args = dict(repo="sol/demo", sha=self.sha, base=self.base, source_branch="main", login="sol", authorized=lambda: None)
        with patch.object(github, "_api", side_effect=api), patch.object(github, "_write_api", return_value={"merged": True, "sha": "f" * 40}) as mutate:
            self.assertFalse(github.merge_reviewed_delivery(self.local, **args)["merged"])
            pr["mergeable_state"] = "clean"
            head = self.sha
            self.assertIn("avanzó", github.merge_reviewed_delivery(self.local, **args)["detail"])
            head = self.base
            pr["head"]["sha"] = self.base
            with self.assertRaisesRegex(ValueError, "no coincide"):
                github.merge_reviewed_delivery(self.local, **args)
            mutate.assert_not_called()
            pr["head"]["sha"] = self.sha
            pending = github.merge_reviewed_delivery(self.local, **args)
            self.assertFalse(pending["merged"])
            self.assertTrue(pending["reported_merged"])
            # Retrying after a lost response only re-reads the merged PR and destination.
            pr.update(merged=True, merge_commit_sha="f" * 40)
            head = "f" * 40
            merged_res = github.merge_reviewed_delivery(self.local, **args)
            self.assertTrue(merged_res["merged"])
            self.assertEqual(merged_res["target_sha"], head)
            self.assertEqual(merged_res["merge_commit_sha"], "f" * 40)
            mutate.assert_called_once_with("PUT", endpoint + "/merge", {"sha": self.sha, "merge_method": "merge"})

    def test_delivery_offline_does_not_confirm_remote_and_preserves_local_sha(self):
        offline = self.server.with_name("offline.git")
        self.server.rename(offline)
        try:
            with self.assertRaises(ValueError):
                github.publish_delivery(self.local, repo="sol/demo", sha=self.sha, base=self.base,
                                        source_branch="main", login="sol", authorized=lambda: None)
            self.assertEqual(git(self.local, "rev-parse", "HEAD"), self.sha)
        finally:
            offline.rename(self.server)
        self.assertEqual(git(self.server, "rev-parse", "main"), self.base)

    def test_revalidate_identity_origin_worktree_and_permissions(self):
        for changes in (dict(login="other"), dict(sha=self.base), dict(source_branch="dev"),
                        dict(repo="owner/other"), dict(branch="team-state"), dict(branch="main"),
                        dict(branch="dotchat/../main"), dict(branch="eve:main")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                github.publish(self.local, **{**self.params, **changes})
        self.meta["permissions"] = {"push": False}
        with self.assertRaisesRegex(ValueError, "escritura"):
            github.publish(self.local, **self.params)
        (self.local / "draft").write_text("draft")
        with self.assertRaisesRegex(ValueError, "locales"):
            github.publish(self.local, **self.params)
        git(self.local, "remote", "set-url", "--push", "origin", "https://github.com/other/demo")
        with self.assertRaisesRegex(ValueError, "distinto"):
            github.project(self.local)
        git(self.local, "remote", "remove", "origin")
        self.assertIsNone(github.project(self.local))
        self.assertFalse(self.calls)

    def test_checks_intermediate_commits_even_after_private_data_is_removed(self):
        self.commit(".team/state.json", '{"message":"privado"}')
        self.params["sha"] = self.commit(".team/state.json", None)
        # A local graph override must not hide the intermediate commit from inspection.
        (self.local / ".git" / "info" / "grafts").write_text(self.params["sha"] + " " + self.base + "\n")
        with self.assertRaisesRegex(ValueError, "privados"):
            github.publish(self.local, **self.params)
        self.assertFalse(any("push" in call for call in self.calls))

    def test_blocks_embedded_token_in_a_changed_source(self):
        self.params["sha"] = self.commit("module.py", "value = 'ghp_" + "a" * 40 + "'\n")
        with self.assertRaisesRegex(ValueError, "credencial"):
            github.publish(self.local, **self.params)
        self.assertFalse(any("push" in call for call in self.calls))

    def test_checks_commit_messages_as_well_as_files(self):
        git(self.local, "commit", "--allow-empty", "-qm", "ghp_" + "a" * 40)
        self.params["sha"] = git(self.local, "rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "credencial"):
            github.publish(self.local, **self.params)
        self.assertFalse(any("push" in call for call in self.calls))

    def test_sync_merged_branch_advances_local_main_only_when_trees_match(self):
        # Publish sha, create a GitHub-like merge commit on remote main with identical tree, and sync local main
        args = dict(repo="sol/demo", source_branch="main", login="sol", authorized=lambda: None)
        github.publish_delivery(self.local, sha=self.sha, base=self.base, **args)
        tree_sha = git(self.server, "rev-parse", f"{self.sha}^{{tree}}")
        merge_sha = git(self.server, "-c", "user.name=GitHub", "-c", "user.email=noreply@github.com",
                        "commit-tree", tree_sha, "-p", self.base, "-p", self.sha, "-m", "Merge PR #1")
        git(self.server, "update-ref", "refs/heads/main", merge_sha)

        synced = github.sync_merged_branch(self.local, repo="sol/demo", login="sol", branch="main",
                                           expected_sha=self.sha, merge_commit_sha=merge_sha)
        self.assertTrue(synced["synced"], synced)
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), merge_sha)

        # If remote merge commit has an unexpected tree (unreviewed extra content), refuse to fast-forward
        rogue_work = self.root / "rogue"
        git(self.root, "-c", "protocol.ext.allow=always", "clone", "-q", self.offline_url, str(rogue_work))
        (rogue_work / "rogue.txt").write_text("extra", encoding="utf-8")
        git(rogue_work, "add", "rogue.txt")
        git(rogue_work, "-c", "user.name=R", "-c", "user.email=r@x", "commit", "-qm", "Extra")
        rogue_sha = git(rogue_work, "rev-parse", "HEAD")
        git(rogue_work, "-c", "protocol.ext.allow=always", "push", "-q", self.offline_url, f"{rogue_sha}:refs/heads/main")
        bad = github.sync_merged_branch(self.local, repo="sol/demo", login="sol", branch="main",
                                        expected_sha=self.sha, merge_commit_sha=rogue_sha)
        self.assertFalse(bad["synced"])
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), merge_sha)
