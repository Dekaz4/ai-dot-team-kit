const TOKEN = document.querySelector('meta[name="dotchat-token"]').content;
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
  studioApps: new Map(),
  studioRequests: new Map(),
  catalog_profiles: {},
  rooms: [],
  room: null,
  replyTo: null,
  showTechLogs: false,
  useDraftInModal: false,
  teamView: "project",
  detailView: "changes",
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
  if (typeof robotAvatar === "function") return robotAvatar(person, cssClass);
  const isOrch = person.name === "MASTER IA" || person.avatar === "🤖";
  const color = /^#[a-f0-9]{6}$/i.test(person.color || "") ? person.color : (isOrch ? "#d97706" : "#4f46e5");
  if (isOrch) {
    return `<span class="${cssClass}" aria-hidden="true" style="background:${color}">${icon("brand")}</span>`;
  }
  const initial = Array.from((person.name || "?").trim())[0] || "?";
  return `<span class="${cssClass}" aria-hidden="true" style="background:${color}">${esc(person.avatar || initial.toLocaleUpperCase("es"))}</span>`;
}

function fmtUsd(val) {
  const n = Number(val || 0);
  if (!(n > 0)) return "$0.00";
  if (n >= 1) return `$${n.toFixed(2)}`;
  if (n >= 0.01) return `$${n.toFixed(3)}`;
  return `$${n.toFixed(4)}`;
}

function roomCompanions(r) {
  const members = r.members || [];
  const synced = r.engine === "paperclip" ? (r.paperclip?.available_profiles || []) : [];
  if (!synced.length) return members;
  return synced.map(p => ({...members.find(m => m.id === p.member_id), ...p,
    id:p.member_id, profile:p.role_profile_id || p.profile_id, role_name:p.role, model:p.requested_model || p.model}));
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
  text = text.replace(/(?<![\p{L}\p{M}\d_@])@([\p{L}\p{M}\d_-]+)/gu, '<span class="mention-highlight">@$1</span>');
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
  const current = S.room?.paperclip?.active_execution;
  const staged = new Set(current && current.head_sha === e.evidence?.sha ? current.delivery_files || [] : []);
  const paths = new Set([e.evidence?.file, ...(Array.isArray(e.evidence?.files) ? e.evidence.files : [])]);
  for (const match of (e.text || "").matchAll(/`([^`\n]+)`|#([\w./-]+\.\w+)\b/g)) paths.add(match[1] || match[2]);
  const links = [...paths].filter(p => tracked.has(p) || staged.has(p)).slice(0, 5);
  return links.length ? `<div class="file-links">${links.map(path =>
    `<button class="file-link" data-path="${esc(path)}" onclick="${staged.has(path) ? 'openPreviewFile' : 'openRepoFile'}(this.dataset.path)" title="Ver archivo versionado">${icon('file')}${esc(path)}</button>`).join("")}</div>` : "";
}

function applyTheme(theme) {
  S.prefs.theme = THEMES.includes(theme) ? theme : "pastel";
  document.documentElement.setAttribute("data-theme", S.prefs.theme);
  const button = document.getElementById("btnTheme");
  button.ariaLabel = button.title = `Cambiar tema · ${THEME_NAMES[S.prefs.theme]}`;
}

/* Render Sidebar Chat List */
function projectLabel(room, rooms = S.rooms) {
  const name = room.name || room.project || "Sala Paperclip";
  const key = name.trim().toLowerCase();
  const matches = rooms.filter(r => r.id !== room.id && r.name?.trim().toLowerCase() === key);
  if (!matches.length) return name;
  const prefix = room.id.slice(0, 6);
  return `#${matches.some(r => r.id.startsWith(prefix)) ? room.id : prefix} · ${name}`;
}

