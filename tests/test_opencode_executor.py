import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from dotchat import opencode_executor as oc


_FIXTURE = r'''
import json, os, pathlib, subprocess, sys, time
if "--version" in sys.argv:
    print("1.19.6")
    sys.exit(0)
args = sys.argv[1:]
req = json.load(sys.stdin)
home = pathlib.Path(os.environ["HOME"])
case = req["encargo"]
sid = "ses_dotchat_test"
def emit(kind, **fields):
    print(json.dumps(dict(type=kind, sessionID=sid, **fields)), flush=True)

assert "--pure" in args and "--auto" not in args and "--attach" not in args
assert args[args.index("--title")+1] == "Dot Chat"
assert args[args.index("-m")+1] == "dotchat-nvidia/nvidia/sample"
assert not (pathlib.Path.cwd() / "note.txt").exists()
assert "DOTCHAT_USER_PRIVATE" not in os.environ
assert "GH_TOKEN" not in os.environ and "OPENAI_API_KEY" not in os.environ
config = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])
assert config["permission"] == {"*":"deny"} and config["mcp"] == {}
assert config["provider"]["dotchat-nvidia"]["options"]["apiKey"] == "{env:NVIDIA_API_KEY}"
assert config["enabled_providers"] == ["dotchat-nvidia"]
assert (os.environ["OPENCODE_DISABLE_PROJECT_CONFIG"], os.environ["OPENCODE_PURE"]) == ("1","1")
assert req["archivos_autorizados"] == {"note.txt":"before"}
if case == "resume":
    assert args[args.index("--session")+1] == sid
if case == "gone" and "--session" in args:
    print("Session not found", file=sys.stderr)
    sys.exit(1)
if case == "incomplete":
    emit("text", part={"text":"{}"})
    sys.exit(0)
if case == "oversized":
    sys.stderr.write("more" * 550000)
    sys.exit(1)
if case in ("hang", "deadline"):
    child_script = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text('1'); time.sleep(2); pathlib.Path(sys.argv[2]).write_text('orphan')"
    subprocess.Popen([sys.executable, "-c", child_script, str(home/"started"), str(home/"survived")])
    time.sleep(60)
if case == "tool":
    emit("tool_use", part={"type":"tool", "tool":"bash"})
    sys.exit(0)
if case in ("429", "expand429"):
    retry = home/"retried"
    change = {"path":"note.txt","content":"after"}
    if case == "expand429":
        assert "search/replace" in req["instruccion"] and "note.txt" in req["instruccion"]
        change = {"path":"note.txt","edits":[{"search":"fore","replace":"yond"}]}
    if not retry.exists():
        retry.write_text("1")
        emit("text", part={"text":json.dumps({"changes":[change]})})
        emit("error", error={"data":{"statusCode":429,"responseHeaders":{"retry-after":"0"}}})
        sys.exit(1)
    assert args[args.index("--session")+1] == sid
    assert req["propuesta_pendiente"]["changes"] == [change]
if case == "malformed":
    print("{")
    sys.exit(1)
if case == "secret":
    out = os.environ["NVIDIA_API_KEY"]
else:
    out = "after"
filename = ".env" if case == "outside" else "note.txt"
change = {"path":filename,"content":out}
if case == "small":
    change = {"path":filename, "edits":[{"search":"before","replace":"after"}]}
if case == "expand429":
    change = req["propuesta_pendiente"]["changes"][0]
emit("text", part={"text":json.dumps({"changes":[change]})})
emit("step_finish", part={"reason":"stop","tokens":{"input":10,"output":3}})
'''


class OpenCodeExecutorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fixture = self.root / "fake_cli.py"
        fixture.write_text(_FIXTURE, encoding="utf-8")
        self.enterContext(patch.object(oc, "_binary_command", return_value=[sys.executable, "-I", "-B", str(fixture)]))
        self.enterContext(patch.object(oc, "_check_managed_config"))
        self.enterContext(patch.dict(os.environ, {"DOTCHAT_USER_PRIVATE":"hidden", "GH_TOKEN":"hidden"}))

    def execute(self, scenario, **kwargs):
        return oc.run_execute(run_id="r", binary_path="", model="nvidia/sample", api_key="test-nvidia-dummy-secret",
                              timeout_seconds=kwargs.pop("timeout_seconds", 8), session_dir=self.root / "private",
                              prompt=scenario, files={"note.txt":"before"},
                              cancel_event=kwargs.pop("cancel_event", threading.Event()), **kwargs)

    def test_patch_and_explicit_session_resume(self):
        first = self.execute("first")
        self.assertEqual(first["changes"], [{"path":"note.txt", "content":"after"}])
        self.assertEqual(first["usage"], {"input_tokens":10,"output_tokens":3})
        second = self.execute("resume", session_id=first["session_id"])
        self.assertEqual(second["session_id"], first["session_id"])
        self.assertEqual(json.loads(second["text"])["changes"], second["changes"])
        self.assertTrue(oc.health()["ok"])

    def test_missing_session_rebuilds_from_exact_inputs(self):
        self.assertEqual(self.execute("gone", session_id="ses_old")["session_id"], "ses_dotchat_test")

    def test_compact_edits_are_applied_to_the_authorized_blob(self):
        self.assertEqual(self.execute("small")["changes"], [{"path":"note.txt","content":"after"}])

    def test_rate_limit_after_proposal_keeps_session_and_only_one_change(self):
        with patch.object(oc, "_BACKOFF", (0,)):
            self.assertEqual(self.execute("429")["changes"], [{"path":"note.txt","content":"after"}])

    def test_expansion_requires_local_literal_edits_including_on_retry(self):
        with patch.object(oc, "_BACKOFF", (0,)):
            self.assertEqual(self.execute("expand429", edit_only_path="note.txt")["changes"],
                             [{"path": "note.txt", "content": "beyond"}])
        files = {"a.txt": "one two three four five", "b.txt": "other text"}
        valid = [{"search": w, "replace": w.upper()} for w in ("one", "two", "three", "four")]
        def candidate(change):
            return oc._patch(json.dumps({"changes": [change]}), files, edit_only_path="a.txt")
        self.assertEqual(candidate({"path": "a.txt", "edits": valid})["changes"][0]["content"],
                         "ONE TWO THREE FOUR five")
        for change in ({"path": "b.txt", "edits": valid}, {"path": "a.txt", "content": "x"},
                       {"path": "a.txt", "edits": []}, {"path": "a.txt", "edits": valid + valid[:1]},
                       {"path": "a.txt", "edits": [{"search": files["a.txt"], "replace": "x"}]},
                       {"path": "a.txt", "edits": [{"search": "not found", "replace": "x"}]},
                       {"path": "a.txt", "edits": [{"search": "o", "replace": "x"}]}):
            with self.subTest(change=change), self.assertRaises(oc.ExecutorError):
                candidate(change)

    def test_incomplete_invalid_or_unapproved_outputs_never_become_a_patch(self):
        for scenario, kind in [("incomplete","incomplete"), ("tool","permission"), ("outside","format"),
                               ("malformed","format"), ("oversized","output"), ("secret","privacy")]:
            with self.subTest(scenario=scenario), self.assertRaises(oc.ExecutorError) as raised:
                self.execute(scenario)
            self.assertEqual(raised.exception.kind, kind)

    def test_cancel_destroys_tree_and_removes_turn_workspace(self):
        cancelled = threading.Event()
        errors = []
        def worker():
            try:
                self.execute("hang", cancel_event=cancelled)
            except oc.ExecutorError as exc:
                errors.append(exc.kind)
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        home = self.root / "private"
        deadline = time.monotonic() + 6
        while not (home / "started").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        try:
            self.assertTrue((home / "started").is_file())
        finally:
            cancelled.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, ["cancelled"])
        time.sleep(2.1)
        self.assertFalse((home / "survived").exists())
        self.assertFalse((home / "workspace").exists())

    def test_short_deadline_is_enforced(self):
        with self.assertRaises(oc.ExecutorError) as error:
            self.execute("deadline", timeout_seconds=0.5)
        self.assertEqual(error.exception.kind, "timeout")

    def test_validation_process_preserves_exit_code_and_bounded_output(self):
        opts = dict(cwd=self.root, env=oc._private_env(self.root / "private"), cancel_event=threading.Event())
        job = [sys.executable, "-c", "import sys; print('x'*13000); print('end'); sys.exit(7)"]
        result = oc.run_test_command(job, **opts, timeout=5)
        self.assertEqual(result.returncode, 7)
        self.assertTrue(result.stdout.rstrip().endswith(b"end"))
        self.assertLessEqual(len(result.stdout), 8192)
        with self.assertRaises(subprocess.TimeoutExpired):
            oc.run_test_command([sys.executable, "-c", "import time; time.sleep(20)"], **opts, timeout=0.3)
