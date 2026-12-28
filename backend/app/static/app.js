const WD = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const MODE = { playing: "播放中", idle: "空闲", blackout: "黑屏", asleep: "息屏", error: "出错" };
const STATUS = {
  untested: "未测试",
  ok: "可用",
  fail: "失败",
  sent: "已发送",
  pending: "等待电视",
  running: "执行中",
};
const METHOD = {
  ping: "网络连通",
  adb: "网络 ADB",
  adb_sleep: "ADB 休眠",
  adb_wakeup: "ADB 唤醒",
  wol: "网络唤醒",
  blackout: "应用内黑屏",
  device_admin: "本机息屏",
  mitv: "小米打开应用",
  power_method: "优先方式",
};
const ACTION = {
  sleep: "测试休眠",
  wakeup: "测试唤醒",
  wol: "网络唤醒",
  blackout: "黑屏",
  resume: "恢复播放",
  cycle_off: "到点关闭",
  cycle_on: "到点开启",
  probe: "探测",
  mitv: "打开播放器",
};

let powerTimer = 0;
let pageVersion = 0;

const state = {
  me: null,
  health: null,
  view: "dashboard",
  param: "",
  data: null,
  media: [],
  screens: [],
  error: "",
  flash: "",
  loading: false,
  timer: null,
};

// In-memory only. Keep work across reauthentication, never across logout.
const drafts = new Map();
let uploads = null;
let editor = newEditor();
let timePreview = newTimePreview();

function newEditor() {
  return {
    selection: new Set(), mediaQuery: "", order: "selected", pickerOpen: null,
    itemQuery: "", expanded: new Set(), seconds: 8, busy: false, notice: "",
  };
}

function newTimePreview(token = 0) {
  return { screen_id: "", date: "", time: "", loading: false, error: "", result: null, token };
}

function resetTimePreview() {
  timePreview = newTimePreview(timePreview.token + 1);
}

function hasPendingWork() {
  return drafts.size > 0 || editor.selection.size > 0 || Boolean(uploads?.entries.some(entry => entry.file));
}

function canLeave() {
  if (!hasPendingWork()) return true;
  const message = drafts.size || editor.selection.size ? "还有未保存的排期修改或未加入的素材" : "还有未完成的上传，离开后将清空队列";
  return window.confirm(message + "。确定放弃并离开吗？");
}

