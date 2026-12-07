"""Connect a project room to the user's personal ChatGPT Dot."""

DOT_HTML = r"""
<div class="modal-backdrop" id="modalPersonalDot">
  <section class="modal-card" role="dialog" aria-modal="true" aria-labelledby="dotTitle" aria-describedby="dotScope">
    <header class="modal-head">
      <h2 id="dotTitle">Mi Dot de ChatGPT</h2>
      <button type="button" class="modal-close" id="dotClose" aria-label="Cerrar">✕</button>
    </header>
    <div class="modal-body">
      <div class="dot-summary">
        <div class="dot-row"><strong id="dotRoom"></strong><span id="dotState" role="status"></span></div>
        <div id="dotDetail" class="work-note"></div>
      </div>
      <p id="dotScope">Tu Dot podrá consultar el estado, el equipo y los mensajes recientes de esta sala.
        Podrá comentar, pedir un debate y buscar mejoras con los permisos y el consumo configurados.</p>
      <div id="dotMode" hidden>
        <p id="dotLifetime"></p>
        <button type="button" class="btn-secondary" id="dotPersist" hidden>Mantener activo al cerrar</button>
      </div>
      <div id="dotGuide" hidden>
        <div class="field">
          <label for="dotPrompt">Copia estas instrucciones y envíaselas a tu Dot en ChatGPT.</label>
          <textarea id="dotPrompt" rows="5" readonly spellcheck="false"></textarea>
        </div>
        <div class="dot-row">
          <button type="button" class="btn-primary" id="dotCopy">Copiar instrucciones</button>
          <button type="button" class="btn-secondary" id="dotOpen">Abrir mi Dot ↗</button>
        </div>
      </div>
      <p class="work-note">El Dot necesita acceso a este PC desde la aplicación de ChatGPT.
        Otros procesos de tu usuario podrían acceder a los archivos locales del canal.
        Dot Chat no verifica la identidad del remitente ni envía mensajes
        automáticamente a ChatGPT.</p>
      <div id="dotNotice" role="status" aria-live="polite"></div>
    </div>
    <footer class="modal-foot">
      <button type="button" class="btn-secondary" id="dotRefresh">Actualizar estado</button>
      <button type="button" class="btn-primary" id="dotEnable" hidden>Activar en esta sala</button>
      <button type="button" class="btn-secondary" id="dotDisable" hidden>Desconectar</button>
    </footer>
  </section>
</div>
"""

DOT_CSS = r"""
#modalPersonalDot [hidden] { display: none !important; }
#modalPersonalDot .modal-body { font-size: 13px; line-height: 1.5; overflow-wrap: anywhere; }
#modalPersonalDot .dot-summary { background: var(--accent-soft); border-radius: 14px; padding: 12px 14px; }
#modalPersonalDot .dot-row, #modalPersonalDot .modal-foot { display: flex; flex-wrap: wrap; gap: 8px; }
#modalPersonalDot .dot-row { align-items: center; justify-content: space-between; }
#dotState { padding: 3px 9px; border-radius: 12px; font-weight: 600; font-size: 12px; background: var(--card-bg); }
#dotState[data-active="true"]::before { content: ""; display: inline-block; width: 8px; height: 8px;
  border-radius: 50%; background: #10b981; margin-right: 6px; }
#modalPersonalDot .work-note { white-space: normal; margin: 10px 0 0; }
#modalPersonalDot #dotDetail:empty { margin: 0; }
#dotMode { margin: 12px 0; }
#dotLifetime { margin: 0 0 8px; }
#dotGuide { padding: 12px 0; border-block: 1px solid var(--border); }
#dotGuide .field { margin-bottom: 8px; }
#dotGuide button { flex: 1 1 160px; }
#dotPrompt { font: 12px/1.5 ui-monospace, monospace; resize: vertical; min-height: 72px; }
#dotNotice:not(:empty) { margin-top: 10px; font-weight: 600; }
#dotNotice[data-error="true"] { padding-left: 10px; border-left: 3px solid #d97706; }
@media (max-width: 480px) {
  #modalPersonalDot .modal-foot { padding: 12px; }
  #modalPersonalDot .modal-foot button { flex: 1; padding: 8px; }
}
"""

