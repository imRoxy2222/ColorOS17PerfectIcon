"use strict";

let SCHEMA = { groups: [], actions: [] };
let activeGroup = null;
let offset = 0;
let pollTimer = null;
let lastState = "idle";
let categoriesLoaded = false;

const GROUP_DESC = {
  "采集与生成": "爬取榜单、生成或补全图标素材",
  "审核": "逐条预览图标，确认后自动提交",
  "维护": "检查登记、收敛重复素材、删除适配",
  "构建": "打包模块，或打包后推送到手机",
  "评测": "对比不同显著性模型的生成效果",
};

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

async function fetchJSON(url, options) {
  const response = await fetch(url, options);
  let data = {};
  try {
    data = await response.json();
  } catch (error) {
    data = {};
  }
  if (!response.ok) {
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  return data;
}

function fieldHtml(field) {
  const key = esc(field.key);
  const label = esc(field.label);
  const help = field.help ? `<div class="help">${esc(field.help)}</div>` : "";

  if (field.type === "checkbox") {
    return `<label class="check"><input type="checkbox" data-key="${key}" ${field.default ? "checked" : ""}> ${label}</label>${help}`;
  }

  let input = "";
  if (field.type === "select") {
    const options = (field.options || [])
      .map((option) => `<option value="${esc(option)}" ${String(field.default) === String(option) ? "selected" : ""}>${esc(option)}</option>`)
      .join("");
    input = `<select data-key="${key}">${options}</select>`;
  } else if (field.type === "lines") {
    input = `<textarea data-key="${key}" data-type="lines" rows="3" placeholder="${esc(field.placeholder || "")}">${esc(field.default || "")}</textarea>`;
  } else if (field.type === "number") {
    input = `<input type="number" min="0" data-key="${key}" value="${esc(field.default == null ? 0 : field.default)}" placeholder="${esc(field.placeholder || "")}">`;
  } else {
    const list = field.datalist ? ` list="${esc(field.datalist)}"` : "";
    input = `<input type="text" data-key="${key}" value="${esc(field.default == null ? "" : field.default)}"${list} placeholder="${esc(field.placeholder || "")}">`;
  }
  return `<label class="field-label">${label}</label>${input}${help}`;
}

function collect(form) {
  const values = {};
  form.querySelectorAll("[data-key]").forEach((element) => {
    const key = element.dataset.key;
    if (element.type === "checkbox") {
      values[key] = element.checked;
    } else if (element.dataset.type === "lines") {
      values[key] = element.value.split("\n").map((line) => line.trim()).filter(Boolean);
    } else if (element.type === "number") {
      values[key] = element.value === "" ? 0 : Number(element.value);
    } else {
      values[key] = element.value;
    }
  });
  return values;
}

function renderReviewCard(card, action) {
  const defaultSrc = action.fields && action.fields[0] && action.fields[0].default ? action.fields[0].default : "/tmp/crawl_out";
  card.innerHTML = `<div class="card-head"><h3>${esc(action.title)}</h3></div>
    <p class="desc">${esc(action.desc || "")}</p>
    <label class="field-label">素材目录</label>
    <input type="text" data-key="src" value="${esc(defaultSrc)}">
    <div class="form-actions">
      <button class="btn primary" id="openReview">打开审核</button>
      <a class="btn link" id="reviewLink" target="_blank" rel="noopener" hidden>新窗口打开</a>
    </div>
    <iframe class="review-frame" id="reviewFrame" hidden></iframe>`;

  const input = card.querySelector('[data-key="src"]');
  const frame = card.querySelector("#reviewFrame");
  const link = card.querySelector("#reviewLink");
  card.querySelector("#openReview").addEventListener("click", () => {
    const url = `/review?src=${encodeURIComponent(input.value.trim())}`;
    frame.src = url;
    frame.hidden = false;
    link.href = url;
    link.hidden = false;
  });
}

function renderAction(action) {
  const card = document.createElement("article");
  card.className = "card";
  card.dataset.action = action.id;

  if (action.kind === "review") {
    renderReviewCard(card, action);
    return card;
  }

  const danger = action.danger ? '<span class="badge danger">危险</span>' : "";
  card.innerHTML = `<div class="card-head"><h3>${esc(action.title)}</h3>${danger}</div>
    <p class="desc">${esc(action.desc || "")}</p>
    <form class="form"></form>`;

  const form = card.querySelector("form");
  (action.fields || []).forEach((field) => form.insertAdjacentHTML("beforeend", fieldHtml(field)));

  const actions = document.createElement("div");
  actions.className = "form-actions";
  const run = document.createElement("button");
  run.type = "submit";
  run.className = "btn primary";
  run.textContent = "运行";
  actions.appendChild(run);

  if (action.id === "eval") {
    const report = document.createElement("a");
    report.className = "btn link";
    report.href = "/report/report.html";
    report.target = "_blank";
    report.rel = "noopener";
    report.textContent = "打开评测报告";
    actions.appendChild(report);
  }
  form.appendChild(actions);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (action.danger && !confirm(`确认执行「${action.title}」？`)) {
      return;
    }
    await runAction(action, collect(form));
  });

  return card;
}

