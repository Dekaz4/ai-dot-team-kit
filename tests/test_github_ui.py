"""Exercise the embedded GitHub dialog with a fake account and no network calls."""
import shutil
import unittest

if __package__:
    from . import test_ui_auto
else:
    import test_ui_auto


_SETUP = r"""
const el = id => document.getElementById(id);
for (const id of ["ghContents", "ghBrowse", "ghCurrent", "ghStatus"]) {
  el(id).dataset = {};
  el(id).setAttribute = function(k, v) { this[k] = v; };
}
const account = {installed:true, connected:true, login:"diego"};
const repo = {repo:"diego/demo", private:true, default_branch:"main", can_push:true,
              description:'<img src=x onerror="bad()">', url:"javascript:bad()"};
let project = {...repo, login:account.login, branch:"local", dirty:false,
               sha:"a".repeat(40), suggested_branch:"dotchat/aaaaaaaaaa"};
const calls = [], notices = [];
S.room = {id:"demo", kit_status:{}};
toast = text => notices.push(text);
api = async (path, body) => {
  calls.push({path, body});
  switch(path) {
    case "/api/github/status": return {account, project};
    case "/api/github/team-push": return {enabled:body.enabled};
    case "/api/github/login": return {ok:true};
    case "/api/github/repos": return {repos:[repo], page:body.page, has_more:body.page < 2};
    case "/api/github/clone": return {rooms:[{id:"new"}], active_room:{id:"new"}, roster:[], catalog_profiles:{}};
    case "/api/github/publish": return {...body, url:"javascript:bad()"};
    default: throw Error(path);
  }
};
"""


