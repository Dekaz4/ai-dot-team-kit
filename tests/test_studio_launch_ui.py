"""Exercise the shipped workspace in Node with synthetic room and API responses."""
import shutil
import unittest

if __package__:
    from . import test_ui_auto
else:
    import test_ui_auto


@unittest.skipUnless(shutil.which("node"), "Requiere Node")
class StudioLaunchInterface(unittest.TestCase):
    def run_ui(self, checks):
        test_ui_auto.WorkInterface.run_ui(self, r"""
const el = id => document.getElementById(id);
if (!globalThis.crypto) globalThis.crypto = require("node:crypto").webcrypto;
const calls = [], notices = [];
toast = (message, error) => notices.push({message, error});
const consent = {state:"needs_consent", requested:true, action:"authorize", detail:"Autoriza <código> y objetivo."};
const room = S.room = {...testRoom, root:"/demo/project", engine:"paperclip", paperclip:{},
  work:null, kit_status:{}, usage:{count:0}, limits:{calls:10,output:1000,total:10000},
  studio_project:{status:"scaffold", title:"Mi proyecto", objective:"Aplicación para ganar dinero"},
  studio_launch:consent};
const settings = {enabled:true, use_hermes:true, model:"nvidia/test", binary_path:"", timeout_seconds:600,
  has_key:true, agent_models:{existing:"nvidia/custom"}, consent:{approved:false,data_scope:{}}};
el("openCodeForm").reset = () => {};
el("ocAgents").replaceChildren = () => {};
const button = action => ({dataset:{room:room.id,action}});
const card = el("studioObjective");
""" + checks)

    def test_only_explicit_permission_starts_once_and_does_not_send_an_extra_chat(self):
        self.run_ui(r"""
settings.consent.data_scope = {code:true, messages:true, memory:true}; // Old, revoked selection.
api = async (path, body) => {
  assert.equal(path, "/api/paperclip/opencode");
  calls.push(body);
  return {settings,studio_launch:{state:"queued",requested:true,detail:"Comprobando los servicios"}};
};
renderRoom();
assert.equal(calls.length, 0);
assert.match(card.innerHTML, /Autorización pendiente · NVIDIA Build/);
assert.match(card.innerHTML, /Autoriza &lt;código&gt;/);
assert.match(card.innerHTML, /Revisar permiso/);
assert.match(card.innerHTML, /Herramientas/);
await runStudioLaunch(button("authorize"));
assert.deepEqual(calls, [{room_id:"demo",action:"get"}]);
assert.equal(el("ocRoom").textContent, room.name);
assert.equal(el("ocRepo").textContent, room.root);
assert.match(el("ocGrant").textContent, /NVIDIA Build.*código.*objetivo/);
assert.equal(el("ocCodeOption").hidden,true);
assert.equal(el("ocSave").textContent,"Autorizar e iniciar");
for (const key of ["ocApproved","ocCode","ocMessages","ocMemory"]) assert.equal(el(key).checked,false);
await openCodeAction("save");
assert.equal(calls.length,1);
el("ocApproved").checked = true;
await Promise.all([openCodeAction("save"),openCodeAction("save")]);
assert.equal(calls.length,2);
assert.equal(calls[1].start_project,true);
assert.equal(calls[1].room_id, room.id);
assert.deepEqual(calls[1].agent_models, settings.agent_models);
assert.deepEqual(calls[1].consent,{approved:true,data_scope:{code:true,messages:false,memory:false}});
assert.match(card.innerHTML,/En cola/);
assert.doesNotMatch(card.innerHTML,/Revisar permiso/);
""")

    def test_an_existing_configuration_is_not_overridden_or_activated_by_navigation(self):
        self.run_ui(r"""
room.studio_launch = {state:"needs_setup",requested:true,action:"configure",detail:"Activa ambos motores."};
settings.use_hermes = false;
api = async (path, body) => { calls.push(body); return {settings}; };
await runStudioLaunch(button("configure"));
assert.equal(el("ocHermes").checked,false);
el("ocApproved").checked = true;
await openCodeAction("save");
assert.equal(calls.length,1);
el("ocHermes").checked = true;
S.room = {...room,id:"other",root:"/other/project"};
await openCodeAction("save");
await runStudioLaunch(button("configure"));
assert.equal(calls.length,1);
S.room.studio_launch = {state:"idle",action:"start",requested:false};
renderRoom();
assert.equal(calls.length,1);
assert.match(card.innerHTML,/Iniciar primer hito/);
await openCodeSettings();
assert.equal(el("ocCodeOption").hidden,false);
assert.equal(el("ocLaunchNote").hidden,true);
assert.equal(el("ocSave").textContent,"Guardar");
await openCodeAction("save");
assert.equal(calls[2].room_id,"other");
assert.equal("start_project" in calls[2],false);
assert.equal(calls[2].use_hermes,false);
""")

    def test_preferences_leave_unrelated_projects_and_provider_selection_alone(self):
        self.run_ui(r"""
room.studio_launch = {state:"needs_setup",action:"preferences",requested:true,detail:"Revisa la delegación."};
api = async (path, body) => {
  calls.push(path);
  return {connections:[],prefs:{default_provider:"nvidia",nvidia_transport:"hermes",delegated:false}};
};
renderRoom();
assert.match(card.innerHTML,/Revisar delegación/);
await runStudioLaunch(button("preferences"));
assert.deepEqual(calls,["/api/connections"]);
assert.equal(el("prefDelegated").checked,false);
el("prefDelegated").checked = true;
assert.deepEqual(providerPreferenceChanges(),{});
el("prefDefaultProvider").value = "openai";
assert.deepEqual(providerPreferenceChanges(),{default_provider:"openai"});
""")

    def test_no_launch_without_a_key_or_after_the_pending_order_is_cancelled(self):
        self.run_ui(r"""
settings.has_key = false;
room.studio_launch = {state:"needs_setup",action:"configure",requested:true};
api = async (path, body) => { calls.push(body); return {settings}; };
await runStudioLaunch(button("configure"));
assert.equal(el("ocKey").required,true);
el("ocApproved").checked = true;
await openCodeAction("save");
assert.equal(calls.length,1);
el("ocKey").value = "only-for-local-testing";
applyRoomDelta({room_id:room.id,studio_launch:{state:"cancelled",action:"start",requested:false}});
await openCodeAction("save");
assert.equal(calls.length,1);
assert.match(card.innerHTML,/Cancelado/);
assert.match(card.innerHTML,/Iniciar primer hito/);
closeModal("modalOpenCode");
assert.equal(el("ocKey").value,"");
""")

    def test_pending_order_handles_pause_resume_and_progress_without_stale_calls_to_action(self):
        self.run_ui(r"""
renderRoom();
assert.match(card.innerHTML,/Cancelar tarea/);
assert.equal(el("btnStopResume").textContent,"Pausar");
applyRoomDelta({room_id:room.id,blocked:true,studio_launch:{state:"paused",requested:true}});
assert.match(card.innerHTML,/En pausa/);
assert.doesNotMatch(card.innerHTML,/Revisar permiso/);
assert.equal(el("btnStopResume").textContent,"Reanudar");
applyRoomDelta({room_id:room.id,blocked:false,studio_launch:{state:"planning",requested:true,detail:"Preparando criterios"}});
assert.match(card.innerHTML,/Preparando criterios/);
applyRoomDelta({room_id:room.id,studio_launch:{},studio_state:{active:true,phase:"execute",actor:"Vega",engine:"OpenCode",task_title:"Ingresos"}});
assert.match(card.innerHTML,/Implementación · Vega · OpenCode/);
assert.doesNotMatch(card.innerHTML,/Primer hito/);
""")

    def test_start_reuses_the_request_after_a_lost_response_and_preserves_chat_draft(self):
        self.run_ui(r"""
room.studio_launch = {state:"idle",action:"start",requested:false};
el("msgInput").value = "borrador";
S.replyTo = {id:123};
api = async (path, body) => {
  assert.equal(path, "/api/studio/start");
  calls.push({...body});
  if (calls.length === 1) throw new Error("Conexión interrumpida");
  return {room:{...room,studio_launch:consent},rooms:[]};
};
await Promise.all([runStudioLaunch(button("start")),runStudioLaunch(button("start"))]);
assert.equal(calls.length,1);
await runStudioLaunch(button("start"));
assert.equal(calls.length,2);
assert.deepEqual(calls[0],calls[1]);
assert.equal("text" in calls[0],false);
assert.equal(calls[0].room_id,room.id);
assert.equal(el("msgInput").value,"borrador");
assert.equal(S.replyTo.id,123);
assert.match(card.innerHTML,/Revisar permiso/);
""")

    def test_ambiguous_destinations_are_selected_by_id_and_never_resend_the_request(self):
        self.run_ui(r"""
const candidates = S.rooms = [{id:"aaaaaa",name:"Ganar dinero",root:"dp-1"},
  {id:"bbbbbb",name:"Ganar dinero",root:"dp-2 <img>"}];
const switched = [];
switchRoom = async id => { switched.push(id); };
renderSidebar();
assert.match(el("chatList").innerHTML,/#aaaaaa · Ganar dinero/);
assert.match(el("chatList").innerHTML,/#bbbbbb · Ganar dinero/);
api = async (path, body) => {
  calls.push([path,body]);
  const result = {action:"clarify_destination",room_id:null,candidates};
  return path === "/api/send" ? {studio:result} : result;
};
openStudioProject();
el("studioIdea").value = "Crea una aplicación para ganar dinero";
await submitStudioProject();
assert.match(el("destinationRooms").innerHTML,/data-id="aaaaaa"/);
assert.match(el("destinationRooms").innerHTML,/dp-2 &lt;img&gt;/);
el("msgInput").value = "Crea una aplicación para ganar dinero";
await sendMessage();
assert.equal(switched.length,0);
await openStudioDestination("bbbbbb");
assert.deepEqual(switched,["bbbbbb"]);
assert.deepEqual(calls.map(c=>c[0]),["/api/studio/create","/api/send"]);
""")

    def test_reuse_current_room_refreshes_only_this_project_and_keeps_the_selected_panel(self):
        self.run_ui(r"""
S.detailView = "activity";
applyTheme = () => {};
api = async (path, body) => {
  calls.push(path);
  if (path === "/api/send") return {studio:{action:"project_reused",room_id:room.id}};
  return {prefs:{},connections:[],rooms:[room],active_room:room};
};
el("msgInput").value = "Quiero que lo hagas en este";
await sendMessage();
assert.deepEqual(calls,["/api/send","/api/bootstrap?room_id=demo"]);
assert.equal(S.room.id,room.id);
assert.equal(S.detailView,"activity");
assert.match(card.innerHTML,/Revisar permiso/);
""")

    def test_late_refresh_cannot_reopen_the_previous_room_after_a_redirect(self):
        self.run_ui(r"""
showProjects = () => {};
applyTheme = () => {};
let resolveRefresh;
const snapshot = id => ({prefs:{},connections:[],rooms:[],active_room:{...room,id}});
api = async (path, body) => {
  calls.push(path);
  if (path === "/api/send") return {studio:{action:"project_reused",room_id:"target"}};
  if (path.endsWith("room_id=demo")) return new Promise(resolve => {resolveRefresh = resolve;});
  return snapshot("target");
};
const previous = loadBootstrap(room.id);
el("msgInput").value = "Crea el proyecto";
await sendMessage();
assert.equal(S.room.id,"target");
resolveRefresh(snapshot("demo"));
await previous;
assert.equal(S.room.id,"target");
assert.equal(calls.length,3);
""")
