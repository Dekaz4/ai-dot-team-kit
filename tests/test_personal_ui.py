"""Exercise the personal Dot dialog without a browser, a ChatGPT login or provider calls."""
import json
import re
import shutil
import subprocess
import unittest

from dotchat.personal_ui import DOT_HTML, DOT_JS


@unittest.skipUnless(shutil.which("node"), "El diálogo requiere Node para estas pruebas")
class PersonalDialog(unittest.TestCase):
    def run_dialog(self, assertions):
        ids = re.findall(r' id="([^"]+)"', DOT_HTML)
        self.assertEqual(len(ids), len(set(ids)))
        script = "const ids=" + json.dumps(ids) + r""";
const assert = require("node:assert/strict");
const nodes = new Map(ids.map(id => [id, {id, dataset:{}, value:"", hidden:false,
  focus(){document.activeElement=this}, select(){this.selected=true},
  set innerHTML(_) {throw Error("HTML sin escapar")}}]));
const node = id => {assert(nodes.has(id), id); return nodes.get(id)};
const document = {getElementById:node};
const S = {room:{name:"<img>", id:"a"}};
let visible=false, error="", copied="", calls=[], on=false;
function openModal(id){assert.equal(id,"modalPersonalDot"); visible=true}
function closeModal(id){assert.equal(id,"modalPersonalDot"); visible=false}
function toast(text){error=text}
const clipboard={async writeText(s){copied=s}};
Object.defineProperty(globalThis,"navigator",{value:{clipboard}});
let api = async (path, body) => {
  assert.deepEqual(body,{room_id:"a"});
  calls.push(path);
  if(path.endsWith("/open")) return {ok:true};
  if(path.endsWith("/enable")) on=true;
  if(path.endsWith("/disable")) on=false;
  return {enabled:on, detail:"<svg>", prompt:"<code>"};
};
""" + DOT_JS + "\n(async()=>{\n" + assertions + "\n})().catch(e=>{console.error(e);process.exitCode=1});"
        result = subprocess.run(["node", "-"], input=script.encode(), capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf8", "replace"))

    def test_room_activation_copy_open_and_disconnect(self):
        self.run_dialog(r"""
await openPersonalDot();
assert(visible);
assert.equal(node("dotRoom").textContent,"<img>");
assert.equal(node("dotDetail").textContent,"<svg>");
assert(node("dotGuide").hidden && !node("dotEnable").hidden);
assert.equal(node("dotPrompt").value,"");
assert.deepEqual(calls,["/api/dot/status"]);
await node("dotEnable").onclick();
assert(!node("dotGuide").hidden && node("dotEnable").hidden);
assert(!node("dotDisable").hidden);
assert(node("dotPersist").hidden);
assert.match(node("dotLifetime").textContent,/se desactiva al cerrar/);
assert.equal(node("dotPrompt").value,"<code>");
await node("dotCopy").onclick();
assert.equal(copied,"<code>");
clipboard.writeText=async()=>{throw Error("unavailable")};
await node("dotCopy").onclick();
assert(node("dotPrompt").selected);
await node("dotOpen").onclick();
await node("dotRefresh").onclick();
await node("dotDisable").onclick();
assert(node("dotGuide").hidden && node("dotDisable").hidden);
assert.equal(node("dotPrompt").value,"");
assert.deepEqual(calls,["/api/dot/status","/api/dot/enable","/api/dot/open","/api/dot/status","/api/dot/disable"]);
node("dotClose").onclick();
assert(!visible);
""")

    def test_permanent_handoff_is_explicit_scoped_and_revocable(self):
        self.run_dialog(r"""
let persistent=false, supported=false;
api=async (path,body)=>{
  assert.deepEqual(body,{room_id:"a"});
  calls.push(path);
  if(path.endsWith("/enable")) on=true;
  if(path.endsWith("/persist")) persistent=true;
  if(path.endsWith("/disable")) on=persistent=false;
  return {enabled:on,persistent,can_persist:supported,prompt:persistent?"permanente":"temporal"};
};
await openPersonalDot();
assert(node("dotMode").hidden && node("dotPersist").hidden);
await node("dotEnable").onclick();
assert(node("dotPersist").hidden && !node("dotMode").hidden);
await node("dotPersist").onclick();
assert.equal(calls.length,2);
supported=true;
await node("dotRefresh").onclick();
assert(!node("dotPersist").hidden);
assert.equal(node("dotState").textContent,"Canal activo");
await Promise.all([node("dotPersist").onclick(),node("dotPersist").onclick()]);
assert.equal(calls.filter(path=>path.endsWith("/persist")).length,1);
assert.equal(node("dotState").textContent,"Canal permanente");
assert.match(node("dotLifetime").textContent,/ventana cerrada/);
assert.match(node("dotLifetime").textContent,/no consume API/);
assert.match(node("dotLifetime").textContent,/revoca/);
assert(node("dotPersist").hidden && !node("dotDisable").hidden);
await node("dotCopy").onclick();
assert.equal(copied,"permanente");
node("dotClose").onclick();
await openPersonalDot();
assert.equal(node("dotState").textContent,"Canal permanente");
await node("dotDisable").onclick();
assert(!persistent && !on);
assert(node("dotPersist").hidden && node("dotMode").hidden);
assert.equal(node("dotState").textContent,"Canal inactivo");
assert.equal(node("dotPrompt").value,"");
""")

    def test_persist_error_does_not_expose_old_instructions_or_retry_writes(self):
        self.run_dialog(r"""
api=async path=>{
  calls.push(path);
  if(path.endsWith("/persist")) throw Error("No se pudo guardar");
  return {enabled:true,persistent:false,can_persist:true,prompt:"temporal"};
};
await openPersonalDot();
await node("dotPersist").onclick();
assert.equal(node("dotState").textContent,"Estado sin confirmar");
assert.equal(node("dotPrompt").value,"");
assert(node("dotGuide").hidden && node("dotPersist").hidden);
assert(!node("dotDisable").hidden);
await node("dotRefresh").onclick();
assert.deepEqual(calls,["/api/dot/status","/api/dot/persist","/api/dot/status"]);
assert(!node("dotPersist").hidden);
""")

    def test_busy_and_out_of_order_responses_are_scoped_to_dialog_and_room(self):
        self.run_dialog(r"""
let finish; api=(path,body)=>new Promise(resolve=>{calls.push(body.room_id); finish=resolve});
const old=openPersonalDot();
assert(node("dotEnable").disabled);
await node("dotEnable").onclick();
assert.deepEqual(calls,["a"]);
const first=finish;
node("dotClose").onclick();
S.room={id:"b",name:"B"};
const latest=openPersonalDot();
finish({enabled:true,prompt:"b"});
await latest;
first({enabled:true,prompt:"a"});
await old;
assert.equal(node("dotPrompt").value,"b");
assert.equal(node("dotRoom").textContent,"B");
S.room={id:"c",name:"C"};
await node("dotDisable").onclick();
assert.deepEqual(calls,["a","b"]);
assert(!visible && error);
assert.equal(node("dotPrompt").value,"");
""")

    def test_retry_after_failed_status_never_enables_channel(self):
        self.run_dialog(r"""
const ok=api;
api=async()=>{throw Error("<error>")};
await openPersonalDot();
assert(node("dotEnable").hidden && !node("dotRefresh").disabled);
assert.equal(node("dotNotice").textContent,"<error>");
api=ok;
await node("dotRefresh").onclick();
assert(!node("dotEnable").hidden);
assert.deepEqual(calls,["/api/dot/status"]);
S.room=null;
await openPersonalDot();
assert.match(error,/Selecciona/);
assert.deepEqual(calls,["/api/dot/status"]);
""")
