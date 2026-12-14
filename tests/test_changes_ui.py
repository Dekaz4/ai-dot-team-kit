"""Verify the shipped code panel, including delayed replies and revision changes."""
import shutil
import unittest

from dotchat.web_assets import static_resource
from tests import test_ui_auto


@unittest.skipUnless(shutil.which("node"), "Requiere Node")
class ChangesInterface(unittest.TestCase):
    def run_ui(self, checks):
        _, code = static_resource("/static/changes.js")
        fixture = r"""
const get = id => document.getElementById(id);
get("changeLines").insertAdjacentHTML = function (_, html) { this.innerHTML += html; };
const room = S.room = {...testRoom, review_target:{revision:"a".repeat(40)}};
const sample = {sha:room.review_target.revision, base:"b".repeat(40), title:"Cambiar filtro",
  files:[{path:"a.js",changed:true},{path:"b.js",changed:false}], reviewer:"Sofía <html>",
  path:"a.js",diff:"--- a/a.js\n+++ b/a.js\n@@ -4,1 +4,2 @@\n-hello\n+hola\n+fin\n",content:"hola\nfin\n",
  tests:[{name:"<svg>",status:"passed",duration_ms:25},{name:"análisis",status:"unknown"}]};
"""
        test_ui_auto.WorkInterface.run_ui(self, code.decode() + fixture + checks)

    def test_patch_line_numbers_per_file_counts_and_markup_escaping(self):
        self.run_ui(r"""
const full = sample.diff + "diff --git a/c.js b/c.js\n--- a/c.js\n+++ b/c.js\n@@ -1 +1 @@\n+extra\n";
assert.deepEqual(changeStats(full, "a.js"), {added:2, removed:1});
assert.deepEqual(changeStats(full, "c.js"), {added:1, removed:0});
assert.deepEqual(changeStats(full), {added:3, removed:1});
const rows = changeLines(sample.diff, true);
assert.deepEqual(rows.slice(1).map(r => [r.number,r.sign]), [[4,"-"],[4,"+"],[5,"+"]]);
assert.match(changeSyntax('const name = "<img onerror=alert(1)>";'), /&lt;img/);
assert.doesNotMatch(changeSyntax('"<script>"'), /<script/);
assert.match(changesTestSummary(sample.tests), /1 de 2/);
assert.match(changesTestSummary(sample.tests), /25 ms/);
assert.doesNotMatch(changesTestSummary(sample.tests), /<svg>/);
assert.doesNotMatch(changesTestSummary([]), /passed/);
assert.match(changesTestSummary([{name:"compilación",status:"unknown"}]), /Sin confirmar/);
assert.match(changesTestSummary([{name:"caso",status:"failed"}]), /Fallida/);
""")

    def test_refresh_retains_selection_and_pinned_commit_then_follows_latest(self):
        self.run_ui(r"""
let calls=[];
api = async path => {
  const q = new URL(path, "http://localhost").searchParams;
  calls.push(q);
  return {...sample,sha:q.get("pin_sha") || room.review_target.revision,path:q.get("path")||"a.js"};
};
await renderChanges(room);
assert.match(get("detailsChanges").innerHTML,/Sofía &lt;html&gt;/);
assert.match(get("changeLines").innerHTML,/hello/);
get("toggleChangeMode").onclick();
assert.doesNotMatch(get("changeLines").innerHTML,/hello/);
get("changeCode").scrollTop = 42;
await renderChanges({...room,live:{active:true}});
assert.equal(get("changeCode").scrollTop,42);
assert.equal(calls.length,1);
await openChangeFile("b.js",sample.base);
assert.equal(S.detailView,"changes");
assert.equal(get("detailsChanges").hidden,false);
assert.equal(calls.length,2);
assert.equal(calls.at(-1).get("pin_sha"),sample.base);
assert.equal(calls.at(-1).get("path"),"b.js");
room.review_target.revision = "c".repeat(40);
await renderChanges(room);
assert.equal(calls.length,2);
await get("latestChanges").onclick();
assert.equal(calls.length,3);
assert.equal(calls.at(-1).has("pin_sha"),false);
get("seeCommit").onclick();
assert.match(get("viewerContent").textContent,/cccccccc/);
""")

    def test_file_navigation_bounded_render_and_protected_content(self):
        self.run_ui(r"""
api = async path => {
  const file = new URL(path,"http://localhost").searchParams.get("path") || "a.js";
  if (file === "b.js") return {...sample, path:file, diff:"", content:"foo\n".repeat(501)};
  return {...sample,truncated:true};
};
await renderChanges(room);
assert.doesNotMatch(get("detailsChanges").innerHTML,/change-counts/);
assert.match(get("changeLines").innerHTML,/Se muestra una parte/);
await get("nextChangeFile").onclick();
assert.equal(get("toggleChangeMode").hidden,true);
assert.equal(get("moreChangeLines").hidden,false);
get("moreChangeLines").onclick();
assert.equal(get("moreChangeLines").hidden,true);
assert.equal(get("changeLines").innerHTML.match(/<code>foo/g).length,501);
await get("previousChangeFile").onclick();
assert.match(get("changeLines").innerHTML,/hello/);
api = async () => ({...sample,path:"",diff:"",content:"",detail:"Archivo protegido."});
await loadChanges(room,"oculto");
assert.match(get("detailsChanges").innerHTML,/Elige un archivo/);
assert.match(get("changeLines").innerHTML,/Archivo protegido/);
""")

    def test_room_switch_and_stale_or_failed_requests(self):
        self.run_ui(r"""
let resolveOld;
api = () => new Promise(resolve => resolveOld=resolve);
const pending = renderChanges(room);
const next = S.room = {...room,id:"other"};
api = async () => ({...sample,path:"other.js",files:[{path:"other.js",changed:true}]});
await renderChanges(next);
resolveOld(sample);
await pending;
assert.match(get("detailsChanges").innerHTML,/other.js/);
assert.doesNotMatch(get("detailsChanges").innerHTML,/a\.js/);
await loadChanges(next,"a.js",sample.base);
assert.match(get("detailsChanges").innerHTML,/versión recibida/);
api = async () => { throw new Error("<svg>"); };
await get("resetChanges").onclick();
assert.match(get("detailsChanges").innerHTML,/&lt;svg&gt;/);
api = async () => sample;
await get("retryChanges").onclick();
assert.match(get("detailsChanges").innerHTML,/a\.js/);
api = () => new Promise(resolve => resolveOld=resolve);
const hidden = loadChanges(next);
S.room = room;
resolveOld(sample);
await hidden;
assert.equal(S.changes,null);
S.room = next;
api = async () => sample;
await renderChanges(next);
assert.match(get("detailsChanges").innerHTML,/a\.js/);
""")