function clearWork() {
  drafts.clear();
  uploads = null;
  editor = newEditor();
  resetTimePreview();
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function bytes(n) {
  if (n == null || Number.isNaN(Number(n))) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let value = Number(n);
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  const shown = index === 0 ? String(Math.round(value)) : value.toFixed(1);
  return `${shown} ${units[index]}`;
}

function ago(iso) {
  if (!iso) return "从未连接";
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (Number.isNaN(seconds)) return "从未连接";
  if (seconds < 90) return "刚刚";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`;
  return `${Math.floor(seconds / 86400)} 天前`;
}

function clockText(iso) {
  if (!iso) return "";
  return iso.replace("T", " ").slice(0, 16);
}

function pill(status) {
  const label = STATUS[status] || status || "未测试";
  return `<span class="pill ${esc(status || "untested")}">${esc(label)}</span>`;
}

async function api(path, options = {}) {
  const version = pageVersion;
  const headers = { "X-Requested-With": "signage" };
  let body;
  if (options.form) {
    body = options.form;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  const response = await fetch(path, {
    method: options.method || "GET",
    headers,
    body,
    credentials: "same-origin",
  });
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }
  if (!response.ok) {
    if (response.status === 401 && state.me && version === pageVersion && path !== "/api/login") {
      state.me = null;
      await loadRoute();
    }
    const detail = data && data.detail;
    throw new Error(typeof detail === "string" ? detail : "请求失败");
  }
  return data;
}

function uploadFile(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/media");
    xhr.withCredentials = true;
    xhr.setRequestHeader("X-Requested-With", "signage");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText || "{}"); } catch { data = {}; }
      if (xhr.status >= 200 && xhr.status < 300 && data?.id) resolve(data);
      else {
        const message = typeof data?.detail === "string" ? data.detail : "上传失败";
        reject(Object.assign(new Error(message), { status: xhr.status }));
      }
    };
    xhr.onerror = () => reject(new Error("上传失败，请检查网络"));
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
}

function parseHash() {
  const parts = (location.hash || "#/").replace(/^#/, "").split("/").filter(Boolean);
  if (parts.length === 0) return { name: "dashboard" };
  if (parts[0] === "media") return { name: "media" };
  if (parts[0] === "playlists" && parts[1]) return { name: "playlist", param: parts[1] };
  if (parts[0] === "playlists") return { name: "playlists" };
  if (parts[0] === "screens" && parts[1]) return { name: "screen", param: parts[1] };
  if (parts[0] === "screens") return { name: "screens" };
  return { name: "dashboard" };
}

function flash(message) {
  state.flash = message;
  const node = document.querySelector("#flash");
  if (node) node.textContent = message;
  else render();
  setTimeout(() => {
    if (state.flash !== message) return;
    state.flash = "";
    const current = document.querySelector("#flash");
    if (current) current.textContent = "";
  }, 4200);
}

function showError(message) {
  state.error = message;
  const node = document.querySelector("#form-error");
  if (!node) {
    render();
    return;
  }
  node.hidden = false;
  node.textContent = message;
}

// Keep the dashboard self-contained on offline LANs.
const ICONS = {
  moon: "M21 14A9.5 9.5 0 0 1 10 3 9 9 0 1 0 21 14Z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19m0-14-1.5 1.5m-11 11L5 19",
  dashboard: "M3 4a1 1 0 0 1 1-1h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Zm11 0a1 1 0 0 1 1-1h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1ZM3 15a1 1 0 0 1 1-1h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Zm11 0a1 1 0 0 1 1-1h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1Z",
  media: "M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm-2 12 5-5 4 4 3-3 6 6M17 8.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Z",
  playlists: "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Zm2-3v5m10-5v5M3 10h18M8 14h2m4 0h2m-8 3h2",
  screens: "M4 4h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm8 13v4m-5 0h10",
  logout: "M10 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h5m6-13 5 5-5 5M9 12h12",
  lock: "M7 10V7a5 5 0 0 1 10 0v3m-11 0h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2Zm6 4v3",
  eye: "M2 12Q12-4 22 12Q12 28 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  hide: "m3 3 18 18M9 5q7-2 13 7l-3 4M6 7l-4 5q6 10 15 6",
  plus: "M5 12h14M12 5v14",
  right: "m9 5 7 7-7 7",
  left: "m15 5-7 7 7 7",
  arrow: "M4 12h16m-7-7 7 7-7 7",
  refresh: "M20 10a8 8 0 1 0-.8 6M20 4v6h-6",
  search: "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0ZM15 15l6 6",
  trash: "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
  upload: "M12 16V3m-5 5 5-5 5 5M4 14v5q0 2 2 2h12q2 0 2-2v-5",
  cloud: "M6 17a4.5 4.5 0 0 1-.3-9A6.5 6.5 0 0 1 18 8a4.5 4.5 0 0 1 0 9m-6 4V10m-4 4 4-4 4 4",
  video: "M3 5h12v14H3zM15 10l6-4v12l-6-4",
  close: "M6 6l12 12M6 18 18 6",
  power: "M12 2v9M7 5a9 9 0 1 0 10 0",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2",
  user: "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21a8 6 0 0 1 16 0",
  play: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM10 8l6 4-6 4Z",
  check: "m5 12 5 5 9-10",
};

function icon(name) {
  return `<svg class="icon" aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="${ICONS[name]}"/></svg>`;
}

function applyTheme(dark) {
  document.documentElement.classList.toggle("dark", dark);
  document.querySelector('meta[name="theme-color"]').content = dark ? "#161514" : "#f8f7f4";
}

function themeButton() {
  const dark = document.documentElement.classList.contains("dark");
  const title = dark ? "切换到浅色模式" : "切换到深色模式";
  return `<button class="icon-btn" type="button" data-action="theme" title="${title}" aria-label="${title}">${icon(dark ? "sun" : "moon")}</button>`;
}

function render() {
  const root = document.querySelector("#app");
  if (!state.me) {
    root.innerHTML = loginHtml();
    return;
  }
  const links = [
    ["dashboard", "#/", "总览"],
    ["media", "#/media", "素材库"],
    ["playlists", "#/playlists", "播放排期"],
    ["screens", "#/screens", "屏幕管理"],
  ];
  const nav = links.map(([id, href, label]) => {
    const current = state.view === id || state.view + "s" === id;
    return `<a href="${href}" ${current ? 'aria-current="page"' : ""}>${icon(id)}${label}</a>`;
  }).join("");
  root.innerHTML = `
    <div class="layout">
      <aside class="sider">
        <a class="brand" href="#/">
          <img class="seal" src="/assets/favicon.svg?v=2" alt="" />
          <div><h1>循环展播</h1><span lang="en">LobbyLoop</span></div>
        </a>
        <nav class="nav" aria-label="主导航">${nav}</nav>
        <div class="account">
          <span class="avatar">${icon("user")}</span>
          <div>管理员<small>v${esc(state.me.version)}</small></div>
          ${themeButton()}
          <button class="icon-btn" type="button" data-action="logout" title="退出登录" aria-label="退出登录">${icon("logout")}</button>
        </div>
      </aside>
      <main class="main" aria-busy="${state.loading}">
        ${state.me.password_warning ? `<p class="banner">${esc(state.me.password_warning)}</p>` : ""}
        <p id="flash" class="flash" role="status">${esc(state.flash)}</p>
        <p id="form-error" class="error" role="alert"${state.error ? "" : " hidden"}>${esc(state.error)}</p>
        ${state.loading && !state.data ? `<p class="quiet" role="status">正在读取…</p>` : viewHtml()}
      </main>
    </div>`;
  if (state.view === "playlist" && drafts.size) {
    for (const form of root.querySelectorAll("form[data-form=item], #playlist-form")) {
      const draft = drafts.get(form.dataset.id || "settings");
      if (!draft) continue;
      for (const field of form.querySelectorAll("input")) {
        const key = inputKey(field);
        if (draft.has(key)) field[inputProperty(field)] = draft.get(key);
      }
      trackDraft(form);
    }
  }
}

function loginHtml() {
  const health = state.health;
  return `
    <main class="login-wrap">
      ${themeButton()}
      <form class="login-card stack" data-form="login">
        <img class="seal" src="/assets/favicon.svg?v=2" alt="" />
        <div><h1>循环展播</h1><p class="wordmark" lang="en">LobbyLoop</p></div>
        ${health?.password_warning ? `<p class="banner">${esc(health.password_warning)}</p>` : ""}
        ${state.error ? `<p class="error" role="alert">${esc(state.error)}</p>` : ""}
        ${uploads?.pause ? '<p class="banner">登录已过期，上传已暂停。请登录后继续。</p>' : ""}
        ${drafts.size ? '<p class="banner">登录已过期，修改已保留。请登录后重新保存。</p>' : ""}
        <div class="password">
          ${icon("lock")}
          <input name="password" type="password" aria-label="管理密码" placeholder="管理密码" autocomplete="current-password" required />
          <button type="button" class="icon-btn" aria-label="显示密码" data-action="reveal">${icon("eye")}</button>
        </div>
        <button class="btn" type="submit">登录后台 ${icon("arrow")}</button>
      </form>
      ${health ? `<p class="server-clock">${esc(health.timezone)} · ${esc(clockText(health.time))}</p>` : ""}
    </main>`;
}

function viewHtml() {
  if (state.view === "dashboard") return dashboardHtml();
  if (state.view === "media") return mediaHtml();
  if (state.view === "playlists") return playlistListHtml();
  if (state.view === "playlist") return playlistHtml();
  if (state.view === "screens") return screenListHtml();
  if (state.view === "screen") return screenHtml();
  return dashboardHtml();
}

function powerLabel(row) {
  if (row.power_source === "override" && row.power_mode === "blackout") return "临时息屏";
  if (row.power_source === "override") return "临时播放";
  if (row.power_mode === "blackout") return "时间表 · 息屏";
  if (row.power_source === "schedule_no_blackout" && row.schedule_playing === false) return "到了关闭时间，但没开黑屏";
  return "时间表 · 播放";
}

function dashboardHtml() {
  const data = state.data;
  if (!data) return "";
  const screens = data.screens || [];
  const online = screens.filter((row) => row.online).length;
  const counts = [
    ["screens", "在线屏幕", online, `<small> / ${screens.length}</small>`],
    ["media", "素材总数", data.media_count, ""],
    ["playlists", "播放排期", data.playlist_count, ""],
  ];
  const stats = counts.map(([key, label, number, suffix]) => `
    <a href="#/${key}" class="stat">
      <span class="symbol">${icon(key)}</span>
      <div><span>${label}</span><strong>${esc(number)}${suffix}</strong></div>
      ${icon("right")}
    </a>`).join("");
  const cards = screens.map((screen) => {
    const status = screen.online ? "在线" : screen.last_seen ? "离线" : "未连接";
    const label = screen.online ? MODE[screen.playback_mode] : "上次播放";
    const content = screen.current_media_name
      ? `${esc(label || "播放内容")} · ${esc(screen.current_media_name)}`
      : esc(MODE[screen.playback_mode] || "等待播放器连接");
    const next = screen.next_event;
    return `
      <a class="card display-card" href="#/screens/${esc(screen.id)}">
        <div class="card-head">
          <h3>${esc(screen.name)}</h3>
          <span class="pill ${screen.online ? "ok" : ""}"><i class="dot"></i>${status}</span>
        </div>
        <p class="screen-id">${esc(screen.id)}${screen.last_seen ? " · " + esc(ago(screen.last_seen)) : ""}</p>
        <p class="playing">${icon("play")}<span>${content}</span></p>
        <p class="power-info">${icon("clock")}<span>${esc(powerLabel(screen))}
          ${next ? `<small>${next.kind === "on" ? "下次开机" : "下次关机"} ${esc(clockText(next.at))}</small>` : ""}
        </span>${icon("right")}</p>
      </a>`;
  }).join("");
  const logs = (data.recent_logs || []).map(logItem).join("");
  return `
    <header class="hero">
      <h2>展播总览</h2>
      <div class="server-time">${esc(clockText(data.server_time))} · ${esc(data.timezone)}
        <button class="icon-btn" type="button" data-action="refresh" title="刷新总览" aria-label="刷新总览">${icon("refresh")}</button>
      </div>
    </header>
    <div class="stats panel">${stats}</div>
    <section class="block">
      <div class="section-title"><h3>屏幕状态</h3><a href="#/screens">管理屏幕${icon("right")}</a></div>
      <div class="cards">${cards || `<a class="panel" href="#/screens">添加第一块屏幕</a>`}</div>
    </section>
    <section class="block">
      <h3>最近的电源记录</h3>
      <ul class="logs panel">${logs || `<li class="empty">${icon("power")}还没有电源记录</li>`}</ul>
    </section>`;
}

function logItem(row) {
  return `<li>
    <span class="symbol ${row.success ? "ok" : "fail"}" aria-label="${row.success ? "成功" : "失败"}">${icon(row.success ? "check" : "close")}</span>
    <div><strong>${esc(row.screen_name || row.screen_id || "")} · ${esc(ACTION[row.action] || row.action)}</strong>
    <p class="quiet">${esc(row.method)} · ${esc(row.message)}</p></div>
    <time>${esc(clockText(row.created_at))}</time>
  </li>`;
}

function thumbnail(item) {
  return `<span class="thumb">
    ${icon(item.kind === "video" ? "video" : "media")}
    ${item.thumb ? `<img alt="" loading="lazy" src="${esc(item.thumb)}" />` : ""}
    ${item.kind === "video" ? `<span class="duration">${icon("video")}${item.duration_ms ? formatDuration(item.duration_ms) : "视频"}</span>` : ""}
  </span>`;
}

function mediaHtml() {
  const items = state.data?.media || [];
  const cards = items.map((item) => `
    <article class="card media-card" data-kind="${esc(item.kind)}">
      <button type="button" class="preview-btn" data-action="preview" data-id="${esc(item.id)}" aria-label="预览 ${esc(item.name)}">
        ${thumbnail(item)}
      </button>
      <div class="meta">
        <div><strong title="${esc(item.name)}">${esc(item.name)}</strong>
          <small>${item.kind === "video" ? "视频" : "图片"} · ${esc(bytes(item.size_bytes))}</small></div>
        <button class="icon-btn" type="button" aria-label="删除 ${esc(item.name)}" title="删除" data-action="delete-media" data-id="${esc(item.id)}" data-name="${esc(item.name)}">${icon("trash")}</button>
      </div>
    </article>`).join("");
  return `
    <div class="page-head">
      <div><h2>素材库</h2><p class="quiet">${items.length} 个素材 · ${bytes(items.reduce((size, item) => size + item.size_bytes, 0))}</p></div>
      <button class="btn" type="button" data-action="upload">${icon("upload")}上传素材</button>
      <input id="file" type="file" hidden accept="image/jpeg,image/png,image/webp,video/mp4,video/webm,video/quicktime,.mkv" multiple />
    </div>
    <button class="drop" id="drop" type="button" data-action="upload">
      <span class="symbol">${icon("cloud")}</span>
      <span><strong>拖放图片或视频到这里，或点击选择</strong>
        <small>JPG、PNG、WEBP、MP4、WEBM、MKV、MOV</small></span>
    </button>
    <div id="upload-status" role="status">${uploadStatus()}</div>
    ${items.length ? `
      <div class="tools">
        <div class="segments" role="group" aria-label="素材类型">
          ${[["all", "全部"], ["image", "图片"], ["video", "视频"]].map(([key, text]) =>
            `<button type="button" data-action="filter" data-kind="${key}" aria-pressed="${key === "all"}">${text}</button>`).join("")}
        </div>
        <label class="search">${icon("search")}<input type="search" id="media-search" aria-label="搜索素材" placeholder="搜索素材" /></label>
      </div>
      <div class="media-grid">${cards}</div>
      <p class="empty" id="no-matches" hidden>没有匹配的素材</p>`
    : `<section class="block"><h3>还没有素材</h3><p class="quiet">上传一张图片或一段视频，就可以开始排期。</p></section>`}
    <p class="help">图片建议使用 1920 × 1080，视频建议使用 H.264 编码，支持 1080p 和 4K。</p>`;
}

function filterMedia() {
  const term = document.querySelector("#media-search").value.trim().toLowerCase();
  const kind = document.querySelector('.segments [aria-pressed="true"]').dataset.kind;
  let count = 0;
  document.querySelectorAll(".media-card").forEach((card) => {
    const match = card.querySelector("strong").textContent.toLowerCase().includes(term);
    card.hidden = !match || (kind !== "all" && kind !== card.dataset.kind);
    if (!card.hidden) count += 1;
  });
  document.querySelector("#no-matches").hidden = count > 0;
}

function previewMedia(id) {
  const item = state.data.media.find((row) => row.id === id);
  if (!item) return;
  const dialog = document.querySelector("#preview");
  const src = `/api/media/${encodeURIComponent(id)}/file`;
  dialog.innerHTML = `
    <form method="dialog" class="card-head">
      <strong id="preview-title">${esc(item.name)}</strong>
      <button class="icon-btn" type="submit" aria-label="关闭预览">${icon("close")}</button>
    </form>
    ${item.kind === "video"
      ? `<video controls playsinline src="${src}"></video>`
      : `<img src="${src}" alt="${esc(item.name)}" />`}
    <p class="error" hidden>浏览器无法预览此素材。</p>`;
  dialog.querySelector("img,video").addEventListener("error", (event) => {
    event.target.hidden = true;
    dialog.querySelector(".error").hidden = false;
  });
  dialog.showModal();
}

function formatDuration(ms) {
  const total = Math.round(ms / 1000);
  const minutes = Math.floor(total / 60);
  return `${minutes}:${String(total % 60).padStart(2, "0")}`;
}

function playlistListHtml() {
  const rows = state.data?.playlists || [];
  const cards = rows.map((row) => `
    <a class="list-row" href="#/playlists/${esc(row.id)}">
      <span class="symbol">${icon("playlists")}</span>
      <div class="grow"><strong>${esc(row.name)}</strong>
        <small>${row.item_count} 条 · 优先级 ${row.priority}${row.exclusive ? " · 独占" : ""} · ${row.screen_ids.length ? esc(row.screen_ids.join("、")) : "未指定屏幕"}</small></div>
      <span class="pill ${row.enabled ? "ok" : ""}">${row.enabled ? "已启用" : "已停用"}</span>
      ${icon("right")}
    </a>`).join("");
  return `
    <div class="page-head"><div><h2>播放排期</h2>
      <p class="quiet">独占排期有内容可播时，会临时替代日常排期。</p></div></div>
    <form class="panel create" data-form="create-playlist">
      <label class="field">新排期名称
        <input name="name" required placeholder="例如日常氛围、春节活动" />
      </label>
      <button class="btn" type="submit">${icon("plus")}建立排期</button>
    </form>
    <section class="block"><h3>全部排期</h3>
      <div class="panel list">${cards || `<p class="empty">新建排期后，就能选择屏幕并添加素材。</p>`}</div>
    </section>`;
}

function weekdayChecks(selected) {
  const set = new Set(selected && selected.length ? selected : [0, 1, 2, 3, 4, 5, 6]);
  return WD.map((label, index) => `
    <label class="chip"><input type="checkbox" name="wd" value="${index}" ${set.has(index) ? "checked" : ""}/> ${label}</label>
  `).join("");
}

function dateRangeText(start, end) {
  if (start && end) return `${start} 至 ${end}`;
  if (start) return `${start} 起`;
  if (end) return `至 ${end}`;
  return "";
}

function itemScheduleText(item) {
  const date = dateRangeText(item.start_date, item.end_date) || "不限日期";
  const rawDays = Array.isArray(item.weekdays) && item.weekdays.length
    ? [...new Set(item.weekdays.map(Number).filter((d) => Number.isInteger(d) && d >= 0 && d <= 6))].sort((a, b) => a - b)
    : [0, 1, 2, 3, 4, 5, 6];
  const days = rawDays.length === 7 ? "每天" : rawDays.map((d) => WD[d]).join("、");
  const windowText = item.window_start && item.window_end
    ? `${item.window_start}–${item.window_end}`
    : item.window_start
      ? `${item.window_start} 起`
      : item.window_end
        ? `至 ${item.window_end}`
        : "全天";
  return `${date} · ${days} · ${windowText}`;
}

function duplicateNotice(row) {
  const dates = dateRangeText(row.start_date, row.end_date) || "不限";
  const count = Array.isArray(row.items) ? row.items.length : 0;
  const itemsPart = count ? `及 ${count} 条内容的日期、星期与时段设置` : "（当前无条目）";
  return `已复制为草稿：默认停用、未绑定屏幕；已沿用排期日期（${dates}）${itemsPart}。核对无误后再绑定屏幕并启用。`;
}

function kindLabel(kind) {
  if (kind === "image") return "图片";
  if (kind === "video") return "视频";
  return kind || "素材";
}

function previewSourceLabel(source, mode) {
  if (source === "override") return mode === "blackout" ? "临时息屏" : "临时播放";
  if (source === "schedule") return mode === "blackout" ? "计划黑屏时段" : "计划播放时段";
  if (source === "default" || source === "none" || !source) return "默认排期规则";
  return String(source);
}

function defaultPreviewClock() {
  const iso = state.health?.time;
  const match = typeof iso === "string" && iso.match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/);
  if (match) return { date: match[1], time: match[2] };
  const tz = state.health?.timezone;
  if (tz && typeof Intl !== "undefined" && Intl.DateTimeFormat) {
    try {
      const parts = Object.fromEntries(
        new Intl.DateTimeFormat("en-CA", {
          timeZone: tz,
          year: "numeric",
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          hourCycle: "h23",
        }).formatToParts(new Date()).map((part) => [part.type, part.value])
      );
      if (parts.year && parts.month && parts.day && parts.hour && parts.minute) {
        return { date: `${parts.year}-${parts.month}-${parts.day}`, time: `${parts.hour}:${parts.minute}` };
      }
    } catch {}
  }
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return {
    date: `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`,
    time: `${pad(now.getHours())}:${pad(now.getMinutes())}`,
  };
}

function timePreviewResultHtml() {
  if (timePreview.loading) return `<p class="quiet" role="status">正在按服务器时区预测排期…</p>`;
  if (timePreview.error) return `<p class="error" role="alert">${esc(timePreview.error)}</p>`;
  const res = timePreview.result;
  if (!res) return "";
  const blackout = res.mode === "blackout";
  const items = Array.isArray(res.items) ? res.items : [];
  const covered = Array.isArray(res.covered) ? res.covered : [];
  const tz = res.timezone || state.health?.timezone || "";
  const atText = clockText(res.at) || res.at || "";
  const sourceText = previewSourceLabel(res.source, res.mode);
  const renderList = (list, isCovered) => list.map((item, index) => `
    <li class="preview-item">
      ${isCovered ? "" : `<span class="ordinal">${index + 1}</span>`}
      <div class="grow">
        <strong>${esc(item.name)}</strong>
        <small>
          <a href="#/playlists/${esc(encodeURIComponent(item.playlist_id || ""))}">${esc(item.playlist_name || item.playlist_id || "未命名排期")}</a>
          · ${esc(kindLabel(item.kind))}${item.exclusive ? " · 独占" : ""}
        </small>
      </div>
      ${isCovered ? `<span class="pill">被覆盖</span>` : (item.exclusive ? `<span class="pill sent">独占</span>` : "")}
    </li>`).join("");
  return `
    <div class="stack">
      <div class="preview-meta">
        <div class="preview-meta-info">
          <strong>${esc(res.screen_name || res.screen_id)} <span class="screen-id">(${esc(res.screen_id)})</span></strong>
          <small>预测时间：${esc(atText)}${tz ? ` · ${esc(tz)}` : ""} · ${esc(sourceText)}</small>
        </div>
        <span class="pill ${blackout ? "fail" : "ok"}">${blackout ? "黑屏" : "应播内容"}</span>
      </div>
      <p class="quiet">排期预测仅供参考，不代表电视当前实际播放状态。</p>
      ${blackout ? `
        <div class="preview-blackout" role="status">
          <strong>黑屏原因</strong>
          <p>${esc(res.reason || "该时刻处于黑屏状态")}</p>
        </div>
      ` : `
        <p class="preview-reason"><strong>预测原因：</strong>${esc(res.reason || "按当前生效排期播放")}</p>
      `}
      ${res.overlap ? `<p class="banner preview-overlap" role="alert">重叠提醒：该时刻至少有两份不同独占排期同时生效，请核对优先级与排期时间。</p>` : ""}
      ${blackout ? `<p class="quiet">黑屏时段无应播素材。</p>` : `
        <div class="preview-section">
          <h4>应播内容 · ${items.length} 条</h4>
          ${items.length ? `<ol class="preview-items">${renderList(items, false)}</ol>` : `<p class="quiet">该时刻没有命中的可播素材。</p>`}
        </div>
      `}
      ${covered.length ? `
        <div class="preview-section">
          <h4>因独占被覆盖的普通内容 · ${covered.length} 条</h4>
          <ul class="preview-items covered">${renderList(covered, true)}</ul>
        </div>
      ` : ""}
    </div>`;
}

function renderTimePreviewResult() {
  const node = document.querySelector("#time-preview-result");
  if (node) node.innerHTML = timePreviewResultHtml();
}

function onTimePreviewInput(form, target) {
  if (target && (target.name === "screen_id" || target.name === "date" || target.name === "time")) {
    timePreview[target.name] = target.value;
  }
  timePreview.token += 1;
  timePreview.loading = false;
  timePreview.result = null;
  timePreview.error = "";
  const submit = form?.querySelector?.("button[type=submit]");
  if (submit) submit.disabled = false;
  renderTimePreviewResult();
}

function timePreviewSectionHtml(rows) {
  const defaults = defaultPreviewClock();
  const selectedScreen = rows.some((screen) => screen.id === timePreview.screen_id)
    ? timePreview.screen_id
    : (rows[0]?.id || "");
  if (!timePreview.date) timePreview.date = defaults.date;
  if (!timePreview.time) timePreview.time = defaults.time;
  timePreview.screen_id = selectedScreen;
  const screenOptions = rows.length
    ? rows.map((screen) => `<option value="${esc(screen.id)}" ${screen.id === selectedScreen ? "selected" : ""}>${esc(screen.name)} (${esc(screen.id)})</option>`).join("")
    : `<option value="">暂无屏幕</option>`;
  const tzNote = state.health?.timezone ? `（${esc(state.health.timezone)}）` : "";
  const disabled = rows.length ? "" : "disabled";
  return `
    <section class="block">
      <h3>指定时间预览</h3>
      <div class="panel stack">
        <p class="quiet">按服务器时区${tzNote}预测屏幕在指定时刻的应播内容，仅用于排期预演，不代表实际播放，也不会下发控制命令。</p>
        <form class="preview-form" data-form="time-preview">
          <label class="field">屏幕
            <select name="screen_id" required ${disabled}>${screenOptions}</select>
          </label>
          <label class="field">日期
            <input name="date" type="date" required value="${esc(timePreview.date)}" ${disabled} />
          </label>
          <label class="field">时间
            <input name="time" type="time" required value="${esc(timePreview.time)}" ${disabled} />
          </label>
          <button class="btn" type="submit" ${disabled}>${icon("clock")}预览排期</button>
        </form>
        <div id="time-preview-result" class="preview-result" aria-live="polite">${timePreviewResultHtml()}</div>
      </div>
    </section>`;
}

function matchesName(item, query) {
  return item.name.toLowerCase().includes(query.trim().toLowerCase());
}

const filenameSort = new Intl.Collator("zh-CN", { numeric: true, sensitivity: "base" });

function pickerMedia() {
  if (editor.order === "selected") return state.media;
  return [...state.media].sort((a, b) => filenameSort.compare(a.name, b.name));
}

function selectionOrder() {
  if (editor.order === "selected") return [...editor.selection];
  return pickerMedia().filter(item => editor.selection.has(item.id)).map(item => item.id);
}

function pickerRows() {
  return pickerMedia().map(item => `<label class="pick" ${matchesName(item, editor.mediaQuery) ? "" : "hidden"}>
    <input name="media" type="checkbox" value="${esc(item.id)}" ${editor.selection.has(item.id) ? "checked" : ""} />
    ${thumbnail(item)}<span>${esc(item.name)}</span>
  </label>`).join("");
}

function pickerHtml() {
  const media = state.media;
  const count = editor.selection.size;
  const open = editor.pickerOpen ?? !state.data.items.length;
  return `<details id="picker" class="panel" ${open ? "open" : ""}>
    <summary>${icon("plus")}加入素材 <small id="picked-count">已选 ${count} / ${media.length}</small></summary>
    ${media.length ? `<form data-form="add-item" class="stack">
      <div class="btn-row">
        <label class="search grow">${icon("search")}<input type="search" id="picker-search" aria-label="搜索素材库" placeholder="搜索素材库" value="${esc(editor.mediaQuery)}" /></label>
        <button type="button" class="btn ghost" data-action="select-results">全选当前结果</button>
        <button type="button" class="btn ghost" data-action="clear-selection">清空</button>
      </div>
      <div class="picker-list" role="group" aria-label="可选素材">
        ${pickerRows()}
      </div>
      <p class="quiet" id="picker-empty" ${media.some(item => matchesName(item, editor.mediaQuery)) ? "hidden" : ""}>没有匹配的素材</p>
      <div class="btn-row">
        <label class="field">加入顺序
          <select id="add-order"><option value="selected">按选择顺序</option>
            <option value="name" ${editor.order === "name" ? "selected" : ""}>按文件名（1、2、10）</option></select>
        </label>
        <button class="btn" type="submit" ${count ? "" : "disabled"}>加入排期（${count}）</button>
      </div>
      <p role="alert" class="batch-error"></p>
    </form>` : `<p>素材库是空的。<a href="#/media">先去上传</a>。</p>`}
  </details>`;
}

function updatePicker() {
  const form = document.querySelector('[data-form="add-item"]');
  const count = editor.selection.size;
  document.querySelector("#picked-count").textContent = `已选 ${count} / ${state.media.length}`;
  const submit = form.querySelector("button[type=submit]");
  submit.disabled = !count || editor.busy;
  submit.textContent = `加入排期（${count}）`;
  let matches = 0;
  const media = pickerMedia();
  form.querySelectorAll(".pick").forEach((label, index) => {
    const item = media[index];
    label.hidden = !matchesName(item, editor.mediaQuery);
    label.querySelector("input").checked = editor.selection.has(item.id);
    if (!label.hidden) matches++;
  });
  document.querySelector("#picker-empty").hidden = matches > 0;
}

function itemTiming(item, defaultSeconds) {
  if (item.kind === "image") return `图片 · ${item.duration_sec ?? defaultSeconds} 秒`;
  return item.duration_sec ? `视频 · ${item.duration_sec} 秒` : "视频 · 播完";
}

function loopEstimate(items, defaultSeconds) {
  let ms = 0;
  let unknown = 0;
  for (const item of items) {
    if (item.kind === "image") ms += (item.duration_sec ?? defaultSeconds) * 1000;
    else if (item.duration_ms > 0) ms += Math.min(item.duration_ms, (item.duration_sec ?? Infinity) * 1000);
    else unknown++;
  }
  return `全部播放一轮约 ${formatDuration(ms)}${unknown ? `，未计入 ${unknown} 条时长未知的视频` : ""}`;
}

function playlistHtml() {
  const row = state.data;
  if (!row) return "";
  const screenChecks = (state.screens || []).map((screen) => `
    <label class="chip"><input type="checkbox" name="screen" value="${esc(screen.id)}" ${row.screen_ids.includes(screen.id) ? "checked" : ""}/> ${esc(screen.name)}</label>
  `).join("") || `<p class="quiet">还没有屏幕。</p>`;
  const defaultSeconds = row.default_image_duration ?? 10;
  const imageCount = row.items.filter(item => item.kind === "image").length;
  const items = row.items.map((item, index) => `
    <article class="entry" ${matchesName(item, editor.itemQuery) ? "" : "hidden"}>
      <div class="entry-head">
        <button class="expand" type="button" data-action="expand" data-id="${esc(item.id)}"
          aria-expanded="${editor.expanded.has(item.id)}" aria-controls="edit-${esc(item.id)}">
          <span class="ordinal">${index + 1}</span>${thumbnail(item)}
          <span class="entry-name"><strong title="${esc(item.name)}">${esc(item.name)}</strong>
            <small><span class="timing">${itemTiming(item, defaultSeconds)}</span><span class="dirty"> · 未保存</span></small>
            <small class="entry-schedule">${esc(itemScheduleText(item))}</small>
          </span>${icon("right")}
        </button>
        <button class="btn ghost" type="button" data-action="top" data-id="${esc(item.id)}" ${index === 0 ? "disabled" : ""}>置顶</button>
      </div>
      <div class="entry-body stack" id="edit-${esc(item.id)}" ${editor.expanded.has(item.id) ? "" : "hidden"}>
        <form class="btn-row jump" data-form="position" data-id="${esc(item.id)}">
          <label>移至第 <input type="number" aria-label="目标序号" name="position" min="1" max="${row.items.length}" value="${index + 1}" required /> 位</label>
          <button class="btn ghost" type="submit">移动</button>
          <button class="btn ghost" type="button" data-action="move" data-id="${esc(item.id)}" data-dir="-1" ${index === 0 ? "disabled" : ""}>上移</button>
          <button class="btn ghost" type="button" data-action="move" data-id="${esc(item.id)}" data-dir="1" ${index === row.items.length - 1 ? "disabled" : ""}>下移</button>
        </form>
        <form class="item stack" data-form="item" data-id="${esc(item.id)}">
          <span class="draft-note" role="status"></span>
          <label class="field">停留秒数（图片默认 ${defaultSeconds} 秒，视频留空播完）
            <input name="duration_sec" type="number" min="1" max="3600" value="${item.duration_sec ?? ""}" />
          </label>
          <div class="btn-row">
            <label class="field">开始日期 <input name="start_date" type="date" value="${esc(item.start_date || "")}" /></label>
            <label class="field">结束日期 <input name="end_date" type="date" value="${esc(item.end_date || "")}" /></label>
          </div>
          <div class="btn-row">
            <label class="field">每天开始 <input name="window_start" type="time" value="${esc(item.window_start || "")}" /></label>
            <label class="field">每天结束 <input name="window_end" type="time" value="${esc(item.window_end || "")}" /></label>
          </div>
          <div class="checks">${weekdayChecks(item.weekdays)}</div>
          <div class="btn-row item-actions">
            <button class="btn" type="submit">保存这条</button>
            <button class="btn ghost" type="button" data-action="delete-item" data-id="${esc(item.id)}">移除</button>
          </div>
        </form>
      </div>
    </article>`).join("");
  return `
    <a class="back" href="#/playlists">${icon("left")}播放排期</a>
    <div class="page-head">
      <div>
        <h2>${esc(row.name)}</h2>
        <p class="quiet">日期留空表示不限，时段留空表示全天。到结束时刻即切换下一条。</p>
      </div>
      <div class="row-actions">
        <button class="btn ghost" type="button" data-action="duplicate-playlist">复制为草稿</button>
        <button class="btn danger" type="button" data-action="delete-playlist">删除排期</button>
      </div>
    </div>
    ${editor.notice ? `<p id="duplicate-notice" class="banner" role="status">${esc(editor.notice)}</p>` : ""}
    <form id="playlist-form" class="panel stack settings" data-form="playlist">
      <label class="field">名称 <input name="name" value="${esc(row.name)}" required /></label>
      <div class="checks">
        <label class="chip"><input type="checkbox" name="enabled" ${row.enabled ? "checked" : ""}/> 启用</label>
        <label class="chip"><input type="checkbox" name="exclusive" ${row.exclusive ? "checked" : ""}/> 独占（节日活动）</label>
      </div>
      <label class="field">优先级，数字越大越靠前
        <input name="priority" type="number" min="-20" max="100" value="${row.priority}" />
      </label>
      <div class="btn-row">
        <label class="field">排期开始 <input name="start_date" type="date" value="${esc(row.start_date || "")}" /></label>
        <label class="field">排期结束 <input name="end_date" type="date" value="${esc(row.end_date || "")}" /></label>
      </div>
      <div>
        <p class="quiet">播放到这些屏幕</p>
        <div class="checks">${screenChecks}</div>
      </div>
      <span class="draft-note" role="status"></span>
      <button class="btn" type="submit">保存排期</button>
    </form>
    <div class="block section-title"><h3>播放内容 · ${row.items.length} 条</h3></div>
    ${pickerHtml()}
    ${items ? `<section class="panel sequence">
      <div class="btn-row sequence-tools">
        <label class="search grow">${icon("search")}<input type="search" id="item-search" aria-label="搜索排期内容" placeholder="搜索排期内容" value="${esc(editor.itemQuery)}" /></label>
        ${imageCount ? `<form class="btn-row" data-form="image-duration">
          <label>图片时长 <input type="number" name="seconds" min="1" max="3600" required value="${esc(editor.seconds)}" /> 秒</label>
          <button class="btn" type="submit">应用到全部 ${imageCount} 张图片</button>
          <p role="alert" class="batch-error"></p>
        </form>` : ""}
      </div>
      <p id="loop-estimate" class="quiet">${loopEstimate(row.items, defaultSeconds)}</p>
      <p id="items-empty" class="empty" ${row.items.some(item => matchesName(item, editor.itemQuery)) ? "hidden" : ""}>没有匹配的排期内容</p>
      ${items}
    </section>` : ""}`;
}

function screenListHtml() {
  const rows = state.data?.screens || [];
  const cards = rows.map((screen) => `
    <a class="list-row" href="#/screens/${esc(screen.id)}">
      <span class="symbol">${icon("screens")}</span>
      <div class="grow"><strong>${esc(screen.name)}</strong>
        <small>${esc(screen.id)} · ${esc(screen.tv_ip || "未设置电视 IP")}</small></div>
      ${icon("right")}
    </a>`).join("");
  return `
    <div class="page-head"><div><h2>屏幕管理</h2>
      <p class="quiet">每台电视使用一个独立编号。请在播放器中填写相同的编号。</p></div></div>
    <form class="panel create" data-form="create-screen">
      <label class="field">屏幕编号
        <input name="id" required placeholder="例如 lobby" pattern="[a-z][a-z0-9\\-]{0,31}" title="以小写字母开头，限小写字母、数字和短横线，最多 32 个字符" />
      </label>
      <label class="field">屏幕名称 <input name="name" required placeholder="例如走廊屏" /></label>
      <button class="btn" type="submit">${icon("plus")}添加屏幕</button>
    </form>
    <section class="block"><h3>全部屏幕</h3><div class="panel list">${cards || `<p class="empty">还没有屏幕</p>`}</div></section>
    ${timePreviewSectionHtml(rows)}`;
}

function lastSuccessText(row) {
  if (!row) return "还没有一次成功的开关机记录。";
  const method = { adb: "网络 ADB", wol: "网络唤醒", mitv: "小米 6095", app: "播放器" }[row.method] || row.method;
  const action = ACTION[row.action] || row.action;
  return `上次成功：${method} · ${action} · ${clockText(row.created_at)}。${row.message || ""}`;
}

function originAdvice() {
  const origin = location.origin;
  const lan = /^(https?:\/\/)(10\.|192\.168\.|172\.(1[6-9]|2\d|3[0-1])\.)/.test(origin);
  if (lan) {
    return `电视里的服务器地址填 ${origin} 。播放器只走局域网。`;
  }
  return "请填写电视能访问的服务器局域网地址和端口（默认 8780）。电视和服务器在不同设备上时，不能填 localhost。";
}

function screenHtml() {
  const data = state.data;
  if (!data || !data.screen) return "";
  const screen = data.screen;
  const beat = data.heartbeat;
  const preview = data.preview || { power: {}, items: [] };
  const active = (preview.items || []).filter((item) => item.active);
  let nowPlaying;
  if (preview.power && preview.power.mode === "blackout") {
    nowPlaying = "现在应息屏，不播出内容。";
  } else if (!active.length) {
    nowPlaying = "现在没有到点的内容，电视会停在品牌画面。";
  } else {
    nowPlaying = "现在应播：" + active.map((item) => item.name).join("、");
  }
  const days = (data.schedules || []).map((day) => `
    <div class="day-row">
      <label class="chip"><input type="checkbox" name="enabled-${day.weekday}" ${day.enabled ? "checked" : ""}/> ${WD[day.weekday]}</label>
      <label class="field">开 <input type="time" name="on-${day.weekday}" value="${esc(day.on_time || "")}" /></label>
      <label class="field">关 <input type="time" name="off-${day.weekday}" value="${esc(day.off_time || "")}" /></label>
    </div>`).join("");
  const diags = Object.entries(data.diagnostics || {}).map(([method, row]) => `
    <article class="card">
      <strong>${esc(METHOD[method] || method)}</strong>
      <div style="margin-top:8px">${pill(row.status)}</div>
      <p>${esc(row.detail || "还没有测过")}</p>
    </article>`).join("");
  const logs = (data.logs || []).map(logItem).join("") || `<li class="quiet">还没有记录。</li>`;
  const beatText = beat
    ? `${beat.online ? "在线" : "离线"} · ${ago(beat.reported_at)} · ${MODE[beat.mode] || beat.mode || "—"} · ${beat.current_media_name || "未报告内容"} · 缓存 ${beat.cache_count ?? "—"} 个 / ${bytes(beat.cache_bytes)} · 剩余 ${bytes(beat.free_bytes)} · ${beat.device_admin ? "已授权设备管理员" : "未授权设备管理员"}`
    : "电视还没有连过来。";
  return `
    <a class="back" href="#/screens">${icon("left")}屏幕管理</a>
    <div class="page-head">
      <div>
        <h2>${esc(screen.name)}</h2>
        <p class="quiet">编号 ${esc(screen.id)} · ${esc(clockText(data.server_time))} ${esc(data.timezone)}</p>
      </div>
      ${screen.id === "main" ? "" : `<button class="btn danger" type="button" data-action="delete-screen">删除屏幕</button>`}
    </div>
    <section class="panel">
      <h3>播放器设置</h3>
      <p>${esc(originAdvice())}</p>
      <p>屏幕编号填 <code>${esc(screen.id)}</code>。按遥控器菜单键，或连续按五次方向上键（每次间隔不超过 2 秒），打开电视上的设置。</p>
      ${state.me.tv_token_required ? `<p>服务器开了播放器令牌。电视设置里的「访问令牌」要和服务器上的 TV_API_TOKEN 一致。</p>` : ""}
      <p>${esc(nowPlaying)}</p>
      <p class="quiet">心跳：${esc(beatText)}</p>
    </section>
    <form id="screen-form" class="panel stack settings" data-form="screen">
      <h3>电视和开关方式</h3>
      <label class="field">名称 <input name="name" value="${esc(screen.name)}" required /></label>
      <div class="btn-row">
        <label class="field">电视 IP <input name="tv_ip" value="${esc(screen.tv_ip)}" placeholder="192.0.2.20" /></label>
        <label class="field">ADB 端口 <input name="adb_port" type="number" value="${esc(screen.adb_port)}" /></label>
      </div>
      <label class="field">MAC 地址（网络唤醒用） <input name="mac" value="${esc(screen.mac)}" placeholder="02:00:00:00:00:01" /></label>
      <p class="help">ADB 连不上时：用电脑 USB 连接电视，执行 <code>adb tcpip 5555</code>，并在电视上点允许。只打开系统里的「ADB 调试」通常不会监听 5555。深度待机后这个端口会消失。</p>
      <div class="checks">
        <label class="chip"><input type="checkbox" name="adb_sleep_enabled" ${screen.adb_sleep_enabled ? "checked" : ""}/> ADB 休眠</label>
        <label class="chip"><input type="checkbox" name="adb_wake_enabled" ${screen.adb_wake_enabled ? "checked" : ""}/> ADB 唤醒</label>
        <label class="chip"><input type="checkbox" name="wol_enabled" ${screen.wol_enabled ? "checked" : ""}/> 网络唤醒</label>
        <label class="chip"><input type="checkbox" name="blackout_enabled" ${screen.blackout_enabled ? "checked" : ""}/> 到点黑屏</label>
      </div>
      <label class="field">备注 <textarea name="notes">${esc(screen.notes)}</textarea></label>
      <button class="btn" type="submit">保存屏幕</button>
    </form>
    <form class="panel" data-form="schedule">
      <h3>每周开关机</h3>
      <p class="help">排期时区：${esc(data.timezone)}。没启用的那天全天播放。关机时先黑屏，再尝试 ADB 休眠。开机时先发网络唤醒包，再尝试 ADB 唤醒，然后用小米 6095 接口把「循环展播」拉到前台。不要把本应用设成系统桌面，也不要停用 com.mitv.tvhome。临时黑屏会在下一个开关机点取消。</p>
      <button class="btn ghost" type="button" data-action="fill-hours">填入示例：每天 09:00 开、18:00 关</button>
      ${days}
      <button class="btn" type="submit">保存开关机时间</button>
    </form>
    <section class="panel">
      <h3>电源控制</h3>
      <p class="help">${esc(lastSuccessText(data.last_success))}</p>
      <p class="help">休眠和唤醒会真的发到电视。黑屏只作用于播放器，面板多半还亮着。网络唤醒只能确认包已发出。唤醒之后会再试一次小米接口，把播放器打开。</p>
      <div class="btn-row">
        <button class="btn" type="button" data-action="power" data-power="sleep">测试 ADB 休眠</button>
        <button class="btn" type="button" data-action="power" data-power="wakeup">测试 ADB 唤醒</button>
        <button class="btn ghost" type="button" data-action="power" data-power="wol">发送网络唤醒包</button>
        <button class="btn ghost" type="button" data-action="power" data-power="mitv">用小米接口打开播放器</button>
        <button class="btn ghost" type="button" data-action="power" data-power="blackout">应用内黑屏</button>
        <button class="btn ghost" type="button" data-action="power" data-power="resume">恢复播放</button>
        <button class="btn ghost" type="button" data-action="probe">重新探测</button>
      </div>
    </section>
    <section>
      <h3>连接诊断</h3>
      <div class="diag">${diags}</div>
      <details>
        <summary>这些结果说明什么</summary>
        <ul class="check-list help">
          <li>网络连通只说明 IP 能 ping 通，或 5555 端口开着。</li>
          <li>网络 ADB 要显示可用，才能发休眠和唤醒键。连不上时，先用 USB 执行 adb tcpip 5555。深度待机后这一项经常失败。</li>
          <li>ADB 休眠 / 唤醒标成可用，表示电源状态确实变了。部分设备会忽略 KEYCODE_SLEEP / KEYCODE_WAKEUP。电源开关键只在已经读到相反状态时用一次。</li>
          <li>网络唤醒永远只能标成已发送。待机后网卡常常断电，包发出去也不会亮。要在息屏、最好插网线时实试。</li>
          <li>小米打开应用走电视的 6095 端口，只能在系统还活着时把「循环展播」拉到前台。深度待机时这个端口是关的。</li>
          <li>应用内黑屏会停掉画面，背光通常还亮，不省电，但夜里不会继续放价格。</li>
          <li>澎湃 OS 3 没有设备管理员，播放器里不会显示那个按钮。它也不能把深度待机的电视叫起来。</li>
          <li>没有 HDMI-CEC，也没有智能插座。软件叫不醒的待机，只能用遥控器。</li>
        </ul>
      </details>
    </section>
    <section class="panel">
      <h3>记录</h3>
      <ul class="logs">${logs}</ul>
    </section>`;
}

async function readPage({ name, param }) {
  if (name === "playlist") {
    const [data, media, screens] = await Promise.all([
      api(`/api/playlists/${encodeURIComponent(param)}`), api("/api/media"), api("/api/screens"),
    ]);
    return { data, media: media.media, screens: screens.screens };
  }
  const path = name === "screen" ? `screens/${encodeURIComponent(param)}` : name;
  return { data: await api(`/api/${path}`) };
}

async function loadRoute(background = false) {
  // Every navigation or refresh invalidates older responses, even A -> B -> A.
  const version = ++pageVersion;
  clearTimeout(state.timer);
  window.clearInterval(powerTimer);
  const route = parseHash();
  const changed = state.view !== route.name || state.param !== (route.param || "");
  const confirm = document.querySelector("#confirm");
  if (confirm.open) confirm.close("cancel");
  if (changed) clearWork();
  if (changed || !state.me) {
    resetTimePreview();
    state.data = null;
    state.media = [];
    state.screens = [];
    state.error = "";
    state.flash = "";
    document.querySelector("#preview").close();
    window.scrollTo(0, 0);
  }
  state.view = route.name;
  state.param = route.param || "";
  state.loading = Boolean(state.me);
  if (!background || !state.me) render();
  if (!state.me) return;
  try {
    const page = await readPage(route);
    if (version !== pageVersion) return;
    Object.assign(state, page);
    state.error = "";
  } catch (error) {
    if (version !== pageVersion) return;
    state.error = error.message;
  }
  state.loading = false;
  render();
  if (state.view === "dashboard" && state.me) {
    state.timer = setTimeout(() => loadRoute(true), 20000);
  }
  return !state.error;
}

function formDays(form) {
  const days = [];
  for (let weekday = 0; weekday < 7; weekday += 1) {
    days.push({
      weekday,
      enabled: form.querySelector(`[name=enabled-${weekday}]`).checked,
      on_time: form.querySelector(`[name=on-${weekday}]`).value,
      off_time: form.querySelector(`[name=off-${weekday}]`).value,
    });
  }
  return days;
}

function itemBody(form) {
  const data = new FormData(form);
  const duration = String(data.get("duration_sec") || "").trim();
  const days = [...form.querySelectorAll("input[name=wd]:checked")].map((node) => Number(node.value));
  return {
    duration_sec: duration === "" ? null : Number(duration),
    start_date: data.get("start_date") || null,
    end_date: data.get("end_date") || null,
    window_start: data.get("window_start") || null,
    window_end: data.get("window_end") || null,
    weekdays: days,
  };
}

function inputProperty(field) {
  return field.type === "checkbox" ? "checked" : "value";
}

function inputKey(field) {
  return field.type === "checkbox" ? field.name + ":" + field.value : field.name;
}

// Keep raw inputs (including empty dates and unchecked weekdays) by item ID.
// Reordering must not move edits onto a different row.
function trackDraft(form, error = "") {
  const changes = new Map();
  for (const field of form.querySelectorAll("input")) {
    const original = field.type === "checkbox" ? field.defaultChecked : field.defaultValue;
    const value = field[inputProperty(field)];
    if (value !== original || field.validity?.badInput) changes.set(inputKey(field), value);
  }
  const key = form.dataset.id || "settings";
  if (changes.size) drafts.set(key, changes);
  else drafts.delete(key);
  form.querySelector(".draft-note").textContent = error || (changes.size ? "未保存" : "");
}

async function saveItem(form, version) {
  const id = form.dataset.id;
  const saved = await api(`/api/items/${id}`, { method: "PUT", body: itemBody(form) });
  if (version !== pageVersion) return;
  Object.assign(state.data.items.find(row => row.id === id), saved);
  // Advance the baseline, never overwrite edits typed while the PUT was pending.
  for (const field of form.querySelectorAll("input")) {
    if (field.name === "wd") field.defaultChecked = saved.weekdays.includes(Number(field.value));
    else field.defaultValue = String(saved[field.name] ?? "");
  }
  trackDraft(form);
  const entry = form.closest?.(".entry");
  const schedule = entry?.querySelector(".entry-schedule");
  if (schedule) schedule.textContent = itemScheduleText(saved);
  const timing = entry?.querySelector(".timing");
  if (timing) timing.textContent = itemTiming(saved, state.data.default_image_duration);
  const estimate = document.querySelector("#loop-estimate");
  if (estimate) estimate.textContent = loopEstimate(state.data.items, state.data.default_image_duration);
  if (!drafts.has(id)) flash(`已保存「${saved.name}」`);
}

// Apply only the response for this editor. Preserve other rows' in-memory drafts.
async function writePlaylist(path, method, body, done) {
  const current = editor;
  if (current.busy || state.loading || !state.me) return;
  if (document.querySelector('.item button[type="submit"]:disabled, #playlist-form button[type="submit"]:disabled')) {
    throw new Error("请等当前排期保存完成后再试");
  }
  const version = pageVersion;
  current.busy = true;
  try {
    const playlist = await api(`/api/playlists/${state.param}/${path}`, { method, body });
    if (version !== pageVersion) return;
    state.data = playlist;
    state.error = "";
    const message = done();
    render();
    flash(message);
  } finally {
    current.busy = false;
  }
}

function moveItem(id, destination) {
  const ids = state.data.items.map(item => item.id);
  const from = ids.indexOf(id);
  if (from < 0 || !Number.isInteger(destination) || destination < 0 ||
      destination >= ids.length || from === destination) return;
  ids.splice(from, 1);
  ids.splice(destination, 0, id);
  return writePlaylist("reorder", "POST", { ids }, () => `已移至第 ${destination + 1} 位`);
}

async function submitBatch(form) {
  const error = form.querySelector(".batch-error");
  error.textContent = "";
  if (form.dataset.form === "add-item") {
    const known = new Set(state.media.map(item => item.id));
    if (!editor.selection.size) return;
    if ([...editor.selection].some(id => !known.has(id))) {
      error.textContent = "素材库已变化，请清空并重新选择";
      return;
    }
    const ids = selectionOrder();
    form.inert = true;
    try {
      await writePlaylist("items/batch", "POST", { media_ids: ids }, () => {
        editor.selection.clear();
        editor.mediaQuery = "";
        editor.itemQuery = "";
        editor.pickerOpen = false;
        return `已按顺序加入 ${ids.length} 份素材`;
      });
    } finally {
      form.inert = false;
    }
    return;
  }
  const ids = state.data.items.filter(item => item.kind === "image").map(item => item.id);
  const seconds = Number(new FormData(form).get("seconds"));
  if (!ids.length || !Number.isInteger(seconds) || seconds < 1 || seconds > 3600) {
    error.textContent = "图片时长必须是 1 至 3600 的整数";
    return;
  }
  if (ids.some(id => drafts.get(id)?.has("duration_sec"))) {
    error.textContent = "有图片时长尚未保存，请先保存单项或恢复原值";
    return;
  }
  await writePlaylist("image-duration", "PUT", { item_ids: ids, duration_sec: seconds },
    () => `已将 ${ids.length} 张图片设为 ${seconds} 秒，视频保持不变`);
}

async function onSubmit(event) {
  const form = event.target.closest("form[data-form]");
  if (!form) return;
  event.preventDefault();
  const version = pageVersion;
  const kind = form.dataset.form;
  const submit = form.querySelector("button[type=submit]");
  if (submit?.disabled || (state.view === "playlist" && state.me && editor.busy)) return;
  if (kind === "time-preview" && timePreview.loading) return;
  let previewToken = 0;
  if (submit) submit.disabled = true;
  try {
    if (kind === "login") {
      await api("/api/login", { method: "POST", body: { password: new FormData(form).get("password") } });
      state.me = await api("/api/me");
      if (uploads?.pause) uploads.pause = "已重新登录，请确认后继续";
      state.error = "";
      if (!location.hash || location.hash === "#") location.hash = "#/";
      else await loadRoute();
      return;
    }
    if (kind === "create-playlist") {
      const created = await api("/api/playlists", { method: "POST", body: { name: new FormData(form).get("name") } });
      if (version === pageVersion) location.hash = `#/playlists/${created.id}`;
      return;
    }
    if (kind === "create-screen") {
      const data = new FormData(form);
      const created = await api("/api/screens", { method: "POST", body: { id: data.get("id"), name: data.get("name") } });
      if (version === pageVersion) location.hash = `#/screens/${created.id}`;
      return;
    }
    if (kind === "time-preview") {
      const data = new FormData(form);
      const screenId = String(data.get("screen_id") || "").trim();
      const date = String(data.get("date") || "").trim();
      const rawTime = String(data.get("time") || "").trim();
      timePreview.screen_id = screenId;
      timePreview.date = date;
      timePreview.time = rawTime.slice(0, 5);
      if (!screenId) {
        timePreview.error = "请先选择屏幕";
        timePreview.result = null;
        renderTimePreviewResult();
        return;
      }
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || !/^\d{2}:\d{2}(?::\d{2})?$/.test(rawTime)) {
        timePreview.error = "请填写完整的日期和时间（精确到分钟）";
        timePreview.result = null;
        renderTimePreviewResult();
        return;
      }
      const at = `${date}T${rawTime.slice(0, 5)}`;
      previewToken = ++timePreview.token;
      timePreview.loading = true;
      timePreview.error = "";
      timePreview.result = null;
      renderTimePreviewResult();
      const result = await api(`/api/screens/${encodeURIComponent(screenId)}/preview?at=${at}`);
      if (version !== pageVersion || previewToken !== timePreview.token) return;
      timePreview.loading = false;
      timePreview.result = result;
      timePreview.error = "";
      renderTimePreviewResult();
      return;
    }
    if (kind === "playlist") {
      const submitted = drafts.get("settings");
      const data = new FormData(form);
      await api(`/api/playlists/${state.param}`, {
        method: "PUT",
        body: {
          name: data.get("name"),
          enabled: data.get("enabled") === "on",
          exclusive: data.get("exclusive") === "on",
          priority: Number(data.get("priority") || 0),
          start_date: data.get("start_date") || null,
          end_date: data.get("end_date") || null,
          screen_ids: [...form.querySelectorAll("input[name=screen]:checked")].map((node) => node.value),
        },
      });
      if (version !== pageVersion) return;
      if (drafts.get("settings") === submitted) drafts.delete("settings");
      editor.notice = "";
      if (await loadRoute()) flash("排期已保存");
      return;
    }
    if (kind === "item") {
      await saveItem(form, version);
      return;
    }
    if (kind === "position") {
      await moveItem(form.dataset.id, Number(new FormData(form).get("position")) - 1);
      return;
    }
    if (kind === "add-item" || kind === "image-duration") {
      await submitBatch(form);
      return;
    }
    if (kind === "screen") {
      const data = new FormData(form);
      const detail = await api(`/api/screens/${state.param}`, {
        method: "PUT",
        body: {
          name: data.get("name"),
          tv_ip: data.get("tv_ip"),
          mac: data.get("mac"),
          adb_port: Number(data.get("adb_port") || 5555),
          wol_enabled: data.get("wol_enabled") === "on",
          adb_sleep_enabled: data.get("adb_sleep_enabled") === "on",
          adb_wake_enabled: data.get("adb_wake_enabled") === "on",
          blackout_enabled: data.get("blackout_enabled") === "on",
          notes: data.get("notes") || "",
        },
      });
      if (version !== pageVersion) return;
      state.data = detail;
      state.error = "";
      render();
      flash("屏幕已保存");
      return;
    }
    if (kind === "schedule") {
      const detail = await api(`/api/screens/${state.param}/schedule`, {
        method: "PUT",
        body: { days: formDays(form) },
      });
      if (version !== pageVersion) return;
      state.data = detail;
      state.error = "";
      render();
      flash("开关机时间已保存");
    }
  } catch (error) {
    if (version !== pageVersion) return;
    if (kind === "time-preview") {
      if (previewToken && previewToken !== timePreview.token) return;
      timePreview.loading = false;
      timePreview.result = null;
      timePreview.error = error.message;
      renderTimePreviewResult();
    } else if (kind === "item") trackDraft(form, "保存失败，输入已保留。请重试：" + error.message);
    else if (kind === "add-item" || kind === "image-duration") {
      form.querySelector(".batch-error").textContent = error.message;
    } else showError(error.message);
  } finally {
    if (kind === "time-preview" && previewToken && previewToken === timePreview.token) {
      timePreview.loading = false;
    }
    if (submit && (!previewToken || previewToken === timePreview.token)) {
      submit.disabled = false;
    }
  }
}

