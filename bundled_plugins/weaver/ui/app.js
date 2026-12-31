(function () {
  "use strict";

  var $ = function (s) { return document.querySelector(s); };
  var state = {
    recipe: null,       // 后端返回的完整配方
    items: [],          // 最近一次结果
    cols: [],
    authProfiles: [],
    selectedAuth: "",
    jobId: "",
    sortCol: "",
    sortDir: 1,
    filter: "",
    page: 0,
    pageSize: 100,
    historyRecipeId: "",
    recipes: [],
    recipeQuery: ""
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
    ["#btnProbe", "#btnDiscover", "#btnDiscoverJson", "#btnExtract", "#btnRun", "#btnMonitor"].forEach(function (s) { $(s).disabled = !!on; });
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
  function renderView() {
    var box = $("#resultBox");
    if (!state.items.length) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    var cols = state.cols || [];
    var rows = state.items.map(function (row, i) { return { row: row, idx: i }; });
    if (state.filter) {
      var kw = state.filter.toLowerCase();
      rows = rows.filter(function (x) {
        return cols.some(function (c) {
          return String(x.row[c] == null ? "" : x.row[c]).toLowerCase().indexOf(kw) >= 0;
        });
      });
    }
    if (state.sortCol) {
      var col = state.sortCol;
      var dir = state.sortDir;
      rows.sort(function (a, b) {
        var va = a.row[col] == null ? "" : String(a.row[col]);
        var vb = b.row[col] == null ? "" : String(b.row[col]);
        var na = parseFloat(va), nb = parseFloat(vb);
        var cmp;
        if (!isNaN(na) && !isNaN(nb) && va.trim() !== "" && vb.trim() !== "") cmp = na - nb;
        else cmp = va.localeCompare(vb, "zh-CN");
        return cmp * dir;
      });
    }
    var total = rows.length;
    var pages = Math.max(1, Math.ceil(total / state.pageSize));
    if (state.page >= pages) state.page = pages - 1;
    if (state.page < 0) state.page = 0;
    var start = state.page * state.pageSize;
    var pageRows = rows.slice(start, start + state.pageSize);
    var html = "<thead><tr><th>#</th>" + cols.map(function (c) {
      var arrow = state.sortCol === c ? (state.sortDir > 0 ? " ▲" : " ▼") : "";
      return '<th class="sortable" data-col="' + esc(c) + '">' + esc(c) + arrow + "</th>";
    }).join("") + "</tr></thead><tbody>";
    pageRows.forEach(function (x, i) {
      html += "<tr><td>" + (start + i + 1) + "</td>" + cols.map(function (c) {
        var v = x.row[c] == null ? "" : String(x.row[c]);
        return "<td>" + esc(v.slice(0, 300)) + "</td>";
      }).join("") + "</tr>";
    });
    html += "</tbody>";
    $("#resultTable").innerHTML = html;
    $("#resultTitle").textContent = "结果 · " + state.items.length + " 条";
    $("#resultInfo").textContent = total
      ? ("筛选/显示 " + (start + 1) + "-" + Math.min(total, start + pageRows.length) + " / 共 " + total +
         " 条 · 第 " + (state.page + 1) + "/" + pages + " 页" + (state.sortCol ? " · 按 " + state.sortCol : ""))
      : "无匹配条目";
    $("#btnPrevPage").disabled = state.page <= 0;
    $("#btnNextPage").disabled = state.page >= pages - 1;
  }

  function renderTable(items) {
    state.items = items || [];
    state.page = 0;
    var cols = [];
    (state.items || []).forEach(function (row) {
      Object.keys(row || {}).forEach(function (k) { if (cols.indexOf(k) < 0) cols.push(k); });
    });
    state.cols = cols;
    renderView();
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
      $("#recipeTags").value = "";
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

  function doDiscoverJson() {
    if (!$("#url").value.trim()) { toast("先填 URL"); return; }
    busy(true);
    setStatus("启动浏览器捕获接口…");
    invoke("discover_json", payload()).then(function (r) {
      busy(false);
      if (!r || !r.ok) {
        setStatus("捕获接口失败：" + ((r && r.error) || "未知") + (r && r.hint ? "（" + r.hint + "）" : ""), "err");
        log(JSON.stringify(r, null, 1));
        return;
      }
      var draft = r.recipe_draft || null;
      state.recipe = draft;
      if (draft && draft.url) $("#url").value = draft.url;
      $("#fieldsJson").value = JSON.stringify(r.fields || {}, null, 1);
      $("#recipeTags").value = "";
      $("#draftBox").classList.remove("hidden");
      $("#draftInfo").textContent = "JSON 接口：" + ((draft && draft.url) || "") +
        " · path=" + ((draft && draft.json && draft.json.path) || "（根）") +
        " · 抓到 " + (r.count_items || 0) + " 条";
      renderTable(r.preview || []);
      setStatus("✓ 捕获到 " + r.count + " 个 JSON 接口候选，已用最佳候选生成配方草稿（可改 fields 后保存/抽取）", "ok");
      log(JSON.stringify({ candidates: r.candidates, fields: r.fields }, null, 1));
    }).catch(function (e) { busy(false); setStatus("捕获接口失败：" + (e && e.message ? e.message : e), "err"); });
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
    var tagInput = $("#recipeTags") ? $("#recipeTags").value.trim() : "";
    base.tags = tagInput ? tagInput.split(/[,;，\s]+/).filter(function (t) { return t.trim(); }) : [];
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
      var q = (r.quality && typeof r.quality.score === "number") ? " · 质量 " + r.quality.score : "";
      setStatus("✓ 抽取 " + r.count + " 条" + q + (healed.length ? "；自愈：" + healed.join("；") : "") +
        (r.rolled_back ? "；已自动回滚自愈" : (r.rollback_suggested ? "；建议回滚自愈" : "")) +
        (r.warning ? "；" + r.warning : ""), "ok");
      log(JSON.stringify({ count: r.count, used_fields: r.used_fields, missing: r.missing, healed: healed, quality: r.quality }, null, 1));
    }).catch(function (e) { busy(false); setStatus("抽取失败：" + (e && e.message ? e.message : e), "err"); });
  }

  function pollJob(jobId) {
    return new Promise(function (resolve, reject) {
      var settled = false;
      var offs = [];
      var cleanup = function () {
        offs.forEach(function (off) { try { off(); } catch (e) {} });
        offs = [];
      };
      var finish = function (job) {
        if (settled) return;
        if (!job) { settled = true; cleanup(); reject(new Error("任务不存在")); return; }
        if (job.running) {
          setStatus("采集中… " + (job.message || job.phase || "") + " (" + (job.progress || 0) + "/" + (job.total || "?") + ")");
          return;
        }
        settled = true;
        cleanup();
        resolve(job);
      };
      // 优先：订阅基座自动推送的任务事件（实时进度，无需轮询）
      if (window.whale && typeof window.whale.on === "function") {
        var onEv = function (ev) { if (ev && ev.job && ev.job.id === jobId) finish(ev.job); };
        offs.push(window.whale.on("job.progress", onEv));
        offs.push(window.whale.on("job.done", onEv));
        invoke("__job_status", { job_id: jobId }).then(function (r) {
          finish(r && r.job ? r.job : r);
        }).catch(function () {});
        return;
      }
      // 旧宿主回退：轮询
      var tick = function () {
        if (settled) return;
        invoke("__job_status", { job_id: jobId }).then(function (r) {
          var job = r && r.job ? r.job : r;
          if (!job) { finish(null); return; }
          if (job.running) { finish(job); setTimeout(tick, 700); return; }
          finish(job);
        }).catch(function (e) { if (!settled) { settled = true; reject(e); } });
      };
      tick();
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
      return invoke("run", { recipe_id: s.id, pages: $("#pages").value.trim() || "1",
                             resume: $("#resumeRun").checked });
    }).then(function (r) {
      if (!r || !r.ok) throw new Error((r && r.error) || "启动失败");
      setJob(r.job_id);
      return pollJob(r.job_id);
    }).then(function (job) {
      busy(false);
      setJob("");
      if (job.status === "interrupted" && job.resumable) {
        toast("任务已中断，可在插件中心任务列表点「恢复」继续");
      }
      if (job.error && !job.result) { setStatus("采集失败：" + job.error, "err"); return; }
      var res = job.result || {};
      renderTable(res.items || []);
      var rq = (res.quality && typeof res.quality.score === "number") ? " · 质量 " + res.quality.score : "";
      setStatus("✓ 采集 " + (res.count || 0) + " 条（去重后）" + (res.resumed ? "（已续采）" : "") + rq +
        (res.errors && res.errors.length ? "；错误：" + res.errors.join(" | ") : "") +
        (res.warning ? "；" + res.warning : "") +
        (res.notes && res.notes.length ? "；" + res.notes.join("；") : "") +
        (res.healed && res.healed.length ? "；自愈：" + res.healed.join("；") : "") +
        (res.rolled_back ? "；已自动回滚自愈" : (res.rollback_suggested ? "；建议回滚自愈" : "")),
        (res.count || 0) > 0 ? "ok" : "warn");
      log(JSON.stringify({ count: res.count, errors: res.errors, warning: res.warning, notes: res.notes, healed: res.healed, duration_ms: res.duration_ms }, null, 1));
      refreshRecipes();
      refreshHistory();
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
      var diffRows = [];
      (r.added || []).forEach(function (x) {
        var row = Object.assign({ "_变化": "新增" }, x);
        diffRows.push(row);
      });
      (r.removed || []).forEach(function (x) {
        var row = Object.assign({ "_变化": "删除" }, x);
        diffRows.push(row);
      });
      (r.changed_items || []).forEach(function (x) {
        var row = Object.assign({ "_变化": "变更", "_旧值": JSON.stringify(x.old || {}) }, x.new || {});
        diffRows.push(row);
      });
      renderTable(diffRows.length ? diffRows : (r.items || []));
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
  function renderRecipes() {
    var all = state.recipes || [];
    var q = (state.recipeQuery || "").toLowerCase();
    var list = q ? all.filter(function (it) {
      return ((it.name || "") + " " + (it.url || "") + " " + (it.tags || []).join(" ")).toLowerCase()
        .indexOf(q) >= 0;
    }) : all;
    var box = $("#recipeList");
    box.innerHTML = list.length ? list.map(function (it) {
      return '<div class="item" data-id="' + esc(it.id) + '">' +
        '<div class="grow"><div class="name">' + esc(it.name || "(未命名)") + '</div>' +
        '<div class="meta">' + esc(it.id) + " · " + esc(it.url) + (it.auth ? " · 登录态:" + esc(it.auth) : "") +
        (it.tags && it.tags.length ? " · 标签:" + esc(it.tags.join(", ")) : "") + "</div></div>" +
        '<button class="btn small" data-act="load" type="button">载入</button>' +
        '<button class="btn small" data-act="run" type="button">采集</button>' +
        '<button class="btn small" data-act="history" type="button" title="查看历史版本与差异">历史</button>' +
        '<button class="btn small" data-act="rollback" type="button" title="回滚到上一次自愈前的版本">回滚</button>' +
        '<button class="btn small" data-act="del" type="button">删除</button></div>';
    }).join("") : '<div class="meta">' + (all.length ? "没有匹配的配方。" :
      "还没有配方。在「采集台」识别结构并保存。") + "</div>";
    var sel = $("#recipeSel");
    sel.innerHTML = '<option value="">— 从配方载入（可选） —</option>' + all.map(function (it) {
      return '<option value="' + esc(it.id) + '">' + esc(it.name || it.id) + "</option>";
    }).join("");
  }

  function refreshRecipes() {
    invoke("recipe_list", {}).then(function (r) {
      state.recipes = (r && r.recipes) || [];
      renderRecipes();
    }).catch(function (e) { toast("读取配方失败：" + (e && e.message ? e.message : e)); });
  }

  function loadRecipeHistory(id) {
    invoke("recipe_history", { id: id, limit: 10 }).then(function (r) {
      if (!r || !r.ok) { toast("读取历史失败：" + ((r && r.error) || "")); return; }
      var list = r.revisions || [];
      $("#recipeHistoryBox").classList.remove("hidden");
      $("#recipeDiffLog").classList.add("hidden");
      $("#recipeDiffLog").textContent = "";
      $("#recipeHistoryInfo").textContent = "配方 " + id + " · 共 " + list.length + " 个历史版本";
      $("#recipeHistoryList").innerHTML = list.length ? list.map(function (rev) {
        var ts = rev.created_at ? new Date(rev.created_at * 1000).toLocaleString() : "";
        return '<div class="item" data-rev="' + esc(rev.id) + '">' +
          '<div class="grow"><div class="name">版本 #' + rev.id + "</div>" +
          '<div class="meta">' + esc(rev.reason || "（无说明）") + (ts ? " · " + esc(ts) : "") + "</div></div>" +
          '<button class="btn small" data-act="rdiff" type="button">差异</button>' +
          '<button class="btn small" data-act="rrestore" type="button">恢复此版本</button></div>';
      }).join("") : '<div class="meta">还没有历史版本（自愈/回滚前会自动存档）。</div>';
      state.historyRecipeId = id;
    }).catch(function (e) { toast("读取历史失败：" + (e && e.message ? e.message : e)); });
  }

  function showRecipeDiff(revId) {
    var id = state.historyRecipeId;
    if (!id || !revId) return;
    invoke("recipe_diff", { id: id, revision_id: revId }).then(function (r) {
      if (!r || !r.ok) { toast("对比失败：" + ((r && r.error) || "")); return; }
      var el = $("#recipeDiffLog");
      el.classList.remove("hidden");
      el.textContent = (r.changes && r.changes.length)
        ? (r.changes.join("\n"))
        : "该版本与当前配方一致。";
    }).catch(function (e) { toast("对比失败：" + (e && e.message ? e.message : e)); });
  }

  function restoreRecipeRevision(revId) {
    var id = state.historyRecipeId;
    if (!id || !revId) return;
    invoke("recipe_rollback", { id: id, revision_id: revId }).then(function (r) {
      if (!r || !r.ok) { toast("恢复失败：" + ((r && r.error) || "")); return; }
      toast("已恢复到版本 #" + revId);
      refreshRecipes();
      loadRecipeHistory(id);
      if (state.recipe && state.recipe.id === id) loadRecipe(id);
    }).catch(function (e) { toast("恢复失败：" + (e && e.message ? e.message : e)); });
  }

  function loadRecipe(id) {
    invoke("recipe_get", { id: id }).then(function (r) {
      if (!r || !r.ok || !r.recipe) { toast("配方不存在"); return; }
      state.recipe = r.recipe;
      $("#url").value = r.recipe.url || "";
      $("#fieldsJson").value = JSON.stringify(r.recipe.fields || {}, null, 1);
      $("#recipeTags").value = (r.recipe.tags || []).join(", ");
      $("#draftBox").classList.remove("hidden");
      var selInfo = r.recipe.source === "json_api"
        ? "JSON 接口 path=" + ((r.recipe.json && r.recipe.json.path) || "（根）")
        : ("列表选择器：" + ((r.recipe.list && r.recipe.list.selector) || ""));
      $("#draftInfo").textContent = "已载入配方 " + (r.recipe.name || r.recipe.id) + " · " + selInfo;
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
        var expInfo = "";
        if (p.expires_at) {
          expInfo = " · 最早过期：" + new Date(p.expires_at * 1000).toLocaleString();
          if (p.expired_cookies) expInfo += "（有 " + p.expired_cookies + " 个已过期）";
        }
        return '<div class="item" data-name="' + esc(p.name) + '">' +
          '<div class="grow"><div class="name">' + esc(p.name) + '</div>' +
          '<div class="meta">' + p.cookie_count + " 个 cookie · " + p.header_count + " 个头 · " +
          (p.domains && p.domains.length ? "域名：" + esc(p.domains.join(", ")) : "未绑定域名") +
          esc(expInfo) +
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
      refreshAudit();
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
      refreshAudit();
    }).catch(function (e) { toast("验证失败：" + (e && e.message ? e.message : e)); });
  }

  function refreshAudit() {
    invoke("auth_audit", { limit: 20 }).then(function (r) {
      if (!r || !r.ok) return;
      var box = $("#authAuditList");
      if (!box) return;
      var list = r.audit || [];
      $("#authAuditInfo").textContent = (r.encrypted ? "DPAPI 加密存储" : "明文存储（本机无加密模块）") +
        " · 最近 " + list.length + " 条";
      box.innerHTML = list.length ? list.map(function (a) {
        var ts = a.at ? new Date(a.at * 1000).toLocaleString() : "";
        return '<div class="item"><div class="grow"><div class="name">' + esc(a.action) +
          " · " + esc(a.name || "（未知）") + "</div>" +
          '<div class="meta">' + (a.host ? "host=" + esc(a.host) + " · " : "") +
          esc(a.note || "") + (ts ? " · " + esc(ts) : "") + "</div></div></div>";
      }).join("") : '<div class="meta">还没有凭据审计记录。</div>';
    }).catch(function () {});
  }

  function refreshHistory() {
    invoke("run_history", { limit: 50 }).then(function (r) {
      if (!r || !r.ok) return;
      var list = r.runs || [];
      var box = $("#historyList");
      if (!box) return;
      $("#historyInfo").textContent = "共 " + list.length + " 条运行记录";
      box.innerHTML = list.length ? list.map(function (run) {
        var ts = run.created_at ? new Date(run.created_at * 1000).toLocaleString() : "";
        var status = run.ok ? "成功" : "失败";
        return '<div class="item" data-id="' + esc(run.id) + '">' +
          '<div class="grow"><div class="name">#' + run.id + " · " + esc(status) +
          " · " + (run.count || 0) + " 条 · " + esc(run.engine || "") + "</div>" +
          '<div class="meta">' + esc(run.recipe_id || "（临时）") + " · " + esc(run.url || "") +
          (run.duration_ms ? " · " + run.duration_ms + "ms" : "") +
          (run.healed ? " · 已自愈" : "") + (ts ? " · " + esc(ts) : "") +
          (run.error ? " · " + esc(run.error) : "") + "</div></div>" +
          (run.has_result ? '<button class="btn small" data-act="result" type="button">查看结果</button>' : "") +
          (run.recipe_id ? '<button class="btn small" data-act="recipe" type="button">载入配方</button>' : "") +
          '<button class="btn small" data-act="del" type="button">删除</button>' +
          "</div>";
      }).join("") : '<div class="meta">还没有运行记录。</div>';
    }).catch(function () {});
  }

  function loadRunResult(runId) {
    invoke("run_result", { run_id: runId }).then(function (r) {
      if (!r || !r.ok) { toast("读取结果失败：" + ((r && r.error) || "")); return; }
      renderTable(r.items || []);
      switchTab("collect");
      setStatus("已载入运行 #" + runId + " 的持久化结果：" + (r.count || 0) + " 条", "ok");
    }).catch(function (e) { toast("读取结果失败：" + (e && e.message ? e.message : e)); });
  }

  function switchTab(name) {
    document.querySelectorAll(".tab").forEach(function (b) {
      b.classList.toggle("on", b.getAttribute("data-tab") === name);
    });
    document.querySelectorAll(".panel").forEach(function (p) {
      p.classList.toggle("on", p.id === "tab-" + name);
    });
    if (name === "history") refreshHistory();
    if (name === "auth") refreshAudit();
  }

  function bind() {
    document.querySelectorAll(".tab").forEach(function (b) {
      b.addEventListener("click", function () { switchTab(b.getAttribute("data-tab")); });
    });
    $("#btnProbe").addEventListener("click", doProbe);
    $("#btnDiscover").addEventListener("click", doDiscover);
    $("#btnDiscoverJson").addEventListener("click", doDiscoverJson);
    $("#btnExtract").addEventListener("click", doExtract);
    $("#btnRun").addEventListener("click", doRun);
    $("#btnMonitor").addEventListener("click", doMonitor);
    $("#btnSaveRecipe").addEventListener("click", doSaveRecipe);
    $("#btnExport").addEventListener("click", exportCsv);
    $("#btnExportJson").addEventListener("click", exportJson);
    $("#resultFilter").addEventListener("input", function () {
      state.filter = this.value.trim();
      state.page = 0;
      renderView();
    });
    $("#btnPrevPage").addEventListener("click", function () {
      state.page = Math.max(0, state.page - 1);
      renderView();
    });
    $("#btnNextPage").addEventListener("click", function () {
      state.page = state.page + 1;
      renderView();
    });
    $("#resultTable").addEventListener("click", function (e) {
      var th = e.target.closest("th[data-col]");
      if (!th) return;
      var col = th.getAttribute("data-col");
      if (state.sortCol === col) state.sortDir = -state.sortDir;
      else { state.sortCol = col; state.sortDir = 1; }
      renderView();
    });
    $("#btnRefreshHistory").addEventListener("click", refreshHistory);
    $("#historyList").addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-act]");
      var item = e.target.closest(".item");
      if (!btn || !item) return;
      var id = item.getAttribute("data-id");
      var act = btn.getAttribute("data-act");
      if (act === "result") loadRunResult(id);
      else if (act === "recipe") loadRecipe(id);
      else if (act === "del") {
        invoke("run_delete", { run_id: id }).then(function (r) {
          if (!r || !r.ok) { toast("删除失败：" + ((r && r.error) || "")); return; }
          toast("已删除运行 #" + id);
          refreshHistory();
        }).catch(function (e) { toast("删除失败：" + (e && e.message ? e.message : e)); });
      }
    });
    $("#btnRefreshAudit").addEventListener("click", refreshAudit);
    $("#btnCancel").addEventListener("click", function () {
      if (!state.jobId) return;
      invoke("__job_cancel", { job_id: state.jobId }).then(function () {
        toast("已请求取消任务");
      }).catch(function (e) { toast("取消失败：" + (e && e.message ? e.message : e)); });
    });
    $("#btnRefreshRecipes").addEventListener("click", refreshRecipes);
    $("#recipeSearch").addEventListener("input", function () {
      state.recipeQuery = this.value.trim();
      renderRecipes();
    });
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
      else if (act === "history") loadRecipeHistory(id);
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
    $("#recipeHistoryList").addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-act]");
      var item = e.target.closest(".item");
      if (!btn || !item) return;
      var rev = item.getAttribute("data-rev");
      if (btn.getAttribute("data-act") === "rdiff") showRecipeDiff(rev);
      else if (btn.getAttribute("data-act") === "rrestore") restoreRecipeRevision(rev);
    });
    $("#btnCloseHistory").addEventListener("click", function () {
      $("#recipeHistoryBox").classList.add("hidden");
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
        invoke("auth_delete", { name: name }).then(function () {
          toast("已删除 " + name); refreshAuth(); refreshAudit();
        });
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    bind();
    if (window.whale && typeof window.whale.on === "function") {
      window.whale.on("monitor.changed", function (data) {
        if (!data) return;
        toast("监控有变化：" + (data.recipe_name || data.recipe_id || data.url || ""));
        refreshHistory();
      });
    }
    refreshRecipes();
    refreshAuth().catch(function () {});
    refreshHistory();
    refreshAudit();
    invoke("overview", {}).then(function (r) {
      if (r && r.ok) {
        var n = (r.profiles || []).length;
        $("#subtitle").textContent = "配方 " + ((r.tasks && r.tasks.recipes) || 0) + " 个 · 登录态 " + n +
          " 个 · 自愈 " + ((r.tasks && r.tasks.healing_events) || 0) + " 次";
      }
    }).catch(function () {});
  });
})();
