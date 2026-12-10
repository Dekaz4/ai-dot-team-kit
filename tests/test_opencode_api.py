"""Room-scoped OpenCode settings and the synthetic connection check."""
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import Mock, patch

from dotchat import opencode_api
from dotchat.opencode_executor import ExecutorError

if __package__:
    from . import test_ui_auto
else:
    import test_ui_auto


class PilotControls(unittest.TestCase):
    def setUp(self):
        self.room = Mock()
        self.room.engine.return_value = "paperclip"
        self.room.d = {"common": "test-kit", "private_message": "a room-only message"}
        settings = patch.object(opencode_api.opencode_settings, "public_settings", return_value={
            "binary_path": "", "model": "nvidia/test-model", "has_key": True,
        })
        self.settings = settings.start()
        self.addCleanup(settings.stop)

    def test_read_and_health_do_not_request_provider_credential(self):
        with patch.object(opencode_api.opencode_settings, "nvidia_key") as key, patch.object(
            opencode_api.opencode_executor, "health", return_value={"ok": True, "detail": "OpenCode 1.19.6"}
        ) as health:
            data = opencode_api.handle(self.room, {"action": "get"})
            self.assertTrue(data["settings"]["has_key"])
            self.assertEqual(opencode_api.handle(self.room, {"action": "health"})["detail"], "OpenCode 1.19.6")
        key.assert_not_called()
        health.assert_called_once_with("")
        self.room.engine.return_value = "dotkit"
        with self.assertRaisesRegex(ValueError, "Paperclip"):
            opencode_api.handle(self.room, {"action": "health"})

    def test_probe_uses_only_synthetic_context_and_discards_session(self):
        with patch.object(opencode_api.opencode_executor, "run_execute", return_value={
            "changes": [{"path": "probe.txt", "content": "B"}],
        }) as execute:
            result = opencode_api.handle(self.room, {"action": "probe", "api_key": "test-value",
                                                      "files": {"private.txt": "private text"}})
        kwargs = execute.call_args.kwargs
        self.assertTrue(result["ok"])
        self.assertNotIn("test-value", json.dumps(result))
        self.assertEqual(kwargs["files"], {"probe.txt": "A"})
        self.assertNotIn("private", kwargs["prompt"])
        self.assertIsNone(kwargs["session_id"])
        self.assertFalse(Path(kwargs["session_dir"]).exists())

    def test_probe_keeps_provider_output_out_of_the_response(self):
        body = {"action": "probe", "api_key": "test-value"}
        with patch.object(opencode_api.opencode_executor, "run_execute", return_value={"changes": []}):
            self.assertFalse(opencode_api.handle(self.room, body)["ok"])
        with patch.object(opencode_api.opencode_executor, "run_execute",
                          side_effect=ExecutorError("quota", "sensitive provider output")):
            result = opencode_api.handle(self.room, body)
        self.assertFalse(result["ok"])
        self.assertNotIn("sensitive", result["detail"])
        self.assertIn("cuota", result["detail"])

    @unittest.skipUnless(shutil.which("node"), "Requiere Node")
    def test_form_sends_only_selected_room_and_clears_the_password(self):
        test_ui_auto.WorkInterface.run_ui(self, r"""
const room = S.room = {...testRoom, engine:"paperclip", root:"test-root"};
const el = id => document.getElementById(id);
el("openCodeForm").reset = () => {};
el("ocAgents").replaceChildren = () => {};
let sent = [];
api = async (path, body) => {
  assert.equal(path, "/api/paperclip/opencode"); sent.push(body);
  return {settings:{enabled:false,binary_path:"",model:"nvidia/model",timeout_seconds:300,
          agent_models:{},consent:{approved:false,data_scope:{}},has_key:false},detail:"Correcto"};
};
toast = () => {};
await openCodeSettings();
el("ocKey").value = "private-test-value";
await openCodeAction("health");
assert.deepEqual(sent[1], {room_id:"demo",action:"health",binary_path:""});
el("ocEnabled").checked = el("ocApproved").checked = el("ocCode").checked = true;
await openCodeAction("save");
assert.equal(sent[2].room_id, room.id);
assert.deepEqual(sent[2].consent, {approved:true,data_scope:{code:true,messages:false,memory:false}});
assert.equal(el("ocKey").value, "");
await openCodeSettings();
S.room = {...room,id:"other-room"};
const count = sent.length;
await openCodeAction("save");
assert.equal(sent.length,count);
""")