async function confirmBox(text, okLabel) {
  const dialog = document.querySelector("#confirm");
  document.querySelector("#confirm-text").textContent = text;
  document.querySelector("#confirm-ok").textContent = okLabel || "删除";
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
  });
}

async function onClick(event) {
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const version = pageVersion;
  const action = button.dataset.action;
  try {
    if (action === "theme") {
      const dark = !document.documentElement.classList.contains("dark");
      applyTheme(dark);
      try { localStorage.setItem("lobbyloop-theme", dark ? "dark" : "light"); } catch {}
      button.outerHTML = themeButton();
      document.querySelector('[data-action="theme"]').focus({ preventScroll: true });
      return;
    }
    if (action === "reveal") {
      const input = button.closest("form").elements.password;
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      button.setAttribute("aria-label", show ? "隐藏密码" : "显示密码");
      button.innerHTML = icon(show ? "hide" : "eye");
      input.focus();
      return;
    }
    if (action === "refresh") {
      button.disabled = true;
      await loadRoute();
      document.querySelector('[data-action="refresh"]')?.focus({ preventScroll: true });
      return;
    }
    if (action === "upload") {
      document.querySelector("#file").click();
      return;
    }
    if (action === "resume-uploads" && uploads?.pause) return runUploads();
    if (action === "retry-upload") return retryUpload(Number(button.dataset.index));
    if (action === "replace-upload") {
      const picker = document.createElement("input");
      picker.type = "file";
      picker.accept = document.querySelector("#file").accept;
      const batch = uploads;
      picker.onchange = () => {
        if (batch === uploads && picker.files[0]) retryUpload(Number(button.dataset.index), picker.files[0]);
      };
      picker.click();
      return;
    }
    if (action === "filter") {
      button.parentElement.querySelectorAll("button").forEach((item) => {
        item.setAttribute("aria-pressed", String(item === button));
      });
      filterMedia();
      return;
    }
    if (action === "preview") {
      previewMedia(button.dataset.id);
      return;
    }
    if (action === "logout") {
      if (!canLeave()) return;
      await api("/api/logout", { method: "POST", body: {} });
      clearWork();
      state.me = null;
      await loadRoute();
      return;
    }
    if (action === "fill-hours") {
      const form = button.closest("form");
      for (let weekday = 0; weekday < 7; weekday += 1) {
        form.querySelector(`[name=enabled-${weekday}]`).checked = true;
        form.querySelector(`[name=on-${weekday}]`).value = "09:00";
        form.querySelector(`[name=off-${weekday}]`).value = "18:00";
      }
      return;
    }
    if (action === "delete-media") {
      const ok = await confirmBox(`删除「${button.dataset.name}」？已在排期里的素材删不掉。`, "删除");
      if (!ok || version !== pageVersion) return;
      await api(`/api/media/${button.dataset.id}`, { method: "DELETE" });
      if (version === pageVersion && await loadRoute()) flash("已删除");
      return;
    }
    if (action === "select-results" || action === "clear-selection") {
      if (action === "clear-selection") editor.selection.clear();
      else {
        for (const item of pickerMedia()) {
          if (matchesName(item, editor.mediaQuery)) editor.selection.add(item.id);
        }
      }
      updatePicker();
      return;
    }
    if (action === "expand") {
      const id = button.dataset.id;
      const opening = !editor.expanded.has(id);
      if (opening) editor.expanded.add(id);
      else editor.expanded.delete(id);
      button.setAttribute("aria-expanded", String(opening));
      document.getElementById("edit-" + id).hidden = !opening;
      return;
    }
    if (state.view === "playlist" && (state.loading || editor.busy)) return;
    if (action === "duplicate-playlist") {
      const id = state.param;
      const target = state.data;
      if (!target || target.id !== id || button.disabled) return;
      if (document.querySelector('.item button[type="submit"]:disabled, #playlist-form button[type="submit"]:disabled')) {
        showError("请等当前排期保存完成后再试");
        return;
      }
      if (drafts.size > 0 || editor.selection.size > 0) {
        const message = drafts.size && editor.selection.size
          ? "还有未保存的排期修改和待加入的素材，请先保存或清空后再复制为草稿"
          : drafts.size
            ? "还有未保存的排期修改，请先保存后再复制为草稿"
            : "还有已勾选但未加入的素材，请先加入或清空后再复制为草稿";
        showError(message);
        return;
      }
      const current = editor;
      current.busy = true;
      button.disabled = true;
      state.error = "";
      const errNode = document.querySelector("#form-error");
      if (errNode) {
        errNode.hidden = true;
        errNode.textContent = "";
      }
      try {
        const created = await api(`/api/playlists/${encodeURIComponent(id)}/duplicate`, {
          method: "POST",
          body: {},
        });
        if (version !== pageVersion || state.view !== "playlist" || state.param !== id) return;
        // The user may have edited the source while the server was making the copy.
        if (hasPendingWork()) {
          flash(`已创建停用的草稿「${created.name}」。当前修改已保留，可稍后从播放排期列表打开草稿。`);
          return;
        }
        const notice = duplicateNotice(created);
        clearWork();
        editor.notice = notice;
        state.param = created.id;
        state.data = created;
        state.error = "";
        location.hash = `#/playlists/${created.id}`;
        window.scrollTo(0, 0);
        render();
        flash(notice);
      } finally {
        current.busy = false;
        button.disabled = false;
      }
      return;
    }
    if (action === "delete-item") {
      const id = button.dataset.id;
      if (drafts.has(id) && !window.confirm("这条内容有未保存的修改，确定移除吗？")) return;
      await api(`/api/items/${id}`, { method: "DELETE" });
      if (version === pageVersion) {
        drafts.delete(id);
        editor.expanded.delete(id);
        await loadRoute();
      }
      return;
    }
    if (action === "delete-playlist" || action === "delete-screen") {
      const playlist = action === "delete-playlist";
      const target = playlist ? state.data : state.data?.screen;
      const id = state.param;
      const page = location.hash;
      if (!target || target.id !== id || (!playlist && id === "main")) return;
      const ok = playlist
        ? await confirmBox(`删除排期「${target.name}」？播出条目会一起移除，素材保留。`, "删除排期")
        : await confirmBox(`删除屏幕「${target.name}」(${id})？使用这个编号的电视将收不到排期。`, "删除屏幕");
      if (!ok || version !== pageVersion || location.hash !== page || state.param !== id) return;
      const list = playlist ? "playlists" : "screens";
      await api(`/api/${list}/${encodeURIComponent(id)}`, { method: "DELETE" });
      if (version === pageVersion) {
        if (playlist) clearWork();
        location.hash = `#/${list}`;
      }
      return;
    }
    if (action === "top" || action === "move") {
      const id = button.dataset.id;
      const index = state.data.items.findIndex(item => item.id === id);
      const target = action === "top" ? 0 : index + Number(button.dataset.dir);
      if (index < 0 || index === target || target < 0 || target >= state.data.items.length) return;
      button.disabled = true;
      try {
        await moveItem(id, target);
      } finally {
        button.disabled = false;
      }
      return;
    }
    if (action === "power" || action === "probe") {
      button.disabled = true;
      const path = action === "probe"
        ? `/api/screens/${state.param}/probe`
        : `/api/screens/${state.param}/power`;
      const body = action === "probe" ? {} : { action: button.dataset.power };
      const result = await api(path, { method: "POST", body });
      if (version !== pageVersion) return;
      state.data = result.detail || result;
      state.error = "";
      render();
      if (result.pending) {
        flash("已开始执行。完成后这张卡片会写上每一步用了多少毫秒。");
        watchPower(state.param, button.dataset.power);
        return;
      }
      const line = (result.results || []).map((item) => item.message).filter(Boolean).join(" ");
      flash(line || (action === "probe" ? "探测完成" : "已执行"));
    }
  } catch (error) {
    if (version === pageVersion) showError(error.message);
    button.disabled = false;
  }
}

