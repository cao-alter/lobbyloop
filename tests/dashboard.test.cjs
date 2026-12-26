// Run with node --test tests/dashboard.test.cjs. No network or live devices.
const test = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const vm = require("node:vm");
const source = readFileSync(require.resolve("../backend/app/static/app.js"), "utf8");

function dashboard({ items = [], upload, save, batch } = {}) {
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
  const root = { querySelectorAll: () => [] };
  const nodes = {
    "#app": root, "#flash": {}, "#confirm": confirm, "#confirm-text": {}, "#confirm-ok": {},
    "#preview": { close() {} }, "#form-error": {},
  };
  const context = vm.createContext({
    FormData: class {
      constructor(form) { this.form = form; }
      get(name) { return this.form.fields.find(field => field.name === name)?.value ?? null; }
    },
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
      if (path.startsWith("/api/items/") && options.method === "PUT") {
        const body = JSON.parse(options.body);
        if (save) await save(id, body);
        data = { ...rows.get(id), ...body };
        rows.set(id, data);
      }
      if (path === "/api/dashboard") return new Promise((resolve) => slow.push(resolve));
      if (path === "/api/media") data = { media: [{ id: "x", name: "slide.png", kind: "image", size_bytes: 10 }] };
      if (path === "/api/screens") data = { screens: [] };
      if (batch && (path.endsWith("/items/batch") || path.endsWith("/image-duration"))) {
        await batch(JSON.parse(options.body));
      }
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
  if (upload) context.uploadFile = upload;
  run("state.me = { version: 'test' }");
  return {
    confirm, root, nodes, requests,
    pick(media, ids, order) {
      run("state").media = media;
      const editor = run("editor");
      editor.selection = new Set(ids);
      editor.order = order;
    },
    upload: files => context.uploadList(files),
    replace: (index, file) => context.retryUpload(index, file),
    edit: form => context.trackDraft(form),
    pending: () => context.hasPendingWork(),
    submit: form => context.onSubmit({ target: { closest: () => form }, preventDefault() {} }),
    login() { run("state.me = { version: 'test' }"); return run("loadRoute()"); },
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

function itemForm(item) {
  const duration = { name: "duration_sec", type: "number", value: String(item.duration_sec), defaultValue: String(item.duration_sec) };
  const fields = [duration, ...item.weekdays.map(day => ({
    type: "checkbox", name: "wd", value: String(day), checked: true, defaultChecked: true,
  }))];
  const note = {};
  const button = {};
  return {
    dataset: { id: item.id, form: "item" }, duration, fields, note, button,
    querySelector: selector => selector === ".draft-note" ? note : button,
    querySelectorAll: selector => selector === "input" ? fields : fields.filter(field => field.checked),
  };
}

test("saving one row keeps a second draft through reordering, failed save and retry", async () => {
  const items = schedule48.slice(0, 2);
  let fail = true;
  const app = dashboard({ items, save(id) {
    if (id === ids48[1] && fail) throw new Error("请检查时段");
  } });
  await app.go("#/playlists/show");
  const [first, second] = items.map(itemForm);
  first.duration.value = "8";
  second.duration.value = "9";
  second.fields[1].checked = false;
  app.edit(first);
  app.edit(second);
  const count = app.requests.length;
  await app.submit(first);
  assert.deepEqual(app.requests.slice(count), [["PUT", "/api/items/item-01"]]);
  assert.equal(first.note.textContent, "");
  assert.equal(second.note.textContent, "未保存");
  const rebuilt = itemForm(items[1]);
  app.root.querySelectorAll = () => [rebuilt];
  await app.top(ids48[1]).pending;
  assert.equal(rebuilt.duration.value, "9");
  assert.equal(rebuilt.fields[1].checked, false);
  await app.submit(rebuilt);
  assert.match(rebuilt.note.textContent, /保存失败.*请检查时段/);
  assert.equal(rebuilt.button.disabled, false);
  assert.equal(rebuilt.duration.value, "9");
  assert.equal(app.pending(), true);
  fail = false;
  await app.submit(rebuilt);
  assert.equal(rebuilt.note.textContent, "");
  assert.equal(app.pending(), false);
});

test("edits made during a save remain unsaved until they match the new baseline", async () => {
  let release;
  const app = dashboard({ items: schedule48, save: () => new Promise(resolve => { release = resolve; }) });
  await app.go("#/playlists/show");
  const form = itemForm(schedule48[0]);
  form.duration.value = "8";
  app.edit(form);
  const request = app.submit(form);
  form.duration.value = "12";
  app.edit(form);
  release();
  await request;
  assert.equal(form.duration.value, "12");
  assert.equal(form.note.textContent, "未保存");
  form.duration.value = "8";
  app.edit(form);
  assert.equal(app.pending(), false);
});

const files = ["one", "two", "<bad>", "four", "five"].map(name => ({ name }));

test("one rejected file does not stop the batch and only its replacement is sent again", async () => {
  const sent = [];
  const app = dashboard({ upload: async file => {
    sent.push(file.name);
    if (file === files[2]) throw Object.assign(new Error("<invalid>"), { status: 400 });
  } });
  await app.go("#/media");
  await app.upload(files);
  assert.match(app.root.innerHTML, /成功 4 · 失败 1 · 待处理 0/);
  assert.match(app.root.innerHTML, /&lt;bad&gt;：&lt;invalid&gt;/);
  await app.replace(0, { name: "already sent" });
  await app.click("resume-uploads");
  await app.replace(2, { name: "fixed" });
  assert.deepEqual(sent, [...files.map(file => file.name), "fixed"]);
  assert.match(app.root.innerHTML, /成功 5 · 失败 0 · 待处理 0/);
  assert.equal(app.pending(), false);
});

for (const status of [0, 401, 403, 429, 503]) {
  test("upload pauses on " + status + " until explicitly resumed", async () => {
    const sent = [];
    const app = dashboard({ upload: async file => {
      sent.push(file.name);
      if (sent.length === 2) throw Object.assign(new Error("请求失败"), { status });
    } });
    await app.go("#/media");
    await app.upload(files);
    assert.deepEqual(sent, ["one", "two"]);
    if (status === 401) {
      assert.match(app.root.innerHTML, /登录已过期/);
      await app.login();
    }
    assert.match(app.root.innerHTML, /上传已暂停/);
    assert.match(app.root.innerHTML, /成功 1 · 失败 0 · 待处理 4/);
    await app.click("resume-uploads");
    assert.deepEqual(sent, ["one", "two", "two", "<bad>", "four", "five"]);
    assert.equal(app.pending(), false);
  });
}

test("late uploads cannot send more files or replace a different page", async () => {
  let finish;
  let attempts = 0;
  const app = dashboard({ upload: () => {
    attempts++;
    return new Promise(resolve => { finish = resolve; });
  } });
  await app.go("#/media");
  const pending = app.upload(files);
  await app.go("#/screens/alpha");
  const html = app.root.innerHTML;
  finish();
  await pending;
  assert.equal(attempts, 1);
  assert.equal(app.root.innerHTML, html);
});

test("a second selection joins the active upload and a double retry cannot send twice", async () => {
  const sent = [];
  let release;
  const app = dashboard({ upload: async file => {
    sent.push(file.name);
    if (sent.length === 1) {
      await new Promise(resolve => { release = resolve; });
      throw Object.assign(new Error("文件过大"), { status: 413 });
    }
  } });
  await app.go("#/media");
  const pending = app.upload(files.slice(0, 1));
  await app.upload(files.slice(1, 2));
  assert.deepEqual(sent, ["one"]);
  release();
  await pending;
  assert.deepEqual(sent, ["one", "two"]);
  await Promise.all([app.replace(0), app.replace(0)]);
  assert.deepEqual(sent, ["one", "two", "one"]);
  assert.equal(app.pending(), false);
});

test("a late item save cannot clear a newer draft after leaving and returning", async () => {
  let release;
  const app = dashboard({ items: schedule48, save: () => new Promise(resolve => { release = resolve; }) });
  await app.go("#/playlists/show");
  const old = itemForm(schedule48[0]);
  old.duration.value = "8";
  app.edit(old);
  const request = app.submit(old);
  await app.go("#/media");
  await app.go("#/playlists/show");
  const next = itemForm(schedule48[0]);
  next.duration.value = "9";
  app.edit(next);
  release();
  await request;
  assert.equal(app.pending(), true);
  assert.equal(next.note.textContent, "未保存");
});

function batchForm(kind, values = {}, id) {
  const button = { disabled: false };
  const error = { textContent: "" };
  return {
    dataset: { form: kind, id }, error, button,
    fields: Object.entries(values).map(([name, value]) => ({ name, value })),
    querySelector: selector => selector === ".batch-error" ? error : button,
  };
}

const gallery = ["10", "2", "1"].map(id => ({ id, name: "海报 " + id + ".png", kind: "image" }));

for (const order of ["selected", "name"]) {
  test("one batch request, no follow-up reads, " + order + " order", async () => {
    const bodies = [];
    const app = dashboard({ batch: body => bodies.push(body) });
    await app.go("#/playlists/show");
    app.pick(gallery, ["10", "1", "2", "10"], order);
    const form = batchForm("add-item");
    const before = app.requests.length;
    await Promise.all([app.submit(form), app.submit(form)]);
    assert.deepEqual(app.requests.slice(before), [["POST", "/api/playlists/show/items/batch"]]);
    assert.deepEqual(bodies, [{ media_ids: order === "name" ? ["1", "2", "10"] : ["10", "1", "2"] }]);
    assert.equal(app.pending(), false);
  });
}

test("a failed batch keeps selection and releases its lock for a retry", async () => {
  const bodies = [];
  const app = dashboard({ batch(body) {
    bodies.push(body);
    if (bodies.length === 1) throw new Error("暂时不可用");
  } });
  await app.go("#/playlists/show");
  app.pick(gallery, ["2", "1"], "name");
  const form = batchForm("add-item");
  await app.submit(form);
  assert.equal(form.error.textContent, "暂时不可用");
  assert.equal(form.button.disabled, false);
  assert.equal(form.inert, false);
  assert.equal(app.pending(), true);
  await app.submit(form);
  assert.deepEqual(bodies, [{ media_ids: ["1", "2"] }, { media_ids: ["1", "2"] }]);
  assert.equal(app.pending(), false);
});

test("a stale or empty selection never sends a partial batch", async () => {
  const app = dashboard();
  await app.go("#/playlists/show");
  const before = app.requests.length;
  const form = batchForm("add-item");
  await app.submit(form);
  app.pick(gallery, ["1", "missing"], "name");
  await app.submit(form);
  assert.match(form.error.textContent, /重新选择/);
  assert.equal(app.requests.length, before);
});

test("a late batch cannot overwrite another playlist or its selection", async () => {
  let release;
  const app = dashboard({ batch: () => new Promise(resolve => { release = resolve; }) });
  await app.go("#/playlists/one");
  app.pick(gallery, ["10"], "name");
  const request = app.submit(batchForm("add-item"));
  await app.go("#/playlists/two");
  app.pick(gallery, ["2"], "selected");
  const html = app.root.innerHTML;
  release();
  await request;
  assert.equal(app.root.innerHTML, html);
  assert.equal(app.pending(), true);
});

test("batch seconds target all images, preserve videos and block conflicting drafts", async () => {
  const bodies = [];
  const items = schedule48.map((item, i) => i < 46 ? item : { ...item, kind: "video", duration_sec: null });
  const app = dashboard({ items, batch: body => bodies.push(body) });
  await app.go("#/playlists/show");
  assert.match(app.root.innerHTML, /未计入 2 条时长未知的视频/);
  const form = batchForm("image-duration", { seconds: "8" });
  const draft = itemForm(items[0]);
  draft.duration.value = "12";
  app.edit(draft);
  await app.submit(form);
  assert.match(form.error.textContent, /尚未保存/);
  assert.equal(bodies.length, 0);
  draft.duration.value = draft.duration.defaultValue;
  app.edit(draft);
  await app.submit(form);
  assert.deepEqual(bodies, [{ item_ids: ids48.slice(0, 46), duration_sec: 8 }]);
  assert.deepEqual(app.requests.at(-1), ["PUT", "/api/playlists/show/image-duration"]);
});

test("absolute positions are one-based, bounded and leave all other rows in order", async () => {
  const app = dashboard({ items: schedule48 });
  await app.go("#/playlists/show");
  const move = n => app.submit(batchForm("position", { position: String(n) }, ids48[47]));
  for (const invalid of [0, 49, 2.5, 48]) await move(invalid);
  assert.deepEqual(app.writes(), []);
  await move(10);
  assert.deepEqual(app.order(), [...ids48.slice(0, 9), ids48[47], ...ids48.slice(9, 47)]);
  await move(48);
  assert.deepEqual(app.order(), ids48);
  assert.equal(app.writes().length, 2);
});
