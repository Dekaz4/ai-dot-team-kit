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
