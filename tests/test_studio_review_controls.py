"""Exercise the actual Studio controls without making network or provider requests."""
from pathlib import Path
import shutil
import subprocess
import unittest


class StudioReviewControls(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is required for Studio controls")
    def test_pinned_revision_wait_and_exact_checkout_switch(self):
        js = Path(__file__).resolve().parents[1] / "dotchat" / "static" / "workspace.js"
        script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const elements = new Map();
function el(id) {
  if (!elements.has(id)) elements.set(id, {});
  return elements.get(id);
}
const room = {id:"old", engine:"paperclip", paperclip:{}, review_target:{
  path:"C:/work/<studio>", branch:"main", revision:"a".repeat(40),
  application_path:"C:/app", application_revision:"b".repeat(40), matches_application:false}};
const calls = [];
const ctx = vm.createContext({room, calls, document:{getElementById:el, querySelector:()=>({content:""}),
  addEventListener(){}}, __DOTCHAT_THEME_NAMES__:{}});
const run = source => vm.runInContext(source, ctx);
run(fs.readFileSync(process.argv[1], "utf8"));
run("S.room = room; renderReviewControls(room)");
assert.match(el("reviewTarget").innerHTML, /&lt;studio&gt;.*main.*aaaaaaaaaa/);
assert.match(el("reviewApplication").innerHTML, /C:\/app.*bbbbbbbbbb/);
assert.equal(el("btnOpenApplicationRoom").hidden, false);
const pending = room.paperclip.pending_review = {id:"review-1", revision:"c".repeat(40), state:"rate_limited", retry_at:200};
assert.equal(run("reviewAction(room, 199).disabled"), true);
assert.equal(run("reviewAction(room, 200).disabled"), false);
run("renderReviewControls(room)");
assert.equal(el("consultLabel").textContent, "Retomar revisión");
assert.match(el("reviewTarget").innerHTML, /cccccccccc/);
pending.state = "uncertain";
assert.equal(run("reviewAction(room).disabled"), true);
pending.state = "incomplete";
assert.equal(run("reviewAction(room).label"), "Buscar mejoras");
assert.equal(run("reviewAction(room).id"), null);
assert.match(run("reviewAction(room).detail"), /agotó/);
pending.state = "stale";
assert.equal(run("reviewAction(room).id"), null);
run("renderReviewControls(room)");
assert.match(el("reviewTarget").innerHTML, /aaaaaaaaaa/);
(async () => {
  run("toast=()=>{}; updateRoomHeader=renderDrawer=renderSidebar=renderRoom=()=>{}; api=async(url,body)=>{calls.push(body);return {room,rooms:[]}};");
  pending.state = "uncertain";
  await run("doConsult('search')");
  assert.equal(calls.length, 0);
  room.blocked = true;
  for (const mode of ["team", "inspect", "search"]) await run("doConsult('" + mode + "')");
  assert.equal(calls.length, 0);
  room.blocked = false;
  pending.state = "ready";
  await run("doConsult('search')");
  assert.equal(calls.pop().pending_review_id, "review-1");
  pending.state = "incomplete";
  await run("doConsult('search')");
  assert.equal(Object.hasOwn(calls.pop(), "pending_review_id"), false);
  run("api=async (url,body) => {calls.push([url,body.path,body.project_name]); return {active_room:{id:'app',review_target:{matches_application:true}}}}; switchRoom=async id=>calls.push(id);");
  await run("openApplicationRoom()");
  assert.equal(JSON.stringify(calls), JSON.stringify([["/api/projects/link","C:/app","Dot Chat"],"app"]));
  room.review_target.matches_application = true;
  room.review_target.path = room.review_target.application_path;
  run("renderReviewControls(room)");
  assert.equal(el("btnOpenApplicationRoom").hidden, true);
  assert.equal(el("reviewApplication").hidden, false);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
        result = subprocess.run([shutil.which("node"), "-e", script, str(js)],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
