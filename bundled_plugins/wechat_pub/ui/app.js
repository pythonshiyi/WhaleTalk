/* 公众号排版与发布 v3.0 · 前端（只做排版/保存/草稿/发布，不写作） */
(function () {
  "use strict";

  var $ = function (sel) { return document.querySelector(sel); };
  var $$ = function (sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); };

  var STATUS = {
    local: "仅本地", wechat_draft: "已存草稿", publishing: "发布中",
    published: "已发布", failed: "发布失败", removed: "已移除",
    written: "仅本地", drafted: "已存草稿"
  };

  var state = {
    articles: [], art: null, settings: {}, hasSecret: false, busy: false,
    sideTab: "mine", filter: "", keyword: "", drafts: [], published: [],
    draftTotal: 0, pubTotal: 0,
    localBatch: false, localSel: {}, draftSel: {}, pubSel: {},
    themes: [], defaultTheme: "minimal", previewTimer: null, dirtyUi: false,
    coverTemplates: [], defaultCoverTemplate: "gradient", coverTemplate: "gradient",
    aiResult: null, aiBusy: false
  };

  var COVER_TPL_STYLE = {
    gradient: "linear-gradient(135deg,#10204a,#2f6fed)",
    split: "linear-gradient(90deg,#0f1b3d 62%,#2563eb 62%)",
    minimal: "linear-gradient(135deg,#ffffff,#e8eef7)",
    frame: "linear-gradient(135deg,#f8fafc,#ffffff)",
    dots: "radial-gradient(#60a5fa 1px, transparent 1.2px) 0 0/7px 7px, #0f172a",
    diagonal: "linear-gradient(115deg,#0b1528 55%,#f59e0b 55%)",
    waves: "linear-gradient(180deg,#ffffff 52%,#14b8a6 52%)",
    terminal: "linear-gradient(180deg,#111827,#0b1020)"
  };

  function toast(msg) {
    var el = $("#toast");
    if (!el) return;
    el.textContent = String(msg);
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.classList.add("hidden"); }, 3600);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function pad2(n) { return n < 10 ? "0" + n : "" + n; }

  function fmtTime(t) {
    if (!t) return "";
    if (typeof t === "number") {
      var d = new Date(t * 1000);
      if (isNaN(d.getTime())) return "";
      return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()) +
        " " + pad2(d.getHours()) + ":" + pad2(d.getMinutes());
    }
    return String(t).replace(/^\d{4}-?/, function (m) { return m.slice(0, 4) + "-"; });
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
    if (typeof r === "string") return "插件返回结果异常（可能内容过大被截断）：" + r.slice(0, 80);
    var s = r.error || r.message || "操作失败（插件未返回错误信息）";
    if (r.hint) s += " ｜ " + r.hint;
    if (r.preflight && r.preflight.errors && r.preflight.errors.length) {
      s += " ｜ " + r.preflight.errors.join("；");
    }
    return s;
  }

  function setBusy(on, msg) {
    state.busy = !!on;
    ["#btnSave", "#btnPreview", "#btnCopy", "#btnCover", "#btnCheck", "#btnDraft", "#btnPublish",
      "#btnDelete", "#btnExport", "#btnNew"].forEach(function (id) {
      var el = $(id); if (el) el.disabled = !!on;
    });
    var ins = $("#inspector");
    if (ins) ins.textContent = msg || "";
  }

  function openModal(id) { var el = $("#" + id); if (el) el.classList.remove("hidden"); }
  function closeModal(id) { var el = $("#" + id); if (el) el.classList.add("hidden"); }

  function confirmDialog(title, text, okText) {
    return new Promise(function (resolve) {
      $("#confirmTitle").textContent = title || "确认";
      $("#confirmText").textContent = text || "";
      $("#btnConfirmYes").textContent = okText || "确认";
      openModal("confirmModal");
      function done(v) {
        $("#btnConfirmYes").onclick = null;
        $("#btnConfirmNo").onclick = null;
        closeModal("confirmModal");
        resolve(v);
      }
      $("#btnConfirmYes").onclick = function () { done(true); };
      $("#btnConfirmNo").onclick = function () { done(false); };
    });
  }

  function setConnTag(text, cls) {
    var el = $("#connTag");
    if (!el) return;
    el.textContent = text;
    el.className = "tag " + (cls || "");
  }

  function updateConnTag() {
    if (state.settings && state.settings.appid && state.hasSecret) setConnTag("凭证已配置", "ok");
    else setConnTag("未配置凭证", "warn");
  }

  // ── 设置 ────────────────────────────────────────────────
  function renderThemeSelect() {
    var sel = $("#themeSelect");
    var ssel = $("#sTheme");
    var themes = state.themes.length ? state.themes : [{ id: "minimal", name: "极简黑白" }];
    if (sel) {
      var cur = sel.value || (state.art && state.art.theme) || state.defaultTheme || "minimal";
      sel.innerHTML = themes.map(function (t) {
        return '<option value="' + esc(t.id) + '">' + esc(t.name) + "</option>";
      }).join("");
      sel.value = cur;
      if (sel.value !== cur) sel.value = themes[0].id;
    }
    if (ssel) {
      var sc = ssel.value || state.defaultTheme || "minimal";
      ssel.innerHTML = themes.map(function (t) {
        return '<option value="' + esc(t.id) + '">' + esc(t.name) + "（" + esc(t.id) + "）</option>";
      }).join("");
      ssel.value = sc;
      if (ssel.value !== sc) ssel.value = themes[0].id;
    }
  }

  function loadThemes() {
    return invoke("list_themes").then(function (r) {
      if (!r || !r.ok) return;
      state.themes = r.themes || [];
      state.defaultTheme = r.default || "minimal";
      renderThemeSelect();
    }).catch(function () {});
  }

  // ── 封面模板 ────────────────────────────────────────────
  function coverTplName(id) {
    var t = (state.coverTemplates || []).filter(function (x) { return x.id === id; })[0];
    return t ? t.name : (id || "");
  }

  function renderCoverTemplateControls() {
    var tpls = state.coverTemplates || [];
    var ssel = $("#sCoverTemplate");
    if (ssel) {
      var cur = ssel.value || state.defaultCoverTemplate || "gradient";
      ssel.innerHTML = tpls.map(function (t) {
        return '<option value="' + esc(t.id) + '">' + esc(t.name) + "（" + esc(t.id) + "）</option>";
      }).join("");
      ssel.value = cur;
      if (ssel.value !== cur && tpls.length) ssel.value = tpls[0].id;
    }
    var grid = $("#coverTemplateGrid");
    if (grid) {
      if (!state.coverTemplate) state.coverTemplate = state.defaultCoverTemplate || "gradient";
      grid.innerHTML = tpls.map(function (t) {
        var active = t.id === state.coverTemplate ? " active" : "";
        var bg = COVER_TPL_STYLE[t.id] || "#cbd5e1";
        return '<button type="button" class="cover-tpl' + active + '" data-tpl="' + esc(t.id) + '" title="' + esc(t.desc || "") + '">' +
          '<span class="cover-tpl-sw" style="background:' + esc(bg) + '"></span>' +
          '<span class="cover-tpl-name">' + esc(t.name) + "</span></button>";
      }).join("");
    }
    var desc = $("#coverTemplateDesc");
    if (desc) {
      var cur2 = tpls.filter(function (x) { return x.id === state.coverTemplate; })[0];
      desc.textContent = cur2 ? (cur2.name + "：" + (cur2.desc || "")) : "";
    }
  }

  function loadCoverTemplates() {
    return invoke("list_cover_templates").then(function (r) {
      if (!r || !r.ok) return;
      state.coverTemplates = r.templates || [];
      state.defaultCoverTemplate = r.default || "gradient";
      renderCoverTemplateControls();
    }).catch(function () {});
  }

  function loadSettings() {
    return invoke("get_settings").then(function (r) {
      if (!r || !r.ok) return;
      state.settings = r.settings || {};
      state.hasSecret = !!r.has_appsecret;
      state.defaultTheme = state.settings.default_theme || "minimal";
      var st = state.settings;
      $("#sAppid").value = st.appid || "";
      $("#sSecret").value = "";
      $("#sSecret").placeholder = state.hasSecret ? "已保存（留空不修改）" : "未设置";
      $("#sAuthor").value = st.author || "";
      $("#sDigestMax").value = st.digest_max == null ? 120 : st.digest_max;
      $("#sVersionKeep").value = st.version_keep == null ? 10 : st.version_keep;
      $("#sAutoDigest").checked = st.auto_digest !== false;
      $("#sOpenComment").checked = st.open_comment !== false;
      $("#sOnlyFans").checked = !!st.only_fans_can_comment;
      $("#sAutoUpload").checked = st.auto_upload_images !== false;
      $("#sImgMax").value = st.upload_image_max_mb == null ? 1 : st.upload_image_max_mb;
      $("#sCoverMax").value = st.cover_text_max == null ? 14 : st.cover_text_max;
      state.defaultCoverTemplate = st.default_cover_template || state.defaultCoverTemplate || "gradient";
      renderCoverTemplateControls();
      if ($("#sCoverTemplate")) $("#sCoverTemplate").value = state.defaultCoverTemplate;
      $("#sAutoCover").checked = st.auto_cover !== false;
      $("#sExportDir").value = st.export_dir || "";
      renderThemeSelect();
      updateConnTag();
    }).catch(function (e) { toast("读取设置失败：" + e.message); });
  }

  function saveSettings() {
    var payload = {
      appid: $("#sAppid").value.trim(),
      author: $("#sAuthor").value.trim(),
      default_theme: $("#sTheme").value,
      digest_max: Number($("#sDigestMax").value || 120),
      version_keep: Number($("#sVersionKeep").value || 10),
      auto_digest: $("#sAutoDigest").checked,
      open_comment: $("#sOpenComment").checked,
      only_fans_can_comment: $("#sOnlyFans").checked,
      auto_upload_images: $("#sAutoUpload").checked,
      upload_image_max_mb: Number($("#sImgMax").value || 1),
      cover_text_max: Number($("#sCoverMax").value || 14),
      default_cover_template: $("#sCoverTemplate") ? $("#sCoverTemplate").value : state.defaultCoverTemplate,
      auto_cover: $("#sAutoCover").checked,
      export_dir: $("#sExportDir").value.trim()
    };
    var sec = $("#sSecret").value.trim();
    if (sec) payload.appsecret = sec;
    return invoke("save_settings", payload).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      toast("设置已保存");
      return loadSettings();
    }).catch(function (e) { toast("保存设置失败：" + e.message); });
  }

  function doConn() {
    var out = $("#connResult");
    if (out) out.textContent = "测试中…";
    return invoke("check_connection").then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      if (out) out.textContent = r.message || "连接成功";
      toast(r.message || "连接成功");
    }).catch(function (e) {
      if (out) out.textContent = e.message;
      toast("连接失败：" + e.message);
    });
  }

  // ── 本地文章列表 ─────────────────────────────────────────
  function filteredArticles() {
    var kw = state.keyword.toLowerCase();
    return state.articles.filter(function (a) {
      if (state.filter && a.status !== state.filter) return false;
      if (!kw) return true;
      return ((a.title || "") + " " + (a.digest || "")).toLowerCase().indexOf(kw) >= 0;
    });
  }

  function selCount(obj) {
    return Object.keys(obj || {}).filter(function (k) { return obj[k]; }).length;
  }

  function pruneSel(obj, keys) {
    Object.keys(obj || {}).forEach(function (k) {
      if (keys.indexOf(k) < 0) delete obj[k];
    });
  }

  function syncSelAll(cbSel, selObj, visibleKeys) {
    var cb = $(cbSel);
    if (!cb) return;
    var n = visibleKeys.filter(function (k) { return selObj[k]; }).length;
    cb.checked = visibleKeys.length > 0 && n === visibleKeys.length;
    cb.indeterminate = n > 0 && n < visibleKeys.length;
  }

  function updateLocalBatchUI() {
    var items = filteredArticles();
    var keys = items.map(function (a) { return a.id; });
    $("#localBatchBar").classList.toggle("hidden", !state.localBatch);
    $("#btnLocalBatch").classList.toggle("on", !!state.localBatch);
    $("#localSelCount").textContent = "已选 " + selCount(state.localSel) + " 篇";
    $("#btnLocalBatchDel").disabled = selCount(state.localSel) === 0;
    syncSelAll("#localSelAll", state.localSel, keys);
  }

  function renderList() {
    var items = filteredArticles();
    var keys = items.map(function (a) { return a.id; });
    pruneSel(state.localSel, keys);
    $("#countTag").textContent = items.length + " 篇";
    var box = $("#articleList");
    updateLocalBatchUI();
    if (!items.length) {
      box.innerHTML = '<div class="empty-tip">还没有本地文章。可以导入 .md，或直接在对话里让鲸语把写好的文章交过来。</div>';
      return;
    }
    box.innerHTML = items.map(function (a) {
      var active = state.art && state.art.id === a.id ? " active" : "";
      var flags = [];
      if (a.dirty) flags.push('<span class="flag warn">有修改未同步</span>');
      if (a.publish_id) flags.push('<span class="flag">publish_id</span>');
      else if (a.media_id) flags.push('<span class="flag ok">草稿</span>');
      var cb = state.localBatch
        ? '<input type="checkbox" class="sel-cb local-cb" data-id="' + esc(a.id) + '"' + (state.localSel[a.id] ? " checked" : "") + '> '
        : "";
      return '<div class="art-item' + active + '" data-id="' + esc(a.id) + '">' +
        '<div class="art-title">' + cb + esc(a.title || "未命名") + '</div>' +
        '<div class="art-sub"><span class="badge mini st-' + esc(a.status) + '">' + esc(a.status_label || STATUS[a.status] || a.status) + '</span>' +
        '<span class="hint">' + esc(a.theme || "") + ' · ' + (a.chars || 0) + ' 字</span>' + flags.join("") + '</div>' +
        '<div class="hint art-time">' + esc(fmtTime(a.updated_at)) + '</div></div>';
    }).join("");
    $$("#articleList .art-item").forEach(function (el) {
      el.onclick = function (ev) {
        if (ev.target && ev.target.classList && ev.target.classList.contains("sel-cb")) return;
        if (state.localBatch) {
          var c = el.querySelector(".local-cb");
          if (c) { c.checked = !c.checked; state.localSel[el.getAttribute("data-id")] = c.checked; updateLocalBatchUI(); }
          return;
        }
        openArticle(el.getAttribute("data-id"));
      };
    });
    $$("#articleList .local-cb").forEach(function (cb) {
      cb.onclick = function (ev) { ev.stopPropagation(); };
      cb.onchange = function () {
        state.localSel[cb.getAttribute("data-id")] = cb.checked;
        updateLocalBatchUI();
      };
    });
  }

  function doBatchDeleteLocal() {
    var ids = Object.keys(state.localSel).filter(function (k) { return state.localSel[k]; });
    if (!ids.length) { toast("请先勾选要删除的本地文章"); return; }
    confirmDialog("批量删除本地文章", "确认删除选中的 " + ids.length + " 篇本地文章？\n只删本地记录与封面缓存，不会删除公众号草稿或已发布内容。", "删除 " + ids.length + " 篇").then(function (ok) {
      if (!ok) return;
      setBusy(true, "正在删除本地文章…");
      invoke("batch_delete_articles", { ids: ids }).then(function (r) {
        if (!r) throw new Error("操作失败");
        var done = r.deleted_count || 0, fail = r.failed_count || 0;
        if (done) toast(fail ? ("已删除 " + done + " 篇，失败 " + fail + " 篇") : ("已删除 " + done + " 篇本地文章"));
        else toast("删除失败：" + ((r.failed && r.failed[0] && r.failed[0].error) || r.error || "未知错误"));
        state.localSel = {};
        state.localBatch = false;
        if (state.art && ids.indexOf(state.art.id) >= 0) {
          state.art = null;
          state.dirtyUi = false;
          fillEditor();
        }
        return loadArticles();
      }).catch(function (e) { toast("批量删除失败：" + e.message); })
        .then(function () { setBusy(false); });
    });
  }

  function toggleLocalBatch() {
    state.localBatch = !state.localBatch;
    if (!state.localBatch) state.localSel = {};
    renderList();
    if (state.localBatch) toast("批量模式：勾选文章后可一次删除，再点「批量」退出");
  }

  function loadArticles() {
    return invoke("list_articles", { keyword: state.keyword, status: state.filter }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      state.articles = r.articles || [];
      renderList();
    }).catch(function (e) { toast("读取文章失败：" + e.message); });
  }

  // ── 编辑器 ──────────────────────────────────────────────
  function setCover(url) {
    var img = $("#coverPreviewImg");
    if (img) img.src = url || "";
    var wrap = $("#coverPreviewWrap");
    if (wrap) wrap.classList.toggle("hidden", !url);
    var btn = $("#btnCoverView");
    if (btn) btn.classList.toggle("hidden", !url);
  }

  function renderEditorMeta() {
    var a = state.art;
    var badge = $("#statusBadge");
    var meta = $("#articleMeta");
    var sync = $("#syncTag");
    if (!a) {
      badge.textContent = "新文章";
      badge.className = "badge";
      meta.textContent = "未保存";
      if (sync) sync.textContent = "";
      return;
    }
    badge.textContent = STATUS[a.status] || a.status || "仅本地";
    badge.className = "badge st-" + (a.status || "local");
    meta.textContent = "id " + a.id + (a.updated_at ? " · 更新于 " + fmtTime(a.updated_at) : "");
    if (a.source_url) meta.textContent += " · 导入自：" + (a.source_account || "微信文章") + (a.source_published_at ? "（" + a.source_published_at + "）" : "");
    if (sync) {
      var t = "草稿：" + (a.media_id ? (a.media_id.slice(0, 10) + "…") : "未保存");
      if (a.publish_id) t += " · publish_id " + a.publish_id;
      if (a.dirty || state.dirtyUi) t += " · ⚠ 本地有修改，草稿箱是旧版";
      sync.textContent = t;
    }
  }

  function updateCharCount() {
    var c = $("#contentInput").value || "";
    var plain = c.replace(/[#>*`\-\[\]()!]/g, "").replace(/\s+/g, " ").trim();
    $("#charCount").textContent = "正文 " + plain.length + " 字 · Markdown " + c.length + " 字符";
  }

  function setWarnings(list, errors) {
    var box = $("#warningsBox");
    if (!box) return;
    var errs = errors || [];
    var warns = list || [];
    if (!errs.length && !warns.length) {
      box.className = "warnings hidden";
      box.innerHTML = "";
      return;
    }
    box.className = "warnings";
    box.innerHTML =
      errs.map(function (x) { return '<div class="warn-line err">⛔ ' + esc(x) + "</div>"; }).join("") +
      warns.map(function (x) { return '<div class="warn-line">• ' + esc(x) + "</div>"; }).join("");
  }

  function fillEditor() {
    var a = state.art;
    $("#emptyState").classList.add("hidden");
    $("#editorBody").classList.remove("hidden");
    if (!a) {
      $("#titleInput").value = "";
      $("#digestInput").value = "";
      $("#contentInput").value = "";
      $("#authorInput").value = (state.settings.author || "");
      $("#themeSelect").value = state.defaultTheme || "minimal";
      setCover("");
      setWarnings([], []);
      renderEditorMeta();
      updateCharCount();
      renderPreview();
      return;
    }
    $("#titleInput").value = a.title || "";
    $("#digestInput").value = a.digest || "";
    $("#contentInput").value = a.content_md != null ? a.content_md : (a.content || "");
    $("#authorInput").value = a.author || "";
    renderThemeSelect();
    $("#themeSelect").value = a.theme || state.defaultTheme || "minimal";
    setCover(a.cover_data_url || "");
    renderEditorMeta();
    updateCharCount();
    renderPreview();
  }

  function readEditor() {
    return {
      id: state.art ? state.art.id : "",
      title: $("#titleInput").value.trim(),
      digest: $("#digestInput").value.trim(),
      content: $("#contentInput").value,
      author: $("#authorInput").value.trim(),
      theme: $("#themeSelect").value
    };
  }

  // 有未保存修改时先确认，避免切文章/新建/导入时静默丢稿
  function confirmDiscard() {
    if (!state.dirtyUi) return Promise.resolve(true);
    return confirmDialog("未保存的修改", "当前文章有未保存的修改，继续操作将丢失这些修改。确定继续吗？", "放弃修改并继续");
  }

  function openArticle(id, skipDiscardConfirm) {
    var guard = skipDiscardConfirm ? Promise.resolve(true) : confirmDiscard();
    return guard.then(function (ok) {
      if (!ok) return;
      return invoke("get_article", { id: id }).then(function (r) {
        if (!r || !r.ok) throw new Error(fmtErr(r));
        state.art = r.article;
        state.dirtyUi = false;
        fillEditor();
        switchSideTab("mine");
      });
    }).catch(function (e) { toast("打开文章失败：" + e.message); });
  }

  function newArticle() {
    return confirmDiscard().then(function (ok) {
      if (!ok) return;
      state.art = null;
      state.dirtyUi = false;
      fillEditor();
      $("#titleInput").focus();
      switchSideTab("mine");
    });
  }

  // 手机预览：与草稿/发布使用同一份内联 HTML；外壳仅模拟公众号文章页（375px 视口 + 标题/作者 + #js_content 容器）
  function buildPreviewDoc(r, p) {
    var html = (r && (r.preview_html || r.html)) || "";
    var title = (r && r.title) || p.title || "";
    var author = (r && r.author) || p.author || "";
    if (!String(p.content || "").trim() && !r) {
      html = '<p style="margin:24px 0;color:#9ca3af;font-size:14px;line-height:1.8;">开始输入 Markdown 正文后这里会实时显示公众号手机预览。</p>';
    }
    return '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">' +
      '<meta name="viewport" content="width=375, initial-scale=1">' +
      '<style>' +
      'html,body{margin:0;padding:0;background:#fff;}' +
      'body{width:375px;overflow-x:hidden;-webkit-text-size-adjust:100%;text-size-adjust:100%;}' +
      '#page{padding:22px 16px 36px;box-sizing:border-box;background:#fff;}' +
      '#activity-name{margin:0 0 10px;font-size:22px;line-height:1.4;font-weight:600;color:#191919;word-break:break-word;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;}' +
      '#meta-row{margin:0 0 22px;font-size:14px;line-height:1.5;color:#8c8c8c;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;}' +
      '#meta-row .dot{margin:0 6px;}' +
      '#js_content{overflow:hidden;word-wrap:break-word;}' +
      '#js_content img{max-width:100%!important;height:auto!important;}' +
      '</style></head><body><div id="page">' +
      (title ? '<h1 id="activity-name">' + esc(title) + '</h1>' : '') +
      (author ? '<div id="meta-row"><span>' + esc(author) + '</span><span class="dot">·</span><span>公众号</span></div>' : '') +
      '<div id="js_content">' + html + '</div></div></body></html>';
  }

  function renderPreview() {
    var p = readEditor();
    var frame = $("#previewFrame");
    if (!frame) return Promise.resolve();
    var seq = (renderPreview._seq || 0) + 1;
    renderPreview._seq = seq;
    if (!p.content.trim()) {
      frame.srcdoc = buildPreviewDoc(null, p);
      return Promise.resolve();
    }
    var args = { title: p.title, content: p.content, theme: p.theme, author: p.author, for_preview: true };
    if (p.id) args.id = p.id;
    return invoke("get_html", args).then(function (r) {
      if (seq !== renderPreview._seq) return;
      if (!r || !r.ok) {
        frame.srcdoc = buildPreviewDoc({ html: '<p style="color:#b91c1c;font-size:14px;">' + esc(fmtErr(r)) + '</p>', title: p.title, author: p.author }, p);
        return;
      }
      frame.srcdoc = buildPreviewDoc(r, p);
      var cc = $("#charCount");
      if (cc) cc.textContent = "正文 " + (r.chars || 0) + " 字 · HTML " + (r.html_chars || 0) + " 字符";
      if (r.warnings && r.warnings.length) setWarnings(r.warnings, []);
    }).catch(function (e) {
      if (seq !== renderPreview._seq) return;
      frame.srcdoc = buildPreviewDoc({ html: '<p style="color:#b91c1c;font-size:14px;">预览失败：' + esc(e.message) + '</p>', title: p.title, author: p.author }, p);
    });
  }

  // ── Markdown 编辑工具栏 ─────────────────────────────────
  function replaceRange(el, start, end, text, selStart, selEnd) {
    var v = el.value || "";
    el.value = v.slice(0, start) + text + v.slice(end);
    var a = selStart == null ? start + text.length : selStart;
    var b = selEnd == null ? a : selEnd;
    el.selectionStart = a;
    el.selectionEnd = b;
    el.focus();
    schedulePreview();
  }

  function prefixLines(el, prefix, numbered) {
    var v = el.value || "";
    var start = el.selectionStart || 0, end = el.selectionEnd || 0;
    var lineStart = v.lastIndexOf("\n", start - 1) + 1;
    var lineEnd = v.indexOf("\n", end);
    if (lineEnd < 0) lineEnd = v.length;
    var block = v.slice(lineStart, lineEnd) || "";
    var lines = block.split("\n");
    var out = lines.map(function (ln, i) {
      var p = numbered ? (i + 1) + ". " : prefix;
      if (ln.indexOf(p) === 0) return ln;
      return p + ln;
    }).join("\n");
    if (!block) out = (numbered ? "1. " : prefix);
    replaceRange(el, lineStart, lineEnd, out, lineStart, lineStart + out.length);
  }

  function wrapSelection(el, before, after, placeholder) {
    var v = el.value || "";
    var start = el.selectionStart || 0, end = el.selectionEnd || 0;
    var sel = v.slice(start, end) || placeholder || "";
    var text = before + sel + after;
    replaceRange(el, start, end, text, start + before.length, start + before.length + sel.length);
  }

  function insertBlock(el, text, selectFrom, selectTo) {
    var v = el.value || "";
    var start = el.selectionStart || 0, end = el.selectionEnd || 0;
    var pre = v.slice(0, start);
    var needNl = pre && !/\n\n$/.test(pre) ? (pre.slice(-1) === "\n" ? "\n" : "\n\n") : "";
    var post = v.slice(end);
    var suffix = post && !post.startsWith("\n") ? "\n" : "";
    var ins = needNl + text + suffix;
    var base = start + needNl.length;
    replaceRange(el, start, end, ins,
      selectFrom == null ? base + text.length : base + selectFrom,
      selectTo == null ? (selectFrom == null ? base + text.length : base + selectTo) : base + selectTo);
  }

  function applyMarkdown(kind) {
    var el = $("#contentInput");
    if (!el) return;
    var v = el.value || "";
    var s = el.selectionStart || 0, e = el.selectionEnd || 0;
    var sel = v.slice(s, e);
    if (kind === "bold") return wrapSelection(el, "**", "**", "加粗文字");
    if (kind === "italic") return wrapSelection(el, "*", "*", "斜体文字");
    if (kind === "del") return wrapSelection(el, "~~", "~~", "删除线文字");
    if (kind === "inline-code") return wrapSelection(el, "`", "`", "code");
    if (kind === "h2") return prefixLines(el, "## ");
    if (kind === "h3") return prefixLines(el, "### ");
    if (kind === "quote") return prefixLines(el, "> ");
    if (kind === "ul") return prefixLines(el, "- ");
    if (kind === "ol") return prefixLines(el, "", true);
    if (kind === "callout") {
      var body = sel || "在这里写提示内容";
      return insertBlock(el, "> [!TIP]\n> " + body.split("\n").join("\n> "));
    }
    if (kind === "code-block") {
      var code = sel || "在这里写代码";
      return insertBlock(el, "```\n" + code + "\n```", 3, 3 + code.length);
    }
    if (kind === "link") {
      var label = sel || "链接文字";
      var ins = "[" + label + "](https://)";
      replaceRange(el, s, e, ins, s + label.length + 3, s + label.length + 11);
      return;
    }
    if (kind === "table") {
      return insertBlock(el, "| 列 1 | 列 2 | 列 3 |\n| --- | --- | --- |\n| 内容 | 内容 | 内容 |");
    }
    if (kind === "hr") return insertBlock(el, "---");
  }

  function setViewMode(mode) {
    var work = $("#workArea");
    if (!work) return;
    work.classList.remove("view-edit", "view-preview");
    if (mode === "edit") work.classList.add("view-edit");
    if (mode === "preview") {
      work.classList.add("view-preview");
      renderPreview();
    }
    ["#viewSplit", "#viewEdit", "#viewPreview"].forEach(function (id) {
      var el = $(id); if (el) el.classList.remove("active");
    });
    var active = mode === "edit" ? "#viewEdit" : (mode === "preview" ? "#viewPreview" : "#viewSplit");
    var b = $(active); if (b) b.classList.add("active");
  }

  function schedulePreview() {
    state.dirtyUi = true;
    renderEditorMeta();
    updateCharCount();
    clearTimeout(state.previewTimer);
    state.previewTimer = setTimeout(function () { renderPreview(); }, 350);
  }

  function saveArticle() {
    var p = readEditor();
    var args = {
      title: p.title, digest: p.digest, content_md: p.content,
      author: p.author, theme: p.theme
    };
    if (p.id) args.id = p.id;
    return invoke("save_article", args).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      state.art = r.article;
      state.dirtyUi = false;
      renderEditorMeta();
      return loadArticles().then(function () { return state.art; });
    });
  }

  function doSave() {
    if (state.busy) return;
    setBusy(true, "保存中…");
    saveArticle().then(function () { toast("已保存"); })
      .catch(function (e) { toast("保存失败：" + e.message); })
      .then(function () { setBusy(false); });
  }

  function copyFallback(html) {
    var div = document.createElement("div");
    div.contentEditable = "true";
    div.innerHTML = html;
    div.style.position = "fixed";
    div.style.left = "-9999px";
    div.style.top = "0";
    document.body.appendChild(div);
    var range = document.createRange();
    range.selectNodeContents(div);
    var sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    sel.removeAllRanges();
    document.body.removeChild(div);
    return ok ? Promise.resolve() : Promise.reject(new Error("复制失败"));
  }

  function copyRich(html) {
    if (navigator.clipboard && window.ClipboardItem) {
      try {
        var item = new ClipboardItem({ "text/html": new Blob([html], { type: "text/html" }) });
        return navigator.clipboard.write([item]).catch(function () { return copyFallback(html); });
      } catch (e) { /* fall through */ }
    }
    return copyFallback(html);
  }

  function getHtmlForEditor() {
    var p = readEditor();
    var args = { title: p.title, content: p.content, theme: p.theme };
    if (p.id) args.id = p.id;
    return invoke("get_html", args).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      return r;
    });
  }

  function isLocalSrc(src) {
    return !/^(https?:|data:|\/\/)/i.test(String(src || ""));
  }

  // 去掉仍未上传的本地图片（公众号编辑器里相对路径必然裂图），只保留文字排版
  function stripLocalImages(html) {
    return String(html || "").replace(/<img\b[^>]*>/gi, function (tag) {
      var m = tag.match(/\bsrc\s*=\s*"([^"]*)"/i);
      if (m && isLocalSrc(m[1])) return "";
      return tag;
    });
  }

  function copyHtmlWithNotice(html, notice) {
    return copyRich(html).then(function () {
      toast(notice || "已复制排版好的 HTML，可直接粘贴到公众号后台编辑器");
    });
  }

  function copyTextOnly(html, reason) {
    return copyHtmlWithNotice(stripLocalImages(html), "已复制文字排版（本地图片已跳过" + (reason ? "：" + reason : "") + "，请在公众号后台手动插入）");
  }

  function doCopy() {
    getHtmlForEditor().then(function (r) {
      var locals = r.local_images || [];
      if (!locals.length) return copyHtmlWithNotice(r.html);
      return confirmDialog("正文含未上传的本地图片",
        "正文有 " + locals.length + " 张本地图片尚未上传到公众号，直接复制粘贴到公众号编辑器会裂图。\n\n" +
        "「上传后复制」：先上传图片到公众号再复制（需要接口权限）；\n" +
        "「仅复制文字版」：跳过这些图片，图片需在公众号后台手动插入。",
        "上传后复制").then(function (uploadFirst) {
        if (!uploadFirst) return copyTextOnly(r.html);
        var p = readEditor();
        var args = { title: p.title, content: p.content, theme: p.theme };
        if (p.id) args.id = p.id;
        return invoke("prepare_copy", args).then(function (pr) {
          if (!pr || !pr.ok) throw new Error(fmtErr(pr));
          var left = (pr.local_images || []).length;
          return copyRich(pr.html).then(function () {
            toast(left ? ("已复制，但仍有 " + left + " 张本地图片未上传，粘贴后可能需要手动补图")
              : "已上传图片并复制排版 HTML，可直接粘贴到公众号后台编辑器");
          });
        }).catch(function (e) {
          return confirmDialog("图片上传失败", e.message + "\n\n是否改为复制不含本地图片的文字排版？", "复制文字版")
            .then(function (ok2) {
              if (!ok2) return;
              return copyTextOnly(r.html, "上传失败");
            });
        });
      });
    }).catch(function (e) { toast("复制失败：" + e.message); });
  }

  function doCheck() {
    setBusy(true, "体检中…");
    saveArticle().then(function (art) {
      return invoke("check_article", { id: art.id });
    }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      setWarnings(r.warnings || [], r.errors || []);
      var st = r.stats || {};
      $("#charCount").textContent = "正文 " + (st.chars || 0) + " 字 · HTML " + (st.html_chars || 0) +
        " 字符 · 图片 " + (st.image_count || 0) + " · 标题 " + (st.title_len || 0) + "/64 · 摘要 " + (st.digest_len || 0) + "/120";
      toast(r.passed ? "体检通过" : ("体检未通过：" + (r.errors || []).join("；")));
    }).catch(function (e) { toast("体检失败：" + e.message); })
      .then(function () { setBusy(false); });
  }

  function submitDraft(art, extra) {
    var base = { id: art.id, force_new: false };
    if (extra) Object.keys(extra).forEach(function (k) { base[k] = extra[k]; });
    return invoke("create_draft", base).then(function (r) {
      if (r && !r.ok && r.needs_force) {
        // 公众号后台草稿被手工修改：默认不覆盖，让用户选择覆盖 / 另存为新草稿 / 取消
        return confirmDialog("公众号草稿已被修改",
          (r.error || "公众号后台草稿与上次同步时不一致。") + "\n\n用当前内容覆盖公众号后台草稿吗？",
          "覆盖草稿").then(function (overwrite) {
          if (overwrite) return invoke("create_draft", { id: art.id, force: true });
          return confirmDialog("另存为新草稿",
            "不覆盖后台已修改的草稿，把当前内容另存为一份新的公众号草稿？", "另存为新草稿").then(function (asNew) {
            if (asNew) return invoke("create_draft", { id: art.id, force_new: true });
            return { ok: false, cancelled: true, error: "已取消，公众号草稿未改动" };
          });
        });
      }
      return r;
    });
  }

  function doDraft() {
    if (state.busy) return;
    setBusy(true, "正在排版并保存草稿…");
    saveArticle().then(function (art) {
      return submitDraft(art, { force_new: false });
    }).then(function (r) {
      if (r && r.cancelled) { toast(r.error || "已取消"); return; }
      if (!r || !r.ok) throw new Error(fmtErr(r));
      state.art = r.article;
      state.dirtyUi = false;
      var latest = state.art.content_md != null ? state.art.content_md : (state.art.content || "");
      if ($("#contentInput").value !== latest) $("#contentInput").value = latest;
      if ($("#digestInput").value !== (state.art.digest || "")) $("#digestInput").value = state.art.digest || "";
      renderEditorMeta();
      renderThemeSelect();
      $("#themeSelect").value = state.art.theme || $("#themeSelect").value;
      renderPreview();
      toast(r.updated ? "已更新公众号草稿" : "已存入公众号草稿箱");
      return loadArticles();
    }).catch(function (e) { toast("存草稿失败：" + e.message); })
      .then(function () { setBusy(false); });
  }

  function doPublish() {
    if (state.busy) return;
    setBusy(true, "发布前体检…");
    saveArticle().then(function (art) {
      return invoke("publish", { id: art.id, confirm: false }).then(function (r) {
        // confirm=false 正常会返回 needs_confirm；若已通过并报错则抛出
        return { art: art, r: r };
      });
    }).then(function (pair) {
      var r = pair.r;
      var pf = (r && r.preflight) || {};
      if (pf.errors && pf.errors.length) {
        setWarnings(pf.warnings || [], pf.errors || []);
        throw new Error("发布前体检未通过：" + pf.errors.join("；"));
      }
      var txt = "确认正式发布《" + (pair.art.title || "未命名") + "》到公众号？\n\n";
      if (pf.warnings && pf.warnings.length) txt += "提示：\n- " + pf.warnings.slice(0, 6).join("\n- ") + "\n\n";
      txt += "发布后无法在插件内撤回（需到公众号后台处理）。";
      setBusy(false);
      return confirmDialog("确认发布", txt, "确认发布").then(function (ok) {
        if (!ok) return null;
        setBusy(true, "正在提交发布…");
        return invoke("publish", { id: pair.art.id, confirm: true });
      });
    }).then(function (r) {
      if (!r) { setBusy(false); return; }
      if (!r.ok) throw new Error(fmtErr(r));
      state.art = r.article;
      var latest = state.art.content_md != null ? state.art.content_md : (state.art.content || "");
      if ($("#contentInput").value !== latest) $("#contentInput").value = latest;
      if ($("#digestInput").value !== (state.art.digest || "")) $("#digestInput").value = state.art.digest || "";
      renderEditorMeta();
      renderPreview();
      toast("已提交发布，publish_id=" + (r.publish_id || ""));
      return loadArticles();
    }).catch(function (e) { toast(e.message); })
      .then(function () { setBusy(false); });
  }

  function doDelete() {
    if (!state.art) return;
    confirmDialog("删除本地文章", "删除《" + (state.art.title || "未命名") + "》的本地记录？公众号草稿箱/已发布内容不受影响。", "删除")
      .then(function (ok) {
        if (!ok) return;
        return invoke("delete_article", { id: state.art.id }).then(function (r) {
          if (!r || !r.ok) throw new Error(fmtErr(r));
          state.art = null;
          state.dirtyUi = false;
          fillEditor();
          toast("已删除本地文章");
          return loadArticles();
        });
      }).catch(function (e) { toast("删除失败：" + e.message); });
  }

  function doExport() {
    if (!state.art) { toast("请先保存文章"); return; }
    setBusy(true, "导出中…");
    saveArticle().then(function (art) {
      return invoke("export_article", { id: art.id });
    }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      toast("已导出：" + r.md_path + " / .html / .json");
    }).catch(function (e) { toast("导出失败：" + e.message); })
      .then(function () { setBusy(false); });
  }

  function readFile(file, mode) {
    return new Promise(function (resolve, reject) {
      var fr = new FileReader();
      fr.onload = function () { resolve(fr.result); };
      fr.onerror = function () { reject(new Error("读取文件失败")); };
      if (mode === "dataurl") fr.readAsDataURL(file);
      else fr.readAsText(file, "utf-8");
    });
  }

  function doImport() {
    confirmDiscard().then(function (ok) {
      if (!ok) return;
      var inp = $("#importFile");
      if (inp) inp.click();
    });
  }

  function onImportPicked(ev) {
    var file = ev.target.files && ev.target.files[0];
    ev.target.value = "";
    if (!file) return;
    readFile(file, "text").then(function (text) {
      return invoke("import_article", { filename: file.name, content: text });
    }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      toast("已导入：" + (r.article.title || file.name));
      state.dirtyUi = false;
      return loadArticles().then(function () { return openArticle(r.article.id, true); });
    }).catch(function (e) { toast("导入失败：" + e.message); });
  }

  // ── 导入微信文章链接 ─────────────────────────────────────
  function setUrlStatus(msg, isErr) {
    var el = $("#importUrlStatus");
    if (!el) return;
    if (!msg) { el.classList.add("hidden"); el.textContent = ""; el.classList.remove("err"); return; }
    el.textContent = msg;
    el.classList.remove("hidden");
    el.classList.toggle("err", !!isErr);
  }

  function openImportUrl() {
    confirmDiscard().then(function (ok) {
      if (!ok) return;
      var inp = $("#importUrlInput");
      if (inp) inp.value = "";
      if ($("#importUrlImages")) $("#importUrlImages").checked = true;
      setUrlStatus("", false);
      openModal("importUrlModal");
      setTimeout(function () { if (inp) inp.focus(); }, 30);
    });
  }

  function doImportUrl() {
    var inp = $("#importUrlInput");
    var url = (inp && inp.value ? inp.value : "").trim();
    if (!url) { setUrlStatus("请先粘贴微信公众号文章链接", true); return; }
    if (!/^https?:\/\//i.test(url)) { url = "https://" + url; inp.value = url; }
    var btn = $("#btnImportUrlGo");
    if (btn && btn.disabled) return;
    if (btn) btn.disabled = true;
    setUrlStatus("正在抓取微信文章并下载正文图片，可能需要十几秒…", false);
    invoke("import_wechat_article", {
      url: url,
      download_images: $("#importUrlImages") ? $("#importUrlImages").checked : true
    }, 150000).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      var msg = "已导入：" + (r.title || "");
      if (r.notes && r.notes.length) msg += "（提示：" + r.notes[0] + "）";
      toast(msg);
      closeModal("importUrlModal");
      state.dirtyUi = false;
      return loadArticles().then(function () { return openArticle(r.article_id, true); });
    }).catch(function (e) {
      setUrlStatus("导入失败：" + e.message, true);
    }).then(function () { if (btn) btn.disabled = false; });
  }

  // ── 发给鲸语 AI（编辑器 ⇄ 鲸语 AI）────────────────────────
  function setAiStatus(msg, isErr) {
    var el = $("#aiStatus");
    if (!el) return;
    if (!msg) { el.classList.add("hidden"); el.textContent = ""; el.classList.remove("err"); return; }
    el.textContent = msg;
    el.classList.remove("hidden");
    el.classList.toggle("err", !!isErr);
  }

  var AI_PLACEHOLDER = {
    rewrite: "可选：例如保持原文信息与来源标注，改成更适合公众号阅读的结构；语言更凝练",
    polish: "可选：例如只修正错别字和标点，尽量保留原句",
    title: "可选：例如标题突出截止时间/奖金，风格克制不夸张",
    summary: "可选：例如面向大学生读者提炼要点",
    custom: "必填：例如「把这篇活动文章改写成 600 字左右的公众号推文，开头突出截止时间」或「给我 5 个备选标题并说明理由」"
  };

  function updateAiTaskHint() {
    var sel = $("#aiTaskSelect");
    var el = $("#aiInstruction");
    if (!sel || !el) return;
    el.placeholder = AI_PLACEHOLDER[sel.value] || AI_PLACEHOLDER.custom;
  }

  function parseAiJson(text) {
    var s = String(text || "").trim();
    if (!s) return null;
    s = s.replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/i, "").trim();
    function tryParse(x) {
      try {
        var o = JSON.parse(x);
        return (o && typeof o === "object" && !Array.isArray(o)) ? o : null;
      } catch (e) { return null; }
    }
    var o = tryParse(s);
    if (o) return o;
    for (var i = 0; i < s.length; i++) {
      if (s.charAt(i) !== "{") continue;
      var depth = 0, inStr = false, esc = false;
      for (var j = i; j < s.length; j++) {
        var c = s.charAt(j);
        if (inStr) {
          if (esc) esc = false;
          else if (c === "\\") esc = true;
          else if (c === '"') inStr = false;
          continue;
        }
        if (c === '"') { inStr = true; continue; }
        if (c === "{") depth++;
        else if (c === "}") {
          depth--;
          if (depth === 0) {
            o = tryParse(s.slice(i, j + 1));
            if (o && (o.content != null || o.content_md != null || o.markdown != null || o.title != null || o.digest != null || o.points != null)) return o;
            break;
          }
        }
      }
    }
    return null;
  }

  function normalizeAiResult(parsed) {
    var out = { title: "", digest: "", content: "" };
    if (!parsed || typeof parsed !== "object") return out;
    out.title = String(parsed.title != null ? parsed.title : "").trim();
    out.digest = String(parsed.digest != null ? parsed.digest : (parsed.summary != null && parsed.content == null ? parsed.summary : "")).trim();
    var c = parsed.content != null ? parsed.content : (parsed.content_md != null ? parsed.content_md : (parsed.markdown != null ? parsed.markdown : (parsed.points != null ? parsed.points : "")));
    if (Array.isArray(c)) c = c.map(function (x) { return "- " + String(x); }).join("\n");
    out.content = String(c == null ? "" : c).trim();
    return out;
  }

  function openAiModal() {
    var p = readEditor();
    if (!String(p.content || "").trim() && !String(p.title || "").trim()) {
      toast("请先打开或写一篇文章，再发给鲸语 AI");
      return;
    }
    state.aiResult = null;
    if ($("#aiResult")) $("#aiResult").classList.add("hidden");
    setAiStatus("", false);
    if ($("#aiInstruction")) $("#aiInstruction").value = "";
    if ($("#aiTaskSelect")) $("#aiTaskSelect").value = "rewrite";
    if ($("#aiAllowTools")) $("#aiAllowTools").checked = false;
    updateAiTaskHint();
    openModal("aiModal");
  }

  function renderAiResult() {
    var r = state.aiResult;
    var box = $("#aiResult");
    if (!r || !box) return;
    var hasParsed = r.hasParsed && (r.parsed.title || r.parsed.digest || r.parsed.content);
    box.classList.remove("hidden");
    $("#aiTitleWrap").classList.toggle("hidden", !(hasParsed && r.parsed.title));
    $("#aiDigestWrap").classList.toggle("hidden", !(hasParsed && r.parsed.digest));
    $("#aiContentWrap").classList.toggle("hidden", !(hasParsed && r.parsed.content));
    $("#aiRawWrap").classList.toggle("hidden", !!hasParsed);
    if (hasParsed) {
      $("#aiResultTitle").value = r.parsed.title || "";
      $("#aiResultDigest").value = r.parsed.digest || "";
      $("#aiResultContent").value = r.parsed.content || "";
    } else {
      $("#aiResultRaw").value = r.raw || "";
    }
    var applyBtn = $("#btnAiApply");
    var appendBtn = $("#btnAiAppend");
    if (!hasParsed) {
      applyBtn.classList.add("hidden");
      appendBtn.classList.remove("hidden");
      appendBtn.textContent = "插入到正文末尾";
    } else {
      applyBtn.classList.remove("hidden");
      var mode = r.applyMode || "replace";
      applyBtn.textContent = mode === "summary" ? "应用摘要并追加要点" : (mode === "meta" ? "应用标题与摘要" : "替换到编辑器");
      appendBtn.textContent = "只追加正文到末尾";
      appendBtn.classList.toggle("hidden", !r.parsed.content);
    }
    var hint = $("#aiResultHint");
    if (hint) hint.textContent = hasParsed
      ? "可先在上方修改 AI 结果，再点应用；原内容会自动保留历史版本。"
      : "AI 返回的不是 JSON 结构化结果，可作为文本插入正文或复制使用。";
  }

  function runAiTask() {
    if (state.aiBusy) return;
    var p = readEditor();
    if (!String(p.content || "").trim() && !String(p.title || "").trim()) { toast("当前文章为空"); return; }
    var task = ($("#aiTaskSelect") && $("#aiTaskSelect").value) || "rewrite";
    var instruction = ($("#aiInstruction") && $("#aiInstruction").value || "").trim();
    if (task === "custom" && !instruction) { setAiStatus("自定义任务需要填写任务要求", true); return; }
    if (!(window.whale && window.whale.chat && window.whale.chat.ask)) {
      setAiStatus("鲸语桥未就绪（请从插件中心打开本界面）", true);
      return;
    }
    state.aiBusy = true;
    var btn = $("#btnAiRun");
    if (btn) btn.disabled = true;
    if ($("#aiResult")) $("#aiResult").classList.add("hidden");
    setAiStatus("正在准备任务…", false);
    var t0 = Date.now();
    invoke("ai_task_prompt", {
      id: p.id, title: p.title, digest: p.digest, content: p.content,
      task: task, instruction: instruction,
      allow_tools: $("#aiAllowTools") ? $("#aiAllowTools").checked : false
    }, 60000).then(function (pkg) {
      if (!pkg || !pkg.ok) throw new Error(fmtErr(pkg));
      setAiStatus("鲸语 AI 正在处理（" + (pkg.task_label || task) + "），请稍候…", false);
      return window.whale.chat.ask(pkg.prompt, pkg.options || { system: pkg.system, mode: pkg.mode }).then(function (answer) {
        return { pkg: pkg, answer: String(answer == null ? "" : answer) };
      });
    }).then(function (x) {
      var pkg = x.pkg, answer = x.answer;
      var parsed = (pkg.expect_json || pkg.task === "custom") ? parseAiJson(answer) : null;
      state.aiResult = {
        task: pkg.task, taskLabel: pkg.task_label, applyMode: pkg.apply_mode,
        expectJson: !!pkg.expect_json, raw: answer, parsed: normalizeAiResult(parsed), hasParsed: !!parsed
      };
      renderAiResult();
      setAiStatus("完成，用时 " + Math.round((Date.now() - t0) / 1000) + " 秒", false);
    }).catch(function (e) {
      setAiStatus("鲸语 AI 处理失败：" + (e && e.message ? e.message : String(e)), true);
    }).then(function () {
      state.aiBusy = false;
      if (btn) btn.disabled = false;
    });
  }

  function readAiEditedResult() {
    var r = state.aiResult;
    if (!r) return null;
    var hasParsed = r.hasParsed && (r.parsed.title || r.parsed.digest || r.parsed.content);
    if (hasParsed) {
      return {
        title: ($("#aiResultTitle").value || "").trim(),
        digest: ($("#aiResultDigest").value || "").trim(),
        content: ($("#aiResultContent").value || "").trim(),
        raw: r.raw
      };
    }
    return { title: "", digest: "", content: "", raw: ($("#aiResultRaw").value || r.raw || "").trim() };
  }

  function applyAiResult(appendOnly) {
    var r = state.aiResult;
    if (!r) return;
    var res = readAiEditedResult();
    var mode = r.applyMode || "replace";
    var hasParsed = res.title || res.digest || res.content;
    if (!appendOnly) {
      if (res.title) $("#titleInput").value = res.title;
      if (res.digest) $("#digestInput").value = res.digest;
      if (r.task === "summary") {
        if (res.content) {
          var v = $("#contentInput").value || "";
          var block = (v.trim() ? "\n\n---\n\n## 要点提炼\n\n" : "") + res.content;
          $("#contentInput").value = (v.replace(/\s+$/, "") + block + "\n").replace(/^\n+/, "");
        }
      } else if (mode === "replace" || (mode === "auto" && res.content)) {
        if (res.content) $("#contentInput").value = res.content + (res.content.endsWith("\n") ? "" : "\n");
      }
      if (!hasParsed) { toast("没有可应用的结构化结果"); return; }
    } else {
      var add = res.content || res.raw || "";
      if (!add) { toast("没有可追加的内容"); return; }
      var v0 = $("#contentInput").value || "";
      $("#contentInput").value = (v0.trim() ? v0.replace(/\s+$/, "") + "\n\n" + add : add) + "\n";
    }
    state.dirtyUi = true;
    updateCharCount();
    renderPreview();
    setBusy(true, "正在保存 AI 结果…");
    saveArticle().then(function () {
      toast(appendOnly ? "已追加到正文末尾并保存" : "已应用 AI 结果并保存（旧版本已自动留档）");
      setWarnings([], []);
      closeModal("aiModal");
    }).catch(function (e) { toast("保存失败：" + e.message); })
      .then(function () { setBusy(false); });
  }

  function copyPlainText(text) {
    var t = String(text || "");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(t).catch(function () { return fallbackPlainCopy(t); });
    }
    return Promise.resolve(fallbackPlainCopy(t));
  }

  function fallbackPlainCopy(text) {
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

  function copyAiResult() {
    var r = state.aiResult;
    if (!r) return;
    var res = readAiEditedResult();
    var text = res.raw || "";
    if (res.title || res.digest || res.content) {
      var parts = [];
      if (res.title) parts.push("标题：" + res.title);
      if (res.digest) parts.push("摘要：" + res.digest);
      if (res.content) parts.push(res.content);
      text = parts.join("\n\n");
    }
    copyPlainText(text).then(function () { toast("AI 结果已复制"); })
      .catch(function (e) { toast("复制失败：" + e.message); });
  }

  function insertAtCursor(el, text) {
    if (!el) return;
    var start = el.selectionStart || 0, end = el.selectionEnd || 0;
    var v = el.value || "";
    el.value = v.slice(0, start) + text + v.slice(end);
    el.selectionStart = el.selectionEnd = start + text.length;
    el.focus();
  }

  function insertImageMarkdown(rel, alt) {
    var el = $("#contentInput");
    if (!el) return;
    var md = "![" + String(alt || "图片").replace(/[\[\]]/g, "") + "](" + rel + ")";
    var v = el.value || "";
    var start = el.selectionStart || 0;
    var pre = v.slice(0, start);
    var prefix = pre && !/\n\n$/.test(pre) ? (pre.slice(-1) === "\n" ? "\n" : "\n\n") : "";
    var suffix = v.slice(start) && !v.slice(start).startsWith("\n") ? "\n" : "";
    insertAtCursor(el, prefix + md + suffix);
    schedulePreview();
  }

  function savePickedImage(file, onDone) {
    return readFile(file, "dataurl").then(function (data) {
      return invoke("save_asset", { name: file.name || ("pasted_" + Date.now() + ".png"), data: data });
    }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      onDone(r.path, file);
    });
  }

  function doInsertImg() {
    var inp = $("#imageFile");
    if (inp) inp.click();
  }

  function onImagePicked(ev) {
    var file = ev.target.files && ev.target.files[0];
    ev.target.value = "";
    if (!file) return;
    savePickedImage(file, function (rel, f) {
      insertImageMarkdown(rel, (f.name || "").replace(/\.[^.]+$/, "") || "图片");
      toast("图片已保存到工作区并插入正文（预览已内嵌，存草稿/发布时自动上传）");
    }).catch(function (e) { toast("插入图片失败：" + e.message); });
  }

  function onPasteImage(ev) {
    var items = (ev.clipboardData && ev.clipboardData.items) || [];
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      if (!it || !it.type || it.type.indexOf("image/") !== 0) continue;
      var file = it.getAsFile && it.getAsFile();
      if (!file) continue;
      ev.preventDefault();
      savePickedImage(file, function (rel) {
        insertImageMarkdown(rel, "粘贴图片");
        toast("已保存并插入粘贴的图片");
      }).catch(function (e) { toast("插入粘贴图片失败：" + e.message); });
      break;
    }
  }

  function onCoverPicked(ev) {
    var file = ev.target.files && ev.target.files[0];
    ev.target.value = "";
    if (!file) return;
    savePickedImage(file, function (rel) {
      var inp = $("#coverPathInput");
      if (inp) inp.value = rel;
      toast("已选择封面图片，点击「生成/应用封面」生效");
    }).catch(function (e) { toast("选择封面失败：" + e.message); });
  }

  // ── 封面 ────────────────────────────────────────────────
  function openCoverModal() {
    if (!state.art) { toast("请先保存文章"); return; }
    $("#coverTextInput").value = state.art.cover_text || "";
    $("#coverPathInput").value = "";
    state.coverTemplate = state.art.cover_template || state.defaultCoverTemplate || "gradient";
    renderCoverTemplateControls();
    setCover(state.art.cover_data_url || "");
    openModal("coverModal");
  }

  function doCoverMake() {
    if (!state.art) return;
    var text = $("#coverTextInput").value.trim();
    var path = $("#coverPathInput").value.trim();
    setBusy(true, "处理封面中…");
    invoke("make_cover", {
      id: state.art.id, cover_text: text, cover_path: path, template: state.coverTemplate
    }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      state.art = r.article;
      state.coverTemplate = state.art.cover_template || state.coverTemplate;
      setCover(r.cover_data_url || "");
      renderEditorMeta();
      closeModal("coverModal");
      toast(r.cover_source === "image" ? "已应用本地封面图片（下次存草稿/发布时自动上传）"
        : "封面已更新（模板：" + coverTplName(state.art.cover_template) + "，下次存草稿/发布时自动上传）");
      return loadArticles();
    }).catch(function (e) { toast("封面失败：" + e.message); })
      .then(function () { setBusy(false); });
  }

  // ── 草稿箱 / 已发布 ──────────────────────────────────────
  function toggleMore(btnSel, shown, total) {
    var b = $(btnSel);
    if (b) b.classList.toggle("hidden", !total || shown >= total);
  }

  function draftKeys() {
    return (state.drafts || []).map(function (it) { return String(it.media_id || ""); }).filter(Boolean);
  }

  function updateDraftBatchUI() {
    var keys = draftKeys();
    $("#draftSelCount").textContent = "已选 " + selCount(state.draftSel) + " 篇";
    $("#btnDraftBatchDel").disabled = selCount(state.draftSel) === 0;
    syncSelAll("#draftSelAll", state.draftSel, keys);
  }

  function renderDrafts(total) {
    $("#draftCount").textContent = (total || 0) + " 篇";
    var items = state.drafts;
    pruneSel(state.draftSel, draftKeys());
    toggleMore("#btnDraftMore", items.length, state.draftTotal);
    updateDraftBatchUI();
    var box = $("#draftList");
    if (!items.length) {
      box.innerHTML = '<div class="empty-tip">草稿箱为空（或未配置公众号接口权限）。</div>';
      return;
    }
    box.innerHTML = items.map(function (it, i) {
      var mid = String(it.media_id || "");
      return '<div class="art-item" data-i="' + i + '">' +
        '<div class="art-title"><input type="checkbox" class="sel-cb draft-cb" data-mid="' + esc(mid) + '"' + (state.draftSel[mid] ? " checked" : "") + '> ' + esc(it.title || "（无标题）") + '</div>' +
        '<div class="art-sub"><span class="hint">' + esc(it.digest || "") + '</span></div>' +
        '<div class="hint art-time">' + esc(fmtTime(it.update_time)) + (it.local_id ? " · 已关联本地文章" : "") +
        ' <button class="btn tiny danger" data-del="' + i + '" type="button">删除</button></div></div>';
    }).join("");
    $$("#draftList .art-item").forEach(function (el) {
      el.onclick = function (ev) {
        if (ev.target && (ev.target.getAttribute("data-del") !== null || (ev.target.classList && ev.target.classList.contains("sel-cb")))) return;
        var it = state.drafts[Number(el.getAttribute("data-i"))];
        if (it && it.local_id) openArticle(it.local_id);
        else toast("该草稿没有关联本地文章（可能是旧版或外部创建的）");
      };
    });
    $$("#draftList .draft-cb").forEach(function (cb) {
      cb.onclick = function (ev) { ev.stopPropagation(); };
      cb.onchange = function () {
        var mid = cb.getAttribute("data-mid");
        if (cb.checked) state.draftSel[mid] = true; else delete state.draftSel[mid];
        updateDraftBatchUI();
      };
    });
    $$("#draftList [data-del]").forEach(function (btn) {
      btn.onclick = function (ev) {
        ev.stopPropagation();
        var it = state.drafts[Number(btn.getAttribute("data-del"))];
        if (!it) return;
        confirmDialog("删除公众号草稿", "确认删除草稿《" + (it.title || "") + "》？本地文章会保留。", "删除").then(function (ok) {
          if (!ok) return;
          invoke("draft_delete", { media_id: it.media_id }).then(function (r) {
            if (!r || !r.ok) throw new Error(fmtErr(r));
            delete state.draftSel[String(it.media_id || "")];
            toast("草稿已删除");
            return Promise.all([loadDrafts(false), loadArticles()]);
          }).catch(function (e) { toast("删除失败：" + e.message); });
        });
      };
    });
  }

  function doBatchDeleteDrafts() {
    var ids = Object.keys(state.draftSel).filter(function (k) { return state.draftSel[k]; });
    if (!ids.length) { toast("请先勾选要删除的草稿"); return; }
    confirmDialog("批量删除公众号草稿", "确认删除选中的 " + ids.length + " 篇公众号草稿？\n本地关联文章会保留，并自动解除草稿关联。", "批量删除 " + ids.length + " 篇").then(function (ok) {
      if (!ok) return;
      setBusy(true, "正在批量删除草稿…");
      var currentMid = state.art ? String(state.art.media_id || "") : "";
      invoke("batch_delete_drafts", { media_ids: ids }).then(function (r) {
        if (!r) throw new Error("操作失败");
        var done = r.deleted_count || 0, fail = r.failed_count || 0;
        if (done) toast(fail ? ("已删除 " + done + " 篇草稿，失败 " + fail + " 篇" + (r.failed && r.failed[0] ? "：" + r.failed[0].error : "")) : ("已删除 " + done + " 篇草稿"));
        else toast("批量删除失败：" + (r.error || "未知错误"));
        state.draftSel = {};
        var jobs = [loadDrafts(false), loadArticles()];
        if (state.art && currentMid && ids.indexOf(currentMid) >= 0) {
          jobs.push(invoke("get_article", { id: state.art.id }).then(function (ar) {
            if (ar && ar.ok) { state.art = ar.article; renderEditorMeta(); }
          }));
        }
        return Promise.all(jobs);
      }).catch(function (e) { toast("批量删除草稿失败：" + e.message); })
        .then(function () { setBusy(false); });
    });
  }

  function loadDrafts(append) {
    append = append === true;
    var offset = append ? state.drafts.length : 0;
    $("#draftCount").textContent = "加载中…";
    return invoke("draft_list", { count: 30, offset: offset }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      var items = r.items || [];
      state.drafts = append ? state.drafts.concat(items) : items;
      state.draftTotal = r.total_count || state.drafts.length;
      renderDrafts(state.draftTotal);
    }).catch(function (e) {
      $("#draftCount").textContent = "";
      $("#draftList").innerHTML = '<div class="empty-tip">读取草稿箱失败：' + esc(e.message) + "</div>";
      toggleMore("#btnDraftMore", 0, 0);
    });
  }

  function pubKey(it) {
    return String(it.article_id || "") + "|" + String(it.idx || 1);
  }

  function pubKeys() {
    return (state.published || []).map(pubKey);
  }

  function updatePubBatchUI() {
    $("#pubSelCount").textContent = "已选 " + selCount(state.pubSel) + " 篇";
    $("#btnPubBatchDel").disabled = selCount(state.pubSel) === 0;
    syncSelAll("#pubSelAll", state.pubSel, pubKeys());
  }

  function renderPublished(total) {
    $("#pubCount").textContent = (total || 0) + " 篇";
    var items = state.published;
    pruneSel(state.pubSel, pubKeys());
    toggleMore("#btnPubMore", items.length, state.pubTotal);
    updatePubBatchUI();
    var box = $("#publishedList");
    if (!items.length) {
      box.innerHTML = '<div class="empty-tip">还没有已发布文章（或未配置公众号接口权限）。</div>';
      return;
    }
    box.innerHTML = items.map(function (it, i) {
      var key = pubKey(it);
      return '<div class="art-item" data-i="' + i + '">' +
        '<div class="art-title"><input type="checkbox" class="sel-cb pub-cb" data-key="' + esc(key) + '"' + (state.pubSel[key] ? " checked" : "") + '> ' + esc(it.title || "（无标题）") + '</div>' +
        '<div class="hint art-time">' + esc(fmtTime(it.update_time)) + ' · ' + esc(String(it.publish_status)) +
        (it.local_id ? " · 已关联本地" : "") +
        ' <button class="btn tiny danger" data-del="' + i + '" type="button">删除</button></div></div>';
    }).join("");
    $$("#publishedList .art-item").forEach(function (el) {
      el.onclick = function (ev) {
        if (ev.target && (ev.target.getAttribute("data-del") !== null || (ev.target.classList && ev.target.classList.contains("sel-cb")))) return;
        var it = state.published[Number(el.getAttribute("data-i"))];
        if (it && it.local_id) openArticle(it.local_id);
      };
    });
    $$("#publishedList .pub-cb").forEach(function (cb) {
      cb.onclick = function (ev) { ev.stopPropagation(); };
      cb.onchange = function () {
        var key = cb.getAttribute("data-key");
        if (cb.checked) state.pubSel[key] = true; else delete state.pubSel[key];
        updatePubBatchUI();
      };
    });
    $$("#publishedList [data-del]").forEach(function (btn) {
      btn.onclick = function (ev) {
        ev.stopPropagation();
        var it = state.published[Number(btn.getAttribute("data-del"))];
        if (!it) return;
        confirmDialog("删除已发布文章", "确认删除已发布文章《" + (it.title || "") + "》？\narticle_id=" + it.article_id, "删除").then(function (ok) {
          if (!ok) return;
          invoke("publish_delete", { article_id: it.article_id, index: it.idx || 1 }).then(function (r) {
            if (!r || !r.ok) throw new Error(fmtErr(r));
            delete state.pubSel[pubKey(it)];
            toast("已删除已发布文章");
            return loadPublished(false);
          }).catch(function (e) { toast("删除失败：" + e.message); });
        });
      };
    });
  }

  function doBatchDeletePublished() {
    var keys = Object.keys(state.pubSel).filter(function (k) { return state.pubSel[k]; });
    if (!keys.length) { toast("请先勾选要删除的已发布文章"); return; }
    var items = (state.published || []).filter(function (it) { return state.pubSel[pubKey(it)]; })
      .map(function (it) { return { article_id: it.article_id, index: it.idx || 1 }; });
    if (!items.length) { toast("请先勾选要删除的已发布文章"); return; }
    confirmDialog("批量删除已发布文章", "确认删除选中的 " + items.length + " 篇已发布文章？\n删除后线上文章将不可访问（需到公众号后台确认）。", "批量删除 " + items.length + " 篇").then(function (ok) {
      if (!ok) return;
      setBusy(true, "正在批量删除已发布文章…");
      invoke("batch_delete_published", { items: items }).then(function (r) {
        if (!r) throw new Error("操作失败");
        var done = r.deleted_count || 0, fail = r.failed_count || 0;
        if (done) toast(fail ? ("已删除 " + done + " 篇，失败 " + fail + " 篇：" + (r.failed && r.failed[0] ? r.failed[0].error : "")) : ("已删除 " + done + " 篇已发布文章"));
        else toast("批量删除失败：" + (r.error || "未知错误"));
        state.pubSel = {};
        return loadPublished(false);
      }).catch(function (e) { toast("批量删除已发布文章失败：" + e.message); })
        .then(function () { setBusy(false); });
    });
  }

  function loadPublished(append) {
    append = append === true;
    var offset = append ? state.published.length : 0;
    $("#pubCount").textContent = "加载中…";
    return invoke("publish_list", { count: 30, offset: offset }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      var items = r.items || [];
      state.published = append ? state.published.concat(items) : items;
      state.pubTotal = r.total_count || state.published.length;
      renderPublished(state.pubTotal);
    }).catch(function (e) {
      $("#pubCount").textContent = "";
      $("#publishedList").innerHTML = '<div class="empty-tip">读取已发布失败：' + esc(e.message) + "</div>";
      toggleMore("#btnPubMore", 0, 0);
    });
  }

  function switchSideTab(tab) {
    state.sideTab = tab;
    $$(".side-tab").forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-tab") === tab);
    });
    $("#paneMine").classList.toggle("hidden", tab !== "mine");
    $("#paneDrafts").classList.toggle("hidden", tab !== "drafts");
    $("#panePublished").classList.toggle("hidden", tab !== "published");
    if (tab === "drafts") loadDrafts();
    if (tab === "published") loadPublished();
  }

  function doLogs() {
    openModal("logsModal");
    $("#logsBody").innerHTML = '<div class="hint">加载中…</div>';
    invoke("logs", { limit: 120 }).then(function (r) {
      if (!r || !r.ok) throw new Error(fmtErr(r));
      var logs = r.logs || [];
      $("#logsBody").innerHTML = logs.length ? logs.map(function (x) {
        return '<div class="log-line lv-' + esc(x.level || "info") + '"><span class="hint">' +
          esc(x.time || "") + '</span> ' + esc(x.msg || "") + "</div>";
      }).join("") : '<div class="empty-tip">暂无日志</div>';
    }).catch(function (e) { $("#logsBody").innerHTML = '<div class="empty-tip">' + esc(e.message) + "</div>"; });
  }

  function bind() {
    $("#btnNew").onclick = newArticle;
    $("#btnLocalBatch").onclick = toggleLocalBatch;
    $("#btnLocalBatchDel").onclick = doBatchDeleteLocal;
    $("#localSelAll").onchange = function () {
      var on = this.checked;
      filteredArticles().forEach(function (a) { if (on) state.localSel[a.id] = true; else delete state.localSel[a.id]; });
      $$("#articleList .local-cb").forEach(function (cb) { cb.checked = on; });
      updateLocalBatchUI();
    };
    $("#btnDraftBatchDel").onclick = doBatchDeleteDrafts;
    $("#draftSelAll").onchange = function () {
      var on = this.checked;
      draftKeys().forEach(function (mid) { if (on) state.draftSel[mid] = true; else delete state.draftSel[mid]; });
      $$("#draftList .draft-cb").forEach(function (cb) { cb.checked = on; });
      updateDraftBatchUI();
    };
    $("#btnPubBatchDel").onclick = doBatchDeletePublished;
    $("#pubSelAll").onchange = function () {
      var on = this.checked;
      pubKeys().forEach(function (k) { if (on) state.pubSel[k] = true; else delete state.pubSel[k]; });
      $$("#publishedList .pub-cb").forEach(function (cb) { cb.checked = on; });
      updatePubBatchUI();
    };
    $("#btnSave").onclick = doSave;
    $("#btnPreview").onclick = function () { renderPreview(); };
    $("#btnCopy").onclick = doCopy;
    $("#btnCover").onclick = openCoverModal;
    $("#btnCoverView").onclick = openCoverModal;
    $("#btnCheck").onclick = doCheck;
    $("#btnDraft").onclick = doDraft;
    $("#btnPublish").onclick = doPublish;
    $("#btnDelete").onclick = doDelete;
    $("#btnExport").onclick = doExport;
    $("#btnImport").onclick = doImport;
    if ($("#btnImportUrl")) $("#btnImportUrl").onclick = openImportUrl;
    if ($("#btnImportUrlGo")) $("#btnImportUrlGo").onclick = doImportUrl;
    if ($("#btnAi")) $("#btnAi").onclick = openAiModal;
    if ($("#btnAiRun")) $("#btnAiRun").onclick = runAiTask;
    if ($("#aiTaskSelect")) $("#aiTaskSelect").onchange = updateAiTaskHint;
    if ($("#btnAiApply")) $("#btnAiApply").onclick = function () { applyAiResult(false); };
    if ($("#btnAiAppend")) $("#btnAiAppend").onclick = function () { applyAiResult(true); };
    if ($("#btnAiCopy")) $("#btnAiCopy").onclick = copyAiResult;
    $("#btnInsertImg").onclick = doInsertImg;
    if ($("#importFile")) $("#importFile").onchange = onImportPicked;
    if ($("#imageFile")) $("#imageFile").onchange = onImagePicked;
    if ($("#coverFile")) $("#coverFile").onchange = onCoverPicked;
    if ($("#btnPickCover")) $("#btnPickCover").onclick = function () { if ($("#coverFile")) $("#coverFile").click(); };
    if ($("#btnCoverClearImg")) $("#btnCoverClearImg").onclick = function () {
      var inp = $("#coverPathInput");
      if (inp) inp.value = "";
      toast("已清除图片路径；点「按模板生成」将按所选模板重绘封面");
    };
    $("#btnDraftMore").onclick = function () { loadDrafts(true); };
    $("#btnPubMore").onclick = function () { loadPublished(true); };
    $$("#formatBar [data-md]").forEach(function (b) {
      b.onclick = function () { applyMarkdown(b.getAttribute("data-md")); };
    });
    $("#viewSplit").onclick = function () { setViewMode("split"); };
    $("#viewEdit").onclick = function () { setViewMode("edit"); };
    $("#viewPreview").onclick = function () { setViewMode("preview"); };
    $("#btnCoverMake").onclick = doCoverMake;
    if ($("#coverTemplateGrid")) {
      $("#coverTemplateGrid").onclick = function (ev) {
        var btn = ev.target && ev.target.closest ? ev.target.closest("[data-tpl]") : null;
        if (!btn) return;
        state.coverTemplate = btn.getAttribute("data-tpl");
        renderCoverTemplateControls();
      };
    }
    $("#btnDraftRefresh").onclick = function () { loadDrafts(false); };
    $("#btnPubRefresh").onclick = function () { loadPublished(false); };
    $("#btnLogs").onclick = doLogs;
    $("#btnConn").onclick = doConn;
    $("#btnConn2").onclick = doConn;
    $("#btnSettings").onclick = function () { loadSettings().then(function () { openModal("settingsModal"); }); };
    $("#btnSaveSettings").onclick = function () { saveSettings().then(function () { closeModal("settingsModal"); }); };

    $$(".side-tab").forEach(function (b) {
      b.onclick = function () { switchSideTab(b.getAttribute("data-tab")); };
    });
    $$("#filterChips .chip").forEach(function (b) {
      b.onclick = function () {
        $$("#filterChips .chip").forEach(function (x) { x.classList.remove("active"); });
        b.classList.add("active");
        state.filter = b.getAttribute("data-filter") || "";
        loadArticles();
      };
    });
    $("#searchInput").oninput = function () {
      state.keyword = $("#searchInput").value.trim();
      clearTimeout(bind._st);
      bind._st = setTimeout(loadArticles, 250);
    };
    ["#titleInput", "#digestInput", "#contentInput", "#authorInput"].forEach(function (sel) {
      var el = $(sel);
      if (!el) return;
      el.addEventListener("input", function () {
        if (sel === "#contentInput") updateCharCount();
        schedulePreview();
      });
    });
    $("#contentInput").addEventListener("keydown", function (ev) {
      if (ev.key === "Tab") {
        ev.preventDefault();
        replaceRange(this, this.selectionStart || 0, this.selectionEnd || 0, "  ");
      }
    });
    $("#contentInput").addEventListener("paste", onPasteImage);
    window.addEventListener("beforeunload", function (ev) {
      if (!state.dirtyUi) return undefined;
      ev.preventDefault();
      ev.returnValue = "当前文章有未保存的修改";
      return ev.returnValue;
    });
    $("#themeSelect").onchange = function () { state.dirtyUi = true; renderPreview(); renderEditorMeta(); };

    $$("[data-close]").forEach(function (b) {
      b.onclick = function () { closeModal(b.getAttribute("data-close")); };
    });
    $$(".modal").forEach(function (m) {
      m.addEventListener("click", function (ev) { if (ev.target === m) m.classList.add("hidden"); });
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") $$(".modal").forEach(function (m) { m.classList.add("hidden"); });
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") {
        ev.preventDefault();
        if (state.art || $("#titleInput").value.trim()) doSave();
      }
    });
  }

  function boot() {
    bind();
    Promise.all([loadSettings(), loadThemes(), loadCoverTemplates()]).then(function () {
      renderThemeSelect();
      renderCoverTemplateControls();
      return loadArticles();
    }).then(function () {
      if (state.articles.length) openArticle(state.articles[0].id);
      else newArticle();
    }).catch(function (e) { toast("初始化失败：" + e.message); });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
