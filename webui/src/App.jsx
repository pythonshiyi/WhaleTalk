import React, { lazy, Suspense } from "react";
import { flushSync } from "react-dom";
import Sidebar from "./components/Sidebar.jsx";
import FirstRunPage from "./components/FirstRunPage.jsx";
import ChatPage, { BackendBanner } from "./components/ChatPage.jsx";
import ShortcutsHelp from "./components/ShortcutsHelp.jsx";
import { applyAccent, getAccentId } from "./accent.js";
import DepsBanner from "./components/DepsBanner.jsx";
import InstallBanner from "./components/InstallBanner.jsx";
import CommandPalette from "./components/CommandPalette.jsx";
import PluginAppFrame from "./components/PluginAppFrame.jsx";
import { setEditorTarget, sendChatFromEditor, queuePluginCommand } from "./editorBridge.js";
import { Icon } from "./components/icons.jsx";
import { useOverlayExclusive } from "./overlayBus.js";
import { usePoll } from "./usePoll.js";
import { FlashProvider, ToastProvider, FlashContext, ToastContext } from "./components/FlashToast.jsx";
import DialogHost from "./components/DialogHost.jsx";
import { emitSoftRefresh, onSoftRefresh } from "./softRefresh.js";
import { loadUiSession, saveUiSession } from "./uiSession.js";
import * as api from "./api.js";

import { silentWarn } from "./quiet.js";

// ── M2 按页懒加载：除首屏 Chat 外，其余页面按需加载（砍首屏主 chunk）──
// 每页切成独立 chunk，进入时才 fetch。chat 保持同步渲染（首屏体验）。
const LazyPages = {
  workbench: lazy(() => import("./components/WorkbenchPage.jsx")),
  create: lazy(() => import("./components/CreatePage.jsx")),
  plugins: lazy(() => import("./components/PluginsPage.jsx")),
  settings: lazy(() => import("./components/SettingsPage.jsx")),
};
const PageFallback = () => (
  <div className="page-fallback">
    <span className="page-loading-dot" aria-hidden="true" /> 加载中…
  </div>
);

export const ThemeContext = React.createContext({ theme: "paperwhite", setTheme: () => {} });
export const ModeContext = React.createContext({ mode: "task", setMode: () => {}, switchMode: () => {} });
export const DisplayContext = React.createContext({ density: "comfort", setDensity: () => {}, fontSize: 14, setFontSize: () => {} });

const THEME_KEY = "whaletalk.theme";
const DENSITY_KEY = "whaletalk.density";
const FONT_KEY = "whaletalk.fontsize";

