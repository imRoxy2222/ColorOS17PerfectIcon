"use strict";

let SCHEMA = { groups: [], actions: [] };
let activeAction = null;
let offset = 0;
let pollTimer = null;
let lastState = "idle";
let categoryNames = null;
let categoryError = "";
let categoryLoading = false;
let categoryNextTry = 0;

const LOG_STATE_KEY = "panelLogState";
const logState = { open: true, pinned: true };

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

function optionParts(option, labels) {
  const value = typeof option === "object" ? option.value : option;
  const label = typeof option === "object" ? option.label : (labels && labels[value]) || value;
  return { value, label };
}

function fieldHtml(field) {
  const key = esc(field.key);
  const label = esc(field.label);
  const isCategory = field.options_from === "categories";
  const helpText = field.help || (isCategory ? "正在获取分类…" : "");
  const help = helpText
    ? `<div class="help"${isCategory ? ' data-role="category-help"' : ""}>${esc(helpText)}</div>`
    : "";

  if (field.type === "checkbox") {
    return `<label class="check"><input type="checkbox" data-key="${key}" ${field.default ? "checked" : ""}> ${label}</label>${help}`;
  }

  let input = "";
  if (field.type === "select") {
    const labels = field.labels || {};
    const options = (field.options || [])
      .map((option) => {
        const { value, label } = optionParts(option, labels);
        return `<option value="${esc(value)}" ${String(field.default) === String(value) ? "selected" : ""}>${esc(label)}</option>`;
      })
      .join("");
    const source = field.options_from ? ` data-source="${esc(field.options_from)}"` : "";
    input = `<select data-key="${key}"${source}>${options}</select>`;
  } else if (field.type === "multi") {
    const labels = field.labels || {};
    const selected = String(field.default || "").split(",").map((item) => item.trim());
    const boxes = (field.options || [])
      .map((option) => {
        const { value, label } = optionParts(option, labels);
        return `<label class="check"><input type="checkbox" data-key="${key}" data-multi="1" value="${esc(value)}" ${selected.includes(value) ? "checked" : ""}> ${esc(label)}</label>`;
      })
      .join("");
    input = `<div class="multi">${boxes}</div>`;
  } else if (field.type === "lines") {
    input = `<textarea data-key="${key}" data-type="lines" rows="3" placeholder="${esc(field.placeholder || "")}">${esc(field.default || "")}</textarea>`;
  } else if (field.type === "number") {
    input = `<input type="number" min="0" data-key="${key}" value="${esc(field.default == null ? 0 : field.default)}" placeholder="${esc(field.placeholder || "")}">`;
  } else {
    input = `<input type="text" data-key="${key}" value="${esc(field.default == null ? "" : field.default)}" placeholder="${esc(field.placeholder || "")}">`;
  }
  return `<label class="field-label">${label}</label>${input}${help}`;
}

