"""Exercise the real generated UI in Node without contacting an AI service."""
import shutil
import subprocess
import unittest

from dotchat.web_assets import render_html


@unittest.skipUnless(shutil.which("node"), "Las comprobaciones de la interfaz requieren Node")
class WorkInterface(unittest.TestCase):
    def run_ui(self, assertions):
        script = render_html("local-test").split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = r"""
const assert = require("node:assert/strict");
const nodes = new Map();
const document = {
  addEventListener() {},
  getElementById(key) {
    if (!nodes.has(key)) nodes.set(key, {
      innerHTML:"", textContent:"", value:"", classList:{add(){},remove(){}},
      querySelectorAll(){return []}, focus(){}, style:{}
    });
    return nodes.get(key);
  },
  querySelectorAll(){return []}
};
const testRoom = {
  id:"demo",name:"Proyecto",members:[],events:[],work:{path:"checks.py"},
  kit_status:{task:{id:"C-1", title:"Resolver espera",phase:"execute",owner:"dev"}},
  automation:{enabled:true,sha:"a".repeat(40),target:"release"}
};
"""
        body = fixture + script + "\n(async()=>{\n" + assertions + "\n})().catch(e=>{console.error(e);process.exitCode=1});"
        result = subprocess.run(["node", "-"], input=body.encode(), capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf8", "replace"))

    def test_failed_attempt_is_not_a_delivery(self):
        self.run_ui(r"""
const r = testRoom;
r.job_card = {state:"error",agent:"Vega",phase:"execute",run:"attempt"};
r.automation.detail = "Límite <img src=x onerror=alert(1)>"; r.automation.can_retry = true;
for(const inline of [true,false]) {
  const html = workPanel(r, inline);
  assert.match(html, /data-tone="error"/);
  assert.match(html, /Reintentar este turno/);
  assert.match(html, /Descartar intento/);
  assert.match(html, /&lt;img/);
  assert.doesNotMatch(html, /<img|Confirmar y entregar|data-work="apply"|data-work="turn"|Integrar en/);
}
r.automation.can_retry=false;
assert.doesNotMatch(workPanel(r,true), /data-work="retry"/);
r.job_card = {state:"ready",phase:"execute",agent:"Vega",diff:"+hello"};
assert.match(workPanel(r,true), /Confirmar y entregar al Kit/);
r.automation.active=true;
assert.doesNotMatch(workPanel(r,true), /data-work="apply"|data-work="turn"/);
r.pending=true;
assert.match(workPanel(r,true), /Recuperar operación/);
""")

    def test_consent_and_decision_are_scoped_to_version_and_room(self):
        self.run_ui(r"""
const r = S.room = testRoom, calls=[];
workAction = async (action, params) => {calls.push([action,params]); return true};
toast = ()=>{};
const a = r.automation;
a.status="permission"; a.path="lib/file.py"; a.detail="Proveedor externo";
assert.match(workPanel(r,true), /Autorizar este archivo y continuar/);
await runWorkButton("authorize");
assert.deepEqual(calls.pop(), ["auto",{authorize:true,sha:a.sha,path:a.path}]);
a.status="close"; a.can_integrate=true; a.diff="+<script>alert(1)"; a.tests="Comprobación estática";
assert.match(workPanel(r,true), /Integrar en release/);
assert.match(workPanel(r,false), /Pedir ajustes/);
assert.match(workPanel(r,true), /data-work="stop"/);
runWorkButton("integrate");
assert.equal(calls.length,0);
assert.doesNotMatch(document.getElementById("decisionDetail").innerHTML, /<script>/);
a.sha="b".repeat(40);
await confirmDecision();
assert.equal(calls.length,0);
runWorkButton("integrate");
await confirmDecision();
assert.deepEqual(calls.pop(), ["integrate",{sha:a.sha}]);
runWorkButton("changes");
document.getElementById("decisionText").value = "Corregir la prueba";
await confirmDecision();
assert.deepEqual(calls.pop(), ["changes",{sha:a.sha,reason:"Corregir la prueba"}]);
r.blocked=true; a.can_integrate=false; a.can_withdraw=true; a.confirm_stop=true;
  assert.match(workPanel(r,true), /Cancelar mejora/);
  assert.doesNotMatch(workPanel(r,true), /Integrar en/);
a.confirm_stop=false;
assert.match(workPanel(r,true), /Cancelar mejora/);
assert.match(workPanel(r,true), /data-work="resume"/);
a.can_resume=false;
a.detail="Dos rechazos. La tarea requiere una decisión humana.";
for(const inline of [true,false]) {
  const html = workPanel(r,inline);
  assert.match(html, /Dos rechazos/);
  assert.match(html, /Cancelar mejora/);
  assert.match(html, /conserva la rama y el historial de revisiones/);
  assert.doesNotMatch(html, /data-work="resume"|data-work="integrate"/);
}
await runWorkButton("resume");
assert.equal(calls.length, 0);
runWorkButton("withdraw");
assert.match(document.getElementById("decisionDetail").innerHTML, /archivada sin integrar/);
assert.equal(document.getElementById("decisionConfirm").textContent, "Cancelar y archivar");
document.getElementById("decisionText").value = "Motivo";
a.sha="c".repeat(40);
await confirmDecision();
assert.equal(calls.length,0);
runWorkButton("withdraw"); await confirmDecision(); assert.equal(calls.length,0);
document.getElementById("decisionText").value = "Falta un especialista";
await confirmDecision();
assert.deepEqual(calls.pop(), ["withdraw",{sha:a.sha,stopped:true,reason:"Falta un especialista"}]);
r.blocked=false; a.can_withdraw=false; a.detail="";
assert.match(workPanel(r,true), /data-work="stop"/);
""")

    def test_team_members_assignments_and_live_turns_are_distinct(self):
        self.run_ui(r"""
const r = testRoom;
r.members=[{id:"1",name:"Vega",profile:"dev"},{id:"2",name:"Lúa",profile:"review"},{id:"3",name:"Paz",profile:"docs"}];
r.team=r.members.map((m,i)=>({...m,assigned:i<2,active:i===0,reason:"Motivo <externo>",deliverable:"Diagnóstico"}));
r.automation.needs=[{name:"Iria",status:"pending",skill:"SSE",reason:"Aviso ambiguo",deliverable:"Tres casos"}];
const members=document.getElementById("drawerMembers");
drawTeam(r);
assert.match(members.innerHTML, /Paz/); assert.match(members.innerHTML, /Diagnóstico/);
assert.match(members.innerHTML, /&lt;externo&gt;/);
S.teamView="task"; drawTeam(r);
assert.match(members.innerHTML, /Vega/); assert.match(members.innerHTML, /Lúa/); assert.doesNotMatch(members.innerHTML, /Paz/);
S.teamView="now"; drawTeam(r);
assert.match(members.innerHTML, /Vega/); assert.doesNotMatch(members.innerHTML, /Lúa|Paz/);
assert.match(document.getElementById("drawerNeeds").innerHTML, /Iria · Pendiente/);
assert.equal(document.getElementById("btnTeamAnalysis").disabled,true);
r.team[0].active=false; r.live={active:true,name:"Iria",stage:"Consulta"};
drawTeam(r);
assert.match(members.innerHTML, /Iria/); assert.doesNotMatch(members.innerHTML, /Vega/);
""")

    def test_real_feed_includes_coordinator_and_blocks_duplicate_clicks(self):
        self.run_ui(r"""
const r = S.room = testRoom;
r.usage={count:1,reserved:800}; r.limits={calls:12,total:18000,output:1500};
r.kit_status.limits={max_attempts:3}; r.kit_status.task.attempts=1;
r.events=[{author:"Dekaz",text:"Ahora revisa Lúa",coordination:true,id:1},
  {author:"Pruebas",text:"Dos casos ejecutados",revision:r.automation.sha,exit_code:0,id:2}];
r.automation.active=true;
renderRoom(false);
const feed = document.getElementById("feedInner");
assert.match(feed.innerHTML, /Ahora revisa Lúa/);
assert.match(feed.innerHTML, /Dos casos ejecutados/);
assert.match(feed.innerHTML, /Pausar/);
let release, calls=[];
api = async (path,payload) => {
  calls.push([path,payload]);
  await new Promise(resolve => {release=resolve});
  return {room:r,rooms:[]};
};
const one = workAction("stop");
assert.equal(await workAction("stop"), false);
assert.deepEqual(calls,[["/api/stop",{room_id:r.id,action:"stop"}]]);
release();
assert.equal(await one,true);
assert.equal(S.workBusy,false);
""")