function watchPower(screenId, action) {
  const version = pageVersion;
  const diagKey = action === "wakeup" ? "adb_wakeup" : "adb_sleep";
  const started = Date.now();
  window.clearInterval(powerTimer);
  powerTimer = window.setInterval(async () => {
    if (Date.now() - started > 60000) {
      window.clearInterval(powerTimer);
      flash("一分钟还没有确认结果。刷新页面可以看记录里的每步耗时。");
      return;
    }
    try {
      const detail = await api(`/api/screens/${screenId}`);
      if (version !== pageVersion) return;
      const row = (detail.diagnostics || {})[diagKey];
      if (!row || row.status === "running" || row.status === "pending") return;
      window.clearInterval(powerTimer);
      if (state.view === "screen" && state.param === screenId) {
        state.data = detail;
        state.error = "";
        render();
      }
      flash(row.detail || "已完成");
    } catch (error) {
      if (version !== pageVersion) return;
      window.clearInterval(powerTimer);
      showError(error.message);
    }
  }, 1500);
}

function uploadStatus() {
  if (!uploads) return "";
  const { entries, progress, pause, running } = uploads;
  const succeeded = entries.filter(entry => !entry.file).length;
  const failures = [];
  entries.forEach(({ file, error }, index) => {
    if (!error) return;
    const disabled = running || pause ? "disabled" : "";
    failures.push(`<div class="btn-row">
      <span>第 ${index + 1} 项 · ${esc(file.name)}：${esc(error)}</span>
      <button type="button" class="btn ghost" data-action="retry-upload" data-index="${index}" ${disabled}>重试</button>
      <button type="button" class="btn ghost" data-action="replace-upload" data-index="${index}" ${disabled}>重新选择</button>
    </div>`);
  });
  const pending = entries.length - succeeded - failures.length;
  return `<strong>成功 ${succeeded} · 失败 ${failures.length} · 待处理 ${pending}</strong>
    ${progress ? `<p class="quiet">${esc(progress)}</p>` : ""}
    ${pause ? `<div class="btn-row"><span>上传已暂停：${esc(pause)}</span>
      <button type="button" class="btn" data-action="resume-uploads">继续上传</button></div>` : ""}
    ${failures.join("")}`;
}

