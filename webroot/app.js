(function () {
  "use strict";

  var MODDIR = "/data/adb/modules/ColorOSPerfectIcon";
  var CMD = "sh " + MODDIR + "/webui.sh ";
  var VIEWS = ["lib", "status", "gen"];
  var state = {
    status: {},
    installed: [],
    synced: [],
    index: [],
    indexMap: Object.create(null),
    labels: Object.create(null),
    filter: "adapted",
    query: "",
    jobRunning: false,
    pollTimer: null,
    polling: false,
    busy: false,
    iconCheck: null,
    checkingIcons: false
  };
  var $ = function (id) { return document.getElementById(id); };

  // ---------- KernelSU API ----------
  function hasKsu() { return !!(window.ksu && typeof window.ksu.exec === "function"); }

  function exec(cmd) {
    return new Promise(function (resolve, reject) {
      if (!hasKsu()) {
        reject(new Error("当前环境不支持 KernelSU WebUI"));
        return;
      }
      var cb = "wcb_" + Date.now() + "_" + Math.random().toString(36).slice(2);
      window[cb] = function (errno, stdout, stderr) {
        try { delete window[cb]; } catch (e) { window[cb] = undefined; }
        resolve({ errno: errno, stdout: stdout || "", stderr: stderr || "" });
      };
      try {
        window.ksu.exec(cmd, "{}", cb);
      } catch (e) {
        try { delete window[cb]; } catch (e2) {}
        reject(e);
      }
    });
  }

  function toast(msg) {
    if (window.ksu && typeof window.ksu.toast === "function") {
      try { window.ksu.toast(String(msg)); return; } catch (e) {}
    }
    flashBanner(String(msg));
  }

  function flashBanner(text) {
    $("bannerText").textContent = text;
    $("banner").classList.add("show");
    clearTimeout(flashBanner._t);
    flashBanner._t = setTimeout(function () { $("banner").classList.remove("show"); }, 4000);
  }

  // ---------- 视图加载 ----------
  // 页面拆成 views/*.html，逐个注入；fetch 失败时用 root shell 兜底读取。
  function loadView(name) {
    var host = $("view-" + name);
    var url = "views/" + name + ".html";
    return fetch(url, { cache: "no-store" })
      .then(function (resp) {
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        return resp.text();
      })
      .then(function (html) {
        host.innerHTML = html;
      })
      .catch(function () {
        return exec("cat " + MODDIR + "/webroot/" + url).then(function (res) {
          if (res.errno === 0 && res.stdout) host.innerHTML = res.stdout;
        });
      });
  }

  function loadViews() {
    return Promise.all(VIEWS.map(loadView));
  }

  // ---------- 数据加载 ----------
  function parseStatus(text) {
    var st = { pkgs: [], dirs: [] };
    text.split("\n").forEach(function (line) {
      if (!line) return;
      var tab = line.indexOf("\t");
      if (tab === -1) {
        var eq = line.indexOf("=");
        if (eq > 0) st[line.slice(0, eq)] = line.slice(eq + 1);
        return;
      }
      var kind = line.slice(0, tab);
      var value = line.slice(tab + 1).trim();
      if (!value) return;
      if (kind === "P") st.pkgs.push(value);
      if (kind === "S") st.dirs.push(value);
    });
    return st;
  }

  async function loadIndex() {
    try {
      var resp = await fetch("adapted.json", { cache: "no-store" });
      if (resp.ok) return await resp.json();
    } catch (e) {}
    var res = await exec("cat " + MODDIR + "/webroot/adapted.json");
    try { return JSON.parse(res.stdout); } catch (e) { return []; }
  }

  async function loadStatus() {
    var res = await exec(CMD + "status");
    state.status = parseStatus(res.stdout);
    state.installed = state.status.pkgs || [];
    state.synced = state.status.dirs || [];
    state.jobRunning = state.status.BUSY === "1";
  }

  // 应用名由模块内的 labels.dex（app_process）解析，失败时列表继续显示包名
  async function loadLabels() {
    var res = await exec(CMD + "labels");
    if (res.errno !== 0 || !res.stdout) return false;
    res.stdout.split("\n").forEach(function (line) {
      var tab = line.indexOf("\t");
      if (tab <= 0) return;
      var pkg = line.slice(0, tab).trim();
      var label = line.slice(tab + 1).trim();
      if (pkg && label) state.labels[pkg] = label;
    });
    return true;
  }

  function indexKey(entry) { return entry && entry.k ? entry.k : ""; }

  // 与 icon_sync.sh 的 fill_drawable_mapping 保持一致：目录名=包名、包名.、包名#、A和B
  function matchEntries(pkg) {
    var out = [];
    var exact = state.indexMap[pkg];
    if (exact) out.push(exact);
    var prefixDot = pkg + ".";
    var prefixHash = pkg + "#";
    state.index.forEach(function (en) {
      if (!en || !en.k || en.k === pkg) return;
      var k = en.k;
      if (k.indexOf(prefixDot) === 0 || k.indexOf(prefixHash) === 0) { out.push(en); return; }
      if (k.indexOf("和") >= 0) {
        var parts = k.split("和");
        if (parts.indexOf(pkg) >= 0) out.push(en);
      }
    });
    return out;
  }

  function aggregate(pkg) {
    var entries = matchEntries(pkg);
    var agg = { l: false, d: false, m: false, matched: entries.length > 0, dirs: [] };
    entries.forEach(function (en) {
      agg.l = agg.l || !!en.l;
      agg.d = agg.d || !!en.d;
      agg.m = agg.m || !!en.m;
      agg.dirs.push(en.k);
    });
    var syncedSet = state.syncedSet || Object.create(null);
    agg.synced = agg.dirs.some(function (d) { return !!syncedSet[d]; });
    return agg;
  }

  // ---------- 渲染 ----------
  function setButtonsDisabled(disabled) {
    ["btnCheckIcons", "btnUpdateIcons", "btnInstallBase", "btnInstallMorph", "btnSyncInc", "btnSyncFull", "btnRestart"].forEach(function (id) {
      var b = $(id);
      if (b) b.disabled = disabled || b.dataset.keepDisabled === "1";
    });
  }

  function renderHeader() {
    var st = state.status;
    var ver = st.VERSION || "未知";
    var iconPart = st.ARCHIVE_ICONS === "1" ? (" · 图标包 v" + (st.ICON_VER || "0")) : "";
    $("version").textContent = "模块版本 " + ver + iconPart + " · 桌面应用 " + state.installed.length + " 个";
    var base = st.ARCHIVE_ICONS === "1";
    var morph = st.ARCHIVE_MORPH === "1";
    var enabled = st.MORPH_ENABLED === "1";
    var chipBase = $("chipBase");
    chipBase.className = "chip " + (base ? "on" : "off");
    chipBase.innerHTML = '<i class="dot"></i>主图标库 ' + (base ? "已安装" : "未安装");
    var chipMorph = $("chipMorph");
    chipMorph.className = "chip " + (morph ? "on" : "off");
    chipMorph.innerHTML = '<i class="dot"></i>异形图标库 ' + (morph ? (enabled ? "已启用" : "已安装") : "未安装");
    var chipBusy = $("chipBusy");
    chipBusy.className = "chip " + (state.jobRunning ? "warn" : "off");
    chipBusy.innerHTML = '<i class="dot"></i>' + (state.jobRunning ? "任务运行中" : "空闲");
  }

  function renderInstall() {
    var st = state.status;
    var base = st.ARCHIVE_ICONS === "1";
    var morph = st.ARCHIVE_MORPH === "1";
    var enabled = st.MORPH_ENABLED === "1";
    var badge = $("installBadge");
    var desc = $("installDesc");
    var bBase = $("btnInstallBase");
    var bMorph = $("btnInstallMorph");
    if (!badge || !bBase || !bMorph) return;

    bBase.style.display = base ? "none" : "";
    bMorph.style.display = (!base || morph) ? "none" : "";
    bBase.disabled = state.jobRunning;
    bMorph.disabled = state.jobRunning;

    if (!base) {
      badge.textContent = "缺少主库";
      badge.className = "badge warn";
      desc.textContent = "当前处于空装状态：没有下载任何图标素材。安装后会自动全量同步已安装应用并重启桌面。";
    } else if (!morph) {
      badge.textContent = "缺少异形库";
      badge.className = "badge warn";
      desc.textContent = "主图标库已就绪。异形库包含 1x2/2x1/2x2 大图标与变形白名单，可按需安装。";
    } else {
      badge.textContent = enabled ? "已启用异形" : "已安装";
      badge.className = "badge";
      desc.textContent = "主库与异形库均已安装。可随时手动同步，或重启桌面让图标立即生效。";
    }
  }

  function renderList() {
    // 主图标库没装时「库内索引」并不代表已适配，直接给提示，避免误报已适配
    var hasLib = state.status.ARCHIVE_ICONS === "1";
    var tools = document.querySelector("#view-status .list-tools");
    if (tools) tools.style.display = hasLib ? "" : "none";
    if (!hasLib) {
      $("apps").innerHTML = '<li class="empty">主图标库尚未安装，安装后这里会显示每个应用的适配情况。</li>';
      $("listBadge").textContent = "—";
      $("summary").innerHTML = "";
      return;
    }

    var list = state.installed;
    if (!list.length) {
      $("apps").innerHTML = '<li class="empty">没有读取到带桌面图标的应用，请重新打开本页面。</li>';
      $("listBadge").textContent = "0 项";
      $("summary").innerHTML = "";
      return;
    }

    var rows = list.map(function (pkg) {
      var agg = aggregate(pkg);
      return { pkg: pkg, agg: agg };
    });

    var counts = { adapted: 0, synced: 0, none: 0 };
    rows.forEach(function (r) {
      if (r.agg.l || r.agg.d) counts.adapted++;
      if (r.agg.synced) counts.synced++;
      if (!r.agg.matched) counts.none++;
    });
    $("summary").innerHTML =
      '<span>已适配 ' + counts.adapted + '</span>' +
      '<span>已同步 ' + counts.synced + '</span>' +
      '<span>未适配 ' + counts.none + '</span>';

    var q = state.query.trim().toLowerCase();
    var filtered = rows.filter(function (r) {
      if (q) {
        var hay = r.pkg + " " + (state.labels[r.pkg] || "") + " " + r.agg.dirs.join(" ");
        if (hay.toLowerCase().indexOf(q) < 0) return false;
      }
      if (state.filter === "adapted") return r.agg.l || r.agg.d;
      if (state.filter === "none") return !r.agg.matched;
      if (state.filter === "unsynced") return !r.agg.synced;
      return true;
    });

    $("listBadge").textContent = filtered.length + " 项";
    if (!filtered.length) {
      $("apps").innerHTML = '<li class="empty">没有匹配的应用</li>';
      return;
    }

    var html = filtered.slice(0, 600).map(function (r) {
      var marks = '<span class="mark ' + (r.agg.l ? "on" : "") + '" title="亮色图标">亮</span>' +
        '<span class="mark ' + (r.agg.d ? "on" : "") + '" title="暗色图标">暗</span>' +
        '<span class="mark ' + (r.agg.m ? "on" : "") + '" title="异形图标">异</span>' +
        (r.agg.synced ? '<span class="mark sync" title="本机已同步">✓</span>' : "");
      var label = state.labels[r.pkg];
      var sub = [];
      if (label) sub.push(r.pkg);
      var dirs = r.agg.dirs.join("、");
      if (dirs && dirs !== r.pkg) sub.push(dirs);
      return '<li><div><div class="pkg">' + escapeHtml(label || r.pkg) + '</div>' +
        (sub.length ? '<div class="dir">' + escapeHtml(sub.join(" · ")) + '</div>' : "") +
        '</div><div class="marks">' + marks + '</div></li>';
    }).join("");
    $("apps").innerHTML = html + (filtered.length > 600 ? '<li class="empty">仅显示前 600 项，请用搜索缩小范围</li>' : "");
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c];
    });
  }

  // ---------- 图标包更新 ----------
  function parseCheck(text) {
    var out = { ERR: "" };
    text.split("\n").forEach(function (line) {
      if (!line) return;
      var eq = line.indexOf("=");
      if (eq > 0) out[line.slice(0, eq)] = line.slice(eq + 1).trim();
    });
    return out;
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  async function checkIcons(manual) {
    if (!hasKsu() || state.checkingIcons) return;
    if (state.status.ARCHIVE_ICONS !== "1") {
      state.iconCheck = { ERR: "" };
      renderIcons();
      return;
    }
    state.checkingIcons = true;
    var btn = $("btnCheckIcons");
    if (manual && btn) {
      btn.disabled = true;
      btn.innerHTML = '<span class="spin"></span>检查中';
    }
    try {
      // 后端直接返回缓存并启动后台检查，前端轮询，避免阻塞状态查询
      var res = await exec(CMD + "check" + (manual ? " force" : ""));
      var c = parseCheck(res.stdout || "");
      state.iconCheck = c;
      renderIcons();
      for (var i = 0; c.CHECKING === "1" && i < 80; i++) {
        await sleep(1500);
        res = await exec(CMD + "check");
        c = parseCheck(res.stdout || "");
        state.iconCheck = c;
        renderIcons();
      }
      if (c.CHECKING === "1") {
        state.iconCheck = { ERR: "timeout" };
        if (manual) toast("检查超时，请稍后重试");
      }
    } catch (e) {
      state.iconCheck = { ERR: String(e && e.message ? e.message : e) };
      if (manual) toast("检查更新失败");
    } finally {
      state.checkingIcons = false;
      if (btn) {
        btn.disabled = state.jobRunning;
        btn.innerHTML = "检查更新";
      }
      renderIcons();
    }
  }

  function renderIcons() {
    var card = $("iconUpdateCard");
    if (!card) return;
    var badge = $("iconBadge");
    var desc = $("iconDesc");
    var bCheck = $("btnCheckIcons");
    var bUpdate = $("btnUpdateIcons");
    if (!badge || !desc || !bCheck || !bUpdate) return;

    if (state.status.ARCHIVE_ICONS !== "1") {
      badge.textContent = "未安装";
      badge.className = "badge plain";
      desc.textContent = "主图标库尚未安装，安装后才能检查图标包更新。";
      bCheck.style.display = "none";
      bUpdate.style.display = "none";
      return;
    }
    bCheck.style.display = "";

    var local = state.status.ICON_VER || "0";
    var c = state.iconCheck;
    if (!c) {
      badge.textContent = "未检查";
      badge.className = "badge plain";
      desc.textContent = "当前图标包 v" + local + "，点击检查是否有新图标包。";
      bUpdate.style.display = "none";
      return;
    }
    if (c.CHECKING === "1") {
      badge.textContent = "检查中";
      badge.className = "badge plain";
      desc.textContent = "正在后台检查图标包更新，不影响其他操作…";
      bUpdate.style.display = "none";
      return;
    }
    if (c.ERR) {
      badge.textContent = "检查失败";
      badge.className = "badge warn";
      desc.textContent = "无法获取最新图标包信息，请检查网络或代理后重试。";
      bUpdate.style.display = "none";
      return;
    }
    if (c.UPDATE === "1") {
      badge.textContent = "有更新";
      badge.className = "badge warn";
      var parts = [];
      if (c.ICONS_CHANGED === "1") parts.push("主库");
      if (c.MORPH_CHANGED === "1") parts.push("异形库");
      if (!parts.length) parts.push("清单");
      desc.textContent = "当前 v" + (c.LOCAL_VER || local) + " → 最新 v" + (c.REMOTE_VER || "?") +
        "（" + parts.join(" / ") + "有更新），更新后自动全量同步并重启桌面。";
      bUpdate.style.display = "";
      bUpdate.disabled = state.jobRunning;
      return;
    }
    badge.textContent = "已是最新";
    badge.className = "badge";
    desc.textContent = "当前图标包 v" + (c.LOCAL_VER || local) + "，已是最新。";
    bUpdate.style.display = "none";
  }

  function renderAll() {
    renderHeader();
    renderIcons();
    renderInstall();
    renderList();
  }

  // ---------- 任务与日志 ----------
  function showLog() {
    $("logCard").classList.add("show");
  }

  function setLogActions(running) {
    var box = $("logActions");
    if (box) box.style.display = running ? "" : "none";
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function pollLog() {
    stopPolling();
    showLog();
    setLogActions(true);
    $("logBadge").textContent = "运行中";
    $("logBadge").className = "badge warn";
    state.pollTimer = setInterval(async function () {
      if (state.polling) return;
      state.polling = true;
      try {
        var res = await exec(CMD + "log");
        var text = res.stdout || "";
        var done = /DONE=(\d+)/.exec(text);
        $("logOut").textContent = text.replace(/DONE=.*$/, "").trim() || "等待输出…";
        $("logOut").scrollTop = $("logOut").scrollHeight;
        if (done) {
          stopPolling();
          setLogActions(false);
          var ok = done[1] === "0";
          $("logBadge").textContent = ok ? "已完成" : "失败";
          $("logBadge").className = "badge" + (ok ? "" : " warn");
          state.jobRunning = false;
          await refresh();
          if (!ok) toast("任务失败，请查看日志");
          // 任务完成后静默复查图标包，更新按钮/徽标能立即反映结果
          if (state.status.ARCHIVE_ICONS === "1") checkIcons(false);
        }
      } catch (e) {
        stopPolling();
      } finally {
        state.polling = false;
      }
    }, 1000);
  }

  async function runForeground(btn, cmd, label) {
    if (state.busy) return;
    state.busy = true;
    var old = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spin"></span>' + label;
    $("inlineOut").style.display = "block";
    $("inlineOut").textContent = "执行中…";
    try {
      var res = await exec(cmd);
      var out = (res.stdout || "") + (res.stderr ? "\n" + res.stderr : "");
      $("inlineOut").textContent = out.trim() || ("完成（exit " + res.errno + "）");
      if (res.errno !== 0) toast("执行失败（exit " + res.errno + "）");
    } catch (e) {
      $("inlineOut").textContent = String(e && e.message ? e.message : e);
      toast("执行失败");
    } finally {
      state.busy = false;
      btn.disabled = false;
      btn.innerHTML = old;
      await refresh();
    }
  }

  async function startJob(btn, cmd, label) {
    if (state.busy) return;
    state.busy = true;
    var old = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spin"></span>' + label;
    try {
      var res = await exec(cmd);
      var out = (res.stdout || "").trim();
      if (out === "STARTED") {
        state.jobRunning = true;
        setButtonsDisabled(true);
        pollLog();
      } else {
        toast(out === "BUSY" ? "已有任务在运行" : (out || "无法启动任务"));
      }
    } catch (e) {
      toast(String(e && e.message ? e.message : e));
    } finally {
      state.busy = false;
      btn.disabled = state.jobRunning;
      btn.innerHTML = old;
    }
  }

  async function refresh() {
    try {
      await loadStatus();
      state.syncedSet = Object.create(null);
      state.synced.forEach(function (d) { state.syncedSet[d] = 1; });
      renderAll();
      if (state.jobRunning) {
        setButtonsDisabled(true);
        setLogActions(true);
        if (!state.pollTimer) pollLog();
      } else {
        setButtonsDisabled(false);
        setLogActions(false);
      }
    } catch (e) {
      flashBanner("读取状态失败：" + (e && e.message ? e.message : e));
    }
  }

  // ---------- 事件 ----------
  function bind() {
    $("nav").addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-tab]");
      if (!btn) return;
      Array.prototype.forEach.call(this.querySelectorAll("button[data-tab]"), function (b) {
        b.classList.toggle("active", b === btn);
      });
      Array.prototype.forEach.call(document.querySelectorAll(".panel"), function (p) {
        p.classList.toggle("active", p.id === "view-" + btn.dataset.tab);
      });
      window.scrollTo(0, 0);
    });
    $("btnInstallBase").addEventListener("click", function () {
      startJob(this, CMD + "install base", "下载中");
    });
    $("btnInstallMorph").addEventListener("click", function () {
      startJob(this, CMD + "install morph", "下载中");
    });
    $("btnSyncInc").addEventListener("click", function () {
      runForeground(this, CMD + "sync incremental", "同步中");
    });
    $("btnSyncFull").addEventListener("click", function () {
      startJob(this, CMD + "sync full", "同步中");
    });
    $("btnRestart").addEventListener("click", function () {
      runForeground(this, CMD + "restart", "重启中");
    });
    $("btnCancel").addEventListener("click", function () {
      runForeground(this, CMD + "cancel", "终止中");
    });
    $("btnCheckIcons").addEventListener("click", function () {
      checkIcons(true);
    });
    $("btnUpdateIcons").addEventListener("click", function () {
      startJob(this, CMD + "update-icons", "更新中");
    });
    $("search").addEventListener("input", function (e) {
      state.query = e.target.value;
      renderList();
    });
    $("seg").addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-filter]");
      if (!btn) return;
      state.filter = btn.dataset.filter;
      Array.prototype.forEach.call($("seg").children, function (b) {
        b.classList.toggle("active", b === btn);
      });
      renderList();
    });
  }

  async function init() {
    $("foot").textContent = "模块目录 " + MODDIR + " · 图标库基于 ART 前景/背景图，异形图标需显示为大图标时生效";
    await loadViews();
    bind();
    if (!hasKsu()) {
      $("version").textContent = "未检测到 KernelSU WebUI 接口";
      flashBanner("请使用 KernelSU 管理器的「打开」按钮进入本页面");
      $("installBadge").textContent = "不可用";
      setButtonsDisabled(true);
      return;
    }
    state.index = await loadIndex() || [];
    state.index.forEach(function (en) { if (en && en.k) state.indexMap[en.k] = en; });
    await refresh();
    // 打开页面后静默检查一次图标包，有更新时直接显示在卡片上
    if (state.status.ARCHIVE_ICONS === "1") checkIcons(false);
    // 应用名解析比状态慢，先渲染包名，拿到后再补一次
    loadLabels().then(function (ok) {
      if (ok) renderList();
    }).catch(function () {});
  }

  init();
})();
