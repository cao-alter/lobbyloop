// Run with node --test tests/dashboard.test.cjs. No network or live devices.
const test = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const vm = require("node:vm");
const source = readFileSync(require.resolve("../backend/app/static/app.js"), "utf8");

function dashboard({ items = [] } = {}) {
  const requests = [];
  const slow = [];
  const writes = [];
  let order = items.map((item) => item.id);
  let rejectReorder = false;
  const rows = new Map(items.map((item) => [item.id, item]));
  const playlist = (playlistId) => ({
    id: playlistId,
    name: "List-" + playlistId,
    items: order.map((id) => rows.get(id)),
    screen_ids: [],
  });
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
    "#preview": { close() {} }, "#form-error": {},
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
      if (path.endsWith("/reorder")) {
        if (rejectReorder) {
          rejectReorder = false;
          return { ok: false, status: 500, text: async () => JSON.stringify({ detail: "排序失败" }) };
        }
        writes.push(JSON.parse(options.body).ids.slice());
        order = JSON.parse(options.body).ids.slice();
        data = playlist(path.split("/")[3] || "show");
      }
      if (path.startsWith("/api/screens/")) data = { screen: { id, name: "TV-" + id } };
      if (path.startsWith("/api/playlists/")) data = playlist(path.split("/")[3] || "show");
      return { ok: true, text: async () => JSON.stringify(data) };
    },
  });
  const run = (code) => vm.runInContext(code, context);
  run(source);
  run("state.me = { version: 'test' }");
  return {
    confirm, root, nodes,
    deleted: () => requests.filter(([method]) => method === "DELETE").map(([, path]) => path),
    writes: () => writes.slice(),
    order: () => order.slice(),
    failReorder() { rejectReorder = true; },
    go(hash) { context.location.hash = hash; return run("loadRoute()"); },
    click(action) { return context.onClick({ target: { closest: () => ({ dataset: { action } }) } }); },
    press(action, dataset) {
      const button = { dataset: { action, ...dataset }, disabled: false };
      const pending = context.onClick({ target: { closest: () => button } });
      return { button, pending };
    },
    top(id) { return this.press("top", { id }); },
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

// A 48-item schedule, the size used for the move-to-top acceptance run.
const schedule48 = Array.from({ length: 48 }, (_, index) => ({
  id: "item-" + String(index + 1).padStart(2, "0"),
  name: "素材" + String(index + 1).padStart(2, "0") + ".png",
  kind: "image",
  size_bytes: 10,
  duration_sec: index + 1,
  weekdays: [0, 1, 2, 3, 4, 5, 6],
}));
const ids48 = schedule48.map((item) => item.id);

function topButtons(html) {
  return [...html.matchAll(/<button class="btn ghost" type="button" data-action="top" data-id="([^"]+)"( disabled)?\s*>/g)]
    .map((match) => ({ id: match[1], disabled: Boolean(match[2]) }));
}

test("every item gets a top button and only the first one is disabled", async () => {
  const app = dashboard({ items: schedule48 });
  await app.go("#/playlists/show");
  const buttons = topButtons(app.root.innerHTML);
  assert.equal(buttons.length, 48);
  assert.deepEqual(buttons.map((button) => button.id), ids48);
  assert.equal(buttons[0].disabled, true);
  assert.deepEqual(buttons.slice(1).map((button) => button.disabled), Array(47).fill(false));
});

test("item 48 moves to the top with one write, keeps 1-47 in order and survives a reload", async () => {
  const app = dashboard({ items: schedule48 });
  await app.go("#/playlists/show");
  const before = app.root.innerHTML;
  const { button, pending } = app.top(ids48[47]);
  assert.equal(button.disabled, true, "the button locks while the write is in flight");
  assert.equal(app.root.innerHTML, before, "the page keeps the old order until the write settles");
  await pending;
  assert.equal(app.writes().length, 1, "one click sends one reorder write");
  assert.deepEqual(app.writes()[0], [ids48[47], ...ids48.slice(0, 47)]);
  assert.deepEqual(app.order()[0], ids48[47]);
  assert.deepEqual(app.order().slice(1), ids48.slice(0, 47), "items 1-47 keep their relative order");

  await app.go("#/playlists/show");
  const buttons = topButtons(app.root.innerHTML);
  assert.deepEqual(app.order(), [ids48[47], ...ids48.slice(0, 47)], "the stored order is read back after a reload");
  assert.equal(buttons[0].id, ids48[47]);
  assert.equal(buttons[0].disabled, true, "the new first item is now disabled");
  assert.equal(buttons[1].disabled, false);
});

test("the first item never writes when its top button is pressed anyway", async () => {
  const app = dashboard({ items: schedule48 });
  await app.go("#/playlists/show");
  await app.top(ids48[0]).pending;
  assert.deepEqual(app.writes(), []);
});

test("a failed move to the top re-enables the button instead of leaving it stuck", async () => {
  const app = dashboard({ items: schedule48 });
  await app.go("#/playlists/show");
  app.failReorder();
  const { button, pending } = app.top(ids48[47]);
  await pending;
  assert.equal(button.disabled, false);
  assert.equal(app.nodes["#form-error"].textContent, "排序失败");
  assert.deepEqual(app.order(), ids48, "a rejected write leaves the schedule untouched");
});

test("up and down still swap one step after a move to the top", async () => {
  const app = dashboard({ items: schedule48 });
  await app.go("#/playlists/show");
  await app.top(ids48[47]).pending;
  const moved = [ids48[47], ...ids48.slice(0, 47)];
  await app.press("move", { id: ids48[47], dir: "1" }).pending;
  assert.deepEqual(app.order(), [moved[1], moved[0], ...moved.slice(2)]);
  await app.press("move", { id: ids48[47], dir: "-1" }).pending;
  assert.deepEqual(app.order(), moved, "moving back restores the previous position");
  assert.equal(app.writes().length, 3, "each press writes once");
});
