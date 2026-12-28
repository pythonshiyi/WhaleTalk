/* 全站 AI 活动搜集 · 前端 */
(function () {
  "use strict";

  var $ = function (sel) { return document.querySelector(sel); };
  var $$ = function (sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); };

  var DEFAULT_CATS = [
    { id: "contest", name: "比赛/大赛", emoji: "🏆" },
    { id: "call", name: "征集/征稿", emoji: "📝" },
    { id: "benefit", name: "福利/免费领", emoji: "🎁" },
    { id: "invite", name: "注册/邀请奖励", emoji: "🤝" },
    { id: "trial", name: "内测/试用", emoji: "🧪" },
    { id: "event", name: "活动/直播/课程", emoji: "📡" },
    { id: "recruit", name: "招募/扶持计划", emoji: "🌱" },
    { id: "other", name: "其他活动", emoji: "✨" }
  ];

  var state = {
    items: [], total: 0, facets: {}, stats: {}, categories: DEFAULT_CATS.slice(),
    lastRun: null, settings: {},
    filters: { category: "all", status: "all", source: "all", days: 0, sort: "latest", keyword: "" },
    limit: 60, collecting: false, jobId: "", pollTimer: null
  };

  function toast(msg) {
    var el = $("#toast");
    if (!el) return;
    el.textContent = String(msg);
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.classList.add("hidden"); }, 3800);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function unwrap(r) {
    for (var i = 0; i < 4; i++) {
      if (typeof r === "string") {
        var s = r.trim();
        if (!s) return r;
        try { r = JSON.parse(s); } catch (e) { return r; }
        continue;
      }
      if (r && typeof r === "object" && !Array.isArray(r) && "plugin_id" in r && "result" in r) {
        r = r.result;
        continue;
      }
      return r;
    }
    return r;
  }

  function invoke(action, args, guardMs) {
    if (!(window.whale && window.whale.plugin)) {
      return Promise.reject(new Error("鲸语桥未就绪（请从插件中心打开本界面）"));
    }
    var p = window.whale.plugin.invoke(action, args || {});
    var guard = new Promise(function (_, reject) {
      setTimeout(function () { reject(new Error("鲸语桥无响应（请从插件中心打开本界面）")); }, guardMs || 180000);
    });
    return Promise.race([p, guard]).then(unwrap);
  }

  function fmtErr(r) {
    if (!r) return "未知错误";
    var s = r.error || "操作失败";
    if (r.hint) s += " ｜ " + r.hint;
    return s;
  }

  function openModal(id) { var el = $("#" + id); if (el) el.classList.remove("hidden"); }
  function closeModal(id) { var el = $("#" + id); if (el) el.classList.add("hidden"); }

  // ── 渲染 ────────────────────────────────────────────────
  function renderStats() {
    var st = state.stats || {};
    $("#statTotal").textContent = st.total || 0;
    $("#statWeek").textContent = st.week || 0;
    $("#statWechat").textContent = st.wechat || 0;
    $("#statFav").textContent = st.favorite || 0;
    $("#statJoined").textContent = st.joined || 0;
    $("#statUpdated").textContent = st.last_updated ? String(st.last_updated).slice(5, 16) : "—";
  }

  function renderCategoryChips() {
    var box = $("#catChips");
    var facets = state.facets || {};
    var cats = [{ id: "all", name: "全部", emoji: "🗂" }].concat(state.categories || []);
    box.innerHTML = cats.map(function (c) {
      var cnt = c.id === "all" ? (facets.all || 0) : (facets[c.id] || 0);
      var active = state.filters.category === c.id ? " active" : "";
      return '<button type="button" class="chip' + active + '" data-cat="' + esc(c.id) + '">' +
        esc(c.emoji || "") + " " + esc(c.name) + '<span class="cnt">' + cnt + "</span></button>";
    }).join("");
  }

  function renderStatusChips() {
    $$("#statusChips .chip").forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-status") === state.filters.status);
    });
  }

  function renderRunHint() {
    var el = $("#runHint");
    if (!el) return;
    var lr = state.lastRun;
    if (!lr) { el.textContent = "还没有搜集记录：点右上角「立即搜集」开始。"; return; }
    var txt = "最近一次搜集：" + (lr.at || "") + " · 命中 " + (lr.found || 0) + " 条 · 新增 " + (lr.new || 0) +
      " 条 · 深度 " + (lr.depth || "-");
    if (lr.engines) {
      var parts = [];
      Object.keys(lr.engines).forEach(function (k) {
        var e = lr.engines[k] || {};
        parts.push(k + " " + (e.results || 0));
      });
      if (parts.length) txt += " · 来源：" + parts.join(" / ");
    }
    if (lr.errors && lr.errors.length) txt += " · 部分源不可用：" + lr.errors[0].slice(0, 80);
    el.textContent = txt;
  }

  function cardHtml(it) {
    var catCls = "cat-" + esc(it.category || "other");
    var ignoredCls = it.ignored ? " ignored" : "";
    var srcCls = it.source === "wechat" ? "wechat" : "web";
    var badges = [];
    if (it.is_new && !it.ignored) badges.push('<span class="badge new">NEW</span>');
    badges.push('<span class="badge cat">' + esc(it.category_emoji || "") + " " + esc(it.category_name || "活动") + "</span>");
    badges.push('<span class="badge ' + srcCls + '">' + esc(it.source_label || (it.source === "wechat" ? "微信公众号" : "网页")) + "</span>");
    if (it.account) badges.push('<span class="badge account" title="' + esc(it.account) + '">' + esc(it.account) + "</span>");
    var meta = [];
    meta.push("发布：" + esc(it.published_label || "时间未知") + (it.age_text ? "（" + esc(it.age_text) + "）" : ""));
    meta.push("相关度 " + (it.score || 0));
    if (it.matched_keywords && it.matched_keywords.length) {
      meta.push("命中词：" + esc(it.matched_keywords.slice(0, 5).join("、")));
    }
    var favCls = it.favorite ? " on fav" : "";
    var joinCls = it.joined ? " on join" : "";
    var ignCls = it.ignored ? " on ignore" : "";
    return '<article class="event-card ' + catCls + ignoredCls + '" data-id="' + esc(it.id) + '">' +
      '<div class="ev-badges">' + badges.join("") + "</div>" +
      '<div class="ev-head"><a class="ev-title" href="' + esc(it.url) + '" target="_blank" rel="noopener noreferrer">' + esc(it.title || "（无标题）") + "</a></div>" +
      (it.snippet ? '<div class="ev-snippet">' + esc(it.snippet) + "</div>" : "") +
      '<div class="ev-meta">' + meta.join(" · ") + "</div>" +
      '<div class="ev-actions">' +
      '<a class="btn" href="' + esc(it.url) + '" target="_blank" rel="noopener noreferrer">🔗 打开原文</a>' +
      '<button class="btn' + favCls + '" type="button" data-act="favorite" data-id="' + esc(it.id) + '">' + (it.favorite ? "★ 已收藏" : "☆ 收藏") + "</button>" +
      '<button class="btn' + joinCls + '" type="button" data-act="joined" data-id="' + esc(it.id) + '">' + (it.joined ? "✓ 已参与" : "○ 标记参与") + "</button>" +
      '<button class="btn' + ignCls + '" type="button" data-act="ignored" data-id="' + esc(it.id) + '">' + (it.ignored ? "↩ 恢复显示" : "忽略") + "</button>" +
      '<button class="btn" type="button" data-act="copy" data-id="' + esc(it.id) + '">复制链接</button>' +
      "</div></article>";
  }

  function renderList() {
    var box = $("#eventList");
    var items = state.items || [];
    $("#resultCount").textContent = (state.total || 0) + " 条";
    box.innerHTML = items.map(cardHtml).join("");
    $("#emptyState").classList.toggle("hidden", items.length > 0);
    $("#btnMore").classList.toggle("hidden", items.length >= (state.total || 0));
  }

  function renderAll() {
    renderStats();
    renderCategoryChips();
    renderStatusChips();
    renderList();
    renderRunHint();
  }

  // ── 数据加载 ────────────────────────────────────────────
  function loadList(resetLimit) {
    if (resetLimit) state.limit = 60;
    var f = state.filters;
    return invoke("list_activities", {
      category: f.category, status: f.status, source: f.source, days: f.days,
      sort: f.sort, keyword: f.keyword, limit: state.limit, offset: 0
    }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      state.items = r.items || [];
      state.total = r.total || 0;
      state.facets = r.facets || {};
      state.stats = r.stats || {};
      state.lastRun = r.last_run || null;
      if (r.categories && r.categories.length) state.categories = r.categories;
      renderAll();
    }).catch(function (e) { toast("读取活动列表失败：" + e.message); });
  }

  function loadSettings() {
    return invoke("get_settings").then(function (r) {
      if (!r || !r.ok) return;
      state.settings = r.settings || {};
      var st = state.settings;
      $("#sLookback").value = st.lookback_days == null ? 30 : st.lookback_days;
      $("#sDepth").value = st.search_depth || "standard";
      $("#sFetchDetail").checked = st.fetch_detail !== false;
      $("#sFetchLimit").value = st.fetch_detail_limit == null ? 16 : st.fetch_detail_limit;
      $("#sMaxStore").value = st.max_store == null ? 1000 : st.max_store;
      $("#sExclude").value = st.exclude_keywords || "";
    }).catch(function (e) { toast("读取设置失败：" + e.message); });
  }

  function saveSettings() {
    var payload = {
      lookback_days: Number($("#sLookback").value || 30),
      search_depth: $("#sDepth").value,
      fetch_detail: $("#sFetchDetail").checked,
      fetch_detail_limit: Number($("#sFetchLimit").value || 0),
      max_store: Number($("#sMaxStore").value || 1000),
      exclude_keywords: $("#sExclude").value
    };
    return invoke("save_settings", payload).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      state.settings = r.settings || payload;
      toast("设置已保存");
      closeModal("settingsModal");
    }).catch(function (e) { toast("保存设置失败：" + e.message); });
  }

  // ── 搜集任务 ────────────────────────────────────────────
  function setCollecting(on, msg) {
    state.collecting = !!on;
    var btn = $("#btnCollect"), btn2 = $("#btnSearchOnline");
    if (btn) btn.disabled = !!on;
    if (btn2) btn2.disabled = !!on;
    var bar = $("#jobBar");
    if (bar) bar.classList.toggle("hidden", !on);
    if (msg) { var t = $("#jobText"); if (t) t.textContent = msg; }
    if (!on) { var f = $("#jobFill"); if (f) f.style.width = "0%"; }
  }

  function finishCollect(r) {
    var msg = "搜集完成：命中 " + (r.found || 0) + " 条，新增 " + (r.new || 0) + " 条";
    if (r.elapsed_s != null) msg += "（" + r.elapsed_s + "s）";
    if (r.errors && r.errors.length) msg += "，部分源不可用";
    toast(msg);
  }

  function pollJob(jobId) {
    clearTimeout(state.pollTimer);
    invoke("__job_status", { job_id: jobId }).then(function (res) {
      if (state.jobId !== jobId) return;
      var job = res && res.job;
      if (!job) { state.jobId = ""; setCollecting(false); toast("任务状态丢失，请重试"); return; }
      var text = $("#jobText"), fill = $("#jobFill");
      if (text) text.textContent = job.message || job.phase || "搜索中…";
      var pct = (job.total && job.progress != null) ? Math.min(100, Math.round(job.progress / job.total * 100)) : 15;
      if (fill) fill.style.width = pct + "%";
      if (job.running) {
        state.pollTimer = setTimeout(function () { pollJob(jobId); }, 700);
        return;
      }
      state.jobId = "";
      setCollecting(false);
      if (job.error) { toast("搜集失败：" + job.error); return; }
      var result = job.result;
      if (typeof result === "string") { try { result = JSON.parse(result); } catch (e) { result = null; } }
      if (!result || !result.ok) { toast("搜集失败：" + ((result && result.error) || "无结果")); return; }
      finishCollect(result);
      loadList(true);
    }).catch(function (e) {
      if (state.jobId !== jobId) return;
      state.jobId = "";
      setCollecting(false);
      toast("查询任务失败：" + e.message);
    });
  }

  function startCollect(extra) {
    if (state.collecting) return;
    setCollecting(true, "正在准备搜索…");
    var args = { async: true };
    if (extra) Object.keys(extra).forEach(function (k) { args[k] = extra[k]; });
    invoke("collect", args).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      if (r.async && r.job_id) {
        state.jobId = r.job_id;
        pollJob(r.job_id);
      } else {
        setCollecting(false);
        finishCollect(r);
        loadList(true);
      }
    }).catch(function (e) {
      setCollecting(false);
      toast("搜集失败：" + e.message);
    });
  }

  function cancelJob() {
    if (!state.jobId) return;
    var id = state.jobId;
    var text = $("#jobText");
    if (text) text.textContent = "正在取消…";
    invoke("__job_cancel", { job_id: id }).catch(function () {});
  }

  // ── 标记 / 复制 ─────────────────────────────────────────
  function toggleFlag(item, act) {
    var flag = act;
    if (act === "favorite") flag = item.favorite ? "unfavorite" : "favorite";
    else if (act === "joined") flag = item.joined ? "unjoined" : "joined";
    else if (act === "ignored") flag = item.ignored ? "unignore" : "ignored";
    return invoke("mark_activity", { id: item.id, flag: flag }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      toast(flag === "favorite" ? "已收藏" : flag === "unfavorite" ? "已取消收藏"
        : flag === "joined" ? "已标记为已参与" : flag === "unjoined" ? "已取消参与标记"
          : flag === "ignored" ? "已忽略该活动" : "已恢复显示");
      return loadList(false);
    }).catch(function (e) { toast("操作失败：" + e.message); });
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).catch(function () { return fallbackCopy(text); });
    }
    return Promise.resolve(fallbackCopy(text));
  }

  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    if (!ok) throw new Error("复制失败");
  }

  function showLogs() {
    openModal("logsModal");
    var box = $("#logsBody");
    box.innerHTML = '<div class="hint">加载中…</div>';
    invoke("logs", { limit: 120 }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      var logs = r.logs || [];
      box.innerHTML = logs.length ? logs.map(function (x) {
        return '<div class="log-line lv-' + esc(x.level || "info") + '"><span class="hint">' +
          esc(x.time || "") + "</span> " + esc(x.msg || "") + "</div>";
      }).join("") : '<div class="empty-tip">暂无日志</div>';
    }).catch(function (e) { box.innerHTML = '<div class="hint">' + esc(e.message) + "</div>"; });
  }

  // ── 事件绑定 ────────────────────────────────────────────
  function bind() {
    $("#btnCollect").onclick = function () { startCollect({}); };
    $("#btnSearchOnline").onclick = function () {
      var q = $("#searchInput").value.trim();
      var extra = {};
      if (q) extra.query = q;
      if (state.filters.category !== "all") extra.category = state.filters.category;
      startCollect(extra);
    };
    $("#btnJobCancel").onclick = cancelJob;
    $("#btnLogs").onclick = showLogs;
    $("#btnSettings").onclick = function () {
      loadSettings().then(function () { openModal("settingsModal"); });
    };
    $("#btnSaveSettings").onclick = saveSettings;

    $("#catChips").onclick = function (ev) {
      var b = ev.target.closest ? ev.target.closest("[data-cat]") : null;
      if (!b) return;
      state.filters.category = b.getAttribute("data-cat") || "all";
      loadList(true);
    };
    $("#statusChips").onclick = function (ev) {
      var b = ev.target.closest ? ev.target.closest("[data-status]") : null;
      if (!b) return;
      state.filters.status = b.getAttribute("data-status") || "all";
      loadList(true);
    };
    $("#sourceFilter").onchange = function () { state.filters.source = this.value; loadList(true); };
    $("#daysFilter").onchange = function () { state.filters.days = Number(this.value || 0); loadList(true); };
    $("#sortSelect").onchange = function () { state.filters.sort = this.value; loadList(true); };
    $("#searchInput").oninput = function () {
      var v = this.value.trim();
      clearTimeout(bind._st);
      bind._st = setTimeout(function () { state.filters.keyword = v; loadList(true); }, 250);
    };
    $("#searchInput").onkeydown = function (ev) {
      if (ev.key === "Enter") {
        clearTimeout(bind._st);
        state.filters.keyword = this.value.trim();
        loadList(true);
      }
    };
    $("#btnMore").onclick = function () { state.limit += 60; loadList(false); };

    $("#eventList").onclick = function (ev) {
      var btn = ev.target.closest ? ev.target.closest("[data-act]") : null;
      if (!btn) return;
      var act = btn.getAttribute("data-act");
      var id = btn.getAttribute("data-id");
      var item = (state.items || []).filter(function (x) { return x.id === id; })[0];
      if (!item) return;
      if (act === "copy") {
        ev.preventDefault();
        copyText(item.url || "").then(function () { toast("原文链接已复制"); })
          .catch(function (e) { toast("复制失败：" + e.message); });
        return;
      }
      ev.preventDefault();
      toggleFlag(item, act);
    };

    $$("[data-close]").forEach(function (b) {
      b.onclick = function () { closeModal(b.getAttribute("data-close")); };
    });
    $$(".modal").forEach(function (m) {
      m.addEventListener("click", function (ev) { if (ev.target === m) m.classList.add("hidden"); });
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") $$(".modal").forEach(function (m) { m.classList.add("hidden"); });
    });
  }

  function boot() {
    bind();
    loadSettings().then(function () { return loadList(true); })
      .catch(function (e) { toast("初始化失败：" + e.message); });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