function showUploads() {
  const status = document.querySelector("#upload-status");
  if (status) status.innerHTML = uploadStatus();
}

function uploadList(fileList) {
  const files = [...fileList];
  if (!files.length || state.view !== "media" || !state.me) return;
  if (!uploads || uploads.entries.every(entry => !entry.file)) {
    uploads = { entries: [], pause: "", progress: "", running: false };
  }
  uploads.entries.push(...files.map(file => ({ file, error: "" })));
  showUploads();
  if (!uploads.pause) return runUploads();
}

function retryUpload(index, replacement) {
  const entry = uploads?.entries[index];
  if (!entry?.error || uploads.running || uploads.pause) return;
  if (replacement) entry.file = replacement;
  entry.error = "";
  return runUploads();
}

async function runUploads() {
  const batch = uploads;
  if (!batch || batch.running || state.view !== "media" || !state.me) return;
  batch.running = true;
  batch.pause = "";
  for (const entry of batch.entries) {
    if (!entry.file || entry.error) continue;
    const progress = (percent) => {
      if (uploads !== batch) return;
      batch.progress = `正在上传 ${entry.file.name} · ${percent}%`;
      showUploads();
    };
    progress(0);
    try {
      await uploadFile(entry.file, progress);
      if (uploads !== batch) return;
      entry.file = null; // Release successful files and never submit them again.
    } catch (error) {
      if (uploads !== batch) return;
      if ([400, 413, 415, 422].includes(error.status)) {
        entry.error = error.message;
        continue;
      }
      // A network, authentication or server error affects the whole queue.
      // Keep this file pending and wait for explicit action before resending.
      if (error.status === 401) {
        state.me = null;
        batch.pause = "登录已过期，请重新登录";
      } else {
        batch.pause = `${entry.file.name}：${error.message}。请检查网络和服务状态，并核对素材库后继续。`;
      }
      break;
    }
  }
  batch.progress = "";
  batch.running = false;
  showUploads();
  await loadRoute(true);
}

