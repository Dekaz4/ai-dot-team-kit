"""Exercise the rendered team drawer and per-agent editor without a provider."""
import shutil
import unittest

if __package__:
    from . import test_ui_auto
else:
    import test_ui_auto


@unittest.skipUnless(shutil.which("node"), "La interfaz requiere Node")
class AgentProfilesUI(unittest.TestCase):
    run_ui = test_ui_auto.WorkInterface.run_ui

    def test_visible_summary_distinguishes_live_configured_and_recorded_models(self):
        self.run_ui(r"""
const r = S.room = testRoom, el = id => document.getElementById(id);
r.members = [{id:'a', name:'Iria', profile:'backend', provider:'openai', model:'auto'},
             {id:'b', name:'Teo', profile:'review', provider:'ollama', model:'local-2'}];
S.catalog_profiles = {backend:'Backend', review:'Revisión'};
r.live = {active:true,mid:'a',name:'Iria',stage:'preparando cambios',provider:'hermes',model:'modelo-del-turno',queued:['Teo']};
const summaries = () => { drawTeam(r); return [...el('drawerMembers').innerHTML.matchAll(/<summary[^>]*>([\s\S]*?)<\/summary>/g)].map(m => m[1]); };
let [iria, teo] = summaries();
assert.match(iria,/Iria[\s\S]*Backend[\s\S]*preparando cambios[\s\S]*Hermes · modelo-del-turno/);
assert.match(teo,/En cola[\s\S]*Ollama · local-2/);
r.live.model = ''; assert.match(summaries()[0], /Modelo por confirmar/);
r.live = {active:false}; [iria, teo] = summaries();
assert.match(iria, /Sin actividad[\s\S]*OpenAI · Auto/); assert.doesNotMatch(teo, /En cola/);
r.files = [{path:'src/app.py'}];
const msg = renderEventHtml({id:2,member:'a',author:'Iria',profile:'backend',text:'Entrega en `src/app.py`, no en `no-existe.py`',provider:'openrouter',model:'vendor/original:free'});
assert.match(msg,/OpenRouter · vendor\/original:free/); assert.doesNotMatch(msg,/OpenAI · Auto/);
assert.match(msg,/class="file-link" data-path="src\/app.py"/);
assert.doesNotMatch(msg,/data-path="no-existe.py"/);
""")

    def test_project_role_and_connection_are_visible_and_editable(self):
        self.run_ui(r"""
const el = id => document.getElementById(id);
el("agModel").dataset = {};
const r = S.room = testRoom;
S.connections = [{id:"openai",label:"OpenAI API (modelo automático por tarea)",note:"Selección automática"}];
S.catalog_profiles = {frontend:"Frontend", ux:"UX/UI"};
r.members = [{id:"1", name:"Sofia", profile:"web-ui", provider:"openai", alias:"EQUIPO",
  model:"auto", instructions:"Crear vistas accesibles", color:"#ec4899", avatar:"✨"}];
r.team = [{name:"Sofia", profile:"web-ui", role_name:"Diseño de interfaz",
  skills:["frontend","ux"], deliverable:"Vistas <accesibles>"}];
drawTeam(r);
assert.match(el("drawerMembers").innerHTML,/Diseño de interfaz/);
assert.match(el("drawerMembers").innerHTML,/OpenAI.*Auto/);
openEditAgent("1");
assert.equal(el("agProfile").value,"web-ui");
assert.match(el("agProfile").innerHTML,/Diseño de interfaz/);
assert.equal(el("agProvider").value,"openai");
assert.equal(el("agModel").value,"auto");
assert.equal(el("agAlias").value,"EQUIPO");
assert.equal(el("agAvatar").value,"✨");
assert.equal(el("agColor").value,"#ec4899");
assert.equal(el("agInstructions").value,"Crear vistas accesibles");
assert.match(el("agAssignment").innerHTML,/Frontend.*UX\/UI/);
assert.match(el("agAssignment").innerHTML,/Vistas &lt;accesibles&gt;/);
assert.doesNotMatch(el("agAssignment").innerHTML,/<accesibles>/);
r.members[0].profile = "otro-perfil";
r.members[0].provider = "lobehub";
r.members[0].model = "model-42";
openEditAgent("1");
assert.equal(el("agProfile").value,"otro-perfil");
assert.match(el("agProfile").innerHTML,/value="otro-perfil"/);
assert.equal(el("agProvider").value,"lobehub");
assert.match(el("agProvider").innerHTML,/value="lobehub"/);
assert.equal(el("agModel").value,"model-42");
assert.doesNotMatch(el("agAssignment").innerHTML,/Vistas|Diseño de interfaz/);
assert.equal(el("agProviderHint").textContent,"");
""")

    def test_reconfiguration_between_tasks_and_receipt(self):
        self.run_ui(r"""
const el = id => document.getElementById(id);
const r = S.room = testRoom;
r.work = null; r.kit_status.task = null; r.automation.status = "permission";
r.team_assessment = {revision:"abcd", risk:"low", complexity:"high"};
r.agent_setup = {total:11, updated:3, created:1, preserved:7, revision:"abcd"};
drawTeam(r);
assert.equal(el("btnTeamAnalysis").disabled,false);
assert.match(el("teamAnalysisHelp").textContent,/11 fichas.*3 actualizadas.*1 nueva.*7 sin cambios/);
openDecision("team");
assert.match(el("decisionDetail").innerHTML,/todas las fichas/);
assert.match(el("decisionDetail").innerHTML,/modelo/);
r.team_assessment.revision = "efgh";
drawTeam(r);
assert.doesNotMatch(el("teamAnalysisHelp").textContent,/11 fichas/);
r.live={active:true,name:"Soporte"}; drawTeam(r);
assert.equal(el("btnTeamAnalysis").disabled,true);
""")
