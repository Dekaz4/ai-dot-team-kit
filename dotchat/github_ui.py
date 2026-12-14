"""GitHub workspace dialog. The desktop backend owns all account and Git operations."""

GITHUB_HTML = r"""
<div class="modal-backdrop" id="modalGitHub">
  <section class="modal-card wide" role="dialog" aria-modal="true" aria-labelledby="ghTitle">
    <header class="modal-head">
      <h2 id="ghTitle">GitHub</h2>
      <button type="button" class="modal-close" id="ghClose" aria-label="Cerrar GitHub">✕</button>
    </header>
    <div class="modal-body" id="ghBody">
      <div class="gh-row gh-account">
        <div>
          <strong id="ghIdentity"></strong>
          <div class="work-note" id="ghDetail"></div>
        </div>
        <button class="btn-secondary" id="ghRefresh" type="button">Comprobar conexión</button>
      </div>
      <div id="ghHelp" hidden>
        <h3>Conectar desde Windows</h3>
        <p id="ghInstall" hidden>Instala <a href="https://cli.github.com/" target="_blank" rel="noopener noreferrer">GitHub CLI ↗</a> y vuelve a abrir Dot Chat.</p>
        <button type="button" class="btn-primary" id="ghLogin" hidden>Conectar con GitHub</button>
        <div id="ghManual">
          <p>En PowerShell, ejecuta este comando y autoriza la cuenta en tu navegador.</p>
          <code>gh auth login --hostname github.com --web --git-protocol https</code>
        </div>
        <p>Al terminar, pulsa «Comprobar conexión». Tus credenciales se gestionan desde GitHub CLI.</p>
      </div>
      <nav id="ghViews" aria-label="Secciones de GitHub" hidden>
        <button type="button" id="ghBrowse" aria-controls="ghContents">Repositorios</button>
        <button type="button" id="ghCurrent" aria-controls="ghContents">Proyecto de esta sala</button>
      </nav>
      <div id="ghStatus" role="status" aria-live="polite" tabindex="-1"></div>
      <section id="ghTeamPushPanel" class="gh-commit" hidden aria-label="Push del equipo"></section>
      <div id="ghContents"></div>
    </div>
  </section>
</div>
"""

GITHUB_CSS = r"""
#modalGitHub [hidden] { display: none !important; }
#modalGitHub .modal-body { font-size: 13px; line-height: 1.5; overflow-wrap: anywhere; }
#modalGitHub h3 { font-size: 15px; margin: 0 0 6px; }
#modalGitHub a { color: inherit; text-decoration: underline; text-underline-offset: 3px; }
#modalGitHub .gh-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
#modalGitHub .gh-row > div { min-width: 0; flex: 1 1 220px; }
#modalGitHub .gh-account { margin-bottom: 16px; }
#modalGitHub .work-note { margin: 3px 0; }
#modalGitHub .field { margin: 14px 0; }
#modalGitHub code { font-size: 12px; padding: 2px 6px; background: var(--input-bg); border-radius: 5px; }
#ghHelp code { display: block; padding: 12px; user-select: all; }
#ghViews { display: flex; gap: 4px; background: var(--input-bg); padding: 4px; border-radius: 14px; margin-bottom: 15px; }
#ghViews button { color: var(--muted); flex: 1; font-size: 13px; font-weight: 600; background: none; border: 0; border-radius: 11px; padding: 9px; cursor: pointer; }
#ghViews [aria-pressed="true"] { color: var(--ink); background: var(--card-bg); box-shadow: var(--shadow-bubble); }
#ghStatus:not(:empty) { background: var(--accent-soft); margin: 10px 0; padding: 10px 12px; border-radius: 11px; }
#ghStatus[data-error="true"] { border-left: 3px solid #d97706; }
#ghContents .gh-repo { padding: 13px 0; border-bottom: 1px solid var(--border); }
#ghContents .gh-repo:first-child { padding-top: 4px; }
#ghContents .gh-visibility { display: inline-block; margin-left: 6px; font-weight: 600; font-size: 11px; padding: 2px 7px; background: var(--accent-soft); border-radius: 9px; }
#ghContents .gh-actions { margin-top: 14px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
#modalGitHub .gh-commit { border: 1px solid var(--border); border-radius: 14px; padding: 13px; }
#modalGitHub .gh-commit p { margin: 8px 0 0; }
#ghTeamPushPanel { margin-bottom: 12px; background: var(--input-bg); }
#ghTeamPushPanel > button { margin-top: 8px; }
#ghFiles { margin: 12px 0; }
#ghFiles summary { cursor: pointer; font-weight: 600; padding: 5px 0; }
#ghFileList { max-height: 25vh; overflow-y: auto; padding: 3px; }
#ghFileList button { display: block; width: 100%; text-align: left; background: none; color: inherit; border: 0; border-radius: 8px; padding: 8px; font: 12px/1.5 monospace; cursor: pointer; overflow-wrap: anywhere; }
#ghFileList button:is(:hover,:focus-visible) { background: var(--accent-soft); }
#ghContents .gh-scroll { max-height: 38vh; overflow-y: auto; padding: 4px; }
@media (max-width: 520px) {
  #modalGitHub .gh-row > div { flex-basis: 100%; }
  #modalGitHub .gh-row > button, #modalGitHub .gh-actions > button { flex: 1; }
  #ghContents .gh-scroll { max-height: none; overflow-y: visible; }
}
"""

