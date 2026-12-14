// This bootstrap runs before the candidate in a sandboxed frame with an opaque origin.
function sampleControls(options, nonce) {
  document.currentScript.remove();
  let time = 0, sequence = 0, seed = 25, geometry = [], labels = [], error = "";
  const queue = new Map();
  const send = parent.postMessage.bind(parent);
  addEventListener("error", event => { error = event.message || "Error JavaScript"; });
  window.requestAnimationFrame = fn => { queue.set(++sequence, fn); return sequence; };
  window.cancelAnimationFrame = id => queue.delete(id);
  Object.defineProperty(performance, "now", {value: () => time});
  Date.now = () => 1700000000000 + time;
  Math.random = () => ((seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296);

  const proto = CanvasRenderingContext2D.prototype;
  const fillText = proto.fillText;
  proto.fillText = function(label, ...args) {
    if (labels.length < 50) labels.push(String(label).slice(0,120));
    return fillText.call(this, label, ...args);
  };
  for (const name of ["fillRect", "strokeRect", "drawImage", "arc", "ellipse", "moveTo", "lineTo"]) {
    const draw = proto[name];
    proto[name] = function(...args) {
      const offset = name === "drawImage" ? (args.length === 9 ? 5 : 1) : 0;
      const m = this.getTransform();
      const x = m.a * args[offset] + m.c * args[offset + 1] + m.e;
      const y = m.b * args[offset] + m.d * args[offset + 1] + m.f;
      if (geometry.length < 2048) geometry.push({name, x, y, paint:String(this.fillStyle)});
      return draw.apply(this, args);
    };
  }
  function frame() {
    time += 1000 / options.fps;
    geometry = [];
    labels = [];
    const pending = Array.from(queue.values());
    queue.clear();
    for (const callback of pending) callback(time);
    if (error) throw Error(error);
    return geometry;
  }
  function key(type, key, code) {
    const target = document.activeElement || document.body;
    target.dispatchEvent(new KeyboardEvent(type, {key, code, bubbles: true, cancelable: true}));
  }
  function pixels(visible = false) {
    const original = document.querySelector("canvas");
    if (!original) throw Error("Falta el canvas.");
    const sample = document.createElement("canvas");
    sample.width = 120; sample.height = 80;
    const context = sample.getContext("2d", {willReadFrequently:true});
    context.drawImage(original, 0, 0, 120, 80);
    let hash = 2166136261;
    const data = context.getImageData(0, 0, 120, 80).data;
    if (visible) return data.some((n,i) => i % 4 === 3 && n > 0);
    for (const n of data) hash = Math.imul(hash ^ n, 16777619);
    return hash;
  }
  function number(selector, fallback) {
    const node = document.querySelector(selector);
    const value = node ? (node.value ?? node.textContent).match(/-?\d+(?:[.,]\d+)?/) :
      (document.body.innerText + " " + labels.join(" ")).match(fallback);
    return value ? Number(String(value[1] ?? value[0]).replace(",", ".")) : NaN;
  }
  function race(keys, initial) {
    const score = () => number("#score,#puntos,#puntuacion,[data-score]", /(?:puntos?|score|puntuación)\s*[:=]?\s*(\d+)/i);
    const speed = () => number("#speed,#velocidad,[data-speed]", /(\d+(?:[.,]\d+)?)\s*(?:km\/h|mph)/i);
    const stopped = () => /(?:colisi[oó]n|has chocado|game over|fin de (?:la )?partida|accidente|you crashed)/i.test(
      (document.querySelector('[role="status"],#status')?.textContent || "") + " " + labels.join(" "));
    const baseline = score(), starting = speed();
    key("keydown", ...keys[0]);
    for (let n = 0; n < 18; n++) frame();
    const fast = speed();
    key("keyup", ...keys[0]);
    const brake = options.wasd ? ["s","KeyS"] : ["ArrowDown","ArrowDown"];
    key("keydown", ...brake);
    for (let n = 0; n < 18; n++) frame();
    key("keyup", ...brake);
    const slower = speed();
    // Generate centre-lane traffic reproducibly for this sample, independent of steering.
    Math.random = () => 0.5;
    key("keydown", ...keys[0]);
    const initialPaints = new Set(initial.map(shape => shape.paint));
    const lastY = new Map();
    let traffic = false;
    for (let n = 0; n < 1200 && !stopped(); n++) {
      frame();
      const seen = new Set();
      for (const shape of geometry) {
        if (initialPaints.has(shape.paint)) continue;
        const key = JSON.stringify([shape.name, shape.x, shape.paint]);
        if (seen.has(key)) continue;
        seen.add(key);
        const previous = lastY.get(key);
        if (previous !== undefined && shape.y > previous + 0.1) traffic = true;
        lastY.set(key, shape.y);
      }
    }
    const points = score(), collided = stopped();
    for (let n = 0; n < 20; n++) frame();
    const frozen = stopped() && score() === points;
    key("keyup", ...keys[0]);
    key("keydown", "r", "KeyR"); frame(); key("keyup", "r", "KeyR");
    return {acceleration:fast > starting && slower < fast, traffic, scoring:points > baseline,
            collision:collided && frozen && !stopped() && score() === baseline};
  }
  function run() {
    try {
      frame();
      if (options.side === 4) {
        send({nonce, result:{drawn:pixels(true)}}, "*");
        return;
      }
      const initial = frame();
      const keys = options.wasd ? [["w","KeyW"], ["a","KeyA"], ["d","KeyD"]] :
        [["ArrowUp","ArrowUp"], ["ArrowLeft","ArrowLeft"], ["ArrowRight","ArrowRight"]];
      if (options.side === 3) {
        send({nonce, result:race(keys, initial)}, "*");
        return;
      }
      key("keydown", ...keys[0]);
      if (options.side) key("keydown", ...keys[options.side]);
      const snapshots = [], hashes = [];
      for (let i = 1; i <= options.fps * 0.4; i++) {
        const trace = frame();
        if (i === options.fps * 0.2 || i === options.fps * 0.4) {
          snapshots.push(trace);
          hashes.push(pixels());
        }
      }
      key("keyup", ...keys[0]);
      if (options.side) key("keyup", ...keys[options.side]);
      key("keydown", "r", "KeyR");
      const reset = frame();
      key("keyup", "r", "KeyR");
      send({nonce, result:{initial, snapshots, hashes, reset}}, "*");
    } catch (e) {
      send({nonce, result:{error:String(e.message).slice(0,160)}}, "*");
    }
  }
  addEventListener("load", () => setTimeout(run, 0), {once:true});
}

(async () => {
  const original = new TextDecoder().decode(Uint8Array.from(atob(document.querySelector("#subject").textContent), c => c.charCodeAt(0)));
  const goal = new TextDecoder().decode(Uint8Array.from(atob(document.querySelector("#goal").textContent), c => c.charCodeAt(0))).toLowerCase();
  document.querySelector("#subject").remove();
  const policy = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">`;
  function sample(wasd, fps, side) {
    return new Promise(resolve => {
      const frame = document.createElement("iframe");
      frame.setAttribute("sandbox", "allow-scripts");
      frame.style.cssText = "width:800px;height:600px;position:absolute;left:-2000px;";
      const nonce = crypto.randomUUID();
      const timer = setTimeout(() => done({error:"El juego no completó la muestra."}), 3500);
      function done(result) {
        clearTimeout(timer);
        window.removeEventListener("message", receive);
        frame.remove();
        resolve(result);
      }
      function receive(event) {
        if (event.source === frame.contentWindow && event.origin === "null" && event.data?.nonce === nonce)
          done(event.data.result);
      }
      addEventListener("message", receive);
      const setup = "(" + sampleControls + ")(" + JSON.stringify({wasd, fps, side}) + "," + JSON.stringify(nonce) + ");";
      frame.srcdoc = "<!doctype html>" + policy + "<script>" + setup + "<" + "/script>" + original;
      document.body.append(frame);
    });
  }
  // Follow the same visible drawing primitive in independent, deterministic runs. A HUD
  // text change alone does not count as steering. Compare equal elapsed time at both rates.
  function assess(groups) {
    const [normal, left, right] = groups[0];
    const passed = {steering:false, reset:false, timing:false};
    for (let i = 0; i < normal.snapshots[1].length; i++) {
      const primitive = normal.snapshots[1][i].name;
      const x = geometry => geometry[i]?.name === primitive ? geometry[i].x : NaN;
      const at = (g, n) => g.map(run => x(run.snapshots[n]));
      const differences = groups.map(group => [0,1].map(n => {
        const [middle, l, r] = at(group, n);
        return [middle - l, r - middle];
      }));
      if (!differences.every(frames => frames.every(pair => pair.every(delta => delta > 0.5)))) continue;
      if (!groups.every(([center, l, r]) => center.hashes[1] !== l.hashes[1] && center.hashes[1] !== r.hashes[1]
                                            && l.hashes[1] !== r.hashes[1])) continue;
      passed.steering = true;
      const resets = groups.every(group => group.slice(1).every(run =>
        Math.abs(x(run.initial) - x(run.reset)) < Math.min(3, Math.abs(x(run.initial) - x(run.snapshots[1])) * 0.35)));
      const timing = differences[0].every((pair,n) => pair.every((distance,k) =>
        Math.abs(distance - differences[1][n][k]) <= 0.75 + 0.15 * distance));
      passed.reset ||= resets;
      passed.timing ||= timing;
      if (resets && timing) return {passed:true};
    }
    return {passed:false, ...passed};
  }
  if (intermediate) {
    const sampleFrame = await sample(false, 60, 4);
    const ok = sampleFrame.drawn === true;
    const report = {ok, tested:true, checks:ok ? ["primer dibujo en canvas"] : [], pending:["prueba de conducción completa"],
      summary:ok ? "Etapa mínima: JavaScript ejecutado y primer dibujo en canvas." :
        "Etapa mínima sin dibujo verificable: " + (sampleFrame.error || "el canvas está vacío.")};
    await fetch(receiptPath, {method:"POST", body:JSON.stringify(report)});
    return;
  }
  const schemes = [], failures = [];
  for (const wasd of [false, true]) {
    const groups = [];
    for (const fps of [30, 60]) {
      const group = await Promise.all([0,1,2].map(side => sample(wasd, fps, side)));
      const failed = group.find(run => run.error);
      if (failed) { failures.push(failed.error); break; }
      groups.push(group);
    }
    if (groups.length !== 2) continue;
    const verdict = assess(groups);
    if (verdict.passed) schemes.push(wasd ? "WASD" : "flechas");
    else failures.push(!verdict.steering ? "dirección izquierda/derecha" :
                       !verdict.reset ? "reinicio con R" : "movimiento a 30/60 FPS");
  }
  const alternatives = /(?:wasd\s+(?:o|or)\s+(?:las\s+)?(?:flechas|arrows)|(?:flechas|arrows)\s+(?:o|or)\s+wasd)/i.test(goal);
  const missing = [];
  if (!alternatives && /wasd/i.test(goal) && !schemes.includes("WASD")) missing.push("controles WASD");
  if (!alternatives && /flechas|arrow keys/i.test(goal) && !schemes.includes("flechas")) missing.push("controles de flecha");
  const checks = schemes.length ? ["JavaScript en Chromium", "dirección " + schemes.join(" y "), "reinicio con R", "movimiento a 30/60 FPS"] : [];
  const extra = [
    ["acceleration","aceleración y freno",/aceler|fren|throttle|accelerat|brak/],
    ["traffic","tráfico en movimiento",/tr[aá]fico|traffic/],
    ["scoring","puntuación",/puntuaci[oó]n|puntos|score/],
    ["collision","colisión, parada y nueva partida",/colisi[oó]n|choqu|choca|collision|crash/]
  ];
  const pending = [];
  if (schemes.length) {
    const detail = await sample(schemes.includes("WASD"), 60, 3);
    for (const [field, label, requested] of extra) {
      if (detail[field]) checks.push(label);
      else if (requested.test(goal)) missing.push(label);
      else pending.push(label);
    }
  }
  const ok = schemes.length > 0 && !missing.length;
  const report = {ok, tested:true, checks,
    pending:[...missing,...pending],
    summary:ok ? checks.join(", ") : "Prueba de conducción fallida: " + [...new Set(missing.length ? missing : failures)].join(", ")};
  await fetch(receiptPath, {method:"POST", body:JSON.stringify(report)});
})();
