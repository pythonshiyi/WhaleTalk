import React from "react";
import { createPortal } from "react-dom";
import { getPlugins, installPlugin, pluginAction, exportPlugin, getConfig, saveConfig } from "../api.js";
import { confirmDialog } from "../dialog.js";
import { Icon } from "./icons.jsx";
import { onSoftRefresh } from "../softRefresh.js";

/**
 * 插件中心（whaletalk.plugin/1）：独立扩展的安装 / 分享 / 启停 / 调用 / 配置 / 日志。
 *
 * v3.37 重设计：
 * - 卡片网格 + 醒目的图标与名称，名称与操作分区，卡片上只保留「打开界面 / 详情」；
 * - 搜索、状态筛选、排序、固定优先，插件再多也能快速定位；
 * - 其余动作（固定、启停、重载、调用、配置、任务、日志、导出、卸载）收进右侧详情抽屉。
 */

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("读取文件失败"));
    reader.onload = () => {
      try {
        const bytes = new Uint8Array(/** @type {ArrayBuffer} */ (reader.result));
        let binary = "";
        const step = 0x8000;
        for (let i = 0; i < bytes.length; i += step) {
          binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
        }
        resolve(btoa(binary));
      } catch (e) {
        reject(e instanceof Error ? e : new Error(String(e)));
      }
    };
    reader.readAsArrayBuffer(file);
  });
}

function statusInfo(p) {
  if (!p.valid) return { label: "配置无效", tone: "danger", live: false, hint: (p.errors || []).join("；") || "插件配置无效" };
  if (!p.enabled) return { label: "已停用", tone: "muted", live: false, hint: "插件已停用，启用后恢复运行与工具贡献" };
  if (p.status === "running") return { label: "运行中", tone: "ok", live: true, hint: "后台进程正在运行" };
  if (p.status === "error") return { label: "异常", tone: "danger", live: false, hint: p.last_error || "插件运行异常" };
  if (p.status === "ready") return { label: "就绪", tone: "ok", live: false, hint: "按需单次执行，已就绪" };
  if (p.status === "declared") return { label: "仅声明", tone: "info", live: false, hint: "通过对话工具 / 命令调用" };
  return { label: "已停止", tone: "muted", live: false, hint: "后台进程未启动" };
}

const TONE_COUNT = 6;

function toneOf(id) {
  let h = 0;
  const s = String(id || "");
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return h % TONE_COUNT;
}

function pluginIcon(p) {
  const raw = (p.ui && p.ui.icon) || "puzzle";
  return raw === "edit" ? "pencil" : raw;
}

function pluginCommands(p) {
  const fromTriggers = (p.triggers || [])
    .filter((t) => t && t.type === "command" && t.command)
    .map((t) => t.command);
  const list = Array.isArray(p.commands) && p.commands.length ? p.commands : fromTriggers;
  return Array.from(new Set(list.filter(Boolean)));
}

function pluginHaystack(p) {
  const ui = p.ui || {};
  return [
    p.name, p.id, p.description, p.author, ui.title,
    ...(p.commands || []),
    ...(p.contributed_tools || []),
    ...(p.capabilities || []),
    ...(p.triggers || []).map((t) => [t && t.command, t && t.action, t && t.description, t && t.cron, t && t.topic].filter(Boolean).join(" ")),
  ].filter(Boolean).join(" ").toLowerCase();
}

function matchesFilter(p, filter, updates) {
  switch (filter) {
    case "ui": return !!(p.ui && p.ui.url);
    case "pinned": return !!p.pinned;
    case "running": return p.valid && p.enabled && p.status === "running";
    case "disabled": return !p.enabled;
    case "errors": return !p.valid || p.status === "error";
    case "updates": return !!updates[p.id];
    default: return true;
  }
}

function comparePlugins(a, b, mode) {
  const an = String(a.name || a.id || "");
  const bn = String(b.name || b.id || "");
  const nameCmp = an.localeCompare(bn, "zh-Hans-CN", { numeric: true, sensitivity: "base" });
  if (mode === "name") return nameCmp;
  const pinCmp = Number(!!b.pinned) - Number(!!a.pinned);
  if (pinCmp) return pinCmp;
  if (a.pinned && b.pinned) {
    const t = (Number(b.pinned_at) || 0) - (Number(a.pinned_at) || 0);
    if (t) return t;
  }
  const rank = (p) => {
    if (!p.valid || p.status === "error") return 0;
    if (p.enabled && p.status === "running") return 1;
    if (p.enabled) return 2;
    return 3;
  };
  const r = rank(a) - rank(b);
  return r || nameCmp;
}

const FILTERS = [
  { id: "all", label: "全部", icon: "grid" },
  { id: "ui", label: "有界面", icon: "layout" },
  { id: "pinned", label: "已固定", icon: "pin" },
  { id: "running", label: "运行中", icon: "play" },
  { id: "disabled", label: "已停用", icon: "power" },
  { id: "errors", label: "异常", icon: "warning", optional: true },
  { id: "updates", label: "可更新", icon: "downloadCloud", optional: true },
];

const STATS = [
  { id: "all", label: "已安装", tone: "default" },
  { id: "running", label: "运行中", tone: "ok" },
  { id: "ui", label: "有界面", tone: "brand" },
  { id: "pinned", label: "已固定", tone: "ai" },
];

const TRIGGER_TYPE_TEXT = {
  command: "命令",
  schedule: "定时",
  webhook: "Webhook",
  event: "事件",
};

const JOB_STATUS_TEXT = {
  running: "运行中",
  done: "已完成",
  error: "失败",
  interrupted: "已中断",
  cancelled: "已取消",
  resumed: "已恢复",
};

function triggerTypeLabel(type) {
  return TRIGGER_TYPE_TEXT[type] || type || "触发";
}

function triggerMain(t) {
  if (!t) return "";
  if (t.type === "command") return `/${t.command || ""}`;
  if (t.type === "schedule") return `${t.cron || ""}${t.id ? ` · ${t.id}` : ""}`;
  if (t.type === "webhook") return `/${t.path || t.id || ""}`;
  if (t.type === "event") return t.topic || t.id || "";
  return t.command || t.id || t.action || "";
}

