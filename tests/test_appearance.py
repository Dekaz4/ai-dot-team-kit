"""Exercise the desktop preferences across a restart and both live splitters."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from dotchat.store import StoreDB
from dotchat.web_assets import static_resource


class AppearanceTests(unittest.TestCase):
    def test_sizes_survive_reopening_the_desktop_and_theme_is_an_explicit_choice(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        prefs = {"scale": 85, "chat": 17, "code": 14, "avatar": 40, "split": 46, "tests": 27}
        db = StoreDB(path)
        try:
            db.set_prefs(appearance=prefs)
            self.assertNotIn("workspace_theme_selected", db.get_prefs())
            db.set_prefs(theme="dark")
            db.set_prefs(appearance={"scale": 95})
        finally:
            db.close()
        db = StoreDB(path)
        self.addCleanup(db.close)
        self.assertEqual(db.get_prefs()["appearance"], {**prefs, "scale": 95})
        self.assertTrue(db.get_prefs()["workspace_theme_selected"])
        self.assertEqual(db.get_prefs()["theme"], "dark")

    def test_invalid_visual_settings_do_not_change_any_preferences(self):
        db = StoreDB(Path(self.enterContext(TemporaryDirectory())))
        self.addCleanup(db.close)
        expected = db.set_prefs(appearance={"scale": 100})
        for payload in [None, [], {"x": 1}, {"scale": 200}, {"chat": 0}, {"code": 24},
                        {"avatar": True}, {"tests": "50"}, {"split": 22.5}]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                db.set_prefs(appearance=payload, theme="dark")
            self.assertEqual(db.get_prefs(), expected)

    @unittest.skipUnless(shutil.which("node"), "Requiere Node")
    def test_appearance_keyboard_drag_and_reset(self):
        _, source = static_resource("/static/appearance.js")
        fixture = r"""
const assert = require("node:assert/strict");
const window = {innerWidth: 1400, addEventListener() {}};
const events = {}, nodes = new Map(), css = {};
function emit(type, e={}) {
  for (const f of events[type] || []) f({type, preventDefault() {}, ...e});
}
const localStorage = {getItem: () => "invalid", setItem() {}};
const getComputedStyle = () => ({getPropertyValue: () => ""});
const icon = () => "";
const writes = [];
async function api(url, data) {
  assert.equal(url, "/api/prefs");
  writes.push(data.appearance);
}
const box = {left: 80, bottom: 640, height: 600, width: 600, right: 1280};
const document = {
  documentElement: {style: {setProperty(k,v) { css[k] = v; }}},
  addEventListener(type, cb) { (events[type] ||= []).push(cb); },
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, {
      id, hidden:true, offsetWidth:320, parentElement:{},
      style:{setProperty() {}}, classList:{add(){},remove(){}},
      closest(){return this;}, contains(){return false;}, focus(){}, setPointerCapture(){},
      setAttribute(k,v) { this[k] = v; }, getBoundingClientRect() { return box; }
    });
    return nodes.get(id);
  }
};
const el = document.getElementById;
"""
        checks = r"""
(async () => {
  emit("DOMContentLoaded");
  assert.equal(css["--ui-scale"], .9);
  window.restoreAppearance({scale:105, split:50, tests:45, code:17});
  assert.equal(css["--code-size"], "17px");
  assert.equal(css["--ui-scale"], 1.05);
  assert.equal(css["--chat-width"], .5);
  el("appearanceButton").onclick();
  assert.equal(el("appearancePanel").hidden, false);
  el("appearanceMore").onclick();
  await Promise.resolve();
  assert.equal(css["--ui-scale"], 1.1);
  const field = el("appearance-avatar");
  field.valueAsNumber = 55;
  field.oninput();
  await field.onchange();
  assert.equal(writes.at(-1).avatar, 55);
  emit("keydown",{target:el("paneSplitter"), key:"ArrowLeft"});
  emit("keydown",{target:el("testSplitter"), key:"ArrowUp", shiftKey:true});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(writes.at(-1).split, 49);
  assert.equal(writes.at(-1).tests, 50);
  const pointer = {pointerId:6, button:0, target:el("paneSplitter")};
  emit("pointerdown",pointer);
  emit("pointermove",{...pointer, clientX:800});
  assert.equal(css["--chat-width"], .6);
  emit("pointercancel",pointer);
  assert.equal(css["--chat-width"], .49);
  emit("pointerdown",{...pointer, target:el("testSplitter")});
  emit("pointermove",{...pointer, clientY:400});
  emit("pointerup",pointer);
  await Promise.resolve();
  assert.equal(writes.at(-1).tests, 40);
  el("appearanceReset").onclick();
  await Promise.resolve();
  assert.deepEqual(writes.at(-1), {scale:90, chat:16, code:15, avatar:42, split:42, tests:30});
})().catch(err=>{console.error(err); process.exitCode = 1;});
"""
        result = subprocess.run(["node", "-"], input=fixture.encode() + source + checks.encode(),
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf8", "replace"))
