import re
import shutil
import unittest
from html.parser import HTMLParser

from dotchat.web_assets import render_html, static_resource

if __package__:
    from . import test_ui_auto
else:
    import test_ui_auto


class StudioLayout(unittest.TestCase):
    run_ui = test_ui_auto.WorkInterface.run_ui

    def setUp(self):
        self.tags = []
        parser = HTMLParser()
        parser.handle_starttag = lambda tag, attrs: self.tags.append((tag, dict(attrs)))
        parser.feed(render_html("layout-test"))
        parser.close()

    def test_unique_ids_and_panel_controls(self):
        nodes = {}
        for tag, attrs in self.tags:
            if "id" in attrs:
                self.assertNotIn(attrs["id"], nodes)
                nodes[attrs["id"]] = (tag, attrs)
        for key in ("btnConsultCode", "providerSwitch", "btnRoomGitHub", "btnToggleDrawer",
                    "btnSend", "btnTeamAnalysis", "btnStopResume", "btnFinishRelease"):
            self.assertEqual(nodes[key][0], "button", key)
        for tab in ("Changes", "Preview", "Activity", "Team"):
            tag, attrs = nodes["show" + tab]
            self.assertEqual(tag, "button")
            self.assertEqual(attrs["aria-controls"], "details" + tab)
            self.assertIn(attrs["aria-controls"], nodes)
        self.assertEqual(nodes["paneSplitter"][1]["role"], "separator")
        self.assertTrue({"appearanceMount", "pipelineRail", "feedInner", "infoDrawer"} <= nodes.keys())

    def test_styles_scripts_and_icon_references_resolve(self):
        symbols = {attrs["id"] for tag, attrs in self.tags if tag == "symbol"}
        refs = {attrs["href"][1:] for tag, attrs in self.tags if tag == "use"}
        assets = [attrs.get("src") or attrs["href"] for tag, attrs in self.tags
                  if (tag == "script" and "src" in attrs) or attrs.get("rel") == "stylesheet"]
        for module in ("workspace", "robots", "changes", "appearance"):
            self.assertIn(f"/static/{module}.js", assets)
            self.assertIn(f"/static/{module}.css", assets)
        self.assertIn("/static/studio.css", assets)
        self.assertIn("/static/conversation.css", assets)
        for path in assets:
            with self.subTest(asset=path):
                mime, content = static_resource(path)
                self.assertTrue(content.strip())
                self.assertEqual(mime.split(";")[0], "text/css" if path.endswith(".css") else "text/javascript")
                if path.endswith(".js"):
                    # Include conditional icon selections and the test-result icon map.
                    for expr in re.findall(r"\b(?:icon\([^)]*\)|const (?:symbol|icons) = [^;]+)", content.decode()):
                        refs.update("i-" + name for name in re.findall(r"""["']([\w-]+)["']""", expr))
        self.assertFalse(refs - symbols, refs - symbols)

    @unittest.skipUnless(shutil.which("node"), "La comprobación de la interfaz requiere Node")
    def test_pipeline_resets_after_delivery_and_tracks_the_new_task(self):
        self.run_ui(r"""
const rail = document.getElementById("pipelineRail");
updatePipelineRail(testRoom);
assert.equal(rail.hidden, true);
const previous = {version_timeline:[{sha:"a".repeat(40)}], last_delivery:{path:"app.js"}};
function check(state, expected) {
  updatePipelineRail({engine:"paperclip", paperclip:{...previous, ...state}});
  assert.equal(rail.hidden, false);
  const steps = [...rail.innerHTML.matchAll(/class="rail-step(?: (\w+))?"/g)].map(m=>m[1] || "");
  assert.deepEqual(steps, expected);
  assert.equal((rail.innerHTML.match(/aria-current="step"/g) || []).length, +expected.includes("active"));
}
check({}, ["done","done","done","done"]);
check({proposal:{title:"Nueva tarea"}}, ["active","","",""]);
check({active_execution:{phase:"execute"}}, ["done","active","",""]);
check({active_execution:{phase:"verify"}}, ["done","done","active",""]);
check({active_execution:{phase:"close"}}, ["done","done","done","active"]);
check({duel:{state:"ready"}}, ["done","done","active",""]);
assert.match(rail.innerHTML, /openDuelSandbox/);
""")