function runtimeModeText(mode) {
  if (mode === "worker") return "常驻后台进程";
  if (mode === "oneshot") return "按需单次执行";
  if (mode === "declared") return "仅声明（通过能力 / 命令调用）";
  return "无运行时";
}

function jobTone(status) {
  if (status === "running") return "brand";
  if (status === "done") return "ok";
  if (status === "error") return "danger";
  if (status === "interrupted" || status === "cancelled" || status === "resumed") return "warn";
  return "muted";
}

function schemaTypeText(s) {
  if (!s) return "";
  const type = String(s.type || "").trim();
  if (Array.isArray(s.enum) && s.enum.length) return `${type || "enum"} · ${s.enum.length} 个可选值`;
  if (type === "array" && s.items && s.items.type) return `array<${s.items.type}>`;
  return type;
}

const JOB_TONE_CLASS = { brand: "is-brand", ok: "is-ok", danger: "is-danger", warn: "is-warn", muted: "is-muted", info: "is-info" };

function PluginCard({ p, update, busy, selected, onOpen, onOpenApp, onUpdate }) {
  const st = statusInfo(p);
  const icon = pluginIcon(p);
  const tone = toneOf(p.id);
  const hasUi = !!(p.ui && p.ui.url);
  const tools = (p.contributed_tools || []).length;
  const commands = pluginCommands(p);
  const canOpen = hasUi && p.enabled && p.valid && !!onOpenApp;
  const openTitle = !p.valid
    ? "插件配置无效，无法打开"
    : !p.enabled
      ? "插件已停用，启用后可打开界面"
      : "在新标签中打开插件界面";
  const onBodyKey = (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onOpen(p);
    }
  };

  return (
    <article
      className={`plug-card${selected ? " is-selected" : ""}${p.enabled ? "" : " is-off"}`}
      data-plugin-id={p.id}
    >
      <div
        className="plug-card-body"
        role="button"
        tabIndex={0}
        onClick={() => onOpen(p)}
        onKeyDown={onBodyKey}
        aria-label={`查看插件 ${p.name || p.id} 的详情`}
      >
        <div className="plug-card-top">
          <span className={`plug-icon plug-tone-${tone}`} aria-hidden="true">
            <Icon name={icon} fallback="puzzle" size={24} />
          </span>
          <div className="plug-card-heading">
            <div className="plug-card-name-row">
              <h3 className="plug-card-name" title={p.name || p.id}>{p.name || p.id}</h3>
              {p.bundled && <span className="plug-badge">自带</span>}
              {p.pinned && (
                <span className="plug-badge plug-badge-pin"><Icon name="pin" size={10} />已固定</span>
              )}
            </div>
            <div className="plug-card-sub">
              v{p.version || "?"}{p.author ? ` · ${p.author}` : ` · ${p.id}`}
            </div>
          </div>
          <span className={`plug-status is-${st.tone}${st.live ? " is-live" : ""}`} title={st.hint || st.label}>
            <span className="plug-status-dot" aria-hidden="true" />{st.label}
          </span>
        </div>

        <p className={`plug-card-desc${p.description ? "" : " is-empty"}`}>{p.description || "暂无描述"}</p>

        <div className="plug-card-tags">
          {hasUi && <span className="plug-chip"><Icon name="layout" size={12} />有界面</span>}
          {tools > 0 && <span className="plug-chip"><Icon name="zap" size={12} />{tools} 个工具</span>}
          {commands.slice(0, 2).map((c) => (
            <span key={c} className="plug-chip plug-chip-mono"><Icon name="command" size={12} />/{c}</span>
          ))}
          {commands.length > 2 && <span className="plug-chip">+{commands.length - 2}</span>}
          {update && (
            <span className="plug-chip is-update"><Icon name="arrow-down" size={12} />可更新 v{update.latest}</span>
          )}
        </div>

        {p.last_error && (
          <div className="plug-card-error" title={p.last_error}>
            <Icon name="warning" size={13} /><span>{p.last_error}</span>
          </div>
        )}
      </div>

      <div className="plug-card-foot">
        <button type="button" className="plug-link" onClick={() => onOpen(p)}>
          详情 <Icon name="chevron-right" size={13} />
        </button>
        <span className="plug-spacer" />
        {update && (
          <button
            type="button"
            className="plug-btn plug-btn-update"
            disabled={!!busy}
            onClick={() => onUpdate(p)}
            title={`更新到 v${update.latest}`}
          >
            <Icon name="arrow-down" size={13} /> 更新 v{update.latest}
          </button>
        )}
        {hasUi && onOpenApp && (
          <button
            type="button"
            className="plug-btn plug-btn-primary"
            disabled={!canOpen || !!busy}
            onClick={() => onOpenApp(p)}
            title={openTitle}
          >
            <Icon name="external" size={14} /> 打开界面
          </button>
        )}
        {!hasUi && (
          <button type="button" className="plug-btn plug-btn-soft" disabled={!!busy} onClick={() => onOpen(p)}>
            管理
          </button>
        )}
      </div>
    </article>
  );
}

