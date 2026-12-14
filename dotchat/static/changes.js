/* Read-only changes for one room and one Git revision. */
const changeElement = id => document.getElementById(id);

function changeStats(diff, path = "") {
  let added = 0, removed = 0;
  let matching = true, inHunk = false;
  for (const line of (diff || "").split("\n")) {
    if (line.startsWith("diff --git ")) {
      inHunk = false;
    } else if (!inHunk && line.startsWith("--- a/")) {
      matching = !path || line.slice(6).trimEnd() === path;
    } else if (!inHunk && line.startsWith("+++ b/")) {
      matching = !path || line.slice(6).trimEnd() === path;
    } else if (line.startsWith("@@ ")) {
      inHunk = true;
    } else if (matching && inHunk) {
      if (line.startsWith("+")) added++;
      if (line.startsWith("-")) removed++;
    }
  }
  return {added, removed};
}

function changeLines(text, diff) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  if (lines.at(-1) === "") lines.pop();
  if (!diff) return lines.map((code, index) => ({code, number: index + 1, sign: ""}));

  let previous, current;
  const rows = [];
  for (const line of lines) {
    const hunk = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
    if (hunk) {
      previous = Number(hunk[1]);
      current = Number(hunk[2]);
      if (rows.length || current > 1) rows.push({code: line, number: "", sign: "@"});
      continue;
    }
    if (current === undefined || !/^[ +\-]/.test(line)) continue;
    const sign = line[0];
    const number = sign === "-" ? previous : current;
    if (sign !== "-") current++;
    if (sign !== "+") previous++;
    rows.push({code: line.slice(1), number, sign});
  }
  return rows;
}

