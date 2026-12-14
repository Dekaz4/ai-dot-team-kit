/* Display preferences are shared across projects on this installation. */
(() => {
  const defaults = {scale: 90, chat: 16, code: 15, avatar: 42, split: 42, tests: 30};
  const bounds = {scale: [75, 125], chat: [12, 22], code: [11, 21], avatar: [24, 60],
                  split: [20, 80], tests: [10, 75]};
  const sizeLabels = {chat: "Texto del chat", code: "Texto del código", avatar: "Avatares"};
  const cacheKey = "dotchat.appearance.v1";
  const get = id => document.getElementById(id);
  const clamp = (number, [min, max]) => Math.max(min, Math.min(max, Math.round(number)));
  let values = {...defaults};
  let drag = null;
  let saving = false;
  let pending = null;

  function applyAppearance() {
    const style = document.documentElement.style;
    style.setProperty("--ui-scale", values.scale / 100);
    style.setProperty("--chat-width", values.split / 100);
    style.setProperty("--tests-height", values.tests + "%");
    get("paneSplitter")?.setAttribute("aria-valuenow", values.split);
    get("testSplitter")?.setAttribute("aria-valuenow", values.tests);
    for (const key of Object.keys(sizeLabels)) {
      style.setProperty("--" + key + "-size", values[key] + "px");
    }
    const trigger = get("appearanceButton");
    if (!trigger) return;
    get("appearancePercent").textContent = get("appearanceScale").textContent = values.scale + " %";
    trigger.setAttribute("aria-label", "Apariencia, escala " + values.scale + " %");
    get("appearanceLess").disabled = values.scale <= bounds.scale[0];
    get("appearanceMore").disabled = values.scale >= bounds.scale[1];
    for (const key of Object.keys(sizeLabels)) {
      const field = get("appearance-" + key);
      const [min, max] = bounds[key];
      field.value = values[key];
      field.style.setProperty("--progress", 100 * (values[key] - min) / (max - min) + "%");
      get("size-" + key).textContent = values[key] + " px";
      field.setAttribute("aria-valuetext", values[key] + " píxeles");
    }
    positionPanel();
  }

  window.restoreAppearance = saved => {
    if (saving || drag || !saved) return;
    for (const key of Object.keys(defaults)) {
      values[key] = Number.isFinite(saved[key]) ? clamp(saved[key], bounds[key]) : defaults[key];
    }
    applyAppearance();
  };

  // The desktop server may change ports between launches. The database is authoritative.
  async function saveAppearance() {
    pending = {...values};
    try { localStorage.setItem(cacheKey, JSON.stringify(pending)); } catch {}
    if (saving) return;
    saving = true;
    while (pending) {
      const appearance = pending;
      pending = null;
      try {
        await api("/api/prefs", {appearance});
      } catch {
        if (!pending) toast("No se pudo guardar la apariencia para la próxima sesión.", true);
      }
    }
    saving = false;
  }

  function positionPanel() {
    const panel = get("appearancePanel");
    if (!panel || panel.hidden) return;
    const rect = get("appearanceButton").getBoundingClientRect();
    const scale = values.scale / 100;
    panel.style.top = rect.bottom / scale + 10 + "px";
    const room = (window.innerWidth - rect.right) / scale - 48;
    const limit = window.innerWidth / scale - panel.offsetWidth - 12;
    panel.style.right = Math.max(12, Math.min(room, limit)) + "px";
  }

  function mountAppearance(mount) {
    const sliders = Object.entries(sizeLabels).map(([key, title]) => `
      <label class="appearance-field">
        <span>${title}</span><output id="size-${key}" for="appearance-${key}"></output>
        <input id="appearance-${key}" type="range" min="${bounds[key][0]}" max="${bounds[key][1]}" aria-label="${title}">
      </label>`).join("");
    mount.innerHTML = `
      <button id="appearanceButton" type="button" title="Apariencia" aria-controls="appearancePanel"
              aria-haspopup="dialog" aria-expanded="false">
        <svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true">
          <rect x="2" y="4" width="20" height="14" rx="2"/><path d="M12 18v3m-4 0h8"/>
        </svg>
        <span id="appearancePercent"></span>
        <svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
      </button>
      <section id="appearancePanel" role="dialog" aria-labelledby="appearanceTitle" hidden>
        <div class="appearance-heading">${icon("tune")}<h2 id="appearanceTitle">Apariencia</h2>
          <button type="button" id="appearanceClose" aria-label="Cerrar apariencia">×</button>
        </div>
        <div class="appearance-scale">
          <span>Escala de interfaz</span>
          <div class="scale-controls">
            <button type="button" id="appearanceLess" aria-label="Reducir escala">−</button>
            <output id="appearanceScale" aria-live="polite"></output>
            <button type="button" id="appearanceMore" aria-label="Ampliar escala">+</button>
          </div>
        </div>
        ${sliders}
        <footer>
          <button id="appearanceReset" type="button" title="Restablecer tamaños y paneles">${icon("retry")} Restablecer</button>
          <button id="appearanceTheme" type="button">${icon("theme")} Cambiar tema</button>
        </footer>
      </section>`;
    const trigger = get("appearanceButton");
    const panel = get("appearancePanel");
    function toggle(open, restoreFocus = false) {
      panel.hidden = !open;
      trigger.setAttribute("aria-expanded", String(open));
      if (open) {
        positionPanel();
        get("appearanceClose").focus();
      } else if (restoreFocus) {
        trigger.focus();
      }
    }
    trigger.onclick = () => toggle(panel.hidden);
    get("appearanceClose").onclick = () => toggle(false, true);
    for (const event of ["pointerdown", "focusin"]) {
      document.addEventListener(event, e => {
        if (!panel.hidden && !mount.contains(e.target)) toggle(false);
      });
    }
    window.addEventListener("resize", positionPanel);
    mount.onkeydown = event => {
      if (event.key === "Escape") toggle(false, true);
    };
    for (const key of Object.keys(sizeLabels)) {
      const field = get("appearance-" + key);
      field.oninput = () => {
        values[key] = clamp(field.valueAsNumber, bounds[key]);
        applyAppearance();
      };
      field.onchange = saveAppearance;
    }
    for (const [id, delta] of [["appearanceLess", -5], ["appearanceMore", 5]]) {
      get(id).onclick = () => {
        values.scale = clamp(values.scale + delta, bounds.scale);
        applyAppearance();
        saveAppearance();
      };
    }
    get("appearanceReset").onclick = () => {
      values = {...defaults};
      applyAppearance();
      saveAppearance();
    };
    get("appearanceTheme").onclick = () => get("btnTheme").click();
  }

  function splitterGeometry(handle) {
    if (handle.id === "testSplitter") {
      const box = get("changeWorkspace").getBoundingClientRect();
      if (!box.height) return null;
      const scale = values.scale / 100;
      return {key: "tests", length: box.height, start: box.bottom, direction: -1,
        min: Math.max(10, Math.ceil(9000 * scale / box.height)),
        max: Math.min(75, 100 - Math.ceil(9600 * scale / box.height))};
    }
    const chat = get("chatStage").getBoundingClientRect();
    const drawer = get("infoDrawer").getBoundingClientRect();
    const width = chat.width + drawer.width;
    if (!chat.width || !drawer.width) return null;
    const css = getComputedStyle(handle.parentElement);
    const scale = values.scale / 100;
    const left = parseFloat(css.getPropertyValue("--chat-min")) || 340;
    const right = parseFloat(css.getPropertyValue("--inspector-min")) || 350;
    return {key: "split", length: width, start: chat.left, direction: 1,
      min: Math.max(20, Math.ceil(left * scale * 100 / width)),
      max: Math.min(80, 100 - Math.ceil(right * scale * 100 / width))};
  }

  function splitValue(handle, geometry, value) {
    const {key, min, max} = geometry;
    values[key] = clamp(value, [min, max]);
    const vertical = key === "split";
    document.documentElement.style.setProperty(vertical ? "--chat-width" : "--tests-height",
      vertical ? values.split / 100 : values.tests + "%");
    handle.setAttribute("aria-valuenow", values[key]);
  }

  function finishDrag(event) {
    if (!drag || drag.pointerId !== event.pointerId) return;
    const {handle, geometry, initial} = drag;
    drag = null;
    handle.classList.remove("dragging");
    if (event.type === "pointercancel") splitValue(handle, geometry, initial);
    else if (initial !== values[geometry.key]) saveAppearance();
  }

  function installSplitters() {
    const selector = "#paneSplitter, #testSplitter";
    document.addEventListener("focusin", event => {
      const handle = event.target.closest(selector);
      if (!handle) return;
      const geometry = splitterGeometry(handle);
      if (!geometry || geometry.min >= geometry.max) return;
      const {key, min, max} = geometry;
      handle.setAttribute("aria-valuemin", min);
      handle.setAttribute("aria-valuemax", max);
      handle.setAttribute("aria-valuenow", clamp(values[key], [min, max]));
    });
    document.addEventListener("pointerdown", event => {
      const handle = event.target.closest(selector);
      if (!handle || event.button !== 0 || drag) return;
      const geometry = splitterGeometry(handle);
      if (!geometry || geometry.min >= geometry.max) return;
      event.preventDefault();
      handle.focus({preventScroll: true});
      handle.setPointerCapture(event.pointerId);
      handle.classList.add("dragging");
      drag = {handle, geometry, initial: values[geometry.key], pointerId: event.pointerId};
    });
    document.addEventListener("pointermove", event => {
      if (!drag || event.pointerId !== drag.pointerId) return;
      const {geometry, handle} = drag;
      const coordinate = geometry.key === "split" ? event.clientX : event.clientY;
      const position = (coordinate - geometry.start) * geometry.direction;
      splitValue(handle, geometry, 100 * position / geometry.length);
    });
    for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) {
      document.addEventListener(name, finishDrag);
    }
    document.addEventListener("keydown", event => {
      const handle = event.target.closest(selector);
      if (!handle) return;
      const geometry = splitterGeometry(handle);
      if (!geometry || geometry.min >= geometry.max) return;
      const {key, min, max} = geometry;
      const current = clamp(values[key], [min, max]);
      const step = event.shiftKey ? 5 : 1;
      const next = {Home: min, End: max, Enter: defaults[key]};
      if (key === "split") {
        next.ArrowLeft = current - step;
        next.ArrowRight = current + step;
      } else {
        next.ArrowDown = current - step;
        next.ArrowUp = current + step;
      }
      if (!Object.hasOwn(next, event.key)) return;
      event.preventDefault();
      splitValue(handle, geometry, next[event.key]);
      saveAppearance();
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    const mount = get("appearanceMount");
    if (!mount) return;
    mountAppearance(mount);
    try { window.restoreAppearance(JSON.parse(localStorage.getItem(cacheKey))); } catch {}
    applyAppearance();
    const pane = get("paneSplitter");
    pane.tabIndex = 0;
    pane.setAttribute("role", "separator");
    pane.setAttribute("aria-orientation", "vertical");
    pane.setAttribute("aria-label", "Ancho del chat");
    pane.setAttribute("aria-controls", "chatStage");
    pane.setAttribute("aria-valuenow", values.split);
    installSplitters();
  });
})();