function PluginDrawer({
  p, update, busy, tab, onTab, onClose, onOpenApp, onTogglePin, onAct, onUpdate, onExport, onUninstall,
  callAction, onCallAction, callArgs, onCallArgs, callResult, onRunCall,
  configText, onConfigText, onSaveConfig,
}) {
  const st = statusInfo(p);
  const icon = pluginIcon(p);
  const tone = toneOf(p.id);
  const hasUi = !!(p.ui && p.ui.url);
  const canOpen = hasUi && p.enabled && p.valid && !!onOpenApp;
  const running = p.status === "running";
  const isWorker = !!(p.runtime && p.runtime.mode === "worker");
  const tools = p.contributed_tools || [];
  const capabilities = p.capabilities || [];
  const triggers = p.triggers || [];
  const webhooks = p.webhooks || [];
  const jobs = p.jobs || [];
  const actions = (p.actions || []).filter((a) => a && a.name);
  const canInvoke = !!((p.runtime && p.runtime.mode !== "none") || actions.length > 0 || triggers.some((t) => t && t.action));
  const hasConfig = !!p.config_schema;
  const schemaProps = hasConfig && p.config_schema.properties && typeof p.config_schema.properties === "object"
    ? Object.entries(p.config_schema.properties)
    : [];
  const tabs = [
    { id: "overview", label: "概览", icon: "info" },
    ...(canInvoke ? [{ id: "invoke", label: "调用", icon: "play" }] : []),
    ...(hasConfig ? [{ id: "config", label: "配置", icon: "sliders" }] : []),
    { id: "logs", label: "日志", icon: "terminal", count: jobs.length || 0 },
  ];

  const perms = p.permissions || {};
  const permChips = [];
  if (perms.net) permChips.push("联网");
  if (perms.ai) permChips.push("调用模型");
  if (Array.isArray(perms.files) && perms.files.length) permChips.push(`文件：${perms.files.join("、")}`);
  if (Array.isArray(perms.tools) && perms.tools.length) {
    permChips.push(perms.tools.length === 1 && perms.tools[0] === "*" ? "全部对话工具" : `对话工具：${perms.tools.length} 项`);
  }
  if (Array.isArray(perms.secrets) && perms.secrets.length) permChips.push(`密钥：${perms.secrets.length} 项`);

  const openTitle = !p.valid
    ? "插件配置无效，无法打开"
    : !p.enabled
      ? "插件已停用，启用后可打开界面"
      : "在新标签中打开插件界面";

  return (
    <div
      className="plug-drawer-mask"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <aside className="plug-drawer" role="dialog" aria-modal="true" aria-label={`${p.name || p.id} 详情`}>
        <header className="plug-drawer-head">
          <span className={`plug-icon plug-icon-lg plug-tone-${tone}`} aria-hidden="true">
            <Icon name={icon} fallback="puzzle" size={28} />
          </span>
          <div className="plug-drawer-title">
            <div className="plug-card-name-row">
              <h2>{p.name || p.id}</h2>
              {p.bundled && <span className="plug-badge">自带</span>}
              {p.pinned && (
                <span className="plug-badge plug-badge-pin"><Icon name="pin" size={10} />已固定</span>
              )}
            </div>
            <div className="plug-drawer-sub">
              v{p.version || "?"} · {p.id}{p.author ? ` · ${p.author}` : ""}
            </div>
          </div>
          <button type="button" className="plug-iconbtn" onClick={onClose} title="关闭（Esc）" aria-label="关闭详情">
            <Icon name="x" size={17} />
          </button>
        </header>

        <div className="plug-drawer-statusrow">
          <span className={`plug-status is-${st.tone}${st.live ? " is-live" : ""}`}>
            <span className="plug-status-dot" aria-hidden="true" />{st.label}
          </span>
          {p.runtime && p.runtime.mode && (
            <span className="plug-muted">运行方式：{runtimeModeText(p.runtime.mode)}</span>
          )}
          {p.pinned && <span className="plug-muted">已固定到左侧栏</span>}
        </div>

        <div className="plug-drawer-actions">
          {hasUi && onOpenApp && (
            <button
              type="button"
              className="plug-btn plug-btn-primary plug-btn-lg"
              disabled={!canOpen || !!busy}
              onClick={() => onOpenApp(p)}
              title={openTitle}
            >
              <Icon name="external" size={15} /> 打开界面
            </button>
          )}
          {hasUi && (
            <button
              type="button"
              className={`plug-btn${p.pinned ? " is-on" : ""}`}
              disabled={!!busy}
              onClick={() => onTogglePin(p)}
              title={p.pinned ? "取消固定（从左侧栏移除）" : "固定到左侧栏（位于插件中心下方）"}
            >
              <Icon name="pin" size={14} /> {p.pinned ? "取消固定" : "固定到侧栏"}
            </button>
          )}
          {p.enabled ? (
            <button
              type="button"
              className="plug-btn"
              disabled={!!busy}
              onClick={() => onAct({ plugin_id: p.id, action: "disable" }, "已停用插件")}
            >
              <Icon name="power" size={14} /> 停用
            </button>
          ) : (
            <button
              type="button"
              className="plug-btn plug-btn-soft"
              disabled={!!busy}
              onClick={() => onAct({ plugin_id: p.id, action: "enable" }, "已启用插件")}
            >
              <Icon name="play" size={14} /> 启用
            </button>
          )}
          {p.enabled && isWorker && (running ? (
            <button
              type="button"
              className="plug-btn"
              disabled={!!busy}
              onClick={() => onAct({ plugin_id: p.id, action: "stop" }, "已停止进程")}
            >
              <Icon name="stop" size={14} /> 停止
            </button>
          ) : (
            <button
              type="button"
              className="plug-btn"
              disabled={!!busy}
              onClick={() => onAct({ plugin_id: p.id, action: "start" }, "已启动进程")}
            >
              <Icon name="play" size={14} /> 启动
            </button>
          ))}
          <button
            type="button"
            className="plug-btn"
            disabled={!!busy}
            onClick={() => onAct({ plugin_id: p.id, action: "reload" }, "已重载插件")}
          >
            <Icon name="rotate" size={14} /> 重载
          </button>
          {update && (
            <button
              type="button"
              className="plug-btn plug-btn-update"
              disabled={!!busy}
              onClick={() => onUpdate(p)}
            >
              <Icon name="arrow-down" size={14} /> 更新到 v{update.latest}
            </button>
          )}
        </div>

        {p.last_error && (
          <div className="plug-drawer-error" role="alert">
            <Icon name="warning" size={14} /><span>{p.last_error}</span>
          </div>
        )}

        <nav className="plug-tabs" role="tablist" aria-label="插件详情页签">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              className={`plug-tab${tab === t.id ? " is-on" : ""}`}
              onClick={() => onTab(t.id)}
            >
              <Icon name={t.icon} size={14} /> {t.label}
              {t.count ? <span className="plug-tab-count">{t.count}</span> : null}
            </button>
          ))}
        </nav>

        <div className="plug-drawer-body">
          {tab === "overview" && (
            <div className="plug-pane">
              {p.description
                ? <p className="plug-lead">{p.description}</p>
                : <p className="plug-lead plug-muted">这个插件没有填写描述。</p>}

              <section className="plug-section">
                <h3 className="plug-section-title">基本信息</h3>
                <dl className="plug-kv">
                  <div><dt>插件 ID</dt><dd><code>{p.id}</code></dd></div>
                  <div><dt>版本</dt><dd>v{p.version || "?"}</dd></div>
                  <div><dt>作者</dt><dd>{p.author || "未填写"}</dd></div>
                  <div><dt>来源</dt><dd>{p.bundled ? "自带插件（随鲸语分发）" : "本地安装"}</dd></div>
                </dl>
              </section>

              <section className="plug-section">
                <h3 className="plug-section-title">界面</h3>
                {hasUi ? (
                  <div className="plug-info-row">
                    <Icon name="layout" size={15} />
                    <span>
                      界面：{p.ui.title || p.name}
                      {p.ui.kind ? `（${p.ui.kind === "static" ? "包内静态页面" : "外部网页"}）` : ""}
                    </span>
                  </div>
                ) : (
                  <div className="plug-muted">无独立界面（仅对话工具或后台进程）。</div>
                )}
              </section>

              <section className="plug-section">
                <h3 className="plug-section-title">触发与能力</h3>
                {triggers.length > 0 ? (
                  <div className="plug-trigger-list">
                    {triggers.map((t, i) => (
                      <div key={`${t && (t.id || t.command || t.action || i)}-${i}`} className="plug-trigger">
                        <span className="plug-trigger-type">{triggerTypeLabel(t && t.type)}</span>
                        <span className="plug-trigger-main">{triggerMain(t)}</span>
                        {t && t.description && <span className="plug-trigger-desc">{t.description}</span>}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="plug-info-row">
                    <Icon name="clock" size={15} />
                    <span>触发：无（仅手动调用 / 工具贡献）</span>
                  </div>
                )}

                {tools.length > 0 && (
                  <div className="plug-info-block">
                    <div className="plug-info-label">已注册对话工具</div>
                    <div className="plug-chipwrap">
                      {tools.map((t) => (
                        <span key={t} className="plug-chip plug-chip-mono"><Icon name="zap" size={12} />{t}</span>
                      ))}
                    </div>
                  </div>
                )}

                {capabilities.length > 0 && (
                  <div className="plug-info-row">
                    <Icon name="layers" size={15} />
                    <span>能力包声明：{capabilities.length} 个</span>
                  </div>
                )}

                {webhooks.length > 0 && (
                  <div className="plug-info-row">
                    <Icon name="link" size={15} />
                    <span>
                      Webhook：{webhooks.map((w) => `POST /v1/plugins/webhook/${p.id}/${w.path || w.id}`).join(" · ")}（需 Bearer token）
                    </span>
                  </div>
                )}
              </section>

              {permChips.length > 0 && (
                <section className="plug-section">
                  <h3 className="plug-section-title">权限声明</h3>
                  <div className="plug-chipwrap">
                    {permChips.map((c) => <span key={c} className="plug-chip"><Icon name="shield" size={12} />{c}</span>)}
                  </div>
                </section>
              )}

              <section className="plug-section">
                <h3 className="plug-section-title">插件管理</h3>
                <div className="plug-manage-row">
                  <button type="button" className="plug-btn" disabled={!!busy} onClick={() => onExport(p)}>
                    <Icon name="download" size={14} /> 导出 .wtp
                  </button>
                  {!p.bundled ? (
                    <button type="button" className="plug-btn plug-btn-danger" disabled={!!busy} onClick={() => onUninstall(p)}>
                      <Icon name="trash" size={14} /> 卸载插件
                    </button>
                  ) : (
                    <span className="plug-muted">自带插件可停用，但不可卸载。</span>
                  )}
                </div>
                <p className="plug-hint">导出的 .wtp 可直接分享给他人安装；卸载前会自动备份插件私有数据到 data/backups/plugin_data/。</p>
              </section>
            </div>
          )}

          {tab === "invoke" && (
            <div className="plug-pane">
              <section className="plug-section">
                <h3 className="plug-section-title">调用动作</h3>
                {actions.length > 0 && (
                  <div className="plug-action-list">
                    {actions.slice(0, 16).map((a) => (
                      <button
                        key={a.name}
                        type="button"
                        className={`plug-action-chip${callAction === a.name ? " is-on" : ""}`}
                        onClick={() => onCallAction(a.name)}
                        title={a.description || a.name}
                      >
                        {a.name}
                      </button>
                    ))}
                  </div>
                )}
                <p className="plug-hint">直接向插件后端发送一次同步调用，适合调试与验证；耗时任务建议使用后台任务。</p>
                <div className="plug-invoke-row">
                  <label className="plug-field">
                    <span>动作名</span>
                    <input
                      className="set-select"
                      value={callAction}
                      onChange={(e) => onCallAction(e.target.value)}
                      placeholder="如 hello"
                      aria-label="调用动作名"
                    />
                  </label>
                  <label className="plug-field">
                    <span>参数 JSON</span>
                    <textarea
                      className="set-select plug-code"
                      rows={5}
                      value={callArgs}
                      onChange={(e) => onCallArgs(e.target.value)}
                      placeholder='{"text":"hi"}'
                      aria-label="调用参数 JSON"
                      spellCheck={false}
                    />
                  </label>
                </div>
                <div>
                  <button type="button" className="plug-btn plug-btn-primary" disabled={!!busy} onClick={onRunCall}>
                    <Icon name="play" size={14} /> 调用
                  </button>
                </div>
                {callResult && (
                  <div className="plug-result">
                    <div className="plug-result-head">返回结果</div>
                    <pre>{callResult}</pre>
                  </div>
                )}
              </section>
            </div>
          )}

          {tab === "config" && (
            <div className="plug-pane">
              <section className="plug-section">
                <h3 className="plug-section-title">插件配置（JSON）</h3>
                {schemaProps.length > 0 && (
                  <div className="plug-schema">
                    {schemaProps.slice(0, 24).map(([key, s]) => (
                      <div key={key} className="plug-schema-row">
                        <div className="plug-schema-key">
                          <code>{key}</code>
                          {schemaTypeText(s) && <span className="plug-schema-type">{schemaTypeText(s)}</span>}
                        </div>
                        <div className="plug-schema-desc">
                          {s && s.title && <b>{s.title}</b>}
                          {s && s.description && <span>{s.description}</span>}
                          {s && s.default !== undefined && (
                            <span className="plug-schema-default">默认：{JSON.stringify(s.default)}</span>
                          )}
                        </div>
                      </div>
                    ))}
                    {schemaProps.length > 24 && (
                      <div className="plug-schema-row">
                        <div className="plug-schema-desc">
                          <span>还有 {schemaProps.length - 24} 项配置，完整结构见 config_schema。</span>
                        </div>
                      </div>
                    )}
                  </div>
                )}
                <label className="plug-field">
                  <span>当前配置</span>
                  <textarea
                    className="set-select plug-code"
                    rows={10}
                    value={configText}
                    onChange={(e) => onConfigText(e.target.value)}
                    aria-label="插件配置 JSON"
                    spellCheck={false}
                  />
                </label>
                <div className="plug-config-actions">
                  <button type="button" className="plug-btn plug-btn-primary" disabled={!!busy} onClick={onSaveConfig}>
                    <Icon name="save" size={14} /> 保存配置
                  </button>
                  <button
                    type="button"
                    className="plug-btn"
                    disabled={!!busy}
                    onClick={() => onConfigText(JSON.stringify(p.config || {}, null, 2))}
                  >
                    <Icon name="rotate" size={14} /> 还原为当前配置
                  </button>
                  <span className="plug-hint">保存后会自动重载插件进程。</span>
                </div>
              </section>
            </div>
          )}

          {tab === "logs" && (
            <div className="plug-pane">
              {jobs.length > 0 && (
                <section className="plug-section">
                  <h3 className="plug-section-title">后台任务（宿主托管）</h3>
                  <div className="plug-jobs">
                    {jobs.slice(0, 8).map((j) => {
                      const status = j.status || (j.running ? "running" : "");
                      return (
                        <div key={j.id} className="plug-job">
                          <div className="plug-job-main">
                            <b>{j.kind || "task"}</b>
                            <span className={`plug-job-status ${JOB_TONE_CLASS[jobTone(status)] || "is-muted"}`}>
                              {JOB_STATUS_TEXT[status] || status || "未知"}
                            </span>
                            {j.progress != null && j.total != null && (
                              <span className="plug-muted">{j.progress}/{j.total}</span>
                            )}
                            {j.message && <span className="plug-job-msg">{j.message}</span>}
                            {j.error && !j.running && <span className="plug-job-err">{String(j.error).slice(0, 80)}</span>}
                          </div>
                          <div className="plug-job-ops">
                            {j.running && (
                              <button
                                type="button"
                                className="plug-btn plug-btn-sm"
                                disabled={!!busy}
                                onClick={() => onAct({ plugin_id: p.id, action: "cancel_job", job_id: j.id }, "已请求取消任务")}
                              >
                                取消
                              </button>
                            )}
                            {!j.running && j.resumable && (
                              <button
                                type="button"
                                className="plug-btn plug-btn-sm"
                                disabled={!!busy}
                                onClick={() => onAct({ plugin_id: p.id, action: "resume_job", job_id: j.id }, "已发起恢复")}
                              >
                                恢复
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </section>
              )}
              <section className="plug-section">
                <h3 className="plug-section-title">最近日志</h3>
                <pre className="plug-logs">{(p.logs || []).length ? (p.logs || []).join("\n") : "暂无日志"}</pre>
              </section>
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}

export default function PluginsPage({ embedded = false, onOpenApp = null, onTogglePin = null, onPluginsLoaded = null }) {
  const [data, setData] = React.useState(null);
  const [err, setErr] = React.useState("");
  const [tip, setTip] = React.useState("");
  const [busy, setBusy] = React.useState("");
  const [query, setQuery] = React.useState("");
  const [filter, setFilter] = React.useState("all");
  const [sortMode, setSortMode] = React.useState("smart");
  const [selectedId, setSelectedId] = React.useState("");
  const [detailTab, setDetailTab] = React.useState("overview");
  const [callAction, setCallAction] = React.useState("");
  const [callArgs, setCallArgs] = React.useState("{}");
  const [callResult, setCallResult] = React.useState("");
  const [configText, setConfigText] = React.useState("{}");
  const [updates, setUpdates] = React.useState({});
  const [indexUrl, setIndexUrl] = React.useState("");
  const [indexKey, setIndexKey] = React.useState("");
  const [showSource, setShowSource] = React.useState(false);
  const [dragging, setDragging] = React.useState(false);
  const fileRef = React.useRef(null);
  const searchRef = React.useRef(null);
  const aliveRef = React.useRef(true);
  const dragDepth = React.useRef(0);

  const load = React.useCallback(async () => {
    try {
      const d = await getPlugins();
      if (!aliveRef.current) return;
      setData(d || null);
      setErr("");
      if (onPluginsLoaded && d && Array.isArray(d.plugins)) onPluginsLoaded(d.plugins);
      if (!d || d.ok === false) setErr((d && d.error) || "插件列表读取失败");
    } catch (e) {
      if (!aliveRef.current) return;
      setErr(String((e && e.message) || e));
    }
  }, [onPluginsLoaded]);

  React.useEffect(() => {
    aliveRef.current = true;
    load();
    return () => { aliveRef.current = false; };
  }, [load]);
  React.useEffect(() => onSoftRefresh(() => { load(); }), [load]);

  React.useEffect(() => {
    let alive = true;
    getConfig().then((c) => {
      if (!alive || !c) return;
      setIndexUrl(String(c.plugin_index_url || ""));
      setIndexKey(String(c.plugin_index_public_key || ""));
    }).catch(() => {});
    return () => { alive = false; };
  }, []);

  // 键盘：Esc 关闭详情；「/」聚焦搜索框（输入框内不劫持）
  React.useEffect(() => {
    const onKey = (e) => {
      if (e.key === "Escape" && selectedId) {
        setSelectedId("");
        return;
      }
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || selectedId) return;
      const el = e.target;
      const tag = el && el.tagName ? String(el.tagName).toLowerCase() : "";
      if (tag === "input" || tag === "textarea" || tag === "select" || (el && el.isContentEditable)) return;
      e.preventDefault();
      if (searchRef.current) searchRef.current.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedId]);

  // 插件被卸载 / 列表刷新后不存在时，自动关闭详情
  React.useEffect(() => {
    if (!selectedId || !data) return;
    const list = (data && data.plugins) || [];
    if (!list.some((p) => p.id === selectedId)) setSelectedId("");
  }, [data, selectedId]);

  const flash = (text) => {
    setTip(text);
    setTimeout(() => setTip(""), 2600);
  };

  const plugins = (data && data.plugins) || [];

  const act = async (body, okText) => {
    setBusy(String(body.plugin_id || body.action || "op"));
    setErr("");
    try {
      const timeout = body.action === "invoke" ? 330000 : 60000;
      const r = await pluginAction(body, { timeout });
      if (r && r.ok === false) setErr(String(r.error || "操作失败"));
      else flash(okText || "操作完成");
      await load();
      return r;
    } catch (e) {
      setErr(String((e && e.message) || e));
      return null;
    } finally {
      setBusy("");
      setCallResult("");
    }
  };

  const installFile = async (file) => {
    if (!file) return;
    setBusy("install");
    setErr("");
    try {
      const package_base64 = await fileToBase64(file);
      const r = await installPlugin({ package_base64, overwrite: true, enable: true });
      if (r && r.ok === false) setErr(String(r.error || "安装失败"));
      else flash(`已安装 ${(r && r.plugin && r.plugin.name) || file.name}`);
      await load();
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const togglePin = async (p) => {
    const id = `pin:${p.id}`;
    setBusy(id);
    setErr("");
    try {
      if (onTogglePin) {
        await onTogglePin(p);
      } else {
        const r = await pluginAction({ plugin_id: p.id, action: p.pinned ? "unpin" : "pin" });
        if (!r || r.ok === false) throw new Error((r && r.error) || "固定操作失败");
      }
      flash(p.pinned ? `已取消固定 ${p.name || p.id}` : `已固定到左侧栏：${p.name || p.id}`);
      await load();
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const doExport = async (p) => {
    setBusy(`export:${p.id}`);
    setErr("");
    try {
      const r = await exportPlugin(p.id);
      if (!r || r.ok === false) {
        setErr(String((r && r.error) || "导出失败"));
        return;
      }
      const bin = atob(r.package_base64 || "");
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const blob = new Blob([bytes], { type: "application/octet-stream" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = r.filename || `${p.id}.wtp`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      flash(`已导出 ${r.filename || p.id}（${r.signed ? "已签名" : "未签名"} · sha256 ${String(r.sha256 || "").slice(0, 12)}…）`);
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const checkUpdates = async () => {
    setBusy("check_updates");
    setErr("");
    try {
      const r = await pluginAction({ action: "check_updates" }, { timeout: 30000 });
      if (!r || r.ok === false) {
        setUpdates({});
        setErr(String((r && r.error) || "检查更新失败（可在 config.json 配置 plugin_index_url）"));
        return;
      }
      const map = {};
      for (const u of (r.updates || [])) if (u && u.id) map[u.id] = u;
      setUpdates(map);
      const n = Object.keys(map).length;
      flash(n ? `发现 ${n} 个可用更新` : "所有插件均为最新");
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const saveSource = async () => {
    setBusy("save_source");
    setErr("");
    try {
      const r = await saveConfig({
        plugin_index_url: indexUrl.trim(),
        plugin_index_public_key: indexKey.trim(),
      });
      if (r && r.ok === false) throw new Error(r.error || "保存失败");
      flash("更新源已保存");
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const updatePlugin = async (p) => {
    const r = await act({ plugin_id: p.id, action: "update" }, `已更新 ${p.name || p.id}`);
    if (r && r.ok) {
      setUpdates((prev) => {
        const next = { ...(prev || {}) };
        delete next[p.id];
        return next;
      });
    }
  };

  const openDetail = (p, tab = "overview") => {
    setSelectedId(p.id);
    setDetailTab(tab);
    setCallResult("");
    setConfigText(JSON.stringify(p.config || {}, null, 2));
    const firstFromActions = (p.actions || []).map((a) => a && a.name).find(Boolean);
    const firstFromTriggers = ((p.triggers || []).find((t) => t && t.action) || {}).action;
    setCallAction(firstFromActions || firstFromTriggers || "");
    setCallArgs("{}");
  };

  const closeDetail = () => setSelectedId("");

  const runCall = async (p) => {
    let parsed;
    try {
      parsed = JSON.parse(callArgs || "{}");
    } catch (e) {
      setErr(`参数不是合法 JSON：${(e && e.message) || e}`);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setErr("参数必须是 JSON 对象");
      return;
    }
    const r = await act({
      plugin_id: p.id, action: "invoke", call_action: callAction.trim(), args: parsed,
    }, "调用完成");
    if (r && r.ok) {
      setCallResult(typeof r.result === "string" ? r.result : JSON.stringify(r.result, null, 2));
    } else if (r && r.error) {
      setCallResult(String(r.error));
    }
  };

  const savePluginConfig = async (p) => {
    let parsed;
    try {
      parsed = JSON.parse(configText || "{}");
    } catch (e) {
      setErr(`配置不是合法 JSON：${(e && e.message) || e}`);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setErr("配置必须是 JSON 对象");
      return;
    }
    const r = await act({ plugin_id: p.id, action: "config", config: parsed }, "配置已保存");
    if (r && r.ok) setConfigText(JSON.stringify(parsed, null, 2));
  };

  const uninstall = async (p) => {
    const ok = await confirmDialog(
      `卸载插件「${p.name || p.id}」？\n将停止进程、注销其工具贡献并删除插件目录与私有数据。\n私有数据删除前会自动备份到 data/backups/plugin_data/，仍可从备份恢复。`,
      { danger: true, okText: "卸载" },
    );
    if (!ok) return;
    const r = await act({ plugin_id: p.id, action: "uninstall", confirm: true }, `已卸载 ${p.name || p.id}`);
    if (r && r.ok && selectedId === p.id) setSelectedId("");
  };

  const onDragEnter = (e) => {
    const types = e.dataTransfer && e.dataTransfer.types ? Array.from(e.dataTransfer.types) : [];
    if (!types.includes("Files")) return;
    e.preventDefault();
    dragDepth.current += 1;
    if (!busy) setDragging(true);
  };
  const onDragOver = (e) => {
    const types = e.dataTransfer && e.dataTransfer.types ? Array.from(e.dataTransfer.types) : [];
    if (!types.includes("Files")) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = busy ? "none" : "copy";
  };
  const onDragLeave = (e) => {
    const types = e.dataTransfer && e.dataTransfer.types ? Array.from(e.dataTransfer.types) : [];
    if (!types.includes("Files")) return;
    if (dragDepth.current > 0) dragDepth.current -= 1;
    if (dragDepth.current <= 0) {
      dragDepth.current = 0;
      setDragging(false);
    }
  };
  const onDrop = (e) => {
    const types = e.dataTransfer && e.dataTransfer.types ? Array.from(e.dataTransfer.types) : [];
    if (!types.includes("Files")) return;
    e.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    if (busy) return;
    const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (file) installFile(file);
  };

  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const countFor = (id) => plugins.filter((p) => matchesFilter(p, id, updates)).length;
  const counts = {
    all: plugins.length,
    ui: countFor("ui"),
    pinned: countFor("pinned"),
    running: countFor("running"),
    updates: countFor("updates"),
  };
  const visible = plugins
    .filter((p) => matchesFilter(p, filter, updates))
    .filter((p) => !tokens.length || tokens.every((tok) => pluginHaystack(p).includes(tok)))
    .sort((a, b) => comparePlugins(a, b, sortMode));

  const selected = selectedId ? plugins.find((p) => p.id === selectedId) || null : null;
  const selectedTabs = selected ? [
    "overview",
    ...(((selected.runtime && selected.runtime.mode !== "none") || (selected.actions || []).some((a) => a && a.name) || (selected.triggers || []).some((t) => t && t.action)) ? ["invoke"] : []),
    ...(selected.config_schema ? ["config"] : []),
    "logs",
  ] : [];
  const activeTab = selectedTabs.includes(detailTab) ? detailTab : "overview";
  const updateCount = counts.updates;
  const hasActiveQuery = !!query.trim() || filter !== "all";

  const clearFilters = () => {
    setQuery("");
    setFilter("all");
  };

  return (
    <div
      className={embedded ? "page-embedded plug-page" : "page plug-page"}
      onDragEnter={onDragEnter}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      {dragging && typeof document !== "undefined" && createPortal(
        <div className="plug-drop-mask" aria-hidden="true">
          <div className="plug-drop-card">
            <Icon name="upload" size={30} />
            <b>松开以安装插件</b>
            <span>支持 .wtp 插件包（同 ID 自动升级）</span>
          </div>
        </div>,
        document.body,
      )}

      <div className="plug-shell">
        <header className="plug-head">
          <div className="plug-head-main">
            <h1 className="plug-title">
              <span className="plug-title-ic" aria-hidden="true"><Icon name="package" size={19} /></span>
              插件中心
            </h1>
            <p className="plug-sub">
              以鲸语为底座的独立应用：可带自己的界面、后台进程与数据库，并随时在标签中调用鲸语对话、AI 与工具。
            </p>
          </div>
          <div className="plug-stats" role="group" aria-label="插件概览">
            {STATS.map((s) => (
              <button
                key={s.id}
                type="button"
                className={`plug-stat${filter === s.id ? " is-on" : ""}`}
                data-tone={s.tone}
                aria-pressed={filter === s.id}
                onClick={() => setFilter(s.id)}
                title={`只看${s.label}的插件`}
              >
                <span className="plug-stat-num">{counts[s.id] || 0}</span>
                <span className="plug-stat-label">{s.label}</span>
              </button>
            ))}
          </div>
        </header>

        <div className="plug-toolbar">
          <div className="plug-search">
            <Icon name="search" size={17} />
            <input
              ref={searchRef}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索插件名称、功能、命令或作者…"
              aria-label="搜索插件"
            />
            {query ? (
              <button
                type="button"
                className="plug-search-clear"
                onClick={() => { setQuery(""); if (searchRef.current) searchRef.current.focus(); }}
                title="清除搜索"
                aria-label="清除搜索"
              >
                <Icon name="x" size={13} />
              </button>
            ) : (
              <kbd className="plug-kbd" title="按 / 快速搜索">/</kbd>
            )}
          </div>
          <div className="plug-toolbar-actions">
            <input
              ref={fileRef}
              type="file"
              accept=".wtp,application/zip,application/octet-stream"
              style={{ display: "none" }}
              onChange={(e) => { installFile(e.target.files && e.target.files[0]); e.target.value = ""; }}
            />
            <button
              type="button"
              className="plug-btn plug-btn-primary"
              disabled={!!busy}
              onClick={() => fileRef.current && fileRef.current.click()}
              title="安装插件（.wtp 分享包）"
            >
              {busy === "install" ? <span className="plug-spin" aria-hidden="true" /> : <Icon name="plus" size={15} />}
              安装插件
            </button>
            <button type="button" className="plug-btn" disabled={!!busy} onClick={() => checkUpdates()}>
              <Icon name="downloadCloud" size={15} />
              {busy === "check_updates" ? "检查中…" : "检查更新"}
              {updateCount > 0 && <span className="plug-btn-badge">{updateCount}</span>}
            </button>
            <button
              type="button"
              className="plug-btn plug-btn-icon"
              disabled={!!busy}
              onClick={() => load()}
              title="刷新插件列表"
              aria-label="刷新插件列表"
            >
              <Icon name="refresh" size={15} />
            </button>
            <button
              type="button"
              className={`plug-btn${showSource ? " is-on" : ""}`}
              onClick={() => setShowSource((s) => !s)}
              aria-expanded={showSource}
            >
              <Icon name="settings" size={15} /> 更新源
            </button>
          </div>
        </div>

        {showSource && (
          <section className="plug-source" aria-label="更新源设置">
            <div className="plug-source-head">
              <b>更新源设置</b>
              <span>留空使用内置默认索引；配置公钥后，索引与安装包都必须通过签名校验。</span>
            </div>
            <div className="plug-source-grid">
              <label className="plug-field">
                <span>插件索引地址</span>
                <input
                  className="set-select"
                  value={indexUrl}
                  onChange={(e) => setIndexUrl(e.target.value)}
                  placeholder="插件索引地址（留空使用内置默认索引）"
                  aria-label="插件索引地址"
                />
              </label>
              <label className="plug-field">
                <span>索引 / 包验签公钥（可选）</span>
                <input
                  className="set-select"
                  value={indexKey}
                  onChange={(e) => setIndexKey(e.target.value)}
                  placeholder="索引/包验签公钥（可选，base64 或 PEM）"
                  aria-label="插件索引公钥"
                />
              </label>
            </div>
            <div className="plug-source-foot">
              <button type="button" className="plug-btn plug-btn-primary-soft" disabled={!!busy} onClick={() => saveSource()}>
                <Icon name="save" size={14} /> 保存更新源
              </button>
            </div>
          </section>
        )}

        {err && (
          <div className="plug-alert" role="alert">
            <Icon name="warning" size={16} />
            <span>{err}</span>
            <button type="button" onClick={() => setErr("")} title="关闭错误提示" aria-label="关闭错误提示">
              <Icon name="x" size={13} />
            </button>
          </div>
        )}

        {data && plugins.length > 0 && (
          <div className="plug-filterbar">
            <div className="plug-filters" role="group" aria-label="筛选插件">
              {FILTERS
                .filter((f) => !f.optional || countFor(f.id) > 0 || filter === f.id)
                .map((f) => {
                  const n = countFor(f.id);
                  return (
                    <button
                      key={f.id}
                      type="button"
                      className={`plug-filter${filter === f.id ? " is-on" : ""}${f.id === "updates" && n > 0 ? " has-alert" : ""}`}
                      aria-pressed={filter === f.id}
                      onClick={() => setFilter(f.id)}
                    >
                      <Icon name={f.icon} size={13} /> {f.label}
                      <span className="plug-filter-count">{n}</span>
                    </button>
                  );
                })}
            </div>
            <label className="plug-sort">
              <span>排序</span>
              <select value={sortMode} onChange={(e) => setSortMode(e.target.value)} aria-label="插件排序方式">
                <option value="smart">默认排序</option>
                <option value="name">名称 A–Z</option>
              </select>
            </label>
          </div>
        )}

        {!data && !err && (
          <div className="plug-grid" aria-label="正在加载插件" aria-busy="true">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="plug-card plug-skel">
                <div className="plug-skel-row">
                  <span className="plug-skel-ic" />
                  <div className="plug-skel-lines"><span /><span /></div>
                </div>
                <span className="plug-skel-p" />
                <span className="plug-skel-p short" />
                <div className="plug-skel-foot"><span /><span /></div>
              </div>
            ))}
          </div>
        )}

        {data && plugins.length === 0 && (
          <section className="plug-empty">
            <div className="plug-empty-ic"><Icon name="package" size={30} /></div>
            <h2>还没有安装插件</h2>
            <p>插件是长在鲸语里的独立小应用：可以有界面、后台进程和自己的数据，并随时调用鲸语对话、AI 与工具。</p>
            <div className="plug-empty-actions">
              <button
                type="button"
                className="plug-btn plug-btn-primary plug-btn-lg"
                disabled={!!busy}
                onClick={() => fileRef.current && fileRef.current.click()}
              >
                <Icon name="upload" size={15} /> 安装 .wtp 插件包
              </button>
            </div>
            <div className="plug-guide">
              <div className="plug-guide-item">
                <span className="plug-guide-n">1</span>
                <div>
                  <b>上传分享包</b>
                  <span>选择或拖入 <code>.wtp</code> 文件，同 ID 自动升级。</span>
                </div>
              </div>
              <div className="plug-guide-item">
                <span className="plug-guide-n">2</span>
                <div>
                  <b>对鲸语许愿</b>
                  <span>在对话里说「帮我做一个 XX 插件」，AI 会生成并安装。</span>
                </div>
              </div>
              <div className="plug-guide-item">
                <span className="plug-guide-n">3</span>
                <div>
                  <b>从命令行创建</b>
                  <code>python plugin_system.py scaffold my_plugin</code>
                </div>
              </div>
            </div>
          </section>
        )}

        {data && plugins.length > 0 && visible.length === 0 && (
          <div className="plug-empty plug-empty-sm">
            <div className="plug-empty-ic"><Icon name="search" size={25} /></div>
            <h2>没有找到匹配的插件</h2>
            <p>{query.trim() ? `没有与「${query.trim()}」匹配的结果。` : "当前筛选条件下没有插件。"}</p>
            <div className="plug-empty-actions">
              <button type="button" className="plug-btn" onClick={clearFilters}>
                <Icon name="rotate" size={14} /> 清除搜索与筛选
              </button>
            </div>
          </div>
        )}

        {data && visible.length > 0 && (
          <div className="plug-grid">
            {visible.map((p) => (
              <PluginCard
                key={p.id}
                p={p}
                update={updates[p.id] || null}
                busy={busy}
                selected={selectedId === p.id}
                onOpen={openDetail}
                onOpenApp={onOpenApp}
                onUpdate={updatePlugin}
              />
            ))}
          </div>
        )}

        {hasActiveQuery && visible.length > 0 && (
          <div className="plug-result-note">
            <span>找到 {visible.length} 个插件{query.trim() ? `（关键词：${query.trim()}）` : ""}</span>
            <button type="button" className="plug-link" onClick={clearFilters}>清除筛选</button>
          </div>
        )}

        <details className="plug-about">
          <summary><Icon name="info" size={14} /> 插件协议与开发说明</summary>
          <p>
            插件协议 <code>whaletalk.plugin/1</code>：manifest（plugin.json）+ 独立子进程入口 + 可选独立界面（<code>ui.entry</code> 静态页或 <code>ui.url</code> 网页应用）；
            点击「打开界面」后，插件会作为独立标签常驻，切换不打断对话与其它插件。也可以直接在对话里许愿：「帮我做一个 XX 插件」由 AI 生成并安装。开发见 <code>docs/插件系统.md</code>。
          </p>
        </details>
      </div>

      {selected && typeof document !== "undefined" && createPortal(
        <PluginDrawer
          p={selected}
          update={updates[selected.id] || null}
          busy={busy}
          tab={activeTab}
          onTab={setDetailTab}
          onClose={closeDetail}
          onOpenApp={onOpenApp}
          onTogglePin={togglePin}
          onAct={act}
          onUpdate={updatePlugin}
          onExport={doExport}
          onUninstall={uninstall}
          callAction={callAction}
          onCallAction={setCallAction}
          callArgs={callArgs}
          onCallArgs={setCallArgs}
          callResult={callResult}
          onRunCall={() => runCall(selected)}
          configText={configText}
          onConfigText={setConfigText}
          onSaveConfig={() => savePluginConfig(selected)}
        />,
        document.body,
      )}

      {tip && <div className="set-saved-tip">{tip}</div>}
    </div>
  );
}