function renderSidebar() {
  const anyReady = S.connections.some(c => !["free", "bridge", "ollama"].includes(c.id) && c.configured) || (S.connections.find(c => c.id === "free") || {}).configured;
  const topBtn = document.getElementById("btnConnectionsTop");
  topBtn.title = anyReady ? "Conexiones y modelos · API configurada" : "Configurar conexiones y modelos";

  const q = document.getElementById("chatSearch").value.trim().toLowerCase();
  const list = document.getElementById("chatList");
  document.getElementById("roomCount").textContent = S.rooms.length;
  const filtered = S.rooms.filter(r => !q || [r.name, r.last_text, "#" + r.id, r.root].some(s => s?.toLowerCase().includes(q)));
  if (!filtered.length) {
    list.innerHTML = `<div style="padding:26px 14px;text-align:center;color:var(--muted);font-size:13px">
      ${q ? "Ningún proyecto coincide con la búsqueda." : "Los proyectos que crees o vincules aparecerán aquí."}
    </div>`;
    return;
  }
  list.innerHTML = filtered.map(r => {
    const name = projectLabel(r);
    const active = S.room && S.room.id === r.id ? " active" : "";
    const isTyping = r.live && r.live.active;
    const preview = isTyping || r.live?.phase === "waiting_service"
      ? `${esc(r.live.name)} · ${esc(r.live.stage)}`
      : (r.last_author ? `<strong>${esc(r.last_author)}:</strong> ${esc(r.last_text)}` : esc(r.last_text));
    return `
      <button class="chat-item${active}" aria-current="${active ? 'true' : 'false'}" data-id="${esc(r.id)}" onclick="switchRoom(this.dataset.id)">
        <span class="chat-avatar">${icon("folder")}${isTyping ? '<span class="dot-online"></span>' : ''}</span>
        <span class="chat-meta">
          <span class="chat-row1">
            <span class="chat-name" title="${esc(r.root || name)}">${esc(name)}</span>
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
  if (agentProbeScope && agentProbeScope !== agentConnectionScope()) resetAgentProbe();
  if (S.openCodeView && !activeOpenCodeView(S.openCodeView)) closeModal("modalOpenCode");
  const hdr = document.getElementById("chatHeader");
  const chips = document.getElementById("agentChipsBar");
  const comp = document.getElementById("composerWrap");
  const drawer = document.getElementById("infoDrawer");
  const feed = document.getElementById("feedInner");

  document.getElementById("btnConsultCode").hidden = !r;
  document.getElementById("repositoryInfo").hidden = !r;
  document.querySelectorAll(".tool-rail [data-panel], #btnToggleDrawer, #btnRoomGitHub").forEach(el => el.disabled = !r);
  if (!r) {
    document.getElementById("headerTitle").textContent = "Proyectos";
    document.getElementById("reviewStatus").hidden = true;
    hdr.style.display = "none";
    document.getElementById("studioObjective").hidden = true;
    document.getElementById("studioSubbar").hidden = true;
    document.getElementById("pinnedMilestone").hidden = true;
    document.getElementById("pipelineRail").hidden = true;
    chips.hidden = true;
    comp.style.display = "none";
    drawer.hidden = true;
    feed.innerHTML = `
      <div class="empty-hero">
        <div class="brand-logo">${icon("brand")}</div>
        <h2>¿Qué quieres crear?</h2>
        <p>Cuéntale al equipo qué necesitas o parte de un proyecto existente. Cada sala conserva su propia conversación y sus entregas.</p>
        <div class="card-actions">
          <button class="btn-primary" onclick="openStudioProject()">＋ Crear proyecto</button>
          <button class="btn-secondary" onclick="openProjectModal()">Vincular proyecto local</button>
          <button class="btn-secondary" onclick="openGitHub('browse')">Explorar GitHub</button>
          <button class="btn-secondary" onclick="openConnectionsModal()">Configurar conexiones</button>
        </div>
      </div>`;
    return;
  }

  hdr.style.display = "flex";
  comp.style.display = "block";
  drawer.hidden = false;
  updateRoomHeader(r);

  // Render Messages Feed (deduplicated by event id across SSE reconnects)
  const itemsHtml = [];
  const seenEventIds = new Set();
  let lastDay = "";
  let tail = null;
  for (const e of r.events) {
    if (e.id != null) {
      if (seenEventIds.has(e.id)) continue;
      seenEventIds.add(e.id);
    }
    const day = dayLabel(e.at);
    const html = renderEventHtml(e, day === lastDay && sameMessageGroup(tail, e));
    if (!html) continue;
    if (day && lastDay !== day) itemsHtml.push(`<div class="feed-day">${esc(day)}</div>`);
    itemsHtml.push(html);
    lastDay = day;
    tail = e;
  }
  S.feedDay = lastDay;
  S.feedTail = tail;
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
  const label = ({failed:"No se pudo responder", local:"Revisado localmente", read:"Respondido", typing:"Trabajando"})[receipt] || "Enviado";
  const text = receipt === "read" && readBy?.length ? `${label} por ${readBy.join(", ")}` : label;
  return `<span class="checks ${receipt === "failed" ? 'failed' : receipt === 'read' ? 'read' : ''}" title="${esc(text)}" aria-label="${esc(text)}" role="img">${receipt === "failed" ? '!' : ['read','local','typing'].includes(receipt) ? '✓✓' : '✓'}</span>`;
}

function sameMessageGroup(previous, event) {
  if (!previous || previous.technical || event.technical || previous.diff_card || event.diff_card) return false;
  if (previous.evidence?.kind === "team_handoff" || event.evidence?.kind === "team_handoff") return false;
  const chat = e => e.author !== "Sistema" && (e.human || e.member || e.specialist || e.evidence || e.personal_dot);
  return chat(previous) && chat(event) && previous.author === event.author &&
    previous.member === event.member && previous.profile === event.profile &&
    Boolean(previous.human) === Boolean(event.human) && Boolean(previous.personal_dot) === Boolean(event.personal_dot) &&
    event.at >= previous.at && event.at - previous.at <= 180;
}

function shortMessage(text) {
  const words = (text || "").trim().split(/\s+/);
  if (words.length <= 45) return renderMarkdown(text);
  const excerpt = words.slice(0, 45).join(" ").replace(/[`*#]/g, "");
  return `<p class="message-excerpt">${esc(excerpt)}…</p><details class="message-full"><summary>Mensaje completo</summary><div class="full-text">${renderMarkdown(text)}</div></details>`;
}

function showMessageInfo(id) {
  const e = S.room?.events.find(event => event.id === id);
  if (!e) return;
  const ev = e.evidence || {};
  const fields = [["Hora", fmtTime(e.at)], ["Rol", e.profile || ev.role], ["Etapa", e.stage],
    ["Modelo", e.model && agentConnection(e.provider, e.model)], ["Ruta de modelo", e.route_reason],
    ["Revisión", ev.sha || ev.revision || ev.verified_sha || e.revision], ["Pruebas", ev.test_ref],
    ["Respuesta de", e.read_by?.join(", ")]];
  document.getElementById("viewerTitle").textContent = `Información · ${e.author}`;
  document.getElementById("viewerContent").textContent = fields.filter(([,value]) => value).map(([key,value]) => `${key}: ${value}`).join("\n") || "Sin datos adicionales.";
  openModal("modalViewer");
}

function changeAttachment(e, sha) {
  const ev = e.evidence;
  const path = ev.file;
  if (!path) return "";
  const stats = !e.diff_truncated && e.diff_preview && typeof changeStats === "function"
    ? changeStats(e.diff_preview, path) : ev;
  const counters = Number.isInteger(stats.added) && Number.isInteger(stats.removed)
    ? `<span class="file-added">+${stats.added}</span><span class="file-removed">−${stats.removed}</span>` : "";
  return `<button type="button" class="change-attachment" data-file="${esc(path)}" data-sha="${esc(sha)}"
    title="Ver cambios de ${esc(path)} en ${esc(sha.slice(0, 8))}" onclick="openChangeFile(this.dataset.file, this.dataset.sha)">
    ${icon("code")}<span class="change-file-name">${esc(path)}</span>${counters}
    <span class="attachment-arrow" aria-hidden="true">›</span>
  </button>`;
}

function renderEventHtml(e, grouped = false) {
  if ((e.internal_coordination || e.folded_into_message) && !S.showTechLogs) return "";
  const evAttr = e.id != null ? ` id="ev-${Number(e.id)}"` : "";
  const isTechnical = Boolean(e.technical || e.author === "Sistema");
  const isMaster = Boolean(e.human && !e.personal_dot);
  const isDekaz = Boolean(e.personal_dot && !isTechnical);
  const isMine = isMaster || isDekaz;
  const isAgent = Boolean(e.member || e.specialist || (e.evidence && !isTechnical && !isMine && !e.diff_card));

  if (!isMine && e.project_room_id) {
    const target = S.rooms.find(r => r.id === e.project_room_id);
    const current = e.project_room_id === S.room?.id;
    return `<div class="rich-card"${evAttr}>
      <div class="rich-card-title">${icon("folder")} ${target ? esc(projectLabel(target)) : "Proyecto independiente"}</div>
      <div class="work-note">${esc(e.text)}</div>
      ${current ? '<div class="work-note">Estás en esta sala.</div>' :
        `<div class="card-actions"><button class="btn-primary" data-id="${esc(e.project_room_id)}" onclick="switchRoom(this.dataset.id)">Abrir sala del proyecto</button></div>`}
    </div>`;
  }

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
            <div class="rich-card-title">${icon("search")} ${esc(e.author)}</div>
            ${e.path ? `<button class="icon-pill" data-path="${esc(e.path)}" onclick="openRepoFile(this.dataset.path)">Ver ${esc(e.path)}</button>` : ""}
          </div>
          <div style="font-size:13px;color:var(--ink);white-space:pre-wrap">${esc(e.text)}</div>
        </div>`;
    }
    if (e.notice) {
      if (e.service_incident) {
        const closed = ["available", "superseded"].includes(e.service_incident.state);
        return `<div class="sys-pill-row"${evAttr}><div class="sys-pill${closed ? '' : ' notice'}">${esc(e.text)}</div></div>`;
      }
      const needsReset = e.text.includes("Nuevo debate");
      const btnReset = needsReset ? ` <button class="icon-pill" onclick="resetDebateNow()">${icon("retry")} Nuevo debate</button>` : "";
      return `<div class="sys-pill-row"${evAttr}><div class="sys-pill notice">${esc(e.text)}${btnReset}</div></div>`;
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
      return `<div class="sys-pill-row"${evAttr}><div class="sys-pill">${esc(e.text.split("\n")[0])}</div></div>`;
    }
    if (S.showTechLogs) {
      return `<div class="sys-pill-row"${evAttr}><div class="sys-pill">${esc(e.author)} · ${esc(e.text.split("\n")[0])}</div></div>`;
    }
    return "";
  }

  const ev = e.evidence || null;
  if (!isMine && ev?.kind === "team_handoff") {
    return `<div class="relay-pill-row"${evAttr}><div class="relay-pill">${icon("swap")}<span>${esc(e.text)}</span><time>${fmtTime(e.at)}</time></div></div>`;
  }

  const isOrch = Boolean(!isMine && (e.orchestrator || e.author === "MASTER IA"));
  const rowCls = isDekaz ? "mine dekaz-mine" : isMine ? "mine" : `theirs${isOrch ? " orchestrator-msg" : ""}`;
  const model = e.model && e.model !== "local-orchestrator" ? agentConnection(e.provider, e.model) : "";
  const time = `<time class="bubble-time"${model ? ` title="${esc(model)}"` : ""}>${fmtTime(e.at)}</time>`;
  const quoteHtml = e.quote ? `
    <button type="button" class="quote-block quote-link" onclick="scrollToEvent(${Number(e.quote.id)})">
      <span class="quote-author">${esc(e.quote.author)}</span>
      <span class="quote-text">${esc(e.quote.text)}</span>
    </button>` : "";

  let headerHtml = "";
  if (isMine) {
    const who = isDekaz ? "Dekaz" : "MASTER";
    const badge = isDekaz ? "Dot personal" : "Propietario";
    headerHtml = `
      <div class="bubble-header">
        <span class="sender-name">${who}</span>
        <span class="sender-badge">${badge}</span>
      </div>`;
  } else {
    const roleTxt = isOrch ? "Coordinador" : (roleLabel(e.profile || e.evidence?.role) || "Agente");
    const editable = e.member && S.room?.members?.some(m => m.id === e.member);
    const author = editable ? `<button class="sender-link" data-id="${esc(e.member)}" onclick="openEditAgent(this.dataset.id)">${esc(e.author)}</button>` : esc(e.author);
    const modelLbl = model && S.showTechLogs ? `<span class="sender-model">${esc(model)}</span>` : "";
    headerHtml = `
      <div class="bubble-header">
        <span class="sender-name">${author}</span><span class="sender-badge">${esc(roleTxt)}</span>${time}${modelLbl}
      </div>`;
  }

  const evParts = (!isMine && ev) ? [
    ev.file || "",
    ev.kind !== "chat_reply" ? (ev.sha || ev.revision || ev.verified_sha || "").slice(0, 10) : "",
    ev.test_ref || "",
    ev.duration ? `duración: ${ev.duration}` : "",
    ev.decision || "",
  ].filter(Boolean) : [];
  if (!isMine && ev?.finish_reason) {
    const reason = ["length", "max_tokens"].includes(ev.finish_reason)
      ? `Límite de salida del modelo (${ev.finish_reason})`
      : `Motivo de finalización · ${ev.finish_reason}`;
    evParts.push(reason);
    if (ev.agent) evParts.push(ev.agent);
    if (ev.model) evParts.push(ev.model);
    if (ev.run_id) evParts.push(`Turno ${ev.run_id}`);
    if (ev.previous_run_id) evParts.push(`Turno anterior ${ev.previous_run_id}`);
  }
  if (!isMine && ev?.kind === "chat_rate_limited") {
    const retryAt = new Date(Number(ev.retry_after_until) * 1000);
    if (!isNaN(retryAt.getTime())) {
      evParts.push(`Reintento disponible el ${retryAt.toLocaleString("es", {
        day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit"
      })}`);
    }
    if (ev.model) evParts.push(ev.model);
  }
  const support = Array.isArray(e.specialist_sources) && e.specialist_sources.length ?
    `<details class="drawer-extra"><summary>Consultas del equipo (${e.specialist_sources.length})</summary>${e.specialist_sources.map(src =>
      `<p><strong>${esc(src.name)}</strong> · ${esc(src.summary)}</p>`).join("")}</details>` : "";
  const files = isAgent ? messageFiles(e) : "";
  const diff = e.diff_preview ? `<pre class="diff-box">${renderDiffHtml(e.diff_preview)}</pre>` + (e.diff_truncated && e.diff_event_id ?
    `<button class="icon-pill" onclick="scrollToEvent(${Number(e.diff_event_id)})">Ir al diff completo</button>` : "") : "";
  const proposal = ev?.proposal ? `<pre class="diff-box">${esc(JSON.stringify(ev.proposal, null, 2))}</pre>` : "";
  const stance = ev?.stance ? `<p>Postura del agente · ${esc(ev.stance)}</p>` : "";
  const incomplete = ev?.incomplete_metadata ? "<p>El agente devolvió datos técnicos incompletos.</p>" : "";
  const evidence = evParts.length || support || files || diff || proposal || stance || incomplete ? `<details class="message-evidence"><summary>${ev?.kind === 'fix' ? 'Ver cambios' : 'Ver evidencia'}</summary>
    ${evParts.length ? `<p>${esc(evParts.join(" · "))}</p>` : ""}${files}${support}${diff}${stance}${proposal}${incomplete}</details>` : "";

  let capsuleHtml = "";
  if (!isMine && ev) {
    if (ev.kind === "duel_offer" && ev.option_a && ev.option_b) {
      capsuleHtml = `
        <div class="duel-offer-box">
          <div class="duel-offer-grid">
            <div class="duel-offer-col"><strong>Opción A · @${esc(ev.option_a.agent)}</strong><div>${esc(ev.option_a.goal)}</div></div>
            <div class="duel-offer-col"><strong>Opción B · @${esc(ev.option_b.agent)}</strong><div>${esc(ev.option_b.goal)}</div></div>
          </div>
          <button type="button" class="capsule-btn primary" onclick="launchDuelNow()">${icon("duel")} Que cada uno construya su propuesta (Duelo A/B)</button>
        </div>`;
    } else if (ev.kind === "duel_ready") {
      capsuleHtml = `
        <div class="version-capsule">
          <span class="capsule-tag">${icon("duel")} <strong>Split Sandbox A vs B listo</strong></span>
          <button type="button" class="capsule-btn primary" onclick="openDuelSandbox()">${icon("eye")} Comparar A vs B en vivo</button>
        </div>`;
    } else {
      const verSha = (ev.verified_sha || ev.sha || "").trim();
      if (/^[a-f0-9]{40,64}$/i.test(verSha) && ["fix", "approval", "duel_pitch", "duel_winner", "release_ready"].includes(ev.kind)) {
        const activeDuel = S.room?.paperclip?.duel;
        const canPickSlot = ev.kind === "duel_pitch" && ev.slot && activeDuel && activeDuel.state === "ready" && activeDuel.duel_id === ev.duel_id;
        const approval = ev.kind === "approval" && ev.decision === "approve"
          ? `<span class="change-approved">${icon("check")} Cambio aprobado</span>` : "";
        capsuleHtml = `
          ${changeAttachment(e, verSha)}
          <div class="version-capsule">
            ${approval}
            <span class="capsule-tag">${icon("branch")} <code>${esc(verSha.slice(0, 8))}</code></span>
            <button type="button" class="capsule-btn" data-sha="${esc(verSha)}" data-file="${esc(ev.file || '')}" onclick="openVersionPreview(this.dataset.sha, this.dataset.file)">${icon("eye")} Probar en vivo</button>
            ${canPickSlot ? `<button type="button" class="capsule-btn primary" data-slot="${esc(ev.slot)}" data-duel="${esc(ev.duel_id || '')}" onclick="chooseDuelWinner(this.dataset.slot, this.dataset.duel)">${icon("trophy")} Elegir Opción ${esc(ev.slot)}</button>` : ""}
          </div>`;
      }
    }
  }

  let checkHtml = "";
  if (isMaster) {
    checkHtml = `<span data-receipt-for="${Number(e.id)}">${receiptBadgeHtml(e.receipt, e.read_by)}</span>`;
  } else if (isDekaz) {
    checkHtml = receiptBadgeHtml("sent");
  }

  const avatarNode = isMaster ? "" : agentAvatar({name:e.author, avatar:e.avatar, color:e.color, profile:e.profile}, "msg-avatar");

  return `
    <div class="msg-row ${rowCls}${grouped ? ' continued' : ''}"${evAttr}>
      ${avatarNode}
      <div class="msg-col">
        <div class="bubble">
          ${grouped ? "" : headerHtml}
          ${quoteHtml}
          ${ev?.kind === "master_answer" && ev.read_only ? '<div class="bubble-foot">Consulta de solo lectura · Sin asignación en este mensaje</div>' : ""}
          <div class="bubble-text">${isMine ? renderMarkdown(e.text) : shortMessage(e.text)}</div>
          ${capsuleHtml}
          ${evidence}
          ${isMine || grouped ? `<div class="bubble-foot">${time}${checkHtml}</div>` : ""}
          <div class="message-actions">
            <button class="reply-btn-inline" data-author="${esc(isMaster ? 'MASTER' : isDekaz ? 'Dekaz' : e.author)}" data-preview="${esc(e.text.split("\n")[0].slice(0, 60))}" onclick="setReply(${Number(e.id)}, this.dataset.author, this.dataset.preview)">↩ Responder</button>
            <button aria-label="Información del mensaje" title="Información del mensaje" onclick="showMessageInfo(${Number(e.id)})">ⓘ</button>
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

function executionLabel(r) {
  const ex = r.paperclip?.active_execution;
  if (r.live?.phase === "waiting_service") return r.live.stage || "Esperando servicio";
  if (!ex) return "";
  if (ex.state === "running") return r.live?.stage || "Preparando el turno";
  const labels = {
    ready:"Preparando el turno", retry_pending:"Preparando el reintento", awaiting_integration:"Lista para integrar",
    blocked:"Bloqueado", uncertain:"Envío incierto · pendiente de reconciliación",
    review_stop:"Bloqueado en revisión", paused:"En pausa", approved:"Aprobado para integrar",
    awaiting_master_approval:"Pendiente de aprobación de MASTER", awaiting_pr_checks:"Esperando las pruebas de la PR"
  };
  return labels[ex.state] || ex.state;
}

function updatePinnedMilestone(r) {
  const bar = document.getElementById("pinnedMilestone");
  const pc = r.paperclip || {};
  const active = pc.active_execution;
  const proposal = pc.proposal;
  const done = pc.last_delivery;
  const step = pc.next_step;
  const title = active?.title || proposal?.title || step?.title || done?.title || r.kit_status?.task?.title;
  bar.hidden = !title;
  if (!title) return;
  const state = active ? executionLabel(r) :
    proposal ? (proposal.important ? "Tu decisión" : "Propuesta") : step ? "Siguiente paso" : done ? "Integrado" : "En curso";
  const path = active?.path || proposal?.path || (!step && done?.path) || "";
  const details = [state, title, path].filter(Boolean).join(" · ");
  const eventId = active?.delivery_event || proposal?.based_on || (!step && done?.event_id);
  const visibleEvent = eventId && (r.events || []).some(e => e.id === eventId && !e.internal_coordination);
  const key = JSON.stringify([details, visibleEvent ? eventId : null]);
  if (bar.dataset.key === key) return;
  bar.dataset.key = key;
  bar.innerHTML = `<span title="${esc(details)}">${icon("pin")}<strong>Hito fijado</strong>${esc(details)}</span>` +
    (visibleEvent ? `<button class="icon-pill" onclick="scrollToEvent(${Number(eventId)})">Ir al mensaje</button>` : "");
}

function showActiveWorkSpec() {
  const pc = S.room?.paperclip || {};
  const ws = pc.active_execution?.work_spec || null;
  const prop = pc.proposal;
  const mq = pc.milestone_queue || [];
  const lines = [];
  if (ws) {
    const riskTxt = ws.risk === "high" ? "ALTO" : "NORMAL";
    lines.push(`Compilador: MASTER IA (${ws.mode === "master_architect" ? "planificación con modelo" : "AST + anclas locales"})`);
    lines.push(`Semáforo de riesgo QA: ${riskTxt}`);
    if (ws.director_summary) lines.push(`Resumen: ${ws.director_summary}`);
    if (ws.files_scope?.length) lines.push(`Alcance (${ws.files_scope.length}): ${ws.files_scope.join(", ")}`);
    if (ws.exact_changes?.length) lines.push("\nInstrucciones masticadas:\n- " + ws.exact_changes.join("\n- "));
  } else if (prop) {
    lines.push(`Propuesta acordada en ${prop.path}: ${prop.title}`);
    if (prop.criteria?.length) lines.push("\nCriterios:\n- " + prop.criteria.join("\n- "));
  } else {
    lines.push("Todavía no hay un plan activo. Cuando el equipo acuerde un cambio, aquí verás las instrucciones de MASTER IA.");
  }
  if (mq.length) {
    lines.push("\nCola MilestonePlan preparada por MASTER IA:\n" + mq.map((m, i) => `${i + 1}. [${m.path}] ${m.title}`).join("\n"));
  }
  document.getElementById("viewerTitle").textContent = "Plan de trabajo · MASTER IA";
  document.getElementById("viewerContent").textContent = lines.join("\n");
  openModal("modalViewer");
}

function updatePipelineRail(r) {
  const rail = document.getElementById("pipelineRail");
  if (!rail) return;
  if (!r || r.engine !== "paperclip") {
    rail.hidden = true;
    return;
  }
  rail.hidden = false;
  const pc = r.paperclip || {};
  const exec = pc.active_execution;
  const phase = r.live?.active ? r.live.phase : exec?.phase;
  const duelReady = pc.duel?.state === "ready";
  const planning = Boolean(pc.proposal || r.live?.active || pc.pending_review || pc.auto_chain?.active);
  const delivered = !exec && !planning && !pc.duel && Boolean(pc.last_delivery || pc.version_timeline?.length);
  // A previous delivery must never mark a new task as complete.
  const approved = Boolean(exec?.approved_sha || exec?.phase === "close" || delivered);
  const coded = Boolean(approved || exec?.delivery_files?.length || phase === "verify" || duelReady);
  const planned = Boolean(coded || exec || pc.duel || phase === "execute");
  const steps = [
    ["Plan", planned, !planned && planning, "showActiveWorkSpec()", "Ver WorkSpec y objetivo"],
    ["Código", coded, planned && !coded, "setDetailView('changes')", "Ver archivos y diferencias"],
    ["Revisión", approved, coded && !approved, "setDetailView('activity')", "Ver actividad y revisión"],
    [duelReady ? "Split A/B listo" : "Entrega", delivered, approved && !delivered,
      duelReady ? "openDuelSandbox()" : "openPreviewTab()", "Abrir vista previa e historial"]
  ];
  const key = JSON.stringify(steps);
  if (rail.dataset.key === key) return;
  rail.dataset.key = key;
  rail.innerHTML = steps.map(([name, done, current, action, title]) =>
    `<button type="button" class="rail-step${done ? " done" : current ? " active" : ""}" onclick="${action}"
      title="${title}" ${current ? 'aria-current="step"' : ""}>
      <span class="step-marker">${done ? icon("check") : ""}</span><span>${name}</span>
      ${done ? '<span class="sr-only">Completado</span>' : ""}</button>`
  ).join('<span class="rail-connector"></span>');
}

function reviewAction(r, now = Date.now() / 1000) {
  const pending = r.paperclip?.pending_review;
  const fresh = {label:"Buscar mejoras", detail:"", id:null, disabled:searchUnavailable(r)};
  if (!pending) return fresh;
  const previous = pending.revision ? ` (${pending.revision.slice(0, 10)})` : "";
  if (pending.state === "stale") {
    return {...fresh, detail:`El proyecto cambió desde la última revisión${previous}. Puedes iniciar otra sobre el commit actual.`};
  }
  if (pending.state === "incomplete") {
    return {...fresh, detail:`La revisión${previous} quedó incompleta y agotó su reintento. Buscar mejoras inicia una revisión nueva.`};
  }
  const agent = pending.agent ? ` · ${pending.agent}` : "";
  const remaining = Math.max(0, Math.ceil(Number(pending.retry_at || 0) - now));
  const messages = {
    ready:"Revisión pendiente",
    running:"Revisión en curso",
    uncertain:"Resultado sin confirmar. Comprueba el historial del proveedor.",
    rate_limited:remaining ? `El proveedor permite retomar la revisión a las ${new Date(Number(pending.retry_at) * 1000).toLocaleTimeString("es-ES")}.` : "La espera del proveedor ha terminado.",
  };
  const canResume = pending.state === "ready" || (pending.state === "rate_limited" && !remaining);
  return {label:"Retomar revisión", id:pending.id, disabled:!canResume || searchUnavailable(r),
          detail:(messages[pending.state] || "Estado de la revisión pendiente de confirmar.") + agent};
}

function renderReviewControls(r) {
  const target = r.review_target || {};
  const pending = r.paperclip?.pending_review;
  const revision = pending && !["stale", "incomplete"].includes(pending.state) ? pending.revision || target.revision : target.revision;
  const commit = value => value ? `<code title="${esc(value)}">${esc(value.slice(0, 10))}</code>` : "commit sin confirmar";
  const source = document.getElementById("reviewTarget");
  source.innerHTML = target.path ? `El equipo revisa <bdi>${esc(target.path)}</bdi> · ${esc(target.branch || "sin rama")} · ${commit(revision)}` : "";
  const application = document.getElementById("reviewApplication");
  const otherCheckout = target.matches_application === false && !!target.application_path;
  const otherRevision = !!(target.application_revision && revision && revision !== target.application_revision);
  application.hidden = !(target.application_path && (otherCheckout || otherRevision));
  application.innerHTML = application.hidden ? "" : `Dot Chat abierto desde <bdi>${esc(target.application_path)}</bdi> · ${commit(target.application_revision)}`;
  document.getElementById("btnOpenApplicationRoom").hidden = !otherCheckout;
  const action = reviewAction(r);
  document.getElementById("quickSearchLabel").textContent = action.label;
  const status = document.getElementById("reviewStatus");
  if (status.textContent !== action.detail) status.textContent = action.detail;
  status.hidden = !action.detail;
  const search = document.getElementById("btnConsultCode");
  search.disabled = S.consultBusy || S.workBusy || action.disabled;
  search.title = action.detail || (action.disabled ? "Disponible al terminar el turno o la tarea" : "Comparar oportunidades de mejora");
  document.getElementById("consultLabel").textContent = S.consultBusy && !pending ? "Consultando…" : action.label;
}

async function openApplicationRoom() {
  const previous = S.room;
  const target = previous?.review_target;
  if (!target?.application_path || target.matches_application !== false) return;
  const button = document.getElementById("btnOpenApplicationRoom");
  if (button.disabled) return;
  button.disabled = true;
  try {
    const data = await api("/api/projects/link", {path:target.application_path, project_name:"Dot Chat"});
    if (S.room?.id !== previous.id) return;
    if (data.active_room?.review_target?.matches_application !== true) {
      throw new Error("La sala devuelta corresponde a otra carpeta. Comprueba la carpeta de la aplicación.");
    }
    await switchRoom(data.active_room.id);
  } catch (e) { toast(e.message, true); }
  finally { button.disabled = false; }
}

function verifiedArtifact(project) {
  return project?.status === "verified" && project.tests?.ok === true && Boolean(project.sha);
}

function firstMilestone(r) {
  const plan = r?.studio_launch;
  if (!plan || !r.studio_project || r.engine !== "paperclip" || verifiedArtifact(r.studio_project) ||
      (r.blocked && plan.state !== "paused") || r.paperclip?.active_execution ||
      r.studio_state?.task_title || r.studio_state?.active) return null;
  const status = {needs_consent:"Autorización pendiente · NVIDIA Build", needs_setup:"Falta configurar la sala",
    queued:"En cola", planning:"Preparando el plan", submitted:"Encargo enviado al equipo",
    paused:"En pausa", cancelled:"Cancelado", blocked:"Se necesita tu intervención", idle:"Pendiente"}[plan.state];
  if (!status || (!plan.action && plan.state === "idle")) return null;
  const label = {authorize:"Revisar permiso", configure:"Configurar motores", preferences:"Revisar delegación",
    start:"Iniciar primer hito", retry:"Reintentar"}[plan.action];
  return {status, label, action:plan.action, busy:S.studioRequests.get(r.id)?.busy === true};
}

async function runStudioLaunch(button) {
  const room = S.room, step = firstMilestone(room);
  if (!step?.label || step.busy || S.workBusy || button.disabled || button.dataset.room !== room.id || button.dataset.action !== step.action) return;
  if (step.action === "preferences") {
    await openConnectionsModal();
    if (S.room?.id === room.id) document.getElementById("prefDelegated").focus();
    return;
  }
  if (["authorize", "configure"].includes(step.action)) return openCodeSettings(true);
  const selection = roomSelection;
  let pending = S.studioRequests.get(room.id);
  if (pending?.action !== step.action || pending?.sha !== room.studio_project.sha || pending?.state !== room.studio_launch.state) {
    pending = {action:step.action, state:room.studio_launch.state, sha:room.studio_project.sha, request:{
      room_id:room.id, request_id:crypto.randomUUID()
    }};
    S.studioRequests.set(room.id, pending);
  }
  // A retry after a lost response must reuse the ID without consuming the user's draft or reply.
  pending.busy = true;
  renderStudioObjective(room);
  try {
    const res = await api("/api/studio/start", pending.request);
    if (S.room?.id === room.id && selection === roomSelection) {
      if (res.room?.id === room.id) applyChatResult(res);
      else await loadBootstrap(room.id, true);
    }
    S.studioRequests.delete(room.id);
  } catch (e) {
    if (S.room?.id === room.id) toast(e.message, true);
  } finally {
    pending.busy = false;
    if (S.room?.id === room.id) renderStudioObjective(S.room);
  }
}

function showStudioTools() {
  setDetailView("activity");
  document.getElementById("studioDiagnostics").scrollIntoView({block:"nearest"});
  document.getElementById("btnStudioHealth").focus();
}

function studioProgress(r) {
  const project = r.studio_project;
  const turn = r.studio_state || {};
  const stage = {define:"Definición", execute:"Implementación", verify:"Revisión", close:"Integración",
    advice:"Consulta", chat:"Conversación"}[turn.phase] || turn.phase;
  const verified = verifiedArtifact(project);
  const nextPhase = {define:"Acordar criterios de aceptación.", execute:"Verificar la entrega en la rama de trabajo.",
    verify:"Registrar la decisión de revisión.", close:"Comprobar la integración."}[turn.phase];
  const next = turn.task_title || r.blocked || turn.active
    ? turn.next_step || (turn.active && nextPhase) : project?.next_step || turn.next_step;
  const title = turn.task_title || turn.objective || project?.objective || project?.title;
  const first = firstMilestone(r);
  if (first) return {title, next:r.studio_launch.detail, running:false, verified,
    status:"Primer hito · " + first.status, first};
  const preparing = r.live?.active && r.live?.confirmed === false;
  const running = Boolean(turn.active && !r.blocked && !preparing);
  const label = {paused:"En pausa", blocked:"Bloqueado", review_stop:"Revisión detenida",
    incomplete:"Revisión incompleta", waiting_service:"Esperando servicio", rate_limited:"Esperando disponibilidad",
    awaiting_master_approval:"Pendiente de aprobación", retry_pending:"Reintento pendiente",
    awaiting_integration:"Lista para integrar", done:"Cierre completado"}[turn.state];
  const status = r.blocked ? "En pausa" : label || (preparing ? r.live.stage || "Preparando el turno" : running ? (stage || "En curso") :
    executionLabel(r) || (turn.task_title ? (stage || "Tarea pendiente") :
      verified ? "Pruebas superadas" : project?.status === "scaffold" ? "Base del proyecto" : "Pendiente de verificar"));
  const evidence = [status, turn.actor, turn.engine, (turn.sha || project?.sha || "").slice(0, 8)].filter(Boolean);
  return {title, next, running, verified, status: evidence.join(" · ")};
}

function renderStudioObjective(r) {
  const card = document.getElementById("studioObjective");
  const project = r.studio_project;
  const state = r.studio_state;
  if (!verifiedArtifact(project) || S.studioApps.get(r.id)?.sha !== project.sha) S.studioApps.delete(r.id);
  card.hidden = !project && !(state?.task_title || (state?.active && state.objective));
  if (card.hidden) return;
  const {title, next, running, verified, status, first} = studioProgress(r);
  const launch = verified && ({app:"Abrir aplicación", preview:"Vista previa", command:"Ver comando"})[project.open_mode];
  const app = S.studioApps.get(r.id);
  const canCancel = r.engine === "paperclip" && Boolean(r.paperclip?.active_execution ||
    r.paperclip?.pending_review || r.paperclip?.auto_chain?.finishing || state?.state === "incomplete" ||
    r.studio_launch?.requested || r.studio_launch?.state === "blocked");
  const key = JSON.stringify([r.id, title, next, running, status, verified, project?.sha, launch, !!app, canCancel, S.workBusy, first]);
  if (card.dataset.key === key) return;
  card.dataset.key = key;
  card.dataset.first = first ? "true" : "false";
  const symbol = running ? "bolt" : verified && !state?.task_title && !r.blocked ? "check" : "spec";
  card.innerHTML = `<button type="button" class="objective-main" onclick="showStudioDetails()" title="Ver el objetivo, los criterios y las pruebas">
      <span class="objective-status" role="status">${icon(symbol)}${esc(status)}</span>
      <span><strong>${esc(title)}</strong></span>
      ${next ? `<span class="objective-next">${first ? "" : "Siguiente · "}${esc(next)}</span>` : ""}
    </button>
    <div class="objective-actions">
      ${first?.label ? `<button type="button" class="btn-primary" data-room="${esc(r.id)}" data-action="${esc(first.action)}"
        onclick="runStudioLaunch(this)" ${first.busy || S.workBusy ? 'disabled' : ''}>${first.busy ? "Enviando…" : esc(first.label)}</button>` : ""}
      ${first ? '<button type="button" class="icon-pill" onclick="showStudioTools()" aria-controls="studioDiagnostics">Herramientas</button>' : ""}
      ${launch && app?.sha === project?.sha ? `<a id="studioAppLink" href="${esc(app.url)}" target="_blank" rel="noopener noreferrer">Abrir aplicación</a>` :
        launch ? `<button class="btn-primary" onclick="openStudioArtifact(this)">${esc(launch)}</button>` : ""}
      ${app ? `<button class="icon-pill" onclick="closeStudioApp(this)">Cerrar aplicación</button>` : ""}
      ${canCancel ? `<button class="icon-pill" onclick="workAction('cancelStudio')" ${S.workBusy ? 'disabled' : ''}>Cancelar tarea</button>` : ""}
    </div>`;
}

function showStudioDetails() {
  const r = S.room;
  if (!r) return;
  const p = r.studio_project || {}, turn = r.studio_state || {};
  const {status, title, next} = studioProgress(r);
  const lines = [p.objective || turn.objective || title, status];
  if (turn.task_title) lines.push("Tarea · " + turn.task_title);
  if (next) lines.push("Siguiente paso · " + next);
  const owners = r.paperclip?.task_responsibilities || {};
  const phases = {define:"Definición", execute:"Implementación", verify:"Revisión", close:"Integración"};
  const assignments = Object.keys(phases).filter(phase => owners[phase]).map(phase => phases[phase] + " · " + owners[phase]);
  if (assignments.length) lines.push("\nResponsables de esta tarea", ...assignments);
  if (p.criteria?.length) lines.push("\nCriterios de aceptación", ...p.criteria.map(x => "• " + x));
  if (p.sha) lines.push("\nVersión del proyecto", p.sha);
  if (p.tests?.summary) lines.push(p.code_updated ? "Comprobaciones registradas" : "Pruebas de esa versión", p.tests.summary);
  if (p.path) lines.push("\nCarpeta local", p.path);
  if (p.artifact) lines.push("Archivo principal", p.artifact);
  if (verifiedArtifact(p) && p.open_mode === "command" && p.run_command) lines.push("\nComando de ejecución", p.run_command);
  if (p.status === "pending" && p.code_updated && p.run_command) {
    lines.push("\nEl código ha cambiado. Revisa los cambios antes de ejecutar este comando manualmente.", p.run_command);
  }
  document.getElementById("viewerTitle").textContent = p.title || "Objetivo y progreso";
  document.getElementById("viewerContent").textContent = lines.join("\n");
  openModal("modalViewer");
}

async function openStudioArtifact(button) {
  const room = S.room, p = room?.studio_project;
  if (button.disabled || !verifiedArtifact(p)) return;
  if (p.open_mode === "preview") return openVersionPreview(p.sha, p.artifact);
  if (p.open_mode === "command") return showStudioDetails();
  if (p.open_mode !== "app") return;
  button.disabled = true;
  button.textContent = "Abriendo…";
  try {
    const data = await api("/api/studio/open", {room_id:room.id});
    const url = new URL(data.url);
    if (url.protocol !== "http:" || !["127.0.0.1","localhost","[::1]"].includes(url.hostname) || url.username || url.password)
      throw new Error("La aplicación no devolvió una dirección local válida.");
    S.studioApps.set(room.id, {url:url.href, sha:p.sha});
    if (S.room?.id !== room.id || S.room.studio_project?.sha !== p.sha || !verifiedArtifact(S.room.studio_project)) return;
    renderStudioObjective(S.room);
    document.getElementById("studioAppLink").click();
  } catch (e) {
    if (S.room?.id === room.id) toast(e.message + " Revisa el proyecto y vuelve a intentarlo.", true);
  } finally {
    button.disabled = false;
    button.textContent = "Abrir aplicación";
  }
}

async function closeStudioApp(button) {
  const id = S.room?.id;
  if (!S.studioApps.has(id) || button.disabled) return;
  button.disabled = true;
  try {
    await api("/api/studio/close", {room_id:id});
    S.studioApps.delete(id);
    if (S.room?.id === id) {
      renderStudioObjective(S.room);
      toast("Aplicación local cerrada. Los datos se conservan.");
    }
  } catch (e) {
    if (S.room?.id === id) toast(e.message, true);
  } finally { button.disabled = false; }
}

function studioCanResume(r) {
  if (r.engine !== "paperclip" || r.paperclip?.active_execution?.state === "review_stop") return false;
  const state = r.studio_state?.state || r.paperclip?.active_execution?.state;
  return Boolean(r.blocked || r.studio_launch?.state === "paused" || ["paused", "blocked", "retry_pending", "incomplete"].includes(state) ||
    (r.paperclip?.auto_chain?.paused && (r.paperclip?.active_execution || r.paperclip?.pending_review || r.paperclip?.auto_chain?.finishing)));
}

function updateRoomHeader(r) {
  updatePinnedMilestone(r);
  updatePipelineRail(r);
  renderStudioObjective(r);
  const subbar = document.getElementById("studioSubbar");
  if (subbar) {
    if (r.studio_project) document.getElementById("pinnedMilestone").hidden = true;
    subbar.hidden = document.getElementById("pipelineRail")?.hidden && document.getElementById("pinnedMilestone")?.hidden;
  }
  const title = document.getElementById("headerTitle");
  title.title = title.textContent = projectLabel(r);
  document.getElementById("headerRepo").innerHTML = repoIdentity(r);
  const branch = document.getElementById("branchName");
  branch.title = branch.textContent = r.review_target?.branch || r.kit_status?.target || "Local";
  const roster = roomCompanions(r).filter(m => !m.approval_required);
  const faces = r.engine === "paperclip" ? [{name:"MASTER IA"}, ...roster] : roster;
  const avatars = document.getElementById("teamAvatars");
  const faceKey = JSON.stringify(faces.slice(0,4).map(m => [m.name, m.avatar, m.color]));
  if (avatars.dataset.key !== faceKey) {
    avatars.dataset.key = faceKey;
    avatars.innerHTML = faces.slice(0,4).map(m => agentAvatar(m, "top-bot")).join("");
    avatars.hidden = !faces.length;
  }
  document.getElementById("btnPersonalDot").textContent = r.personal_dot_enabled ? "Mi Dot · Canal activo" : "Mi Dot de ChatGPT";
  const dot = document.getElementById("headerDot");
  const sub = document.getElementById("headerSubtitle");
  const a = r.automation || {};
  if (r.blocked) {
    dot.className = "status-dot paused";
    sub.textContent = a.detail || "Grupo en pausa";
  } else if (r.live?.phase === "waiting_service") {
    dot.className = "status-dot paused";
    sub.textContent = r.live.stage || "Esperando servicio";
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
      r.paperclip?.active_execution ? `${executionLabel(r)} · ${r.paperclip.active_execution.title}` :
      r.kit_status?.task ? `Tarea · ${r.kit_status.task.title}` : "Sin actividad";
  }
  const count = roster.length;
  const advisors = r.engine === "paperclip" ? (r.paperclip?.specialist_profiles || []).filter(p => !p.planned && p.status === "running").length : 0;
  const state = sub.textContent;
  sub.textContent = `${count} agente${count === 1 ? '' : 's'}${advisors ? ` + ${advisors} de apoyo` : ''}${state === "Sin actividad" ? "" : " · " + state}`;
  const serviceStates = {available:"disponible", starting:"iniciando", reconnecting:"reconectando", failed:"fallo"};
  const services = Object.entries(r.service_status || {}).map(([name, info]) =>
    `${name}: ${serviceStates[info.state] || info.state}`);
  sub.title = [sub.textContent, ...services].join("\n");

  renderReviewControls(r);
  const decision = r.paperclip?.active_execution?.awaiting_master_approval || (!r.paperclip?.active_execution && r.paperclip?.proposal?.important) || a.can_integrate;
  document.getElementById("btnToggleDrawer").className = `hdr-btn${decision ? ' needs-decision' : ''}`;
  document.getElementById("detailsButtonLabel").textContent = decision ? "Tu decisión" : "Detalles";
  const btnDuel = document.getElementById("btnDuelTop");
  if (btnDuel) {
    const duelReady = r.paperclip?.duel?.state === "ready";
    const duelRunning = r.paperclip?.duel?.state === "running";
    btnDuel.style.display = r.engine === "paperclip" ? "inline-flex" : "none";
    btnDuel.disabled = S.workBusy || duelRunning || Boolean(r.paperclip?.active_execution);
    btnDuel.innerHTML = `${icon("duel")}<span>${duelRunning ? "Duelo…" : duelReady ? "Ver A vs B" : "Duelo A/B"}</span>`;
    btnDuel.onclick = () => duelReady ? openDuelSandbox() : launchDuelFromInput();
  }
  const btnStop = document.getElementById("btnStopResume");
  const pcChain = r.paperclip?.auto_chain;
  const canResume = studioCanResume(r);
  const showPause = r.engine === "paperclip"
    ? canResume || r.studio_launch?.requested || pcChain?.active || r.live?.active || ["running", "ready"].includes(r.paperclip?.active_execution?.state)
    : (r.blocked && (a.can_resume !== false || a.confirm_stop)) ||
      (!r.blocked && !a.can_integrate && (r.live?.active || a.active || r.job_card?.state === "error"));
  btnStop.style.display = showPause ? "inline-flex" : "none";
  btnStop.textContent = (r.blocked || canResume) ? "Reanudar" : "Pausar";
  const btnFinish = document.getElementById("btnFinishRelease");
  if (btnFinish) {
    const showFinish = r.engine === "paperclip" && !firstMilestone(r) && Boolean(r.paperclip?.active_execution || pcChain?.active || pcChain?.paused || pcChain?.finishing || r.live?.active || (r.files && r.files.length > 0));
    btnFinish.style.display = showFinish ? "inline-flex" : "none";
    btnFinish.disabled = S.workBusy || Boolean(pcChain?.finishing);
    btnFinish.innerHTML = `${icon(pcChain?.finishing ? "clock" : "check")}<span>${pcChain?.finishing ? "Finalizando…" : "Finalizar versión"}</span>`;
  }
  const retry = document.getElementById("btnRetryTop");
  retry.style.display = r.retry && !r.job_card && !a.active && !r.blocked && !a.can_retry && !r.pending ? "inline-flex" : "none";
  if (r.retry) retry.onclick = () => doRetry(r.retry.message_id);

  const chips = document.getElementById("agentChipsBar");
  const buttons = `<button class="agent-chip" onclick="insertMention('equipo')" title="Mencionar a todo el equipo">${icon("team")} @equipo</button>` +
    roomCompanions(r).filter(m => !m.approval_required).map(m => {
      const facts = agentFacts(r, m);
      const hint = `Mencionar a ${m.name} · ${m.role_name || roleLabel(m.profile)} · ${facts.state} · ${facts.model}`;
      const edit = m.id ? 'oncontextmenu="event.preventDefault();openEditAgent(this.dataset.id)"' : '';
      return `<button class="agent-chip" data-name="${esc(m.name)}" data-id="${esc(m.id || '')}" onclick="insertMention(this.dataset.name)" ${edit} title="${esc(hint)}">${agentAvatar(m, 'chip-av')}${esc(m.name)}</button>`;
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
                   "job_card", "retry", "live", "service_status", "review_target", "studio_project", "studio_state", "studio_launch"]) {
    if (k in delta) S.room[k] = delta[k];
  }
  if (delta.budget) S.budget = delta.budget;
  if (delta.room_summary) {
    const idx = S.rooms.findIndex(x => x.id === delta.room_id);
    if (idx >= 0) S.rooms[idx] = delta.room_summary;
  }

  for (const updated of delta.updated_events || []) {
    const index = S.room.events.findIndex(e => e.id === updated.id);
    if (index < 0 || S.room.events[index].text === updated.text) continue;
    S.room.events[index] = updated;
    const node = document.getElementById(`ev-${updated.id}`);
    if (node) node.outerHTML = renderEventHtml(updated);
  }

  // Append new events without redrawing the conversation.
  const existingIds = new Set((S.room.events || []).map(x => x.id));
  for (const e of (delta.events || [])) {
    if (!existingIds.has(e.id)) {
      S.room.events.push(e);
      existingIds.add(e.id);
      if (e.id == null || !document.getElementById(`ev-${e.id}`)) {
        const day = dayLabel(e.at);
        const html = renderEventHtml(e, day === S.feedDay && sameMessageGroup(S.feedTail, e));
        if (html) {
          document.getElementById("emptyConversation")?.remove();
          const separator = day && day !== S.feedDay ? `<div class="feed-day">${esc(day)}</div>` : "";
          slot.insertAdjacentHTML("beforebegin", separator + html);
          S.feedDay = day;
          S.feedTail = e;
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
  const fc = document.getElementById("feedContainer");
  const atBottom = fc && fc.scrollHeight - fc.scrollTop - fc.clientHeight < 170;
  if (!live || !live.active) {
    slot.innerHTML = "";
    return;
  }
  const partial = (live.partial || "").trim();
  const bodyHtml = partial
    ? `<div class="bubble-text">${renderMarkdown(partial)}<span class="stream-caret">▍</span></div>`
    : `<div class="typing-dots"><span></span><span></span><span></span></div>`;
  const member = S.room?.members?.find(m => isLiveMember(live, m));
  const role = roleLabel(member?.profile || live.profile) || live.role || "Agente";
  slot.innerHTML = `
    <div class="msg-row theirs">
      ${agentAvatar({...member, ...live, name:live.name || live.agent || member?.name}, "msg-avatar")}
      <div class="msg-col">
        <div class="bubble">
          <div class="bubble-header">
            <span class="sender-name">${esc(live.name || live.agent || "Agente")}</span><span class="sender-badge">${esc(role)}</span>
            <span class="agent-state working">${esc(live.stage || "respondiendo...")}</span><span class="sender-model">${esc(liveModel(live))}</span>
          </div>
          ${bodyHtml}
        </div>
      </div>
    </div>`;
  if (atBottom) fc.scrollTop = fc.scrollHeight;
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
    if (inline && !isErr && !ex.awaiting_master_approval) return "";
    const isDone = ex.can_integrate;
    const cls = isDone ? "approved" : isErr ? "error" : "neutral";
    const btns = [];
    if (["paused", "blocked", "retry_pending"].includes(ex.state)) {
      btns.push(`<button class="btn-primary" onclick="workAction('resume')">Reanudar</button>`);
    }
    if (ex.awaiting_master_approval) {
      btns.push(`<button class="btn-primary" onclick="paperclipAction('approve-large', {sha:'${esc(ex.approved_sha || ex.head_sha)}'})">Aprobar cambio grande (MASTER)</button>`);
    }
    if (ex.can_integrate && !ex.awaiting_master_approval) {
      btns.push(`<button class="btn-primary" onclick="paperclipAction('integrate', {sha:'${esc(ex.approved_sha)}'})">Integrar cambio</button>`);
    }
    btns.push(`<button class="btn-secondary" onclick="paperclipAction('reconcile')">Reconciliar</button>`);
    btns.push(`<button class="btn-secondary" onclick="workAction('cancelStudio')">Cancelar</button>`);
    const largeInfo = (ex.large_change_reasons || []).length ? ` · ${ex.large_change_reasons.join(" ")}` : "";
    const det = executionLabel(r) + largeInfo + (ex.last_error ? ` · ${ex.last_error}` : "");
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
    const review = reviewAction(r);
    return `<section class="work-status work-idle"><span class="metric-icon">${icon('code')}</span>
      <div><strong>${esc(title)}</strong><p>${esc(detail)}</p></div></section>` +
      (live ? "" : `<div class="work-shortcuts">${button('inspect', review.label, false, S.consultBusy || review.disabled)}${button('manual', 'Definir manualmente')}</div>`);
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
  const known = {openai:"OpenAI", free:"Gratis", openrouter:"OpenRouter", nvidia:"NVIDIA Nemotron", gemini:"Gemini", groq:"Groq", ollama:"Ollama", deepseek:"DeepSeek", hermes:"Hermes", paperclip:"Paperclip"};
  const name = known[provider] || S.connections.find(c => c.id === provider)?.label?.split(" (")[0] || provider;
  return [name, /^(auto|smart)$/i.test(model) ? "Auto" : model].filter(Boolean).join(" · ");
}

function isLiveMember(live, p) {
  return !!live?.active && (live.mid && p.id ? live.mid === p.id : live.name === p.name);
}

function liveModel(live) {
  const known = live.model && !/^(auto|smart)$/i.test(live.model);
  const label = known && live.model_confirmed === false ? `solicitado: ${live.model}` : live.model;
  return agentConnection(live.provider, known ? label : "Modelo por confirmar");
}

function agentFacts(r, p) {
  const inTurn = isLiveMember(r.live, p);
  const active = inTurn || (!r.live && !!p.active);
  const queued = (r.live?.queued || []).includes(p.name);
  const assigned = !!p.assigned || (r.engine === "paperclip" && (r.paperclip?.task_participants || []).some(m => m.name === p.name));
  const failed = p.supportStatus === "error";
  const state = p.approval_required ? "Alta pendiente" : active ? (r.live?.stage || "En turno") : queued ? "En cola" : failed ? "Falló la consulta" :
    assigned ? "En tarea · sin turno" : p.vacant ? "Sin agente vinculado" : p.planned ? "En reserva" : p.onDemand ? "Bajo demanda" : "Sin actividad";
  const model = inTurn ? liveModel(r.live) : agentConnection(p.provider, p.model || "Sin configurar");
  return {active, assigned, state, model, tone:active ? "working" : failed ? "error" : (queued || assigned) ? "waiting" : ""};
}

function drawTeam(r) {
  const memBox = document.getElementById("drawerMembers");
  const roster = r.members || [], profiles = r.team || [];
  const paperclip = r.engine === "paperclip";
  const people = roomCompanions(r).map(m => {
    const profile = profiles.find(p => p.name === m.name && p.profile === m.profile);
    return {...profile, ...m};
  });
  if (!paperclip) {
    for (const p of profiles) {
      if (!people.some(m => m.name === p.name && m.profile === p.profile)) people.push({...p, vacant:!p.provider});
    }
  }
  const groups = {project:people, task:people.filter(p => agentFacts(r,p).assigned), now:people.filter(p => agentFacts(r,p).active)};
  if (r.live?.active && !groups.now.some(p => p.name === r.live.name)) {
    const specialist = r.automation?.needs?.find(n => n.name === r.live.name);
    const liveSupport = {...r.live, active:true, profile:specialist?.skill || r.live.profile || r.live.role || "Agente",
                         reason:specialist?.reason, deliverable:specialist?.deliverable};
    groups.now.push(liveSupport);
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
  const consultations = needs.length ? "<strong>Consultas especializadas</strong>" +
    needs.map(n => `<details class="team-profile"><summary>${esc(n.name || n.skill)} · ${esc(states[n.status] || n.status)}</summary>
      ${line("Especialidad", n.skill)}${line("Motivo", n.reason)}${line("Entrega", n.deliverable)}</details>`).join("") : "";
  const support = paperclip ? (r.paperclip?.specialist_profiles || []).filter(p =>
    !people.some(m => m.name === p.name) && !(p.planned && p.profile_id === "review")) : [];
  const cleanSupportLabel = p => {
    if (p.planned) return p.role || p.name || "";
    const cleanName = String(p.name || "").replace(/^Especialista\s*·\s*/i, "").trim();
    const role = String(p.role || "").trim();
    if (!cleanName || cleanName.toLocaleLowerCase() === role.toLocaleLowerCase()) return role || cleanName;
    return role ? `${cleanName} · ${role}` : cleanName;
  };
  document.getElementById("drawerNeeds").innerHTML = consultations + (support.length ?
    `<strong>Apoyo bajo demanda</strong>` + support.map(p =>
      `<details class="team-profile"><summary>${esc(cleanSupportLabel(p))}${p.status ? ` · ${esc(states[p.status] || p.status)}` : ''}</summary>
      ${line("Responsabilidad", p.responsibility)}${line("Entrega", p.deliverable)}${line("Estado", p.detail)}
      <button class="icon-pill" data-profile="${esc(p.profile_id)}" onclick="insertMention(this.dataset.profile)">Consultar</button></details>`).join("") : "");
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

function setDetailView(view, open = true) {
  const drawer = document.getElementById("infoDrawer");
  if (open) {
    drawer.classList.remove("collapsed");
    document.getElementById("btnToggleDrawer").ariaExpanded = "true";
  }
  const changed = S.detailView !== view;
  S.detailView = view;
  for (const [key, suffix] of [["changes","Changes"],["team","Team"],["activity","Activity"],["preview","Preview"]]) {
    document.getElementById(`show${suffix}`).ariaPressed = String(key === view);
    document.getElementById(`details${suffix}`).hidden = key !== view;
  }
  const hasUrgentDecision = Boolean(
    S.room?.paperclip?.active_execution?.awaiting_master_approval ||
    S.room?.paperclip?.proposal?.important ||
    S.room?.automation?.can_integrate
  );
  const hideBottomCards = view === "changes" || (view === "preview" && !hasUrgentDecision);
  if (view === "changes" && typeof renderChanges === "function" && !drawer.classList.contains("collapsed")) renderChanges(S.room);
  if (changed) drawer.scrollTop = 0;
  document.getElementById("drawerWorkSection").hidden = hideBottomCards;
  document.getElementById("drawerUsageSection").hidden = hideBottomCards;
  if (view !== "preview") {
    document.getElementById("infoDrawer").classList.remove("preview-wide");
    const expand = document.getElementById("btnExpandPreview");
    expand.ariaPressed = "false";
    expand.textContent = "Ampliar";
    if (S.preview) { S.preview = null; clearPreviewContent(); }
  }
  if (view === "preview" && (changed || S.preview?.room !== S.room?.id)) refreshPreview();
}

function renderPreviewFiles() {
  const p = S.preview;
  const query = document.getElementById("previewSearch").value.trim().toLocaleLowerCase();
  const results = (p?.files || []).filter(f => f.path.toLocaleLowerCase().includes(query));
  document.getElementById("previewFiles").innerHTML = results.map(f =>
    `<button type="button" data-preview-path="${esc(f.path)}" aria-current="${f.path === p.path}">${icon('file')} ${esc(f.path)}</button>`).join("") ||
    `<p class="work-note">${query ? 'No hay coincidencias.' : 'No hay archivos disponibles para mostrar.'}</p>`;
}

function clearPreviewContent() {
  const frame = document.getElementById("previewFrame"), source = document.getElementById("previewSource");
  if (frame.hasAttribute("srcdoc")) frame.removeAttribute("srcdoc");
  frame.hidden = source.hidden = true;
  source.textContent = "";
}

function openPreviewTab() {
  document.getElementById("infoDrawer").classList.remove("collapsed");
  document.getElementById("btnToggleDrawer").ariaExpanded = "true";
  setDetailView("preview");
  refreshPreview();
}

function openVersionPreview(sha, preferredPath = "") {
  if (!sha || !S.room) return;
  document.getElementById("infoDrawer").classList.remove("collapsed");
  document.getElementById("btnToggleDrawer").ariaExpanded = "true";
  setDetailView("preview");
  refreshPreview({force: true, path: preferredPath || null, pinSha: sha});
}

function openDuelSandbox() {
  document.getElementById("infoDrawer").classList.remove("collapsed");
  document.getElementById("infoDrawer").classList.add("preview-wide");
  document.getElementById("btnToggleDrawer").ariaExpanded = "true";
  const expand = document.getElementById("btnExpandPreview");
  expand.ariaPressed = "true";
  expand.textContent = "Reducir";
  setDetailView("preview");
  renderDuelSandbox(S.room);
}

async function launchDuelNow(customPrompt = "") {
  if (!S.room || S.workBusy) return;
  S.workBusy = true;
  updateRoomHeader(S.room);
  try {
    const res = await api("/api/paperclip/duel/start", {
      room_id: S.room.id,
      prompt: customPrompt || "",
    });
    if (res.room) S.room = res.room;
    renderRoom(true);
    toast("⚔️ Duelo A/B lanzado: dos agentes están construyendo sus propuestas");
  } catch (e) {
    toast(e.message, true);
  } finally {
    S.workBusy = false;
    if (S.room) updateRoomHeader(S.room);
  }
}

function launchDuelFromInput() {
  const inp = document.getElementById("msgInput");
  const txt = (inp?.value || "").trim();
  if (txt && inp) {
    inp.value = "";
    autoGrow(inp);
  }
  launchDuelNow(txt);
}

async function chooseDuelWinner(slot, duelId = "") {
  if (!S.room || S.workBusy) return;
  S.workBusy = true;
  try {
    const res = await api("/api/paperclip/duel/choose", {
      room_id: S.room.id,
      slot,
      duel_id: duelId,
    });
    if (res.room) S.room = res.room;
    if (S.preview) S.preview.pinSha = "";
    renderRoom(true);
    refreshPreview({force: true, pinSha: ""});
    toast(`🏆 Opción ${slot} integrada en la rama principal`);
  } catch (e) {
    toast(e.message, true);
  } finally {
    S.workBusy = false;
  }
}

async function discardActiveDuel(duelId = "") {
  if (!S.room || S.workBusy) return;
  S.workBusy = true;
  try {
    const res = await api("/api/paperclip/duel/discard", {
      room_id: S.room.id,
      duel_id: duelId,
    });
    if (res.room) S.room = res.room;
    renderRoom(false);
    toast("Duelo A/B archivado");
  } catch (e) {
    toast(e.message, true);
  } finally {
    S.workBusy = false;
  }
}

async function renderDuelSandbox(r) {
  const box = document.getElementById("duelSandboxBox");
  if (!box) return;
  const duel = r?.paperclip?.duel;
  if (!duel || !["running", "ready"].includes(duel.state)) {
    box.hidden = true;
    box.innerHTML = "";
    box.dataset.key = "";
    return;
  }
  box.hidden = false;
  const sig = JSON.stringify([duel.duel_id, duel.state, (duel.contenders || []).map(c => [c.slot, c.sha, c.error])]);
  if (box.dataset.key === sig) return;
  box.dataset.key = sig;

  const colsHtml = (duel.contenders || []).map(c => {
    const ready = Boolean(c.sha && c.smoke_ok);
    const cost = Number(c.cost_usd || 0) > 0 ? `$${Number(c.cost_usd).toFixed(4)}` : "$0";
    return `
      <div class="duel-col">
        <div class="duel-col-head">
          <span>${esc(c.label || ("Opción " + c.slot))}</span>
          <code>${esc((c.sha || "").slice(0, 8) || (duel.state === "running" ? "..." : "fallo"))}</code>
        </div>
        <div class="work-note">${esc(c.pitch || c.approach || "")}</div>
        <div class="duel-metrics">
          <span>@${esc(c.agent || "")}</span>
          ${ready ? `<span>+${Number(c.added || 0)}/-${Number(c.removed || 0)}</span><span>Smoke OK</span>` : ""}
          <span>${cost}</span>
        </div>
        <div id="duelSlotBody-${esc(c.slot)}">
          ${c.error ? `<p class="work-note">${esc(c.error)}</p>` : `<p class="work-note">Preparando vista previa…</p>`}
        </div>
        ${ready && duel.state === "ready" ? `
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:auto">
            <button type="button" class="capsule-btn primary" data-slot="${esc(c.slot)}" data-duel="${esc(duel.duel_id)}" onclick="chooseDuelWinner(this.dataset.slot, this.dataset.duel)">${icon("trophy")} Elegir Opción ${esc(c.slot)}</button>
            <button type="button" class="capsule-btn" data-sha="${esc(c.sha)}" data-file="${esc(c.path || '')}" onclick="openVersionPreview(this.dataset.sha, this.dataset.file)">${icon("eye")} Pantalla completa</button>
          </div>` : ""}
      </div>`;
  }).join("");

  box.innerHTML = `
    <div class="duel-sandbox-head">
      <strong>${icon("duel")} Split Sandbox · ${esc(duel.title || "Duelo A/B en vivo")}</strong>
      <button type="button" class="icon-pill" data-duel="${esc(duel.duel_id)}" onclick="discardActiveDuel(this.dataset.duel)">Archivar</button>
    </div>
    <div class="duel-grid">${colsHtml || `<p class="work-note">Construyendo variantes A y B en ramas aisladas…</p>`}</div>`;

  for (const c of (duel.contenders || [])) {
    if (!c.sha || c.error) continue;
    try {
      const cat = await api(`/api/preview?${new URLSearchParams({room_id: r.id, pin_sha: c.sha})}`);
      const targetPath = cat.entry || c.path || cat.files?.[0]?.path;
      const slotEl = document.getElementById(`duelSlotBody-${c.slot}`);
      if (!slotEl || !targetPath) continue;
      const page = await api(`/api/preview?${new URLSearchParams({room_id: r.id, pin_sha: c.sha, path: targetPath})}`);
      if (page.html !== undefined) {
        slotEl.innerHTML = `<iframe class="duel-frame" title="Duelo ${esc(c.slot)}" sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe>`;
        const iframe = slotEl.querySelector("iframe");
        if (iframe) iframe.srcdoc = page.html;
      } else {
        slotEl.innerHTML = `<pre class="diff-box duel-code">${esc((page.text || "").slice(0, 2600))}</pre>`;
      }
    } catch (err) {
      const slotEl = document.getElementById(`duelSlotBody-${c.slot}`);
      if (slotEl) slotEl.innerHTML = `<p class="work-note">${esc(err.message)}</p>`;
    }
  }
}

function selectTimelineIndex(idxStr) {
  const tl = S.room?.paperclip?.version_timeline || [];
  const idx = Number(idxStr);
  const item = tl[idx];
  if (!item) return;
  const isLatest = idx === tl.length - 1 && item.origin !== "history";
  refreshPreview({force: true, path: item.path || null, pinSha: isLatest ? "" : item.sha});
}

function renderPreviewTimeline(r) {
  const bar = document.getElementById("previewTimelineBar");
  if (!bar) return;
  const tl = r?.paperclip?.version_timeline || [];
  if (tl.length < 1) {
    bar.hidden = true;
    bar.innerHTML = "";
    return;
  }
  bar.hidden = false;
  const activeSha = S.preview?.pinSha || S.preview?.sha || tl[tl.length - 1]?.sha || "";
  let curIdx = tl.findIndex(item => item.sha === activeSha);
  if (curIdx < 0) curIdx = tl.length - 1;
  const cur = tl[curIdx];
  const pinned = Boolean(S.preview?.pinSha);
  bar.innerHTML = `
    <div class="preview-timeline-top">
      <span class="capsule-tag">${icon("clock")} <strong>${esc(cur.version)}</strong> · ${esc(cur.title.slice(0, 44))} <code>${esc(cur.sha.slice(0, 8))}</code></span>
      ${pinned ? `<button type="button" class="capsule-btn" onclick="refreshPreview({force:true,pinSha:''})">Volver a actual</button>` : `<span style="color:var(--muted)">${tl.length} versión${tl.length === 1 ? "" : "es"}</span>`}
    </div>
    ${tl.length > 1 ? `<input type="range" min="0" max="${tl.length - 1}" value="${curIdx}" aria-label="Viajar por versiones entregadas" oninput="selectTimelineIndex(this.value)">` : ""}`;
}

function openPreviewFile(path) {
  document.getElementById("infoDrawer").classList.remove("collapsed");
  document.getElementById("btnToggleDrawer").ariaExpanded = "true";
  setDetailView("preview");
  refreshPreview({path});
}

async function refreshPreview({force = false, path = null, pinSha = undefined} = {}) {
  const room = S.room?.id;
  if (!room || S.detailView !== "preview") return;
  const drawerEl = document.getElementById("infoDrawer");
  if (drawerEl.classList?.contains && drawerEl.classList.contains("collapsed")) return;
  renderDuelSandbox(S.room);
  const status = document.getElementById("previewStatus");
  if (S.preview?.room !== room) {
    S.preview = {room, sha:"", origin:"", pinSha:"", files:[], path:null, request:0};
    clearPreviewContent();
    document.getElementById("previewSearch").value = "";
    document.getElementById("previewVersion").textContent = "Archivos versionados";
    renderPreviewFiles();
  }
  const p = S.preview;
  if (pinSha !== undefined) p.pinSha = pinSha || "";
  if (p.busy && !force && !path && pinSha === undefined) return;
  const request = ++p.request;
  const current = () => S.preview === p && S.room?.id === room && p.request === request;
  const query = (params = {}) => `/api/preview?${new URLSearchParams({room_id:room, ...(p.pinSha ? {pin_sha:p.pinSha} : {}), ...params})}`;
  p.busy = true;
  if (!p.sha || path || force) status.textContent = "Cargando…";
  try {
    const catalog = await api(query({revision:force ? "" : p.sha, origin:p.origin}));
    if (!current()) return;
    if (catalog.unchanged && !path && !force) {
      renderPreviewTimeline(S.room);
      if (p.error) status.textContent = p.error;
      return;
    }
    if (!catalog.unchanged) {
      p.files = catalog.files;
      p.sha = catalog.sha;
      p.origin = catalog.origin;
      p.path = p.selected && p.files.some(f => f.path === p.path) ? p.path : (catalog.entry || p.files[0]?.path || null);
      const originLbl = p.origin === "pinned" ? p.sha === S.room.studio_project?.sha ? "Versión del proyecto" : "Versión histórica/duelo"
        : p.origin === "delivery" ? "Entrega en revisión" : "Rama de destino";
      document.getElementById("previewVersion").textContent = `${originLbl} · ${p.sha.slice(0,10)}`;
    }
    if (path && p.files.some(f => f.path === path)) { p.path = path; p.selected = true; }
    renderPreviewFiles();
    renderPreviewTimeline(S.room);
    clearPreviewContent();
    p.error = "";
    if (!p.path) { status.textContent = "La revisión no contiene archivos de texto admitidos."; return; }
    const page = await api(query({revision:p.sha, origin:p.origin, path:p.path}));
    if (!current()) return;
    if (page.refresh) {
      p.sha = "";
      status.textContent = "Hay una nueva revisión. Actualizando…";
      return;
    }
    if (page.html !== undefined) {
      const frame = document.getElementById("previewFrame");
      frame.srcdoc = page.html;
      frame.hidden = false;
      status.textContent = p.path;
    } else {
      const source = document.getElementById("previewSource");
      source.textContent = page.text;
      source.hidden = false;
      status.textContent = `${p.path} · solo lectura`;
    }
  } catch (e) {
    if (current()) status.textContent = p.error = `No se pudo abrir la vista previa: ${e.message}`;
  } finally {
    if (current()) p.busy = false;
  }
}

function resetStudioHealth(room) {
  const box = document.getElementById("studioDiagnostics");
  box.hidden = room.engine !== "paperclip";
  if (box.dataset.room === room.id) return;
  box.dataset.room = room.id;
  S.healthProbe = null;
  document.getElementById("btnStudioHealth").disabled = false;
  document.getElementById("studioHealth").textContent = "Comprueba Paperclip, Hermes y OpenCode cuando lo necesites.";
}

async function checkStudioHealth() {
  const button = document.getElementById("btnStudioHealth");
  if (button.disabled || S.room?.engine !== "paperclip") return;
  const output = document.getElementById("studioHealth");
  const probe = S.healthProbe = {room:S.room.id};
  const current = () => S.healthProbe === probe && S.room?.id === probe.room;
  button.disabled = true;
  output.textContent = "Comprobando los servicios de esta sala…";
  try {
    const data = await api("/api/studio/health", {room_id:probe.room});
    if (!current()) return;
    output.innerHTML = ["Paperclip", "Hermes", "OpenCode"].map(name => {
      const service = data[name.toLowerCase()];
      const ok = service?.ok === true;
      return `<div class="${ok ? 'service-ok' : ''}"><strong>${icon(ok ? 'check' : 'retry')} ${name} · ${ok ? 'Disponible' : 'Revisar'}</strong>${esc(service?.detail || 'Sin diagnóstico.')}</div>`;
    }).join("") + `<small>Última comprobación · ${esc(new Date().toLocaleTimeString("es-ES"))}</small>`;
  } catch (e) {
    if (current()) output.textContent = e.message + " Vuelve a comprobar los servicios.";
  } finally {
    if (current()) button.disabled = false;
  }
}

function renderDrawer(r) {
  drawTeam(r);
  resetStudioHealth(r);
  const pendingDecision = r.paperclip?.active_execution?.awaiting_master_approval ? r.paperclip.active_execution.approved_sha :
    r.paperclip?.proposal?.important ? r.paperclip.proposal.based_on : r.automation?.can_integrate ? r.automation.sha : null;
  const decisionKey = pendingDecision ? `${r.id}:${pendingDecision}` : null;
  const newDecision = decisionKey && S.decisionPanelKey !== decisionKey;
  if (newDecision && S.detailView === "changes") S.detailView = "team";
  if (newDecision && typeof window !== "undefined" && window.matchMedia("(min-width: 960px)").matches) {
    document.getElementById("infoDrawer").classList.remove("collapsed");
    document.getElementById("btnToggleDrawer").ariaExpanded = "true";
  }
  S.decisionPanelKey = decisionKey;
  if (S.detailView === "preview") renderDuelSandbox(r);
  setDetailView(S.detailView, false);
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
    executionLabel(r) || phases[t?.phase] || (r.paperclip?.proposal ? "Propuesta" : a.active ? "En curso" : "Disponible");
  document.getElementById("drawerWorkBox").innerHTML = workPanel(r, false);
  document.getElementById("btnOpenLimits").disabled = limitsUnavailable(r);
  document.getElementById("btnOpenLimits").title = r.work ? "Amplía las intervenciones o la reserva de salida" : "Configura la ronda";
  document.getElementById("btnNewDebateDrawer").disabled = !!(r.pending || r.job_card || r.blocked || r.live?.active || r.kit_status?.running?.length);

  const u = r.usage, lim = r.limits, b = S.budget || {};
  const pc = r.paperclip || {};
  const pcExec = pc.active_execution;
  const activeTurn = r.live?.active && r.live?.confirmed === false ? r.live.stage :
    pc.running_executions?.length ? pc.running_executions.map(run => run.name).join(", ") :
    r.studio_state?.active ? [r.studio_state.actor, r.studio_state.engine].filter(Boolean).join(" · ") :
    pcExec?.state === "running" && !r.studio_state ? [pcExec.phase, pcExec.owner].filter(Boolean).join(" · ") :
    pc.chat_run && r.live?.active ? pc.chat_run.agent : "";
  const pcPartial = !!(b.partial_coverage || pc.spend?.partial_coverage);
  const mem = pc.memory || {room_notes: 0, agent_notes: {}};
  const agentMemCount = Object.values(mem.agent_notes || {}).reduce((acc, n) => acc + Number(n || 0), 0);
  document.getElementById("drawerEngine").innerHTML = `
    <div style="margin-bottom:9px;padding:9px 11px;border-radius:12px;background:var(--input-bg)">
      <div style="display:flex;justify-content:space-between;align-items:center;font-weight:700;color:var(--ink);font-size:12.5px;margin-bottom:6px">
        <span>Motor de esta sala</span>
        <span class="sender-badge">${r.engine === "paperclip" ? esc("Paperclip · " + agentConnection(pc.llm_provider, "")) : "DotKit local"}</span>
      </div>
      <div style="font-size:11.5px;line-height:1.45;margin-bottom:6px">
        <div>Disponibles: <strong>${(pc.available_profiles || []).length}</strong> · En tarea: <strong>${(pc.task_participants || []).length}</strong> · En curso: <strong>${esc(activeTurn || "ninguna")}</strong></div>
        <div>Memoria sala: <strong>${Number(mem.room_notes || 0)}</strong> · Memoria agentes: <strong>${agentMemCount}</strong></div>
      </div>
      <div style="display:flex;gap:5px;flex-wrap:wrap">
        <button class="icon-pill" onclick="createNewProjectChat()">💬 Nuevo chat</button>
        <button class="icon-pill" onclick="createLocalBackup()">💾 Respaldo</button>
        ${r.engine !== "paperclip" ? `<button class="icon-pill" onclick="paperclipAction('health')">Salud</button>` : ""}
        <button class="icon-pill" onclick="paperclipAction('sync')">${r.engine === "paperclip" ? "Sincronizar equipo" : "Activar Paperclip + Hermes"}</button>
        ${r.engine === "paperclip" ? `<button class="icon-pill" onclick="openCodeSettings()">Ejecutor OpenCode</button><button class="icon-pill" onclick="paperclipAction('coordinator')">${pc.coordinator?.primary ? 'Volver a seleccionar MASTER IA' : 'Hacer a MASTER IA principal en Paperclip'}</button>` : ''}
        ${(pc.pending_approvals || []).length ? `<button class="icon-pill" onclick="paperclipAction('approve-onboarding')">✅ Aprobar alta</button>` : ""}
        ${studioCanResume(r) ? `<button class="icon-pill" onclick="workAction('resume')">▶ Reanudar</button>` : ""}
        ${pcExec ? `<button class="icon-pill" onclick="paperclipAction('reconcile')">🔁 Reconciliar</button>` : ""}
        ${pcExec && pcExec.awaiting_master_approval ? `<button class="icon-pill" onclick="paperclipAction('approve-large', {sha:'${esc(pcExec.approved_sha || pcExec.head_sha)}'})">👑 Aprobar (MASTER)</button>` : ""}
        ${pcExec && pcExec.can_integrate && !pcExec.awaiting_master_approval ? `<button class="icon-pill" onclick="paperclipAction('integrate', {sha:'${esc(pcExec.approved_sha)}'})">🚀 Integrar</button>` : ""}
        ${pcExec ? `<button class="icon-pill" onclick="workAction('cancelStudio')">Cancelar</button>` : ""}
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
    if (action === "resume" && res.result?.resumed === false) {
      toast(res.result.error || (res.result.duplicate ? "El encargo ya está en curso." : "El encargo sigue detenido."), !res.result.duplicate);
      return;
    }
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
let roomSelection = 0;
async function loadBootstrap(roomId = null, scroll = true) {
  const selection = roomSelection, origin = S.room?.id;
  const url = "/api/bootstrap" + (roomId ? `?room_id=${encodeURIComponent(roomId)}` : "");
  const data = await api(url);
  // An older SSE refresh must not navigate away from the newly selected project.
  if (selection !== roomSelection || (origin !== S.room?.id && roomId !== S.room?.id)) return;
  S.prefs = data.prefs;
  if (typeof window !== "undefined") window.restoreAppearance?.(S.prefs?.appearance);
  if (data.budget) S.budget = data.budget;
  if (data.preferred_provider) S.preferred_provider = data.preferred_provider;
  S.connections = data.connections;
  S.templates = data.templates;
  S.roster = data.roster;
  S.catalog_profiles = data.catalog_profiles;
  S.rooms = data.rooms;
  S.room = data.active_room;
  updateStudioModeBadge();
  applyTheme(S.prefs.workspace_theme_selected ? S.prefs.theme : "pastel");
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
      const prev = S.room.live || {};
      S.room.live = pkt.live || {};
      if (S.room.live.active && S.room.live.run_id === prev.run_id && prev.partial && S.room.live.partial === undefined) S.room.live.partial = prev.partial;
      if (!S.room.live.active) S.room.live.partial = "";
      if (["active","mid","name","stage","provider","model","partial"].some(k => prev?.[k] !== S.room.live?.[k]) ||
          JSON.stringify(prev?.queued) !== JSON.stringify(S.room.live?.queued)) {
        updateRoomHeader(S.room);
        renderDrawer(S.room);
        document.getElementById("inlineWorkSlot").innerHTML = workPanel(S.room, true) || "";
      }
      renderLiveBubble(S.room.live);
    }
  });
  es.addEventListener("live_delta", ev => {
    const pkt = JSON.parse(ev.data);
    if (!pkt.live?.active) return;
    const rSum = S.rooms.find(x => x.id === pkt.room_id);
    if (rSum) {
      const changed = rSum.live?.run_id !== pkt.live.run_id || rSum.live?.stage !== pkt.live.stage;
      rSum.live = pkt.live;
      if (changed) renderSidebar();
    }
    if (!S.room || S.room.id !== pkt.room_id) return;
    const changed = S.room.live?.run_id !== pkt.live.run_id || S.room.live?.stage !== pkt.live.stage;
    S.room.live = pkt.live;
    if (changed) updateRoomHeader(S.room);
    renderLiveBubble(S.room.live);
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
  roomSelection++;
  showProjects(false);
  closeMenus();
  S.teamView = "project";
  S.detailView = "changes";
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
  closeMenus();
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

function chooseStudioDestination(result) {
  const rooms = result.candidates || [];
  closeModal("modalStudioProject");
  document.getElementById("destinationNote").textContent = result.text || "Hay varios proyectos que coinciden. Elige la carpeta correcta.";
  document.getElementById("destinationRooms").innerHTML = rooms.map(room =>
    `<button type="button" class="studio-nav" data-id="${esc(room.id)}" onclick="openStudioDestination(this.dataset.id)">
      <strong>${esc(projectLabel(room, rooms))}</strong><span>${esc(room.root)}</span>
    </button>`).join("");
  openModal("modalStudioDestination");
  document.getElementById("destinationTitle").focus();
}

async function openStudioDestination(id) {
  closeModal("modalStudioDestination");
  S.studioDraft = null;
  try { await switchRoom(id); }
  catch (e) { toast(e.message, true); }
}

function resetStudioProject() {
  if (S.studioDraft?.busy && S.studioDraft.room === S.room?.id) return;
  S.studioDraft = {room:S.room?.id, brief:"", request:null};
  document.getElementById("studioBrief").hidden = true;
  document.getElementById("studioReset").hidden = true;
  document.getElementById("studioExamples").hidden = false;
  document.getElementById("studioPrompt").textContent = "¿Qué quieres crear?";
  document.getElementById("studioFeedback").textContent = "";
  const input = document.getElementById("studioIdea");
  input.readOnly = document.getElementById("studioSubmit").disabled = document.getElementById("studioReset").disabled = false;
  input.value = "";
  input.focus();
}

function openStudioProject() {
  openModal("modalStudioProject");
  if (!S.studioDraft || S.studioDraft.room !== S.room?.id) resetStudioProject();
  document.getElementById("studioIdea").focus();
}

function clarifyStudioProject(draft, text, question) {
  draft.brief = [draft.brief, text].filter(Boolean).join("\n");
  draft.request = null;
  const brief = document.getElementById("studioBrief");
  brief.textContent = draft.brief;
  brief.hidden = false;
  document.getElementById("studioPrompt").textContent = question || "¿Qué debería hacer el proyecto?";
  document.getElementById("studioReset").hidden = false;
  document.getElementById("studioExamples").hidden = true;
  document.getElementById("studioFeedback").textContent = "";
  document.getElementById("studioIdea").value = "";
}

async function submitStudioProject() {
  const selection = roomSelection;
  const draft = S.studioDraft;
  const input = document.getElementById("studioIdea");
  const text = input.value.trim();
  if (!draft || draft.busy || !text) return;
  const feedback = document.getElementById("studioFeedback");
  const submit = document.getElementById("studioSubmit");
  const reset = document.getElementById("studioReset");
  // Keep the operation ID across a lost response. An edited brief is a new request.
  if (draft.request?.text !== text) {
    draft.request = {text, request_id:crypto.randomUUID(), restart:!draft.brief};
    if (draft.room) draft.request.room_id = draft.room;
  }
  draft.busy = submit.disabled = reset.disabled = input.readOnly = true;
  document.getElementById("studioExamples").hidden = true;
  feedback.textContent = "Preparando el proyecto local…";
  try {
    const result = await api("/api/studio/create", draft.request);
    if (S.studioDraft !== draft || selection !== roomSelection) return;
    if (result.action === "clarify_destination") return chooseStudioDestination(result);
    if (result.action === "clarify_project") {
      clarifyStudioProject(draft, text, result.text);
      input.focus();
      return;
    }
    if (!result.room_id) throw new Error(result.text || "No se recibió la sala del proyecto.");
    if (S.room?.id === draft.room || S.room?.id === result.room_id) await switchRoom(result.room_id);
    S.studioDraft = null;
    closeModal("modalStudioProject");
    toast(result.text || (result.action === "project_reused" ? "Proyecto existente abierto." : "Proyecto creado."));
  } catch (e) {
    if (S.studioDraft !== draft) return;
    feedback.textContent = e.message + " Puedes editar la idea o volver a intentarlo.";
    reset.hidden = false;
  } finally {
    if (!S.studioDraft || S.studioDraft === draft) {
      draft.busy = submit.disabled = reset.disabled = input.readOnly = false;
      document.getElementById("studioExamples").hidden = Boolean(draft.brief);
    }
  }
}

function applyChatResult(res) {
  S.room = res.room;
  if (res.rooms) S.rooms = res.rooms;
  if (res.budget) S.budget = res.budget;
  renderSidebar();
  renderRoom(true);
}

async function sendMessage() {
  const selection = roomSelection;
  if (!S.room) return;
  const inp = document.getElementById("msgInput");
  const text = inp.value.trim();
  if (!text) return;
  const roomId = S.room.id, reply = S.replyTo, replyId = reply?.id ?? null;
  const failed = S.failedMessage;
  const request = failed?.room_id === roomId && failed.text === text && failed.reply === replyId
    ? failed : {room_id:roomId, text, reply:replyId, request_id:crypto.randomUUID()};
  inp.value = "";
  autoGrow(inp);
  S.replyTo = null;
  updateReplyBanner();
  closeMenus();
  try {
    const res = await api("/api/send", request);
    if (S.room?.id !== roomId || selection !== roomSelection) return;
    S.failedMessage = null;
    if (res.studio?.action === "clarify_destination") chooseStudioDestination(res.studio);
    if (res.studio?.room_id && res.studio.room_id !== roomId) {
      await switchRoom(res.studio.room_id);
      return;
    }
    if (res.studio?.action === "project_reused" && !res.room) return await loadBootstrap(roomId, true);
    if (res.studio?.action === "clarify_project") {
      openStudioProject();
      resetStudioProject();
      clarifyStudioProject(S.studioDraft, text, res.studio.text);
    }
    if (res.room?.id === roomId) applyChatResult(res);
  } catch (e) {
    if (S.room?.id === roomId && !inp.value) {
      S.failedMessage = request;
      inp.value = text;
      autoGrow(inp);
      S.replyTo = reply;
      updateReplyBanner();
    }
    toast(e.message + " Vuelve a intentarlo.", true);
  }
}

function searchUnavailable(r) {
  return !!(r.work || r.job_card || r.live?.active || r.pending || r.blocked ||
    r.live?.queued?.length || r.kit_status?.task || r.kit_status?.paused || r.kit_status?.running?.length ||
    (r.engine === "paperclip" && (r.paperclip?.active_execution || r.paperclip?.chat_run || r.paperclip?.chat_recovering)));
}

async function doConsult(mode) {
  if (!S.room || S.consultBusy || S.workBusy) return;
  if (S.room.blocked) return toast("La sala está en pausa. Pulsa Reanudar antes de consultar al equipo.");
  const review = mode === "search" ? reviewAction(S.room) : null;
  if (review?.id && review.disabled) return toast(review.detail);
  if (mode !== "team" && searchUnavailable(S.room)) return toast("El equipo está ocupado. Se conserva el turno actual.");
  const id = S.room.id;
  S.consultBusy = true;
  updateRoomHeader(S.room);
  renderDrawer(S.room);
  try {
    const res = await api("/api/consult", { room_id: id, mode, ...(review?.id ? {pending_review_id:review.id} : {}) });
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
    const endpoint = ["stop","resume","cancelStudio"].includes(kind) ? "/api/stop" : `/api/work/${kind}`;
    const body = endpoint === "/api/stop" ? {room_id:id, ...payload} : {room_id:id, ...payload, expected_task:S.room.kit_status?.task?.id || null,
      expected_run:S.room.job_card?.run || null, expected_op:S.room.automation?.receipt || null,
      expected_message:S.room.automation?.request_id || null, expected_state:S.room.kit_status?.state_commit || null};
    if (endpoint === "/api/stop") body.action = kind === "cancelStudio" ? "cancel" : kind;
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
      if (studioCanResume(r)) return workAction("resume");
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
function closeModal(id) {
  document.getElementById(id).classList.remove("open");
  if (id === "modalOpenCode") {
    S.openCodeView = null;
    document.getElementById("ocKey").value = "";
  }
}

const ocElement = id => document.getElementById(id);
function activeOpenCodeView(view) {
  return view && S.openCodeView === view && S.room?.id === view.roomId && S.room.root === view.root && view.selection === roomSelection;
}

async function openCodeSettings(startProject = false) {
  const room = S.room;
  if (room?.engine !== "paperclip") return;
  const preparing = ["authorize", "configure"].includes(firstMilestone(room)?.action);
  const launch = startProject === true && preparing;
  const view = S.openCodeView = {roomId:room.id, root:room.root, selection:roomSelection, launch};
  try {
    const {settings} = await api("/api/paperclip/opencode", {room_id: room.id, action: "get"});
    if (!activeOpenCodeView(view)) return;
    closeModal("modalConnections");
    const form = ocElement("openCodeForm");
    form.reset();
    ocElement("ocTitle").textContent = launch ? "Primer hito con OpenCode y Hermes" : "OpenCode en esta sala";
    ocElement("ocRoom").textContent = projectLabel(room);
    ocElement("ocRepo").textContent = room.root;
    ocElement("ocLaunchNote").hidden = !launch && !(preparing && room.studio_launch.requested);
    ocElement("ocGrant").textContent = launch
      ? "Autorizo a enviar a NVIDIA Build el código permitido, el objetivo, mi instrucción actual, los criterios, los identificadores del turno y la versión de Git, y los diagnósticos de pruebas fallidas."
      : "Autorizo este envío para el repositorio y la sala indicados";
    ocElement("ocCodeOption").hidden = launch;
    ocElement("ocApproved").required = launch;
    ocElement("ocEnabled").checked = settings.enabled;
    ocElement("ocHermes").checked = settings.use_hermes === true;
    ocElement("ocBinary").value = settings.binary_path;
    ocElement("ocModel").value = settings.model;
    ocElement("ocTimeout").value = settings.timeout_seconds;
    const granted = settings.consent.approved === true && settings.consent.data_scope.code === true;
    ocElement("ocApproved").checked = granted;
    for (const [field, scope] of [["ocCode", "code"], ["ocMessages", "messages"], ["ocMemory", "memory"]]) {
      ocElement(field).checked = granted && settings.consent.data_scope[scope] === true;
    }
    ocElement("ocSave").textContent = launch ? (granted ? "Guardar e iniciar" : "Autorizar e iniciar") : "Guardar";
    view.agentModels = settings.agent_models;
    ocElement("ocKey").required = launch && !settings.has_key;
    ocElement("ocKeyStatus").textContent = settings.has_key ? "Clave disponible. Deja el campo vacío para conservarla." :
      "Puedes usar NVIDIA_API_KEY en el entorno. En Windows también puedes guardar la clave en este equipo.";
    ocElement("ocResult").textContent = "";
    const agents = (room.paperclip?.available_profiles || []).filter(p => p.agent_id && p.role_kind === "execute");
    const list = ocElement("ocAgents");
    list.replaceChildren();
    if (!agents.length) list.textContent = "Sincroniza el equipo para asignar un modelo a un agente. Mientras tanto se usa el modelo de la sala.";
    for (const agent of agents) {
      const label = document.createElement("label");
      label.className = "field";
      label.textContent = agent.name || agent.profile_id;
      const input = document.createElement("input");
      input.type = "text";
      input.spellcheck = false;
      input.dataset.agent = agent.agent_id;
      input.placeholder = "Usar el modelo de la sala";
      input.value = settings.agent_models[agent.agent_id] || "";
      label.append(input);
      list.append(label);
    }
    for (const id of ["ocSave", "ocHealth", "ocProbe"]) ocElement(id).disabled = false;
    openModal("modalOpenCode");
    ocElement(launch && !granted ? "ocApproved" : "ocEnabled").focus();
  } catch (e) {
    if (activeOpenCodeView(view)) toast(e.message, true);
  }
}

async function openCodeAction(action) {
  const view = S.openCodeView;
  if (!activeOpenCodeView(view)) return;
  const buttons = ["ocSave", "ocHealth", "ocProbe"].map(ocElement);
  if (buttons.some(button => button.disabled)) return;
  const body = {room_id: view.roomId, action, binary_path: ocElement("ocBinary").value.trim()};
  if (action !== "health") {
    body.model = ocElement("ocModel").value.trim();
    const key = ocElement("ocKey").value.trim();
    if (key) body.api_key = key;
  }
  if (action === "save") {
    body.enabled = ocElement("ocEnabled").checked;
    body.use_hermes = ocElement("ocHermes").checked;
    body.timeout_seconds = Number(ocElement("ocTimeout").value);
    // Keep overrides for executors that have not yet been synchronized.
    body.agent_models = {...view.agentModels};
    for (const el of ocElement("ocAgents").querySelectorAll("input[data-agent]")) {
      if (el.value.trim()) body.agent_models[el.dataset.agent] = el.value.trim();
      else delete body.agent_models[el.dataset.agent];
    }
    const approved = ocElement("ocApproved").checked;
    if (view.launch) {
      if (!["authorize", "configure"].includes(firstMilestone(S.room)?.action)) {
        return toast("El estado del proyecto ha cambiado. Cierra la ventana y revisa el primer hito.", true);
      }
      if (!approved || !body.enabled || !body.use_hermes) {
        ocElement(!approved ? "ocApproved" : !body.enabled ? "ocEnabled" : "ocHermes").focus();
        return toast("Para iniciar el primer hito debes autorizar el código y activar OpenCode y Hermes.", true);
      }
      if (ocElement("ocKey").required && !body.api_key) {
        ocElement("ocKey").focus();
        return toast("Falta la clave de NVIDIA Build. Puedes configurarla con NVIDIA_API_KEY.", true);
      }
      body.start_project = true;
    }
    body.consent = {approved, data_scope: {
      code: approved && (view.launch || ocElement("ocCode").checked),
      messages: approved && ocElement("ocMessages").checked, memory: approved && ocElement("ocMemory").checked
    }};
  }
  buttons.forEach(button => { button.disabled = true; });
  ocElement("ocResult").textContent = action === "save" ? "Guardando…" : "Comprobando…";
  try {
    const result = await api("/api/paperclip/opencode", body);
    if (!activeOpenCodeView(view)) return;
    if (action === "save") {
      closeModal("modalOpenCode");
      document.getElementById("studioDiagnostics").dataset.room = "";
      resetStudioHealth(S.room);
      if ("studio_launch" in result) {
        S.room.studio_launch = result.studio_launch;
        updateRoomHeader(S.room);
      }
      toast(view.launch ? "Permisos guardados. Consulta el primer hito en esta sala." :
        result.settings.enabled ? "OpenCode activado en esta sala." : "Configuración guardada. OpenCode desactivado.");
    } else {
      ocElement("ocResult").textContent = result.detail;
    }
  } catch (e) {
    if (activeOpenCodeView(view)) {
      ocElement("ocResult").textContent = e.message;
      ocElement("ocResult").scrollIntoView?.({block:"nearest"});
    }
  } finally {
    if (activeOpenCodeView(view)) buttons.forEach(button => { button.disabled = false; });
  }
}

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
const STUDIO_MODE_LABELS = {
  openai: "OpenAI GPT-6 Auto",
  openrouter: "OpenRouter Gratis ($0)",
  nvidia: "NVIDIA Nemotron",
};

function selectedNvidiaTransport() {
  return document.getElementById("nvidiaTransport")?.value || S.prefs?.nvidia_transport || "direct";
}

function providerPreferenceChanges() {
  // Sending default_provider explicitly switches every project's provider.
  const provider = document.getElementById("prefDefaultProvider").value;
  const transport = selectedNvidiaTransport();
  return {
    ...(provider && provider !== (S.prefs.default_provider || "openai") ? {default_provider:provider} : {}),
    ...(transport !== (S.prefs.nvidia_transport || "direct") ? {nvidia_transport:transport} : {})
  };
}

function updateStudioModeBadge() {
  const badge = document.getElementById("activeStudioModeBadge");
  if (!badge) return;
  const dp = (S.room?.paperclip?.llm_provider || S.prefs?.default_provider || "openai").toLowerCase();
  const provider = ["auto", "free"].includes(dp) ? "openrouter" : dp;
  const label = document.getElementById("providerLabel");
  if (label) {
    const hermes = provider === "nvidia" && (S.room?.paperclip?.nvidia_transport || S.prefs?.nvidia_transport) === "hermes";
    const configured = S.connections.some(c => c.id === (hermes ? "hermes" : provider) && c.configured);
    label.textContent = agentConnection(provider);
    document.getElementById("providerIndicator").className = configured ? "configured" : "";
    document.getElementById("providerSwitch").title = label.textContent + (hermes ? " · Hermes" : "") +
      (configured ? " · Configurado" : " · Configurar conexión");
  }
  const pending = (S.rooms || []).filter(r => r.pending_provider_sync).map(r => r.name);
  let mode = STUDIO_MODE_LABELS[provider] || agentConnection(provider);
  if (provider === "nvidia") {
    const transport = S.room?.paperclip?.nvidia_transport || S.prefs?.nvidia_transport || "direct";
    mode += transport === "hermes" ? " · Hermes Agent" : " · API de NVIDIA";
  }
  badge.textContent = "Modo de la sala: " + mode + (pending.length ? " · Pendientes de sincronizar: " + pending.join(", ") : "");
  for (const button of document.querySelectorAll("[data-studio-provider]")) {
    const active = button.dataset.studioProvider === provider;
    button.classList.toggle("mode-btn-active", active);
    button.setAttribute("aria-pressed", String(active));
  }
}

async function applyGlobalStudioMode(provider) {
  const form = connectionForm;
  const buttons = document.querySelectorAll("[data-studio-provider]");
  for (const button of buttons) button.disabled = true;
  try {
    const choice = { provider, model: "auto" };
    if (provider === "nvidia") choice.nvidia_transport = selectedNvidiaTransport();
    const data = await api("/api/agents/apply-all", choice);
    S.rooms = data.rooms; S.room = data.active_room; S.roster = data.roster;
    if (data.prefs) S.prefs = data.prefs;
    if (data.preferred_provider) S.preferred_provider = data.preferred_provider;
    if (data.budget) S.budget = data.budget;
    const sel = document.getElementById("prefDefaultProvider");
    if (sel && S.prefs?.default_provider && form === connectionForm) {
      sel.value = S.prefs.default_provider;
      if (form?.initial) {
        form.initial.default_provider = sel.value;
        if (provider === "nvidia") form.initial.nvidia_transport = choice.nvidia_transport;
      }
    }
    updateStudioModeBadge();
    renderSidebar(); renderRoom(false);
    const mode = STUDIO_MODE_LABELS[provider];
    const pending = (data.rooms || []).filter(r => r.pending_provider_sync).map(r => r.name);
    toast(`Configuración guardada en ${mode} para ${data.updated_agents} agentes.` +
          (pending.length ? " Pendientes de sincronizar: " + pending.join(", ") : " Fichas sincronizadas."));
  } catch (e) {
    toast(e.message, true);
    if (!S.connections.find(c => c.id === provider)?.configured) {
      const field = provider === "nvidia" && selectedNvidiaTransport() === "hermes" ? "nvidiaTransport" : `key-${provider}`;
      const keyInput = document.getElementById(field);
      if (keyInput) { keyInput.scrollIntoView({ behavior: "smooth", block: "center" }); keyInput.focus(); }
    }
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}

// Compare the visible controls with the values loaded for this dialog. A room
// refresh can replace S.prefs while the user is editing a single permission.
let connectionForm = null;
function connectionPreferences() {
  return {
    default_provider:ocElement("prefDefaultProvider").value,
    nvidia_transport:selectedNvidiaTransport(),
    free_primary:ocElement("prefFreePrimary").value,
    max_hops:parseInt(ocElement("prefMaxHops").value, 10),
    autonomous_cycles:parseInt(ocElement("prefAutonomousCycles").value, 10),
    auto_work:ocElement("prefAutoWork").checked,
    delegated:ocElement("prefDelegated").checked,
    studio_nvidia_default:ocElement("prefStudioNvidiaDefault").checked
  };
}

async function openConnectionsModal() {
  const form = connectionForm = {};
  const preset = ocElement("prefStudioNvidiaDefault");
  preset.checked = false;
  preset.disabled = ocElement("btnSavePrefs").disabled = true;
  ocElement("openCodeConnection").hidden = S.room?.engine !== "paperclip";
  openModal("modalConnections");
  try {
    const data = await api("/api/connections");
    if (form !== connectionForm) return;
    S.connections = data.connections;
    S.prefs = data.prefs;
    if (data.budget) S.budget = data.budget;
    document.getElementById("prefDefaultProvider").value = S.prefs.default_provider || "openai";
    document.getElementById("prefFreePrimary").value = S.prefs.free_primary || "openrouter";
    document.getElementById("prefMaxHops").value = String(S.prefs.max_hops ?? 3);
    document.getElementById("prefAutonomousCycles").value = String(S.prefs.autonomous_cycles ?? -1);
    document.getElementById("prefAutoWork").checked = S.prefs.auto_work !== false;
    document.getElementById("prefDelegated").checked = S.prefs.delegated === true;
    preset.checked = S.prefs.studio_nvidia_default === true;
    updateStudioModeBadge();
    renderConnectionsList();
    form.initial = connectionPreferences();
    preset.disabled = ocElement("btnSavePrefs").disabled = false;
  } catch (e) { toast(e.message, true); }
}

async function saveConnectionPreferences() {
  const form = connectionForm;
  const button = ocElement("btnSavePrefs");
  if (!form?.initial || button.disabled) return;
  const values = connectionPreferences();
  const providers = providerPreferenceChanges();
  const changes = {};
  for (const [key, value] of Object.entries(values)) {
    if (Object.is(form.initial[key], value)) continue;
    if ((key === "default_provider" || key === "nvidia_transport") && !(key in providers)) continue;
    changes[key] = value;
  }
  if ("max_hops" in changes) changes.auto_handoff = changes.max_hops > 0;
  if ("auto_work" in changes || "delegated" in changes) changes.room_id = S.room?.id;
  if (!Object.keys(changes).length) return closeModal("modalConnections");
  const presetOnly = "studio_nvidia_default" in changes && Object.keys(changes).length === 1;
  button.disabled = ocElement("prefStudioNvidiaDefault").disabled = true;
  try {
    const data = await api("/api/prefs", changes);
    if (form !== connectionForm) return;
    S.prefs = data.prefs;
    if (data.preferred_provider) S.preferred_provider = data.preferred_provider;
    if (data.budget) S.budget = data.budget;
    closeModal("modalConnections");
    if (!presetOnly) await loadBootstrap(S.room?.id, false);
    toast("Preferencias guardadas");
  } catch (e) { toast(e.message, true); }
  finally {
    if (form === connectionForm) button.disabled = ocElement("prefStudioNvidiaDefault").disabled = false;
  }
}

function renderConnectionsList(nvidiaTransport = S.prefs?.nvidia_transport || "direct") {
  const box = document.getElementById("connectionsList");
  box.innerHTML = S.connections.filter(c => !["free", "bridge"].includes(c.id)).map(c => `
    <div class="provider-card" ${c.id === "nvidia" ? `data-nvidia-transport="${esc(nvidiaTransport)}"` : ""}>
      <div class="provider-head">
        <div class="provider-title">
          <span>${esc(c.label)}</span>
          <span class="${c.free ? 'badge-free' : 'badge-paid'}">${c.free ? 'Gratis $0' : 'Pago / Custom'}</span>
        </div>
        <span class="connection-key-status" style="font-size:12px;font-weight:700;color:${c.configured ? '#16a34a' : 'var(--muted)'}">
          ${c.configured ? `✅ Activa (${esc(c.masked)})` : '⚪ Sin clave'}
        </span>
      </div>
      ${c.id === "nvidia" ? `<div class="field">
        <label for="nvidiaTransport">Conexión de NVIDIA Nemotron</label>
        <select id="nvidiaTransport" onchange="this.closest('.provider-card').dataset.nvidiaTransport=this.value; document.getElementById('ping-nvidia').textContent=''">
          <option value="direct" ${nvidiaTransport === "direct" ? "selected" : ""}>API de NVIDIA</option>
          <option value="hermes" ${nvidiaTransport === "hermes" ? "selected" : ""}>Hermes Agent</option>
        </select>
        <small class="nvidia-gateway-note">Hermes usa NVIDIA_API_KEY. Si el gateway ya está abierto y has cambiado la clave, reinícialo para cargarla.</small>
        <details class="nvidia-gateway-note" ontoggle="this.closest('.provider-card').classList.toggle('show-nvidia-key', this.open)">
          <summary aria-controls="key-nvidia">Configurar clave de la API de NVIDIA</summary>
          <small>Dot Chat pasa la clave guardada a Hermes al iniciar el gateway local. En un gateway externo, configúrala allí.</small>
        </details>
      </div>` : ""}
      <div class="connection-key-help" style="font-size:12px;color:var(--muted);margin-bottom:8px">
        ${esc(c.note)}
        ${c.help_url ? ` · <a href="${esc(c.help_url)}" target="_blank" style="color:var(--accent);font-weight:700;white-space:nowrap">Obtener API Key&nbsp;↗</a>` : ""}
      </div>
      ${c.custom_url_supported ? `
        <div style="margin-bottom:7px">
          <input type="text" id="url-${c.id}" value="${esc(c.custom_url || '')}" placeholder="URL Base: ej. http://127.0.0.1:1234/v1/chat/completions" style="width:100%;padding:7px 10px;border-radius:10px;border:1px solid var(--border);background:var(--input-bg);color:var(--ink);font-size:12.5px">
        </div>` : ""}
      <div class="connection-controls" style="display:flex;gap:7px;align-items:center">
        ${c.needs_key || c.custom_url_supported ? `
          <input type="password" id="key-${c.id}" aria-label="Clave de la API de ${esc(c.label)}" placeholder="${c.configured ? 'Pegar nueva API key para actualizar…' : 'Pega aquí tu API key (se cifra con DPAPI)…'}" style="flex:1;padding:8px 11px;border-radius:10px;border:1px solid var(--border);background:var(--input-bg);color:var(--ink);font-size:12.5px">
          <button class="btn-primary" onclick="saveProviderKey('${c.id}')">Guardar</button>
          ${c.configured && c.source === 'vault' ? `<button class="btn-secondary" onclick="clearProviderKey('${c.id}')">Borrar</button>` : ""}
        ` : `<div style="flex:1;font-size:12px;color:var(--muted)">Detectado automáticamente en local (${esc(c.masked)})</div>`}
        <button class="btn-secondary connection-test" onclick="pingProviderCard('${c.id}', '${esc(c.default_model)}')">⚡ Probar</button>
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
    renderConnectionsList(selectedNvidiaTransport());
    renderSidebar();
    toast("Conexión guardada y cifrada con DPAPI");
  } catch (e) { toast(e.message, true); }
}

async function clearProviderKey(pid) {
  try {
    const data = await api("/api/connections", { provider: pid, clear: true });
    S.connections = data.connections;
    renderConnectionsList(selectedNvidiaTransport());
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
    const gateway = pid === "nvidia" && selectedNvidiaTransport() === "hermes";
    const res = await api("/api/connections/test", {
      provider: pid,
      api_key: keyEl && !gateway ? keyEl.value.trim() : "",
      custom_url: urlEl && !gateway ? urlEl.value.trim() : "",
      model: defModel,
      ...(pid === "nvidia" ? { nvidia_transport: selectedNvidiaTransport(), room_id: S.room?.id } : {}),
    });
    out.textContent = (res.ok ? "✅ " : "❌ ") + (res.detail || res.error || "Respuesta sin detalle.");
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

let agentProbeGeneration = 0;
let agentProbeScope = "";

function agentConnectionScope() {
  return JSON.stringify([S.room?.id, document.getElementById("agMid").value, document.getElementById("agProvider").value,
    document.getElementById("agAlias").value.trim().toUpperCase() || "DEFAULT",
    S.room?.paperclip?.nvidia_transport || S.prefs?.nvidia_transport || "direct"]);
}

function setAgentModelSuggestions(models) {
  document.getElementById("agModelSuggestions").innerHTML = [...new Set(models)]
    .map(model => `<option value="${esc(model)}"></option>`).join("");
}

function resetAgentProbe() {
  agentProbeGeneration++;
  agentProbeScope = "";
  document.getElementById("agPingResult").textContent = "";
  const provider = document.getElementById("agProvider").value;
  setAgentModelSuggestions(S.connections.find(c => c.id === provider)?.models || []);
}

async function testAgentConnection() {
  const out = document.getElementById("agPingResult");
  const provider = document.getElementById("agProvider").value;
  const modelInput = document.getElementById("agModel");
  const model = modelInput.value.trim();
  const scope = agentConnectionScope();
  const generation = ++agentProbeGeneration;
  agentProbeScope = scope;
  const stillCurrent = () => generation === agentProbeGeneration && scope === agentConnectionScope() && model === modelInput.value.trim();
  out.textContent = "⏳ Verificando API del agente…";
  out.style.color = "var(--muted)";
  try {
    const res = await api("/api/connections/test", {
      provider, model,
      alias: document.getElementById("agAlias").value.trim() || "DEFAULT",
      custom_url: provider === "nvidia" ? "" : document.getElementById("agCustomUrl").value.trim(),
      ...(provider === "nvidia" ? {
        room_id: S.room?.id,
        nvidia_transport: S.room?.paperclip?.nvidia_transport || S.prefs?.nvidia_transport || "direct",
      } : {}),
    });
    if (!stillCurrent()) return;
    if (provider === "nvidia" && res.ok && Array.isArray(res.models)) {
      setAgentModelSuggestions(["auto", ...res.models]);
    }
    out.textContent = (res.ok ? "✅ " : "❌ ") + (res.detail || res.error || "Respuesta sin detalle.");
    out.style.color = res.ok ? "#16a34a" : "#e11d48";
  } catch (e) {
    if (!stillCurrent()) return;
    out.textContent = "❌ " + e.message;
    out.style.color = "#e11d48";
  }
}

function onAgentProviderChange() {
  const pid = document.getElementById("agProvider").value;
  const conn = S.connections.find(c => c.id === pid);
  const modInp = document.getElementById("agModel");
  const urlWrap = document.getElementById("agCustomUrlWrap");

  urlWrap.style.display = pid === "custom" ? "block" : "none";
  resetAgentProbe();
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
    <button class="tpl-card" type="button" data-key="${esc(t.key)}" onclick="quickAddTemplate(this.dataset.key)">
      ${agentAvatar(t, "avatar-circle")}
      <span>
        <strong>@${esc(t.name)} · <span>${esc(t.profile)}</span></strong>
        <small>${esc(t.instructions.slice(0, 72))}…</small>
      </span>
    </button>`).join("");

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
  const atMatch = before.match(/(?:^|\s)@([\p{L}\p{N}_-]*)$/u);
  const hashMatch = before.match(/(?:^|\s)#([a-zA-Z0-9_./-]*)$/);

  if (atMatch) {
    const q = atMatch[1].toLowerCase();
    const items = [
      { kind: "@", insert: "equipo", label: "🤝 @equipo", sub: "Debate entre todos los agentes" },
      ...(S.room.engine === "paperclip" ? [{kind:"@", insert:"MASTER_IA", label:"@MASTER_IA", sub:"Coordinador"}] : []),
      ...roomCompanions(S.room).filter(m => !m.approval_required).map(m => ({
        kind: "@", insert: m.name, label: `${m.avatar || ""} @${m.name}`, sub: `${m.role_name || m.profile} · ${m.provider}`
      }))
    ].filter(x => x.insert.toLowerCase().includes(q));
    showSuggest(items, atMatch[1].length + 1);
  } else if (hashMatch) {
    const q = hashMatch[1].toLowerCase();
    const items = (S.room.files || [])
      .filter(f => f.path.toLowerCase().includes(q))
      .slice(0, 12)
      .map(f => ({ kind: "#", insert: f.path, label: `📄 #${f.path}`, sub: `${(f.size / 1024).toFixed(1)} KB` }));
    showSuggest(items, hashMatch[1].length + 1);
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

function showProjects(open) {
  document.getElementById("projectSidebar").classList.toggle("show-list", open);
  document.getElementById("btnChatList").ariaExpanded = String(open);
  document.getElementById("railProjects").ariaExpanded = String(open);
  if (open) document.getElementById("chatSearch").focus();
}

function closeMenus() {
  S.suggestItems = [];
  document.getElementById("agentChipsBar").hidden = true;
  document.getElementById("recipientPicker").ariaExpanded = "false";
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
    if (!collapse && S.room && S.detailView === "changes") renderChanges(S.room);
  }
  collapseDrawer(compact.matches);
  compact.addEventListener("change", e => collapseDrawer(e.matches));
  const byId = id => document.getElementById(id);
  byId("ownerAvatar").innerHTML = agentAvatar({name:"MASTER"}, "top-bot");
  byId("railProjects").onclick = byId("btnChatList").onclick = () => showProjects(!byId("projectSidebar").classList.contains("show-list"));
  byId("projectShade").onclick = byId("btnHideList").onclick = () => { showProjects(false); byId("btnChatList").focus(); };
  byId("railChat").onclick = () => {
    if (compact.matches || drawer.classList.contains("preview-wide")) collapseDrawer(true);
    if (S.room) byId("msgInput").focus();
    else showProjects(true);
  };
  byId("railNew").onclick = openStudioProject;
  byId("addTeammate").onclick = openNewAgent;
  byId("teamAvatars").onclick = () => setDetailView("team");
  byId("showChanges").onclick = () => setDetailView("changes");
  byId("providerSwitch").onclick = openConnectionsModal;
  document.querySelectorAll("[data-panel]").forEach(b => b.onclick = () => setDetailView(b.dataset.panel));
  byId("roomRepoInfo").onclick = () => byId("repositoryInfo").open = true;
  byId("recipientPicker").onclick = () => {
    const open = byId("agentChipsBar").hidden;
    closeMenus();
    byId("agentChipsBar").hidden = !open;
    byId("recipientPicker").ariaExpanded = String(open);
  };
  document.addEventListener("click", e => {
    if (!e.target.closest("#roomMenu summary")) byId("roomMenu").open = false;
    if (!e.target.closest("#repositoryInfo, #roomRepoInfo")) byId("repositoryInfo").open = false;
    if (e.target.closest("#btnNewStudio, #btnLinkProject, #btnGitHub")) showProjects(false);
    if (!e.target.closest("#recipientPicker, #agentChipsBar")) {
      byId("agentChipsBar").hidden = true;
      byId("recipientPicker").ariaExpanded = "false";
    }
  }, true);
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    if (byId("projectSidebar").classList.contains("show-list")) byId("btnHideList").click();
    byId("roomMenu").open = byId("repositoryInfo").open = false;
    closeMenus();
  });
  // Emoji Grid
  document.getElementById("emojiGrid").innerHTML = EMOJIS.map(em =>
    `<button class="emoji-btn" onclick="const i=document.getElementById('msgInput');i.value+='${em}';i.focus();closeMenus()">${em}</button>`
  ).join("");

  // Close buttons on modals
  document.querySelectorAll("[data-close]").forEach(btn => {
    btn.onclick = () => closeModal(btn.dataset.close);
  });
  ocElement("openCodeConnection").onclick = openCodeSettings;
  ocElement("openCodeForm").onsubmit = e => { e.preventDefault(); openCodeAction("save"); };
  ocElement("ocHealth").onclick = () => openCodeAction("health");
  ocElement("ocProbe").onclick = () => openCodeAction("probe");

  document.getElementById("btnTheme").onclick = async () => {
    const next = THEMES[(THEMES.indexOf(S.prefs.theme) + 1) % THEMES.length];
    applyTheme(next);
    try { await api("/api/prefs", { theme: next }); } catch (_) {}
  };

  document.getElementById("btnConnectionsTop").onclick = openConnectionsModal;
  document.getElementById("btnLinkProject").onclick = openProjectModal;
  document.getElementById("btnStudioHealth").onclick = checkStudioHealth;
  document.getElementById("btnNewStudio").onclick = openStudioProject;
  document.getElementById("studioProjectForm").onsubmit = e => { e.preventDefault(); submitStudioProject(); };
  document.getElementById("studioReset").onclick = resetStudioProject;
  document.querySelectorAll("#studioExamples button").forEach(button => {
    button.onclick = () => {
      const idea = document.getElementById("studioIdea");
      idea.value = button.dataset.example;
      idea.focus();
    };
  });
  document.getElementById("btnGitHub").onclick = () => openGitHub("browse");
  document.getElementById("btnRoomGitHub").onclick = () => openGitHub("current");
  document.getElementById("btnPersonalDot").onclick = () => openPersonalDot();
  document.getElementById("chatSearch").oninput = renderSidebar;

  toggle.onclick = () => {
    const opening = drawer.classList.contains("collapsed");
    collapseDrawer(!opening);
    if (opening && S.detailView === "preview") refreshPreview();
    if (opening && compact.matches) document.getElementById("btnHideDrawer").focus();
  };
  document.getElementById("btnHideDrawer").onclick = () => { collapseDrawer(true); toggle.focus(); };
  document.getElementById("showTeam").onclick = () => setDetailView("team");
  document.getElementById("showActivity").onclick = () => setDetailView("activity");
  document.getElementById("showPreview").onclick = () => setDetailView("preview");
  document.getElementById("btnRefreshPreview").onclick = () => refreshPreview({force:true});
  document.getElementById("previewSearch").oninput = renderPreviewFiles;
  document.getElementById("previewFiles").onclick = event => {
    const file = event.target.closest("[data-preview-path]");
    if (file) refreshPreview({path:file.dataset.previewPath});
  };
  const expand = document.getElementById("btnExpandPreview");
  expand.onclick = () => {
    const wide = drawer.classList.toggle("preview-wide");
    expand.ariaPressed = String(wide);
    expand.textContent = wide ? "Reducir" : "Ampliar";
  };
  setInterval(() => refreshPreview(), 2500);
  document.getElementById("btnToggleLogs").onclick = () => {
    S.showTechLogs = !S.showTechLogs;
    document.getElementById("btnToggleLogs").ariaPressed = String(S.showTechLogs);
    renderRoom(false);
    toast(S.showTechLogs ? "Mostrando eventos técnicos del Kit" : "Vista limpia de conversación");
  };

  document.getElementById("btnTeamDebate").onclick = () => doConsult("team");
  document.getElementById("btnConsultCode").onclick = () => doConsult("search");
  document.getElementById("btnOpenApplicationRoom").onclick = openApplicationRoom;
  document.getElementById("btnStopResume").onclick = () => runWorkButton((S.room?.blocked || studioCanResume(S.room)) ? "resume" : "stop");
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
  document.getElementById("agAlias").oninput = resetAgentProbe;
  document.getElementById("agCustomUrl").oninput = resetAgentProbe;
  document.getElementById("agModel").oninput = e => {
    e.target.dataset.autoSet = "0";
    agentProbeGeneration++;
    document.getElementById("agPingResult").textContent = "";
    showAgentAssignment();
  };

  for (const button of document.querySelectorAll("[data-studio-provider]")) {
    button.onclick = () => applyGlobalStudioMode(button.dataset.studioProvider);
  }

  document.getElementById("btnSavePrefs").onclick = saveConnectionPreferences;

  document.getElementById("btnAttachExisting").onclick = async () => {
    if (!S.room) return;
    const mid = document.getElementById("existingAgentSelect").value;
    try {
      const data = await api("/api/agents/save", { room_id: S.room.id, attach_existing: mid });
      S.rooms = data.rooms; S.room = data.active_room;
      closeModal("modalAgent"); renderSidebar(); renderRoom(true);
    } catch (e) { toast(e.message, true); }
  };

  document.getElementById("btnTestAgentApi").onclick = testAgentConnection;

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
      S.detailView = "changes";
      showProjects(false);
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

  inp.addEventListener("pointerdown", closeMenus);
  for (const [button, menuId] of [["btnPlus", "plusMenu"], ["btnEmoji", "emojiMenu"]]) {
    byId(button).onclick = () => {
      const menu = byId(menuId);
      const opening = !menu.classList.contains("visible");
      closeMenus();
      menu.classList.toggle("visible", opening);
      if (opening) menu.querySelector("button")?.focus();
    };
  }
  document.getElementById("btnAtHint").onclick = () => {
    closeMenus();
    inp.value += (inp.value && !inp.value.endsWith(" ") ? " @" : "@");
    inp.focus(); updateAutocomplete();
  };
  document.getElementById("btnHashHint").onclick = () => {
    closeMenus();
    inp.value += (inp.value && !inp.value.endsWith(" ") ? " #" : "#");
    inp.focus(); updateAutocomplete();
  };

  document.querySelectorAll("#plusMenu .quick-menu-item").forEach(item => {
    item.onclick = async () => {
      closeMenus();
      const act = item.dataset.act;
      if (act === "new-project") {
        openStudioProject();
      } else if (act === "duel-ab") {
        launchDuelFromInput();
      } else if (act === "fire-test" && S.room) {
        inp.value = "¿Es útil esta app de verdad? Comparadla con la alternativa más sencilla o no usarla. Si no aporta valor, decidlo.";
        sendMessage();
      } else if (act === "attach-file") {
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
    if (S.room?.paperclip?.pending_review?.state === "rate_limited") renderReviewControls(S.room);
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
    const loading = document.getElementById("studioLoading");
    if (loading) loading.textContent = "No se pudo abrir la sala. Vuelve a abrir Dot Chat para reintentar.";
    toast("No se pudo cargar la sesión: " + (bootErr.message || "error local"), true);
  }
  connectSSE();
});
