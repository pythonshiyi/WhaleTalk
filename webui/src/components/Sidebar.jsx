import React from "react";
import { usePoll } from "../usePoll.js";
import { getStatus, getPermissions, savePermissions } from "../api.js";
import { ModeContext } from "../App.jsx";
import { Icon } from "./icons.jsx";
import InboxButton from "./InboxButton.jsx";
import { onSoftRefresh } from "../softRefresh.js";

// 一级入口：会话 / 工作台 / 创作 / 插件中心 / 设置（共五个）。
// 配置与系统管理类（接入通道、权限、可选能力、工具与能力）统一收进设置；
// 任务记录收进工作台；角色、指令库、直播收进创作。
const NAV_ITEMS = [
  { id: "chat", label: "会话", icon: "message" },
  { id: "workbench", label: "工作台", icon: "layout" },
  { id: "create", label: "创作", icon: "sparkles" },
  { id: "plugins", label: "插件中心", icon: "package" },
  { id: "settings", label: "设置", icon: "settings" },
];

export default function Sidebar({
  page, onPage, onNavigate, runningCount = 0, collapsed = false, onToggleCollapse,
  pinnedPlugins = [], activePluginId = null, onOpenPlugin = null, onUnpinPlugin = null,
  onRefresh = null, refreshing = false,
}) {
  const { mode, switchMode } = React.useContext(ModeContext);
  const [status, setStatus] = React.useState(null);
  const [statusErr, setStatusErr] = React.useState(false);
  // 体验：首次启动尚未连上时显示「连接中」而不是「未连接」；只有曾经连上过、之后断线才提示「未连接」。
  const everConnected = React.useRef(false);
  // 安全状态速览 popover（谨慎模式 / 黑名单 / 审批动作；可直接切换谨慎模式）
  const [secOpen, setSecOpen] = React.useState(false);
  const [perms, setPerms] = React.useState(null);
  const [secBusy, setSecBusy] = React.useState(false);
  const secRef = React.useRef(null);

  // 侧栏状态 10s 轮询：页面不可见时暂停（usePoll 统一处理可见性与定时器清理）
  const loadStatus = React.useCallback(async () => {
    try {
      const s = await getStatus();
      setStatus(s);
      setStatusErr(false);
      everConnected.current = true;
    } catch {
      setStatusErr(everConnected.current);
    }
  }, []);
  usePoll(loadStatus, 10000);
  React.useEffect(() => onSoftRefresh(() => { loadStatus(); }), [loadStatus]);

  React.useEffect(() => {
    if (!secOpen) return undefined;
    let alive = true;
    getPermissions().then((d) => { if (alive && d) setPerms(d); }).catch(() => {});
    const onDoc = (e) => { if (secRef.current && !secRef.current.contains(e.target)) setSecOpen(false); };
    const onKey = (e) => { if (e.key === "Escape") setSecOpen(false); };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      alive = false;
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [secOpen]);

  const toggleCautious = async () => {
    if (!perms || secBusy) return;
    setSecBusy(true);
    try {
      const next = !perms.cautious_mode;
      const d = await savePermissions({ cautious_mode: next }).catch(() => null);
      if (d && d.ok) {
        const fresh = await getPermissions().catch(() => null);
        setPerms(fresh || { ...perms, cautious_mode: next });
        loadStatus();
      }
    } catch (e) { /* 忽略：保持当前显示 */ }
    setSecBusy(false);
  };

  const isTaskMode = mode === "task";
  const cautiousOn = !!(perms ? perms.cautious_mode : (status && status.cautious_mode));

  return (
    <nav className={`sidebar ${collapsed ? "sidebar-collapsed" : ""}`} aria-label="主导航">
      <div className="sb-inner">
        <div className="sb-top">
          <div className="sb-logo" title="鲸语 WhaleTalk" aria-hidden="true">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="var(--brand-strong)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M3 12c1.5-4 4-6 7-6 3.5 0 5.5 2 9 2 1.6 0 2.8-.6 4-1.5-1 3-3 4.5-5 4.8.6 1.4.9 2.9.9 4.5 0 .8-.1 1.6-.3 2.3-1-.4-1.8-1-2.2-1.8-.9 1-2.4 1.7-4.2 1.7s-3.3-.7-4.2-1.7c-.4.8-1.2 1.4-2.2 1.8A11 11 0 015 15c0-1.6.3-3.1.9-4.5C4.7 10.2 3.3 8.7 3 12z" />
            </svg>
          </div>
          <button
            type="button"
            className="sb-collapse"
            title={collapsed ? "展开导航栏 (Ctrl+B)" : "收起导航栏 (Ctrl+B)"}
            aria-label={collapsed ? "展开导航栏" : "收起导航栏"}
            aria-expanded={!collapsed}
            onClick={() => onToggleCollapse && onToggleCollapse()}
          >{collapsed ? "›" : "‹"}</button>
        </div>

        <div className="sb-items">
          {NAV_ITEMS.map((n) => {
            const on = page === n.id && !activePluginId;
            const navBtn = (
              <button
                type="button"
                className={`sb-item ${on ? "sb-item-on" : ""}`}
                title={n.label}
                aria-label={n.label}
                aria-current={on ? "page" : undefined}
                onClick={() => onPage(n.id)}
              >
                <Icon name={n.icon} size={20} />
                <span className="sb-item-label">{n.label}</span>
                {n.id === "chat" && runningCount > 0 && (
                  <span className="sb-item-busy" title={`${runningCount} 个后台任务正在生成`} aria-label="后台任务运行中" />
                )}
              </button>
            );
            if (n.id !== "plugins") return <React.Fragment key={n.id}>{navBtn}</React.Fragment>;
            return (
              <React.Fragment key={n.id}>
                {navBtn}
                {pinnedPlugins.map((p) => {
                  const label = (p.ui && p.ui.title) || p.name || p.id;
                  const onPin = activePluginId === p.id;
                  const iconName = (p.ui && p.ui.icon) || "puzzle";
                  return (
                    <div key={p.id} className={`sb-pin-item ${onPin ? "sb-pin-on" : ""}`}>
                      <button
                        type="button"
                        className={`sb-item sb-item-plugin ${onPin ? "sb-item-on" : ""}`}
                        title={`${label}（已固定到左侧栏）`}
                        aria-label={label}
                        aria-current={onPin ? "page" : undefined}
                        onClick={() => onOpenPlugin && onOpenPlugin(p)}
                      >
                        <Icon name={iconName === "edit" ? "pencil" : iconName} fallback="puzzle" size={19} />
                        <span className="sb-item-label">{label}</span>
                      </button>
                      <button
                        type="button"
                        className="sb-pin-unpin"
                        title={`取消固定 ${label}`}
                        aria-label={`取消固定 ${label}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (onUnpinPlugin) onUnpinPlugin(p);
                        }}
                      ><Icon name="pin" size={11} /></button>
                    </div>
                  );
                })}
              </React.Fragment>
            );
          })}
        </div>

        <div className="sb-bottom">
          <InboxButton onNavigate={onNavigate} />
          {secOpen && (
            <div ref={secRef} className="sb-sec-pop" role="dialog" aria-label="安全状态速览">
              <div className="sb-sec-title">安全状态</div>
              <div className="sb-sec-row">
                <span>谨慎模式</span>
                <b className={cautiousOn ? "warn-text" : "ok-text"}>
                  {perms ? (perms.cautious_mode ? "已开启 · 高危工具逐项确认" : "未开启 · 任务模式零审批") : "读取中…"}
                </b>
              </div>
              <div className="sb-sec-row">
                <span>黑名单</span>
                <b>{perms ? `${(perms.shell_blocklist || []).length} 命令 · ${(perms.blocked_dirs || []).length} 目录 · ${(perms.network_blocklist || []).length} 主机` : "…"}</b>
              </div>
              <div className="sb-sec-row">
                <span>审批动作</span>
                <b>{perms ? `${(perms.approval_actions || []).length} 项` : "…"}</b>
              </div>
              <div className="sb-sec-actions">
                {perms && (
                  <button className="confirm-btn" disabled={secBusy} onClick={toggleCautious}>
                    {perms.cautious_mode ? "关闭谨慎模式" : "开启谨慎模式"}
                  </button>
                )}
                <button
                  className="msg-op"
                  onClick={() => {
                    setSecOpen(false);
                    if (onNavigate) onNavigate({ page: "settings", settingsTab: "notice" });
                  }}
                >打开安全与权限 →</button>
              </div>
            </div>
          )}
          <button
            type="button"
            className={`sb-mode-chip ${isTaskMode ? "is-task" : "is-dialog"}`}
            title={`当前：${isTaskMode ? "任务模式（全部工具自动可用）" : "对话模式（纯问答）"} · 点击切换`}
            aria-label={`当前${isTaskMode ? "任务" : "对话"}模式，点击切换`}
            onClick={() => switchMode && switchMode(isTaskMode ? "dialog" : "task")}
          >
            <span className={`sb-mode-dot ${isTaskMode ? "task" : "dialog"}`} aria-hidden="true" />
            <span className="sb-status-sub">{isTaskMode ? "任务模式" : "对话模式"}</span>
          </button>
          <div className="sb-foot-row">
            {onRefresh && (
              <button
                type="button"
                className={`sb-icon-btn ${refreshing ? "is-spinning" : ""}`}
                title="应用内刷新（Ctrl+R / F5）· 保持当前页面、任务与插件，不重置界面"
                aria-label="应用内刷新"
                disabled={refreshing}
                onClick={onRefresh}
              ><Icon name="refresh" size={16} /></button>
            )}
            <button
              type="button"
              className={`sb-icon-btn ${secOpen ? "is-on" : ""}`}
              title={cautiousOn ? "谨慎模式已开启 · 点击查看安全状态" : "安全状态速览（谨慎模式 / 黑名单 / 审批动作）"}
              aria-label="安全状态速览"
              aria-expanded={secOpen}
              onClick={() => setSecOpen((v) => !v)}
            ><Icon name="shield" size={16} /></button>
            <button
              type="button"
              className="sb-icon-btn"
              title={`当前模型：${status ? status.model : statusErr ? "未连接" : "连接中"} · 打开设置`}
              aria-label="打开设置"
              onClick={() => onPage("settings")}
            ><Icon name="settings" size={16} /></button>
          </div>
        </div>
      </div>
    </nav>
  );
}
