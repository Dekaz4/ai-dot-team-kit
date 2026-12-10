"""Verify that the studio and agent editor use the same direct NVIDIA connection."""
import shutil
import unittest

from dotchat.web_assets import render_html

if __package__:
    from . import test_ui_auto
else:
    import test_ui_auto


class NvidiaStudioUI(unittest.TestCase):
    run_ui = test_ui_auto.WorkInterface.run_ui

    def test_connections_include_a_global_nvidia_button_and_default(self):
        page = render_html("test")
        self.assertIn('data-studio-provider="nvidia"', page)
        self.assertIn('<option value="nvidia">NVIDIA Nemotron', page)

    @unittest.skipUnless(shutil.which("node"), "La interfaz requiere Node")
    def test_apply_nvidia_selects_its_badge_default_and_agent_connection(self):
        self.run_ui(r"""
const providers = ["openai", "openrouter", "nvidia"];
const buttons = providers.map(provider => ({
  dataset: {studioProvider: provider},
  classList: {toggle(name, active) { this.active = active; }},
  setAttribute(name, value) { this[name] = value; }
}));
document.querySelectorAll = selector => selector === "[data-studio-provider]" ? buttons : [];
const el = id => document.getElementById(id);
S.connections = [{id:"nvidia", label:"NVIDIA Nemotron", default_model:"auto",
  models:["auto", "nvidia/test-model"], note:"API directa de NVIDIA", needs_key:true}];
S.room = {paperclip:{llm_provider:"openrouter"}};
const calls = [];
api = async (path, body) => {
  assert.ok(buttons.every(b => b.disabled));
  calls.push([path, body]);
  return {rooms:[],active_room:{paperclip:{llm_provider:"nvidia"}},roster:[],
          prefs:{default_provider:"nvidia"},preferred_provider:"nvidia",updated_agents:2};
};
renderRoom = renderSidebar = () => {};
const notices = [];
toast = text => notices.push(text);
await applyGlobalStudioMode("nvidia");
assert.deepEqual(calls, [["/api/agents/apply-all", {provider:"nvidia",model:"auto",nvidia_transport:"direct"}]]);
assert.ok(buttons.every(b => !b.disabled));
assert.deepEqual(buttons.map(b => b["aria-pressed"]), ["false","false","true"]);
assert.equal(el("activeStudioModeBadge").textContent, "Modo de la sala: NVIDIA Nemotron · API de NVIDIA");
assert.equal(el("prefDefaultProvider").value, "nvidia");
assert.match(notices[0], /NVIDIA Nemotron/);
renderConnectionsList();
assert.match(el("connectionsList").innerHTML, /type="password" id="key-nvidia"/);
assert.match(el("connectionsList").innerHTML, /id="nvidiaTransport"/);
populateAgentSelectors("backend", "nvidia");
assert.equal(el("agProvider").value,"nvidia");
assert.match(el("agModelSuggestions").innerHTML, /nvidia\/test-model/);
assert.match(el("agProviderHint").textContent, /API directa de NVIDIA/);
""")

    @unittest.skipUnless(shutil.which("node"), "La interfaz requiere Node")
    def test_gateway_selection_uses_its_own_credentials(self):
        self.run_ui(r"""
const el = id => document.getElementById(id);
S.room = {id:"room-1",paperclip:{llm_provider:"nvidia",nvidia_transport:"hermes"}};
S.prefs = {nvidia_transport:"direct"};
S.connections = [{id:"nvidia",label:"NVIDIA Nemotron",note:"NVIDIA",needs_key:true}];
updateStudioModeBadge();
assert.match(el("activeStudioModeBadge").textContent, /Hermes Agent/);
renderConnectionsList("hermes");
assert.match(el("connectionsList").innerHTML, /data-nvidia-transport="hermes"/);
assert.match(el("connectionsList").innerHTML, /value="hermes" selected/);
assert.match(el("connectionsList").innerHTML, /Configurar clave de la API de NVIDIA/);
el("nvidiaTransport").value = "hermes";
el("key-nvidia").value = "unsaved-direct-test-key";
const sent = [];
api = async (path, body) => {
  sent.push([path, body]);
  return {ok:true,detail:"ok",rooms:[],active_room:S.room,roster:[],updated_agents:1,connections:S.connections};
};
toast = renderSidebar = renderRoom = () => {};
await pingProviderCard("nvidia","auto");
await applyGlobalStudioMode("nvidia");
assert.deepEqual(sent[0],["/api/connections/test", {
  provider:"nvidia",api_key:"",custom_url:"",model:"auto",nvidia_transport:"hermes",room_id:"room-1"
}]);
assert.deepEqual(sent[1],["/api/agents/apply-all", {provider:"nvidia",model:"auto",nvidia_transport:"hermes"}]);
await saveProviderKey("nvidia");
assert.deepEqual(sent[2],["/api/connections", {provider:"nvidia",api_key:"unsaved-direct-test-key",custom_url:""}]);
""")
