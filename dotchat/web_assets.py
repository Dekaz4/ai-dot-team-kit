"""Dot Chat project workspace, served entirely by the local desktop backend."""
import json

from .github_ui import GITHUB_CSS, GITHUB_HTML, GITHUB_JS
from .personal_ui import DOT_CSS, DOT_HTML, DOT_JS


_THEME_LABELS = {
    "pastel": "Claro",
    "telegram": "Telegram",
    "dark": "Oscuro",
}


def render_html(session_token, theme="pastel"):
    theme_key = theme if theme in _THEME_LABELS else "pastel"
    return (
        HTML_TEMPLATE
        .replace("__DOTCHAT_TOKEN__", session_token)
        .replace("__DOTCHAT_THEME__", theme_key)
        .replace("__DOTCHAT_THEME_LABEL__", _THEME_LABELS[theme_key])
    )


HTML_TEMPLATE = r"""<!doctype html>
<html lang="es" data-theme="__DOTCHAT_THEME__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dot Chat · Espacio de proyecto</title>
<style>
:root, [data-theme="pastel"] {
  --bg-app: #f5f6fa;
  --sidebar-bg: #fafbfe;
  --sidebar-hover: #f0f2f8;
  --sidebar-active: #ebedfc;
  --header-bg: #ffffff;
  --header-ink: #161c31;
  --header-sub: #606a80;
  --chat-bg: #f5f6fa;
  --bubble-in: #ffffff;
  --bubble-in-ink: #242c42;
  --bubble-out: #4946bf;
  --bubble-out-ink: #ffffff;
  --composer-bg: #ffffff;
  --input-bg: #f4f5f9;
  --send-btn: #4f46d3;
  --accent: #4540b5;
  --accent-soft: #ededff;
  --accent-pink: #5350ca;
  --online: #24845f;
  --check-read: #3d62bd;
  --ink: #161c31;
  --muted: #606a80;
  --border: #e1e4ed;
  --card-bg: #ffffff;
  --shadow-bubble: 0 1px 3px rgba(31, 39, 66, 0.04);
  --shadow-modal: 0 16px 48px rgba(24, 29, 52, 0.18);
}

[data-theme="telegram"] {
  --bg-app: #e7eef5;
  --sidebar-bg: #ffffff;
  --sidebar-hover: #f1f6fb;
  --sidebar-active: linear-gradient(135deg, #e0f2fe 0%, #dbeafe 100%);
  --header-bg: linear-gradient(135deg, #38bdf8 0%, #2563eb 100%);
  --header-ink: #ffffff;
  --header-sub: rgba(255, 255, 255, 0.88);
  --chat-bg: #dbeafe;
  --bubble-in: #ffffff;
  --bubble-in-ink: #0f172a;
  --bubble-out: linear-gradient(135deg, #2563eb 0%, #0ea5e9 100%);
  --bubble-out-ink: #ffffff;
  --composer-bg: rgba(255, 255, 255, 0.96);
  --input-bg: #f1f5f9;
  --send-btn: linear-gradient(135deg, #2563eb 0%, #06b6d4 100%);
  --accent: #0284c7;
  --accent-soft: #e0f2fe;
  --accent-pink: #0ea5e9;
  --online: #4ade80;
  --check-read: #0284c7;
  --ink: #0f172a;
  --muted: #64748b;
  --border: rgba(15, 23, 42, 0.1);
  --card-bg: #ffffff;
  --shadow-bubble: 0 2px 10px rgba(15, 23, 42, 0.07);
  --shadow-modal: 0 20px 55px rgba(15, 23, 42, 0.24);
}

[data-theme="dark"] {
  --bg-app: #0d101b;
  --sidebar-bg: #151929;
  --sidebar-hover: #1d2237;
  --sidebar-active: #2c2d50;
  --header-bg: #191e30;
  --header-ink: #f8fafc;
  --header-sub: #cbd5e1;
  --chat-bg: #101320;
  --bubble-in: #1e2336;
  --bubble-in-ink: #f1f5f9;
  --bubble-out: #453e86;
  --bubble-out-ink: #ffffff;
  --composer-bg: rgba(21, 25, 41, 0.95);
  --input-bg: #232940;
  --send-btn: #6258cc;
  --accent: #a78bfa;
  --accent-soft: rgba(167, 139, 250, 0.16);
  --accent-pink: #f472b6;
  --online: #22c55e;
  --check-read: #38bdf8;
  --ink: #f1f5f9;
  --muted: #94a3b8;
  --border: rgba(255, 255, 255, 0.09);
  --card-bg: #191e30;
  --shadow-bubble: 0 4px 16px rgba(0, 0, 0, 0.28);
  --shadow-modal: 0 24px 65px rgba(0, 0, 0, 0.6);
}

* { box-sizing: border-box; }
html, body {
  margin: 0; padding: 0; height: 100%; overflow: hidden;
  font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, sans-serif;
  background: var(--bg-app); color: var(--ink);
  -webkit-font-smoothing: antialiased;
}

button, input, select, textarea { font-family: inherit; }
.ui-icon { width: 16px; height: 16px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
.icon-defs { position: absolute; width: 0; height: 0; overflow: hidden; }
[hidden] { display: none !important; }

/* Sleek Modern Scrollbars */
::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: rgba(139, 92, 246, 0.24); border-radius: 999px; }
::-webkit-scrollbar-thumb:hover { background: rgba(139, 92, 246, 0.42); }

/* Main 3-Pane Responsive Layout */
.app-shell {
  display: flex; height: 100vh; width: 100vw; overflow: hidden;
}

/* Project navigation */
.sidebar {
  width: clamp(196px, 20.5vw, 264px); flex-shrink: 0; background: var(--sidebar-bg);
  border-right: 1px solid var(--border);
  display: flex; flex-direction: column; z-index: 10;
}
.sidebar-top {
  padding: 18px 14px 8px;
}
.brand-row {
  display: flex; align-items: center; justify-content: space-between; margin-bottom: 18px;
}
.brand-title {
  display: flex; align-items: center; gap: 9px; font-weight: 800; font-size: 18px; letter-spacing: -0.02em;
}
.brand-logo {
  color: var(--accent); display: grid; place-items: center;
}
.brand-logo .ui-icon { width: 24px; height: 24px; }
.top-mini-actions { display: flex; gap: 2px; align-items: center; }
.quiet-btn { display: inline-grid; place-items: center; width: 28px; height: 28px; border: 0; border-radius: 6px; color: var(--muted); background: transparent; cursor: pointer; }
.quiet-btn:hover { color: var(--accent); background: var(--accent-soft); }
.nav-caption { margin: 14px 16px 5px; display: flex; align-items: center; gap: 6px; color: var(--muted); font-size: 10px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; }
.nav-caption span { font-variant-numeric: tabular-nums; }
.icon-pill {
  border: 1px solid var(--border); background: var(--input-bg); color: var(--ink);
  border-radius: 999px; padding: 6px 10px; font-size: 12px; font-weight: 600;
  cursor: pointer; display: inline-flex; align-items: center; gap: 5px;
  transition: transform 0.12s, background 0.15s;
}
.icon-pill:hover { transform: translateY(-1px); filter: brightness(0.97); }
.icon-pill.ok { background: rgba(34, 197, 94, 0.14); color: #15803d; border-color: rgba(34, 197, 94, 0.3); }
[data-theme="dark"] .icon-pill.ok { color: #4ade80; }
.icon-pill.warn { background: rgba(245, 158, 11, 0.16); color: #b45309; border-color: rgba(245, 158, 11, 0.35); }
[data-theme="dark"] .icon-pill.warn { color: #fbbf24; }

.search-box {
  position: relative; display: flex; align-items: center;
}
.search-box input {
  width: 100%; border: 1px solid var(--border); background: var(--input-bg); color: var(--ink);
  border-radius: 8px; padding: 9px 10px 9px 32px; font-size: 12px; outline: none;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.search-box input:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.search-icon { position: absolute; left: 10px; color: var(--muted); pointer-events: none; display: flex; }

.chat-list {
  flex: 1; overflow-y: auto; padding: 4px 6px;
}
.chat-item {
  display: flex; width: 100%; align-items: center; gap: 9px; padding: 11px 8px;
  font: inherit; color: inherit; text-align: left; background: transparent; border: 0; border-left: 3px solid transparent;
  border-radius: 7px; cursor: pointer; transition: background 0.15s; margin-bottom: 2px;
}
.chat-item:hover { background: var(--sidebar-hover); }
.chat-item.active { background: var(--sidebar-active); border-left-color: var(--accent); }
.chat-avatar {
  width: 31px; height: 31px; border-radius: 10px; flex-shrink: 0;
  background: var(--accent-soft); color: var(--accent); font-weight: 700; font-size: 16px;
  display: grid; place-items: center; position: relative;
}
.chat-avatar .dot-online {
  position: absolute; right: 1px; bottom: 1px; width: 12px; height: 12px;
  border-radius: 50%; background: var(--online); border: 2px solid var(--sidebar-bg);
}
.chat-meta { flex: 1; min-width: 0; }
.chat-row1 { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 3px; }
.chat-name { font-weight: 650; font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.chat-time { font-size: 10px; color: var(--muted); flex-shrink: 0; margin-left: 4px; }
.chat-preview {
  display: block; font-size: 11.5px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.chat-preview.typing { color: var(--accent-pink); font-weight: 600; }
.chat-badge {
  display: inline-block; margin-top: 4px; font-size: 10.5px; font-weight: 700;
  padding: 2px 8px; border-radius: 999px; background: var(--accent-soft); color: var(--accent);
}

.sidebar-footer {
  padding: 12px 14px; border-top: 1px solid var(--border);
  display: flex; gap: 8px;
}
.btn-new-project {
  flex: 1; border: none; border-radius: 8px; padding: 11px 14px;
  background: var(--send-btn); color: #fff; font-weight: 700; font-size: 13.5px;
  cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 7px;
  transition: transform 0.12s, filter 0.15s;
}
.btn-new-project:hover { transform: translateY(-1px); filter: brightness(1.03); }
.project-tools { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }
.project-tools button { flex:1 1 auto; min-height:34px; }
#btnGitHub { margin-top: 9px; display: flex; align-items: center; gap: 8px; width: 100%; text-align: left; border: 1px solid var(--border); background: var(--card-bg); color: var(--ink); border-radius: 8px; padding: 8px 10px; font-weight: 600; font-size: 12px; cursor: pointer; }
#btnGitHub:hover { border-color: var(--accent); }
#btnGitHub .nav-arrow { margin-left: auto; color: var(--muted); }

/* Center Conversation Area */
.chat-stage {
  flex: 1; display: flex; flex-direction: column; min-width: 0; position: relative;
  background-color: var(--chat-bg);
}

[data-theme="telegram"] .chat-wallpaper {
  background-image: radial-gradient(rgba(37, 99, 235, 0.08) 1.5px, transparent 1.5px);
  background-size: 26px 26px;
}
[data-theme="dark"] .chat-wallpaper {
  background-image: radial-gradient(rgba(167, 139, 250, 0.08) 1.5px, transparent 1.5px);
  background-size: 28px 28px;
}

/* Project identity and primary actions */
.chat-header {
  background: var(--header-bg); color: var(--header-ink);
  padding: 11px 18px; display: flex; align-items: center; justify-content: space-between;
  gap: 10px; z-index: 6;
}
.header-left {
  display: flex; align-items: center; gap: 10px;
  flex: 1; min-width: 0; overflow: hidden;
}
.project-mark { display: grid; place-items: center; width: 38px; height: 38px; flex: none; background: var(--accent-soft); color: var(--accent); border-radius: 12px; }
.project-mark .ui-icon { width: 21px; height: 21px; }
.avatar-circle {
  width: 40px; height: 40px; border-radius: 50%;
  display: grid; place-items: center; font-size: 18px; font-weight: 700;
  color: #fff; border: 2.5px solid rgba(255, 255, 255, 0.92);
  box-shadow: 0 3px 10px rgba(0, 0, 0, 0.12); flex-shrink: 0;
}
.header-titles { flex: 1; min-width: 0; overflow: hidden; }
.header-name {
  margin: 0; font-size: 17px; font-weight: 700; letter-spacing: -.025em;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.header-status {
  font-size: 12.5px; color: var(--header-sub); display: flex; align-items: center; gap: 6px;
  margin-top: 2px; font-weight: 500; min-width: 0;
}
.header-status #headerSubtitle {
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.repo-line { display: flex; gap: 8px; align-items: center; min-width: 0; margin: 2px 0; font-size: 11px; color: var(--header-sub); }
.repo-line a, .repo-line span { display: inline-flex; align-items: center; gap: 4px; min-width: 0; color: inherit; }
.repo-line a:hover { text-decoration: underline; }
.repo-line a { text-decoration: none; }
.repo-line > span:last-child { flex-shrink: 0; max-width: 44%; }
.repo-line .ui-icon { width: 13px; height: 13px; }
.repo-line b { font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.status-dot { width: 7px; height: 7px; flex-shrink: 0; border-radius: 50%; background: #98a2b4; display: inline-block; }
.status-dot.paused { background: #ef4444; }
.status-dot.typing { background: var(--online); }

.header-actions {
  display: flex; align-items: center; gap: 8px; flex-shrink: 0;
}
.hdr-btn {
  border: 1px solid var(--border); background: var(--input-bg); color: var(--ink);
  border-radius: 8px; padding: 8px 10px;
  font-size: 12.5px; font-weight: 700; cursor: pointer;
  display: inline-flex; align-items: center; gap: 6px;
  transition: background 0.15s, transform 0.1s;
}
.hdr-btn:hover:not(:disabled) { background: var(--accent-soft); transform: translateY(-1px); }
.hdr-btn.icon-only { width: 33px; height: 33px; padding: 0; justify-content: center; }
#btnConsultCode { color: var(--accent); }
.hdr-btn.needs-decision { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
.hdr-btn.danger { background: rgba(239, 68, 68, 0.18); color: #b91c1c; }
[data-theme="dark"] .hdr-btn.danger { color: #fca5a5; }
.hdr-btn.ok { background: rgba(34, 197, 94, 0.14); color: #15803d; border-color: rgba(34, 197, 94, 0.3); }
[data-theme="dark"] .hdr-btn.ok { color: #4ade80; }

/* Quick Agent Mention Bar below header */
.agent-chips-bar {
  display: flex; align-items: center; gap: 6px; padding: 3px 16px 10px; flex: none;
  background: var(--card-bg);
  border-bottom: 1px solid var(--border); overflow-x: auto; z-index: 5;
  scrollbar-width: none;
}
.agent-chips-bar::-webkit-scrollbar { display: none; }
[data-theme="dark"] .agent-chips-bar { background: rgba(21, 25, 41, 0.72); }
.agent-chip {
  border: 1px solid var(--border); background: var(--input-bg); color: var(--ink);
  border-radius: 999px; padding: 3px 9px 3px 5px; font-size: 11.5px; font-weight: 600;
  display: inline-flex; align-items: center; gap: 6px; cursor: pointer; white-space: nowrap;
  transition: transform 0.1s, border-color 0.15s;
}
.agent-chip:hover { border-color: var(--accent); transform: translateY(-1px); }
.agent-chip:first-child .ui-icon { color: var(--accent); }
.chip-av {
  width: 19px; height: 19px; border-radius: 50%; display: grid; place-items: center;
  font-size: 12px; color: #fff;
}
.chip-api-tag {
  font-size: 10px; padding: 1px 6px; border-radius: 999px;
  background: var(--accent-soft); color: var(--accent); font-weight: 700;
}

/* Scrollable Message Feed */
.feed {
  flex: 1; overflow-y: auto; padding: 16px clamp(12px, 1.5vw, 24px);
  display: flex; flex-direction: column; gap: 10px;
}
.feed-inner {
  max-width: 880px; width: 100%; margin: 0 auto;
  display: flex; flex-direction: column; gap: 11px;
}
.feed-day { align-self: center; margin: 3px 0; color: var(--muted); font-size: 11px; font-weight: 600; }
.feed-empty { margin: 32px auto; max-width: 340px; text-align: center; color: var(--muted); font-size: 13px; line-height: 1.5; }
.feed-empty strong { display: block; color: var(--ink); }

/* System Pills (WhatsApp/Telegram style centered subtle pills) */
.sys-pill-row {
  display: flex; justify-content: center; margin: 3px 0;
}
.sys-pill {
  background: rgba(255, 255, 255, 0.78); backdrop-filter: blur(6px);
  color: var(--muted); border: 1px solid var(--border);
  font-size: 11.5px; font-weight: 600; padding: 4px 13px; border-radius: 999px;
  max-width: 82%; text-align: center; box-shadow: 0 1px 4px rgba(0,0,0,0.04);
}
[data-theme="dark"] .sys-pill { background: rgba(30, 35, 54, 0.85); }
.sys-pill.notice {
  background: #fff1f2; color: #be123c; border-color: #fecdd3; font-weight: 700;
}
[data-theme="dark"] .sys-pill.notice { background: rgba(190, 18, 60, 0.22); color: #fda4af; border-color: rgba(244, 63, 94, 0.35); }

/* Chat Bubbles */
.msg-row {
  display: flex; align-items: flex-start; gap: 9px; max-width: 90%;
  animation: fadeUp 0.18s ease-out;
}
@keyframes fadeUp {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: translateY(0); }
}
.msg-row.mine {
  align-self: flex-end; flex-direction: row-reverse;
}
.msg-row.theirs {
  align-self: stretch; max-width: 100%;
}
.msg-avatar {
  width: 36px; height: 36px; border-radius: 50%; flex-shrink: 0;
  display: grid; place-items: center; font-size: 14px; font-weight: 650; color: #fff;
}
.msg-col {
  display: flex; flex-direction: column; min-width: 0; max-width: 100%;
}
.msg-row.theirs .msg-col { flex: 1; }
.bubble {
  padding: 12px 14px 9px; border-radius: 10px; position: relative;
  box-shadow: var(--shadow-bubble); line-height: 1.55; font-size: 14px;
  word-wrap: break-word; overflow-wrap: anywhere;
}
.msg-row.theirs .bubble {
  background: var(--bubble-in); color: var(--bubble-in-ink);
  border: 1px solid var(--border);
}
.msg-row.mine .bubble {
  background: var(--bubble-out); color: var(--bubble-out-ink);
  border-bottom-right-radius: 6px;
}
.msg-row.mine.dekaz-mine .bubble {
  background: linear-gradient(135deg, #0f766e, #0ea5e9);
  color: #fff;
}
.msg-row.mine .sender-name { color: rgba(255, 255, 255, 0.96) !important; }
.msg-row.mine .sender-badge { background: rgba(255, 255, 255, 0.2); color: #fff; }

.bubble-header {
  display: flex; align-items: center; gap: 5px 7px; margin-bottom: 7px; flex-wrap: wrap;
}
.sender-name {
  font-weight: 700; font-size: 13px;
}
.sender-link { border: 0; background: none; padding: 0; color: inherit; font: inherit; cursor: pointer; }
.sender-link:hover { text-decoration: underline; }
.sender-badge {
  font-size: 10.5px; font-weight: 650; padding: 1px 6px; border-radius: 4px;
  background: var(--accent-soft); color: var(--accent);
}
.sender-model {
  font-size: 11px; color: var(--muted); overflow-wrap: anywhere;
}
.bubble-time { font-size: 10.5px; color: var(--muted); margin-left: auto; }
.msg-row.mine .bubble-time, .msg-row.mine .bubble-foot, .msg-row.mine .reply-btn-inline, .msg-row.mine .checks.read { color: var(--bubble-out-ink); }
.msg-row.mine .checks.failed { color: #ffdde6; }

/* Quoted Reply Block inside Bubble (Telegram/WhatsApp swipe-reply style) */
.quote-block {
  border-left: 3px solid var(--accent); background: var(--input-bg);
  padding: 5px 10px; border-radius: 6px 10px 10px 6px; margin-bottom: 7px;
  font-size: 12px; cursor: pointer;
}
.msg-row.mine .quote-block {
  border-left-color: rgba(255, 255, 255, 0.9);
  background: rgba(255, 255, 255, 0.18); color: #fff;
}
.quote-author { font-weight: 700; margin-bottom: 1px; }
.quote-text { opacity: 0.88; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 380px; }

/* Formatted Markdown inside Bubbles */
.bubble-text p { margin: 0 0 7px; }
.bubble-text p:last-child { margin-bottom: 0; }
.bubble-text ul, .bubble-text ol { margin: 5px 0 7px 20px; padding: 0; }
.bubble-text li { margin-bottom: 3px; }
.bubble-text code {
  background: var(--input-bg); padding: 1px 5px; border-radius: 4px;
  font-family: "Cascadia Code", Consolas, monospace; font-size: 12.8px;
}
.msg-row.mine .bubble-text code { background: rgba(255, 255, 255, 0.22); color: #fff; }
.bubble-text pre {
  background: #181825; color: #f8f8f2; padding: 10px 12px; border-radius: 12px;
  overflow-x: auto; font-family: "Cascadia Code", Consolas, monospace; font-size: 12.5px;
  margin: 8px 0;
}
.bubble-text pre code { background: transparent; padding: 0; color: inherit; }
.file-links { display: grid; gap: 4px; margin-top: 8px; }
.file-link { display: flex; align-items: center; gap: 8px; width: 100%; background: var(--input-bg); color: var(--ink); border: 1px solid var(--border); border-radius: 6px; padding: 6px 9px; font-size: 12px; text-align: left; overflow-wrap: anywhere; cursor: pointer; }
.file-link:hover { border-color: var(--accent); }
.mention-highlight { font-weight: 650; color: var(--accent); }
.msg-row.mine .mention-highlight { color: inherit; }

/* Under-Bubble Timestamp, Quick Actions & Read Checkmarks ("Leído ✓✓") */
.bubble-foot {
  display: flex; justify-content: flex-end; align-items: center; gap: 8px; margin-top: 6px;
  font-size: 11px; color: var(--muted);
}
.msg-row.mine .bubble-foot { justify-content: flex-end; }
.checks { font-weight: 700; letter-spacing: -1px; }
.checks.read { color: var(--check-read); }
.checks.failed { color: #ef4444; letter-spacing: 0; }
.reply-btn-inline {
  border: none; background: transparent; color: var(--muted); font-size: 11.5px;
  cursor: pointer; padding: 0 4px; font-weight: 600; opacity: 0.75;
}
.reply-btn-inline:hover { opacity: 1; color: var(--accent); }

/* Typing Animation Dots */
.typing-dots {
  display: inline-flex; align-items: center; gap: 4px; padding: 4px 2px;
}
.typing-dots span {
  width: 7px; height: 7px; border-radius: 50%; background: var(--accent-pink);
  animation: bounce 1.2s infinite ease-in-out;
}
.typing-dots span:nth-child(2) { animation-delay: 0.16s; }
.typing-dots span:nth-child(3) { animation-delay: 0.32s; }
@keyframes bounce {
  0%, 80%, 100% { transform: scale(0.65); opacity: 0.45; }
  40% { transform: scale(1.1); opacity: 1; }
}

/* Rich Inline Cards (Diff Proposal, Inspection Finding, Draft Ready) */
.rich-card {
  align-self: flex-start; max-width: 84%; background: var(--card-bg);
  border: 1px solid var(--border); border-radius: 20px; padding: 14px 16px;
  box-shadow: var(--shadow-bubble); margin: 4px 0 4px 46px;
}
.rich-card-head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  margin-bottom: 8px;
}
.rich-card-title { font-weight: 800; font-size: 13.5px; display: flex; align-items: center; gap: 7px; }
.diff-box {
  background: #161822; color: #e2e8f0; border-radius: 12px; padding: 10px 12px;
  font-family: "Cascadia Code", Consolas, monospace; font-size: 12px;
  max-height: 250px; overflow: auto; margin: 8px 0; white-space: pre;
}
.diff-add { color: #4ade80; }
.diff-del { color: #fb7185; }
.diff-hunk { color: #38bdf8; }
.card-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
.btn-primary {
  border: none; border-radius: 11px; padding: 8px 14px;
  background: var(--send-btn); color: #fff; font-weight: 700; font-size: 12.5px;
  cursor: pointer; box-shadow: 0 3px 10px rgba(139, 92, 246, 0.25);
}
.btn-secondary {
  border: 1px solid var(--border); border-radius: 11px; padding: 8px 13px;
  background: var(--input-bg); color: var(--ink); font-weight: 600; font-size: 12.5px;
  cursor: pointer;
}
button:disabled { opacity: .58; cursor: default; }
button:focus-visible, summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
.work-status { line-height: 1.5; font-size: 13px; overflow-wrap: anywhere; min-width: 0; }
.work-status .rich-card-head { flex-wrap: wrap; }
.work-status .rich-card-title { display: block; }
.work-note { margin: 6px 0; font-size: 12px; color: var(--muted); white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; min-width: 0; }
.work-status summary, .team-profile summary { cursor: pointer; font-weight: 600; color: var(--accent); }
.work-status details, .team-profile { margin: 8px 0; }
.work-status[data-tone="error"] { border-color: #e5a139; }
.work-status[data-tone="approved"] { border-color: #10b981; }
.work-status .diff-box { max-width: 100%; }
.work-status .card-actions button { min-height: 34px; white-space: normal; }
.work-inline { margin-bottom: 8px; }
.detail-head { position: sticky; top: 0; z-index: 1; padding: 14px 16px 0; background: var(--card-bg); border-bottom: 1px solid var(--border); }
.detail-head h2 { margin: 0; font-size: 16px; letter-spacing: -.02em; }
.detail-title, .section-title { display: flex; justify-content: space-between; align-items: center; gap: 6px; }
.detail-title { min-height: 24px; }
.detail-tabs { display: flex; gap: 4px; margin-top: 6px; }
.detail-tabs button { border: 0; border-bottom: 2px solid transparent; background: none; color: var(--muted); padding: 9px 12px; font-size: 12px; font-weight: 600; cursor: pointer; }
.detail-tabs button[aria-pressed="true"] { border-color: var(--accent); color: var(--accent); }
.detail-tabs #btnRoomGitHub { display: flex; align-items: center; gap: 5px; margin-left: auto; color: var(--accent); }
.detail-tabs #btnRoomGitHub:hover { background: var(--accent-soft); }
.team-filter { position: relative; margin-left: auto; }
.team-filter select { position: absolute; inset: 0; width: 100%; opacity: 0; cursor: pointer; }
.team-filter:focus-within { outline: 2px solid var(--accent); }
.team-profile { margin: 0; font-size: 12px; line-height: 1.45; overflow-wrap: anywhere; }
.team-profile summary { color: var(--ink); }
.team-profile .team-role { display: inline; font-size: 10px; padding: 1px 5px; font-weight: 600; background: var(--input-bg); color: var(--ink); border-radius: 4px; }
.team-profile p { margin: 6px 0; }
.team-profile .member-card { display: flex; margin: 0; padding: 7px 2px; gap: 9px; border-radius: 7px; }
.team-profile summary::-webkit-details-marker { display: none; }
.team-profile .avatar-circle { width: 29px; height: 29px; font-size: 13px; border: 0; box-shadow: none; }
.team-profile .member-name { font-size: 12.5px; overflow-wrap: anywhere; flex-wrap: wrap; gap: 2px 5px; }
.agent-facts { display: flex; gap: 1px 6px; flex-wrap: wrap; align-items: baseline; font-size: 10.5px; color: var(--muted); }
.agent-state { display: inline-flex; gap: 4px; align-items: baseline; font-weight: 550; }
.agent-state::before { content: ''; width: 6px; height: 6px; flex: none; border-radius: 50%; background: #98a2b4; }
.agent-state.working::before { background: var(--online); }
.agent-state.waiting::before { background: #be852f; }
.agent-state.error::before { background: #c84559; }
.team-model { font-size: 11px; color: var(--muted); overflow-wrap: anywhere; }
.team-model .ui-icon { height: 11px; width: 11px; margin-right: 3px; vertical-align: -.1em; }
.profile-body { margin: 0 0 6px 12px; padding: 3px 9px 8px; border-left: 2px solid var(--border); }
#btnTeamAnalysis { display: flex; align-items: center; justify-content: center; gap: 7px; width: 100%; margin-top: 8px; padding: 8px; color: var(--accent); }
#teamAnalysisHelp { line-height: 1.5; margin-bottom: 0; }
.review-options { display: grid; gap: 9px; margin-top: 10px; }
.review-option { padding: 9px 11px; border-radius: 12px; background: var(--input-bg); min-width: 0; }
.review-option strong { display: block; margin: 4px 0; line-height: 1.4; overflow-wrap: anywhere; }
.review-option small { font-size: 11.5px; color: var(--muted); }
.review-option .review-priority { color: var(--accent); font-weight: 700; }
.review-option code { display: block; overflow-wrap: anywhere; font-size: 11.5px; }
#delegationHint { color: var(--accent); font-weight: 600; margin: 0 0 8px; }
#agAssignment {
  border-radius: 14px; padding: 12px 14px; margin-bottom: 16px; background: var(--accent-soft);
  line-height: 1.45; font-size: 13px; overflow-wrap: anywhere;
}
#agAssignment .ag-role { display: flex; align-items: center; gap: 6px 12px; flex-wrap: wrap; justify-content: space-between; }
#agAssignment .ag-connection { font-weight: 600; font-size: 12px; background: var(--card-bg); padding: 3px 9px; border-radius: 12px; }
#agAssignment .ag-specialty { margin-top: 4px; font-size: 12px; }
#modalAgent .field { min-width: 0; }
#modalAgent .modal-head h2 { overflow-wrap: anywhere; }
#modalAgent .modal-close { flex-shrink: 0; }
#agInstructions { line-height: 1.5; resize: vertical; min-height: 90px; }
.team-now { color: var(--accent); font-weight: 700; font-size: 11.5px; }
#drawerMembers { max-height: max(260px, 42vh); overflow: auto; }
#drawerWorkBox .card-actions button { width: 100%; max-width: 100%; white-space: normal; text-align: center; }
#drawerWorkBox .work-status { margin: 0; }
#drawerWorkBox .work-status[data-tone="error"] { border-left: 3px solid #e5a139; padding-left: 9px; }
.work-card {
  background: var(--card-bg); border: 1px solid var(--border); border-radius: 16px;
  padding: 13px 15px; box-shadow: var(--shadow-bubble); display: flex; flex-direction: column; gap: 6px;
  min-width: 0; max-width: 100%; overflow-wrap: anywhere; word-break: break-word;
}
.work-card.inline { max-width: 78%; margin: 6px 0 4px 44px; }
.work-card.approved { border-color: #16a34a; }
.work-card.error { border-color: #e5a139; border-left: 3px solid #e5a139; }
.work-card .work-title { font-weight: 700; font-size: 13.5px; color: var(--ink); }
.work-card .work-detail { font-size: 13px; color: var(--ink); line-height: 1.45; }
.work-card .work-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
#drawerNeeds { margin-top: 6px; overflow-wrap: anywhere; }
#kitPhaseBadge { text-transform: none; letter-spacing: normal; white-space: normal; text-align: right; }
#btnHideDrawer { display: none; }
@media(max-width: 959px) {
  .info-drawer { position: absolute; inset: 0 0 0 auto; box-shadow: var(--shadow-modal); z-index: 15; }
  #btnHideDrawer { display: inline-flex; }
  .rich-card { max-width: 96%; margin-left: 0; }
}

/* Message composer */
.composer-wrap {
  background: var(--composer-bg); backdrop-filter: blur(14px);
  border-top: 1px solid var(--border); padding: 10px 14px;
  position: relative; z-index: 8;
}
.composer-inner {
  max-width: 880px; margin: 0 auto; position: relative;
}
.reply-banner {
  display: none; align-items: center; justify-content: space-between;
  background: var(--accent-soft); color: var(--ink); border-left: 3.5px solid var(--accent);
  padding: 7px 12px; border-radius: 10px; margin-bottom: 8px; font-size: 12.5px;
}
.reply-banner.visible { display: flex; }

/* Autocomplete Popover (@agent & #file) */
.suggest-popover {
  display: none; position: absolute; bottom: calc(100% + 8px); left: 48px;
  background: var(--card-bg); border: 1px solid var(--border); border-radius: 16px;
  box-shadow: var(--shadow-modal); width: 320px; max-height: 240px; overflow-y: auto;
  padding: 6px; z-index: 30;
}
.suggest-popover.visible { display: block; }
.suggest-item {
  display: flex; align-items: center; gap: 10px; padding: 8px 10px;
  border-radius: 11px; cursor: pointer; font-size: 13px;
}
.suggest-item:hover, .suggest-item.active { background: var(--accent-soft); }

/* Emoji & Plus Quick Menu Popovers */
.quick-menu {
  display: none; position: absolute; bottom: calc(100% + 10px); left: 0;
  background: var(--card-bg); border: 1px solid var(--border); border-radius: 18px;
  box-shadow: var(--shadow-modal); padding: 10px; z-index: 30; min-width: 245px;
}
.quick-menu.visible { display: block; }
.quick-menu-item {
  display: flex; align-items: center; gap: 10px; padding: 9px 12px;
  border-radius: 11px; cursor: pointer; font-size: 13px; font-weight: 600;
}
.quick-menu-item:hover { background: var(--accent-soft); }
.emoji-grid {
  display: grid; grid-template-columns: repeat(7, 1fr); gap: 4px;
}
.emoji-btn {
  border: none; background: transparent; font-size: 20px; padding: 6px;
  border-radius: 9px; cursor: pointer;
}
.emoji-btn:hover { background: var(--accent-soft); }

.composer-row { display: flex; align-items: center; gap: 8px; }
.circle-tool-btn {
  width: 37px; height: 37px; border-radius: 8px; border: 1px solid var(--border);
  background: var(--input-bg); color: var(--muted); font-size: 19px; font-weight: 600;
  display: grid; place-items: center; cursor: pointer; flex-shrink: 0;
  transition: background 0.15s, color 0.15s, transform 0.1s;
}
.circle-tool-btn:hover { color: var(--accent); transform: scale(1.05); }

.input-pill {
  flex: 1; display: flex; align-items: center; background: var(--card-bg);
  border-radius: 10px; padding: 4px 8px; border: 1px solid var(--border);
  transition: border-color 0.15s, box-shadow 0.15s;
}
.input-pill:focus-within {
  border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft);
  background: var(--card-bg);
}
.input-pill textarea {
  flex: 1; border: none; background: transparent; color: var(--ink);
  font-size: 13px; line-height: 1.42; resize: none; outline: none;
  max-height: 130px; min-height: 24px; padding: 3px 2px; overflow-y: hidden;
}
.pill-tag-btn {
  border: none; background: transparent; color: var(--muted); font-size: 15px;
  font-weight: 700; cursor: pointer; padding: 4px 6px; border-radius: 8px;
}
.pill-tag-btn:hover { color: var(--accent); background: var(--accent-soft); }

.send-fab {
  width: 40px; height: 40px; border-radius: 50%; border: none; flex-shrink: 0;
  background: var(--send-btn); color: #fff; cursor: pointer;
  display: grid; place-items: center; font-size: 19px;
  box-shadow: var(--shadow-bubble);
  transition: transform 0.14s, filter 0.14s;
}
.send-fab:hover { transform: scale(1.06); filter: brightness(1.05); }
.send-fab:active { transform: scale(0.96); }

/* Right Info Drawer (Group Contact Info, Team Roster & Governed Improvements) */
.info-drawer {
  width: clamp(254px, 26.5vw, 330px); max-width: 100%; min-width: 0; flex-shrink: 0; background: var(--card-bg); border-left: 1px solid var(--border);
  display: flex; flex-direction: column; overflow-y: auto; overflow-x: hidden;
  transition: margin-right 0.22s ease;
}
.info-drawer.collapsed { display: none; }
.drawer-section {
  margin: 0 14px; padding: 14px 0; border-bottom: 1px solid var(--border); min-width: 0; max-width: calc(100% - 28px);
}
.drawer-label {
  font-size: 13px; font-weight: 700; color: var(--ink);
  margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center; gap: 6px;
}
.section-title h3 { margin: 0; font-size: 13px; }
.spend-card, #drawerWorkBox .work-status { border: 1px solid var(--border); padding: 10px; background: var(--input-bg); border-radius: 8px; }
.work-idle { display: flex; gap: 9px; align-items: flex-start; }
.work-idle strong { font-size: 12px; }
.work-idle p { margin: 3px 0 0; font-size: 11.5px; color: var(--muted); }
.work-shortcuts { display: flex; justify-content: space-between; gap: 4px; flex-wrap: wrap; margin-top: 6px; }
.work-shortcuts button { padding: 3px 0; font-size: 11px; color: var(--accent); border: 0; background: none; }
.work-shortcuts button:hover:not(:disabled) { text-decoration: underline; }
.work-note:empty { display: none; }
.drawer-extra .work-note { margin: 2px 0; }
.spend-card { display: flex; align-items: center; gap: 8px; }
.spend-body { flex: 1; min-width: 0; }
.spend-body > div { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 2px 7px; }
.spend-body strong { color: var(--ink); }
.metric-icon { display: inline-grid; place-items: center; width: 30px; height: 30px; border-radius: 8px; background: var(--accent-soft); color: var(--accent); flex: none; }
.activity-list { padding: 0; margin: 0; list-style: none; font-size: 12px; }
.activity-list li { border-left: 2px solid var(--border); margin-left: 3px; padding: 4px 0 8px 10px; }
.activity-list time { float: right; font-size: 10px; color: var(--muted); }
.activity-list p { margin: 3px 0 0; color: var(--muted); overflow-wrap: anywhere; }
.drawer-extra { color: var(--muted); margin-top: 6px; font-size: 11px; }
.drawer-extra summary { cursor: pointer; }
.drawer-extra[open] summary { margin-bottom: 6px; }
.member-card {
  display: flex; align-items: center; gap: 11px; padding: 9px 10px;
  border-radius: 14px; cursor: pointer; transition: background 0.14s; margin-bottom: 4px;
}
.member-card:hover { background: var(--sidebar-hover); }
.member-info { flex: 1; min-width: 0; }
.member-name { font-weight: 700; font-size: 13.8px; display: flex; align-items: center; gap: 6px; }
.member-sub { font-size: 11.5px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.api-pill {
  font-size: 10px; font-weight: 700; padding: 2px 7px; border-radius: 999px;
  background: rgba(34, 197, 94, 0.14); color: #15803d;
}
[data-theme="dark"] .api-pill { color: #4ade80; }
.api-pill.paid { background: var(--accent-soft); color: var(--accent); }

/* Modals */
.modal-backdrop {
  display: none; position: fixed; inset: 0; background: rgba(15, 12, 28, 0.52);
  backdrop-filter: blur(5px); z-index: 100; align-items: center; justify-content: center;
  padding: 18px;
}
.modal-backdrop.open { display: flex; }
.modal-card {
  background: var(--card-bg); color: var(--ink); border-radius: 24px;
  box-shadow: var(--shadow-modal); border: 1px solid var(--border);
  width: 100%; max-width: 620px; max-height: 88vh; display: flex; flex-direction: column;
  overflow: hidden; animation: fadeUp 0.16s ease-out;
}
.modal-card.wide { max-width: 760px; }
.modal-head {
  padding: 18px 22px 14px; border-bottom: 1px solid var(--border);
  display: flex; align-items: center; justify-content: space-between;
}
.modal-head h2 { margin: 0; font-size: 18px; font-weight: 800; }
.modal-close {
  border: none; background: var(--input-bg); color: var(--muted);
  width: 32px; height: 32px; border-radius: 50%; font-size: 17px; cursor: pointer;
}
.modal-body { padding: 18px 22px; overflow-y: auto; flex: 1; }
.modal-foot {
  padding: 14px 22px; border-top: 1px solid var(--border);
  display: flex; justify-content: flex-end; gap: 10px;
}

.field { margin-bottom: 14px; }
.field label { display: block; font-size: 12.5px; font-weight: 700; margin-bottom: 5px; color: var(--ink); }
.field input, .field select, .field textarea {
  width: 100%; border: 1.5px solid var(--border); background: var(--input-bg);
  color: var(--ink); border-radius: 12px; padding: 9px 12px; font-size: 13.5px; outline: none;
}
.field input:focus, .field select:focus, .field textarea:focus {
  border-color: var(--accent); background: var(--card-bg);
}
.field small { display: block; margin-top: 4px; font-size: 11.5px; color: var(--muted); }
.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }

.provider-card {
  border: 1px solid var(--border); border-radius: 16px; padding: 13px 15px;
  margin-bottom: 10px; background: var(--sidebar-bg);
}
.provider-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 6px;
}
.provider-title { font-weight: 800; font-size: 14px; display: flex; align-items: center; gap: 7px; }
.badge-free {
  font-size: 10.5px; font-weight: 800; padding: 2px 8px; border-radius: 999px;
  background: rgba(34, 197, 94, 0.15); color: #16a34a;
}
.badge-paid {
  font-size: 10.5px; font-weight: 700; padding: 2px 8px; border-radius: 999px;
  background: var(--accent-soft); color: var(--accent);
}
.template-grid {
  display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 14px;
}
.tpl-card {
  border: 1.5px solid var(--border); border-radius: 16px; padding: 12px;
  cursor: pointer; transition: border-color 0.15s, transform 0.1s;
  display: flex; gap: 10px; align-items: flex-start;
}
.tpl-card:hover { border-color: var(--accent); transform: translateY(-1px); background: var(--sidebar-hover); }

.empty-hero {
  margin: auto; text-align: center; max-width: 430px; padding: 32px 24px;
  background: var(--card-bg); border-radius: 12px; border: 1px solid var(--border);
  box-shadow: var(--shadow-bubble);
}
.toast {
  position: fixed; bottom: 24px; right: 24px; z-index: 250;
  background: #1e1b2e; color: #fff; padding: 11px 18px; border-radius: 14px;
  font-size: 13.5px; font-weight: 600; box-shadow: 0 10px 30px rgba(0,0,0,0.28);
  display: none; max-width: 400px;
}
.toast.show { display: block; animation: fadeUp 0.16s ease-out; }
.toast.err { background: #be123c; }
.btn-primary, .btn-secondary { border-radius: 8px; }
.btn-primary { box-shadow: var(--shadow-bubble); }
.empty-hero .brand-logo .ui-icon { width: 38px; height: 38px; }
.empty-hero h2 { margin: 10px 0 5px; }
.empty-hero p { font-size: 14px; color: var(--muted); line-height: 1.5; }
.empty-hero .card-actions { justify-content: center; }
.input-pill, .input-pill textarea, .header-actions, .rich-card-title { min-width: 0; }
.rich-card, .sys-pill { overflow-wrap: anywhere; }
.rich-card-head, .modal-foot { flex-wrap: wrap; }
.modal-foot button { white-space: normal; overflow-wrap: anywhere; }
#btnChatList, #btnHideList { display: none; }
@media(max-width: 1210px) {
  .header-actions { gap: 4px; }
  .chat-header { padding: 10px 12px; gap: 6px; }
}
@media(max-width: 720px) {
  .sidebar { position: absolute; inset: 0 auto 0 0; transform: translateX(-100%); visibility: hidden; width: min(320px, 100vw); }
  .sidebar.show-list { transform: none; visibility: visible; box-shadow: var(--shadow-modal); }
  #btnChatList, #btnHideList { display: inline-flex; }
  .feed { padding: 14px; }
  .info-drawer { max-width: 100vw; min-width: 0; }
  .grid-2, .template-grid { grid-template-columns: minmax(0, 1fr); }
  .toast { left: 12px; right: 12px; }
}
@media(max-width: 580px) {
  .header-left { gap: 2px; }
  .project-mark, #btnAtHint, #btnHashHint { display: none; }
  .header-actions { flex-wrap: wrap; justify-content: flex-end; max-width: 47%; }
  .composer-wrap { padding: 8px; }
  .composer-row { gap: 6px; }
  .feed { padding: 10px; }
  .msg-row, .rich-card, .sys-pill { max-width: 100%; }
  .rich-card { padding: 12px; margin: 4px 0; }
  .rich-card .card-actions button, .modal-foot button { flex: 1 1 100%; }
  .rich-card .card-actions button { min-height: 42px; }
  .modal-backdrop { padding: 8px; }
  .modal-body, .modal-head, .modal-foot { padding: 12px; }
  .modal-card { max-height: 94vh; }
  .header-actions .hdr-btn:not(.icon-only) { padding: 7px 5px; font-size: 11px; }
  #btnToggleDrawer .ui-icon { display: none; }
  .bubble { padding: 9px 12px; }
  .msg-avatar { width: 29px; height: 29px; font-size: 14px; }
}
@media(prefers-reduced-motion: reduce) { *, *::before, *::after { animation-duration: .01ms !important; animation-iteration-count: 1 !important; transition-duration: 0s !important; } }
</style>
</head>
<body>
<svg class="icon-defs" xmlns="http://www.w3.org/2000/svg" aria-hidden="true"><defs>
  <symbol id="i-brand" viewBox="0 0 24 24"><path fill="currentColor" stroke="none" d="m10 4 2.2 5.8L18 12l-5.8 2.2L10 20l-2.2-5.8L2 12l5.8-2.2zM18.8.8l1.3 3.1 3.1 1.3-3.1 1.3-1.3 3.1-1.3-3.1-3.1-1.3 3.1-1.3zM18.5 16l.9 2.2 2.2.8-2.2.9-.9 2.1-.8-2.1-2.2-.9 2.2-.8z"/></symbol>
  <symbol id="i-github" viewBox="0 0 24 24"><path fill="currentColor" stroke="none" d="M12 .9a11.1 11.1 0 0 0-3.51 21.63c.55.1.76-.24.76-.54v-2.1c-3.09.67-3.74-1.31-3.74-1.31-.5-1.28-1.24-1.62-1.24-1.62-1.01-.69.08-.68.08-.68 1.12.08 1.7 1.15 1.7 1.15.99 1.7 2.59 1.21 3.23.92.1-.72.39-1.21.7-1.49-2.47-.28-5.07-1.23-5.07-5.48 0-1.21.43-2.2 1.15-2.98-.11-.28-.5-1.41.11-2.94 0 0 .94-.3 3.05 1.14a10.6 10.6 0 0 1 5.55 0c2.12-1.44 3.05-1.14 3.05-1.14.61 1.53.22 2.66.11 2.94.72.78 1.15 1.77 1.15 2.98 0 4.26-2.6 5.2-5.08 5.48.4.35.75 1.03.75 2.07v3.06c0 .3.2.65.76.54A11.1 11.1 0 0 0 12 .9Z"/></symbol>
  <symbol id="i-folder" viewBox="0 0 24 24"><path fill="currentColor" fill-opacity=".18" d="M3 6h6l2.5 2H21v11H3z"/><path d="M3 8V6.5A1.5 1.5 0 0 1 4.5 5H9l2.5 2H19a2 2 0 0 1 2 2v8.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/></symbol>
  <symbol id="i-search" viewBox="0 0 24 24"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></symbol>
  <symbol id="i-branch" viewBox="0 0 24 24"><circle cx="6" cy="5" r="2.5"/><circle cx="6" cy="19" r="2.5"/><circle cx="18" cy="7" r="2.5"/><path d="M6 7.5v9m0 0c1-5 11-1 12-7"/></symbol>
  <symbol id="i-team" viewBox="0 0 24 24"><circle cx="9" cy="9" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2m1-14a3 3 0 0 1 0 6m2 2a5 5 0 0 1 3 4v2"/></symbol>
  <symbol id="i-panel" viewBox="0 0 24 24"><rect x="3" y="4.5" width="18" height="15" rx="2"/><path d="M15 5v14"/></symbol>
  <symbol id="i-tune" viewBox="0 0 24 24"><path d="M3 7h7m5 0h6M3 17h3m5 0h10"/><circle cx="12.5" cy="7" r="2.5"/><circle cx="8.5" cy="17" r="2.5"/></symbol>
  <symbol id="i-theme" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16Z" fill="currentColor"/></symbol>
  <symbol id="i-plus" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></symbol>
  <symbol id="i-smile" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M8 14a4.5 4.5 0 0 0 8 0m-8-5h.1m7.8 0h.1"/></symbol>
  <symbol id="i-chart" viewBox="0 0 24 24"><path d="M5 19v-5m6 5V9m6 10V4" stroke-width="3"/></symbol>
  <symbol id="i-code" viewBox="0 0 24 24"><path d="m7 8-4 4 4 4m10-8 4 4-4 4m-4-11-2 14"/></symbol>
  <symbol id="i-model" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 3v3m6-3v3m-6 12v3m6-3v3M3 9h3m-3 6h3m12-6h3m-3 6h3"/></symbol>
  <symbol id="i-file" viewBox="0 0 24 24"><path d="M6 3h8l4 5v13H6zM14 3v6h4"/></symbol>
  <symbol id="i-retry" viewBox="0 0 24 24"><path d="M4 5v6h6M4.5 11a8 8 0 1 1 2 7"/></symbol>
</defs></svg>
<div class="app-shell">
  <aside class="sidebar" id="projectSidebar" aria-label="Proyectos">
    <div class="sidebar-top">
      <div class="brand-row">
        <div class="brand-title">
          <div class="brand-logo"><svg class="ui-icon" aria-hidden="true"><use href="#i-brand"/></svg></div>
          <span>Dot Chat</span>
        </div>
        <div class="top-mini-actions">
          <button class="quiet-btn" id="btnTheme" aria-label="Cambiar tema: __DOTCHAT_THEME_LABEL__" title="Cambiar tema: __DOTCHAT_THEME_LABEL__"><svg class="ui-icon" aria-hidden="true"><use href="#i-theme"/></svg></button>
          <button class="quiet-btn" id="btnConnectionsTop" aria-label="Configurar conexiones y modelos" title="Configurar conexiones y modelos"><svg class="ui-icon" aria-hidden="true"><use href="#i-tune"/></svg></button>
          <button class="icon-pill" id="btnHideList" aria-label="Cerrar lista de proyectos" onclick="document.getElementById('projectSidebar').classList.remove('show-list')">✕</button>
        </div>
      </div>
      <div class="search-box">
        <span class="search-icon"><svg class="ui-icon" aria-hidden="true"><use href="#i-search"/></svg></span>
        <input type="search" id="chatSearch" aria-label="Buscar chat o proyecto" placeholder="Buscar chat o proyecto…">
      </div>
      <button id="btnGitHub" title="Buscar y vincular repositorios de GitHub"><svg class="ui-icon" aria-hidden="true"><use href="#i-github"/></svg> Explorar GitHub <span class="nav-arrow" aria-hidden="true">›</span></button>
    </div>

    <div class="nav-caption">Proyectos <span id="roomCount"></span></div>
    <div class="chat-list" id="chatList"></div>

    <div class="sidebar-footer">
      <button class="btn-new-project" id="btnLinkProject" title="Vincular proyecto Git desde una carpeta"><svg class="ui-icon" aria-hidden="true"><use href="#i-plus"/></svg> Proyecto local</button>
    </div>
  </aside>

  <!-- CENTER CHAT STAGE -->
  <main class="chat-stage chat-wallpaper" id="chatStage">
    <!-- Header -->
    <header class="chat-header" id="chatHeader" style="display:none">
      <button class="hdr-btn icon-only" id="btnChatList" aria-label="Ver proyectos" onclick="document.getElementById('projectSidebar').classList.add('show-list')">☰</button>
      <div class="header-left">
        <span class="project-mark"><svg class="ui-icon" aria-hidden="true"><use href="#i-folder"/></svg></span>
        <div class="header-titles">
          <h1 class="header-name" id="headerTitle">Proyecto</h1>
          <div class="repo-line" id="headerRepo"></div>
          <div class="header-status">
            <span class="status-dot" id="headerDot"></span>
            <span id="headerSubtitle"></span>
          </div>
        </div>
      </div>
      <div class="header-actions">
        <button class="hdr-btn" id="btnConsultCode" title="Comparar oportunidades de mejora"><svg class="ui-icon" aria-hidden="true"><use href="#i-search"/></svg><span id="consultLabel">Buscar mejoras</span></button>
        <button class="hdr-btn icon-only" id="btnRetryTop" style="display:none" aria-label="Reintentar último mensaje" title="Reintentar último mensaje"><svg class="ui-icon" aria-hidden="true"><use href="#i-retry"/></svg></button>
        <button class="hdr-btn danger" id="btnStopResume" style="display:none">⏹ Detener</button>
        <button class="hdr-btn ok" id="btnFinishRelease" style="display:none" title="Termina el trabajo pendiente, revisa y saca una versión utilizable sin abrir más rondas">✅ Finalizar versión</button>
        <button class="hdr-btn" id="btnToggleDrawer" aria-label="Detalles del proyecto" aria-controls="infoDrawer" title="Detalles del proyecto"><svg class="ui-icon" aria-hidden="true"><use href="#i-panel"/></svg><span id="detailsButtonLabel">Detalles</span></button>
      </div>
    </header>

    <!-- Quick Agent Mention & API Chips -->
    <div class="agent-chips-bar" id="agentChipsBar" style="display:none"></div>

    <!-- Messages Feed -->
    <div class="feed" id="feedContainer">
      <div class="feed-inner" id="feedInner"></div>
    </div>

    <!-- Bottom Composer -->
    <div class="composer-wrap" id="composerWrap" style="display:none">
      <div class="composer-inner">
        <!-- Autocomplete Popover -->
        <div class="suggest-popover" id="suggestPopover"></div>

        <!-- Plus Action Menu -->
        <div class="quick-menu" id="plusMenu">
          <div class="quick-menu-item" data-act="attach-file">📎 Adjuntar #archivo del repo</div>
          <div class="quick-menu-item" data-act="team-round">🤝 Pedir debate a @equipo</div>
          <div class="quick-menu-item" data-act="search-code">🔍 Buscar mejoras</div>
          <div class="quick-menu-item" data-act="inspect-code">Revisar sin hacer cambios</div>
          <div class="quick-menu-item" data-act="new-work">🚀 Iniciar Nueva mejora guiada</div>
          <div class="quick-menu-item" data-act="new-debate">🧹 Reiniciar contador de debate</div>
        </div>

        <!-- Emoji Picker -->
        <div class="quick-menu" id="emojiMenu" style="left:46px">
          <div class="emoji-grid" id="emojiGrid"></div>
        </div>

        <!-- Reply Banner -->
        <div class="reply-banner" id="replyBanner">
          <div><strong id="replyAuthor">Respondiendo</strong>: <span id="replyPreview"></span></div>
          <button class="pill-tag-btn" id="btnCancelReply">✕</button>
        </div>

        <!-- Input Bar -->
        <div class="composer-row">
          <button class="circle-tool-btn" id="btnPlus" aria-label="Acciones y adjuntos" title="Acciones y adjuntos"><svg class="ui-icon" aria-hidden="true"><use href="#i-plus"/></svg></button>
          <div class="input-pill">
            <textarea id="msgInput" aria-label="Mensaje" rows="1" placeholder="Escribe un mensaje, @agente o @equipo…"></textarea>
            <button class="pill-tag-btn" id="btnAtHint" title="Mencionar agente">@</button>
            <button class="pill-tag-btn" id="btnHashHint" title="Referenciar archivo del repositorio">#</button>
            <button class="pill-tag-btn" id="btnEmoji" aria-label="Insertar emoji" title="Insertar emoji"><svg class="ui-icon" aria-hidden="true"><use href="#i-smile"/></svg></button>
          </div>
          <button class="send-fab" id="btnSend" title="Enviar mensaje (Enter)">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"></line><polygon points="22 2 15 22 11 13 2 9 22 2"></polygon></svg>
          </button>
        </div>
      </div>
    </div>
  </main>

  <aside class="info-drawer" id="infoDrawer" aria-labelledby="detailsTitle">
    <div class="detail-head">
      <div class="detail-title"><h2 id="detailsTitle">Detalles del proyecto</h2>
        <button class="quiet-btn" id="btnHideDrawer" aria-label="Cerrar panel">✕</button>
      </div>
      <div class="detail-tabs" role="group" aria-label="Vista de detalles">
        <button id="showTeam" aria-controls="detailsTeam" aria-pressed="true">Equipo</button>
        <button id="showActivity" aria-controls="detailsActivity" aria-pressed="false">Actividad</button>
        <button id="btnRoomGitHub" title="Gestionar GitHub y permisos de push"><svg class="ui-icon" aria-hidden="true"><use href="#i-github"/></svg> GitHub</button>
      </div>
    </div>
    <div class="drawer-section" id="detailsTeam">
      <div class="section-title"><h3 id="agentListTitle">Agentes del proyecto</h3>
        <label class="quiet-btn team-filter" title="Filtrar agentes por participación"><svg class="ui-icon" aria-hidden="true"><use href="#i-tune"/></svg><select id="teamTabs" aria-label="Filtrar agentes por participación"></select></label>
        <button class="quiet-btn" id="btnAddAgent" aria-label="Añadir agente" title="Añadir agente"><svg class="ui-icon" aria-hidden="true"><use href="#i-plus"/></svg></button>
      </div>
      <div id="drawerMembers"></div>
      <div id="drawerNeeds"></div>
      <button class="btn-secondary" id="btnTeamAnalysis" aria-describedby="teamAnalysisHelp"><svg class="ui-icon" aria-hidden="true"><use href="#i-team"/></svg> Analizar equipo</button>
      <div class="work-note" id="teamAnalysisHelp" aria-live="polite"></div>
    </div>
    <div id="detailsActivity" hidden>
      <div class="drawer-section"><div class="drawer-label">Actividad reciente</div>
        <ol class="activity-list" id="recentActivity"></ol>
      </div>
      <div class="drawer-section"><div class="drawer-label">Herramientas del proyecto</div>
        <div class="work-note" id="projectAssessment"></div>
        <div class="project-tools">
          <button class="btn-secondary" id="btnPersonalDot">Mi Dot de ChatGPT</button>
          <button class="btn-secondary" id="btnTeamDebate">Debate de equipo</button>
          <button class="btn-secondary" id="btnToggleLogs" aria-pressed="false">Ver debate técnico</button>
        </div>
        <div id="drawerEngine"></div>
      </div>
    </div>

    <div class="drawer-section">
      <div class="drawer-label">
        <span>Mejora de código</span>
        <span id="kitPhaseBadge" class="chip-api-tag">Libre</span>
      </div>
      <div id="delegationHint" class="work-note" hidden>Coordinación local activa · solo revisas cambios importantes</div>
      <div id="drawerWorkBox" aria-live="polite"></div>
    </div>

    <div class="drawer-section">
      <div class="drawer-label">
        <span>Consumo</span>
      </div>
      <div id="drawerUsage" style="font-size:12.5px;color:var(--muted);line-height:1.6"></div>
      <details class="drawer-extra"><summary>Detalles de la ronda</summary><div id="roundDetails"></div>
        <div class="project-tools"><button class="icon-pill" id="btnNewDebateDrawer">Nuevo debate</button>
          <button class="icon-pill" id="btnOpenLimits">Ajustar límites</button></div>
      </details>
    </div>
  </aside>
</div>

<!-- MODAL 1: API Connections & Free Default Settings -->
<div class="modal-backdrop" id="modalConnections">
  <div class="modal-card wide">
    <div class="modal-head">
      <h2>Conexiones, automatización y consumo</h2>
      <button class="modal-close" data-close="modalConnections">✕</button>
    </div>
    <div class="modal-body">
      <div class="provider-card" style="background:var(--accent-soft);border-color:var(--accent)">
        <div class="provider-head">
          <div class="provider-title">Modelo por defecto</div>
          <button class="btn-primary" id="btnApplyOpenAIAll" title="Configura todos tus agentes existentes en OpenAI con selección automática de modelo">⚡ Activar OpenAI Auto en todos los agentes</button>
        </div>
        <p style="font-size:12.6px;margin:6px 0 10px;line-height:1.45">
          El modelo <strong>auto</strong> se elige según la tarea y el proveedor de cada agente. Una conexión de pago puede generar costes.
        </p>
        <div style="margin-bottom:10px">
          <div class="field" style="margin:0">
            <label>Modo por defecto al crear agentes</label>
            <select id="prefDefaultProvider">
              <option value="auto">Automático (modo Gratis)</option>
              <option value="openai">OpenAI Auto · Luna, Sol y Astra</option>
              <option value="free">Gratuito por defecto (Auto-Fallback $0)</option>
              <option value="gemini">Google Gemini Smart Auto</option>
              <option value="deepseek">DeepSeek Smart Auto</option>
            </select>
          </div>
        </div>
        <div class="grid-2">
          <div class="field" style="margin:0">
            <label>Proveedor gratuito prioritario (para agentes en modo Gratis)</label>
            <select id="prefFreePrimary">
              <option value="openrouter">OpenRouter (openrouter/free y :free)</option>
              <option value="gemini">Google Gemini API (requiere cuenta de capa gratuita)</option>
              <option value="groq">Groq (requiere cuenta de capa gratuita)</option>
              <option value="ollama">Ollama Local (127.0.0.1 sin clave)</option>
            </select>
          </div>
          <div class="field" style="margin:0">
            <label>Relevos automáticos entre agentes (@mención)</label>
            <select id="prefMaxHops">
              <option value="3">Activado · hasta 3 relevos por turno (Recomendado)</option>
              <option value="5">Activado · debate extendido (5 relevos)</option>
              <option value="1">Activado · máximo 1 relevo</option>
              <option value="0">Desactivado · solo responden a humanos</option>
            </select>
          </div>
          <div class="field" style="margin:0;grid-column:1/-1">
            <label>Encadenamiento autónomo tras cada mejora integrada (MASTER IA)</label>
            <select id="prefAutonomousCycles">
              <option value="-1">Continuo hasta pausar (Recomendado)</option>
              <option value="3">Encadenar hasta 3 mejoras seguidas</option>
              <option value="0">Pausar tras cada entrega (1 ciclo)</option>
            </select>
          </div>
        </div>
      </div>

      <div class="provider-card">
        <label><input type="checkbox" id="prefAutoWork" checked> <strong>Coordinar automáticamente las mejoras que encargue</strong></label>
        <p class="work-note">El equipo prepara el cambio en una rama y otro agente lo revisa. Si desactivas la coordinación, las búsquedas se quedan en propuestas.</p>
        <label><input type="checkbox" id="prefDelegated"> <strong>Delegar las decisiones en Dekaz para todos los proyectos</strong></label>
        <p class="work-note">Con la coordinación activa, «Buscar mejoras» permite enviar el archivo y sus cambios a las conexiones de los agentes. Puede consumir saldo. Dekaz integra localmente las correcciones comprobadas y te reserva los cambios importantes o de alcance incierto. El push del equipo se autoriza por separado en GitHub.</p>
      </div>
      <div id="connectionsList"></div>
    </div>
    <div class="modal-foot">
      <button class="btn-secondary" data-close="modalConnections">Cerrar</button>
      <button class="btn-primary" id="btnSavePrefs">Guardar preferencias</button>
    </div>
  </div>
</div>

<!-- MODAL 2: Add / Edit Agent & Per-Agent API Override -->
<div class="modal-backdrop" id="modalAgent">
  <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="agentModalTitle">
    <div class="modal-head">
      <h2 id="agentModalTitle">✨ Configurar Agente</h2>
      <button class="modal-close" data-close="modalAgent" aria-label="Cerrar">✕</button>
    </div>
    <div class="modal-body">
      <div id="agentTemplatesSection">
        <div class="drawer-label">Añadir especialista con la conexión predeterminada</div>
        <div class="template-grid" id="agentTemplatesGrid"></div>
        <div id="existingRosterBox" style="margin-bottom:14px;display:none">
          <label style="font-size:12px;font-weight:700;display:block;margin-bottom:5px">O reutilizar agente de otro proyecto:</label>
          <div style="display:flex;gap:8px">
            <select id="existingAgentSelect" style="flex:1;padding:8px;border-radius:10px;border:1px solid var(--border);background:var(--input-bg);color:var(--ink)"></select>
            <button class="btn-secondary" id="btnAttachExisting">Vincular</button>
          </div>
        </div>
        <hr style="border:none;border-top:1px solid var(--border);margin:14px 0">
      </div>

      <input type="hidden" id="agMid">
      <div id="agAssignment" hidden></div>
      <div class="grid-2">
        <div class="field">
          <label for="agName">Nombre del agente (sin espacios)</label>
          <input type="text" id="agName" maxlength="32" placeholder="Sofia, Iria, Brais">
        </div>
        <div class="field">
          <label for="agAvatar">Avatar y color</label>
          <div style="display:flex;gap:8px">
            <input type="text" id="agAvatar" value="✨" style="width:64px;text-align:center;font-size:18px">
            <input type="color" id="agColor" aria-label="Color del agente" value="#8b5cf6" style="height:40px;padding:3px;cursor:pointer">
          </div>
        </div>
      </div>

      <div class="grid-2">
        <div class="field">
          <label for="agProfile">Rol en el equipo</label>
          <select id="agProfile"></select>
        </div>
        <div class="field">
          <label for="agProvider">API para este agente</label>
          <select id="agProvider"></select>
        </div>
      </div>

      <div class="grid-2">
        <div class="field">
          <label for="agModel">Modelo</label>
          <input type="text" id="agModel" list="agModelSuggestions" placeholder="auto / openrouter/free">
          <datalist id="agModelSuggestions"></datalist>
          <small id="agProviderHint">Por defecto usa el modelo gratuito activo con auto-fallback.</small>
        </div>
        <div class="field">
          <label for="agAlias">Alias de clave</label>
          <input type="text" id="agAlias" value="DEFAULT" placeholder="DEFAULT">
          <small>Usa DEFAULT o un alias distinto por cuenta.</small>
        </div>
      </div>

      <div class="field" id="agCustomUrlWrap" style="display:none">
        <label for="agCustomUrl">URL compatible con OpenAI</label>
        <input type="text" id="agCustomUrl" placeholder="http://127.0.0.1:1234/v1/chat/completions">
      </div>

      <div class="field">
        <label for="agInstructions">Personalidad, instrucciones y especialidad</label>
        <textarea id="agInstructions" rows="4" maxlength="2000" placeholder="Indica cómo debe colaborar, revisar o programar este agente..."></textarea>
      </div>

      <div id="agPingResult" style="font-size:12.5px;margin-top:6px"></div>
    </div>
    <div class="modal-foot" style="justify-content:space-between">
      <div style="display:flex;gap:8px">
        <button class="btn-secondary" id="btnTestAgentApi">⚡ Probar API</button>
        <button class="btn-secondary" id="btnDetachAgent" style="display:none;color:#e11d48">Quitar del grupo</button>
      </div>
      <div style="display:flex;gap:8px">
        <button class="btn-secondary" data-close="modalAgent">Cancelar</button>
        <button class="btn-primary" id="btnSaveAgent">Guardar agente</button>
      </div>
    </div>
  </div>
</div>

<!-- MODAL 3: Link / Onboard Git Project -->
<div class="modal-backdrop" id="modalProject">
  <div class="modal-card">
    <div class="modal-head">
      <h2>📁 Vincular Proyecto o Repositorio Git</h2>
      <button class="modal-close" data-close="modalProject">✕</button>
    </div>
    <div class="modal-body">
      <div class="field">
        <label>Carpeta local del proyecto</label>
        <div style="display:flex;gap:8px">
          <input type="text" id="projPath" placeholder="C:\Proyectos\MiApp">
          <button class="btn-secondary" id="btnBrowseFolder">Examinar…</button>
        </div>
        <small>Si el repositorio aún no estaba incorporado al kit, Dot Chat lo inspeccionará y creará su estado automáticamente en 1 clic.</small>
      </div>
      <div class="field">
        <label>Nombre visible del grupo (opcional)</label>
        <input type="text" id="projName" placeholder="Se detectará automáticamente de la carpeta">
      </div>
      <div class="field">
        <label for="projObjective">¿Qué quieres conseguir? (opcional)</label>
        <textarea id="projObjective" rows="2" maxlength="1000" placeholder="Por ejemplo, evitar pedidos duplicados cuando se corta la conexión"></textarea>
        <small>El objetivo ayuda a identificar las especialidades que harán falta.</small>
      </div>
      <label style="display:flex;align-items:center;gap:8px;font-size:13px;cursor:pointer">
        <input type="checkbox" id="projStarterTeam" checked>
        <span>Configurar el equipo automáticamente según el proyecto</span>
      </label>
      <p class="work-note">Dekaz revisará el repositorio y te explicará a quién asigna cada entrega. Solo trabajarán los agentes necesarios en cada turno.</p>
    </div>
    <div class="modal-foot">
      <button class="btn-secondary" data-close="modalProject">Cancelar</button>
      <button class="btn-primary" id="btnConfirmProject">Vincular y abrir chat</button>
    </div>
  </div>
</div>

<!-- MODAL 4: New Governed Code Improvement (Nueva Mejora) -->
<div class="modal-backdrop" id="modalWork">
  <div class="modal-card">
    <div class="modal-head">
      <h2>🚀 Nueva Mejora de Código Controlada</h2>
      <button class="modal-close" data-close="modalWork">✕</button>
    </div>
    <div class="modal-body">
      <div class="field">
        <label>Objetivo de la mejora</label>
        <input type="text" id="wkTitle" placeholder="Ej: Validar entradas negativas y documentar función">
      </div>
      <div class="field">
        <label>Archivo versionado a mejorar</label>
        <input type="text" id="wkPath" list="wkFilesList" placeholder="Selecciona un archivo del repositorio">
        <datalist id="wkFilesList"></datalist>
      </div>
      <div class="field">
        <label>Criterios de verificación (uno por línea)</label>
        <textarea id="wkCriteria" rows="3" placeholder="El caso base sigue funcionando&#10;Se rechazan valores inválidos con mensaje claro"></textarea>
      </div>
      <div class="field">
        <label>Competencias requeridas</label>
        <div id="wkNeedsBox" style="display:flex;gap:8px;flex-wrap:wrap"></div>
      </div>
      <div class="field">
        <label>Asignación de responsables</label>
        <div id="wkBindingsBox"></div>
      </div>
    </div>
    <div class="modal-foot">
      <button class="btn-secondary" data-close="modalWork">Cancelar</button>
      <button class="btn-primary" id="btnStartWork">Autorizar e iniciar mejora</button>
    </div>
  </div>
</div>

<!-- MODAL 5: File / Event Code Viewer -->
<div class="modal-backdrop" id="modalViewer">
  <div class="modal-card wide">
    <div class="modal-head">
      <h2 id="viewerTitle">Archivo</h2>
      <button class="modal-close" data-close="modalViewer">✕</button>
    </div>
    <div class="modal-body">
      <pre id="viewerContent" class="diff-box" style="max-height:62vh;white-space:pre-wrap"></pre>
    </div>
  </div>
</div>

<!-- MODAL 6: Round Limits -->
<div class="modal-backdrop" id="modalLimits">
  <div class="modal-card">
    <div class="modal-head">
      <h2>⚙️ Límites de Ronda del Grupo</h2>
      <button class="modal-close" data-close="modalLimits">✕</button>
    </div>
    <div class="modal-body">
      <div class="grid-2">
        <div class="field"><label>Máx. intervenciones por ronda</label><input type="number" id="limCalls" min="1" max="120"></div>
        <div class="field"><label>Duración máxima (segundos)</label><input type="number" id="limSeconds" min="10" max="7200"></div>
        <div class="field"><label>Tokens máx. salida por llamada</label><input type="number" id="limOutput" min="64" max="8192"></div>
        <div class="field"><label>Reserva total de salida</label><input type="number" id="limTotal" min="128" max="250000"></div>
      </div>
      <p id="limWorkHint" hidden>Durante una mejora puedes ampliar las intervenciones y la reserva total de salida.</p>
    </div>
    <div class="modal-foot">
      <button class="btn-secondary" data-close="modalLimits">Cancelar</button>
      <button class="btn-primary" id="btnSaveLimits">Aplicar límites</button>
    </div>
  </div>
</div>

<div class="modal-backdrop" id="modalDecision">
  <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="decisionTitle">
    <div class="modal-head">
      <h2 id="decisionTitle"></h2>
      <button class="modal-close" data-close="modalDecision" aria-label="Cerrar">✕</button>
    </div>
    <div class="modal-body work-status">
      <div id="decisionDetail"></div>
      <div class="field" id="decisionField">
        <label for="decisionText" id="decisionLabel"></label>
        <textarea id="decisionText" rows="3" maxlength="1000"></textarea>
      </div>
    </div>
    <div class="modal-foot">
      <button class="btn-secondary" data-close="modalDecision">Volver</button>
      <button class="btn-primary" id="decisionConfirm"></button>
    </div>
  </div>
</div>
<div class="toast" id="toast" role="status"></div>

<script>
const TOKEN = "__DOTCHAT_TOKEN__";
const EMOJIS = ["✨","😊","🚀","👍","🔥","💡","🎯","👩‍💻","🔍","🛡️","🎨","⚡","✅","❤️","🙌","🤔","📌","🎉","🛠️","📎","🌟"];
const THEMES = ["pastel", "telegram", "dark"];
const THEME_NAMES = __DOTCHAT_THEME_NAMES__;

let S = {
  prefs: { theme: "__DOTCHAT_THEME__", default_provider: "openai", free_primary: "openrouter", max_hops: 3 },
  budget: { spent_usd: 0, cached_tokens: 0 },
  preferred_provider: "free",
  connections: [],
  templates: [],
  roster: [],
  catalog_profiles: {},
  rooms: [],
  room: null,
  replyTo: null,
  showTechLogs: false,
  useDraftInModal: false,
  teamView: "project",
  detailView: "team",
  decision: null,
  workBusy: false,
  consultBusy: false,
  suggestItems: [],
  suggestIdx: 0,
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
}

function icon(name) {
  return `<svg class="ui-icon" aria-hidden="true"><use href="#i-${esc(name)}"/></svg>`;
}

function agentAvatar(person, cssClass) {
  const color = /^#[a-f0-9]{6}$/i.test(person.color || "") ? person.color : "#6053ad";
  const initial = Array.from((person.name || "?").trim())[0] || "?";
  // Keep configured avatars available in the profile editor; use consistent initials in the workspace.
  return `<span class="${cssClass}" aria-hidden="true" style="background:${color}">${esc(initial.toLocaleUpperCase("es"))}</span>`;
}

function fmtTime(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString("es", { hour: "2-digit", minute: "2-digit" });
}

function dayLabel(ts) {
  if (!ts) return "";
  const date = new Date(ts * 1000);
  return date.toDateString() === new Date().toDateString() ? "Hoy" : date.toLocaleDateString("es", {day:"numeric",month:"short",year:"numeric"});
}

function toast(msg, err = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = "toast show" + (err ? " err" : "");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show"), 4000);
}

async function api(path, body = null) {
  const opts = { headers: { "X-DotChat-Token": TOKEN } };
  if (body !== null) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Error en la operación");
  return data;
}

/* Safe Rich Markdown + @mention + #file formatter */
function renderMarkdown(raw) {
  let text = esc(raw || "");
  const codeBlocks = [];
  text = text.replace(/```([\w-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre><code>${code.trim()}</code></pre>`);
    return `@@CODEBLOCK_${idx}@@`;
  });
  text = text.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  text = text.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/(?<![\w@])@([\w-]+)/g, '<span class="mention-highlight">@$1</span>');
  text = text.replace(/(?<![\w/])#([a-zA-Z0-9_][a-zA-Z0-9_./-]*\.[a-zA-Z0-9]{1,8})/g, '<code style="cursor:pointer" onclick="openRepoFile(\'$1\')">#$1</code>');

  const lines = text.split("\n");
  let html = "", inList = false;
  for (const line of lines) {
    const m = line.match(/^\s*[-*]\s+(.+)/);
    if (m) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${m[1]}</li>`;
    } else {
      if (inList) { html += "</ul>"; inList = false; }
      if (line.trim() === "") continue;
      html += `<p>${line}</p>`;
    }
  }
  if (inList) html += "</ul>";
  codeBlocks.forEach((blk, i) => {
    html = html.replace(`<p>@@CODEBLOCK_${i}@@</p>`, blk).replace(`@@CODEBLOCK_${i}@@`, blk);
  });
  return html || `<p>${text}</p>`;
}

function renderDiffHtml(diffText) {
  if (!diffText) return "";
  return diffText.split("\n").map(line => {
    const safe = esc(line);
    if (line.startsWith("+") && !line.startsWith("+++")) return `<span class="diff-add">${safe}</span>`;
    if (line.startsWith("-") && !line.startsWith("---")) return `<span class="diff-del">${safe}</span>`;
    if (line.startsWith("@@")) return `<span class="diff-hunk">${safe}</span>`;
    return safe;
  }).join("\n");
}

function messageFiles(e) {
  // Only offer the local viewer for paths present in this room's versioned file list.
  const tracked = new Set((S.room?.files || []).map(f => f.path));
  const paths = new Set([e.evidence?.file, ...(Array.isArray(e.evidence?.files) ? e.evidence.files : [])]);
  for (const match of (e.text || "").matchAll(/`([^`\n]+)`|#([\w./-]+\.\w+)\b/g)) paths.add(match[1] || match[2]);
  const links = [...paths].filter(p => tracked.has(p)).slice(0, 3);
  return links.length ? `<div class="file-links">${links.map(path =>
    `<button class="file-link" data-path="${esc(path)}" onclick="openRepoFile(this.dataset.path)" title="Ver en la copia local">${icon('file')}${esc(path)}</button>`).join("")}</div>` : "";
}

function applyTheme(theme) {
  S.prefs.theme = THEMES.includes(theme) ? theme : "pastel";
  document.documentElement.setAttribute("data-theme", S.prefs.theme);
  const button = document.getElementById("btnTheme");
  button.ariaLabel = button.title = `Cambiar tema · ${THEME_NAMES[S.prefs.theme]}`;
}

/* Render Sidebar Chat List */
function renderSidebar() {
  const anyReady = S.connections.some(c => !["free", "bridge", "ollama"].includes(c.id) && c.configured) || (S.connections.find(c => c.id === "free") || {}).configured;
  const topBtn = document.getElementById("btnConnectionsTop");
  topBtn.title = anyReady ? "Conexiones y modelos · API configurada" : "Configurar conexiones y modelos";

  const q = document.getElementById("chatSearch").value.trim().toLowerCase();
  const list = document.getElementById("chatList");
  document.getElementById("roomCount").textContent = S.rooms.length;
  const filtered = S.rooms.filter(r => !q || r.name.toLowerCase().includes(q) || r.last_text.toLowerCase().includes(q));
  if (!filtered.length) {
    list.innerHTML = `<div style="padding:26px 14px;text-align:center;color:var(--muted);font-size:13px">
      ${q ? "Ningún proyecto coincide con la búsqueda." : "Aún no hay proyectos.<br>Elige <strong>Proyecto local</strong> o <strong>Explorar GitHub</strong>."}
    </div>`;
    return;
  }
  list.innerHTML = filtered.map(r => {
    const active = S.room && S.room.id === r.id ? " active" : "";
    const isTyping = r.live && r.live.active;
    const preview = isTyping
      ? `${esc(r.live.name)} · ${esc(r.live.stage)}`
      : (r.last_author ? `<strong>${esc(r.last_author)}:</strong> ${esc(r.last_text)}` : esc(r.last_text));
    return `
      <button class="chat-item${active}" aria-current="${active ? 'true' : 'false'}" data-id="${esc(r.id)}" onclick="switchRoom(this.dataset.id)">
        <span class="chat-avatar">${icon("folder")}${isTyping ? '<span class="dot-online"></span>' : ''}</span>
        <span class="chat-meta">
          <span class="chat-row1">
            <span class="chat-name" title="${esc(r.name)}">${esc(r.name)}</span>
            <span class="chat-time">${fmtTime(r.last_at)}</span>
          </span>
          <span class="chat-preview ${isTyping ? 'typing' : ''}">${preview}</span>
          ${r.task_badge && r.task_badge !== "Paperclip" ? `<span class="chat-badge">${esc(r.task_badge)}</span>` : ""}
        </span>
      </button>`;
  }).join("");
}

/* Render Active Room Header, Feed & Right Drawer */
function inspectionCard(e) {
  const priority = {high:"Alta", medium:"Media", low:"Baja"};
  const items = e.options.map((item, i) => {
    const status = item.actionable && item.editable ? "Corrección verificable" : "Por investigar";
    const count = item.occurrences > 1 ? " · " + esc(item.occurrences) + " casos" : "";
    return `<div class="review-option">
      <small><span class="review-priority">${i+1} · ${esc(item.area)}</span> · Prioridad ${esc(priority[item.priority] || "por evaluar")}</small>
      <strong>${esc(item.goal)}</strong>
      <code>${esc(item.path)} · ${esc(item.line)}</code>
      <small>${status}${count}</small>
    </div>`;
  }).join("");
  return `<div class="rich-card" id="ev-${Number(e.id)}">
    <div class="rich-card-title">Mejoras en estudio</div>
    <div class="work-note">${esc(e.text.split("\n")[0])}</div>
    <div class="review-options">${items}</div></div>`;
}

function renderRoom(scrollBottom = false) {
  const r = S.room;
  const hdr = document.getElementById("chatHeader");
  const chips = document.getElementById("agentChipsBar");
  const comp = document.getElementById("composerWrap");
  const drawer = document.getElementById("infoDrawer");
  const feed = document.getElementById("feedInner");

  if (!r) {
    hdr.style.display = "none";
    chips.style.display = "none";
    comp.style.display = "none";
    drawer.hidden = true;
    feed.innerHTML = `
      <div class="empty-hero">
        <div class="brand-logo">${icon("brand")}</div>
        <h2>Tu primer proyecto</h2>
        <p>Abre un repositorio local o elígelo en GitHub. Cada proyecto tiene su propia conversación, su equipo y su historial de mejoras.</p>
        <div class="card-actions">
          <button class="btn-primary" onclick="openProjectModal()">＋ Proyecto local</button>
          <button class="btn-secondary" onclick="openGitHub('browse')">Explorar GitHub</button>
          <button class="btn-secondary" onclick="openConnectionsModal()">Configurar conexiones</button>
        </div>
      </div>`;
    return;
  }

  hdr.style.display = "flex";
  chips.style.display = "flex";
  comp.style.display = "block";
  drawer.hidden = false;
  updateRoomHeader(r);

  // Render Messages Feed (deduplicated by event id across SSE reconnects)
  const itemsHtml = [];
  const seenEventIds = new Set();
  let lastDay = "";
  for (const e of r.events) {
    if (e.id != null) {
      if (seenEventIds.has(e.id)) continue;
      seenEventIds.add(e.id);
    }
    const html = renderEventHtml(e);
    if (!html) continue;
    const day = dayLabel(e.at);
    if (day && lastDay !== day) itemsHtml.push(`<div class="feed-day">${esc(day)}</div>`);
    itemsHtml.push(html);
    lastDay = day;
  }
  S.feedDay = lastDay;
  if (!itemsHtml.length) itemsHtml.push(`<div class="feed-empty" id="emptyConversation"><strong>Empieza la conversación</strong>Menciona a un agente o pulsa «Buscar mejoras» para revisar este proyecto.</div>`);

  const card = workPanel(r, true);
  itemsHtml.push(`<div id="inlineWorkSlot">${card || ""}</div>`);
  itemsHtml.push(`<div id="liveStreamSlot"></div>`);
  feed.innerHTML = itemsHtml.join("");
  renderLiveBubble(r.live);

  if (scrollBottom) {
    const fc = document.getElementById("feedContainer");
    fc.scrollTop = fc.scrollHeight;
  }

  renderDrawer(r);
}

function receiptBadgeHtml(receipt, readBy) {
  if (receipt === "failed") return `<span class="checks failed">Error !</span>`;
  if (receipt === "local") return `<span>Revisado localmente</span> <span class="checks read">✓</span>`;
  if (receipt === "read" && readBy?.length) return `<span>Respondido</span> <span class="checks read">✓✓</span>`;
  if (receipt === "read") return `<span>Respondido</span> <span class="checks read">✓✓</span>`;
  if (receipt === "typing") return `<span>Trabajando…</span> <span class="checks read">✓✓</span>`;
  return `<span>Enviado</span> <span class="checks">✓</span>`;
}

function renderEventHtml(e) {
  if (e.internal_coordination && !S.showTechLogs) return "";
  const evAttr = e.id != null ? ` id="ev-${Number(e.id)}"` : "";
  const isTechnical = Boolean(e.technical || e.author === "Sistema");
  const isMaster = Boolean(e.human && !e.personal_dot);
  const isDekaz = Boolean(e.personal_dot && !isTechnical);
  const isMine = isMaster || isDekaz;
  const isAgent = Boolean(e.member || e.specialist || (e.evidence && !isTechnical && !isMine && !e.diff_card));

  if (!isMine && !isAgent) {
    if (e.diff_card) {
      const lines = e.text.split("\n");
      const headLine = lines[0] || "";
      const checkLine = lines[1] || "";
      const diffBody = lines.slice(2).join("\n");
      return `
        <div class="rich-card work-status"${evAttr}>
          <strong>Cambio guardado en la rama de trabajo</strong>
          <div class="work-note">${esc(checkLine)}</div>
          <details><summary>Ver cambios</summary><code>${esc(headLine)}</code>
            <div class="diff-box">${renderDiffHtml(diffBody)}</div>
          </details>
        </div>`;
    }
    if (e.inspection) {
      if (e.options?.length) return inspectionCard(e);
      return `
        <div class="rich-card"${evAttr}>
          <div class="rich-card-head">
            <div class="rich-card-title">🔎 ${esc(e.author)}</div>
            ${e.path ? `<button class="icon-pill" data-path="${esc(e.path)}" onclick="openRepoFile(this.dataset.path)">Ver ${esc(e.path)}</button>` : ""}
          </div>
          <div style="font-size:13px;color:var(--ink);white-space:pre-wrap">${esc(e.text)}</div>
        </div>`;
    }
    if (e.notice) {
      const needsReset = e.text.includes("Nuevo debate");
      const btnReset = needsReset ? ` <button class="icon-pill" style="margin-left:6px" onclick="resetDebateNow()">🔄 Nuevo debate</button>` : "";
      return `<div class="sys-pill-row"${evAttr}><div class="sys-pill notice">⚠️ ${esc(e.text)}${btnReset}</div></div>`;
    }
    if (["Pruebas", "Validación estática"].includes(e.author) && e.revision && Number.isInteger(e.exit_code)) {
      return `<div class="sys-pill-row"${evAttr}>
        <div class="sys-pill ${e.exit_code ? "notice" : ""}">${esc(e.author)} · ${esc(e.text)}
          <code>${esc(e.revision.slice(0, 10))}</code>
        </div></div>`;
    }
    if (isTechnical) {
      const ev = e.evidence || null;
      const tag = ev && (ev.sha || ev.revision || ev.verified_sha) ? ` <code>${esc((ev.verified_sha || ev.sha || ev.revision).slice(0, 10))}</code>` : "";
      return `<div class="sys-pill-row"${evAttr}><div class="sys-pill">${esc(e.text.split("\n")[0])}${tag}</div></div>`;
    }
    if (e.author === "Dekaz" || e.coordination || e.consultation) {
      return `<div class="sys-pill-row"${evAttr}><div class="sys-pill">⚙️ ${esc(e.text.split("\n")[0])}</div></div>`;
    }
    if (S.showTechLogs) {
      return `<div class="sys-pill-row"${evAttr}><div class="sys-pill">${esc(e.author)} · ${esc(e.text.split("\n")[0])}</div></div>`;
    }
    return "";
  }

  const rowCls = isDekaz ? "mine dekaz-mine" : isMine ? "mine" : "theirs";
  const time = `<time class="bubble-time">${fmtTime(e.at)}</time>`;
  const quoteHtml = e.quote ? `
    <div class="quote-block" onclick="scrollToEvent(${Number(e.quote.id)})">
      <div class="quote-author">${esc(e.quote.author)}</div>
      <div class="quote-text">${esc(e.quote.text)}</div>
    </div>` : "";

  let headerHtml = "";
  if (isMine) {
    const who = isDekaz ? "Dekaz" : "MASTER";
    const badge = isDekaz ? "Dot personal" : "Propietario";
    headerHtml = `
      <div class="bubble-header">
        <span class="sender-name">${who}</span>
        <span class="sender-badge">${badge}</span>${time}
      </div>`;
  } else {
    const stageTxt = e.stage || (e.specialist ? "Consulta especializada" : "");
    const roleTxt = roleLabel(e.profile || e.evidence?.role) || "Agente";
    const editable = e.member && S.room?.members?.some(m => m.id === e.member);
    const author = editable ? `<button class="sender-link" data-id="${esc(e.member)}" onclick="openEditAgent(this.dataset.id)">${esc(e.author)}</button>` : esc(e.author);
    headerHtml = `
      <div class="bubble-header">
        <span class="sender-name">${author}</span><span class="sender-badge">${esc(roleTxt)}</span>
        ${stageTxt ? `<span class="sender-model">${esc(stageTxt)}</span>` : ""}
        <span class="sender-model" title="${esc(e.route_reason || 'Modelo registrado en este mensaje')}">${esc(e.model ? agentConnection(e.provider, e.model) : 'Modelo no registrado')}</span>${time}
      </div>`;
  }

  const ev = e.evidence || null;
  const evParts = (!isMine && ev) ? [
    ev.kind && ev.kind !== "chat_reply" ? ev.kind : "",
    ev.file || "",
    ev.sha ? ev.sha.slice(0, 10) : (ev.revision ? ev.revision.slice(0, 10) : ""),
    S.showTechLogs && ev.run_id ? ev.run_id.slice(0, 16) : "",
    ev.duration ? `duración: ${ev.duration}` : "",
    ev.decision || "",
  ].filter(Boolean) : [];
  const evBar = evParts.length ? `<div style="margin-top:6px;font-size:11px;color:var(--muted);background:var(--input-bg);padding:4px 8px;border-radius:8px">${esc(evParts.join(" · "))}</div>` : "";
  const support = Array.isArray(e.specialist_sources) && e.specialist_sources.length ?
    `<details class="drawer-extra"><summary>Consultas del equipo (${e.specialist_sources.length})</summary>${e.specialist_sources.map(src =>
      `<p><strong>${esc(src.name)}</strong> · ${esc(src.summary)}</p>`).join("")}</details>` : "";

  let checkHtml = "";
  if (isMaster) {
    checkHtml = `<span data-receipt-for="${Number(e.id)}">${receiptBadgeHtml(e.receipt, e.read_by)}</span>`;
  } else if (isDekaz) {
    checkHtml = `<span>Canal Dekaz</span> <span class="checks read">✓</span>`;
  }

  const avatarNode = agentAvatar({name:e.author, color:isDekaz ? "#167567" : isMaster ? "#4548ad" : e.color}, "msg-avatar");

  return `
    <div class="msg-row ${rowCls}"${evAttr}>
      ${avatarNode}
      <div class="msg-col">
        <div class="bubble">
          ${headerHtml}
          ${quoteHtml}
          <div class="bubble-text">${renderMarkdown(e.text)}</div>
          ${isAgent ? messageFiles(e) : ""}
          ${evBar}
          ${support}
          <div class="bubble-foot">
            ${checkHtml}
            <button class="reply-btn-inline" data-author="${esc(isMaster ? 'MASTER' : isDekaz ? 'Dekaz' : e.author)}" data-preview="${esc(e.text.split("\n")[0].slice(0, 60))}" onclick="setReply(${Number(e.id)}, this.dataset.author, this.dataset.preview)">↩ Responder</button>
          </div>
        </div>
      </div>
    </div>`;
}

function repoIdentity(r) {
  const repo = r.github_repo;
  const linked = typeof repo === "string" && /^[\w-]+\/[\w.-]+$/.test(repo) && !repo.endsWith(".");
  const source = linked ? `<a href="https://github.com/${esc(repo)}" target="_blank" rel="noopener noreferrer" title="Abrir ${esc(repo)} en GitHub">${icon("github")}<b>${esc(r.name === repo ? 'GitHub' : repo)}</b> ↗</a>` :
    `<span>${icon("folder")}<b>Proyecto local</b></span>`;
  const target = r.kit_status?.target;
  return source + (target ? `<span title="Rama de destino: ${esc(target)}">${icon("branch")}<b>${esc(target)}</b></span>` : "");
}

function updateRoomHeader(r) {
  const title = document.getElementById("headerTitle");
  title.title = title.textContent = r.name;
  document.getElementById("headerRepo").innerHTML = repoIdentity(r);
  document.getElementById("btnPersonalDot").textContent = r.personal_dot_enabled ? "Mi Dot · Canal activo" : "Mi Dot de ChatGPT";
  const dot = document.getElementById("headerDot");
  const sub = document.getElementById("headerSubtitle");
  const a = r.automation || {};
  if (r.blocked) {
    dot.className = "status-dot paused";
    sub.textContent = a.detail || "Grupo en pausa";
  } else if (r.live && r.live.active) {
    dot.className = "status-dot typing";
    const qTxt = r.live.queued && r.live.queued.length ? ` (después: @${r.live.queued.join(", @")})` : "";
    sub.textContent = `${r.live.name} está ${r.live.stage}${qTxt}`;
  } else {
    dot.className = "status-dot";
    sub.textContent = a.can_integrate ? "Pendiente de tu decisión" :
      a.status === "permission" ? "Permiso pendiente" :
      a.active ? (a.detail || "Coordinación automática") :
      r.job_card?.state === "error" ? "Intervención incompleta" :
      r.paperclip?.active_execution ? `Tarea · ${r.paperclip.active_execution.title}` :
      r.kit_status?.task ? `Tarea · ${r.kit_status.task.title}` : "Sin actividad";
  }
  const count = r.members.length;
  const advisors = r.engine === "paperclip" ? (r.paperclip?.specialist_profiles || []).length : 0;
  sub.title = sub.textContent = `${count} agente${count === 1 ? '' : 's'}${advisors ? ` + ${advisors} de apoyo` : ''} · ${sub.textContent}`;

  const search = document.getElementById("btnConsultCode");
  search.disabled = S.consultBusy || S.workBusy || searchUnavailable(r);
  search.title = searchUnavailable(r) ? "Disponible al terminar el turno o la tarea" : "Comparar oportunidades de mejora";
  document.getElementById("consultLabel").textContent = S.consultBusy ? "Consultando…" : "Buscar mejoras";
  const decision = r.paperclip?.active_execution?.awaiting_master_approval || (!r.paperclip?.active_execution && r.paperclip?.proposal?.important) || a.can_integrate;
  document.getElementById("btnToggleDrawer").className = `hdr-btn${decision ? ' needs-decision' : ''}`;
  document.getElementById("detailsButtonLabel").textContent = decision ? "Tu decisión" : "Detalles";
  const btnStop = document.getElementById("btnStopResume");
  const pcChain = r.paperclip?.auto_chain;
  const pcStopVisible = r.engine === "paperclip" && (r.paperclip?.active_execution || pcChain?.active || pcChain?.paused || r.live?.active || r.blocked);
  btnStop.style.display = pcStopVisible || (r.blocked && (a.can_resume !== false || a.confirm_stop)) ||
    (!r.blocked && !a.can_integrate && (r.live?.active || a.active || r.job_card?.state === "error")) ? "inline-flex" : "none";
  btnStop.textContent = (r.blocked || pcChain?.paused) ? "Reanudar" : "Pausar";
  const btnFinish = document.getElementById("btnFinishRelease");
  if (btnFinish) {
    const showFinish = r.engine === "paperclip" && Boolean(r.paperclip?.active_execution || pcChain?.active || pcChain?.paused || pcChain?.finishing || r.live?.active || (r.files && r.files.length > 0));
    btnFinish.style.display = showFinish ? "inline-flex" : "none";
    btnFinish.disabled = S.workBusy || Boolean(pcChain?.finishing);
    btnFinish.textContent = pcChain?.finishing ? "⏳ Finalizando…" : "✅ Finalizar versión";
  }
  const retry = document.getElementById("btnRetryTop");
  retry.style.display = r.retry && !r.job_card && !a.active && !r.blocked && !a.can_retry && !r.pending ? "inline-flex" : "none";
  if (r.retry) retry.onclick = () => doRetry(r.retry.message_id);

  const chips = document.getElementById("agentChipsBar");
  const buttons = `<button class="agent-chip" onclick="insertMention('equipo')" title="Mencionar a todo el equipo">${icon("team")} @equipo</button>` +
    r.members.map(m => {
      const facts = agentFacts(r, m);
      const hint = `Mencionar a ${m.name} · ${roleLabel(m.profile)} · ${facts.state} · ${facts.model}`;
      return `<button class="agent-chip" data-name="${esc(m.name)}" data-id="${esc(m.id)}" onclick="insertMention(this.dataset.name)" oncontextmenu="event.preventDefault();openEditAgent(this.dataset.id)" title="${esc(hint)}">${agentAvatar(m, 'chip-av')}${esc(m.name)}</button>`;
    }).join("") + (r.engine === "paperclip" ? `<button class="agent-chip" onclick="insertMention('MASTER_IA')" title="Mencionar al coordinador local">@MASTER_IA</button>` : "");
  if (buttons !== S.chipMarkup) { chips.innerHTML = buttons; S.chipMarkup = buttons; }
}

function applyRoomDelta(delta, scrollBottom = false) {
  if (!S.room || S.room.id !== delta.room_id) return false;
  const slot = document.getElementById("inlineWorkSlot");
  if (!slot) return false;

  // Merge updated metadata cleanly into active room
  for (const k of ["automation", "engine", "paperclip", "team", "team_assessment", "agent_setup", "blocked", "pending",
                   "limits", "usage", "members", "default_recipient", "kit_status", "work", "draft",
                   "job_card", "retry", "live"]) {
    if (k in delta) S.room[k] = delta[k];
  }
  if (delta.budget) S.budget = delta.budget;
  if (delta.room_summary) {
    const idx = S.rooms.findIndex(x => x.id === delta.room_id);
    if (idx >= 0) S.rooms[idx] = delta.room_summary;
  }

  // Append only brand-new events directly to DOM without touching existing nodes
  const existingIds = new Set((S.room.events || []).map(x => x.id));
  for (const e of (delta.events || [])) {
    if (!existingIds.has(e.id)) {
      S.room.events.push(e);
      existingIds.add(e.id);
      if (e.id == null || !document.getElementById(`ev-${e.id}`)) {
        const html = renderEventHtml(e);
        if (html) {
          document.getElementById("emptyConversation")?.remove();
          const day = dayLabel(e.at);
          const separator = day && day !== S.feedDay ? `<div class="feed-day">${esc(day)}</div>` : "";
          slot.insertAdjacentHTML("beforebegin", separator + html);
          S.feedDay = day;
        }
      }
    }
  }
  if (S.room.events.length > 220) S.room.events = S.room.events.slice(-180);

  // Update existing human message receipts in-place
  for (const [idStr, rec] of Object.entries(delta.receipts || {})) {
    const el = document.querySelector(`[data-receipt-for="${idStr}"]`);
    if (el && el.dataset.lastReceipt !== rec) {
      el.dataset.lastReceipt = rec;
      el.innerHTML = receiptBadgeHtml(rec, rec === "read" ? ["agent"] : null);
    }
  }

  slot.innerHTML = workPanel(S.room, true) || "";
  renderLiveBubble(S.room.live);
  updateRoomHeader(S.room);
  renderSidebar();
  renderDrawer(S.room);

  if (scrollBottom) {
    const fc = document.getElementById("feedContainer");
    fc.scrollTop = fc.scrollHeight;
  }
  return true;
}

function renderLiveBubble(live) {
  const slot = document.getElementById("liveStreamSlot");
  if (!slot) return;
  if (!live || !live.active) {
    slot.innerHTML = "";
    return;
  }
  const bodyHtml = live.partial && !S.room?.kit_status?.task
    ? `<div class="bubble-text">${renderMarkdown(live.partial)}</div>`
    : `<div class="typing-dots"><span></span><span></span><span></span></div>`;
  const member = S.room?.members?.find(m => isLiveMember(live, m));
  const role = roleLabel(member?.profile || live.profile) || live.role || "Agente";
  slot.innerHTML = `
    <div class="msg-row theirs">
      ${agentAvatar(live, "msg-avatar")}
      <div class="msg-col">
        <div class="bubble">
          <div class="bubble-header">
            <span class="sender-name">${esc(live.name)}</span><span class="sender-badge">${esc(role)}</span>
            <span class="agent-state working">${esc(live.stage)}</span><span class="sender-model">${esc(liveModel(live))}</span>
          </div>
          ${bodyHtml}
        </div>
      </div>
    </div>`;
  const fc = document.getElementById("feedContainer");
  if (fc.scrollHeight - fc.scrollTop - fc.clientHeight < 220) {
    fc.scrollTop = fc.scrollHeight;
  }
}

function actionButton(kind, label, primary = false, disabled = false) {
  return `<button class="${primary ? 'btn-primary' : 'btn-secondary'}" data-work="${esc(kind)}" ${S.workBusy || disabled ? 'disabled' : ''}>${esc(label)}</button>`;
}

// One decision model for the conversation and the drawer. Never infer approval
// or permission to retry from a message, including text generated by an agent.
function canWithdraw(r) {
  const a = r?.automation;
  return Boolean(a?.can_withdraw && a.sha && r.kit_status?.task?.id &&
    !r.pending && !r.live?.active);
}

function workPanel(r, inline) {
  if (r.engine === "paperclip" && r.paperclip?.active_execution) {
    const ex = r.paperclip.active_execution;
    const isErr = ["blocked", "review_stop", "uncertain"].includes(ex.state);
    const isDone = ex.can_integrate;
    const cls = isDone ? "approved" : isErr ? "error" : "neutral";
    const statusLabels = {
      ready: "Listo para avanzar",
      running: "Ejecutando en Hermes…",
      blocked: "Detenido · requiere reanudar",
      paused: "En pausa",
      uncertain: "Conexión incierta · reconcilia antes de repetir",
      review_stop: "Detenido tras 2 rechazos",
      approved: "Aprobado · listo para integrar",
      awaiting_master_approval: "Cambio grande · requiere aprobación de MASTER",
      awaiting_pr_checks: "Esperando checks de PR en GitHub",
      retry_pending: "Preparando reintento compacto",
    };
    const btns = [];
    if (["paused", "blocked", "retry_pending"].includes(ex.state)) {
      btns.push(`<button class="btn-primary" onclick="paperclipAction('resume')">▶ Reanudar</button>`);
    }
    if (ex.awaiting_master_approval) {
      btns.push(`<button class="btn-primary" onclick="paperclipAction('approve-large', {sha:'${esc(ex.approved_sha || ex.head_sha)}'})">👑 Aprobar cambio grande (MASTER)</button>`);
    }
    if (ex.can_integrate && !ex.awaiting_master_approval) {
      btns.push(`<button class="btn-primary" onclick="paperclipAction('integrate', {sha:'${esc(ex.approved_sha)}'})">🚀 Integrar cambio</button>`);
    }
    btns.push(`<button class="btn-secondary" onclick="paperclipAction('reconcile')">🔁 Reconciliar</button>`);
    btns.push(`<button class="btn-secondary" onclick="paperclipAction('cancel')">⛔ Cancelar</button>`);
    const largeInfo = (ex.large_change_reasons || []).length ? ` · ${ex.large_change_reasons.join(" ")}` : "";
    const det = (statusLabels[ex.state] || ex.state) + largeInfo + (ex.last_error ? ` · ${ex.last_error}` : "");
    return `<div class="work-card ${cls}${inline ? ' inline' : ''}">
      <div class="work-title">Paperclip · ${esc(ex.path)} · ${esc(ex.phase)} (${esc(ex.owner)})</div>
      <div class="work-detail">${esc(ex.title)}</div>
      <div class="work-note">${esc(det)}</div>
      <div class="work-actions">${btns.join("")}</div>
    </div>`;
  }
  const proposal = r.engine === "paperclip" ? r.paperclip?.proposal : null;
  if (proposal && !inline) {
    return `<section class="work-status" data-tone="${proposal.important ? 'error' : 'neutral'}">
      <div class="rich-card-title">${proposal.important ? 'Tu decisión · cambio importante' : 'Propuesta lista'}</div>
      <div class="work-note">${esc(proposal.title)} · <code>${esc(proposal.path)}</code></div>
      ${proposal.detail ? `<div class="work-note">${esc(proposal.detail)}</div>` : ''}
      <details><summary>Qué se va a comprobar</summary><ul>${(proposal.criteria || []).map(c => `<li>${esc(c)}</li>`).join('')}</ul></details>
      <div class="card-actions"><button class="btn-primary" onclick="startPaperclipProposal(this)"
        ${searchUnavailable(r) || S.workBusy ? 'disabled' : ''}>${proposal.important ? 'Aprobar e iniciar' : 'Iniciar propuesta'}</button></div>
    </section>`;
  }
  const next = r.engine === "paperclip" ? r.paperclip?.next_step : null;
  if (next && !inline) {
    const action = next.kind === "discovery" ? actionButton("discover", "Continuar con el equipo", true, searchUnavailable(r)) :
      next.kind === "prototype" ? actionButton("preparePrototype", "Preparar encargo", true, searchUnavailable(r)) : "";
    return `<section class="work-status"><div class="rich-card-title">${esc(next.title)}</div>
      <div class="work-note">${esc(next.detail)}</div>${action ? `<div class="card-actions">${action}</div>` : ''}</section>`;
  }
  const a = r.automation || {}, st = r.kit_status || {}, t = st.task;
  const jc = r.job_card, draft = r.draft?.report, live = r.live?.active;
  const path = a.path || r.work?.path || jc?.path || draft?.path;
  const target = a.target || st.target;
  const button = actionButton, actions = [];
  let title = "", detail = "", extra = "", tone = "neutral";
  if (r.pending) {
    title = "Queda una operación de Git pendiente";
    detail = "Recupérala antes de volver a pedir el cambio.";
    actions.push(button("replay", "Recuperar operación", true));
  } else if (st.error) {
    title = "No se pudo comprobar el proyecto";
    detail = st.error; tone = "error";
    actions.push(button("refresh", "Actualizar estado", true));
  } else if (r.blocked || st.paused) {
    title = "Trabajo en pausa";
    detail = a.detail || st.paused?.reason || "Conservamos el historial y la tarea.";
    if (a.confirm_stop) actions.push(button("confirmStop", "Comprobar la parada externa", true));
    else if (r.blocked && a.can_resume !== false) actions.push(button("resume", "Reanudar", true));
    if (canWithdraw(r)) {
      extra = '<div class="work-note">La cancelación conserva la rama y el historial de revisiones. Después puedes encargar otra mejora distinta.</div>';
      actions.push(button("withdraw", "Cancelar mejora", a.can_resume === false));
    }
  } else if (a.status === "permission") {
    title = "El equipo necesita tu permiso";
    detail = a.detail || "Para trabajar en este archivo los agentes necesitan enviarlo al proveedor configurado. Puede generar gasto.";
    if (a.path && a.sha) actions.push(button("authorize", "Autorizar este archivo y continuar", true));
    actions.push(t ? button("stop", "Pausar") : button("cancel", "Cancelar borrador"));
  } else if (a.can_integrate && a.sha && target) {
    tone = "approved";
    title = "Mejora revisada";
    detail = a.detail || "Tú decides si quieres integrar este cambio.";
    extra = `<div class="work-note">${a.reviewer ? `Revisión de ${esc(a.reviewer)} · ` : ''}<code>${esc(a.sha.slice(0, 10))}</code></div>` +
      (a.tests ? `<div class="work-note">${esc(a.tests)}</div>` : "");
    if (a.diff) actions.push(button("diff", "Ver cambios"));
    actions.push(button("integrate", `Integrar en ${target}`, true), button("changes", "Pedir ajustes"));
    if (r.work) actions.push(button("stop", "Pausar"));
  } else if ((jc?.state === "error" || a.can_retry || a.status === "error") && !live) {
    tone = "error";
    title = jc?.agent ? `${jc.agent} no completó el turno` : "El turno no pudo completarse";
    const notice = (r.events || []).slice().reverse().find(e => e.notice && jc?.run && e.run === jc.run);
    detail = a.detail || jc?.error || notice?.text || "La respuesta no se puede entregar. Consulta el aviso de este turno.";
    if (a.can_retry) actions.push(button("retry", "Reintentar este turno", true));
    else if (a.can_start && !jc) actions.push(button("auto", "Continuar automáticamente", true));
    if (jc?.candidate) actions.push(button("apply", "Recuperar entrega guardada", true));
    if (jc && !jc.candidate) actions.push(button("discard", "Descartar intento"));
    if (t && !jc?.candidate) actions.push(button("stop", "Pausar"));
  } else if (jc?.state === "ready" && !a.active && !live) {
    const review = jc.phase === "verify";
    title = review ? `${jc.agent} ${jc.decision === "approve" ? "propone aprobar" : "pide correcciones"}` :
      `Propuesta de ${jc.agent}`;
    detail = jc.text || (review ? "Comprueba el dictamen antes de registrarlo." : "Comprueba el cambio antes de guardarlo en la rama de trabajo.");
    if (jc.diff) actions.push(button("diff", "Ver cambios"));
    if (review || jc.diff) actions.push(button("apply", review ? "Registrar revisión" : "Confirmar y entregar al Kit", true));
    actions.push(button("discard", "Descartar propuesta"));
  } else if (a.active || (live && t)) {
    title = t?.title || "Coordinación en curso";
    detail = a.detail || (live ? `${r.live.name} · ${r.live.stage}` : "El equipo coordina el siguiente turno.");
    actions.push(button("stop", "Pausar"));
  } else if (t) {
    const labels = {define:"Confirmar criterios", execute:"Pedir cambio al agente", verify:"Pedir revisión independiente", close:"Comprobar integración existente"};
    title = t.title;
    detail = a.detail || (t.phase === "close" ? "Queda comprobar que la rama contiene la versión aprobada." : "");
    const owner = (r.team || []).find(m => m.assigned && m.profile === t.owner);
    extra = `<div class="work-note">${esc(owner?.name || t.owner)} · ${esc((t.head || "").slice(0, 10))}</div>`;
    if (a.can_start) actions.push(button("auto", "Continuar automáticamente", true));
    if (!a.active && !jc && !live && r.work && labels[t.phase])
      actions.push(button("turn", labels[t.phase], !a.can_start));
    if (r.work && !jc?.candidate) actions.push(button("stop", "Pausar"));
    if (a.diff) actions.push(button("diff", "Ver cambios"));
  } else if (draft) {
    title = draft.title;
    detail = draft.fact || a.detail || "Propuesta lista para revisar.";
    if (draft.line) extra = `<div class="work-note">Línea ${esc(draft.line)}${draft.symbol ? " · " + esc(draft.symbol) : ""}</div>`;
    if (a.can_start) actions.push(button("auto", "Empezar mejora", true));
    actions.push(button("draft", "Ajustar propuesta", !a.can_start), button("file", "Ver archivo"));
  } else if (a.flow?.estado === "integrada") {
    if (inline) return "";
    title = "Tarea integrada y comprobada";
    detail = a.flow.siguiente_accion;
    tone = "approved";
  } else if (a.flow?.estado === "bloqueada") {
    title = "Encargo bloqueado";
    detail = a.flow.bloqueo;
    tone = "error";
  } else {
    if (inline) return "";
    title = S.prefs.auto_work === false ? "Conversación manual" : "A la espera de un encargo";
    detail = a.delegated ? "Dekaz puede iniciar la mejora que elija el equipo." :
      S.prefs.auto_work === false ? "Puedes revisar una idea antes de empezar." : "El equipo comparará opciones cuando pidas una mejora.";
    return `<section class="work-status work-idle"><span class="metric-icon">${icon('code')}</span>
      <div><strong>${esc(title)}</strong><p>${esc(detail)}</p></div></section>` +
      (live ? "" : `<div class="work-shortcuts">${button('inspect', 'Buscar mejoras', false, S.consultBusy || searchUnavailable(r))}${button('manual', 'Definir manualmente')}</div>`);
  }
  const flow = a.flow || {};
  if (flow.responsable) extra += `<div class="work-note">Responsable: ${esc(flow.responsable)}</div>`;
  if (flow.siguiente_accion && flow.siguiente_accion !== detail)
    extra += `<div class="work-note">Siguiente paso: ${esc(flow.siguiente_accion)}</div>`;
  if (flow.cambio && !t) extra += `<div class="work-note"><code>${esc(flow.cambio.slice(0, 10))}</code></div>`;
  return `<section class="work-status ${inline ? 'rich-card work-inline' : ''}" data-tone="${tone}">
    <div class="rich-card-title">${esc(title)}</div>
    ${path ? `<div class="work-note"><code>${esc(path)}</code></div>` : ""}
    ${detail ? `<div class="work-note">${esc(detail)}</div>` : ""}
    ${extra}
    ${actions.length ? `<div class="card-actions">${actions.join("")}</div>` : ""}
  </section>`;
}

function roleLabel(role, team = S.room?.team) {
  return team?.find(p => p.profile === role)?.role_name || S.catalog_profiles[role] || role;
}

function agentConnection(provider, model) {
  const known = {openai:"OpenAI", free:"Gratis", openrouter:"OpenRouter", gemini:"Gemini", groq:"Groq", ollama:"Ollama", deepseek:"DeepSeek", hermes:"Hermes", paperclip:"Paperclip"};
  const name = known[provider] || S.connections.find(c => c.id === provider)?.label?.split(" (")[0] || provider;
  return [name, /^(auto|smart)$/i.test(model) ? "Auto" : model].filter(Boolean).join(" · ");
}

function isLiveMember(live, p) {
  return !!live?.active && (live.mid && p.id ? live.mid === p.id : live.name === p.name);
}

function liveModel(live) {
  const known = live.model && !/^(auto|smart)$/i.test(live.model);
  return agentConnection(live.provider, known ? live.model : "Modelo por confirmar");
}

function agentFacts(r, p) {
  const inTurn = isLiveMember(r.live, p);
  const active = inTurn || (!r.live && !!p.active);
  const queued = (r.live?.queued || []).includes(p.name);
  const assigned = !!p.assigned || (r.engine === "paperclip" && (r.paperclip?.task_participants || []).some(m => m.name === p.name));
  const failed = p.supportStatus === "error";
  const state = active ? (r.live?.stage || "En turno") : queued ? "En cola" : failed ? "Falló la consulta" :
    assigned ? "En tarea · sin turno" : p.vacant ? "Sin agente vinculado" : p.planned ? "En reserva" : p.onDemand ? "Bajo demanda" : "Sin actividad";
  const model = inTurn ? liveModel(r.live) : agentConnection(p.provider, p.model || "Sin configurar");
  return {active, assigned, state, model, tone:active ? "working" : failed ? "error" : (queued || assigned) ? "waiting" : ""};
}

function drawTeam(r) {
  const memBox = document.getElementById("drawerMembers");
  const roster = r.members || [], profiles = r.team || [];
  const people = roster.map(m => {
    const profile = profiles.find(p => p.name === m.name && p.profile === m.profile);
    return {...profile, ...m};
  });
  for (const p of profiles) {
    if (!people.some(m => m.name === p.name && m.profile === p.profile)) people.push({...p, vacant:!p.provider});
  }
  if (r.engine === "paperclip") {
    for (const p of r.paperclip?.available_profiles || []) {
      const match = people.find(m => (m.id && m.id === p.member_id) || m.name === p.name);
      if (!match) people.push({...p, profile:p.role_profile_id || p.profile_id, role_name:p.role, model:p.requested_model || p.model});
      else if (match.vacant) Object.assign(match, {vacant:false, provider:p.provider, model:p.requested_model || p.model});
    }
    for (const p of r.paperclip?.specialist_profiles || []) {
      const existing = people.find(m => m.name === p.name);
      const status = {supportStatus:p.status, supportDetail:p.detail};
      if (existing) Object.assign(existing, status);
      else people.push({...p, ...status, profile:p.profile_id, role_name:p.role, onDemand:true});
    }
  }
  const groups = {project:people, task:people.filter(p => agentFacts(r,p).assigned), now:people.filter(p => agentFacts(r,p).active)};
  if (r.live?.active && !groups.now.some(p => p.name === r.live.name)) {
    const specialist = r.automation?.needs?.find(n => n.name === r.live.name);
    const liveSupport = {...r.live, active:true, profile:specialist?.skill || r.live.profile || r.live.role || "Agente",
                         reason:specialist?.reason, deliverable:specialist?.deliverable};
    groups.now.push(liveSupport);
    if (r.live.phase === "advice") people.push(liveSupport);
  }
  const labels = {project:"Todos", task:"En tarea", now:"Ahora"};
  const titles = {project:"Agentes del proyecto", task:"Agentes en tarea", now:"En turno"};
  document.getElementById("agentListTitle").textContent = `${titles[S.teamView]} (${groups[S.teamView].length})`;
  const filter = document.getElementById("teamTabs");
  filter.innerHTML = Object.keys(labels).map(key =>
    `<option value="${key}">${labels[key]} (${groups[key].length})</option>`).join("");
  filter.value = S.teamView;
  const open = new Set(Array.from(memBox.querySelectorAll("details[open]"), el => el.dataset.name));
  const line = (label, value) => value ? `<p><strong>${esc(label)}</strong> · ${esc(value)}</p>` : "";
  memBox.innerHTML = groups[S.teamView].map(p => {
    const editable = roster.find(m => m.name === p.name && m.profile === p.profile);
    const facts = agentFacts(r, p);
    const notes = r.paperclip?.memory?.agent_notes || {};
    const count = Number(notes[(p.name || "").toLowerCase()] || notes[`specialist:${p.profile}`] || 0);
    return `<details class="team-profile" data-name="${esc(p.name)}" ${open.has(p.name) ? 'open' : ''}>
      <summary class="member-card">${agentAvatar(p, "avatar-circle")}
        <span class="member-info"><span class="member-name">${esc(p.name)}
          <span class="team-role">${esc(p.role_name || roleLabel(p.profile, profiles) || 'Agente')}</span></span>
          <span class="agent-facts"><span class="agent-state ${facts.tone}">${esc(facts.state)}</span>
          <span class="team-model" title="${facts.active ? 'Modelo del turno' : 'Modelo configurado'}">${icon('model')}${esc(facts.model)}</span></span>
          ${p.supportDetail && !facts.active ? `<span class="member-sub team-role">${esc(p.supportDetail)}</span>` : ''}
        </span>
      </summary><div class="profile-body">
      ${line("Motivo", p.reason)}${line("Responsabilidad", p.responsibility)}${line("Entrega", p.deliverable)}
      ${line("Cuándo interviene", p.activation)}
      ${count ? line("Memoria privada", `${count} notas de esta sala`) : ''}
      ${facts.active ? line("Modelo configurado", agentConnection(editable?.provider, editable?.model)) : ""}
      ${editable ? `<button class="icon-pill" data-id="${esc(editable.id)}" onclick="openEditAgent(this.dataset.id)">${esc(editable.avatar || '')} Configurar agente</button>` : ""}
      ${p.onDemand && p.profile !== 'review' ? `<button class="icon-pill" data-profile="${esc(p.profile)}" onclick="insertMention(this.dataset.profile)">Consultar</button>` : ""}
      </div></details>`;
  }).join("") || `<p class="work-note">${({project:"Analiza el proyecto para configurar el equipo.", task:"Sin asignaciones en esta tarea.", now:"Nadie está trabajando ahora."})[S.teamView]}</p>`;
  const needs = r.automation?.needs || [];
  const states = {pending:"Pendiente", active:"En curso", prepared:"Preparada", running:"En curso",
    blocked:"Bloqueada", done:"Finalizada", ready:"Lista", complete:"Finalizada", completed:"Finalizada",
    requested:"Solicitada", queued:"En cola", answered:"Resuelta", error:"Error"};
  document.getElementById("drawerNeeds").innerHTML = needs.length ? "<strong>Consultas especializadas</strong>" +
    needs.map(n => `<details class="team-profile"><summary>${esc(n.name || n.skill)} · ${esc(states[n.status] || n.status)}</summary>
      ${line("Especialidad", n.skill)}${line("Motivo", n.reason)}${line("Entrega", n.deliverable)}</details>`).join("") : "";
  const lock = searchUnavailable(r) || r.automation?.active;
  document.getElementById("btnTeamAnalysis").disabled = !!lock || S.workBusy || S.consultBusy;
  const assessment = r.team_assessment;
  const levels = {low:"bajo",medium:"medio",high:"alto"};
  const complexity = {low:"baja",medium:"media",high:"alta"};
  const setup = r.agent_setup;
  const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const result = setup && setup.revision === assessment?.revision
    ? `${count(setup.total,"ficha")} · ${count(setup.updated,"actualizada")} · ${count(setup.created,"nueva")} · ${setup.preserved} sin cambios`
    : "";
  document.getElementById("teamAnalysisHelp").textContent = lock ? "Podrás ajustar el equipo entre tareas." : result;
  document.getElementById("projectAssessment").textContent = assessment ?
    `Revisión ${assessment.revision.slice(0,10)} · Complejidad ${complexity[assessment.complexity]} · Riesgo ${levels[assessment.risk]}` : "";
}

function setDetailView(view) {
  S.detailView = view;
  const activity = view === "activity";
  document.getElementById("showTeam").ariaPressed = String(!activity);
  document.getElementById("showActivity").ariaPressed = String(activity);
  document.getElementById("detailsTeam").hidden = activity;
  document.getElementById("detailsActivity").hidden = !activity;
}

function renderDrawer(r) {
  drawTeam(r);
  const pendingDecision = r.paperclip?.active_execution?.awaiting_master_approval ? r.paperclip.active_execution.approved_sha :
    r.paperclip?.proposal?.important ? r.paperclip.proposal.based_on : r.automation?.can_integrate ? r.automation.sha : null;
  const decisionKey = pendingDecision ? `${r.id}:${pendingDecision}` : null;
  if (decisionKey && S.decisionPanelKey !== decisionKey && typeof window !== "undefined" && window.matchMedia("(min-width: 960px)").matches) {
    document.getElementById("infoDrawer").classList.remove("collapsed");
    document.getElementById("btnToggleDrawer").ariaExpanded = "true";
  }
  S.decisionPanelKey = decisionKey;
  setDetailView(S.detailView);
  document.getElementById("recentActivity").innerHTML = (r.events || []).slice(-6).reverse().map(e =>
    `<li><time>${fmtTime(e.at)}</time><strong>${esc(e.author)}</strong><p>${esc(e.text.split("\n")[0].slice(0,110))}</p></li>`
  ).join("") || `<li class="work-note">Todavía no hay actividad en esta sala.</li>`;
  document.getElementById("delegationHint").hidden = !r.automation?.delegated;
  const t = r.kit_status?.task;
  const a = r.automation || {};
  const phases = {define:"Preparación", execute:"Desarrollo", verify:"Revisión", close:"Integración"};
  document.getElementById("kitPhaseBadge").textContent = r.pending ? "Recuperación" :
    r.blocked ? "En pausa" : a.status === "permission" ? "Permiso" :
    a.can_integrate ? "Tu decisión" : r.job_card?.state === "error" ? "Incompleta" :
    r.paperclip?.active_execution?.awaiting_master_approval || r.paperclip?.proposal?.important ? "Tu decisión" :
    phases[r.paperclip?.active_execution?.phase || t?.phase] || (r.paperclip?.proposal ? "Propuesta" : a.active ? "En curso" : "Disponible");
  document.getElementById("drawerWorkBox").innerHTML = workPanel(r, false);
  document.getElementById("btnOpenLimits").disabled = limitsUnavailable(r);
  document.getElementById("btnOpenLimits").title = r.work ? "Amplía las intervenciones o la reserva de salida" : "Configura la ronda";
  document.getElementById("btnNewDebateDrawer").disabled = !!(r.pending || r.job_card || r.blocked || r.live?.active || r.kit_status?.running?.length);

  const u = r.usage, lim = r.limits, b = S.budget || {};
  const pc = r.paperclip || {};
  const pcExec = pc.active_execution;
  const pcPartial = !!(b.partial_coverage || pc.spend?.partial_coverage);
  const mem = pc.memory || {room_notes: 0, agent_notes: {}};
  const agentMemCount = Object.values(mem.agent_notes || {}).reduce((acc, n) => acc + Number(n || 0), 0);
  document.getElementById("drawerEngine").innerHTML = `
    <div style="margin-bottom:9px;padding:9px 11px;border-radius:12px;background:var(--input-bg)">
      <div style="display:flex;justify-content:space-between;align-items:center;font-weight:700;color:var(--ink);font-size:12.5px;margin-bottom:6px">
        <span>Motor de esta sala</span>
        <span class="sender-badge">${r.engine === "paperclip" ? "Paperclip + Hermes" : "DotKit local"}</span>
      </div>
      <div style="font-size:11.5px;line-height:1.45;margin-bottom:6px">
        <div>Disponibles: <strong>${(pc.available_profiles || []).length}</strong> · En tarea: <strong>${(pc.task_participants || []).length}</strong> · En curso: <strong>${pcExec ? esc(pcExec.phase + " (" + pcExec.owner + ")") : (pc.chat_run ? esc("chat (" + pc.chat_run.agent + ")") : "ninguna")}</strong></div>
        <div>Memoria sala: <strong>${Number(mem.room_notes || 0)}</strong> · Memoria agentes: <strong>${agentMemCount}</strong></div>
      </div>
      <div style="display:flex;gap:5px;flex-wrap:wrap">
        <button class="icon-pill" onclick="createNewProjectChat()">💬 Nuevo chat</button>
        <button class="icon-pill" onclick="createLocalBackup()">💾 Respaldo</button>
        <button class="icon-pill" onclick="paperclipAction('health')">🩺 Salud</button>
        <button class="icon-pill" onclick="paperclipAction('sync')">${r.engine === "paperclip" ? "Sincronizar equipo" : "Activar Paperclip + Hermes"}</button>
        ${r.engine === "paperclip" ? `<button class="icon-pill" onclick="paperclipAction('coordinator')">${pc.coordinator?.primary ? 'Volver a seleccionar MASTER IA' : 'Hacer a MASTER IA principal en Paperclip'}</button>` : ''}
        ${(pc.pending_approvals || []).length ? `<button class="icon-pill" onclick="paperclipAction('approve-onboarding')">✅ Aprobar alta</button>` : ""}
        ${pcExec && ["paused", "blocked", "retry_pending"].includes(pcExec.state) ? `<button class="icon-pill" onclick="paperclipAction('resume')">▶ Reanudar</button>` : ""}
        ${pcExec ? `<button class="icon-pill" onclick="paperclipAction('reconcile')">🔁 Reconciliar</button>` : ""}
        ${pcExec && pcExec.awaiting_master_approval ? `<button class="icon-pill" onclick="paperclipAction('approve-large', {sha:'${esc(pcExec.approved_sha || pcExec.head_sha)}'})">👑 Aprobar (MASTER)</button>` : ""}
        ${pcExec && pcExec.can_integrate && !pcExec.awaiting_master_approval ? `<button class="icon-pill" onclick="paperclipAction('integrate', {sha:'${esc(pcExec.approved_sha)}'})">🚀 Integrar</button>` : ""}
        ${pcExec ? `<button class="icon-pill" onclick="paperclipAction('cancel')">⛔ Cancelar</button>` : ""}
      </div>
    </div>`;
  document.getElementById("drawerUsage").innerHTML = `
    <div class="spend-card"><span class="metric-icon">${icon('chart')}</span><div class="spend-body">
      <div><strong>Gasto total estimado</strong><strong>$${Number(b.spent_usd || 0).toFixed(4)}</strong></div>
      <div><small>En caché · ${Number(b.cached_tokens || 0)} tok</small>${pcPartial ? '<small>Cobertura parcial</small>' : ''}</div>
    </div></div>`;
  document.getElementById("roundDetails").innerHTML = `
    <div>Intervenciones en ronda · <strong>${Number(u.count)} / ${Number(lim.calls)}</strong></div>
    ${u.count >= lim.calls ? '<div>Límite de intervenciones alcanzado. Pulsa Ajustar para ampliarlo.</div>' : ''}
    <div>Tokens de la ronda · <strong>${Number(u.tokens || 0)}</strong></div>
    <div>Salida por llamada · <strong>${Number(lim.output)} tokens</strong></div>
    <div>Salida reservada · <strong>${Number(u.reserved)} / ${Number(lim.total)}</strong></div>
    ${t ? `<div>Intentos del turno · <strong>${Number(t.attempts)} / ${Number(r.kit_status.limits?.max_attempts)}</strong></div>` : ""}
    <div style="margin-top:6px;font-size:11px;word-break:break-all">Repo: <code>${esc(r.root)}</code></div>
  `;
}

async function createNewProjectChat() {
  if (!S.room) return;
  const title = prompt("Nombre para el nuevo chat independiente en este proyecto (opcional):", "");
  if (title === null) return;
  try {
    const res = await api("/api/rooms/new-chat", { room_id: S.room.id, title });
    S.rooms = res.rooms;
    S.room = res.active_room;
    renderSidebar();
    renderRoom(true);
    toast("Nueva sala creada para el proyecto");
  } catch (e) {
    toast(e.message, true);
  }
}

async function createLocalBackup() {
  try {
    const res = await api("/api/backup/create", {});
    toast("Respaldo guardado: " + (res.archive || "ok"));
  } catch (e) {
    toast(e.message, true);
  }
}

async function paperclipAction(action, payload = {}) {
  if (!S.room) return;
  const roomId = S.room.id;
  try {
    const res = await api("/api/paperclip/" + action, { room_id: roomId, ...payload });
    if (res.room && S.room?.id === roomId) {
      S.room = res.room;
      renderRoom(false);
    }
    if (res.budget) S.budget = res.budget;
    toast(action === "coordinator" ? "MASTER IA es el agente principal en Paperclip" : "Paperclip · " + action + " completado");
  } catch (e) {
    toast(e.message, true);
  }
}

async function startPaperclipProposal(button) {
  const p = S.room?.paperclip?.proposal;
  if (!p || button.disabled || searchUnavailable(S.room)) return;
  button.disabled = true;
  try {
    await paperclipAction("start-proposal", { revision:p.revision, event_id:p.based_on });
  } finally {
    button.disabled = false;
  }
}

/* Bootstrapping & Real-time SSE Stream */
async function loadBootstrap(roomId = null, scroll = true) {
  const url = "/api/bootstrap" + (roomId ? `?room_id=${encodeURIComponent(roomId)}` : "");
  const data = await api(url);
  S.prefs = data.prefs;
  if (data.budget) S.budget = data.budget;
  if (data.preferred_provider) S.preferred_provider = data.preferred_provider;
  S.connections = data.connections;
  S.templates = data.templates;
  S.roster = data.roster;
  S.catalog_profiles = data.catalog_profiles;
  S.rooms = data.rooms;
  S.room = data.active_room;
  applyTheme(S.prefs.theme);
  renderSidebar();
  renderRoom(scroll);
}

let currentES = null;
let closingSent = false;

function notifyWindowClosing() {
  if (closingSent) return;
  closingSent = true;
  if (currentES) {
    try { currentES.close(); } catch (_) {}
    currentES = null;
  }
  const url = `/api/closing?token=${encodeURIComponent(TOKEN)}`;
  try {
    if (navigator.sendBeacon) {
      navigator.sendBeacon(url, "");
    } else {
      fetch(url, { method: "POST", keepalive: true, headers: { "X-DotChat-Token": TOKEN } }).catch(() => {});
    }
  } catch (_) {}
}

function connectSSE() {
  if (closingSent) return;
  if (currentES) { try { currentES.close(); } catch (_) {} }
  const es = new EventSource(`/api/stream?token=${encodeURIComponent(TOKEN)}`);
  currentES = es;
  es.addEventListener("live_typing", ev => {
    const pkt = JSON.parse(ev.data);
    const rSum = S.rooms.find(x => x.id === pkt.room_id);
    if (rSum) { rSum.live = pkt.live; renderSidebar(); }
    if (S.room && S.room.id === pkt.room_id) {
      const old = S.room.live;
      S.room.live = pkt.live;
      // Token-only streaming should not replace the roster while someone is reading a profile.
      if (["active","mid","name","stage","provider","model"].some(k => old?.[k] !== pkt.live?.[k]) ||
          JSON.stringify(old?.queued) !== JSON.stringify(pkt.live?.queued)) {
        updateRoomHeader(S.room);
        renderDrawer(S.room);
        document.getElementById("inlineWorkSlot").innerHTML = workPanel(S.room, true) || "";
      }
      renderLiveBubble(pkt.live);
    }
  });
  es.addEventListener("room_update", async ev => {
    const pkt = JSON.parse(ev.data);
    const feed = document.getElementById("feedContainer");
    const readingLatest = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 140;
    if (S.room && S.room.id === pkt.room_id && S.room.events?.length) {
      const lastId = S.room.events.reduce((mx, x) => Math.max(mx, Number(x.id || 0)), 0);
      try {
        const delta = await api(`/api/room/delta?room_id=${encodeURIComponent(S.room.id)}&after_id=${lastId}`);
        if (applyRoomDelta(delta, readingLatest)) return;
      } catch (_) {}
    }
    await loadBootstrap(S.room ? S.room.id : pkt.room_id, readingLatest).catch(() => {});
  });
  es.onerror = () => {
    es.close();
    if (currentES === es) currentES = null;
    if (!closingSent) setTimeout(connectSSE, 1800);
  };
}

/* User Actions */
async function switchRoom(id) {
  document.getElementById("projectSidebar").classList.remove("show-list");
  S.teamView = "project";
  S.detailView = "team";
  S.replyTo = null;
  updateReplyBanner();
  await loadBootstrap(id, true);
}

function setReply(id, author, preview) {
  S.replyTo = { id, author, preview };
  updateReplyBanner();
  document.getElementById("msgInput").focus();
}

function updateReplyBanner() {
  const b = document.getElementById("replyBanner");
  if (!S.replyTo) { b.classList.remove("visible"); return; }
  document.getElementById("replyAuthor").textContent = `Respondiendo a ${S.replyTo.author} (#${S.replyTo.id})`;
  document.getElementById("replyPreview").textContent = S.replyTo.preview;
  b.classList.add("visible");
}

function insertMention(name) {
  const inp = document.getElementById("msgInput");
  const prefix = inp.value && !inp.value.endsWith(" ") ? " " : "";
  inp.value += `${prefix}@${name} `;
  inp.focus();
  autoGrow(inp);
}

function scrollToEvent(id) {
  const el = document.getElementById(`ev-${id}`);
  if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
}

async function sendMessage() {
  if (!S.room) return;
  const inp = document.getElementById("msgInput");
  const text = inp.value.trim();
  if (!text) return;
  const replyId = S.replyTo ? S.replyTo.id : null;
  inp.value = "";
  autoGrow(inp);
  S.replyTo = null;
  updateReplyBanner();
  closeMenus();
  try {
    const res = await api("/api/send", { room_id: S.room.id, text, reply: replyId });
    S.room = res.room;
    S.rooms = res.rooms;
    if (res.budget) S.budget = res.budget;
    renderSidebar();
    renderRoom(true);
  } catch (e) {
    toast(e.message, true);
  }
}

function searchUnavailable(r) {
  return !!(r.work || r.job_card || r.live?.active || r.pending || r.blocked ||
    r.live?.queued?.length || r.kit_status?.task || r.kit_status?.paused || r.kit_status?.running?.length ||
    (r.engine === "paperclip" && (r.paperclip?.active_execution || r.paperclip?.chat_run || r.paperclip?.chat_recovering)));
}

async function doConsult(mode) {
  if (!S.room || S.consultBusy || S.workBusy) return;
  if (mode !== "team" && searchUnavailable(S.room)) return toast("El equipo está ocupado. Se conserva el turno actual.");
  const id = S.room.id;
  S.consultBusy = true;
  updateRoomHeader(S.room);
  renderDrawer(S.room);
  try {
    const res = await api("/api/consult", { room_id: id, mode });
    if (S.room?.id !== id) return;
    S.room = res.room; S.rooms = res.rooms;
    if (res.budget) S.budget = res.budget;
    renderSidebar(); renderRoom(true);
  } catch (e) { toast(e.message, true); }
  finally {
    S.consultBusy = false;
    if (S.room) { updateRoomHeader(S.room); renderDrawer(S.room); }
  }
}

async function doRetry(messageId) {
  try {
    const res = await api("/api/retry", { room_id: S.room.id, message_id: messageId });
    S.room = res.room; S.rooms = res.rooms;
    renderSidebar(); renderRoom(true);
  } catch (e) { toast(e.message, true); }
}

async function workAction(kind, payload = {}) {
  if (!S.room || S.workBusy) return false;
  const id = S.room.id;
  S.workBusy = true;
  document.querySelectorAll("[data-work],#decisionConfirm,#btnStopResume,#btnFinishRelease,#btnTeamAnalysis").forEach(el => el.disabled = true);
  try {
    const endpoint = ["stop","resume"].includes(kind) ? "/api/stop" : `/api/work/${kind}`;
    const body = endpoint === "/api/stop" ? {room_id:id, ...payload} : {room_id:id, ...payload, expected_task:S.room.kit_status?.task?.id || null,
      expected_run:S.room.job_card?.run || null, expected_op:S.room.automation?.receipt || null,
      expected_message:S.room.automation?.request_id || null, expected_state:S.room.kit_status?.state_commit || null};
    if (endpoint === "/api/stop") body.action = kind;
    const res = await api(endpoint, body);
    if (S.room?.id !== id) return false;
    if (kind === "team" && res.team_budget && S.decision?.kind === "team" && S.decision.room === id) {
      const {current, minimum} = res.team_budget;
      S.decision.teamCapacity = {minimum, objective:payload.objective};
      document.getElementById("decisionDetail").innerHTML =
        `<strong>${esc(S.room.name)}</strong><p>El equipo tiene ${esc(current)} puntos de planificación. Para cubrir las necesidades detectadas hacen falta ${esc(minimum)}.</p>
        <p>Estos puntos sirven para asignar perfiles. El gasto estimado y las llamadas por ronda se registran aparte.</p>`;
      document.getElementById("decisionConfirm").textContent = `Configurar con ${minimum} puntos`;
      return false;
    }
    S.room = res.room; S.rooms = res.rooms;
    if (res.budget) S.budget = res.budget;
    if (res.roster) S.roster = res.roster;
    if (res.catalog_profiles) S.catalog_profiles = res.catalog_profiles;
    renderSidebar();
    if (kind === "team") S.teamView = "project";
    return true;
  } catch (e) {
    toast(e.message, true);
    // A lost response may have committed the operation. Read the state once;
    // neither a retry nor another provider call is safe to infer here.
    if (S.room?.id === id) await loadBootstrap(id, false).catch(() => {});
    return false;
  } finally {
    S.workBusy = false;
    document.getElementById("btnStopResume").disabled = false;
    document.getElementById("decisionConfirm").disabled = false;
    renderRoom(S.room?.id === id);
  }
}

function openDecision(kind) {
  if (!S.room || S.workBusy) return;
  if (kind === "team" && (S.consultBusy || searchUnavailable(S.room))) return;
  if (kind === "withdraw" && !canWithdraw(S.room)) return;
  const a = S.room.automation || {};
  const target = a.target || S.room.kit_status?.target;
  const options = {
    team: ["Analizar equipo y ajustar agentes", "Nuevo objetivo del proyecto (opcional)", "Autoconfigurar equipo"],
    changes: ["Pedir ajustes", "¿Qué debe corregir el equipo?", "Enviar al equipo"],
    integrate: ["Confirmar integración", "", `Integrar en ${target}`],
    withdraw: ["Cancelar mejora", "Motivo de la cancelación", "Cancelar y archivar"],
    confirmStop: ["Comprobar la parada externa", "", "He comprobado la parada. Reanudar"],
  };
  const [title, label, action] = options[kind];
  const notes = {
    team: "Dekaz revisará el código y todas las fichas de esta sala. Ajustará el rol, la especialidad y las instrucciones de cada agente. Conservará las conexiones, los modelos fijos y tus indicaciones personalizadas. Si dejas el objetivo en blanco, se mantiene el actual.",
    changes: "El equipo deberá revisar los cambios posteriores antes de integrarlos.",
    integrate: `Se incorporará esta versión revisada a la rama ${target}. La publicación en GitHub es independiente.`,
    withdraw: (a.confirm_stop ? "Comprueba en el proveedor que la ejecución terminó antes de confirmar. " : "") +
      "Al confirmar, declaras que la ejecución se ha detenido. La tarea quedará archivada sin integrar. Se conservan la rama, el historial y los dictámenes. Después puedes encargar otra mejora distinta.",
    confirmStop: "La ejecución local se detuvo, pero falta confirmar la parada externa. Comprueba el estado en el proveedor antes de reanudar para evitar otra llamada.",
  };
  S.decision = {kind, room:S.room.id, task:S.room.kit_status?.task?.id, sha:a.sha};
  document.getElementById("decisionTitle").textContent = title;
  document.getElementById("decisionLabel").textContent = label;
  document.getElementById("decisionConfirm").textContent = action;
  document.getElementById("decisionField").hidden = !label;
  document.getElementById("decisionText").value = "";
  const integration = ["integrate","changes","withdraw"].includes(kind);
  document.getElementById("decisionDetail").innerHTML =
    `<strong>${esc(S.room.name)}</strong><p>${esc(notes[kind])}</p>` +
    (integration ? `<div class="work-note">${esc(S.room.kit_status?.task?.title)} · <code>${esc(a.sha)}</code></div>
      ${a.tests ? `<p>${esc(a.tests)}</p>` : ""}
      ${a.diff ? `<div class="diff-box">${renderDiffHtml(a.diff)}</div>` : ""}` : "");
  openModal("modalDecision");
  if (label) document.getElementById("decisionText").focus();
}

async function confirmDecision() {
  const d = S.decision;
  if (!d || S.workBusy) return;
  if (d.room !== S.room?.id || d.task !== S.room?.kit_status?.task?.id ||
      (d.kind === "withdraw" && (!canWithdraw(S.room) || d.sha !== S.room.automation?.sha)) ||
      (["integrate", "changes"].includes(d.kind) &&
      (d.sha !== S.room.automation?.sha || !S.room.automation?.can_integrate))) {
    closeModal("modalDecision");
    return toast("La sala o la versión ha cambiado. Revisa de nuevo el resultado.", true);
  }
  const text = document.getElementById("decisionText").value.trim();
  if (d.kind === "changes" && !text) return toast("Indica el ajuste que quieres pedir.", true);
  if (d.kind === "withdraw" && !text) return toast("Indica el motivo de la cancelación.", true);
  const capacity = d.teamCapacity?.objective === text ? d.teamCapacity.minimum : undefined;
  const payload = d.kind === "team" ? {objective:text, ...(capacity === undefined ? {} : {capacity})} :
    d.kind === "withdraw" ? {sha:d.sha,reason:text,stopped:true} :
    d.kind === "changes" ? {sha:d.sha,reason:text} :
    d.kind === "confirmStop" ? {confirmed:true} : {sha:d.sha};
  const ok = await workAction(d.kind === "confirmStop" ? "resume" : d.kind, payload);
  if (ok && S.decision === d) closeModal("modalDecision");
}

function runWorkButton(kind) {
  const r = S.room;
  if (!r || S.workBusy) return;
  const a = r.automation || {};
  switch (kind) {
    case "auto": return workAction("auto");
    case "authorize": case "cancel":
      if (a.status !== "permission" || !a.path || !a.sha) return;
      return workAction(kind === "authorize" ? "auto" : "cancel", {
        sha:a.sha, path:a.path, ...(kind === "authorize" ? {authorize:true} : {})});
    case "turn": case "retry": case "apply": case "discard": case "replay": case "stop":
      return workAction(kind);
    case "resume":
      if (a.confirm_stop) return openDecision("confirmStop");
      if (r.blocked && a.can_resume !== false) return workAction("resume");
      return;
    case "integrate": case "changes": case "withdraw": case "confirmStop": case "team": return openDecision(kind);
    case "draft": return openWorkModal(true);
    case "manual": return openWorkModal(false);
    case "inspect": return doConsult("search");
    case "discover": return doConsult("search");
    case "preparePrototype": {
      const command = r.paperclip?.next_step?.command;
      const input = document.getElementById("msgInput");
      if (!command) return;
      if (!input.value.trim()) input.value = command;
      autoGrow(input);
      input.focus();
      return;
    }
    case "refresh": return loadBootstrap(r.id, false).catch(e => toast(e.message, true));
    case "file": return openRepoFile(r.draft.report.path);
    case "diff":
      document.getElementById("viewerTitle").textContent = `Cambios · ${(a.sha || r.job_card?.sha || "").slice(0, 10)}`;
      document.getElementById("viewerContent").innerHTML = renderDiffHtml(r.job_card?.diff || a.diff || "");
      return openModal("modalViewer");
  }
}

async function resetDebateNow() {
  if (!S.room) return;
  try {
    const res = await api("/api/new-discussion", { room_id: S.room.id });
    S.room = res.room; S.rooms = res.rooms;
    renderSidebar(); renderRoom(true);
    toast("Nuevo debate listo · ya puedes enviar mensajes");
  } catch (e) { toast(e.message, true); }
}

async function openRepoFile(path) {
  if (!S.room) return;
  try {
    const data = await api(`/api/file?room_id=${encodeURIComponent(S.room.id)}&path=${encodeURIComponent(path)}`);
    document.getElementById("viewerTitle").textContent = `📄 ${data.path} (${data.sha})`;
    document.getElementById("viewerContent").textContent = data.content;
    openModal("modalViewer");
  } catch (e) { toast(e.message, true); }
}

/* Modals Management */
function openModal(id) { document.getElementById(id).classList.add("open"); }
function closeModal(id) { document.getElementById(id).classList.remove("open"); }

function limitsUnavailable(room) {
  return !room || !!(room.pending || room.live?.active || room.automation?.confirm_stop);
}

function openLimitsModal() {
  const room = S.room;
  if (limitsUnavailable(room)) return;
  const {calls, seconds, output, total} = room.limits;
  const active = Boolean(room.work);
  const callsInput = document.getElementById("limCalls");
  const secondsInput = document.getElementById("limSeconds");
  const outputInput = document.getElementById("limOutput");
  const totalInput = document.getElementById("limTotal");
  callsInput.value = calls;
  callsInput.min = active ? calls : 1;
  secondsInput.value = seconds;
  secondsInput.disabled = active;
  outputInput.value = output;
  outputInput.disabled = active;
  totalInput.value = total;
  totalInput.min = active ? total : 128;
  document.getElementById("limWorkHint").hidden = !active;
  S.limitsRoom = room.id;
  openModal("modalLimits");
}

async function saveRoundLimits() {
  const room = S.room;
  if (!room || S.limitsRoom !== room.id) return;
  if (limitsUnavailable(room)) return toast("Espera a que termine la operación en curso.", true);
  const calls = document.getElementById("limCalls").value;
  const total = document.getElementById("limTotal").value;
  if (room.work && (Number(calls) < room.limits.calls || Number(total) < room.limits.total)) {
    return toast("Durante una mejora solo puedes ampliar las intervenciones y la reserva de salida.", true);
  }
  try {
    const res = await api("/api/limits", {
      room_id: room.id,
      calls,
      seconds: room.work ? room.limits.seconds : document.getElementById("limSeconds").value,
      output: room.work ? room.limits.output : document.getElementById("limOutput").value,
      total,
    });
    if (room.id !== S.room?.id) return;
    S.room = res.room;
    closeModal("modalLimits");
    renderRoom(false);
    toast("Límites de ronda actualizados");
  } catch (e) { toast(e.message, true); }
}

/* Connections & Free Models Modal */
async function openConnectionsModal() {
  openModal("modalConnections");
  try {
    const data = await api("/api/connections");
    S.connections = data.connections;
    S.prefs = data.prefs;
    if (data.budget) S.budget = data.budget;
    document.getElementById("prefDefaultProvider").value = S.prefs.default_provider || "openai";
    document.getElementById("prefFreePrimary").value = S.prefs.free_primary || "openrouter";
    document.getElementById("prefMaxHops").value = String(S.prefs.max_hops ?? 3);
    document.getElementById("prefAutonomousCycles").value = String(S.prefs.autonomous_cycles ?? -1);
    document.getElementById("prefAutoWork").checked = S.prefs.auto_work !== false;
    document.getElementById("prefDelegated").checked = S.prefs.delegated === true;
    renderConnectionsList();
  } catch (e) { toast(e.message, true); }
}

function renderConnectionsList() {
  const box = document.getElementById("connectionsList");
  box.innerHTML = S.connections.filter(c => !["free", "bridge"].includes(c.id)).map(c => `
    <div class="provider-card">
      <div class="provider-head">
        <div class="provider-title">
          <span>${esc(c.label)}</span>
          <span class="${c.free ? 'badge-free' : 'badge-paid'}">${c.free ? 'Gratis $0' : 'Pago / Custom'}</span>
        </div>
        <span style="font-size:12px;font-weight:700;color:${c.configured ? '#16a34a' : 'var(--muted)'}">
          ${c.configured ? `✅ Activa (${esc(c.masked)})` : '⚪ Sin clave'}
        </span>
      </div>
      <div style="font-size:12px;color:var(--muted);margin-bottom:8px">
        ${esc(c.note)}
        ${c.help_url ? ` · <a href="${esc(c.help_url)}" target="_blank" style="color:var(--accent);font-weight:700;white-space:nowrap">Obtener API Key&nbsp;↗</a>` : ""}
      </div>
      ${c.custom_url_supported ? `
        <div style="margin-bottom:7px">
          <input type="text" id="url-${c.id}" value="${esc(c.custom_url || '')}" placeholder="URL Base: ej. http://127.0.0.1:1234/v1/chat/completions" style="width:100%;padding:7px 10px;border-radius:10px;border:1px solid var(--border);background:var(--input-bg);color:var(--ink);font-size:12.5px">
        </div>` : ""}
      <div style="display:flex;gap:7px;align-items:center">
        ${c.needs_key || c.custom_url_supported ? `
          <input type="password" id="key-${c.id}" placeholder="${c.configured ? 'Pegar nueva API key para actualizar…' : 'Pega aquí tu API key (se cifra con DPAPI)…'}" style="flex:1;padding:8px 11px;border-radius:10px;border:1px solid var(--border);background:var(--input-bg);color:var(--ink);font-size:12.5px">
          <button class="btn-primary" onclick="saveProviderKey('${c.id}')">Guardar</button>
          ${c.configured && c.source === 'vault' ? `<button class="btn-secondary" onclick="clearProviderKey('${c.id}')">Borrar</button>` : ""}
        ` : `<div style="flex:1;font-size:12px;color:var(--muted)">Detectado automáticamente en local (${esc(c.masked)})</div>`}
        <button class="btn-secondary" onclick="pingProviderCard('${c.id}', '${esc(c.default_model)}')">⚡ Probar</button>
      </div>
      <div id="ping-${c.id}" style="font-size:12px;margin-top:6px"></div>
    </div>
  `).join("");
}

async function saveProviderKey(pid) {
  const keyEl = document.getElementById(`key-${pid}`);
  const urlEl = document.getElementById(`url-${pid}`);
  const api_key = keyEl ? keyEl.value.trim() : "";
  const custom_url = urlEl ? urlEl.value.trim() : "";
  try {
    const data = await api("/api/connections", { provider: pid, api_key, custom_url });
    S.connections = data.connections;
    renderConnectionsList();
    renderSidebar();
    toast("Conexión guardada y cifrada con DPAPI");
  } catch (e) { toast(e.message, true); }
}

async function clearProviderKey(pid) {
  try {
    const data = await api("/api/connections", { provider: pid, clear: true });
    S.connections = data.connections;
    renderConnectionsList();
    renderSidebar();
    toast("Clave eliminada");
  } catch (e) { toast(e.message, true); }
}

async function pingProviderCard(pid, defModel) {
  const out = document.getElementById(`ping-${pid}`);
  const keyEl = document.getElementById(`key-${pid}`);
  const urlEl = document.getElementById(`url-${pid}`);
  out.textContent = "⏳ Probando conexión...";
  out.style.color = "var(--muted)";
  try {
    const res = await api("/api/connections/test", {
      provider: pid,
      api_key: keyEl ? keyEl.value.trim() : "",
      custom_url: urlEl ? urlEl.value.trim() : "",
      model: defModel,
    });
    out.textContent = (res.ok ? "✅ " : "❌ ") + res.detail;
    out.style.color = res.ok ? "#16a34a" : "#e11d48";
  } catch (e) {
    out.textContent = "❌ " + e.message;
    out.style.color = "#e11d48";
  }
}

/* Agent Creation / Per-Agent API Configuration Modal */
function populateAgentSelectors(selectedProfile = "invitado", selectedProvider = "free") {
  const profSel = document.getElementById("agProfile");
  const avail = S.room?.kit_status?.available || [];
  const allRoles = Array.from(new Set([...avail, ...(S.room?.team || []).map(p => p.profile),
    ...Object.keys(S.catalog_profiles), selectedProfile, "invitado"]));
  profSel.innerHTML = allRoles.map(r =>
    `<option value="${esc(r)}" title="${esc(r)}">${esc(roleLabel(r))}</option>`
  ).join("");
  profSel.value = selectedProfile;

  const provSel = document.getElementById("agProvider");
  // A saved connector can be absent from this installation's list of suggestions.
  const options = [...S.connections];
  if (!options.some(c => c.id === selectedProvider)) options.push({id:selectedProvider, label:selectedProvider});
  provSel.innerHTML = options.map(c =>
    `<option value="${esc(c.id)}" title="${esc(c.label)}">${esc(agentConnection(c.id))}</option>`
  ).join("");
  provSel.value = selectedProvider;
  onAgentProviderChange();
}

function showAgentAssignment() {
  const box = document.getElementById("agAssignment");
  const role = document.getElementById("agProfile").value;
  const pid = document.getElementById("agProvider").value;
  const model = document.getElementById("agModel").value.trim() || "auto";
  const conn = S.connections.find(c => c.id === pid);
  document.getElementById("agProviderHint").textContent = pid === "openai" && !/^(auto|smart)$/i.test(model)
    ? "Modelo fijo. Escribe auto para elegir el modelo según la tarea." : conn?.note || "";
  const mid = document.getElementById("agMid").value;
  box.hidden = !mid;
  if (!mid) return;
  const member = S.room?.members.find(m => m.id === mid);
  const assignment = S.room?.team?.find(p => p.profile === role && p.name === member?.name);
  const skills = (assignment?.skills || []).filter(s => s !== role).map(s => roleLabel(s));
  box.innerHTML = `<div class="ag-role"><strong>${esc(roleLabel(role))}</strong>
    <span class="ag-connection">${esc(agentConnection(pid, model))}</span></div>` +
    (skills.length ? `<div class="ag-specialty">${esc(skills.join(" · "))}</div>` : "") +
    (assignment?.deliverable ? `<div class="ag-specialty"><strong>Entrega</strong> · ${esc(assignment.deliverable)}</div>` : "");
}

function onAgentProviderChange() {
  const pid = document.getElementById("agProvider").value;
  const conn = S.connections.find(c => c.id === pid);
  const dl = document.getElementById("agModelSuggestions");
  const modInp = document.getElementById("agModel");
  const urlWrap = document.getElementById("agCustomUrlWrap");

  urlWrap.style.display = pid === "custom" ? "block" : "none";
  dl.innerHTML = (conn?.models || []).map(m => `<option value="${esc(m)}"></option>`).join("");
  if (conn && (!modInp.value || modInp.dataset.autoSet === "1")) {
    modInp.value = conn.default_model || "auto";
    modInp.dataset.autoSet = "1";
  }
  showAgentAssignment();
}

function openNewAgent() {
  document.getElementById("agentModalTitle").textContent = "✨ Añadir Agente al Grupo";
  document.getElementById("agentTemplatesSection").style.display = "block";
  document.getElementById("btnDetachAgent").style.display = "none";
  document.getElementById("agMid").value = "";
  document.getElementById("agName").value = "";
  document.getElementById("agAvatar").value = "✨";
  document.getElementById("agColor").value = "#8b5cf6";
  document.getElementById("agAlias").value = "DEFAULT";
  document.getElementById("agCustomUrl").value = "";
  document.getElementById("agInstructions").value = "";
  document.getElementById("agPingResult").textContent = "";
  const modInp = document.getElementById("agModel");
  modInp.value = "auto";
  modInp.dataset.autoSet = "1";
  const vacant = S.room?.kit_status?.available?.find(role => !S.room.members.some(m => m.profile === role));
  populateAgentSelectors(vacant || "invitado", S.preferred_provider || "free");

  // Render 1-click templates
  const grid = document.getElementById("agentTemplatesGrid");
  grid.innerHTML = S.templates.map(t => `
    <div class="tpl-card" data-key="${esc(t.key)}" onclick="quickAddTemplate(this.dataset.key)">
      <div class="avatar-circle" style="width:36px;height:36px;font-size:17px;background:${esc(t.color)}">${esc(t.avatar)}</div>
      <div>
        <div style="font-weight:800;font-size:13.5px">@${esc(t.name)} · <span style="color:var(--accent)">${esc(t.profile)}</span></div>
        <div style="font-size:11.5px;color:var(--muted);line-height:1.35">${esc(t.instructions.slice(0, 72))}…</div>
      </div>
    </div>`).join("");

  // Reusable agents from other projects
  const inRoom = new Set((S.room ? S.room.members : []).map(m => m.id));
  const others = S.roster.filter(m => !inRoom.has(m.id));
  const exBox = document.getElementById("existingRosterBox");
  if (others.length && S.room) {
    exBox.style.display = "block";
    document.getElementById("existingAgentSelect").innerHTML = others.map(m =>
      `<option value="${m.id}">${esc(m.avatar)} @${esc(m.name)} (${esc(m.profile)} · ${esc(m.provider)})</option>`
    ).join("");
  } else {
    exBox.style.display = "none";
  }
  openModal("modalAgent");
}

async function quickAddTemplate(tplKey) {
  const t = S.templates.find(x => x.key === tplKey);
  if (!t || !S.room) return;
  let name = t.name, n = 2;
  const taken = new Set(S.room.members.map(m => m.name.toLowerCase()));
  while (taken.has(name.toLowerCase())) { name = `${t.name}${n++}`; }
  const profile = t.profile;
  try {
    const data = await api("/api/agents/save", {
      room_id: S.room.id,
      name,
      profile,
      provider: S.preferred_provider || "free",
      alias: "DEFAULT",
      model: "auto",
      instructions: t.instructions,
      avatar: t.avatar,
      color: t.color,
    });
    S.rooms = data.rooms; S.room = data.active_room; S.roster = data.roster;
    closeModal("modalAgent");
    renderSidebar(); renderRoom(true);
    toast(`@${name} se ha unido al grupo con el perfil ${profile}`);
  } catch (e) { toast(e.message, true); }
}

function openEditAgent(mid) {
  const m = S.room ? S.room.members.find(x => x.id === mid) : S.roster.find(x => x.id === mid);
  if (!m) return;
  document.getElementById("agentModalTitle").textContent = `${m.avatar || "✨"} Perfil y API de @${m.name}`;
  document.getElementById("agentTemplatesSection").style.display = "none";
  document.getElementById("btnDetachAgent").style.display = S.room ? "inline-flex" : "none";
  document.getElementById("agMid").value = m.id;
  document.getElementById("agName").value = m.name;
  document.getElementById("agAvatar").value = m.avatar || "✨";
  document.getElementById("agColor").value = m.color || "#8b5cf6";
  document.getElementById("agAlias").value = m.alias || "DEFAULT";
  document.getElementById("agCustomUrl").value = m.custom_url || "";
  document.getElementById("agInstructions").value = m.instructions || "";
  document.getElementById("agPingResult").textContent = "";
  const modInp = document.getElementById("agModel");
  modInp.value = m.model || "auto";
  modInp.dataset.autoSet = "0";
  populateAgentSelectors(m.profile, m.provider);
  modInp.value = m.model || "auto";
  openModal("modalAgent");
}

/* Project Onboarding Modal */
function openProjectModal() {
  document.getElementById("projPath").value = "";
  document.getElementById("projName").value = "";
  document.getElementById("projObjective").value = "";
  document.getElementById("projStarterTeam").checked = true;
  openModal("modalProject");
}

/* Nueva Mejora Modal */
async function openWorkModal(useDraft = false) {
  if (!S.room) return;
  S.useDraftInModal = useDraft;
  const draft = useDraft && S.room.draft ? S.room.draft.report : null;
  document.getElementById("wkTitle").value = draft ? draft.title : "";
  document.getElementById("wkPath").value = draft ? draft.path : (S.room.files[0] ? S.room.files[0].path : "");
  document.getElementById("wkCriteria").value = draft ? (draft.criteria || []).join("\n") : "";
  document.getElementById("wkFilesList").innerHTML = S.room.files.map(f => `<option value="${esc(f.path)}"></option>`).join("");

  const pNeeds = S.room.project_needs || [];
  const activeNeeds = new Set(S.room.task_needs || []);
  document.getElementById("wkNeedsBox").innerHTML = pNeeds.map(n => `
    <label style="display:inline-flex;align-items:center;gap:5px;padding:5px 10px;border-radius:999px;background:var(--input-bg);font-size:12.5px;cursor:pointer">
      <input type="checkbox" class="wk-need-cb" value="${esc(n)}" ${activeNeeds.has(n) ? "checked" : ""} onchange="refreshWorkBindings()">
      <span>${esc(S.catalog_profiles[n] || n)}</span>
    </label>`).join("");

  await refreshWorkBindings();
  openModal("modalWork");
}

async function refreshWorkBindings() {
  if (!S.room) return;
  const needs = Array.from(document.querySelectorAll(".wk-need-cb:checked")).map(cb => cb.value);
  const box = document.getElementById("wkBindingsBox");
  if (!needs.length) { box.innerHTML = `<small style="color:#e11d48">Marca al menos una competencia.</small>`; return; }
  try {
    const res = await api("/api/work/plan", { room_id: S.room.id, needs });
    box.innerHTML = res.roles.map(role => {
      const candidates = S.room.members.filter(m => m.profile === role);
      if (!candidates.length) {
        return `<div style="font-size:12.5px;color:#e11d48;margin-bottom:6px">
          ⚠️ Falta un agente con rol <strong>${esc(role)}</strong> en el grupo. Añádelo primero.
        </div>`;
      }
      return `
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:7px;gap:10px">
          <span style="font-size:13px;font-weight:600">${esc(S.catalog_profiles[role] || role)} (<code>${esc(role)}</code>)</span>
          <select class="wk-bind-sel" data-role="${esc(role)}" style="flex:1;max-width:260px;padding:6px 10px;border-radius:10px;border:1px solid var(--border);background:var(--input-bg);color:var(--ink)">
            ${candidates.map(m => `<option value="${m.id}">${esc(m.avatar)} @${esc(m.name)} (${esc(m.provider)})</option>`).join("")}
          </select>
        </div>`;
    }).join("");
  } catch (e) {
    box.innerHTML = `<small style="color:#e11d48">${esc(e.message)}</small>`;
  }
}

/* Composer Autocomplete (@agent and #file) */
function updateAutocomplete() {
  const inp = document.getElementById("msgInput");
  const pop = document.getElementById("suggestPopover");
  if (!S.room) { pop.classList.remove("visible"); return; }
  const before = inp.value.slice(0, inp.selectionStart);
  const atMatch = before.match(/(?:^|\s)@([\w-]*)$/);
  const hashMatch = before.match(/(?:^|\s)#([a-zA-Z0-9_./-]*)$/);

  if (atMatch) {
    const q = atMatch[1].toLowerCase();
    const items = [
      { kind: "@", insert: "equipo", label: "🤝 @equipo", sub: "Debate entre todos los agentes" },
      ...S.room.members.map(m => ({
        kind: "@", insert: m.name, label: `${m.avatar} @${m.name}`, sub: `${m.profile} · ${m.provider}`
      }))
    ].filter(x => x.insert.toLowerCase().includes(q));
    showSuggest(items, atMatch[0].length - (atMatch[0].startsWith(" ") ? 1 : 0));
  } else if (hashMatch) {
    const q = hashMatch[1].toLowerCase();
    const items = (S.room.files || [])
      .filter(f => f.path.toLowerCase().includes(q))
      .slice(0, 12)
      .map(f => ({ kind: "#", insert: f.path, label: `📄 #${f.path}`, sub: `${(f.size / 1024).toFixed(1)} KB` }));
    showSuggest(items, hashMatch[0].length - (hashMatch[0].startsWith(" ") ? 1 : 0));
  } else {
    pop.classList.remove("visible");
    S.suggestItems = [];
  }
}

function showSuggest(items, replaceLen) {
  const pop = document.getElementById("suggestPopover");
  S.suggestItems = items.map(x => ({ ...x, replaceLen }));
  S.suggestIdx = 0;
  if (!items.length) { pop.classList.remove("visible"); return; }
  pop.innerHTML = S.suggestItems.map((it, i) => `
    <div class="suggest-item ${i === 0 ? 'active' : ''}" onclick="applySuggest(${i})">
      <div style="flex:1;font-weight:700">${esc(it.label)}</div>
      <small style="color:var(--muted)">${esc(it.sub)}</small>
    </div>`).join("");
  pop.classList.add("visible");
}

function applySuggest(idx) {
  const it = S.suggestItems[idx];
  if (!it) return;
  const inp = document.getElementById("msgInput");
  const pos = inp.selectionStart;
  const start = pos - it.replaceLen;
  inp.value = inp.value.slice(0, start) + it.kind + it.insert + " " + inp.value.slice(pos);
  document.getElementById("suggestPopover").classList.remove("visible");
  S.suggestItems = [];
  inp.focus();
}

function autoGrow(el) {
  el.style.height = "auto";
  const next = Math.min(130, el.scrollHeight);
  el.style.height = next + "px";
  el.style.overflowY = el.scrollHeight > 130 ? "auto" : "hidden";
}

function closeMenus() {
  document.getElementById("plusMenu").classList.remove("visible");
  document.getElementById("emojiMenu").classList.remove("visible");
  document.getElementById("suggestPopover").classList.remove("visible");
}

/* Wire DOM Events */
document.addEventListener("DOMContentLoaded", async () => {
  const compact = window.matchMedia("(max-width: 959px)");
  const drawer = document.getElementById("infoDrawer"), toggle = document.getElementById("btnToggleDrawer");
  function collapseDrawer(collapse) {
    drawer.classList.toggle("collapsed", collapse);
    toggle.ariaExpanded = String(!collapse);
  }
  collapseDrawer(compact.matches);
  compact.addEventListener("change", e => collapseDrawer(e.matches));
  // Emoji Grid
  document.getElementById("emojiGrid").innerHTML = EMOJIS.map(em =>
    `<button class="emoji-btn" onclick="const i=document.getElementById('msgInput');i.value+='${em}';i.focus();closeMenus()">${em}</button>`
  ).join("");

  // Close buttons on modals
  document.querySelectorAll("[data-close]").forEach(btn => {
    btn.onclick = () => closeModal(btn.dataset.close);
  });

  document.getElementById("btnTheme").onclick = async () => {
    const next = THEMES[(THEMES.indexOf(S.prefs.theme) + 1) % THEMES.length];
    applyTheme(next);
    try { await api("/api/prefs", { theme: next }); } catch (_) {}
  };

  document.getElementById("btnConnectionsTop").onclick = openConnectionsModal;
  document.getElementById("btnLinkProject").onclick = openProjectModal;
  document.getElementById("btnGitHub").onclick = () => openGitHub("browse");
  document.getElementById("btnRoomGitHub").onclick = () => openGitHub("current");
  document.getElementById("btnPersonalDot").onclick = () => openPersonalDot();
  document.getElementById("chatSearch").oninput = renderSidebar;

  toggle.onclick = () => {
    const opening = drawer.classList.contains("collapsed");
    collapseDrawer(!opening);
    if (opening && compact.matches) document.getElementById("btnHideDrawer").focus();
  };
  document.getElementById("btnHideDrawer").onclick = () => { collapseDrawer(true); toggle.focus(); };
  document.getElementById("showTeam").onclick = () => setDetailView("team");
  document.getElementById("showActivity").onclick = () => setDetailView("activity");
  document.getElementById("btnToggleLogs").onclick = () => {
    S.showTechLogs = !S.showTechLogs;
    document.getElementById("btnToggleLogs").ariaPressed = String(S.showTechLogs);
    renderRoom(false);
    toast(S.showTechLogs ? "Mostrando eventos técnicos del Kit" : "Vista limpia de conversación");
  };

  document.getElementById("btnTeamDebate").onclick = () => doConsult("team");
  document.getElementById("btnConsultCode").onclick = () => doConsult("search");
  document.getElementById("btnStopResume").onclick = () => runWorkButton((S.room?.blocked || S.room?.paperclip?.auto_chain?.paused) ? "resume" : "stop");
  document.getElementById("btnFinishRelease").onclick = async () => {
    if (!S.room || S.workBusy) return;
    const btn = document.getElementById("btnFinishRelease");
    btn.disabled = true;
    try {
      const data = await api("/api/paperclip/finish-release", { room_id: S.room.id });
      if (data.room) S.room = data.room;
      renderRoom(false);
      toast("Cerrando versión utilizable…");
    } catch (e) {
      btn.disabled = false;
      toast(e.message, true);
    }
  };
  document.getElementById("decisionConfirm").onclick = confirmDecision;
  document.getElementById("btnTeamAnalysis").onclick = () => runWorkButton("team");
  document.getElementById("teamTabs").onchange = e => {
    if (!S.room) return;
    S.teamView = e.target.value;
    drawTeam(S.room);
  };
  for (const id of ["feedInner", "drawerWorkBox"]) {
    document.getElementById(id).addEventListener("click", e => {
      const btn = e.target.closest("button[data-work]");
      if (btn && !btn.disabled) runWorkButton(btn.dataset.work);
    });
  }

  document.getElementById("btnAddAgent").onclick = openNewAgent;
  document.getElementById("agProfile").onchange = showAgentAssignment;
  document.getElementById("agProvider").onchange = onAgentProviderChange;
  document.getElementById("agModel").oninput = e => { e.target.dataset.autoSet = "0"; showAgentAssignment(); };

  document.getElementById("btnApplyOpenAIAll").onclick = async () => {
    try {
      const data = await api("/api/agents/apply-all", { provider: "openai", model: "auto" });
      S.rooms = data.rooms; S.room = data.active_room; S.roster = data.roster;
      if (data.budget) S.budget = data.budget;
      renderSidebar(); renderRoom(false);
      toast(`✅ ${data.updated_agents} agentes configurados en OpenAI Smart Auto`);
    } catch (e) { toast(e.message, true); }
  };

  document.getElementById("btnSavePrefs").onclick = async () => {
    try {
      const default_provider = document.getElementById("prefDefaultProvider").value;
      const free_primary = document.getElementById("prefFreePrimary").value;
      const max_hops = parseInt(document.getElementById("prefMaxHops").value, 10);
      const autonomous_cycles = parseInt(document.getElementById("prefAutonomousCycles").value, 10);
      const auto_work = document.getElementById("prefAutoWork").checked;
      const delegated = document.getElementById("prefDelegated").checked;
      const data = await api("/api/prefs", { default_provider, free_primary, max_hops, autonomous_cycles, auto_handoff: max_hops > 0,
        auto_work, delegated, room_id:S.room?.id });
      S.prefs = data.prefs;
      S.preferred_provider = data.preferred_provider;
      if (data.budget) S.budget = data.budget;
      closeModal("modalConnections");
      await loadBootstrap(S.room?.id, false);
      toast("Preferencias guardadas");
    } catch (e) { toast(e.message, true); }
  };

  document.getElementById("btnAttachExisting").onclick = async () => {
    if (!S.room) return;
    const mid = document.getElementById("existingAgentSelect").value;
    try {
      const data = await api("/api/agents/save", { room_id: S.room.id, attach_existing: mid });
      S.rooms = data.rooms; S.room = data.active_room;
      closeModal("modalAgent"); renderSidebar(); renderRoom(true);
    } catch (e) { toast(e.message, true); }
  };

  document.getElementById("btnTestAgentApi").onclick = async () => {
    const out = document.getElementById("agPingResult");
    out.textContent = "⏳ Verificando API del agente...";
    out.style.color = "var(--muted)";
    try {
      const res = await api("/api/connections/test", {
        provider: document.getElementById("agProvider").value,
        alias: document.getElementById("agAlias").value.trim() || "DEFAULT",
        model: document.getElementById("agModel").value.trim(),
        custom_url: document.getElementById("agCustomUrl").value.trim(),
      });
      out.textContent = (res.ok ? "✅ " : "❌ ") + res.detail;
      out.style.color = res.ok ? "#16a34a" : "#e11d48";
    } catch (e) {
      out.textContent = "❌ " + e.message;
      out.style.color = "#e11d48";
    }
  };

  document.getElementById("btnSaveAgent").onclick = async () => {
    try {
      const payload = {
        room_id: S.room ? S.room.id : null,
        mid: document.getElementById("agMid").value || null,
        name: document.getElementById("agName").value.trim(),
        avatar: document.getElementById("agAvatar").value.trim() || "✨",
        color: document.getElementById("agColor").value,
        profile: document.getElementById("agProfile").value,
        provider: document.getElementById("agProvider").value,
        alias: document.getElementById("agAlias").value.trim() || "DEFAULT",
        model: document.getElementById("agModel").value.trim() || "auto",
        custom_url: document.getElementById("agCustomUrl").value.trim(),
        instructions: document.getElementById("agInstructions").value.trim(),
      };
      const data = await api("/api/agents/save", payload);
      S.rooms = data.rooms; S.room = data.active_room; S.roster = data.roster;
      closeModal("modalAgent");
      renderSidebar(); renderRoom(false);
      toast("Agente guardado");
    } catch (e) { toast(e.message, true); }
  };

  document.getElementById("btnDetachAgent").onclick = async () => {
    const mid = document.getElementById("agMid").value;
    if (!S.room || !mid) return;
    try {
      const data = await api("/api/agents/detach", { room_id: S.room.id, mid });
      S.rooms = data.rooms; S.room = data.active_room;
      closeModal("modalAgent"); renderSidebar(); renderRoom(false);
    } catch (e) { toast(e.message, true); }
  };

  document.getElementById("btnBrowseFolder").onclick = async () => {
    try {
      const res = await api("/api/pick-folder", {});
      if (res.path) document.getElementById("projPath").value = res.path;
    } catch (e) { toast(e.message, true); }
  };

  document.getElementById("btnConfirmProject").onclick = async e => {
    const path = document.getElementById("projPath").value.trim();
    if (!path) { toast("Selecciona la carpeta del proyecto", true); return; }
    const btn = e.currentTarget;
    if (btn.disabled) return;
    btn.disabled = true; btn.textContent = "Inspeccionando el proyecto…";
    try {
      const data = await api("/api/projects/link", {
        path,
        project_name: document.getElementById("projName").value.trim(),
        objective: document.getElementById("projObjective").value.trim(),
        starter_team: document.getElementById("projStarterTeam").checked,
      });
      S.rooms = data.rooms; S.room = data.active_room; S.roster = data.roster;
      S.teamView = "project";
      S.detailView = "team";
      document.getElementById("projectSidebar").classList.remove("show-list");
      if (!compact.matches) collapseDrawer(false);
      closeModal("modalProject");
      renderSidebar(); renderRoom(true);
      toast("Proyecto vinculado correctamente");
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; btn.textContent = "Vincular y abrir chat"; }
  };

  document.getElementById("btnStartWork").onclick = async () => {
    if (!S.room) return;
    const needs = Array.from(document.querySelectorAll(".wk-need-cb:checked")).map(cb => cb.value);
    const bindings = {};
    document.querySelectorAll(".wk-bind-sel").forEach(sel => { bindings[sel.dataset.role] = sel.value; });
    const criteria = document.getElementById("wkCriteria").value.split("\n").map(x => x.trim()).filter(Boolean);
    try {
      const res = await api("/api/work/start", {
        room_id: S.room.id,
        title: document.getElementById("wkTitle").value.trim(),
        path: document.getElementById("wkPath").value.trim(),
        criteria,
        needs,
        bindings,
        use_draft: S.useDraftInModal,
      });
      S.room = res.room; S.rooms = res.rooms;
      closeModal("modalWork");
      renderSidebar(); renderRoom(true);
      toast("Mejora iniciada · confirma criterios en el panel derecho");
    } catch (e) { toast(e.message, true); }
  };

  document.getElementById("btnNewDebateDrawer").onclick = resetDebateNow;
  document.getElementById("btnOpenLimits").onclick = openLimitsModal;
  document.getElementById("btnSaveLimits").onclick = saveRoundLimits;

  // Composer interactions
  const inp = document.getElementById("msgInput");
  inp.oninput = () => { autoGrow(inp); updateAutocomplete(); };
  inp.onkeydown = e => {
    if (S.suggestItems.length) {
      if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
        e.preventDefault();
        applySuggest(S.suggestIdx);
        return;
      }
      if (e.key === "Escape") {
        closeMenus();
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  };

  document.getElementById("btnSend").onclick = sendMessage;
  document.getElementById("btnCancelReply").onclick = () => { S.replyTo = null; updateReplyBanner(); };

  document.getElementById("btnPlus").onclick = e => {
    e.stopPropagation();
    document.getElementById("emojiMenu").classList.remove("visible");
    document.getElementById("plusMenu").classList.toggle("visible");
  };
  document.getElementById("btnEmoji").onclick = e => {
    e.stopPropagation();
    document.getElementById("plusMenu").classList.remove("visible");
    document.getElementById("emojiMenu").classList.toggle("visible");
  };
  document.getElementById("btnAtHint").onclick = () => {
    inp.value += (inp.value && !inp.value.endsWith(" ") ? " @" : "@");
    inp.focus(); updateAutocomplete();
  };
  document.getElementById("btnHashHint").onclick = () => {
    inp.value += (inp.value && !inp.value.endsWith(" ") ? " #" : "#");
    inp.focus(); updateAutocomplete();
  };

  document.querySelectorAll("#plusMenu .quick-menu-item").forEach(item => {
    item.onclick = async () => {
      closeMenus();
      const act = item.dataset.act;
      if (act === "attach-file") {
        inp.value += (inp.value && !inp.value.endsWith(" ") ? " #" : "#");
        inp.focus(); updateAutocomplete();
      } else if (act === "team-round") {
        doConsult("team");
        } else if (act === "search-code") {
          doConsult("search");
        } else if (act === "inspect-code") {
        doConsult("inspect");
      } else if (act === "new-work") {
        openWorkModal(false);
      } else if (act === "new-debate" && S.room) {
        try {
          const res = await api("/api/new-discussion", { room_id: S.room.id });
          S.room = res.room; renderRoom(true);
        } catch (err) { toast(err.message, true); }
      }
    };
  });

  document.addEventListener("click", e => {
    if (!e.target.closest(".composer-inner")) closeMenus();
  });

  window.addEventListener("pagehide", notifyWindowClosing);
  setInterval(() => {
    if (!closingSent) fetch("/api/heartbeat", { method: "POST", headers: { "X-DotChat-Token": TOKEN } }).catch(() => {});
  }, 3000);

  let bootErr = null;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      await loadBootstrap(null, true);
      bootErr = null;
      break;
    } catch (err) {
      bootErr = err;
      await new Promise(r => setTimeout(r, 350));
    }
  }
  if (bootErr) {
    toast("No se pudo cargar la sesión: " + (bootErr.message || "error local"), true);
  }
  connectSSE();
});
</script>
</body>
</html>
"""

HTML_TEMPLATE = (HTML_TEMPLATE
                 .replace("__DOTCHAT_THEME_NAMES__", json.dumps(_THEME_LABELS))
                 .replace("</style>", GITHUB_CSS + DOT_CSS + "\n</style>", 1)
                 .replace("<script>", GITHUB_HTML + DOT_HTML + "\n<script>", 1)
                 .replace("</script>", GITHUB_JS + DOT_JS + "\n</script>", 1))
