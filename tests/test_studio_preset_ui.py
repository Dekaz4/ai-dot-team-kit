"""Verify that the global Studio permission is independent of per-room settings."""
import shutil
import unittest

from dotchat.web_assets import render_html

if __package__:
    from . import test_ui_auto
else:
    import test_ui_auto


class StudioPresetInterface(unittest.TestCase):
    def test_preset_is_placed_in_connections_and_explains_the_data_scope(self):
        html = render_html("local-test")
        self.assertEqual(html.count('id="prefStudioNvidiaDefault"'), 1)
        connections = html.split('id="modalConnections"', 1)[1].split('id="btnSavePrefs"', 1)[0]
        self.assertIn('id="prefStudioNvidiaDefault"', connections)
        self.assertIn('aria-describedby="studioNvidiaDefaultHelp"', connections)
        self.assertIn("el objetivo, el código, el historial y la memoria", connections)
        self.assertIn("proyectos existentes y los repositorios vinculados", connections)

    def run_ui(self, checks):
        if not shutil.which("node"):
            self.skipTest("Requiere Node")
        test_ui_auto.WorkInterface.run_ui(self, r"""
const el = id => document.getElementById(id);
const checkbox = el("prefStudioNvidiaDefault"), saved = [], errors = [];
S.room = {...testRoom,engine:"paperclip",paperclip:{}};
S.preferred_provider = "nvidia";
let prefs = {default_provider:"nvidia", nvidia_transport:"hermes", delegated:true, auto_work:true,
  max_hops:3, auto_handoff:false, autonomous_cycles:3};
let refreshes = 0;
loadBootstrap = async () => ++refreshes;
toast = (message, error) => {if (error) errors.push(message);};
api = async (path, body) => {
  if (path === "/api/connections") return {connections:[],prefs:{...prefs}};
  assert.equal(path, "/api/prefs");
  saved.push(body);
  prefs = {...prefs,...body};
  return {prefs};
};
""" + checks)

    def test_enabling_and_disabling_only_send_the_global_choice(self):
        self.run_ui(r"""
await openConnectionsModal();
assert.equal(checkbox.checked, false);
assert.equal(checkbox.disabled, false);
checkbox.checked = true;
await Promise.all([saveConnectionPreferences(),saveConnectionPreferences()]);
assert.deepEqual(saved,[{studio_nvidia_default:true}]);
assert.equal(S.prefs.studio_nvidia_default, true);
assert.equal(S.preferred_provider,"nvidia");
assert.equal(prefs.auto_handoff, false);
await openConnectionsModal();
assert.equal(checkbox.checked,true);
checkbox.checked = false;
await saveConnectionPreferences();
assert.deepEqual(saved,[{studio_nvidia_default:true},{studio_nvidia_default:false}]);
assert.equal(refreshes,0);
assert.deepEqual(errors,[]);
""")

    def test_other_preferences_do_not_rewrite_the_permission_or_provider(self):
        self.run_ui(r"""
prefs.studio_nvidia_default = true;
await openConnectionsModal();
S.prefs = {...S.prefs,studio_nvidia_default:false,default_provider:"openai"};
await saveConnectionPreferences();
assert.deepEqual(saved,[]);
await openConnectionsModal();
el("prefDelegated").checked = false;
await saveConnectionPreferences();
assert.deepEqual(saved,[{delegated:false,room_id:"demo"}]);
assert.equal(refreshes,1);
await openConnectionsModal();
el("prefMaxHops").value = "5";
el("prefDefaultProvider").value = "openai";
checkbox.checked = false;
await saveConnectionPreferences();
assert.deepEqual(saved[1], {default_provider:"openai",max_hops:5,auto_handoff:true,studio_nvidia_default:false});
assert.deepEqual(errors,[]);
""")

    def test_applying_a_provider_does_not_save_or_forget_the_unsaved_preset(self):
        self.run_ui(r"""
await openConnectionsModal();
checkbox.checked = true;
const original = api;
renderSidebar = renderRoom = () => {};
api = async (path, body) => {
  if (path !== "/api/agents/apply-all") return original(path, body);
  assert.deepEqual(body,{provider:"openai",model:"auto"});
  prefs = {...prefs,default_provider:"openai"};
  return {prefs,rooms:[],active_room:S.room,roster:[],updated_agents:1};
};
await applyGlobalStudioMode("openai");
assert.equal(checkbox.checked,true);
assert.deepEqual(saved,[]);
el("prefDefaultProvider").value = "nvidia";
await saveConnectionPreferences();
assert.deepEqual(saved,[{default_provider:"nvidia",studio_nvidia_default:true}]);
assert.deepEqual(errors,[]);
""")

    def test_read_failure_and_stale_dialog_cannot_write_an_implicit_choice(self):
        self.run_ui(r"""
const original = api;
api = async () => { throw new Error("Sin conexión"); };
await openConnectionsModal();
assert.equal(checkbox.disabled,true);
assert.equal(el("btnSavePrefs").disabled,true);
api = original;
await saveConnectionPreferences();
assert.deepEqual(saved,[]);
let late;
api = async () => new Promise(resolve => { late = resolve; });
const first = openConnectionsModal();
api = original;
prefs.studio_nvidia_default = true;
await openConnectionsModal();
late({prefs:{studio_nvidia_default:false},connections:[]});
await first;
assert.equal(checkbox.checked,true);
assert.deepEqual(errors,["Sin conexión"]);
""")
