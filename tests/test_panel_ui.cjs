const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const { setImmediate } = require("node:timers/promises");
const vm = require("node:vm");

const source = readFileSync("magic_bots/web/static/app.js", "utf8").split("\nmount();")[0];
const payload = { config: { squads: [] }, bots: [], kinds: [], accounts: 0 };
const reply = (data) => ({ ok: true, status: 200, json: async () => data });
const listed = ["/api/state", "/api/log?since=0"];

function fixture() {
  const paths = [];
  const writes = [];
  const elements = new Map();
  const element = (id) => {
    if (!elements.has(id)) {
      elements.set(id, {hidden: false, classList: {toggle: () => {}}});
    }
    return elements.get(id);
  };
  const context = {
    document: { hidden: false, getElementById: element },
    paints: 0,
    AbortSignal,
    setTimeout: () => 1,
    clearTimeout: () => {},
    UI: {cap: (text) => text},
    configReply: reply({ok: true}),
    stateReply: reply(payload),
    logReply: reply({ next: 0, lines: [] }),
  };
  context.fetch = async (path, options) => {
    paths.push(path);
    if (options?.method === "POST") {
      writes.push([path, JSON.parse(options.body)]);
      return context.configReply;
    }
    return path === "/api/state" ? context.stateReply : context.logReply;
  };
  vm.createContext(context);
  vm.runInContext(source + `
    say = drawStatus = accountsBadge = drawSide = drawLog = () => {};
    paint = () => { paints += 1; };
  `, context);
  return { context, paths, writes, element, run: (code) => vm.runInContext(code, context) };
}

test("each endpoint has at most one in-flight request", async () => {
  const { context, paths, run } = fixture();
  let releaseState;
  let releaseLog;
  context.stateReply = new Promise((resolve) => { releaseState = resolve; });
  context.logReply = new Promise((resolve) => { releaseLog = resolve; });
  run("refresh(); refresh();");
  assert.deepEqual(paths, listed);
  releaseState(reply(payload));
  releaseLog(reply({ next: 0, lines: [] }));
  await setImmediate();
});

test("state renders while the log response is still pending", async () => {
  const { context, paths, run } = fixture();
  let releaseLog;
  context.logReply = new Promise((resolve) => { releaseLog = resolve; });
  run("refresh()");
  await setImmediate();
  assert.deepEqual(paths, listed);
  assert.equal(context.paints, 1);
  releaseLog(reply({ next: 0, lines: [] }));
  await setImmediate();
});

test("hidden tabs skip polling and the settings view skips logs", async () => {
  const { context, paths, run } = fixture();
  context.document.hidden = true;
  run("refresh()");
  await setImmediate();
  assert.deepEqual(paths, []);
  context.document.hidden = false;
  run('page = "settings"; refresh()');
  await setImmediate();
  assert.deepEqual(paths, ["/api/state"]);
});

test("an acknowledged autosave cannot replace a newer draft during polling", async () => {
  const { context, writes, run } = fixture();
  run("refresh()");
  await setImmediate();
  let releaseSave;
  context.configReply = new Promise((resolve) => { releaseSave = resolve; });
  run('config.squads = [{name: "first"}]; edited(); save()');
  await setImmediate();
  run('config.squads = [{name: "second"}]; edited()');
  await setImmediate();
  const old = { ...payload, config: { squads: [{name: "first"}] } };
  context.stateReply = reply(old);
  context.configReply = reply({ok: true});
  releaseSave(reply({ok: true}));
  await setImmediate();
  run("refresh()");
  await setImmediate();
  assert.equal(run('config.squads[0].name'), "second");
  run("save()");
  await setImmediate();
  assert.deepEqual(writes.map(([, values]) => values.squads[0].name), ["first", "second"]);
});

test("overlapping edits are saved in order", async () => {
  const { context, writes, run } = fixture();
  run("refresh()");
  await setImmediate();
  let releaseSave;
  context.configReply = new Promise((resolve) => { releaseSave = resolve; });
  run('config.squads = [{name: "first"}]; edited(); save()');
  await setImmediate();
  run('config.squads = [{name: "second"}]; edited(); save()');
  await setImmediate();
  assert.deepEqual(writes.map(([, values]) => values.squads[0].name), ["first"]);
  context.configReply = reply({ok: true});
  releaseSave(reply({ok: true}));
  await setImmediate();
  assert.deepEqual(writes.map(([, values]) => values.squads[0].name), ["first", "second"]);
});

test("start waits for a launch settings save and does not overwrite it", async () => {
  const { context, writes, element, run } = fixture();
  run("refresh()");
  await setImmediate();
  element("launchAutostart").checked = false;
  element("launchMinutes").valueAsNumber = 25;
  element("launchPause").valueAsNumber = 0;
  let releaseSave;
  context.configReply = new Promise((resolve) => { releaseSave = resolve; });
  run('launchDirty = true; saveLaunchSettings({preventDefault() {}}); startFleet()');
  await setImmediate();
  assert.deepEqual(writes, [["/api/config", {autostart: false, minutes: 25, start_pause: 0}]]);
  context.configReply = reply({ok: true});
  releaseSave(reply({ok: true}));
  await setImmediate();
  assert.deepEqual(writes[1], ["/api/start", {}]);
  assert.equal(element("launchStatus").textContent, "Сохранено");
  assert.equal(run("config.start_pause"), 0);
});

test("unavailable logs retry without interrupting the state display", async () => {
  const { context, element, run } = fixture();
  context.logReply = { ok: false, status: 503, text: async () => "unavailable" };
  run("refresh()");
  await setImmediate();
  assert.equal(context.paints, 1);
  assert.equal(element("logStatus").hidden, false);
  context.logReply = reply({next: 0, lines: []});
  run("refresh()");
  await setImmediate();
  assert.equal(context.paints, 2);
  assert.equal(element("logStatus").hidden, true);
});

test("launch form displays defaults for legacy empty settings and preserves an explicit zero", async () => {
  const { element, run } = fixture();
  run('config = { minutes: null, start_pause: "" }; drawLaunchSettings()');
  assert.equal(element("launchMinutes").value, 0);
  assert.equal(element("launchPause").value, 1.5);
  run('config.start_pause = 0; drawLaunchSettings()');
  assert.equal(element("launchPause").value, 0);
});