// 全局错误边界：页面崩溃显示错误而非白屏
class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error) {
    return { error };
  }
  componentDidCatch(error, info) {
    console.error("页面渲染错误:", error, info);
  }
  render() {
    if (this.state.error) {
      return (
        <div className="page" style={{ padding: 32 }}>
          <div className="page-head">
            <h1>⚠️ 页面出错了</h1>
            <p>请把下面的错误信息发给开发者：</p>
          </div>
          <pre style={{ background: "var(--bg-2)", padding: 16, borderRadius: 12, color: "var(--danger)", userSelect: "text", overflow: "auto" }}>
            {String(this.state.error && (this.state.error.message || this.state.error))}
          </pre>
          <button className="confirm-btn confirm-primary" style={{ marginTop: 16 }} onClick={() => this.setState({ error: null })}>
            重试
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

function SoftRefreshHost() {
  const { flash } = React.useContext(FlashContext);
  const { toast } = React.useContext(ToastContext);
  React.useEffect(() => onSoftRefresh(() => {
    try { flash && flash("已刷新界面", 1100); } catch { /* ignore */ }
    try { toast && toast("应用内刷新完成 · 当前页面、任务与插件保持运行", 1800); } catch { /* ignore */ }
  }), [flash, toast]);
  return null;
}

export default function App() {
  const bootUiRef = React.useRef(null);
  if (!bootUiRef.current) bootUiRef.current = loadUiSession();
  const bootUi = bootUiRef.current;
  const [page, setPage] = React.useState(() => bootUi.page || "chat");
  const [theme, setTheme] = React.useState(() => {
    try {
      return localStorage.getItem(THEME_KEY) || "paperwhite";
    } catch {
      return "paperwhite";
    }
  });
  const [density, setDensity] = React.useState(() => {
    try {
      return localStorage.getItem(DENSITY_KEY) || "comfort";
    } catch {
      return "comfort";
    }
  });
  const [fontSize, setFontSize] = React.useState(() => {
    try {
      return Number(localStorage.getItem(FONT_KEY)) || 14;
    } catch {
      return 14;
    }
  });
  // 默认任务模式（无限权限，黑名单主导），启动后从后端读真实模式覆盖
  const [mode, setMode] = React.useState("task");
  // 纯净对话总开关：对话页 header 与设置页双入口共享同一状态（localStorage 持久化）
  const [quietMode, setQuietMode] = React.useState(() => {
    try {
      return localStorage.getItem("whaletalk.quietMode") === "1";
    } catch {
      return false;
    }
  });
  const toggleQuiet = React.useCallback(() => {
    // 副作用（localStorage）移出 setState updater：StrictMode 下 updater 可能双调，保持纯函数
    setQuietMode((v) => !v);
  }, []);
  // 持久化跟随 state：仅在值真正变化时写一次
  React.useEffect(() => {
    try {
      localStorage.setItem("whaletalk.quietMode", quietMode ? "1" : "");
    } catch (e) { silentWarn(e, "App"); }
  }, [quietMode]);
  // 首次启动引导：true 渲染全屏依赖安装向导，装完才进入主界面
  const [firstRun, setFirstRun] = React.useState(null);
  // 指令库/工作台「应用」→ 把指令内容带进会话输入框（试跑用）
  const [applyPrompt, setApplyPrompt] = React.useState(null);
  // 工作台「最近会话」→ 直达对应会话
  const [openSessionId, setOpenSessionId] = React.useState(null);
  // 角色页「开始对话」→ 切到该角色并新开会话
  const [openPersonaId, setOpenPersonaId] = React.useState(null);
  // 二级页面标签提到 App 层：设置/工作台跳转时能直达目标标签
  const [createTab, setCreateTab] = React.useState(() => bootUi.createTab || "personas");
  const [settingsTab, setSettingsTab] = React.useState(() => bootUi.settingsTab || "model");
  // 设置页目标字段（如 "api_key"）：从未配置提示/首启向导跳转后聚焦并高亮
  const [settingsFocus, setSettingsFocus] = React.useState(null);
  const [workbenchTab, setWorkbenchTab] = React.useState(() => bootUi.workbenchTab || "overview");
  const [abilitiesQuery, setAbilitiesQuery] = React.useState("");
  const [assetPath, setAssetPath] = React.useState("");
  // 插件工作标签：所有打开过的插件界面都常驻挂载；activePluginTab=null 时展示基础页面
  // （如会话），切换标签只切显隐，不卸载 ChatPage 也不卸载任何插件 iframe。
  const [pluginTabs, setPluginTabs] = React.useState([]);
  const [activePluginTab, setActivePluginTab] = React.useState(null);
  const pluginTabsRef = React.useRef(pluginTabs);
  pluginTabsRef.current = pluginTabs;
  // 插件底座：固定到左侧栏的插件（pinned 持久化在后端 plugins_state.json）
  const [installedPlugins, setInstalledPlugins] = React.useState([]);
  const loadInstalledPlugins = React.useCallback(async () => {
    try {
      const d = await api.getPlugins();
      if (d && Array.isArray(d.plugins)) setInstalledPlugins(d.plugins);
    } catch (e) { silentWarn(e, "App"); }
  }, []);
  React.useEffect(() => { loadInstalledPlugins(); }, [loadInstalledPlugins]);
  usePoll(loadInstalledPlugins, 15000);
  // 恢复本标签页上次打开的插件工作标签（浏览器刷新后无需重新打开插件）
  const tabsRestoredRef = React.useRef(false);
  React.useEffect(() => {
    if (tabsRestoredRef.current) return;
    if (!bootUi.pluginTabs.length && !bootUi.activePluginTab) { tabsRestoredRef.current = true; return; }
    if (!installedPlugins.length) return;
    tabsRestoredRef.current = true;
    const tabs = bootUi.pluginTabs
      .map((id) => installedPlugins.find((p) => p && p.id === id && p.enabled !== false && p.ui && p.ui.url))
      .filter(Boolean);
    if (tabs.length) {
      setPluginTabs(tabs);
      if (bootUi.activePluginTab && tabs.some((t) => t.id === bootUi.activePluginTab)) {
        setActivePluginTab(bootUi.activePluginTab);
      }
    }
  }, [installedPlugins, bootUi]);
  // 插件列表刷新后同步已打开标签的元信息（名称/版本/界面地址）
  React.useEffect(() => {
    if (!installedPlugins.length) return;
    setPluginTabs((prev) => {
      let changed = false;
      const next = prev.map((t) => {
        const fresh = installedPlugins.find((p) => p && p.id === t.id);
        if (!fresh || !fresh.ui || !fresh.ui.url) return t;
        const merged = { ...t, ...fresh };
        if (merged.name !== t.name || merged.version !== t.version
          || (merged.ui && merged.ui.url) !== (t.ui && t.ui.url)
          || (merged.ui && merged.ui.title) !== (t.ui && t.ui.title)) {
          changed = true;
          return merged;
        }
        return t;
      });
      return changed ? next : prev;
    });
  }, [installedPlugins]);
  const togglePinnedPlugin = React.useCallback(async (pluginOrId) => {
    const id = typeof pluginOrId === "string" ? pluginOrId : (pluginOrId && pluginOrId.id);
    if (!id) return null;
    const cur = installedPlugins.find((p) => p.id === id);
    const target = (pluginOrId && typeof pluginOrId === "object" && typeof pluginOrId.pinned === "boolean")
      ? !pluginOrId.pinned
      : !(cur && cur.pinned);
    setInstalledPlugins((prev) => prev.map((p) => (
      p.id === id ? { ...p, pinned: target, pinned_at: target ? Date.now() / 1000 : 0 } : p
    )));
    try {
      const r = await api.pluginAction({ plugin_id: id, action: target ? "pin" : "unpin" });
      if (!r || r.ok === false) throw new Error((r && r.error) || "固定操作失败");
      if (r.plugin) {
        setInstalledPlugins((prev) => prev.map((p) => (p.id === id ? { ...p, ...r.plugin } : p)));
      }
      return r;
    } catch (e) {
      await loadInstalledPlugins();
      throw e;
    }
  }, [installedPlugins, loadInstalledPlugins]);
  const pinnedPlugins = React.useMemo(() => (
    installedPlugins
      .filter((p) => p && p.pinned && p.enabled && p.valid && p.ui && p.ui.url)
      .sort((a, b) => (Number(b.pinned_at) || 0) - (Number(a.pinned_at) || 0))
  ), [installedPlugins]);
  const [cmdOpen, setCmdOpen] = React.useState(false);
  // 体验：全局命令面板与会话页的浮层互斥，避免遮罩叠加后点击无响应
  useOverlayExclusive("global-cmd", cmdOpen, () => setCmdOpen(false));
  const [runningJobs, setRunningJobs] = React.useState([]);
  const [shortcutsOpen, setShortcutsOpen] = React.useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = React.useState(() => {
    try { return localStorage.getItem("whaletalk.sidebar.collapsed") === "1"; } catch { return false; }
  });
  React.useEffect(() => {
    try { localStorage.setItem("whaletalk.sidebar.collapsed", sidebarCollapsed ? "1" : "0"); } catch (e) { silentWarn(e, "App"); }
  }, [sidebarCollapsed]);
  // 界面会话态持久化：当前页面 / 已打开插件标签 / 二级页签，供浏览器刷新后恢复
  React.useEffect(() => {
    saveUiSession({
      page,
      activePluginTab,
      pluginTabs: pluginTabs.map((p) => p && p.id).filter(Boolean),
      workbenchTab,
      createTab,
      settingsTab,
    });
  }, [page, activePluginTab, pluginTabs, workbenchTab, createTab, settingsTab]);

  React.useEffect(() => {
    // 主题：支持 "auto" 跟随系统浅色/深色；其它值直接对应 data-theme
    const resolve = () => {
      if (theme !== "auto") return theme;
      try {
        const light = typeof window.matchMedia === "function"
          && window.matchMedia("(prefers-color-scheme: light)").matches;
        return light ? "arctic" : "starfield";
      } catch (e) { return "paperwhite"; }
    };
    document.documentElement.setAttribute("data-theme", resolve());
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch (e) { silentWarn(e, "App"); }
    if (theme !== "auto" || typeof window.matchMedia !== "function") return undefined;
    const mq = window.matchMedia("(prefers-color-scheme: light)");
    const onMq = () => document.documentElement.setAttribute("data-theme", resolve());
    if (mq.addEventListener) mq.addEventListener("change", onMq);
    else if (mq.addListener) mq.addListener(onMq);
    return () => {
      if (mq.removeEventListener) mq.removeEventListener("change", onMq);
      else if (mq.removeListener) mq.removeListener(onMq);
    };
  }, [theme]);

  // 自定义强调色：首次挂载应用已保存色板；设置页改色通过 window 事件即时生效（无需刷新）
  React.useEffect(() => {
    applyAccent(getAccentId());
    const onAccent = (e) => applyAccent((e && e.detail) || getAccentId());
    window.addEventListener("whaletalk:accent", onAccent);
    return () => window.removeEventListener("whaletalk:accent", onAccent);
  }, []);

  // PWA：捕获 beforeinstallprompt（设置页「安装到桌面」按钮按需触发；不支持的环境按钮隐藏）
  React.useEffect(() => {
    const onPrompt = (e) => {
      e.preventDefault();
      try { window.__wtInstallPrompt = e; } catch (err) { /* ignore */ }
    };
    window.addEventListener("beforeinstallprompt", onPrompt);
    return () => window.removeEventListener("beforeinstallprompt", onPrompt);
  }, []);

  React.useEffect(() => {
    try {
      localStorage.setItem(DENSITY_KEY, density);
    } catch (e) { silentWarn(e, "App"); }
  }, [density]);

  React.useEffect(() => {
    try {
      localStorage.setItem(FONT_KEY, String(fontSize));
    } catch (e) { silentWarn(e, "App"); }
  }, [fontSize]);

  React.useEffect(() => {
    // 启动时读取真实模式（config.json full_auto / pure_chat）
    let alive = true;
    (async () => {
      try {
        const s = await api.getStatus();
        if (alive && s && s.mode) setMode(s.mode);
      } catch (e) { silentWarn(e, "App"); }
    })();
    return () => {
      alive = false;
    };
  }, []);

  React.useEffect(() => {
    // 首次启动检测：后端返回 first_run=true 时渲染全屏依赖安装向导。
    // 后端暂未就绪（硬依赖安装中）→ 每 2s 重试，就绪后自动进入正确页面。
    let alive = true;
    let tries = 0;
    let timer = null;
    const check = async () => {
      if (!alive) return;
      try {
        const d = await api.getFirstRun();
        if (alive) setFirstRun(!!(d && d.first_run));
      } catch {
        if (!alive) return;
        tries += 1;
        if (tries < 30) timer = setTimeout(check, 2000);
        else setFirstRun(false); // 后端长时间不可用：进主界面由 BackendBanner 提示
      }
    };
    check();
    return () => {
      alive = false;
      clearTimeout(timer); // 卸载时停掉重试链，避免悬挂定时器
    };
  }, []);

  const switchMode = async (m) => {
    setMode(m);
    try {
      await api.setMode(m);
    } catch (e) { silentWarn(e, "App"); }
  };

  // 页面切换：优先使用 View Transitions API（平滑的旧页淡出 + 新页上浮），
  // 不支持 / 用户偏好减少动效时直接切页；懒加载页面在空闲时预取，避免过渡中卡在 Suspense。
  const pageRef = React.useRef(page);
  pageRef.current = page;
  const runPageChange = React.useCallback((next, before) => {
    if (!next) {
      if (typeof before === "function") before();
      return;
    }
    const apply = () => {
      if (typeof before === "function") before();
      setPage(next);
    };
    if (next === pageRef.current) { apply(); return; }
    const reduce = typeof window !== "undefined" && typeof window.matchMedia === "function"
      && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (typeof document === "undefined" || typeof document.startViewTransition !== "function" || reduce) {
      apply();
      return;
    }
    try {
      document.startViewTransition(() => {
        flushSync(() => {
          if (typeof before === "function") before();
          setPage(next);
        });
      });
    } catch (e) {
      silentWarn(e, "App");
      apply();
    }
  }, []);
  const openPluginApp = React.useCallback((plugin) => {
    if (!plugin || !plugin.id || !plugin.ui || !plugin.ui.url) return;
    setPluginTabs((prev) => {
      const exists = prev.some((t) => t.id === plugin.id);
      return exists
        ? prev.map((t) => (t.id === plugin.id ? { ...t, ...plugin } : t))
        : [...prev, plugin];
    });
    setActivePluginTab(plugin.id);
  }, []);
  const openChatTab = React.useCallback(() => {
    setActivePluginTab(null);
    runPageChange("chat");
  }, [runPageChange]);
  const closePluginTab = React.useCallback((id) => {
    const prev = pluginTabsRef.current;
    const idx = prev.findIndex((t) => t.id === id);
    const next = prev.filter((t) => t.id !== id);
    setPluginTabs(next);
    setActivePluginTab((cur) => {
      if (cur !== id) return cur;
      if (!next.length) return null;
      return next[Math.min(Math.max(idx, 0), next.length - 1)].id;
    });
  }, []);
  const goPage = React.useCallback((next) => {
    setActivePluginTab(null);
    runPageChange(next);
  }, [runPageChange]);

  // 编辑器插件 → 鲸语主对话：切换到会话标签，登记写回目标，并在真实会话里发送文章任务消息
  React.useEffect(() => {
    const onEditorToChat = (e) => {
      const d = (e && e.detail) || {};
      if (!d.message) return;
      setEditorTarget({ pluginId: d.pluginId || "wechat_pub", articleId: d.article_id || "", title: d.title || "" });
      openChatTab();
      const target = d.target === "current" ? "current" : "new";
      let tries = 0;
      const trySend = () => {
        tries += 1;
        const ok = sendChatFromEditor(String(d.message), { target });
        if (!ok && tries < 25) setTimeout(trySend, 120);
      };
      setTimeout(trySend, 80);
    };
    window.addEventListener("whaletalk:editor-to-chat", onEditorToChat);
    return () => window.removeEventListener("whaletalk:editor-to-chat", onEditorToChat);
  }, [openChatTab]);

  // 主对话「插入到编辑器」成功 → 切换到对应插件标签并转发 article_updated（未挂载时排队到 iframe 就绪）
  React.useEffect(() => {
    const onEditorInsert = (e) => {
      const d = (e && e.detail) || {};
      const pid = String(d.pluginId || "wechat_pub");
      const payload = d.payload || {};
      const tabs = pluginTabsRef.current || [];
      if (tabs.some((t) => t.id === pid)) {
        window.dispatchEvent(new CustomEvent("whaletalk:plugin-command", {
          detail: { pluginId: pid, command: "article_updated", payload },
        }));
        setActivePluginTab(pid);
        return;
      }
      queuePluginCommand(pid, "article_updated", payload);
      const plugin = installedPlugins.find((p) => p && p.id === pid && p.ui && p.ui.url);
      if (plugin) openPluginApp(plugin);
    };
    window.addEventListener("whaletalk:editor-insert", onEditorInsert);
    return () => window.removeEventListener("whaletalk:editor-insert", onEditorInsert);
  }, [installedPlugins, openPluginApp]);

  React.useEffect(() => {
    const warm = () => {
      try {
        import("./components/Pages.jsx").catch(() => {});
        import("./components/CreatePage.jsx").catch(() => {});
      } catch (e) { silentWarn(e, "App"); }
    };
    if (typeof window === "undefined") return undefined;
    if (typeof window.requestIdleCallback === "function") {
      const id = window.requestIdleCallback(warm, { timeout: 2500 });
      return () => { try { window.cancelIdleCallback(id); } catch (e) { silentWarn(e, "App"); } };
    }
    const t = setTimeout(warm, 1200);
    return () => clearTimeout(t);
  }, []);

  // 全局导航：命令面板 / 待处理收件箱 / 后台任务条共用。
  const navigate = React.useCallback((dest) => {
    if (!dest || typeof dest !== "object") return;
    if (dest.softRefresh) {
      nativeRefreshRef.current?.({ source: "command" });
      return;
    }
    // 兼容旧入口：page=abilities 已收进「设置 → 工具与能力」
    if (dest.page === "abilities") {
      dest = { ...dest, page: "settings", settingsTab: "abilities" };
    }
    const apply = () => {
      if (dest.workbenchTab) setWorkbenchTab(dest.workbenchTab);
      if (dest.createTab) setCreateTab(dest.createTab);
      if (dest.settingsTab) setSettingsTab(dest.settingsTab);
      if (dest.focusField != null) setSettingsFocus(String(dest.focusField));
      if (dest.toolQuery != null) setAbilitiesQuery(String(dest.toolQuery));
      else if (dest.page === "settings" && dest.settingsTab === "abilities") setAbilitiesQuery("");
      if (dest.assetPath != null) setAssetPath(String(dest.assetPath));
      if (dest.sessionId != null) setOpenSessionId(dest.sessionId);
      if (dest.personaId != null) setOpenPersonaId(dest.personaId);
      if (dest.prompt != null) setApplyPrompt(dest.prompt);
      if (dest.newChat) setOpenSessionId("__new__");
      if (dest.theme === "__toggle__") {
        setTheme((t) => (t === "starfield" ? "paperwhite" : "starfield"));
      } else if (dest.theme) {
        setTheme(String(dest.theme));
      }
    };
    if (dest.page) {
      setActivePluginTab(null);
      runPageChange(dest.page, apply);
    } else apply();
  }, [runPageChange]);

  // 会话页「去设置」：可带目标标签/字段（如 {tab:"model", focusField:"api_key"}）
  const goSettings = React.useCallback((opts) => {
    setActivePluginTab(null);
    runPageChange("settings", () => {
      if (opts && typeof opts === "object") {
        if (opts.tab) setSettingsTab(opts.tab);
        if (opts.focusField != null) setSettingsFocus(String(opts.focusField));
      }
    });
  }, [runPageChange]);

  const loadRunningJobs = React.useCallback(async () => {
    try {
      const d = await api.runningJobs();
      setRunningJobs((d && d.jobs) || []);
    } catch (e) { silentWarn(e, "App"); }
  }, []);
  usePoll(loadRunningJobs, 5000);

  // 应用内原生刷新：不重载文档、不卸载页面/插件 iframe、不打断正在运行的任务。
  // 只重新拉取全局数据并通知各页面就地刷新各自的数据，同时保留当前页面与插件标签。
  const [refreshing, setRefreshing] = React.useState(false);
  const refreshingRef = React.useRef(false);
  const refreshTimerRef = React.useRef(null);
  const nativeRefresh = React.useCallback(async (opts = {}) => {
    if (refreshingRef.current) return false;
    refreshingRef.current = true;
    setRefreshing(true);
    try {
      await Promise.allSettled([loadInstalledPlugins(), loadRunningJobs()]);
      emitSoftRefresh({ source: opts.source || "manual" });
      return true;
    } finally {
      clearTimeout(refreshTimerRef.current);
      refreshTimerRef.current = setTimeout(() => {
        refreshingRef.current = false;
        setRefreshing(false);
      }, 650);
    }
  }, [loadInstalledPlugins, loadRunningJobs]);
  const nativeRefreshRef = React.useRef(nativeRefresh);
  nativeRefreshRef.current = nativeRefresh;
  React.useEffect(() => () => clearTimeout(refreshTimerRef.current), []);

  React.useEffect(() => {
    const onKey = (e) => {
      const key = String(e.key || "").toLowerCase();
      // 原生刷新接管：Ctrl/⌘+R 与 F5 走应用内软刷新，保留页面/任务/插件；
      // Shift+F5 / Ctrl+Shift+R 仍留给浏览器硬刷新（需要强制更新静态资源时使用）。
      if ((e.ctrlKey || e.metaKey) && key === "r" && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        nativeRefreshRef.current?.({ source: "shortcut" });
        return;
      }
      if (key === "f5" && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) {
        e.preventDefault();
        nativeRefreshRef.current?.({ source: "f5" });
        return;
      }
      if ((e.ctrlKey || e.metaKey) && key === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
        return;
      }
      if ((e.ctrlKey || e.metaKey) && key === "b") {
        e.preventDefault();
        setSidebarCollapsed((v) => !v);
        return;
      }
      const tag = (e.target && e.target.tagName) || "";
      const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || !!(e.target && e.target.isContentEditable);
      if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey && (e.key === "?" || (e.shiftKey && key === "/"))) {
        e.preventDefault();
        setShortcutsOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // 首次启动：全屏依赖安装向导（装完/跳过 → 刷新进入主界面）
  if (firstRun === null) {
    return (
      <div className="app-boot">
        <div className="app-boot-whale" aria-hidden="true">🐋</div>
        <div className="app-boot-text">正在初始化…</div>
      </div>
    );
  }
  if (firstRun) {
    return (
      <FirstRunPage
        onDone={(prompt) => {
          // 向导最后一步「示例」→ 带入输入框（不禁用后续对话）；不 reload，避免与流式响应竞态
          if (typeof prompt === "string" && prompt.trim()) setApplyPrompt(prompt.trim());
          setFirstRun(false);
        }}
      />
    );
  }

  return (
    <ThemeContext.Provider value={{ theme, setTheme }}>
      <ModeContext.Provider value={{ mode, setMode, switchMode }}>
        <DisplayContext.Provider value={{ density, setDensity, fontSize, setFontSize }}>
          <FlashProvider>
            <ToastProvider>
              <DialogHost />
              <SoftRefreshHost />
              <ShortcutsHelp open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
              <div className="app">
                <Sidebar page={page} onPage={goPage} onNavigate={navigate} runningCount={runningJobs.length}
                  onRefresh={() => nativeRefresh({ source: "sidebar" })} refreshing={refreshing}
                  collapsed={sidebarCollapsed} onToggleCollapse={() => setSidebarCollapsed((v) => !v)}
                  pinnedPlugins={pinnedPlugins} activePluginId={activePluginTab}
                  onOpenPlugin={openPluginApp}
                  onUnpinPlugin={(p) => { togglePinnedPlugin(p).catch((e) => silentWarn(e, "App")); }} />
                <main className="app-main">
                  <BackendBanner />
                  <InstallBanner />
                  {/* 后台任务条只在非会话页显示：会话页已有流式进度/后台横幅，
                      否则每次生成都会顶出一条冗余提示。跨页/刷新后仍能看到后台仍在生成。 */}
                  {page !== "chat" && runningJobs.length > 0 && (
                    <div className="bg-jobs-bar" role="status">
                      <span className="bg-jobs-dot" aria-hidden="true" />
                      <b>{runningJobs.length} 个后台任务正在生成</b>
                      <span className="bg-jobs-meta">
                        {runningJobs[0]?.last_tool ? `当前：${runningJobs[0].last_tool}` : "模型思考中"}
                        {runningJobs[0]?.seconds ? ` · ${Math.round(runningJobs[0].seconds)}s` : ""}
                      </span>
                      {runningJobs[0]?.session_id && (
                        <button className="msg-op" onClick={() => navigate({ page: "chat", sessionId: runningJobs[0].session_id })}>
                          打开会话
                        </button>
                      )}
                      <button className="msg-op" onClick={() => navigate({ page: "workbench", workbenchTab: "tasks" })}>任务记录</button>
                    </div>
                  )}
                  <DepsBanner
                    onGoSettings={() => {
                      try { window.location.hash = "#deps"; } catch (e) { silentWarn(e, "App"); }
                            runPageChange("settings");
                    }}
                  />
                  {/* 工作标签条：只有打开过插件界面后出现；会话 + 所有已打开插件标签并排展示，
                      切换只切换显隐，不卸载任何页面/iframe，对话流式与插件操作都不被打断。 */}
                  {pluginTabs.length > 0 && (
                    <div className="plugin-tabs-bar" role="tablist" aria-label="工作标签">
                      <button
                        type="button"
                        role="tab"
                        aria-selected={!activePluginTab && page === "chat"}
                        className={`plugin-tab ${!activePluginTab && page === "chat" ? "plugin-tab-on" : ""}`}
                        onClick={openChatTab}
                      >
                        <Icon name="message" size={14} />
                        <span>会话</span>
                        {runningJobs.length > 0 && <span className="plugin-tab-dot" title="对话仍在后台生成" />}
                      </button>
                      {pluginTabs.map((p) => {
                        const on = activePluginTab === p.id;
                        const label = (p.ui && p.ui.title) || p.name || p.id;
                        return (
                          <div key={p.id} className={`plugin-tab plugin-tab-app ${on ? "plugin-tab-on" : ""}`}>
                            <button
                              type="button"
                              role="tab"
                              aria-selected={on}
                              className="plugin-tab-main"
                              onClick={() => setActivePluginTab(p.id)}
                              title={label}
                            >
                              <Icon name="puzzle" size={14} />
                              <span>{label}</span>
                            </button>
                            <button
                              type="button"
                              className="plugin-tab-close"
                              onClick={() => closePluginTab(p.id)}
                              aria-label={`关闭标签 ${label}`}
                              title="关闭标签（不卸载插件，只关闭界面）"
                            >×</button>
                          </div>
                        );
                      })}
                      <button
                        type="button"
                        className={`plugin-tab-refresh ${refreshing ? "is-spinning" : ""}`}
                        onClick={() => nativeRefresh({ source: "tabbar" })}
                        disabled={refreshing}
                        title="应用内刷新（Ctrl+R / F5）：保留当前页面、任务与已打开插件"
                        aria-label="应用内刷新"
                      >
                        <Icon name="refresh" size={14} />
                        <span>{refreshing ? "刷新中…" : "刷新"}</span>
                      </button>
                    </div>
                  )}
                  <ErrorBoundary>
                    <Suspense fallback={<PageFallback />}>
                    {/* ChatPage 常驻挂载（仅隐藏，不卸载）：切换设置/其它页面不会销毁
                        组件 → 流式输出继续、消息与滚动状态留存（否则卸载会 abort 流并
                        让 finish 被 alive=false 短路 → 会话保存失败）。后端亦把生成放在
                        独立作业线程，切页/关标签/多标签页都不会打断。 */}
                    <div className="chat-keepalive" hidden={page !== "chat" || !!activePluginTab}>
                      <ChatPage
                        onGoWorkbench={() => runPageChange("workbench")}
                        onGoSettings={goSettings}
                        onGoCreate={() => { runPageChange("create", () => { setCreateTab("personas"); }); }}
                        applyPrompt={applyPrompt}
                        onApplyDone={() => setApplyPrompt(null)}
                        openSessionId={openSessionId}
                        onOpenSessionDone={() => setOpenSessionId(null)}
                        openPersonaId={openPersonaId}
                        onOpenPersonaDone={() => setOpenPersonaId(null)}
                        quietMode={quietMode}
                        onToggleQuiet={toggleQuiet}
                        active={page === "chat" && !activePluginTab}
                        runningJobs={runningJobs}
                      />
                    </div>
                    {/* 非会话基础页常驻容器：页面为 chat 时它里面没有任何内容，必须一并隐藏，
                        否则空的 flex:1 会和 chat-keepalive 各占一半高度（输入栏被顶到屏幕中间）。 */}
                    <div className="base-page-keepalive" hidden={!!activePluginTab || page === "chat"}>
                    {page === "workbench" && (() => {
                      const P = LazyPages.workbench;
                      return (
                        <P
                          tab={workbenchTab}
                          onTab={setWorkbenchTab}
                          onOpenChat={() => runPageChange("chat")}
                          onApply={(text) => {
                            runPageChange("chat", () => { setApplyPrompt(text); });
                          }}
                          onPickSession={(id) => {
                            runPageChange("chat", () => { setOpenSessionId(id); });
                          }}
                        />
                      );
                    })()}
                    {page === "create" && (() => {
                      const P = LazyPages.create;
                      return (
                        <P
                          tab={createTab}
                          onTab={setCreateTab}
                          onChatPersona={(persona) => {
                            runPageChange("chat", () => { setOpenPersonaId(persona.id); });
                          }}
                          onApply={(text) => {
                            runPageChange("chat", () => { setApplyPrompt(text); });
                          }}
                          assetPath={assetPath}
                        />
                      );
                    })()}
                    {page === "plugins" && (() => {
                      const P = LazyPages.plugins;
                      return (
                        <P
                          onOpenApp={openPluginApp}
                          onTogglePin={togglePinnedPlugin}
                          onPluginsLoaded={setInstalledPlugins}
                        />
                      );
                    })()}
                    {page === "settings" && (() => {
                      const P = LazyPages.settings;
                      return (
                        <P
                          tab={settingsTab}
                          onTab={setSettingsTab}
                          focusField={settingsFocus}
                          onFocusDone={() => setSettingsFocus(null)}
                          onGoPrompts={() => {
                            runPageChange("create", () => { setCreateTab("prompts"); });
                          }}
                          onGoPersona={() => {
                            runPageChange("create", () => { setCreateTab("personas"); });
                          }}
                          onOpenSession={(sid) => {
                            if (!sid) return;
                            runPageChange("chat", () => { setOpenSessionId(sid); });
                          }}
                          quietMode={quietMode}
                          onToggleQuiet={toggleQuiet}
                          abilitiesQuery={abilitiesQuery}
                          onAskTool={(name) => {
                            runPageChange("chat", () => { setApplyPrompt(`请解释工具 ${name} 的用途、参数和一个最小调用示例；先不要执行它。`); });
                          }}
                        />
                      );
                    })()}
                    </div>
                    </Suspense>
                  </ErrorBoundary>
                  {pluginTabs.map((p) => (
                    <PluginAppFrame
                      key={p.id}
                      plugin={p}
                      active={activePluginTab === p.id}
                      onClose={() => closePluginTab(p.id)}
                    />
                  ))}
                </main>
              </div>
              <CommandPalette open={cmdOpen} onClose={() => setCmdOpen(false)} onNavigate={navigate} />
            </ToastProvider>
          </FlashProvider>
        </DisplayContext.Provider>
      </ModeContext.Provider>
    </ThemeContext.Provider>
  );
}