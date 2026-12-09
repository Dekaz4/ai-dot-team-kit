"""Exercise the real generated UI in Node without contacting an AI service."""
import shutil
import subprocess
import unittest

from dotchat.web_assets import render_html, static_resource


@unittest.skipUnless(shutil.which("node"), "Las comprobaciones de la interfaz requieren Node")
class WorkInterface(unittest.TestCase):
    def test_new_project_shows_specialists_in_reserve_and_a_product_next_step(self):
        self.run_ui(r"""
const r=S.room=testRoom;
r.engine='paperclip'; r.work=null; r.kit_status.task=null;
r.paperclip={
  specialist_profiles:[{name:'Alba',role:'Producto',profile_id:'product',planned:true,provider:'hermes',model:'auto'}],
  next_step:{kind:'discovery',title:'Descubrir qué construir',detail:'Producto e Ingeniería compararán opciones.'}
};
drawTeam(r);
const support=document.getElementById('drawerNeeds').innerHTML;
assert.doesNotMatch(document.getElementById('drawerMembers').innerHTML,/Producto|Alba/);
assert.match(support,/Apoyo bajo demanda[\s\S]*Producto/);
assert.match(support,/data-profile="product"/);
assert.match(workPanel(r,false),/Continuar con el equipo/);
assert.doesNotMatch(workPanel(r,true),/Continuar con el equipo/);
""")

    def test_paperclip_decision_is_in_the_drawer_and_internal_debate_is_opt_in(self):
        self.run_ui(r"""
const r=S.room=testRoom;
r.engine='paperclip'; r.work=null; r.kit_status.task=null;
r.paperclip={proposal:{title:'Mejora <documento>',path:'README.md',important:true,
  revision:'a'.repeat(40),based_on:42,criteria:['Comprobar el resultado'],detail:'Alcance importante'},
  specialist_profiles:[{name:'Alba',profile_id:'product',role:'Producto',provider:'hermes',model:'Auto',status:'error',detail:'Saldo insuficiente (HTTP 402)'}]};
r.usage={count:0,tokens:0,reserved:0}; r.limits={calls:10,output:1500,total:15000};
renderRoom(false);
assert.match(document.getElementById("drawerWorkBox").innerHTML, /Tu decisión.*cambio importante/);
assert.match(document.getElementById("drawerNeeds").innerHTML, /Alba[\s\S]*Saldo insuficiente \(HTTP 402\)/);
assert.match(document.getElementById("pinnedMilestone").innerHTML, /Hito fijado[\s\S]*Tu decisión/);
assert.match(workPanel(r,false), /Aprobar e iniciar/);
assert.match(workPanel(r,false), /&lt;documento&gt;/);
assert.doesNotMatch(workPanel(r,true), /Aprobar e iniciar/);
const reply={id:33,author:'Nico',member:'nico',text:'Discusión interna',internal_coordination:true};
assert.equal(renderEventHtml(reply), '');
S.showTechLogs=true;
assert.match(renderEventHtml(reply), /Discusión interna/);
let sent;
paperclipAction=async (kind, payload)=>{sent=[kind,payload]};
await startPaperclipProposal({disabled:false});
assert.deepEqual(sent,['start-proposal',{revision:'a'.repeat(40),event_id:42}]);
""")

    def test_comparison_and_delegated_search(self):
        self.run_ui(r"""
const r = S.room = testRoom;
r.work = null; r.kit_status.task = null; r.automation.delegated = true;
const card = inspectionCard({id:12,text:"abcd · 42 archivos\nMás información", options:[
  {area:"Procesos",priority:"medium",goal:"Limitar la espera",path:"tests/demo.py",line:42,
   occurrences:9,editable:true,actionable:true},
  {area:"Datos",priority:"high",goal:"<SELECT>",path:"src/app.py",line:10}
]});
assert.match(card,/9 casos/);
assert.match(card,/Por investigar/);
assert.match(card,/42 archivos/);
assert.match(card,/&lt;SELECT&gt;/);
assert.doesNotMatch(card,/<SELECT>/);
assert.match(workPanel(r,false),/Buscar mejoras/);
const calls=[];
doConsult=mode=>calls.push(mode);
runWorkButton("inspect");
assert.deepEqual(calls,["search"]);
""")

    def run_ui(self, assertions):
        _, content = static_resource("/static/workspace.js")
        script = content.decode("utf-8")
        fixture = r"""
const assert = require("node:assert/strict");
const nodes = new Map();
const document = {
  addEventListener() {},
  querySelector() { return {content:"local-test"}; },
  getElementById(key) {
    if (!nodes.has(key)) nodes.set(key, {
      innerHTML:"", textContent:"", value:"", dataset:{}, classList:{add(){},remove(){}},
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

    def test_team_capacity_is_confirmed_for_the_same_objective(self):
        self.run_ui(r"""
