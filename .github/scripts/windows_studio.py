"""Exercise the actual Windows launcher, browser assets, SQLite and preview together."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo
from dotchat.store import StoreDB
from dotchat.gitops import git


def launch_shortcut(home, repo, shortcut):
    env = dict(os.environ, STUDIO_SHORTCUT=str(shortcut), STUDIO_PYTHON=sys.executable,
               STUDIO_ROOT=str(ROOT), STUDIO_ARGS=subprocess.list2cmdline(
                   ["-B", str(ROOT / "Chat.pyw"), "--data", str(home), "--repo", str(repo), "--no-browser"]))
    script = """
    $ErrorActionPreference = 'Stop'
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:STUDIO_SHORTCUT)
    $link.TargetPath = $env:STUDIO_PYTHON
    $link.Arguments = $env:STUDIO_ARGS
    $link.WorkingDirectory = $env:STUDIO_ROOT
    $link.WindowStyle = 7
    $link.Save()
    if ($env:DOTCHAT_STUDIO_RESOLVE_LINK -eq '1') {
        $saved = (New-Object -ComObject WScript.Shell).CreateShortcut($env:STUDIO_SHORTCUT)
        @{target=$saved.TargetPath; arguments=$saved.Arguments; directory=$saved.WorkingDirectory} | ConvertTo-Json
    } else {
        Start-Process -FilePath $env:STUDIO_SHORTCUT -WindowStyle Hidden -Wait
    }
    """
    shell = shutil.which("pwsh") or "powershell"
    launch = [shell, "-NonInteractive", "-NoProfile", "-Command", script]
    if env.get("DOTCHAT_STUDIO_RESOLVE_LINK") == "1":
        saved = subprocess.run(launch, env=env, capture_output=True, check=True, timeout=20)
        link = json.loads(saved.stdout)
        command = subprocess.list2cmdline([link["target"]]) + " " + link["arguments"]
        child = subprocess.Popen(command, cwd=link["directory"], creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        # Keep the PowerShell launcher attached until the shortcut target exits.
        child = subprocess.Popen(launch, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(f"Launcher exited before Studio started (exit {child.returncode})")
        try:
            return json.loads((home / "session.json").read_text())["url"], child
        except (FileNotFoundError, json.JSONDecodeError):
            time.sleep(0.1)
    if child.poll() is None:
        child.terminate()
        child.wait(timeout=10)
    raise RuntimeError("The shortcut did not start Dot Chat")


def exercise(tmp, paperclip, hermes):
    home, repo = tmp / "private", tmp / "repo"
    _init_git_repo(repo)
    (repo / "index.html").write_text("<h1>Prueba de vista previa</h1>", encoding="utf-8")
    git(repo, "add", "index.html")
    git(repo, "commit", "-m", "Fixture for the Studio preview")
    db = StoreDB(home)
    try:
        room = db.register_or_adopt(repo, project_name="Prueba de Studio", attach_starter_team=True)
        db.set_api_key("paperclip", "", custom_url=paperclip.url)
        db.set_api_key("hermes", hermes.api_key, custom_url=hermes.url)
        room.set_engine("paperclip", {"base_url": paperclip.url, "hermes_url": hermes.url})
        room.human("Comprobación de Studio")
    finally:
        db.close()
    url, child = launch_shortcut(home, repo, tmp / "Abrir-Dot-Chat.lnk")
    try:
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(url, wait_until="domcontentloaded")
            expect(page.locator(".chat-item.active")).to_contain_text("Prueba de Studio")
            expect(page.locator("#composerWrap")).to_be_visible()
            if not page.locator("#showPreview").is_visible():
                page.locator("#btnToggleDrawer").click()
            page.locator("#showPreview").click()
            expect(page.frame_locator("#previewFrame").get_by_role("heading")).to_have_text("Prueba de vista previa")
            assert not errors, errors
            browser.close()
    finally:
        session = urlsplit(url)
        token = parse_qs(session.query)["token"][0]
        req = urllib.request.Request(f"http://{session.netloc}/api/shutdown", data=b"{}",
                                     headers={"X-DotChat-Token": token})
        with urllib.request.urlopen(req, timeout=5) as response:
            assert response.status == 200
        # Studio deletes session.json before closing SQLite. Wait for the process
        # before TemporaryDirectory tries to remove the open database on Windows.
        if child.wait(timeout=20) != 0:
            raise RuntimeError(f"Studio launcher failed (exit {child.returncode})")
        assert not (home / "session.json").exists(), "Studio left a stale session"


if __name__ == "__main__":
    paperclip, hermes = MockPaperclipServer(), MockHermesServer()
    try:
        with tempfile.TemporaryDirectory() as work:
            exercise(Path(work), paperclip, hermes)
    finally:
        hermes.close()
        paperclip.close()
