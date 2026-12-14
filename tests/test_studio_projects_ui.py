"""Exercise the shipped Studio controls without opening a browser or contacting providers."""
import shutil
import unittest

if __package__:
    from . import test_ui_auto
else:
    import test_ui_auto


@unittest.skipUnless(shutil.which("node"), "Requiere Node")
class StudioInterface(unittest.TestCase):
    def run_ui(self, checks):
        test_ui_auto.WorkInterface.run_ui(self, r"""
const el = id => document.getElementById(id);
if (!globalThis.crypto) globalThis.crypto = require("node:crypto").webcrypto;
let notices = [], calls = [], switched = [];
toast = (message, error) => notices.push({message, error});
switchRoom = async id => { switched.push(id); };
""" + checks)

    def test_create_without_room_clarify_and_retry_after_lost_response(self):
        self.run_ui(r"""
renderRoom();
assert.match(el("feedInner").innerHTML, /openStudioProject/);
api = async (path, body) => {
  assert.equal(path, "/api/studio/create");
  calls.push({...body});
  if (calls.length === 1) return {action:"clarify_project", text:"¿Qué necesitas registrar?"};
  if (calls.length === 2) throw new Error("Conexión interrumpida");
  return {room_id:"facturas", action:"created", text:"Lista"};
};
openStudioProject();
el("studioIdea").value = "Crea una aplicación";
await submitStudioProject();
assert.equal(el("studioIdea").value, "");
assert.equal(el("studioPrompt").textContent, "¿Qué necesitas registrar?");
assert.equal(el("studioBrief").textContent, "Crea una aplicación");
assert.equal(el("studioReset").hidden, false);
el("studioIdea").value = "Facturas";
await submitStudioProject();
assert.match(el("studioFeedback").textContent, /Conexión interrumpida/);
assert.equal(el("studioSubmit").disabled, false);
assert.equal(el("studioIdea").value, "Facturas");
await submitStudioProject();
assert.equal("room_id" in calls[0], false);
assert.equal(calls[0].restart, true);
assert.equal(calls[1].text, "Facturas");
assert.equal(calls[1].restart, false);
assert.notEqual(calls[0].request_id, calls[1].request_id);
assert.deepEqual(calls[1], calls[2]);
assert.deepEqual(switched, ["facturas"]);
""")

    def test_room_draft_is_restarted_only_on_request_and_duplicate_submit_is_ignored(self):
        self.run_ui(r"""
S.room = testRoom;
api = async (path, body) => {
  calls.push({...body});
  return {action:"clarify_project", text:"¿Con qué objetivo?"};
};
openStudioProject();
el("studioIdea").value = "Una web";
await Promise.all([submitStudioProject(), submitStudioProject()]);
assert.equal(calls.length, 1);
el("studioIdea").value = "Para mi negocio";
await submitStudioProject();
assert.equal(calls[1].room_id, S.room.id);
assert.equal(calls[1].text, "Para mi negocio");
assert.equal(calls[1].restart, false);
resetStudioProject();
assert.equal(el("studioBrief").hidden, true);
assert.equal(el("studioIdea").value, "");
el("studioIdea").value = "Un script";
await submitStudioProject();
assert.equal(calls[2].restart, true);
assert.notEqual(calls[2].request_id, calls[1].request_id);
""")

    def test_chat_switches_to_new_project_and_ignores_late_results_after_navigation(self):
        self.run_ui(r"""
S.room = testRoom;
api = async (path, body) => {
  assert.equal(path, "/api/send");
  calls.push({...body});
  if (calls.length === 1) throw new Error("Sin respuesta");
  if (calls.length === 3) S.room = {id:"otra"};
  return {studio:{room_id:"nueva"}};
};
el("msgInput").value = "Crea una web";
await sendMessage();
assert.equal(el("msgInput").value, "Crea una web");
await sendMessage();
assert.deepEqual(calls[0], calls[1]);
assert.deepEqual(switched, ["nueva"]);
el("msgInput").value = "Crea una aplicación";
await sendMessage();
assert.deepEqual(switched, ["nueva"]);
assert.equal(S.room.id, "otra");
""")

    def test_task_progress_is_distinct_from_verified_artifact_and_includes_evidence(self):
        self.run_ui(r"""
const p = {objective:"Facturas <img>", tests:{ok:false}, sha:"a".repeat(40),
  status:"verified", open_mode:"app", artifact:"app.py", next_step:"Guardar una factura"};
const room = S.room = {...testRoom, engine:"paperclip", studio_project:p,
  paperclip:{task_responsibilities:{execute:"Vega", verify:"Lúa"}},
  usage:{count:0}, limits:{calls:10,output:1000,total:10000}};
renderRoom();
const card = el("studioObjective");
assert.match(card.innerHTML, /Facturas &lt;img&gt;/);
assert.doesNotMatch(card.innerHTML, /<img|Abrir aplicación|Pruebas superadas/);
const ready = {...p, tests:{ok:true,summary:"Guardó y recuperó una factura."}};
applyRoomDelta({room_id:room.id, studio_project:ready});
assert.match(card.innerHTML, /Pruebas superadas/);
assert.match(card.innerHTML, /Abrir aplicación/);
applyRoomDelta({room_id:room.id, studio_state:{active:true, actor:"Vega", engine:"OpenCode",
  phase:"execute", task_title:"Exportar", sha:"b".repeat(40), next_step:"Probar exportación"}});
assert.match(card.innerHTML, /Implementación · Vega · OpenCode · bbbbbbbb/);
assert.match(card.innerHTML, /Probar exportación/);
assert.doesNotMatch(card.innerHTML, /Pruebas superadas/);
showStudioDetails();
assert.match(el("viewerContent").textContent, /Revisión · Lúa/);
assert.match(el("viewerContent").textContent, /Guardó y recuperó una factura/);
""")

    def test_open_app_is_local_only_and_preview_pins_the_correct_file_and_version(self):
        self.run_ui(r"""
const p = {status:"verified", sha:"a".repeat(40), tests:{ok:true}, open_mode:"app"};
S.room = {...testRoom, studio_project:p};
let opened = false;
el("studioAppLink").click = () => {opened=true;};
const button = {};
api = async (path, body) => {
  calls.push([path,body]);
  return {url:calls.length===1 ? "https://example.org/" : "http://127.0.0.1:8123/app"};
};
await openStudioArtifact(button);
assert.equal(opened, false);
assert.equal(notices[0].error, true);
await openStudioArtifact(button);
assert.deepEqual(calls[1], ["/api/studio/open", {room_id:testRoom.id}]);
assert.equal(opened, true);
assert.match(el("studioObjective").innerHTML, /href="http:\/\/127\.0\.0\.1:8123\/app"/);
assert.match(el("studioObjective").innerHTML, /noopener/);
await closeStudioApp({});
assert.deepEqual(calls[2], ["/api/studio/close", {room_id:testRoom.id}]);
assert.doesNotMatch(el("studioObjective").innerHTML, /127\.0\.0\.1/);
let preview;
openVersionPreview = (...args) => {preview=args;};
Object.assign(p, {open_mode:"preview", artifact:"index.html", path:"repo"});
await openStudioArtifact(button);
assert.deepEqual(preview, [p.sha, "index.html"]);
Object.assign(p, {open_mode:"command", run_command:"python app.py"});
await openStudioArtifact(button);
assert.match(el("viewerContent").textContent, /python app\.py/);
assert.equal(calls.length, 3);
""")

    def test_incomplete_release_has_working_resume_and_cancel_controls(self):
        self.run_ui(r"""
const room = S.room = {...testRoom,engine:"paperclip", blocked:false,
  studio_state:{state:"incomplete",task_title:"Finalizar versión"},
  paperclip:{auto_chain:{paused:true}}, usage:{count:0}, limits:{calls:10,output:1000,total:10000}};
api = async (path, body) => { calls.push([path, body]); return {room, rooms:[]}; };
updateRoomHeader(room);
assert.equal(el("btnStopResume").textContent, "Reanudar");
assert.equal(el("btnStopResume").style.display, "inline-flex");
assert.match(el("studioObjective").innerHTML, /Revisión incompleta/);
assert.match(el("studioObjective").innerHTML, /Cancelar tarea/);
await runWorkButton("resume");
await workAction("cancelStudio");
assert.deepEqual(calls, [
  ["/api/stop", {room_id:"demo",action:"resume"}],
  ["/api/stop", {room_id:"demo",action:"cancel"}]
]);
""")

    def test_diagnostics_are_demand_driven_and_isolated_between_rooms(self):
        self.run_ui(r"""
S.room = {...testRoom,engine:"paperclip"};
api = async (path, body) => {
  calls.push([path, body]);
  return {paperclip:{ok:true, detail:"Local"}, hermes:{ok:false, detail:"<sin configurar>"},
    opencode:{ok:true, detail:"Ejecutable disponible"}};
};
resetStudioHealth(S.room);
assert.equal(calls.length, 0);
await Promise.all([checkStudioHealth(), checkStudioHealth()]);
assert.deepEqual(calls, [["/api/studio/health",{room_id:"demo"}]]);
assert.match(el("studioHealth").innerHTML, /Paperclip · Disponible/);
assert.match(el("studioHealth").innerHTML, /Hermes · Revisar.*&lt;sin configurar&gt;/);
assert.match(el("studioHealth").innerHTML, /OpenCode · Disponible/);
S.room = {...S.room,id:"distinta"};
resetStudioHealth(S.room);
assert.match(el("studioHealth").textContent, /Comprueba/);
assert.equal(calls.length, 1);
""")

    def test_opencode_hermes_opt_in_per_room(self):
        self.run_ui(r"""
S.room = {...testRoom,engine:"paperclip"};
el("openCodeForm").reset = () => {};
el("ocAgents").replaceChildren = () => {};
api = async (path, body) => {
  calls.push(body);
  return {settings:{enabled:true,model:"nvidia/model",timeout_seconds:300,binary_path:"",
    agent_models:{},consent:{approved:true,data_scope:{code:true}},use_hermes:body.use_hermes}};
};
await openCodeSettings();
assert.equal(el("ocHermes").checked,false);
el("ocHermes").checked=true;
await openCodeAction("save");
assert.equal(calls[1].use_hermes,true);
assert.equal(calls[1].room_id,"demo");
""")