document.addEventListener("DOMContentLoaded", async () => {
  try { applyTheme(localStorage.getItem("lobbyloop-theme") === "dark"); } catch {}
  document.body.addEventListener("submit", onSubmit);
  document.body.addEventListener("keydown", (event) => {
    if (event.target.id === "picker-search" && event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
    }
  });
  const preview = document.querySelector("#preview");
  preview.addEventListener("close", () => preview.replaceChildren());
  document.addEventListener("error", (event) => {
    if (event.target.matches?.(".thumb img")) event.target.remove();
  }, true);
  document.body.addEventListener("input", (event) => {
    if (event.target.id === "media-search") filterMedia();
    if (event.target.id === "picker-search") {
      editor.mediaQuery = event.target.value;
      updatePicker();
    }
    if (event.target.id === "item-search") {
      editor.itemQuery = event.target.value;
      let matches = 0;
      document.querySelectorAll(".entry").forEach((node, index) => {
        node.hidden = !matchesName(state.data.items[index], editor.itemQuery);
        if (!node.hidden) matches++;
      });
      document.querySelector("#items-empty").hidden = matches > 0;
    }
    if (event.target.name === "seconds") editor.seconds = event.target.value;
    const previewForm = event.target.closest?.('form[data-form="time-preview"]');
    if (previewForm) onTimePreviewInput(previewForm, event.target);
    const form = event.target.closest("form[data-form=item], #playlist-form");
    if (form) trackDraft(form);
  });
  document.body.addEventListener("click", onClick);
  document.body.addEventListener("change", (event) => {
    const previewForm = event.target.closest?.('form[data-form="time-preview"]');
    if (previewForm) onTimePreviewInput(previewForm, event.target);
    if (event.target.id === "add-order") {
      editor.order = event.target.value;
      const list = document.querySelector(".picker-list");
      list.innerHTML = pickerRows();
      list.scrollTop = 0;
    }
    if (event.target.name === "media") {
      if (event.target.checked) editor.selection.add(event.target.value);
      else editor.selection.delete(event.target.value);
      updatePicker();
    }
    if (event.target.id === "file") {
      uploadList(event.target.files);
      event.target.value = "";
    }
  });
  document.body.addEventListener("toggle", (event) => {
    if (event.target.id === "picker" && event.target.isConnected) editor.pickerOpen = event.target.open;
  }, true);
  document.body.addEventListener("dragover", (event) => {
    const zone = event.target.closest?.("#drop");
    if (zone) {
      event.preventDefault();
      zone.classList.add("over");
    }
  });
  document.body.addEventListener("dragleave", (event) => {
    const zone = event.target.closest?.("#drop");
    if (zone && !zone.contains(event.relatedTarget)) zone.classList.remove("over");
  });
  document.body.addEventListener("drop", (event) => {
    const zone = event.target.closest && event.target.closest("#drop");
    if (!zone) return;
    event.preventDefault();
    zone.classList.remove("over");
    uploadList(event.dataTransfer.files);
  });
  window.addEventListener("beforeunload", (event) => {
    if (!hasPendingWork()) return;
    event.preventDefault();
    event.returnValue = true;
  });
  window.addEventListener("hashchange", (event) => {
    if (event.newURL !== location.href) return;
    if (!canLeave()) {
      history.replaceState(null, "", event.oldURL);
      return;
    }
    loadRoute();
  });
  try { state.health = await api("/api/health"); } catch { state.health = null; }
  try { state.me = await api("/api/me"); } catch { state.me = null; }
  if (!location.hash) location.hash = "#/";
  else await loadRoute();
});
