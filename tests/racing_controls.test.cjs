// Deterministic gameplay tests for the project's own bundled example.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const vm = require("node:vm");
const html = readFileSync(join(__dirname, "../examples/juego-coches.html"), "utf8");
const code = html.match(/<script>([\s\S]+?)<\/script>/)[1];

function race(lane = 0.5) {
  const handlers = {};
  const nodes = { score: {}, speed: {}, status: {}, restart: {addEventListener() {}} };
  const ctx = {fillRect() {}, fillText() {}};
  const canvas = { width: 360, height: 480, getContext: () => ctx };
  let next, now = 0;
  const math = Object.create(Math);
  math.random = () => lane;
  const context = vm.createContext({
    Math: math,
    document: {querySelector: () => canvas, getElementById: id => nodes[id]},
    window: {addEventListener(type, cb) { handlers[type] = cb; }},
    requestAnimationFrame(cb) { next = cb; },
  });
  vm.runInContext(code, context);
  next(now);
  return {
    key(k, type = "keydown") { handlers[type]({ key: k, repeat: false, preventDefault() {} }); },
    drive(seconds, fps = 60) {
      for (let i = 0; i < Math.round(seconds * fps); i++) next(now += 1000 / fps);
    },
    state() {
      return JSON.parse(vm.runInContext("JSON.stringify({playerX, pace, distance, passes, crashed, cars:traffic.length})", context));
    },
    nodes,
  };
}

test("arrow keys and WASD steer equally at 30, 60 and 120 fps", () => {
  for (const [direction, sign] of [["ArrowLeft", -1], ["a", -1], ["ArrowRight", 1], ["d", 1]]) {
    for (const fps of [30, 60, 120]) {
      const game = race();
      game.key(direction);
      game.drive(0.4, fps);
      assert.ok(Math.abs(game.state().playerX - (180 + sign * 82)) < 0.01);
      game.key(direction, "keyup");
      const released = game.state().playerX;
      game.drive(0.2, fps);
      assert.equal(game.state().playerX, released);
    }
  }
});

test("throttle, braking, distance and overtaking change the displayed score", () => {
  const game = race(0);
  game.key("w");
  game.drive(2);
  assert.ok(+game.nodes.speed.value > 200 && game.state().cars > 0);
  game.key("w", "keyup");
  game.key("ArrowDown");
  game.drive(0.5);
  assert.ok(+game.nodes.speed.value < 235);
  game.key("ArrowDown", "keyup");
  game.drive(4);
  const {passes, distance} = game.state();
  assert.ok(passes >= 1);
  assert.equal(+game.nodes.score.value, Math.floor(distance / 10) + 25 * passes);
});

test("a collision stops the car, freezes the score and R starts a new race", () => {
  const game = race();
  game.drive(6);
  assert.ok(game.state().crashed);
  assert.match(game.nodes.status.textContent, /Colisión/);
  const stopped = game.nodes.score.value;
  game.drive(1);
  assert.equal(game.nodes.score.value, stopped);
  game.key("r");
  game.drive(1 / 60);
  assert.deepEqual(game.state(), {playerX:180, pace:90, distance:0, passes:0, crashed:false, cars:0});
  assert.equal(game.nodes.score.value, "0");
  assert.equal(game.nodes.status.textContent, "En carrera");
  game.drive(0.5);
  assert.ok(+game.nodes.score.value > 0);
});