DOT_JS = r"""
let personalDotSession = 0;
async function openPersonalDot() {
  if (!S.room) return toast("Selecciona primero un proyecto.", true);
  const roomId = S.room.id, session = ++personalDotSession, previous = document.activeElement;
  const el = id => document.getElementById(id);
  const modal = el("modalPersonalDot"), prompt = el("dotPrompt");
  let busy = false, enabled = false;
  function close() {
    if (personalDotSession !== session) return;
    ++personalDotSession;
    prompt.value = "";
    closeModal(modal.id);
    previous?.focus();
  }
  function current() {
    if (personalDotSession !== session) return false;
    if (S.room?.id === roomId) return true;
    close();
    toast("Has cambiado de sala. Abre Mi Dot en el proyecto actual.", true);
    return false;
  }
  function notice(text, error = false) {
    el("dotNotice").textContent = text;
    el("dotNotice").dataset.error = String(error);
  }
  function toggle(value) {
    busy = value;
    for (const id of ["dotRefresh", "dotEnable", "dotPersist", "dotDisable", "dotOpen", "dotCopy"])
      el(id).disabled = busy;
  }
  async function request(action) {
    if (busy || !current()) return;
    toggle(true);
    notice("");
    try {
      const result = await api("/api/dot/" + action, {room_id:roomId});
      if (!current()) return;
      if (action === "open") {
        if (!result.ok) throw new Error("No se pudo abrir ChatGPT. Visita chatgpt.com/dots.");
        notice("Pega las instrucciones en la conversación con tu Dot.");
        return;
      }
      if (typeof result.enabled !== "boolean") throw new Error("Actualiza el estado del canal.");
      enabled = result.enabled;
      const permanent = enabled && result.persistent === true;
      el("dotState").dataset.active = String(enabled);
      el("dotState").textContent = permanent ? "Canal permanente" : enabled ? "Canal activo" : "Canal inactivo";
      el("dotDetail").textContent = result.detail || "";
      el("dotGuide").hidden = el("dotMode").hidden = el("dotDisable").hidden = !enabled;
      el("dotPersist").hidden = !(enabled && result.can_persist === true && result.persistent === false);
      el("dotLifetime").textContent = permanent ?
        "Con la ventana cerrada, tu Dot puede revisar el proyecto en local y dejar notas. " +
        "También puede consultar a un especialista en segundo plano. Para debatir en grupo, abre Dot Chat. " +
        "Mantener el canal activo y hacer una inspección local " +
        "no consume API. Solo se usa la API al llamar a los agentes. «Desconectar» revoca el acceso al canal." :
        "Este canal se desactiva al cerrar Dot Chat o al pulsar «Desconectar».";
      el("dotEnable").hidden = enabled;
      prompt.value = enabled ? result.prompt || "" : "";
      if (action === "persist" && permanent) notice("Canal permanente activado. Copia las instrucciones actualizadas para tu Dot.");
    } catch (err) {
      if (current()) {
        notice(err.message, true);
        if (action !== "open") {
          el("dotState").textContent = "Estado sin confirmar";
          el("dotState").dataset.active = "false";
          el("dotEnable").hidden = el("dotGuide").hidden = el("dotMode").hidden = el("dotPersist").hidden = true;
          el("dotDetail").textContent = "";
          prompt.value = "";
        }
      }
    } finally {
      if (current()) toggle(false);
    }
  }
  el("dotCopy").onclick = async () => {
    if (busy || !current() || !enabled || !prompt.value) return;
    try {
      await navigator.clipboard.writeText(prompt.value);
      if (current()) notice("Instrucciones copiadas. Pégalas en el chat de tu Dot.");
    } catch {
      if (!current() || !prompt.value) return;
      prompt.focus();
      prompt.select();
      notice("Texto seleccionado. Usa Ctrl+C o la opción Copiar de tu dispositivo.");
    }
  };
  el("dotOpen").onclick = () => enabled && request("open");
  el("dotRefresh").onclick = () => request("status");
  el("dotEnable").onclick = () => request("enable");
  el("dotPersist").onclick = () => enabled && !el("dotPersist").hidden && request("persist");
  el("dotDisable").onclick = () => request("disable");
  el("dotClose").onclick = close;
  modal.onkeydown = event => {
    if (event.key === "Escape") close();
    if (event.key !== "Tab") return;
    const fields = [...modal.querySelectorAll("button:enabled,textarea")].filter(n => !n.closest("[hidden]"));
    const first = fields[0], last = fields[fields.length - 1];
    if (document.activeElement === (event.shiftKey ? first : last)) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  };
  el("dotRoom").textContent = S.room.name;
  el("dotState").textContent = "Consultando…";
  el("dotState").dataset.active = "false";
  el("dotGuide").hidden = el("dotEnable").hidden = el("dotDisable").hidden = true;
  el("dotMode").hidden = el("dotPersist").hidden = true;
  el("dotDetail").textContent = prompt.value = "";
  openModal(modal.id);
  el("dotClose").focus();
  await request("status");
}
"""