GITHUB_JS = r"""
async function openGitHub(initialView = "auto") {
  const el = id => document.getElementById(id);
  const modal = el("modalGitHub"), content = el("ghContents"), status = el("ghStatus");
  const opener = document.activeElement, roomId = S.room?.id ?? null;
  let account, project, teamPush, busy = false, writing = false, closed = false, query = "", page = 1;
  const pushPanel = el("ghTeamPushPanel");
  const message = (text, error = false) => {
    status.textContent = text;
    status.dataset.error = String(error);
  };
  function close() {
    if (closed || writing) return;
    closed = true;
    closeModal("modalGitHub");
    opener?.focus();
  }
  modal.onclick = event => { if (event.target === modal) close(); };
  modal.onkeydown = event => {
    if (event.key === "Escape") { event.preventDefault(); close(); return; }
    if (event.key !== "Tab") return;
    if (writing) { event.preventDefault(); return; }
    const links = [...modal.querySelectorAll("button:enabled,input:enabled,textarea:enabled,a[href],summary")]
      .filter(node => node.getClientRects().length);
    const first = links[0], last = links.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  };
  el("ghClose").onclick = close;
  function wait(on, write = false) {
    busy = on;
    writing = on && write;
    el("ghClose").disabled = writing;
    el("ghLogin").disabled = el("ghRefresh").disabled = el("ghBrowse").disabled = el("ghCurrent").disabled = on;
    content.inert = on;
    pushPanel.inert = on;
    content.setAttribute("aria-busy", String(on));
  }
  async function request(path, body, notice, write = false) {
    if (closed || busy) return;
    if ((S.room?.id ?? null) !== roomId) {
      message("La sala ha cambiado. Cierra GitHub y vuelve a abrirlo desde la sala que quieres usar.", true);
      return;
    }
    wait(true, write);
    message(notice);
    (write ? status : el("ghClose")).focus();
    try {
      const data = await api(path, body);
      if (closed) return;
      message("");
      return data;
    } catch (err) {
      if (!closed) message(err.message, true);
    } finally {
      if (!closed) wait(false);
    }
  }
  function repoLink(repo, label, branch = "") {
    if (!/^[\w.-]+\/[\w.-]+$/.test(repo) || repo.split("/").some(n => n === "." || n === "..")) return esc(label);
    const path = branch ? "/tree/" + branch.split("/").map(encodeURIComponent).join("/") : "";
    return `<a href="https://github.com/${esc(repo + path)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`;
  }
  function repoInfo(r) {
    return `<strong>${repoLink(r.repo, r.repo)}</strong><span class="gh-visibility">${r.private ? "Privado" : "Público"}</span>
      <div class="work-note">${r.can_push ? "Lectura y escritura" : "Solo lectura"}${r.default_branch ? " · Rama predeterminada " + esc(r.default_branch) : ""}</div>`;
  }
  function selectView(browse) {
    message("");
    el("ghBrowse").setAttribute("aria-pressed", String(browse));
    el("ghCurrent").setAttribute("aria-pressed", String(!browse));
    el("ghBody").scrollTop = 0;
    pushPanel.hidden = browse;
  }
  function showTeamPush() {
    const enabled = !!teamPush?.enabled;
    pushPanel.hidden = !S.room;
    if (pushPanel.hidden) return;
    const matching = enabled && teamPush.repo === project?.repo && teamPush.login === account.login;
    const last = teamPush?.last;
    const integrated = (S.room?.paperclip?.version_timeline || []).filter(item => item.origin === "history").at(-1);
    const confirmedMerge = last?.merge?.merged && last.merge.target_sha;
    const block = enabled ? '' : !account.connected ? 'Conecta GitHub para activar este permiso.' :
      !project?.repo ? 'Esta sala es local. Usa «Explorar repositorios» para vincular una copia de GitHub.' :
      !project.can_push ? 'Tu cuenta no tiene permiso de escritura en este repositorio.' : '';
    pushPanel.innerHTML = `<h3>Push del equipo</h3>
      <p>Los agentes que implementan pueden publicar sus entregas al terminar la revisión. Dot Chat sube el commit aprobado a una rama <code>dotchat/entrega-…</code>.</p>
      ${enabled ? `<p class="work-note">Permitido en ${esc(teamPush.repo)} con @${esc(teamPush.login)}${matching ? '' : ' · la conexión actual es distinta o no está disponible'}.</p>` : ''}
      ${block ? `<p class="work-note">${esc(block)}</p>` : ''}
      ${integrated ? `<p>Integración local confirmada: <code>${esc(integrated.sha.slice(0,12))}</code></p>` : ''}
      ${last ? `<p>Entrega de la última publicación: <code>${esc(last.sha?.slice(0,12))}</code></p>` : ''}
      ${last?.ok ? `<p>Rama remota confirmada: ${repoLink(last.repo, last.branch, last.branch)}</p>` : last ? `<p class="work-note">Rama remota pendiente de confirmar: ${esc(last.detail)}</p>` : ''}
      ${last?.merge ? `<p>${last.merge.merged && last.merge.target_sha ? 'Fusión confirmada en ' + repoLink(last.repo, last.merge.target_branch, last.merge.target_branch) : esc(last.merge.detail || 'Falta verificar la rama de destino.')} ${Number.isSafeInteger(last.merge.number) ?
        `<a href="https://github.com/${esc(last.repo)}/pull/${last.merge.number}" target="_blank" rel="noopener noreferrer">Abrir PR #${last.merge.number} ↗</a>` : ''}</p>` : ''}
      <button class="btn-secondary" id="ghAllowTeamPush" type="button" ${!enabled && !project?.can_push ? 'disabled' : ''}>${enabled ? 'Revocar push del equipo' : 'Permitir push al equipo'}</button>
      ${enabled ? `<button class="btn-secondary" id="ghTeamMerge" type="button" ${!teamPush.merge && !matching ? 'disabled' : ''}>${teamPush.merge ? 'Revocar merge del equipo' : 'Permitir merge al equipo'}</button>
      ${matching && teamPush.merge && last?.ok && last.grant_id && !confirmedMerge ? '<button class="btn-secondary" id="ghRetryTeamMerge" type="button">Comprobar y hacer merge</button>' : ''}
      <p class="work-note">El merge del equipo integra las entregas revisadas mediante PR si GitHub permite unirlas.</p>` : ''}`;
    if (enabled) el("ghTeamMerge").onclick = async () => {
      const next = await request("/api/github/team-merge", {room_id:roomId, enabled:!teamPush.merge}, "Guardando permiso de merge…", true);
      if (!next) return;
      teamPush.merge = next.merge;
      showTeamPush();
      message(next.merge ? "Merge del equipo activado en este repositorio." : "Merge del equipo revocado.");
      el("ghTeamMerge").focus();
    };
    if (matching && teamPush.merge && last?.ok && last.grant_id && !confirmedMerge) el("ghRetryTeamMerge").onclick = async () => {
      const next = await request("/api/github/retry-merge", {room_id:roomId, sha:last.sha}, "Comprobando el pull request…", true);
      if (!next) return;
      last.merge = next.merge;
      showTeamPush();
      message(next.merge.merged ? "Entrega integrada en GitHub." : next.merge.detail);
    };
    el("ghAllowTeamPush").onclick = async () => {
      const next = await request("/api/github/team-push", {room_id:roomId, enabled:!enabled, repo:project?.repo,
        login:account.login}, enabled ? "Revocando permiso…" : "Comprobando permiso de escritura…", true);
      if (!next) return;
      teamPush = {...teamPush, enabled:next.enabled, merge:false, ...(next.enabled ? {repo:project.repo, login:account.login} : {})};
      showTeamPush();
      message(next.enabled ? "Los agentes que implementan ya tienen permiso de push en este proyecto." : "Se ha revocado el permiso de push del equipo.");
      el("ghAllowTeamPush").focus();
    };
  }
  function selectRepo(repo) {
    message("");
    content.innerHTML = `<div class="gh-commit">${repoInfo(repo)}
      <p>El equipo podrá leer y editar la copia local en su sala. Si ya clonaste este repositorio con Dot Chat, se reutilizará la copia que tienes en este equipo.</p>
      <p>El historial local pendiente solo se enviará a GitHub cuando pulses «Publicar en una rama nueva».</p></div>
      <div class="field"><label for="ghGoal">Objetivo del equipo (opcional)</label>
      <textarea id="ghGoal" rows="3" maxlength="1600" placeholder="¿Qué quieres que revise o mejore el equipo?"></textarea></div>
      <div class="gh-actions"><button class="btn-primary" id="ghClone" type="button">Clonar y abrir sala</button>
      <button class="btn-secondary" id="ghBack" type="button">Volver a la lista</button></div>`;
    el("ghGoal").focus();
    el("ghBack").onclick = () => browse(query, page);
    el("ghClone").onclick = async () => {
      const data = await request("/api/github/clone", {
        repo: repo.repo, objective: el("ghGoal").value.trim(), login: account.login
      }, "Clonando el repositorio y preparando la sala…", true);
      if (!data) return;
      close();
      S.rooms = data.rooms;
      if ((S.room?.id ?? null) !== roomId) {
        renderSidebar();
        toast(`Nueva sala para ${repo.repo}.`);
        return;
      }
      S.room = data.active_room;
      S.roster = data.roster;
      S.catalog_profiles = data.catalog_profiles;
      S.replyTo = null;
      S.teamView = "project";
      S.detailView = "team";
      el("projectSidebar").classList.remove("show-list");
      updateReplyBanner();
      renderSidebar();
      renderRoom(true);
      toast(`Ya puedes trabajar en la copia local de ${repo.repo}.`);
    };
  }
  async function browse(term = "", number = 1) {
    if (busy) return;
    selectView(true);
    query = term.trim();
    page = number;
    content.innerHTML = `<form id="ghSearch" class="field"><label for="ghQuery">Buscar entre tus repositorios públicos y privados</label>
      <div class="gh-row"><div><input type="search" id="ghQuery" value="${esc(query)}" maxlength="240" autocomplete="off"
        placeholder="Nombre, descripción, propietario/repo o URL de GitHub"></div>
        <button class="btn-secondary" type="submit">Buscar</button></div></form><div id="ghList"></div>`;
    el("ghSearch").onsubmit = event => { event.preventDefault(); return browse(el("ghQuery").value); };
    const data = await request("/api/github/repos", {query, page}, "Buscando repositorios…");
    if (!data) return;
    const repos = data.repos;
    el("ghList").innerHTML = `<div class="gh-scroll">${repos.map((r, i) => `
      <div class="gh-row gh-repo"><div>${repoInfo(r)}
      ${r.description ? `<div>${esc(r.description)}</div>` : ""}</div>
      <button type="button" class="btn-secondary" id="ghSelect${i}" aria-label="Elegir ${esc(r.repo)}">Elegir</button></div>`).join("") ||
      `<p>${data.has_more ? "Sin coincidencias en esta página. Prueba con la siguiente." : "Sin resultados. Prueba con el nombre completo o la URL de GitHub."}</p>`}</div>
      <div class="gh-actions" ${page === 1 && !data.has_more ? "hidden" : ""}>
        <button type="button" class="btn-secondary" id="ghPrev" ${page <= 1 ? "disabled" : ""}>Anterior</button>
        <span>Página ${page}</span>
        <button type="button" class="btn-secondary" id="ghNext" ${data.has_more ? "" : "disabled"}>Siguiente</button></div>`;
    repos.forEach((r, i) => { el(`ghSelect${i}`).onclick = () => selectRepo(r); });
    el("ghPrev").onclick = () => browse(query, page - 1);
    el("ghNext").onclick = () => browse(query, page + 1);
    el("ghQuery").focus();
  }
  function publicationBlock() {
    const r = S.room;
    if (!r || r.id !== roomId || (project.login && project.login !== account.login))
      return "Ha cambiado la sala o la cuenta. Vuelve a abrir GitHub.";
    if (!project.can_push) return project.detail || "Tu cuenta no tiene permiso de escritura en este repositorio.";
    if (!project.sha || !project.branch) return "Se necesita una rama local con al menos un commit.";
    if (r.kit_status?.target && r.kit_status.target !== project.branch)
      return `Selecciona la rama local del proyecto (${r.kit_status.target}) y pulsa «Comprobar conexión».`;
    if (project.dirty) return "Hay cambios sin confirmar. Guarda los cambios en un commit y pulsa «Comprobar conexión».";
    if (S.workBusy || searchUnavailable(r) || r.automation?.active)
      return "Resuelve la tarea o la pausa de la sala y pulsa «Comprobar conexión».";
    return "";
  }
  function current() {
    selectView(false);
    showTeamPush();
    const files = S.room?.id === roomId ? S.room.files || [] : [];
    const filePanel = files.length ? `<details id="ghFiles">
      <summary>Archivos de texto disponibles (${files.length})</summary>
      <div class="field"><label for="ghFileQuery">Filtrar por nombre o ruta</label>
      <input id="ghFileQuery" type="search" autocomplete="off" placeholder="Por ejemplo README o src/"></div>
      <div id="ghFileList"></div></details>` : "";
    function bindFiles() {
      if (!files.length) return;
      const filter = el("ghFileQuery"), list = el("ghFileList");
      filter.oninput = () => {
        const term = filter.value.trim().toLowerCase();
        const matches = files.filter(file => file.path.toLowerCase().includes(term));
        list.innerHTML = matches.map((file, i) =>
          `<button type="button" id="ghFile${i}">${esc(file.path)}</button>`).join("") || "Sin coincidencias.";
        matches.forEach((file, i) => {
          el(`ghFile${i}`).onclick = () => {
            if (closed || busy) return;
            if (S.room?.id !== roomId) return message("La sala ha cambiado. Vuelve a abrir GitHub.", true);
            close();
            return openRepoFile(file.path);
          };
        });
      };
      filter.oninput();
    }
    if (!project?.repo) {
      content.innerHTML = `<p>${esc(project?.detail || "Esta sala no tiene un repositorio de GitHub vinculado.")}</p>
        ${filePanel}
        <button class="btn-secondary" id="ghChoose" type="button">Explorar repositorios</button>`;
      bindFiles();
      el("ghChoose").onclick = () => browse();
      return;
    }
    const block = publicationBlock();
    content.innerHTML = `<div class="gh-commit">${repoInfo(project)}
      <p>Rama local <code>${esc(project.branch || "Sin rama")}</code> · Commit <code title="${esc(project.sha)}">${esc(project.sha?.slice(0, 12) || "Sin commit")}</code></p>
      <p>${project.dirty ? "Cambios locales pendientes" : "Copia local sin cambios pendientes"}</p></div>
      ${filePanel}
      <p>El equipo lee y edita la copia local. Al publicar se subirán el commit mostrado y los anteriores pendientes a una rama nueva, sin modificar la rama principal.</p>
      ${block ? `<p class="work-note">${esc(block)}</p>` :
      `<div class="field"><label for="ghBranch">Nueva rama en GitHub</label>
        <input id="ghBranch" maxlength="200" spellcheck="false" autocomplete="off" value="${esc(project.suggested_branch)}"></div>
        <button type="button" id="ghPublish" class="btn-primary">Publicar en una rama nueva</button>`}`;
    bindFiles();
    if (block) return;
    el("ghPublish").onclick = async () => {
      const reason = publicationBlock();
      if (reason) { message(reason, true); return; }
      const branch = el("ghBranch").value.trim();
      if (!/^[A-Za-z0-9][A-Za-z0-9_./-]{0,199}$/.test(branch) || /^(main|master|team-state|chat\/.*)$/i.test(branch)
          || [project.default_branch, project.branch].includes(branch)) {
        message("Escribe un nombre para una rama nueva, por ejemplo dotchat/mejora.", true);
        el("ghBranch").focus();
        return;
      }
      const data = await request("/api/github/publish", {
        room_id: roomId, repo: project.repo, sha: project.sha, branch, login: account.login, source_branch: project.branch
      }, "Publicando el commit en GitHub…", true);
      if (!data) return;
      message(`Rama ${data.branch} publicada.`);
      content.innerHTML = `<div class="gh-commit">${repoInfo(project)}
        <p>Commit <code>${esc(data.sha.slice(0, 12))}</code> · ${repoLink(project.repo, "Abrir rama en GitHub", data.branch)}</p></div>`;
    };
  }
  async function refresh() {
    if (busy) return;
    el("ghViews").hidden = el("ghHelp").hidden = true;
    pushPanel.hidden = true;
    el("ghIdentity").textContent = "GitHub CLI";
    el("ghDetail").textContent = "";
    content.innerHTML = "";
    const data = await request("/api/github/status", {room_id: roomId}, "Comprobando la conexión…");
    if (!data) return;
    ({account, project, team_push:teamPush} = data);
    const connected = !!(account.connected && account.login);
    el("ghIdentity").textContent = connected ? `@${account.login}` : "GitHub sin conectar";
    el("ghDetail").textContent = account.detail || (connected ? "Cuenta conectada desde este equipo" : "");
    el("ghInstall").hidden = account.installed !== false;
    el("ghLogin").hidden = connected || !account.can_login;
    el("ghManual").hidden = !!account.can_login;
    el("ghHelp").hidden = connected;
    el("ghViews").hidden = !connected;
    if (connected) return initialView === "browse" ? browse() :
      initialView === "current" || project?.repo || project?.detail ? current() : browse();
    if (initialView !== "browse") showTeamPush();
  }
  el("ghLogin").onclick = async () => {
    if (!account?.can_login || account.connected || busy) return;
    const result = await request("/api/github/login", {}, "Abriendo GitHub CLI…", true);
    if (closed) return;
    if (result?.ok) {
      el("ghLogin").hidden = true;
      message("Sigue las instrucciones de GitHub CLI en la ventana que se ha abierto. Al terminar, pulsa «Comprobar conexión».");
    } else {
      el("ghManual").hidden = false;
    }
  };
  el("ghRefresh").onclick = refresh;
  el("ghBrowse").onclick = () => browse();
  el("ghCurrent").onclick = current;
  openModal("modalGitHub");
  el("ghClose").focus();
  await refresh();
}
"""