function renderNav() {
  const nav = $("nav");
  nav.innerHTML = "";
  SCHEMA.groups.forEach((group) => {
    const count = SCHEMA.actions.filter((action) => action.group === group).length;
    if (!count) {
      return;
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "nav-item" + (group === activeGroup ? " active" : "");
    button.innerHTML = `<span>${esc(group)}</span><span class="count">${count}</span>`;
    button.addEventListener("click", () => {
      if (activeGroup === group) {
        return;
      }
      activeGroup = group;
      renderNav();
      renderPage();
    });
    nav.appendChild(button);
  });
}

function renderPage() {
  const app = $("app");
  app.innerHTML = "";
  $("pageTitle").textContent = activeGroup || "脚本面板";
  $("pageDesc").textContent = GROUP_DESC[activeGroup] || "";

  const grid = document.createElement("div");
  grid.className = "grid";
  SCHEMA.actions
    .filter((action) => action.group === activeGroup)
    .forEach((action) => grid.appendChild(renderAction(action)));
  app.appendChild(grid);
}

function render() {
  const firstGroup = SCHEMA.groups.find((group) =>
    SCHEMA.actions.some((action) => action.group === group)
  );
  if (!activeGroup || !SCHEMA.groups.includes(activeGroup)) {
    activeGroup = firstGroup || null;
  }
  renderNav();
  renderPage();
}

async function runAction(action, values) {
  try {
    await fetchJSON("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: action.id, values }),
    });
    offset = 0;
    $("log").textContent = "";
    startPolling();
  } catch (error) {
    alert(`启动失败：${error.message || error}`);
  }
}

function updateJob(data) {
  lastState = data.state;
  const labels = {
    idle: ["空闲", "idle"],
    running: ["运行中", "running"],
    done: ["完成", "ok"],
    failed: ["失败", "danger"],
    canceled: ["已取消", "idle"],
  };
  const [text, cls] = labels[data.state] || [data.state, "idle"];
  const state = $("jobState");
  state.textContent = text;
  state.className = `badge ${cls}`;

  const action = SCHEMA.actions.find((item) => item.id === data.action);
  $("jobAction").textContent = action ? action.title : (data.action || "");
  $("cancelBtn").hidden = data.state !== "running";

  if (data.returncode != null) {
    $("jobMeta").textContent = `退出码 ${data.returncode}`;
  } else if (data.state === "running" && data.started_at) {
    $("jobMeta").textContent = `开始于 ${new Date(data.started_at * 1000).toLocaleTimeString()}`;
  } else {
    $("jobMeta").textContent = "";
  }
}

async function pollOnce() {
  try {
    const data = await fetchJSON(`/api/job?offset=${offset}`);
    if (data.lines && data.lines.length) {
      const log = $("log");
      log.textContent += (log.textContent ? "\n" : "") + data.lines.join("\n");
      log.scrollTop = log.scrollHeight;
    }
    offset = data.next == null ? offset : data.next;
    updateJob(data);
    if (data.state !== "running") {
      stopPolling();
    }
  } catch (error) {
    stopPolling();
    $("jobMeta").textContent = `状态获取失败：${error.message || error}`;
  }
}

function startPolling() {
  stopPolling();
  pollOnce();
  pollTimer = setInterval(pollOnce, 700);
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function loadCategories() {
  if (categoriesLoaded) {
    return;
  }
  categoriesLoaded = true;
  try {
    const data = await fetchJSON("/api/categories");
    const list = $("categories");
    list.innerHTML = "";
    (data.categories || []).forEach((name) => {
      const option = document.createElement("option");
      option.value = name;
      list.appendChild(option);
    });
  } catch (error) {
    categoriesLoaded = false;
  }
}

async function load() {
  try {
    SCHEMA = await fetchJSON("/api/actions");
    render();
    loadCategories();
    await pollOnce();
    if (lastState === "running") {
      startPolling();
    }
  } catch (error) {
    $("pageTitle").textContent = "加载失败";
    $("pageDesc").textContent = "";
    $("app").innerHTML = `<p class="muted">加载失败：${esc(error.message || error)}</p>`;
  }
}

$("cancelBtn").addEventListener("click", async () => {
  try {
    await fetchJSON("/api/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    pollOnce();
  } catch (error) {
    alert(`取消失败：${error.message || error}`);
  }
});

load();
