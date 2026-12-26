(function () {
  "use strict";

  var $ = function (s) { return document.querySelector(s); };
  var state = {
    recipe: null,       // 后端返回的完整配方
    items: [],          // 最近一次结果
    cols: [],
    authProfiles: [],
    selectedAuth: "",
    jobId: ""
  };

  function setJob(jobId) {
    state.jobId = jobId || "";
    var btn = $("#btnCancel");
    if (btn) btn.classList.toggle("hidden", !state.jobId);
  }

  function downloadBlob(filename, blob) {
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  }

  function stamp() {
    return new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      if (c === "&") return "&amp;";
      if (c === "<") return "&lt;";
      if (c === ">") return "&gt;";
      if (c === '"') return "&quot;";
      return "&#39;";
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

  function invoke(action, args) {
    if (!(window.whale && window.whale.plugin && window.whale.plugin.invoke)) {
      return Promise.reject(new Error("鲸语桥未就绪：请从「插件中心」打开本界面"));
    }
    return Promise.resolve(window.whale.plugin.invoke(action, args || {})).then(unwrap);
  }

  function toast(t) {
    var el = $("#toast");
    el.textContent = String(t);
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.classList.add("hidden"); }, 2600);
  }

  function log(t) {
    var el = $("#log");
    el.textContent = String(t).slice(-4000);
  }

  function setStatus(text, kind) {
    var el = $("#status");
    el.textContent = text;
    el.className = "status" + (kind ? " " + kind : "");
  }

  function busy(on) {
    ["#btnProbe", "#btnDiscover", "#btnExtract", "#btnRun", "#btnMonitor"].forEach(function (s) { $(s).disabled = !!on; });
  }

  function payload(extra) {
    var out = {
      url: $("#url").value.trim(),
      auth: $("#authSel").value,
      pages: $("#pages").value.trim() || "1"
    };
    if (state.recipe && state.recipe.id) out.recipe_id = state.recipe.id;
    if (extra) Object.keys(extra).forEach(function (k) { out[k] = extra[k]; });
    return out;
  }

  // ── 结果表格 ──────────────────────────────────────────────
  function renderTable(items) {
    state.items = items || [];
    var cols = [];
    (state.items || []).forEach(function (row) {
      Object.keys(row || {}).forEach(function (k) { if (cols.indexOf(k) < 0) cols.push(k); });
    });
    state.cols = cols;
    var box = $("#resultBox");
    if (!state.items.length) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    var html = "<thead><tr><th>#</th>" + cols.map(function (c) { return "<th>" + esc(c) + "</th>"; }).join("") + "</tr></thead><tbody>";
    state.items.slice(0, 200).forEach(function (row, i) {
      html += "<tr><td>" + (i + 1) + "</td>" + cols.map(function (c) {
        var v = row[c] == null ? "" : String(row[c]);
        return "<td>" + esc(v.slice(0, 300)) + "</td>";
      }).join("") + "</tr>";
    });
    html += "</tbody>";
    $("#resultTable").innerHTML = html;
    $("#resultTitle").textContent = "结果 · " + state.items.length + " 条";
  }

  function exportCsv() {
    if (!state.cols.length) { toast("还没有结果可导出"); return; }
    function cell(v) {
      var s = v == null ? "" : String(v);
      if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
      return /[",\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    }
    var lines = [state.cols.map(cell).join(",")];
    state.items.forEach(function (row) { lines.push(state.cols.map(function (c) { return cell(row[c]); }).join(",")); });
    var blob = new Blob(["\ufeff" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
    downloadBlob("weaver_" + stamp() + ".csv", blob);
  }

  function exportJson() {
    if (!state.items.length) { toast("还没有结果可导出"); return; }
    var blob = new Blob([JSON.stringify(state.items, null, 2)], { type: "application/json;charset=utf-8" });
    downloadBlob("weaver_" + stamp() + ".json", blob);
  }

  function exportRecipes() {
    invoke("recipe_export", {}).then(function (r) {
      if (!r || !r.ok) { toast("导出配方失败：" + ((r && r.error) || "")); return; }
      var blob = new Blob([JSON.stringify(r, null, 2)], { type: "application/json;charset=utf-8" });
      downloadBlob("weaver_recipes_" + stamp() + ".json", blob);
      toast("已导出 " + ((r.recipes || []).length) + " 个配方");
    }).catch(function (e) { toast("导出配方失败：" + (e && e.message ? e.message : e)); });
  }

  function importRecipesFile(file) {
    if (!file) return;
    var reader = new FileReader();
    reader.onload = function () {
      var data;
      try { data = JSON.parse(String(reader.result || "")); } catch (e) { toast("导入文件不是合法 JSON"); return; }
      var recipes = (data && data.recipes) ? data.recipes : data;
      invoke("recipe_import", { recipes: recipes }).then(function (r) {
        if (!r || !r.ok) { toast("导入配方失败：" + ((r && r.error) || "")); return; }
        toast("已导入 " + (r.count || 0) + " 个配方" + ((r.skipped || 0) ? "（跳过 " + r.skipped + " 个）" : ""));
        refreshRecipes();
      }).catch(function (e) { toast("导入配方失败：" + (e && e.message ? e.message : e)); });
    };
    reader.readAsText(file, "utf-8");
  }

  // ── 采集台 ────────────────────────────────────────────────
  function doProbe() {
    if (!$("#url").value.trim()) { toast("先填 URL"); return; }
    busy(true);
    setStatus("探测中…");
    invoke("probe", payload()).then(function (r) {
      busy(false);
      if (!r) { setStatus("探测无返回", "err"); return; }
      if (r.ok) {
        setStatus("✓ " + r.status + " · " + r.engine + " · " + r.bytes + "B · " + r.elapsed_ms + "ms · 标题：" + (r.title || "（无）"), "ok");
        log(JSON.stringify(r, null, 1));
      } else {
        setStatus("✗ " + (r.status || 0) + " · " + (r.error || "") + (r.block_reason ? " · " + r.block_reason : "") +
          (r.blocked ? "（疑似风控/需登录，可在登录态标签页配 cookie）" : ""), "err");
        log(JSON.stringify(r, null, 1));
      }
    }).catch(function (e) { busy(false); setStatus("探测失败：" + (e && e.message ? e.message : e), "err"); });
  }

  function doDiscover() {
    if (!$("#url").value.trim()) { toast("先填 URL"); return; }
    busy(true);
    setStatus("识别结构…");
    invoke("discover", payload()).then(function (r) {
      busy(false);
      if (!r || !r.ok) {
        setStatus("识别失败：" + ((r && r.error) || "未知"), "err");
        log(JSON.stringify(r, null, 1));
        return;
      }
      state.recipe = r.recipe_draft || null;
      $("#fieldsJson").value = JSON.stringify(r.fields || {}, null, 1);
      $("#draftBox").classList.remove("hidden");
      var src = r.used_list === "jsonld" ? " · 来源：JSON-LD" :
        (r.used_list === "embedded_json" ? " · 来源：嵌入 JSON" : "");
      $("#draftInfo").textContent = "列表选择器：" + ((r.list && r.list.selector) || "（无）") +
        "（" + (r.list && r.list.desc ? r.list.desc : "") + "）· 抓出 " + r.count + " 条" + src;
      renderTable(r.preview || []);
      setStatus("✓ 识别到 " + r.count + " 条（预览最多 5 条）；可改 fields 里的候选规则后保存为配方", "ok");
      log("list=" + JSON.stringify(r.list) + "\nfields=" + JSON.stringify(r.fields));
    }).catch(function (e) { busy(false); setStatus("识别失败：" + (e && e.message ? e.message : e), "err"); });
  }

  function currentRecipe() {
    var fields;
    try { fields = JSON.parse($("#fieldsJson").value || "{}"); } catch (e) { toast("fields 不是合法 JSON"); return null; }
    var base = state.recipe || {};
    if (!base.url) base.url = $("#url").value.trim();
    base.url = $("#url").value.trim() || base.url;
    base.auth = $("#authSel").value || "";
    base.name = base.name || "";
    base.fields = fields;
    return base;
  }

  function doExtract() {
    if (!$("#url").value.trim() && !(state.recipe && state.recipe.url)) { toast("先填 URL"); return; }
    busy(true);
    setStatus("抽取中…");
    var args = payload();
    var rc = currentRecipe();
    if (rc && rc.fields && Object.keys(rc.fields).length) args.recipe = rc;
    invoke("extract", args).then(function (r) {
      busy(false);
      if (!r || !r.ok) { setStatus("抽取失败：" + ((r && r.error) || "未知"), "err"); log(JSON.stringify(r, null, 1)); return; }
      renderTable(r.items || []);
      var healed = (r.healed || []);
      setStatus("✓ 抽取 " + r.count + " 条" + (healed.length ? "；自愈：" + healed.join("；") : ""), "ok");
      log(JSON.stringify({ count: r.count, used_fields: r.used_fields, missing: r.missing, healed: healed }, null, 1));
    }).catch(function (e) { busy(false); setStatus("抽取失败：" + (e && e.message ? e.message : e), "err"); });
  }

  function pollJob(jobId) {
    return invoke("__job_status", { job_id: jobId }).then(function (r) {
      var job = r && r.job ? r.job : r;
      if (!job) return Promise.reject(new Error("任务不存在"));
      if (job.running) {
        setStatus("采集中… " + (job.message || job.phase || "") + " (" + (job.progress || 0) + "/" + (job.total || "?") + ")");
        return new Promise(function (res) { setTimeout(res, 700); }).then(function () { return pollJob(jobId); });
      }
      return job;
    });
  }

  function doRun() {
    var rc = currentRecipe();
    if (!rc) return;
    if (!rc.name) rc.name = (rc.url || "采集").slice(0, 60);
    busy(true);
    invoke("recipe_save", { recipe: rc }).then(function (s) {
      if (!s || !s.ok) throw new Error((s && s.error) || "保存配方失败");
      state.recipe = s.recipe;
      setStatus("配方已保存，开始分页采集…");
      return invoke("run", { recipe_id: s.id, pages: $("#pages").value.trim() || "1" });
    }).then(function (r) {
      if (!r || !r.ok) throw new Error((r && r.error) || "启动失败");
      setJob(r.job_id);
      return pollJob(r.job_id);
    }).then(function (job) {
      busy(false);
      setJob("");
      if (job.error && !job.result) { setStatus("采集失败：" + job.error, "err"); return; }
      var res = job.result || {};
      renderTable(res.items || []);
      setStatus("✓ 采集 " + (res.count || 0) + " 条（去重后）" + (res.errors && res.errors.length ? "；错误：" + res.errors.join(" | ") : "") +
        (res.warning ? "；" + res.warning : "") +
        (res.notes && res.notes.length ? "；" + res.notes.join("；") : "") +
        (res.healed && res.healed.length ? "；自愈：" + res.healed.join("；") : ""), (res.count || 0) > 0 ? "ok" : "warn");
      log(JSON.stringify({ count: res.count, errors: res.errors, warning: res.warning, notes: res.notes, healed: res.healed, duration_ms: res.duration_ms }, null, 1));
      refreshRecipes();
    }).catch(function (e) { busy(false); setJob(""); setStatus("采集失败：" + (e && e.message ? e.message : e), "err"); });
  }

  function doMonitor() {
    if (!$("#url").value.trim() && !(state.recipe && state.recipe.url)) { toast("请先填 URL"); return; }
    var rc = currentRecipe();
    if (!rc) return;
    if (!rc.name) rc.name = (rc.url || "采集").slice(0, 60);
    busy(true);
    setStatus("对比快照中…");
    invoke("recipe_save", { recipe: rc }).then(function (s) {
      if (!s || !s.ok) throw new Error((s && s.error) || "保存配方失败");
      state.recipe = s.recipe;
      return invoke("monitor", { recipe_id: s.id, pages: $("#pages").value.trim() || "1" });
    }).then(function (r) {
      busy(false);
      if (!r || !r.ok) {
        var emsg = (r && (r.error || (r.errors && r.errors.join(" | ")) || (r.warnings && r.warnings.join("；")))) || "监控失败";
        throw new Error(emsg);
      }
      var counts = r.counts || {};
      var head = r.not_modified ? "内容未修改（304）" : (r.first_run ? "首次建立快照" : (r.changed ? "发现变化" : "无变化"));
      var tail = (r.warnings && r.warnings.length ? "；" + r.warnings.join("；") : "") +
        (r.degraded ? "；结果异常已降级（请检查页面结构或风控）" : "");
      setStatus("? " + head + "：新增 " + (counts.added || 0) + " / 删除 " + (counts.removed || 0) +
        " / 变更 " + (counts.changed || 0) + " / 未变 " + (counts.unchanged || 0) + tail,
        r.changed || r.degraded ? "warn" : "ok");
      renderTable((r.added || []).concat((r.changed_items || []).map(function (x) { return x.new; })));
      log(JSON.stringify({ counts: counts, added: r.added, removed: r.removed, changed_items: r.changed_items, warnings: r.warnings, degraded: r.degraded }, null, 1));
    }).catch(function (e) { busy(false); setStatus("监控失败：" + (e && e.message ? e.message : e), "err"); });
  }

  function doSaveRecipe() {
    var rc = currentRecipe();
    if (!rc) return;
    if (!rc.name) rc.name = (rc.url || "采集").slice(0, 60);
    invoke("recipe_save", { recipe: rc }).then(function (r) {
      if (!r || !r.ok) { toast("保存失败：" + ((r && r.error) || "")); return; }
      state.recipe = r.recipe;
      toast("已保存配方：" + r.id);
      refreshRecipes();
      setStatus("已保存配方 " + r.id + " · " + r.recipe.name, "ok");
    }).catch(function (e) { toast("保存失败：" + (e && e.message ? e.message : e)); });
  }

  // ── 配方列表 ──────────────────────────────────────────────
  function refreshRecipes() {
    invoke("recipe_list", {}).then(function (r) {
      var list = (r && r.recipes) || [];
      var box = $("#recipeList");
      box.innerHTML = list.length ? list.map(function (it) {
        return '<div class="item" data-id="' + esc(it.id) + '">' +
          '<div class="grow"><div class="name">' + esc(it.name || "(未命名)") + '</div>' +
          '<div class="meta">' + esc(it.id) + " · " + esc(it.url) + (it.auth ? " · 登录态:" + esc(it.auth) : "") + "</div></div>" +
          '<button class="btn small" data-act="load" type="button">载入</button>' +
          '<button class="btn small" data-act="run" type="button">采集</button>' +
          '<button class="btn small" data-act="rollback" type="button" title="回滚到上一次自愈前的版本">回滚</button>' +
          '<button class="btn small" data-act="del" type="button">删除</button></div>';
      }).join("") : '<div class="meta">还没有配方。在「采集台」识别结构并保存。</div>';
      var sel = $("#recipeSel");
      sel.innerHTML = '<option value="">— 从配方载入（可选） —</option>' + list.map(function (it) {
        return '<option value="' + esc(it.id) + '">' + esc(it.name || it.id) + "</option>";
      }).join("");
    }).catch(function (e) { toast("读取配方失败：" + (e && e.message ? e.message : e)); });
  }

  function loadRecipe(id) {
    invoke("recipe_get", { id: id }).then(function (r) {
      if (!r || !r.ok || !r.recipe) { toast("配方不存在"); return; }
      state.recipe = r.recipe;
      $("#url").value = r.recipe.url || "";
      $("#fieldsJson").value = JSON.stringify(r.recipe.fields || {}, null, 1);
      $("#draftBox").classList.remove("hidden");
      $("#draftInfo").textContent = "已载入配方 " + (r.recipe.name || r.recipe.id) + " · 列表选择器：" + ((r.recipe.list && r.recipe.list.selector) || "");
      if (r.recipe.auth) $("#authSel").value = r.recipe.auth;
      switchTab("collect");
      setStatus("已载入配方 " + (r.recipe.name || r.recipe.id) + "，可直接抽取", "ok");
    }).catch(function (e) { toast("读取配方失败：" + (e && e.message ? e.message : e)); });
  }

  // ── 登录态 ────────────────────────────────────────────────
  function refreshAuth() {
    return invoke("auth_list", {}).then(function (r) {
      var list = (r && r.profiles) || [];
      state.authProfiles = list;
      var box = $("#authList");
      box.innerHTML = list.length ? list.map(function (p) {
        var ts = p.updated_at ? new Date(p.updated_at * 1000).toLocaleString() : "";
        return '<div class="item" data-name="' + esc(p.name) + '">' +
          '<div class="grow"><div class="name">' + esc(p.name) + '</div>' +
          '<div class="meta">' + p.cookie_count + " 个 cookie · " + p.header_count + " 个头 · " +
          (p.domains && p.domains.length ? "域名：" + esc(p.domains.join(", ")) : "未绑定域名") +
          (p.note ? " · " + esc(p.note) : "") + (ts ? " · " + esc(ts) : "") + "</div></div>" +
          '<button class="btn small" data-act="sel" type="button">选中</button>' +
          '<button class="btn small" data-act="del" type="button">删除</button></div>';
      }).join("") : '<div class="meta">还没有登录态档案。</div>';
      var sel = $("#authSel");
      var cur = sel.value;
      sel.innerHTML = '<option value="">不使用登录态</option>' + list.map(function (p) {
        return '<option value="' + esc(p.name) + '">登录态：' + esc(p.name) + "（" + p.cookie_count + " cookie）</option>";
      }).join("");
      if (cur) sel.value = cur;
    });
  }

  function saveAuth() {
    var name = $("#authName").value.trim();
    if (!name) { toast("先填档案名"); return; }
    var raw = $("#authCookie").value.trim();
    var headersRaw = $("#authHeaders").value.trim();
    var domains = $("#authDomains").value.trim();
    if (!domains) {
      var u = $("#url").value.trim();
      if (u) { try { domains = new URL(u).hostname; } catch (e) { domains = ""; } }
    }
    if (!domains) { toast("填写适用域名（如 example.com），防止登录态被发往其他站点"); return; }
    var args = { name: name, domains: domains };
    if (raw) {
      if (raw.charAt(0) === "{" || raw.charAt(0) === "[") {
        try { args.cookies = JSON.parse(raw); } catch (e) { args.cookies = raw; }
      } else { args.cookies = raw; }
    }
    if (headersRaw) {
      try { args.headers = JSON.parse(headersRaw); } catch (e) { toast("headers 不是合法 JSON"); return; }
    }
    invoke("auth_save", args).then(function (r) {
      if (!r || !r.ok) { toast("保存失败：" + ((r && r.error) || "")); return; }
      toast("已保存登录态：" + name + "（" + r.profile.cookies + " 个 cookie）");
      $("#authCookie").value = "";
      if (!state.recipe && !$("#url").value.trim()) $("#authDomains").value = "";
      refreshAuth();
    }).catch(function (e) { toast("保存失败：" + (e && e.message ? e.message : e)); });
  }

  function verifyAuth(name) {
    var url = $("#verifyUrl").value.trim();
    if (!name) { toast("先选一个档案"); return; }
    if (!url) { toast("填一个要验证的 URL"); return; }
    setStatus("验证中…");
    invoke("auth_verify", { name: name, url: url }).then(function (r) {
      if (r && r.ok) { toast("✓ 会话有效：" + (r.title || url)); }
      else { toast("✗ 会话无效：" + ((r && r.error) || "") + ((r && r.status) ? " (HTTP " + r.status + ")" : "")); }
      log(JSON.stringify(r, null, 1));
    }).catch(function (e) { toast("验证失败：" + (e && e.message ? e.message : e)); });
  }

  function switchTab(name) {
    document.querySelectorAll(".tab").forEach(function (b) {
      b.classList.toggle("on", b.getAttribute("data-tab") === name);
    });
    document.querySelectorAll(".panel").forEach(function (p) {
      p.classList.toggle("on", p.id === "tab-" + name);
    });
  }

  function bind() {
    document.querySelectorAll(".tab").forEach(function (b) {
      b.addEventListener("click", function () { switchTab(b.getAttribute("data-tab")); });
    });
    $("#btnProbe").addEventListener("click", doProbe);
    $("#btnDiscover").addEventListener("click", doDiscover);
    $("#btnExtract").addEventListener("click", doExtract);
    $("#btnRun").addEventListener("click", doRun);
    $("#btnMonitor").addEventListener("click", doMonitor);
    $("#btnSaveRecipe").addEventListener("click", doSaveRecipe);
    $("#btnExport").addEventListener("click", exportCsv);
    $("#btnExportJson").addEventListener("click", exportJson);
    $("#btnCancel").addEventListener("click", function () {
      if (!state.jobId) return;
      invoke("__job_cancel", { job_id: state.jobId }).then(function () {
        toast("已请求取消任务");
      }).catch(function (e) { toast("取消失败：" + (e && e.message ? e.message : e)); });
    });
    $("#btnRefreshRecipes").addEventListener("click", refreshRecipes);
    $("#btnExportRecipes").addEventListener("click", exportRecipes);
    $("#btnImportRecipes").addEventListener("click", function () { $("#recipeImportFile").click(); });
    $("#recipeImportFile").addEventListener("change", function () {
      importRecipesFile(this.files && this.files[0]);
      this.value = "";
    });
    $("#btnAuthSave").addEventListener("click", saveAuth);
    $("#btnAuthVerify").addEventListener("click", function () {
      var sel = document.querySelector("#authList .item.sel");
      verifyAuth(sel ? sel.getAttribute("data-name") : ($("#authSel").value || ""));
    });
    $("#recipeSel").addEventListener("change", function () { if (this.value) loadRecipe(this.value); });
    $("#recipeList").addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-act]");
      var item = e.target.closest(".item");
      if (!btn || !item) return;
      var id = item.getAttribute("data-id");
      var act = btn.getAttribute("data-act");
      if (act === "load") loadRecipe(id);
      else if (act === "run") { loadRecipe(id); setTimeout(doRun, 300); }
      else if (act === "rollback") {
        invoke("recipe_rollback", { id: id }).then(function (r) {
          if (!r || !r.ok) { toast("回滚失败：" + ((r && r.error) || "没有历史版本")); return; }
          toast("已回滚配方");
          refreshRecipes();
          if (state.recipe && state.recipe.id === id) loadRecipe(id);
        }).catch(function (e) { toast("回滚失败：" + (e && e.message ? e.message : e)); });
      }
      else if (act === "del") {
        invoke("recipe_delete", { id: id }).then(function () { toast("已删除"); refreshRecipes(); });
      }
    });
    $("#authList").addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-act]");
      var item = e.target.closest(".item");
      if (!btn || !item) return;
      var name = item.getAttribute("data-name");
      var act = btn.getAttribute("data-act");
      if (act === "sel") {
        document.querySelectorAll("#authList .item").forEach(function (x) { x.classList.toggle("sel", x === item); });
        state.selectedAuth = name;
        $("#authSel").value = name;
        if (!$("#authName").value) $("#authName").value = name;
      } else if (act === "del") {
        invoke("auth_delete", { name: name }).then(function () { toast("已删除 " + name); refreshAuth(); });
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    bind();
    refreshRecipes();
    refreshAuth().catch(function () {});
    invoke("overview", {}).then(function (r) {
      if (r && r.ok) {
        var n = (r.profiles || []).length;
        $("#subtitle").textContent = "配方 " + ((r.tasks && r.tasks.recipes) || 0) + " 个 · 登录态 " + n +
          " 个 · 自愈 " + ((r.tasks && r.tasks.healing_events) || 0) + " 次";
      }
    }).catch(function () {});
  });
})();