@unittest.skipUnless(shutil.which("node"), "Las comprobaciones de la interfaz requieren Node")
class GitHubUI(unittest.TestCase):
    def run_ui(self, assertions):
        test_ui_auto.WorkInterface.run_ui(self, _SETUP + assertions)

    def test_project_push_permission_is_explicit_and_independent_from_manual_publish(self):
        self.run_ui(r"""
await openGitHub('current');
assert.match(el('ghTeamPushPanel').innerHTML, /Permitir push al equipo/);
assert.equal(calls.length, 1);
await el('ghAllowTeamPush').onclick();
assert.deepEqual(calls.at(-1), {path:'/api/github/team-push', body:{room_id:'demo',enabled:true,repo:project.repo,login:account.login}});
assert.match(el('ghTeamPushPanel').innerHTML, /Revocar push/);
await el('ghAllowTeamPush').onclick();
assert.equal(calls.at(-1).body.enabled, false);
assert.ok(calls.every(c=>c.path !== '/api/github/publish'));
""")

    def test_windows_setup_then_reconnect(self):
        self.run_ui(r"""
account.installed = account.connected = false;
await openGitHub();
assert.equal(el("ghHelp").hidden, false);
assert.equal(el("ghInstall").hidden, false);
assert.equal(el("ghManual").hidden, false);
assert.equal(el("ghLogin").hidden, true);
assert.equal(el("ghViews").hidden, true);
assert.deepEqual(calls, [{path:"/api/github/status", body:{room_id:"demo"}}]);
account.installed = account.connected = true;
await el("ghRefresh").onclick();
assert.equal(el("ghHelp").hidden, true);
assert.equal(el("ghIdentity").textContent, "@diego");
assert.equal(el("ghCurrent")["aria-pressed"], "true");
assert.match(el("ghContents").innerHTML, /https:\/\/github.com\/diego\/demo/);
assert.doesNotMatch(el("ghContents").innerHTML, /javascript:/);
assert.equal(calls.length, 2);
""")

    def test_native_login_is_explicit_and_needs_a_fresh_account_check(self):
        self.run_ui(r"""
account.can_login = true;
account.connected = false;
account.login = "";
await openGitHub();
assert.equal(el("ghLogin").hidden, false);
assert.equal(el("ghManual").hidden, true);
assert.equal(calls.length, 1);
await Promise.all([el("ghLogin").onclick(), el("ghLogin").onclick()]);
assert.deepEqual(calls.slice(1), [{path:"/api/github/login", body:{}}]);
assert.match(el("ghStatus").textContent, /GitHub CLI.*Comprobar conexión/);
assert.equal(el("ghViews").hidden, true);
account.connected = true;
account.login = "diego";
await el("ghRefresh").onclick();
assert.equal(el("ghViews").hidden, false);
assert.equal(el("ghLogin").hidden, true);
""")

    def test_login_error_keeps_manual_instructions(self):
        self.run_ui(r"""
account.can_login = true;
account.connected = false;
await openGitHub();
api = async () => { throw Error("No se abrió la ventana."); };
await el("ghLogin").onclick();
assert.equal(el("ghManual").hidden, false);
assert.equal(el("ghStatus").textContent, "No se abrió la ventana.");
""")

    def test_read_only_local_files_filter_escape_and_follow_room(self):
        self.run_ui(r"""
const events = [];
closeModal = id => events.push("close " + id);
openRepoFile = path => events.push("read " + path);
project.can_push = false;
const current = S.room;
current.files = [{path:"src/hello.js"}, {path:"docs/<datos>.md"}];
await openGitHub();
assert.doesNotMatch(el("ghContents").innerHTML, /ghPublish/);
assert.match(el("ghContents").innerHTML, /<details id="ghFiles">/);
assert.match(el("ghFileList").innerHTML, /hello\.js/);
el("ghFileQuery").value = "DOCS/";
el("ghFileQuery").oninput();
assert.doesNotMatch(el("ghFileList").innerHTML, /hello\.js|<datos>/);
assert.match(el("ghFileList").innerHTML, /&lt;datos&gt;/);
S.room = {id:"other"};
await el("ghFile0").onclick();
assert.equal(events.length, 0);
assert.equal(el("ghStatus").dataset.error, "true");
S.room = current;
await el("ghFile0").onclick();
assert.deepEqual(events, ["close modalGitHub", "read docs/<datos>.md"]);
assert.equal(calls.length, 1);
""")

    def test_room_problem_preserves_access_to_account_repositories(self):
        self.run_ui(r"""
project = {detail:"No se puede leer <otro/repo>."};
await openGitHub();
assert.match(el("ghContents").innerHTML, /No se puede leer &lt;otro\/repo&gt;/);
assert.doesNotMatch(el("ghContents").innerHTML, /ghPublish/);
await el("ghChoose").onclick();
assert.equal(calls.at(-1).path, "/api/github/repos");
assert.match(el("ghList").innerHTML, /diego\/demo/);
""")

    def test_sidebar_browses_even_when_room_is_linked_and_local_title_is_not_a_remote(self):
        self.run_ui(r"""
S.room.name = 'Nombre de sala'; S.room.github_repo = project.repo; S.room.kit_status.target = 'release';
assert.match(repoIdentity(S.room), /https:\/\/github.com\/diego\/demo/);
assert.match(repoIdentity(S.room), /release/);
await openGitHub('browse'); assert.equal(calls.at(-1).path,'/api/github/repos');
el('ghClose').onclick();
S.room = {id:'other',name:'otra/copia'}; project = null;
assert.match(repoIdentity(S.room), /Proyecto local/); assert.doesNotMatch(repoIdentity(S.room), /href="https:/);
await openGitHub('current'); assert.match(el('ghContents').innerHTML,/no tiene un repositorio/);
""")

    def test_search_page_and_clone_private_repo_only_on_click(self):
        self.run_ui(r"""
project = null;
await openGitHub();
assert.equal(el("ghBrowse")["aria-pressed"], "true");
assert.match(el("ghList").innerHTML, /Privado/);
assert.match(el("ghList").innerHTML, /&lt;img/);
assert.doesNotMatch(el("ghList").innerHTML, /<img|javascript:/);
el("ghQuery").value = '  "demo"  ';
await el("ghSearch").onsubmit({preventDefault(){}});
assert.match(el("ghContents").innerHTML, /&quot;demo&quot;/);
await el("ghNext").onclick();
assert.deepEqual(calls.at(-1), {path:"/api/github/repos", body:{query:'"demo"', page:2}});
el("ghSelect0").onclick();
assert.match(el("ghContents").innerHTML, /copia local/);
assert.match(el("ghContents").innerHTML, /se reutilizará/);
assert.ok(calls.every(c => c.path !== "/api/github/clone"));
let rendered = false;
renderSidebar = updateReplyBanner = () => {};
renderRoom = () => { rendered = true; };
el("ghGoal").value = " Revisar interfaz ";
await Promise.all([el("ghClone").onclick(), el("ghClone").onclick()]);
assert.deepEqual(calls.filter(c => c.path === "/api/github/clone"), [
  {path:"/api/github/clone", body:{repo:"diego/demo", objective:"Revisar interfaz", login:"diego"}}
]);
assert.equal(S.room.id, "new");
assert.equal(rendered, true);
""")

    def test_publish_binds_account_room_source_and_snapshot(self):
        self.run_ui(r"""
await openGitHub();
assert.match(el("ghContents").innerHTML, /dotchat\/aaaaaaaaaa/);
el("ghBranch").value = "main";
await el("ghPublish").onclick();
assert.equal(calls.length, 1);
el("ghBranch").value = "dotchat/interfaz";
await Promise.all([el("ghPublish").onclick(), el("ghPublish").onclick()]);
assert.deepEqual(calls.slice(1), [{path:"/api/github/publish", body:{
  repo:"diego/demo", source_branch:"local", sha:project.sha, branch:"dotchat/interfaz", room_id:"demo", login:"diego"
}}]);
assert.match(el("ghContents").innerHTML, /https:\/\/github.com\/diego\/demo\/tree\/dotchat\/interfaz/);
assert.doesNotMatch(el("ghContents").innerHTML, /javascript:|ghPublish/);
""")

    def test_pending_publication_survives_escape_and_backdrop_and_recovers_on_failure(self):
        self.run_ui(r"""
await openGitHub();
const modal = el("modalGitHub");
let closed = false, fail;
closeModal = () => { closed = true; };
api = () => new Promise((resolve, reject) => { fail = reject; });
el("ghBranch").value = "dotchat/borrador";
const publish = el("ghPublish").onclick();
assert.equal(el("ghContents").inert, true);
assert.equal(el("ghClose").disabled, true);
modal.onkeydown({key:"Escape", preventDefault(){}});
modal.onclick({target:modal});
assert.equal(closed, false);
fail(new Error("La rama ya existe."));
await publish;
assert.equal(el("ghStatus").textContent, "La rama ya existe.");
assert.equal(el("ghContents").inert, false);
assert.equal(el("ghClose").disabled, false);
modal.onkeydown({key:"Escape", preventDefault(){}});
assert.equal(closed, true);
""")

    def test_stale_dirty_readonly_and_busy_projects_cannot_publish(self):
        self.run_ui(r"""
await openGitHub();
el("ghBranch").value = "dotchat/prueba";
S.room.kit_status.task = {id:1};
await el("ghPublish").onclick();
S.room = {id:"otra"};
await el("ghPublish").onclick();
assert.equal(calls.length, 1);
S.room = {id:"demo"};
for (const state of [{dirty:true}, {can_push:false}, {login:"otra"}, {sha:""}]) {
  const original = project;
  project = {...original, ...state};
  await el("ghRefresh").onclick();
  assert.doesNotMatch(el("ghContents").innerHTML, /id="ghPublish"/);
  project = original;
}
assert.ok(calls.every(c => c.path === "/api/github/status"));
""")

    def test_closed_dialog_ignores_late_search_and_reports_api_errors_as_text(self):
        self.run_ui(r"""
await openGitHub();
api = async () => { throw Error("<invalid>"); };
await el("ghBrowse").onclick();
assert.equal(el("ghStatus").textContent, "<invalid>");
assert.equal(el("ghStatus").dataset.error, "true");
let finish;
api = () => new Promise(resolve => { finish = resolve; });
const search = el("ghBrowse").onclick();
el("ghClose").onclick();
el("ghList").innerHTML = "preserved";
finish({repos:[repo]});
await search;
assert.equal(el("ghList").innerHTML, "preserved");
""")
