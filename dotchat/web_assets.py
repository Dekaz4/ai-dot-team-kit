"""Modern Telegram/WhatsApp-inspired UI assets for Dot Chat (zero external runtime dependencies)."""


def render_html(session_token):
    return HTML_TEMPLATE.replace("__DOTCHAT_TOKEN__", session_token)


HTML_TEMPLATE = r"""<!doctype html>
<html lang="es" data-theme="pastel">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dot Chat ✨ · AI Team Messenger</title>
<style>
:root, [data-theme="pastel"] {
  --bg-app: #f7f2f8;
  --sidebar-bg: #ffffff;
  --sidebar-hover: #f9f3fc;
  --sidebar-active: linear-gradient(135deg, #f5e6ff 0%, #ffe4ef 100%);
  --header-bg: linear-gradient(135deg, #ffd6e8 0%, #e8d3ff 54%, #d6d4ff 100%);
  --header-ink: #24193c;
  --header-sub: #4c3b71;
  --chat-bg: #fdf9f6;
  --bubble-in: #ffffff;
  --bubble-in-ink: #1f1b2e;
  --bubble-out: linear-gradient(135deg, #7c4dff 0%, #c850c0 50%, #ff6b81 100%);
  --bubble-out-ink: #ffffff;
  --composer-bg: rgba(255, 255, 255, 0.94);
  --input-bg: #f2eff7;
  --send-btn: linear-gradient(135deg, #8b5cf6 0%, #ec4899 55%, #fb7185 100%);
  --accent: #8b5cf6;
  --accent-soft: #f3e8ff;
  --accent-pink: #ec4899;
  --online: #22c55e;
  --check-read: #0ea5e9;
  --ink: #1f1b2e;
  --muted: #6e6685;
  --border: rgba(139, 92, 246, 0.14);
  --card-bg: #ffffff;
  --shadow-bubble: 0 3px 14px rgba(42, 24, 78, 0.07);
  --shadow-modal: 0 22px 60px rgba(31, 18, 53, 0.24);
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
  --sidebar-active: linear-gradient(135deg, #2b2250 0%, #3b1d3f 100%);
  --header-bg: linear-gradient(135deg, #251d42 0%, #381e3c 60%, #1e2238 100%);
  --header-ink: #f8fafc;
  --header-sub: #cbd5e1;
  --chat-bg: #101320;
  --bubble-in: #1e2336;
  --bubble-in-ink: #f1f5f9;
  --bubble-out: linear-gradient(135deg, #7c3aed 0%, #db2777 60%, #e11d48 100%);
  --bubble-out-ink: #ffffff;
  --composer-bg: rgba(21, 25, 41, 0.95);
  --input-bg: #232940;
  --send-btn: linear-gradient(135deg, #8b5cf6 0%, #ec4899 100%);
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

/* Sleek Modern Scrollbars */
::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: rgba(139, 92, 246, 0.24); border-radius: 999px; }
::-webkit-scrollbar-thumb:hover { background: rgba(139, 92, 246, 0.42); }

/* Main 3-Pane Responsive Layout */
.app-shell {
  display: flex; height: 100vh; width: 100vw; overflow: hidden;
}

/* Left Telegram/WhatsApp Chat List Sidebar */
.sidebar {
  width: 280px; min-width: 255px; background: var(--sidebar-bg);
  border-right: 1px solid var(--border);
  display: flex; flex-direction: column; z-index: 10;
}
.sidebar-top {
  padding: 14px 16px 10px; border-bottom: 1px solid var(--border);
}
.brand-row {
  display: flex; align-items: center; justify-content: space-between; margin-bottom: 11px;
}
.brand-title {
  display: flex; align-items: center; gap: 9px; font-weight: 800; font-size: 18px; letter-spacing: -0.02em;
}
.brand-logo {
  width: 34px; height: 34px; border-radius: 11px;
  background: var(--send-btn); color: #fff;
  display: grid; place-items: center; font-size: 17px;
  box-shadow: 0 4px 12px rgba(139, 92, 246, 0.3);
}
.top-mini-actions { display: flex; gap: 6px; align-items: center; }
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
  width: 100%; border: 1px solid transparent; background: var(--input-bg); color: var(--ink);
  border-radius: 999px; padding: 9px 14px 9px 34px; font-size: 13.5px; outline: none;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.search-box input:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.search-icon { position: absolute; left: 12px; font-size: 13px; color: var(--muted); pointer-events: none; }

.chat-list {
  flex: 1; overflow-y: auto; padding: 8px;
}
.chat-item {
  display: flex; align-items: center; gap: 12px; padding: 10px 12px;
  border-radius: 16px; cursor: pointer; transition: background 0.15s, transform 0.1s;
  margin-bottom: 3px; position: relative;
}
.chat-item:hover { background: var(--sidebar-hover); }
.chat-item.active { background: var(--sidebar-active); }
.chat-avatar {
  width: 48px; height: 48px; border-radius: 50%; flex-shrink: 0;
  background: var(--send-btn); color: #fff; font-weight: 700; font-size: 18px;
  display: grid; place-items: center; position: relative;
  box-shadow: 0 3px 10px rgba(139, 92, 246, 0.22);
}
.chat-avatar .dot-online {
  position: absolute; right: 1px; bottom: 1px; width: 12px; height: 12px;
  border-radius: 50%; background: var(--online); border: 2px solid var(--sidebar-bg);
}
.chat-meta { flex: 1; min-width: 0; }
.chat-row1 { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 3px; }
.chat-name { font-weight: 700; font-size: 14.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.chat-time { font-size: 11.5px; color: var(--muted); flex-shrink: 0; margin-left: 6px; }
.chat-preview {
  font-size: 13px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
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
  flex: 1; border: none; border-radius: 14px; padding: 11px 14px;
  background: var(--send-btn); color: #fff; font-weight: 700; font-size: 13.5px;
  cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 7px;
  box-shadow: 0 4px 14px rgba(236, 72, 153, 0.28); transition: transform 0.12s, filter 0.15s;
}
.btn-new-project:hover { transform: translateY(-1px); filter: brightness(1.03); }

/* Center Conversation Area */
.chat-stage {
  flex: 1; display: flex; flex-direction: column; min-width: 0; position: relative;
  background-color: var(--chat-bg);
}

/* Pastel Organic Waves & Sparkles Wallpaper (Full-bleed seamless, inspired by Sofia screenshot) */
[data-theme="pastel"] .chat-wallpaper {
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1200 900' preserveAspectRatio='xMidYMid slice'%3E%3Cpath d='M0 190 C240 280 340 40 620 130 C890 215 980 370 1200 280 L1200 0 L0 0 Z' fill='%23dcebff' fill-opacity='0.52'/%3E%3Cpath d='M0 760 C230 630 470 860 760 720 C970 615 1080 770 1200 730 L1200 900 L0 900 Z' fill='%23ece0ff' fill-opacity='0.56'/%3E%3Cpath d='M1200 350 C1010 380 940 560 1070 670 C1130 720 1175 710 1200 700 Z' fill='%23dcd3ff' fill-opacity='0.45'/%3E%3Ccircle cx='145' cy='430' r='82' fill='%23ffe0ec' fill-opacity='0.55'/%3E%3Ccircle cx='980' cy='210' r='74' fill='%23ffe4ef' fill-opacity='0.46'/%3E%3Ccircle cx='520' cy='690' r='68' fill='%23ffe3ee' fill-opacity='0.44'/%3E%3Cpath d='M265 255 L273 277 L295 285 L273 293 L265 315 L257 293 L235 285 L257 277 Z' fill='%23f9a8d4' fill-opacity='0.62'/%3E%3Cpath d='M940 440 L947 460 L967 467 L947 474 L940 494 L933 474 L913 467 L933 460 Z' fill='%23c4b5fd' fill-opacity='0.65'/%3E%3Cpath d='M530 700 L536 716 L552 722 L536 728 L530 744 L524 728 L508 722 L524 716 Z' fill='%23ffffff' fill-opacity='0.9'/%3E%3Cpath d='M145 415 L150 428 L163 433 L150 438 L145 451 L140 438 L127 433 L140 428 Z' fill='%23ffffff' fill-opacity='0.9'/%3E%3C/svg%3E");
  background-size: cover;
  background-position: center;
  background-repeat: no-repeat;
}
[data-theme="telegram"] .chat-wallpaper {
  background-image: radial-gradient(rgba(37, 99, 235, 0.08) 1.5px, transparent 1.5px);
  background-size: 26px 26px;
}
[data-theme="dark"] .chat-wallpaper {
  background-image: radial-gradient(rgba(167, 139, 250, 0.08) 1.5px, transparent 1.5px);
  background-size: 28px 28px;
}

/* Chat Header (Sofia style gradient header!) */
.chat-header {
  background: var(--header-bg); color: var(--header-ink);
  padding: 11px 18px; display: flex; align-items: center; justify-content: space-between;
  gap: 12px; box-shadow: 0 2px 14px rgba(31, 18, 53, 0.08); z-index: 6;
}
.header-left {
  display: flex; align-items: center; gap: 12px; cursor: pointer;
  flex: 1; min-width: 0; overflow: hidden;
}
.avatar-stack {
  display: flex; align-items: center; flex-shrink: 0;
}
.avatar-circle {
  width: 40px; height: 40px; border-radius: 50%;
  display: grid; place-items: center; font-size: 18px; font-weight: 700;
  color: #fff; border: 2.5px solid rgba(255, 255, 255, 0.92);
  box-shadow: 0 3px 10px rgba(0, 0, 0, 0.12); flex-shrink: 0;
}
.avatar-stack .avatar-circle + .avatar-circle { margin-left: -14px; }
.header-titles { flex: 1; min-width: 0; overflow: hidden; }
.header-name {
  font-size: 16.5px; font-weight: 800; display: flex; align-items: center; gap: 6px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.header-status {
  font-size: 12.5px; color: var(--header-sub); display: flex; align-items: center; gap: 6px;
  margin-top: 2px; font-weight: 500; min-width: 0;
}
.header-status #headerSubtitle {
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.status-dot {
  width: 9px; height: 9px; border-radius: 50%; background: var(--online); display: inline-block;
  box-shadow: 0 0 0 2px rgba(34, 197, 94, 0.25);
}
.status-dot.paused { background: #ef4444; }
.status-dot.typing { background: #ec4899; animation: pulse 1s infinite; }

@keyframes pulse {
  0%, 100% { transform: scale(1); opacity: 1; }
  50% { transform: scale(1.3); opacity: 0.7; }
}

.header-actions {
  display: flex; align-items: center; gap: 8px; flex-shrink: 0;
}
.hdr-btn {
  border: none; background: rgba(255, 255, 255, 0.45); color: var(--header-ink);
  backdrop-filter: blur(8px); border-radius: 12px; padding: 8px 12px;
  font-size: 12.5px; font-weight: 700; cursor: pointer;
  display: inline-flex; align-items: center; gap: 6px;
  transition: background 0.15s, transform 0.1s;
}
[data-theme="dark"] .hdr-btn { background: rgba(255, 255, 255, 0.1); }
.hdr-btn:hover { background: rgba(255, 255, 255, 0.72); transform: translateY(-1px); }
[data-theme="dark"] .hdr-btn:hover { background: rgba(255, 255, 255, 0.18); }
.hdr-btn.icon-only { width: 38px; height: 38px; padding: 0; justify-content: center; border-radius: 50%; font-size: 16px; }
.hdr-btn.danger { background: rgba(239, 68, 68, 0.18); color: #b91c1c; }
[data-theme="dark"] .hdr-btn.danger { color: #fca5a5; }

/* Quick Agent Mention Bar below header */
.agent-chips-bar {
  display: flex; align-items: center; gap: 7px; padding: 7px 16px;
  background: rgba(255, 255, 255, 0.65); backdrop-filter: blur(10px);
  border-bottom: 1px solid var(--border); overflow-x: auto; z-index: 5;
  scrollbar-width: none;
}
.agent-chips-bar::-webkit-scrollbar { display: none; }
[data-theme="dark"] .agent-chips-bar { background: rgba(21, 25, 41, 0.72); }
.agent-chip {
  border: 1px solid var(--border); background: var(--card-bg); color: var(--ink);
  border-radius: 999px; padding: 4px 11px 4px 6px; font-size: 12px; font-weight: 600;
  display: inline-flex; align-items: center; gap: 6px; cursor: pointer; white-space: nowrap;
  transition: transform 0.1s, border-color 0.15s;
}
.agent-chip:hover { border-color: var(--accent); transform: translateY(-1px); }
.chip-av {
  width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center;
  font-size: 12px; color: #fff;
}
.chip-api-tag {
  font-size: 10px; padding: 1px 6px; border-radius: 999px;
  background: var(--accent-soft); color: var(--accent); font-weight: 700;
}

/* Scrollable Message Feed */
.feed {
  flex: 1; overflow-y: auto; padding: 20px 26px 18px;
  display: flex; flex-direction: column; gap: 10px;
}
.feed-inner {
  max-width: 880px; width: 100%; margin: 0 auto;
  display: flex; flex-direction: column; gap: 11px;
}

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
  display: flex; align-items: flex-end; gap: 10px; max-width: 82%;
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
  align-self: flex-start;
}
.msg-avatar {
  width: 36px; height: 36px; border-radius: 50%; flex-shrink: 0;
  display: grid; place-items: center; font-size: 17px; color: #fff;
  box-shadow: 0 3px 8px rgba(0,0,0,0.12); cursor: pointer;
  border: 2px solid rgba(255,255,255,0.85);
}
.msg-col {
  display: flex; flex-direction: column; min-width: 0;
}
.bubble {
  padding: 11px 16px; border-radius: 22px; position: relative;
  box-shadow: var(--shadow-bubble); line-height: 1.5; font-size: 14.5px;
  word-wrap: break-word; overflow-wrap: anywhere;
}
.msg-row.theirs .bubble {
  background: var(--bubble-in); color: var(--bubble-in-ink);
  border-bottom-left-radius: 6px; border: 1px solid var(--border);
}
.msg-row.mine .bubble {
  background: var(--bubble-out); color: var(--bubble-out-ink);
  border-bottom-right-radius: 6px;
}

.bubble-header {
  display: flex; align-items: center; gap: 7px; margin-bottom: 4px; flex-wrap: wrap;
}
.sender-name {
  font-weight: 800; font-size: 13px; cursor: pointer;
}
.sender-badge {
  font-size: 10.5px; font-weight: 700; padding: 1px 7px; border-radius: 999px;
  background: var(--accent-soft); color: var(--accent);
}
.sender-model {
  font-size: 10.5px; color: var(--muted);
}

/* Quoted Reply Block inside Bubble (Telegram/WhatsApp swipe-reply style) */
.quote-block {
  border-left: 3px solid var(--accent); background: rgba(139, 92, 246, 0.08);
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
  background: rgba(139, 92, 246, 0.11); padding: 1px 5px; border-radius: 5px;
  font-family: "Cascadia Code", Consolas, monospace; font-size: 12.8px;
}
.msg-row.mine .bubble-text code { background: rgba(255, 255, 255, 0.22); color: #fff; }
.bubble-text pre {
  background: #181825; color: #f8f8f2; padding: 10px 12px; border-radius: 12px;
  overflow-x: auto; font-family: "Cascadia Code", Consolas, monospace; font-size: 12.5px;
  margin: 8px 0;
}
.bubble-text pre code { background: transparent; padding: 0; color: inherit; }
.mention-highlight {
  font-weight: 700; text-decoration: underline; text-underline-offset: 2px;
}

/* Under-Bubble Timestamp, Quick Actions & Read Checkmarks ("Leído ✓✓") */
.bubble-foot {
  display: flex; align-items: center; gap: 8px; margin-top: 4px;
  font-size: 11.5px; color: var(--muted); padding: 0 4px;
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

/* Bottom Composer Bar (Exact style of Sofia screenshot!) */
.composer-wrap {
  background: var(--composer-bg); backdrop-filter: blur(14px);
  border-top: 1px solid var(--border); padding: 10px 18px 14px;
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

.composer-row {
  display: flex; align-items: flex-end; gap: 10px;
}
.circle-tool-btn {
  width: 40px; height: 40px; border-radius: 50%; border: none;
  background: var(--input-bg); color: var(--muted); font-size: 19px; font-weight: 600;
  display: grid; place-items: center; cursor: pointer; flex-shrink: 0;
  transition: background 0.15s, color 0.15s, transform 0.1s;
}
.circle-tool-btn:hover { color: var(--accent); transform: scale(1.05); }

.input-pill {
  flex: 1; display: flex; align-items: center; background: var(--input-bg);
  border-radius: 24px; padding: 6px 14px; border: 1.5px solid transparent;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.input-pill:focus-within {
  border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft);
  background: var(--card-bg);
}
.input-pill textarea {
  flex: 1; border: none; background: transparent; color: var(--ink);
  font-size: 14.5px; line-height: 1.42; resize: none; outline: none;
  max-height: 130px; min-height: 24px; padding: 3px 2px; overflow-y: hidden;
}
.pill-tag-btn {
  border: none; background: transparent; color: var(--muted); font-size: 15px;
  font-weight: 700; cursor: pointer; padding: 4px 6px; border-radius: 8px;
}
.pill-tag-btn:hover { color: var(--accent); background: var(--accent-soft); }

.send-fab {
  width: 46px; height: 46px; border-radius: 50%; border: none; flex-shrink: 0;
  background: var(--send-btn); color: #fff; cursor: pointer;
  display: grid; place-items: center; font-size: 19px;
  box-shadow: 0 5px 16px rgba(236, 72, 153, 0.36);
  transition: transform 0.14s, filter 0.14s;
}
.send-fab:hover { transform: scale(1.06); filter: brightness(1.05); }
.send-fab:active { transform: scale(0.96); }

/* Right Info Drawer (Group Contact Info, Team Roster & Governed Improvements) */
.info-drawer {
  width: 292px; min-width: 270px; background: var(--sidebar-bg); border-left: 1px solid var(--border);
  display: flex; flex-direction: column; overflow-y: auto;
  transition: margin-right 0.22s ease;
}
.info-drawer.collapsed { display: none; }
.drawer-section {
  padding: 16px 18px; border-bottom: 1px solid var(--border);
}
.drawer-label {
  font-size: 11px; font-weight: 800; letter-spacing: 0.07em; color: var(--muted);
  text-transform: uppercase; margin-bottom: 11px; display: flex; justify-content: space-between; align-items: center;
}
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
  background: var(--card-bg); border-radius: 26px; border: 1px solid var(--border);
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
</style>
</head>
<body>
<div class="app-shell">
  <!-- LEFT SIDEBAR: Telegram / WhatsApp Chat List -->
  <aside class="sidebar">
    <div class="sidebar-top">
      <div class="brand-row">
        <div class="brand-title">
          <div class="brand-logo">✦</div>
          <span>Dot Chat</span>
        </div>
        <div class="top-mini-actions">
          <button class="icon-pill" id="btnTheme" title="Cambiar tema visual (Pastel / Telegram / Oscuro)">✨ Tema</button>
          <button class="icon-pill" id="btnConnectionsTop" title="Configurar APIs y modelos gratuitos">🔑 APIs</button>
        </div>
      </div>
      <div class="search-box">
        <span class="search-icon">🔍</span>
        <input type="text" id="chatSearch" placeholder="Buscar chat o proyecto...">
      </div>
    </div>

    <div class="chat-list" id="chatList"></div>

    <div class="sidebar-footer">
      <button class="btn-new-project" id="btnLinkProject">＋ Vincular proyecto Git</button>
    </div>
  </aside>

  <!-- CENTER CHAT STAGE -->
  <main class="chat-stage chat-wallpaper" id="chatStage">
    <!-- Header -->
    <header class="chat-header" id="chatHeader" style="display:none">
      <div class="header-left" id="headerInfoToggle" title="Ver participantes y detalles del grupo">
        <div class="avatar-stack" id="headerAvatars"></div>
        <div class="header-titles">
          <div class="header-name"><span id="headerTitle">Proyecto</span> <span>✨</span></div>
          <div class="header-status">
            <span class="status-dot" id="headerDot"></span>
            <span id="headerSubtitle">En línea</span>
          </div>
        </div>
      </div>
      <div class="header-actions">
        <button class="hdr-btn" id="btnTeamDebate" title="Debate abierto entre todos los agentes del grupo">💬 @equipo</button>
        <button class="hdr-btn" id="btnConsultCode" title="Inspeccionar repositorio y proponer mejora">🔍 Revisar repo</button>
        <button class="hdr-btn" id="btnRetryTop" style="display:none">↻ Reintentar</button>
        <button class="hdr-btn danger" id="btnStopResume" style="display:none">⏹ Detener</button>
        <button class="hdr-btn icon-only" id="btnToggleLogs" title="Mostrar u ocultar eventos técnicos de Git/Kit">🧾</button>
        <button class="hdr-btn icon-only" id="btnToggleDrawer" title="Abrir panel del equipo y mejoras">⋮</button>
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
          <div class="quick-menu-item" data-act="inspect-code">🔍 Consultar mejora de código</div>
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
          <button class="circle-tool-btn" id="btnPlus" title="Acciones y adjuntos">＋</button>
          <button class="circle-tool-btn" id="btnEmoji" title="Insertar emoji">😊</button>
          <div class="input-pill">
            <textarea id="msgInput" rows="1" placeholder="Escribe un mensaje, @agente o @equipo..."></textarea>
            <button class="pill-tag-btn" id="btnAtHint" title="Mencionar agente">@</button>
            <button class="pill-tag-btn" id="btnHashHint" title="Referenciar archivo del repositorio">#</button>
          </div>
          <button class="send-fab" id="btnSend" title="Enviar mensaje (Enter)">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"></line><polygon points="22 2 15 22 11 13 2 9 22 2"></polygon></svg>
          </button>
        </div>
      </div>
    </div>
  </main>

  <!-- RIGHT DRAWER: Group Info, Agents & Governed Kit Workflow -->
  <aside class="info-drawer" id="infoDrawer">
    <div class="drawer-section">
      <div class="drawer-label">
        <span>Equipo de Agentes</span>
        <button class="icon-pill" id="btnAddAgent">＋ Añadir</button>
      </div>
      <div id="drawerMembers"></div>
      <small style="color:var(--muted);font-size:11.5px;display:block;margin-top:6px">
        Haz clic en un agente para configurar su API (gratuita o propia), modelo, avatar e instrucciones.
      </small>
    </div>

    <div class="drawer-section">
      <div class="drawer-label">
        <span>Mejora de Código (Kit)</span>
        <span id="kitPhaseBadge" class="chip-api-tag">Libre</span>
      </div>
      <div id="drawerWorkBox"></div>
    </div>

    <div class="drawer-section">
      <div class="drawer-label">
        <span>Conexión & Presupuesto</span>
        <div style="display:flex;gap:5px">
          <button class="icon-pill" id="btnNewDebateDrawer" title="Reiniciar contador de intervenciones y tiempo de esta charla">🔄 Nuevo debate</button>
          <button class="icon-pill" id="btnOpenLimits">Ajustar</button>
        </div>
      </div>
      <div id="drawerUsage" style="font-size:12.5px;color:var(--muted);line-height:1.6"></div>
    </div>
  </aside>
</div>

<!-- MODAL 1: API Connections & Free Default Settings -->
<div class="modal-backdrop" id="modalConnections">
  <div class="modal-card wide">
    <div class="modal-head">
      <h2>🔑 Conexiones API y Modelo Gratuito por Defecto</h2>
      <button class="modal-close" data-close="modalConnections">✕</button>
    </div>
    <div class="modal-body">
      <div class="provider-card" style="background:var(--accent-soft);border-color:var(--accent)">
        <div class="provider-head">
          <div class="provider-title">🧠 Enrutamiento Automático de Modelos (Smart Auto · Ahorro de Tokens)</div>
          <button class="btn-primary" id="btnApplyOpenAIAll" title="Configura todos tus agentes existentes en OpenAI con selección automática de modelo">⚡ Activar OpenAI Auto en todos los agentes</button>
        </div>
        <p style="font-size:12.6px;margin:6px 0 10px;line-height:1.45">
          Cuando un agente tiene el modelo en <strong><code>auto</code></strong>, elige automáticamente en cada mensaje según su rol y dificultad:
          <strong><code>gpt-5-nano</code></strong> (charla rápida/coordinación · $0.05/1M),
          <strong><code>gpt-5-mini</code></strong> (código y análisis · $0.25/1M),
          <strong><code>o4-mini</code></strong> (auditoría QA y bugs complejos) o
          <strong><code>gpt-5</code></strong> (entregas críticas), recortando historial innecesario y aprovechando caché de prompts (-90%).
        </p>
        <div class="grid-2" style="margin-bottom:10px">
          <div class="field" style="margin:0">
            <label>Modo por defecto al crear agentes</label>
            <select id="prefDefaultProvider">
              <option value="auto">Automático (modo Gratis)</option>
              <option value="openai">OpenAI Smart Auto (Nano / Mini / o4-mini / GPT-5)</option>
              <option value="free">Gratuito por defecto (Auto-Fallback $0)</option>
              <option value="gemini">Google Gemini Smart Auto</option>
              <option value="deepseek">DeepSeek Smart Auto</option>
            </select>
          </div>
          <div class="field" style="margin:0">
            <label>Presupuesto mensual objetivo (USD)</label>
            <input type="number" id="prefMonthlyBudget" min="1" max="10000" step="1" value="100">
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
        </div>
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
  <div class="modal-card">
    <div class="modal-head">
      <h2 id="agentModalTitle">✨ Configurar Agente</h2>
      <button class="modal-close" data-close="modalAgent">✕</button>
    </div>
    <div class="modal-body">
      <div id="agentTemplatesSection">
        <div class="drawer-label">Añadir especialista en 1 clic (con modelo gratuito)</div>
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
      <div class="grid-2">
        <div class="field">
          <label>Nombre del agente (sin espacios)</label>
          <input type="text" id="agName" placeholder="Ej: Sofia, Iria, Brais">
        </div>
        <div class="field">
          <label>Avatar y Color</label>
          <div style="display:flex;gap:8px">
            <input type="text" id="agAvatar" value="✨" style="width:64px;text-align:center;font-size:18px">
            <input type="color" id="agColor" value="#8b5cf6" style="height:40px;padding:3px;cursor:pointer">
          </div>
        </div>
      </div>

      <div class="grid-2">
        <div class="field">
          <label>Rol en el equipo</label>
          <select id="agProfile"></select>
        </div>
        <div class="field">
          <label>API para este agente</label>
          <select id="agProvider"></select>
        </div>
      </div>

      <div class="grid-2">
        <div class="field">
          <label>Modelo</label>
          <input type="text" id="agModel" list="agModelSuggestions" placeholder="auto / openrouter/free">
          <datalist id="agModelSuggestions"></datalist>
          <small id="agProviderHint">Por defecto usa el modelo gratuito activo con auto-fallback.</small>
        </div>
        <div class="field">
          <label>Alias de clave</label>
          <input type="text" id="agAlias" value="DEFAULT" placeholder="DEFAULT">
          <small>Usa DEFAULT o un alias distinto por cuenta.</small>
        </div>
      </div>

      <div class="field" id="agCustomUrlWrap" style="display:none">
        <label>Base URL compatible con OpenAI</label>
        <input type="text" id="agCustomUrl" placeholder="http://127.0.0.1:1234/v1/chat/completions">
      </div>

      <div class="field">
        <label>Personalidad, instrucciones y especialidad</label>
        <textarea id="agInstructions" rows="3" placeholder="Indica cómo debe colaborar, revisar o programar este agente..."></textarea>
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
      <label style="display:flex;align-items:center;gap:8px;font-size:13px;cursor:pointer">
        <input type="checkbox" id="projStarterTeam" checked>
        <span>Añadir automáticamente un equipo inicial gratuito (Sofía ✨, Iria 👩‍💻 y Brais 🔍)</span>
      </label>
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

<!-- MODAL 6: Budget Limits -->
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
    </div>
    <div class="modal-foot">
      <button class="btn-secondary" data-close="modalLimits">Cancelar</button>
      <button class="btn-primary" id="btnSaveLimits">Aplicar límites</button>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
const TOKEN = "__DOTCHAT_TOKEN__";
const EMOJIS = ["✨","😊","🚀","👍","🔥","💡","🎯","👩‍💻","🔍","🛡️","🎨","⚡","✅","❤️","🙌","🤔","📌","🎉","🛠️","📎","🌟"];
const THEMES = ["pastel", "telegram", "dark"];
const THEME_NAMES = { pastel: "✨ Pastel", telegram: "💙 Telegram", dark: "🌙 Oscuro" };

let S = {
  prefs: { theme: "pastel", default_provider: "auto", monthly_budget_usd: 100, free_primary: "openrouter", max_hops: 3 },
  budget: { month: "", budget_usd: 100, spent_usd: 0, remaining_usd: 100, percent: 0, calls: 0, tokens: 0, cached_tokens: 0 },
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
  suggestItems: [],
  suggestIdx: 0,
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
}

function fmtTime(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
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

function applyTheme(theme) {
  S.prefs.theme = THEMES.includes(theme) ? theme : "pastel";
  document.documentElement.setAttribute("data-theme", S.prefs.theme);
  document.getElementById("btnTheme").textContent = THEME_NAMES[S.prefs.theme];
}

function providerShortBadge(prov, model, routeReason = "", costUsd = 0) {
  let base = "";
  if (prov === "free") base = "Gratis · Auto";
  else if (prov === "openrouter") base = (model || "").includes(":free") || model === "openrouter/free" ? "OpenRouter · Gratis" : `OpenRouter · ${model}`;
  else if (prov === "openai") base = `OpenAI · ${model || "auto"}`;
  else if (prov === "gemini") base = `Gemini · ${model || "Flash"}`;
  else if (prov === "groq") base = `Groq · ${model || "Fast"}`;
  else if (prov === "ollama") base = `Ollama · ${model || "Local"}`;
  else if (prov === "deepseek") base = `DeepSeek · ${model || "auto"}`;
  else base = `${prov} · ${model || ""}`;
  if (routeReason && routeReason !== "Modelo fijo") base += ` (${routeReason})`;
  if (costUsd && costUsd > 0) {
    base += costUsd < 0.01 ? ` · $${costUsd.toFixed(4)}` : ` · $${costUsd.toFixed(3)}`;
  }
  return base;
}

/* Render Sidebar Chat List */
function renderSidebar() {
  const openaiConn = S.connections.find(c => c.id === "openai");
  const anyReady = S.connections.some(c => !["free", "bridge", "ollama"].includes(c.id) && c.configured) || (S.connections.find(c => c.id === "free") || {}).configured;
  const topBtn = document.getElementById("btnConnectionsTop");
  if (openaiConn && openaiConn.configured) {
    topBtn.className = "icon-pill ok";
    topBtn.textContent = "🟢 OpenAI Auto";
  } else if (anyReady) {
    topBtn.className = "icon-pill ok";
    topBtn.textContent = "🟢 APIs";
  } else {
    topBtn.className = "icon-pill warn";
    topBtn.textContent = "🔑 Configurar API";
  }

  const q = document.getElementById("chatSearch").value.trim().toLowerCase();
  const list = document.getElementById("chatList");
  const filtered = S.rooms.filter(r => !q || r.name.toLowerCase().includes(q) || r.last_text.toLowerCase().includes(q));
  if (!filtered.length) {
    list.innerHTML = `<div style="padding:26px 14px;text-align:center;color:var(--muted);font-size:13px">
      No hay chats vinculados todavía.<br>Pulsa <strong>Vincular proyecto Git</strong> abajo.
    </div>`;
    return;
  }
  list.innerHTML = filtered.map(r => {
    const active = S.room && S.room.id === r.id ? " active" : "";
    const initials = (r.name || "P").slice(0, 2).toUpperCase();
    const isTyping = r.live && r.live.active;
    const preview = isTyping
      ? `✍️ ${esc(r.live.name)} ${esc(r.live.stage)}`
      : (r.last_author ? `<strong>${esc(r.last_author)}:</strong> ${esc(r.last_text)}` : esc(r.last_text));
    return `
      <div class="chat-item${active}" onclick="switchRoom('${r.id}')">
        <div class="chat-avatar">
          <span>${r.avatars[0] ? esc(r.avatars[0].avatar) : esc(initials)}</span>
          <span class="dot-online" style="background:${r.blocked ? '#ef4444' : 'var(--online)'}"></span>
        </div>
        <div class="chat-meta">
          <div class="chat-row1">
            <span class="chat-name">${esc(r.name)}</span>
            <span class="chat-time">${fmtTime(r.last_at)}</span>
          </div>
          <div class="chat-preview ${isTyping ? 'typing' : ''}">${preview}</div>
          ${r.task_badge ? `<span class="chat-badge">${esc(r.task_badge)}</span>` : ""}
        </div>
      </div>`;
  }).join("");
}

/* Render Active Room Header, Feed & Right Drawer */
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
    drawer.classList.add("collapsed");
    feed.innerHTML = `
      <div class="empty-hero">
        <div style="font-size:44px;margin-bottom:10px">✨💬</div>
        <h2 style="margin:0 0 8px">Bienvenido a Dot Chat</h2>
        <p style="color:var(--muted);font-size:14px;line-height:1.55;margin-bottom:18px">
          Habla con tu equipo de agentes como en Telegram o WhatsApp. Configura una API gratuita una sola vez
          (OpenRouter, Gemini, Groq u Ollama) o personaliza la API de cada agente.
        </p>
        <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap">
          <button class="btn-primary" onclick="openProjectModal()">＋ Vincular proyecto Git</button>
          <button class="btn-secondary" onclick="openConnectionsModal()">🔑 Configurar API gratuita</button>
        </div>
      </div>`;
    return;
  }

  hdr.style.display = "flex";
  chips.style.display = "flex";
  comp.style.display = "block";

  // Header Avatars & Live Status
  const avHtml = r.members.slice(0, 4).map(m =>
    `<div class="avatar-circle" style="background:${esc(m.color)}">${esc(m.avatar)}</div>`
  ).join("") || `<div class="avatar-circle" style="background:#8b5cf6">✦</div>`;
  document.getElementById("headerAvatars").innerHTML = avHtml;
  document.getElementById("headerTitle").textContent = r.name;

  const dot = document.getElementById("headerDot");
  const sub = document.getElementById("headerSubtitle");
  if (r.blocked) {
    dot.className = "status-dot paused";
    sub.textContent = "Grupo en pausa · pulsa Reanudar arriba";
  } else if (r.live && r.live.active) {
    dot.className = "status-dot typing";
    const qTxt = r.live.queued && r.live.queued.length ? ` (después: @${r.live.queued.join(", @")})` : "";
    sub.textContent = `${r.live.name} está ${r.live.stage}${qTxt}`;
  } else {
    dot.className = "status-dot";
    const names = r.members.map(m => m.name).join(", ");
    sub.textContent = r.members.length ? `En línea · ${names}` : "Añade agentes al equipo";
  }

  // Stop / Resume & Retry Buttons
  const btnStop = document.getElementById("btnStopResume");
  if (r.blocked || (r.live && r.live.active)) {
    btnStop.style.display = "inline-flex";
    btnStop.textContent = r.blocked ? "▶ Reanudar" : "⏹ Detener";
  } else {
    btnStop.style.display = "none";
  }
  const btnRetry = document.getElementById("btnRetryTop");
  if (r.retry) {
    btnRetry.style.display = "inline-flex";
    btnRetry.textContent = `↻ Reintentar #${r.retry.message_id}`;
    btnRetry.onclick = () => doRetry(r.retry.message_id);
  } else {
    btnRetry.style.display = "none";
  }

  // Quick Agent Mention Chips Bar
  chips.innerHTML = `
    <div class="agent-chip" onclick="insertMention('equipo')" title="Mencionar a todo el equipo para que debatan">
      <span class="chip-av" style="background:linear-gradient(135deg,#8b5cf6,#ec4899)">🤝</span>
      <span>@equipo</span>
    </div>` +
    r.members.map(m => `
      <div class="agent-chip" onclick="insertMention('${esc(m.name)}')" oncontextmenu="event.preventDefault();openEditAgent('${m.id}')" title="Clic para mencionar a @${esc(m.name)} · Clic derecho para cambiar su API">
        <span class="chip-av" style="background:${esc(m.color)}">${esc(m.avatar)}</span>
        <span>@${esc(m.name)}</span>
        <span class="chip-api-tag">${esc(m.provider === 'free' ? 'Gratis' : m.provider)}</span>
      </div>`).join("") +
    `<div class="agent-chip" onclick="openNewAgent()" style="border-style:dashed">＋ Agente</div>`;

  // Render Messages Feed
  const itemsHtml = [];
  for (const e of r.events) {
    const isMine = Boolean(e.human);
    const isAgent = Boolean(e.member);

    if (!isMine && !isAgent) {
      if (e.diff_card) {
        const lines = e.text.split("\n");
        const headLine = lines[0] || "";
        const checkLine = lines[1] || "";
        const diffBody = lines.slice(2).join("\n");
        itemsHtml.push(`
          <div class="rich-card">
            <div class="rich-card-head">
              <div class="rich-card-title">🌿 Commit preparado en rama · <code>${esc(headLine)}</code></div>
              <span class="badge-free">${esc(checkLine)}</span>
            </div>
            <div class="diff-box">${renderDiffHtml(diffBody)}</div>
          </div>`);
        continue;
      }
      if (e.inspection) {
        itemsHtml.push(`
          <div class="rich-card">
            <div class="rich-card-head">
              <div class="rich-card-title">🔎 ${esc(e.author)}</div>
              ${e.path ? `<button class="icon-pill" data-path="${esc(e.path)}" onclick="openRepoFile(this.dataset.path)">Ver ${esc(e.path)}</button>` : ""}
            </div>
            <div style="font-size:13px;color:var(--ink);white-space:pre-wrap">${esc(e.text)}</div>
          </div>`);
        continue;
      }
      if (e.notice) {
        const needsReset = e.text.includes("Nuevo debate");
        const btnReset = needsReset ? ` <button class="icon-pill" style="margin-left:6px" onclick="resetDebateNow()">🔄 Nuevo debate</button>` : "";
        itemsHtml.push(`<div class="sys-pill-row"><div class="sys-pill notice">⚠️ ${esc(e.text)}${btnReset}</div></div>`);
        continue;
      }
      if (S.showTechLogs || (e.author === "Sistema" && !e.text.startsWith("Se une @"))) {
        itemsHtml.push(`<div class="sys-pill-row"><div class="sys-pill">${esc(e.author)} · ${esc(e.text.split("\n")[0])}</div></div>`);
      }
      continue;
    }

    const rowCls = isMine ? "mine" : "theirs";
    const avStyle = `background:${esc(e.color || "#8b5cf6")}`;
    const quoteHtml = e.quote ? `
      <div class="quote-block" onclick="scrollToEvent(${e.quote.id})">
        <div class="quote-author">↩ ${esc(e.quote.author)}</div>
        <div class="quote-text">${esc(e.quote.text)}</div>
      </div>` : "";

    let headerHtml = "";
    if (!isMine) {
      const stageTxt = e.stage ? ` · ${e.stage}` : (e.hop ? " · Relevo" : "");
      headerHtml = `
        <div class="bubble-header">
          <span class="sender-name" style="color:${esc(e.color || 'var(--accent)')}" onclick="openEditAgent('${e.member}')">${esc(e.author)}</span>
          <span class="sender-badge">${esc((e.profile || "agente") + stageTxt)}</span>
          <span class="sender-model">${esc(providerShortBadge(e.provider || "", e.model || "", e.route_reason || "", e.cost_usd || 0))}</span>
        </div>`;
    }

    let checkHtml = "";
    if (isMine) {
      if (e.receipt === "failed") checkHtml = `<span class="checks failed">Error !</span>`;
      else if (e.receipt === "read") checkHtml = `<span>Leído</span> <span class="checks read">✓✓</span>`;
      else if (e.receipt === "typing") checkHtml = `<span>Escribiendo…</span> <span class="checks read">✓✓</span>`;
      else checkHtml = `<span>Enviado</span> <span class="checks">✓</span>`;
    }

    itemsHtml.push(`
      <div class="msg-row ${rowCls}" id="ev-${e.id}">
        ${!isMine ? `<div class="msg-avatar" style="${avStyle}" onclick="openEditAgent('${e.member}')" title="Configurar a ${esc(e.author)}">${esc(e.avatar || "✨")}</div>` : ""}
        <div class="msg-col">
          <div class="bubble">
            ${headerHtml}
            ${quoteHtml}
            <div class="bubble-text">${renderMarkdown(e.text)}</div>
          </div>
          <div class="bubble-foot">
            <span>${fmtTime(e.at)}</span>
            ${checkHtml}
            <button class="reply-btn-inline" data-author="${esc(e.author)}" data-preview="${esc(e.text.split("\n")[0].slice(0, 60))}" onclick="setReply(${e.id}, this.dataset.author, this.dataset.preview)">↩ Responder</button>
          </div>
        </div>
      </div>`);
  }

  // Inline Draft Proposal Action Card
  if (r.draft && r.draft.report) {
    const rep = r.draft.report;
    itemsHtml.push(`
      <div class="rich-card" style="border-color:var(--accent)">
        <div class="rich-card-head">
          <div class="rich-card-title">✨ Propuesta lista para llevar a código · <code>${esc(rep.path)}</code></div>
          <span class="badge-free">Línea ${rep.line}</span>
        </div>
        <div style="font-size:13.5px;margin-bottom:6px"><strong>${esc(rep.title)}</strong></div>
        <div class="card-actions">
          <button class="btn-primary" onclick="openWorkModal(true)">🚀 Preparar mejora con este borrador</button>
          <button class="btn-secondary" data-path="${esc(rep.path)}" onclick="openRepoFile(this.dataset.path)">🔍 Inspeccionar archivo</button>
        </div>
      </div>`);
  }

  // Inline Operational Delivery Approval Card (Diff / Review Verdict)
  if (r.job_card) {
    const jc = r.job_card;
    itemsHtml.push(`
      <div class="rich-card" style="border-color:#10b981">
        <div class="rich-card-head">
          <div class="rich-card-title">${esc(jc.avatar)} Entrega propuesta por ${esc(jc.agent)} · <code>${esc(jc.path)}</code></div>
          <span class="badge-paid">${jc.phase === "execute" ? "Cambio de código" : "Dictamen: " + esc(jc.decision)}</span>
        </div>
        ${jc.text ? `<div style="font-size:13.5px;margin-bottom:8px">${renderMarkdown(jc.text)}</div>` : ""}
        ${jc.diff ? `<div class="diff-box">${renderDiffHtml(jc.diff)}</div>` : ""}
        <div class="card-actions">
          ${jc.state === "ready" ? `<button class="btn-primary" onclick="workAction('apply')">✅ Confirmar y entregar al Kit</button>` : ""}
          <button class="btn-secondary" onclick="workAction('discard')">❌ Descartar propuesta</button>
        </div>
      </div>`);
  }

  // Live Streaming / Typing Agent Bubble!
  itemsHtml.push(`<div id="liveStreamSlot"></div>`);
  feed.innerHTML = itemsHtml.join("");
  renderLiveBubble(r.live);

  if (scrollBottom) {
    const fc = document.getElementById("feedContainer");
    fc.scrollTop = fc.scrollHeight;
  }

  renderDrawer(r);
}

function renderLiveBubble(live) {
  const slot = document.getElementById("liveStreamSlot");
  if (!slot) return;
  if (!live || !live.active) {
    slot.innerHTML = "";
    return;
  }
  const bodyHtml = live.partial
    ? `<div class="bubble-text">${renderMarkdown(live.partial)}</div>`
    : `<div class="typing-dots"><span></span><span></span><span></span></div>`;
  slot.innerHTML = `
    <div class="msg-row theirs">
      <div class="msg-avatar" style="background:${esc(live.color || '#8b5cf6')}">${esc(live.avatar || "✨")}</div>
      <div class="msg-col">
        <div class="bubble">
          <div class="bubble-header">
            <span class="sender-name" style="color:${esc(live.color || 'var(--accent)')}">${esc(live.name)}</span>
            <span class="sender-badge">${esc(live.stage)}</span>
            <span class="sender-model">${esc(providerShortBadge(live.provider, live.model, live.route_reason || ""))}</span>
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

function renderDrawer(r) {
  // Members list
  const memBox = document.getElementById("drawerMembers");
  memBox.innerHTML = r.members.map(m => {
    const isFree = ["free", "ollama", "gemini", "groq"].includes(m.provider) || (m.model || "").includes(":free") || m.model === "openrouter/free";
    return `
      <div class="member-card" onclick="openEditAgent('${m.id}')">
        <div class="avatar-circle" style="width:38px;height:38px;font-size:17px;background:${esc(m.color)}">${esc(m.avatar)}</div>
        <div class="member-info">
          <div class="member-name">
            <span>@${esc(m.name)}</span>
            <span class="api-pill ${isFree ? '' : 'paid'}">${esc(m.provider === 'free' ? 'Gratis' : m.provider)}</span>
          </div>
          <div class="member-sub">${esc(S.catalog_profiles[m.profile] || m.profile)} · ${esc(m.model)}</div>
        </div>
        <span style="color:var(--muted);font-size:14px">⚙️</span>
      </div>`;
  }).join("") || `<div style="font-size:13px;color:var(--muted)">Sin agentes aún. Pulsa + Añadir.</div>`;

  // Governed Kit Work Section
  const st = r.kit_status || {};
  const t = st.task;
  const badge = document.getElementById("kitPhaseBadge");
  const wbox = document.getElementById("drawerWorkBox");
  if (r.pending) {
    badge.textContent = "Pendiente";
    wbox.innerHTML = `<button class="btn-primary" style="width:100%" onclick="workAction('replay')">↻ Recuperar operación Git</button>`;
  } else if (!t) {
    badge.textContent = "Conversación libre";
    wbox.innerHTML = `
      <p style="font-size:12.5px;color:var(--muted);margin:0 0 10px;line-height:1.45">
        Chatea libremente con tus agentes o inicia una mejora formal con control de ramas y revisión independiente.
      </p>
      <div style="display:flex;flex-direction:column;gap:7px">
        ${r.draft ? `<button class="btn-primary" onclick="openWorkModal(true)">✨ Preparar mejora detectada</button>` : ""}
        <button class="btn-primary" onclick="openWorkModal(false)">🚀 Nueva mejora de código</button>
        <button class="btn-secondary" onclick="doConsult('inspect')">🔍 Inspeccionar repo con el equipo</button>
      </div>`;
  } else {
    badge.textContent = `${t.id} · ${t.phase}`;
    const labels = {
      define: "✅ 1. Confirmar criterios de tarea",
      execute: "💻 2. Pedir cambio en código al agente",
      verify: "🔎 3. Pedir revisión independiente",
      close: "🏁 4. Verificar integración en rama",
    };
    wbox.innerHTML = `
      <div style="font-size:13px;font-weight:700;margin-bottom:4px">${esc(t.title)}</div>
      <div style="font-size:11.5px;color:var(--muted);margin-bottom:10px">
        Responsable: <strong>${esc(t.owner)}</strong> · Commit <code>${esc((t.head || "").slice(0, 9))}</code>
        ${r.work ? `<br>Archivo: <code>${esc(r.work.path)}</code>` : ""}
      </div>
      ${(!r.job_card && !(r.live && r.live.active))
        ? `<button class="btn-primary" style="width:100%" onclick="workAction('turn')">${labels[t.phase] || "Avanzar turno"}</button>`
        : `<div style="font-size:12px;color:var(--accent);font-weight:600">Resuelve o espera la propuesta en el chat.</div>`}
    `;
  }

  // Usage & Monthly Budget ($100 tracker)
  const u = r.usage, lim = r.limits, b = S.budget || { budget_usd: 100, spent_usd: 0, percent: 0, cached_tokens: 0 };
  const barColor = b.percent > 85 ? "#ef4444" : (b.percent > 60 ? "#f59e0b" : "#10b981");
  document.getElementById("drawerUsage").innerHTML = `
    <div style="margin-bottom:9px;padding:9px 11px;border-radius:12px;background:var(--input-bg)">
      <div style="display:flex;justify-content:space-between;font-weight:700;color:var(--ink);font-size:12.5px">
        <span>Gasto estimado del mes (${esc(b.month || "actual")})</span>
        <span>$${Number(b.spent_usd || 0).toFixed(4)} / $${Number(b.budget_usd || 100).toFixed(0)}</span>
      </div>
      <div style="height:6px;border-radius:999px;background:rgba(139,92,246,0.14);margin:6px 0;overflow:hidden">
        <div style="height:100%;width:${Math.max(1, b.percent || 0)}%;background:${barColor};border-radius:999px"></div>
      </div>
      <div style="font-size:11px;display:flex;justify-content:space-between">
        <span>Disponible: <strong>$${Number(b.remaining_usd ?? 100).toFixed(2)}</strong></span>
        <span>Caché ahorrada: <strong>${b.cached_tokens || 0} tok</strong></span>
      </div>
    </div>
    <div>Intervenciones en ronda: <strong>${u.count} / ${lim.calls}</strong></div>
    ${u.count >= lim.calls ? '<div>El límite de la ronda se alcanzó. Pulsa Nuevo debate para seguir conversando.</div>' : ''}
    <div>Tokens en esta sala: <strong>${u.tokens || 0}</strong>${u.cost_usd ? ` · <strong>$${Number(u.cost_usd).toFixed(4)}</strong>` : ""}</div>
    <div>Salida reservada: <strong>${u.reserved} / ${lim.total}</strong></div>
    <div style="margin-top:6px;font-size:11px;word-break:break-all">Repo: <code>${esc(r.root)}</code></div>
  `;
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

function connectSSE() {
  const es = new EventSource(`/api/stream?token=${encodeURIComponent(TOKEN)}`);
  es.addEventListener("live_typing", ev => {
    const pkt = JSON.parse(ev.data);
    const rSum = S.rooms.find(x => x.id === pkt.room_id);
    if (rSum) { rSum.live = pkt.live; renderSidebar(); }
    if (S.room && S.room.id === pkt.room_id) {
      S.room.live = pkt.live;
      const dot = document.getElementById("headerDot");
      const sub = document.getElementById("headerSubtitle");
      if (pkt.live && pkt.live.active) {
        dot.className = "status-dot typing";
        sub.textContent = `${pkt.live.name} está ${pkt.live.stage}`;
      }
      renderLiveBubble(pkt.live);
    }
  });
  es.addEventListener("room_update", async ev => {
    const pkt = JSON.parse(ev.data);
    await loadBootstrap(S.room ? S.room.id : pkt.room_id, true);
  });
  es.onerror = () => {
    es.close();
    setTimeout(connectSSE, 1800);
  };
}

/* User Actions */
async function switchRoom(id) {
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

async function doConsult(mode) {
  if (!S.room) return;
  try {
    const res = await api("/api/consult", { room_id: S.room.id, mode });
    S.room = res.room; S.rooms = res.rooms;
    renderSidebar(); renderRoom(true);
  } catch (e) { toast(e.message, true); }
}

async function doRetry(messageId) {
  try {
    const res = await api("/api/retry", { room_id: S.room.id, message_id: messageId });
    S.room = res.room; S.rooms = res.rooms;
    renderSidebar(); renderRoom(true);
  } catch (e) { toast(e.message, true); }
}

async function workAction(kind) {
  if (!S.room) return;
  try {
    const res = await api(`/api/work/${kind}`, { room_id: S.room.id });
    S.room = res.room; S.rooms = res.rooms;
    renderSidebar(); renderRoom(true);
    toast("Operación completada");
  } catch (e) { toast(e.message, true); }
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

/* Connections & Free Models Modal */
async function openConnectionsModal() {
  openModal("modalConnections");
  try {
    const data = await api("/api/connections");
    S.connections = data.connections;
    S.prefs = data.prefs;
    if (data.budget) S.budget = data.budget;
    document.getElementById("prefDefaultProvider").value = S.prefs.default_provider || "auto";
    document.getElementById("prefMonthlyBudget").value = S.prefs.monthly_budget_usd ?? 100;
    document.getElementById("prefFreePrimary").value = S.prefs.free_primary || "openrouter";
    document.getElementById("prefMaxHops").value = String(S.prefs.max_hops ?? 3);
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
function populateAgentSelectors(selectedProfile = "backend", selectedProvider = "free") {
  const profSel = document.getElementById("agProfile");
  const avail = S.room && S.room.kit_status && S.room.kit_status.available ? S.room.kit_status.available : ["backend", "frontend", "review"];
  const allRoles = Array.from(new Set([...avail, ...Object.keys(S.catalog_profiles), "invitado"]));
  profSel.innerHTML = allRoles.map(r =>
    `<option value="${esc(r)}" ${r === selectedProfile ? "selected" : ""}>${esc(S.catalog_profiles[r] || r)} (${esc(r)})</option>`
  ).join("");

  const provSel = document.getElementById("agProvider");
  provSel.innerHTML = S.connections.map(c =>
    `<option value="${esc(c.id)}" ${c.id === selectedProvider ? "selected" : ""}>${c.free ? "🟢 " : "🟣 "}${esc(c.label)}</option>`
  ).join("");
  onAgentProviderChange();
}

function onAgentProviderChange() {
  const pid = document.getElementById("agProvider").value;
  const conn = S.connections.find(c => c.id === pid);
  const dl = document.getElementById("agModelSuggestions");
  const modInp = document.getElementById("agModel");
  const hint = document.getElementById("agProviderHint");
  const urlWrap = document.getElementById("agCustomUrlWrap");

  urlWrap.style.display = pid === "custom" ? "block" : "none";
  if (conn) {
    dl.innerHTML = (conn.models || []).map(m => `<option value="${esc(m)}"></option>`).join("");
    if (!modInp.value || modInp.dataset.autoSet === "1") {
      modInp.value = conn.default_model || "auto";
      modInp.dataset.autoSet = "1";
    }
    hint.textContent = conn.note || "";
  }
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
  populateAgentSelectors("backend", S.preferred_provider || "free");

  // Render 1-click templates
  const grid = document.getElementById("agentTemplatesGrid");
  grid.innerHTML = S.templates.map(t => `
    <div class="tpl-card" onclick="quickAddTemplate('${esc(t.key)}')">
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
  const avail = S.room.kit_status && S.room.kit_status.available ? S.room.kit_status.available : [];
  const profile = avail.includes(t.profile) || t.profile === "review" ? t.profile : (avail[0] || t.profile);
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
    toast(`@${name} se ha unido con modelo gratuito por defecto`);
  } catch (e) { toast(e.message, true); }
}

function openEditAgent(mid) {
  const m = S.roster.find(x => x.id === mid) || (S.room && S.room.members.find(x => x.id === mid));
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

  const pNeeds = S.room.project_needs || ["backend"];
  const activeNeeds = new Set(S.room.task_needs || [pNeeds[0]]);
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
  document.getElementById("chatSearch").oninput = renderSidebar;

  document.getElementById("headerInfoToggle").onclick = () => {
    document.getElementById("infoDrawer").classList.toggle("collapsed");
  };
  document.getElementById("btnToggleDrawer").onclick = () => {
    document.getElementById("infoDrawer").classList.toggle("collapsed");
  };
  document.getElementById("btnToggleLogs").onclick = () => {
    S.showTechLogs = !S.showTechLogs;
    renderRoom(false);
    toast(S.showTechLogs ? "Mostrando eventos técnicos del Kit" : "Vista limpia de conversación");
  };

  document.getElementById("btnTeamDebate").onclick = () => doConsult("team");
  document.getElementById("btnConsultCode").onclick = () => doConsult("inspect");
  document.getElementById("btnStopResume").onclick = async () => {
    if (!S.room) return;
    try {
      const res = await api("/api/stop", { room_id: S.room.id });
      S.room = res.room; S.rooms = res.rooms;
      renderSidebar(); renderRoom(true);
    } catch (e) { toast(e.message, true); }
  };

  document.getElementById("btnAddAgent").onclick = openNewAgent;
  document.getElementById("agProvider").onchange = onAgentProviderChange;
  document.getElementById("agModel").oninput = e => { e.target.dataset.autoSet = "0"; };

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
      const monthly_budget_usd = parseFloat(document.getElementById("prefMonthlyBudget").value || "100");
      const free_primary = document.getElementById("prefFreePrimary").value;
      const max_hops = parseInt(document.getElementById("prefMaxHops").value, 10);
      const data = await api("/api/prefs", { default_provider, monthly_budget_usd, free_primary, max_hops, auto_handoff: max_hops > 0 });
      S.prefs = data.prefs;
      S.preferred_provider = data.preferred_provider;
      if (data.budget) S.budget = data.budget;
      closeModal("modalConnections");
      renderRoom(false);
      toast("Preferencias y presupuesto guardados");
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

  document.getElementById("btnConfirmProject").onclick = async () => {
    const path = document.getElementById("projPath").value.trim();
    if (!path) { toast("Selecciona la carpeta del proyecto", true); return; }
    try {
      const data = await api("/api/projects/link", {
        path,
        project_name: document.getElementById("projName").value.trim(),
        starter_team: document.getElementById("projStarterTeam").checked,
      });
      S.rooms = data.rooms; S.room = data.active_room; S.roster = data.roster;
      closeModal("modalProject");
      renderSidebar(); renderRoom(true);
      toast("Proyecto vinculado correctamente");
    } catch (e) { toast(e.message, true); }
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
  document.getElementById("btnOpenLimits").onclick = () => {
    if (!S.room) return;
    document.getElementById("limCalls").value = S.room.limits.calls;
    document.getElementById("limSeconds").value = S.room.limits.seconds;
    document.getElementById("limOutput").value = S.room.limits.output;
    document.getElementById("limTotal").value = S.room.limits.total;
    openModal("modalLimits");
  };

  document.getElementById("btnSaveLimits").onclick = async () => {
    if (!S.room) return;
    try {
      const res = await api("/api/limits", {
        room_id: S.room.id,
        calls: document.getElementById("limCalls").value,
        seconds: document.getElementById("limSeconds").value,
        output: document.getElementById("limOutput").value,
        total: document.getElementById("limTotal").value,
      });
      S.room = res.room; closeModal("modalLimits"); renderRoom(false);
      toast("Límites actualizados");
    } catch (e) { toast(e.message, true); }
  };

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

  setInterval(() => { fetch("/api/heartbeat", { method: "POST", headers: { "X-DotChat-Token": TOKEN } }).catch(() => {}); }, 4000);

  await loadBootstrap(null, true);
  connectSSE();
});
</script>
</body>
</html>
"""