const r = S.room = testRoom, sent = [];
r.work = null;
r.kit_status.task = null;
renderRoom = () => {};
toast = () => {};
api = async (path, params) => {
  sent.push(params);
  return params.capacity ? {room:r,rooms:[]} : {team_budget:{current:5,minimum:15}};
};
openDecision("team");
document.getElementById("decisionText").value = "Primer alcance";
await confirmDecision();
assert.equal(sent[0].capacity, undefined);
assert.match(document.getElementById("decisionConfirm").textContent, /15 puntos/);
document.getElementById("decisionText").value = "Otro alcance";
await confirmDecision();
assert.equal(sent[1].capacity, undefined);
await confirmDecision();
assert.equal(sent[2].capacity, 15);
assert.equal(sent[2].objective, "Otro alcance");
""")

    def test_consumption_shows_spend_and_allows_expanding_an_open_task(self):
        self.assertNotIn("prefMonthlyBudget", render_html("local-test"))
        self.run_ui(r"""
const r = S.room = testRoom, sent = [];
const input = id => document.getElementById(id);
r.limits = {calls:20,seconds:600,output:1500,total:18000};
r.usage = {count:20,reserved:17000,tokens:23000,cost_usd:2};
r.kit_status.running = [{run:"attempt"}];
r.job_card = {state:"error", phase:"execute", agent:"Vega", run:"attempt"};
S.budget = {spent_usd:3.125,cached_tokens:150};
renderDrawer(r);
assert.match(input("drawerUsage").innerHTML, /Gasto total estimado/);
assert.match(input("drawerUsage").innerHTML, /\$3\.1250/);
assert.match(input("roundDetails").innerHTML, /Tokens de la ronda.*23000/);
assert.doesNotMatch(input("drawerUsage").innerHTML, /Margen estimado|Gasto estimado del mes|Coste de la sala/);
assert.equal(input("btnOpenLimits").disabled, false);
assert.equal(input("btnNewDebateDrawer").disabled, true);
toast = () => {};
api = async (path, params) => { sent.push([path, params]); return {room:r}; };
openLimitsModal();
assert.equal(input("limSeconds").disabled, true);
assert.equal(input("limOutput").disabled, true);
assert.equal(input("limCalls").min,20);
assert.equal(input("limTotal").min,18000);
input("limCalls").value = "19";
await saveRoundLimits();
assert.equal(sent.length,0);
input("limCalls").value = "24";
input("limTotal").value = "36000";
input("limSeconds").value = "900";
input("limOutput").value = "2000";
for (const state of [{live:{active:true}}, {pending:true}]) {
  Object.assign(r,state);
  renderDrawer(r);
  assert.equal(input("btnOpenLimits").disabled,true);
  await saveRoundLimits();
  assert.equal(sent.length,0);
  r.live = null;
  r.pending = false;
}
await saveRoundLimits();
assert.deepEqual(sent,[["/api/limits",{room_id:r.id,calls:"24",seconds:600,output:1500,total:"36000"}]]);
r.work = null;
openLimitsModal();
assert.equal(input("limSeconds").disabled,false);
assert.equal(input("limOutput").disabled,false);
""")