function collect(form) {
  const values = {};
  const multi = {};
  form.querySelectorAll("[data-key]").forEach((element) => {
    const key = element.dataset.key;
    if (element.dataset.multi === "1") {
      multi[key] = multi[key] || [];
      if (element.checked) {
        multi[key].push(element.value);
      }
      return;
    }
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
  Object.entries(multi).forEach(([key, list]) => {
    values[key] = list.join(",");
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
    const groupActions = SCHEMA.actions.filter((action) => action.group === group);
    if (!groupActions.length) {
      return;
    }
    const wrap = document.createElement("div");
    wrap.className = "nav-group";
    const title = document.createElement("div");
    title.className = "nav-group-title";
    title.textContent = group;
    wrap.appendChild(title);

    groupActions.forEach((action) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "nav-item" + (action.id === activeAction ? " active" : "");
      button.textContent = action.title;
      button.title = action.desc || action.title;
      button.addEventListener("click", () => {
        if (activeAction === action.id) {
          return;
        }
        activeAction = action.id;
        renderNav();
        renderPage();
      });
      wrap.appendChild(button);
    });
    nav.appendChild(wrap);
  });
}

function renderPage() {
  const app = $("app");
  const action = SCHEMA.actions.find((item) => item.id === activeAction);
  app.innerHTML = "";
  if (!action) {
    $("pageTitle").textContent = "脚本面板";
    $("pageDesc").textContent = "";
    return;
  }
  $("pageTitle").textContent = action.title;
  $("pageDesc").textContent = `${action.group} · ${action.desc || ""}`;

  const grid = document.createElement("div");
  grid.className = "grid single";
  grid.appendChild(renderAction(action));
  app.appendChild(grid);
  loadCategories();
}

function render() {
  if (!activeAction || !SCHEMA.actions.some((action) => action.id === activeAction)) {
    activeAction = SCHEMA.actions.length ? SCHEMA.actions[0].id : null;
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
    if (!logState.open) {
      logState.open = true;
      saveLogState();
      applyLogState();
    }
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
    // 单次请求失败不停止轮询，避免任务结束后界面一直停在「运行中」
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
  if (!categoryLoading && categoryNames === null && Date.now() >= categoryNextTry) {
    categoryLoading = true;
    try {
      const data = await fetchJSON("/api/categories");
      const names = data.categories || [];
      if (!names.length) {
        throw new Error(data.error || "未获取到分类");
      }
      categoryNames = names;
      categoryError = "";
    } catch (error) {
      categoryError = error.message || String(error);
      categoryNextTry = Date.now() + 10000;
    } finally {
      categoryLoading = false;
    }
  }

  document.querySelectorAll('[data-role="category-help"]').forEach((element) => {
    if (categoryNames) {
      element.textContent = `共 ${categoryNames.length} 个分类，默认「全部」。`;
    } else if (categoryError) {
      element.textContent = `分类获取失败（${categoryError}），可直接输入分类名。`;
    } else {
      element.textContent = "正在获取分类…";
    }
  });

  document.querySelectorAll('select[data-source="categories"]').forEach((select) => {
    if (categoryNames) {
      const current = select.value || "全部";
      const options = ['<option value="全部">全部</option>']
        .concat(categoryNames.map((name) => `<option value="${esc(name)}">${esc(name)}</option>`))
        .join("");
      select.innerHTML = options;
      select.value = current === "全部" || categoryNames.includes(current) ? current : "全部";
    } else if (categoryError) {
      const input = document.createElement("input");
      input.type = "text";
      input.dataset.key = select.dataset.key;
      input.value = "全部";
      select.replaceWith(input);
    }
  });
}

function loadLogState() {
  try {
    const saved = JSON.parse(localStorage.getItem(LOG_STATE_KEY) || "{}");
    if (typeof saved.open === "boolean") {
      logState.open = saved.open;
    }
    if (typeof saved.pinned === "boolean") {
      logState.pinned = saved.pinned;
    }
  } catch (error) {
    // 忽略损坏的本地状态
  }
}

function saveLogState() {
  localStorage.setItem(LOG_STATE_KEY, JSON.stringify(logState));
}

function applyLogState() {
  document.body.classList.toggle("log-open", logState.open);
  document.body.classList.toggle("log-pinned", logState.open && logState.pinned);
  $("logToggle").textContent = logState.open ? "隐藏日志" : "显示日志";
  $("pinLog").textContent = logState.pinned ? "取消固定" : "固定展开";
  $("pinLog").setAttribute("aria-pressed", String(logState.pinned));
}

async function load() {
  try {
    SCHEMA = await fetchJSON("/api/actions");
    render();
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

$("logToggle").addEventListener("click", () => {
  logState.open = !logState.open;
  saveLogState();
  applyLogState();
});

$("pinLog").addEventListener("click", () => {
  logState.pinned = !logState.pinned;
  if (logState.pinned) {
    logState.open = true;
  }
  saveLogState();
  applyLogState();
});

$("closeLog").addEventListener("click", () => {
  logState.open = false;
  saveLogState();
  applyLogState();
});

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

loadLogState();
applyLogState();
load();