// Tokenize raw text, then escape every token before adding our own markup.
function changeSyntax(line) {
  if (line.length > 2000) return esc(line);
  const tokens = /\/\/.*|#.*|"[^"\\]*(?:\\.[^"\\]*)*"|'[^'\\]*(?:\\.[^'\\]*)*'|`[^`]*`|\b(?:async|await|function|const|let|var|def|from|import|class|export|return|if|else|elif|for|in|of|try|except|catch|new|throw|while|true|false|null|None|True|False)\b|\b[A-Za-z_$][\w$]*(?=\s*\()|\b\d+(?:\.\d+)?\b/g;
  let html = "", cursor = 0;
  for (const match of line.matchAll(tokens)) {
    const part = match[0];
    let tone = "keyword";
    if (/^(?:\/\/|#)/.test(part)) tone = "comment";
    else if (/^["'`]/.test(part)) tone = "string";
    else if (/^\d/.test(part)) tone = "number";
    else if (/^\s*\(/.test(line.slice(match.index + part.length))) tone = "call";
    html += esc(line.slice(cursor, match.index)) + `<span class="syntax-${tone}">${esc(part)}</span>`;
    cursor = match.index + part.length;
  }
  return html + esc(line.slice(cursor));
}

function changeLineHtml({code, number, sign}) {
  const style = {"+": "insert", "-": "delete", "@": "range"}[sign] || "context";
  const content = sign === "@" ? esc(code) : changeSyntax(code);
  return `<div class="change-line ${style}"><span class="change-number" aria-hidden="true">${number}</span>` +
    `<span class="change-sign">${sign === "@" ? "" : sign}</span><code>${content}</code></div>`;
}

function displayChangeCode(data, showDiff) {
  const editor = changeElement("changeCode");
  const button = changeElement("toggleChangeMode");
  button.hidden = !data.diff || data.content == null || /^\+\+\+ \/dev\/null$/m.test(data.diff);
  button.textContent = showDiff ? "Archivo" : "Diferencias";
  button.title = showDiff ? "Ver el archivo completo" : "Ver los cambios";
  button.onclick = () => displayChangeCode(data, !showDiff);

  const rows = changeLines(showDiff ? data.diff : data.content || "", showDiff);
  const notes = [];
  if (data.detail) notes.push(data.detail);
  if (data.truncated && showDiff) notes.push("El cambio es demasiado extenso. Se muestra una parte.");
  if (!rows.length && !notes.length) {
    notes.push(data.path ? "Este archivo está vacío." : "Esta versión todavía no tiene archivos de texto disponibles.");
  }
  const lines = changeElement("changeLines");
  lines.innerHTML = notes.map(note => `<p class="change-note">${esc(note)}</p>`).join("");
  editor.scrollTop = editor.scrollLeft = 0;
  const more = changeElement("moreChangeLines");
  // A file full of short lines can be large enough to stall rendering on every room change.
  let start = 0;
  const append = () => {
    const batch = rows.slice(start, start + 500);
    lines.insertAdjacentHTML("beforeend", batch.map(changeLineHtml).join(""));
    start += batch.length;
    more.hidden = start >= rows.length;
  };
  more.onclick = append;
  append();
}

function changesTestSummary(tests) {
  if (!tests.length) {
    return `<h3>${icon("shield")} Pruebas</h3><p class="change-note">Aún no hay pruebas registradas para esta versión.</p>`;
  }
  const passed = tests.filter(t => t.status === "passed").length;
  const status = tests.some(t => t.status === "failed") ? "failed" : passed === tests.length ? "passed" : "unknown";
  const icons = {passed: "check", failed: "cross", unknown: "clock"};
  const labels = {passed: "Superada", failed: "Fallida", unknown: "Sin confirmar"};
  const tone = t => Object.hasOwn(icons, t.status) ? t.status : "unknown";
  const count = status === "unknown" && passed === 0 ? "Sin confirmar" : `${passed} de ${tests.length}`;
  return `<h3 class="${status}">${icon(icons[status])} Pruebas <span>${count}</span></h3>
    <div class="test-track" aria-hidden="true">${tests.map(t => `<i class="${tone(t)}"></i>`).join("")}</div>
    <ul>${tests.map(t => {
      const elapsed = Number.isFinite(t.duration_ms) ? `<small>${t.duration_ms} ms</small>` : "";
      const name = esc(t.name);
      const label = t.detail && t.detail !== t.name
        ? `<details><summary>${name}</summary><p>${esc(t.detail)}</p></details>` : `<span>${name}</span>`;
      return `<li class="${tone(t)}"><span role="img" aria-label="${labels[tone(t)]}" title="${labels[tone(t)]}">${icon(icons[tone(t)])}</span>${label}${elapsed}</li>`;
    }).join("")}</ul>`;
}

function showChangeCommit(data) {
  changeElement("viewerTitle").textContent = `Commit ${data.sha.slice(0, 10)}`;
  const changed = data.files.filter(f => f.changed).map(f => f.path);
  const lines = [data.title, data.sha];
  if (data.base) lines.push(`Base · ${data.base}`);
  if (data.reviewer) lines.push(`Revisión · ${data.reviewer}`);
  if (changed.length) lines.push("", "Archivos modificados", ...changed);
  changeElement("viewerContent").textContent = lines.join("\n");
  openModal("modalViewer");
}

function changeFileSelect(files, path) {
  const group = (name, list) => list.length ? `<optgroup label="${name}">${list.map(f =>
    `<option value="${esc(f.path)}"${f.path === path ? " selected" : ""}>${esc(f.path)}</option>`
  ).join("")}</optgroup>` : "";
  const prompt = files.length && !path ? '<option value="" selected disabled>Elige un archivo</option>' : "";
  return prompt + group("Cambios", files.filter(f => f.changed)) + group("Proyecto", files.filter(f => !f.changed));
}

function paintChanges(state, data) {
  const root = changeElement("detailsChanges");
  const {path, files, tests, sha, reviewer} = data;
  const changed = files.filter(f => f.changed);
  const ordered = [...changed, ...files.filter(f => !f.changed)];
  const position = ordered.findIndex(file => file.path === path);
  const {added, removed} = changeStats(data.diff);
  const ext = path?.match(/\.([a-z0-9]{1,4})$/i)?.[1]?.toUpperCase();
  const version = sha ? sha.slice(0, 8) : "";
  const summary = changed.length === 1 ? "1 archivo modificado" : `${changed.length} archivos modificados`;
  const revisionLabel = state.pin ? "Historial" : data.origin === "delivery" ? "Entrega" : "Commit";
  const testsHeight = parseFloat(document.documentElement?.style.getPropertyValue("--tests-height")) || 30;
  root.innerHTML = `<div class="changes-header">
      <span class="change-ext" data-ext="${esc(ext)}">${ext || icon("file")}</span>
      <select id="changeFile" aria-label="Archivo de la versión" title="${esc(path)}" ${files.length ? "" : "disabled"}>
        ${changeFileSelect(files, path) || "<option>Sin archivos</option>"}
      </select>
      ${data.diff && !data.truncated ? `<span class="change-counts"><b>+${added}</b><b>-${removed}</b></span>` : ""}
      <button id="toggleChangeMode" type="button" class="change-action"></button>
      <button id="previousChangeFile" type="button" title="Archivo anterior" aria-label="Archivo anterior" ${position <= 0 ? "disabled" : ""}>‹</button>
      <button id="nextChangeFile" type="button" title="Archivo siguiente" aria-label="Archivo siguiente" ${position < 0 || position >= files.length - 1 ? "disabled" : ""}>›</button>
    </div>
    <div id="changeWorkspace">
      <div id="changeCode" tabindex="0" role="region" aria-label="Código de ${esc(path || "la versión")}">
        <div id="changeLines"></div>
        <button id="moreChangeLines" type="button" class="change-action" hidden>Mostrar más líneas</button>
      </div>
      <div id="testSplitter" tabindex="0" role="separator" aria-controls="changeTests" aria-orientation="horizontal" aria-label="Altura de pruebas"
           aria-valuemin="10" aria-valuemax="75" aria-valuenow="${testsHeight}"></div>
      <section id="changeTests" aria-label="Pruebas de esta versión">${changesTestSummary(tests || [])}</section>
    </div>
    <footer class="changes-footer">
      <span title="${esc(summary)}">${icon("branch")} ${esc(summary)}</span>
      ${reviewer ? `<span class="change-reviewer">${icon("check")} Revisado por ${esc(reviewer)}</span>` : ""}
      ${state.pin ? '<button id="latestChanges" class="change-action" type="button">Volver a actual</button>' : ""}
      <button id="seeCommit" type="button" class="change-action" aria-label="Ver commit ${esc(version)}" title="${esc(data.title)}" ${sha ? "" : "disabled"}>
        ${revisionLabel} ${esc(version)} ↗
      </button>
    </footer>`;

  const selectFile = file => loadChanges(S.room, file, state.pin);
  const selector = changeElement("changeFile");
  selector.onchange = () => selectFile(selector.value);
  changeElement("previousChangeFile").onclick = () => selectFile(ordered[position - 1].path);
  changeElement("nextChangeFile").onclick = () => selectFile(ordered[position + 1].path);
  if (state.pin) changeElement("latestChanges").onclick = () => loadChanges(S.room);
  changeElement("seeCommit").onclick = () => showChangeCommit(data);
  displayChangeCode(data, Boolean(data.diff));
}

function changeRevision(room) {
  const task = room.paperclip?.active_execution;
  return [room.id, room.review_target?.revision, task?.head_sha, task?.approved_sha, task?.delivery_event,
    room.paperclip?.last_delivery?.sha, room.studio_project?.sha, room.studio_project?.status].join("|");
}

async function loadChanges(room, path = "", pin = "") {
  const state = S.changes = {room: room.id, revision: changeRevision(room), pin};
  const query = new URLSearchParams({room_id: room.id});
  if (path) query.set("path", path);
  if (pin) query.set("pin_sha", pin);
  const root = changeElement("detailsChanges");
  const active = () => S.room?.id === room.id && S.changes === state;
  root.innerHTML = '<p class="change-note" role="status">Cargando cambios…</p>';
  try {
    const data = await api(`/api/changes?${query}`);
    if (!active()) return;
    if (pin && pin !== data.sha) throw new Error("La versión recibida es distinta de la seleccionada.");
    paintChanges(state, data);
  } catch (error) {
    if (!active()) return;
    root.innerHTML = `<div class="change-note" role="status"><p>${esc(error.message)}</p>
      <button type="button" id="retryChanges" class="change-action">Reintentar</button>
      <button type="button" id="resetChanges" class="change-action">Ver versión actual</button></div>`;
    changeElement("retryChanges").onclick = () => loadChanges(S.room, path, pin);
    changeElement("resetChanges").onclick = () => loadChanges(S.room);
  } finally {
    // The drawer can be hidden when the user leaves this room mid-request.
    if (S.changes === state && S.room?.id !== room.id) S.changes = null;
  }
}

function renderChanges(room) {
  if (!room) {
    S.changes = null;
    changeElement("detailsChanges").innerHTML = "";
    return;
  }
  // Live deltas must leave a selected file, its scroll position and a historical pin intact.
  if (S.changes?.room === room.id && (S.changes.pin || S.changes.revision === changeRevision(room))) return;
  return loadChanges(room);
}

function openChangeFile(path, sha = "") {
  if (!S.room) return;
  const pending = loadChanges(S.room, path, sha);
  setDetailView("changes");
  return pending;
}
