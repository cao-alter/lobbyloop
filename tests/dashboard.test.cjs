// Run with node --test tests/dashboard.test.cjs. No network or live devices.
const test = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const vm = require("node:vm");
const source = readFileSync(require.resolve("../backend/app/static/app.js"), "utf8");

function dashboard() {
  const requests = [];
  const slow = [];
  const confirm = {
    showModal() { this.open = true; },
    addEventListener(_, callback) { this.done = callback; },
    close(result) {
      if (!this.open) return;
      this.open = false;
      this.returnValue = result;
      this.done();
    },
  };
  const root = {};
  const nodes = {
    "#app": root, "#confirm": confirm, "#confirm-text": {}, "#confirm-ok": {},
    "#preview": { close() {} },
  };
  const context = vm.createContext({
    location: { hash: "#/" },
    window: { scrollTo() {}, clearInterval() {} },
    document: {
      addEventListener() {},
      documentElement: { classList: { contains: () => false } },
      querySelector: (s) => nodes[s],
    },
    setTimeout() {}, clearTimeout() {}, setInterval() {}, clearInterval() {},
    fetch: async (path, options) => {
      requests.push([options.method, path]);
      const id = path.split("/").pop();
      let data = {};
      if (path === "/api/dashboard") return new Promise((resolve) => slow.push(resolve));
      if (path === "/api/media") data = { media: [{ id: "x", name: "slide.png", kind: "image", size_bytes: 10 }] };
      if (path === "/api/screens") data = { screens: [] };
      if (path.startsWith("/api/screens/")) data = { screen: { id, name: "TV-" + id } };
      if (path.startsWith("/api/playlists/")) data = { id, name: "List-" + id, items: [], screen_ids: [] };
      return { ok: true, text: async () => JSON.stringify(data) };
    },
  });
  const run = (code) => vm.runInContext(code, context);
  run(source);
  run("state.me = { version: 'test' }");
  return {
    confirm, root, nodes,
    deleted: () => requests.filter(([method]) => method === "DELETE").map(([, path]) => path),
    go(hash) { context.location.hash = hash; return run("loadRoute()"); },
    click(action) { return context.onClick({ target: { closest: () => ({ dataset: { action } }) } }); },
    reply(index, status, data = {}) {
      slow[index]({ ok: status === 200, status, text: async () => JSON.stringify(data) });
    },
  };
}

for (const type of ["playlist", "screen"]) {
  test(type + " deletion cancels on navigation, including a return to the original page", async () => {
    const app = dashboard();
    const path = "#/" + type + "s/";
    await app.go(path + "alpha");
    const pending = app.click("delete-" + type);
    await app.go(path + "beta");
    assert.equal(app.confirm.open, false);
    await app.go(path + "alpha");
    app.confirm.close("ok");
    await pending;
    assert.deepEqual(app.deleted(), []);
  });
  test(type + " identifies its target, supports cancel and deletes only the confirmed ID", async () => {
    const app = dashboard();
    await app.go("#/" + type + "s/alpha");
    for (const choice of ["cancel", "ok"]) {
      const pending = app.click("delete-" + type);
      assert.match(app.nodes["#confirm-text"].textContent, /alpha/);
      app.confirm.close(choice);
      await pending;
      assert.deepEqual(app.deleted(), choice === "ok" ? ["/api/" + type + "s/alpha"] : []);
    }
  });
}

for (const status of [200, 401, 500]) {
  test("late dashboard response " + status + " cannot replace the media library", async () => {
    const app = dashboard();
    const pending = app.click("refresh");
    await app.go("#/media");
    const html = app.root.innerHTML;
    assert.match(html, /slide.png/);
    app.reply(0, status);
    await pending;
    assert.equal(app.root.innerHTML, html);
  });
}

test("last refresh wins even on the same page", async () => {
  const app = dashboard();
  const first = app.go("#/");
  const second = app.click("refresh");
  app.reply(1, 200, { timezone: "newest" });
  await second;
  app.reply(0, 200, { timezone: "obsolete" });
  await first;
  assert.match(app.root.innerHTML, /newest/);
});

test("logout invalidates outstanding dashboard requests", async () => {
  const app = dashboard();
  const pending = app.go("#/");
  await app.click("logout");
  app.reply(0, 200, { timezone: "obsolete" });
  await pending;
  assert.match(app.root.innerHTML, /登录后台/);
  assert.doesNotMatch(app.root.innerHTML, /obsolete/);
});
