// ── 界面会话态持久化（sessionStorage，按标签页隔离）────────────
// 即使浏览器硬刷新，也恢复当前页面、已打开插件标签与二级页签，不必重新打开插件。
// 只在当前标签页生命周期内有效；关闭标签页即清空。

export const UI_SESSION_KEY = "whaletalk.ui.session.v1";
const PAGES = ["chat", "workbench", "create", "plugins", "settings"];

export function normalizeUiSession(raw) {
  const out = {
    page: "chat",
    pluginTabs: [],
    activePluginTab: null,
    workbenchTab: "overview",
    createTab: "personas",
    settingsTab: "model",
  };
  if (!raw || typeof raw !== "object") return out;
  if (PAGES.includes(raw.page)) out.page = raw.page;
  if (Array.isArray(raw.pluginTabs)) {
    const seen = new Set();
    out.pluginTabs = raw.pluginTabs
      .map((x) => String(x || "").trim())
      .filter((x) => x && !seen.has(x) && seen.add(x));
  }
  out.activePluginTab = raw.activePluginTab ? String(raw.activePluginTab) : null;
  if (typeof raw.workbenchTab === "string" && raw.workbenchTab) out.workbenchTab = raw.workbenchTab;
  if (typeof raw.createTab === "string" && raw.createTab) out.createTab = raw.createTab;
  if (typeof raw.settingsTab === "string" && raw.settingsTab) out.settingsTab = raw.settingsTab;
  return out;
}

export function loadUiSession() {
  try {
    if (typeof sessionStorage === "undefined") return normalizeUiSession(null);
    const raw = sessionStorage.getItem(UI_SESSION_KEY);
    return normalizeUiSession(raw ? JSON.parse(raw) : null);
  } catch {
    return normalizeUiSession(null);
  }
}

export function saveUiSession(state) {
  try {
    if (typeof sessionStorage === "undefined") return;
    sessionStorage.setItem(UI_SESSION_KEY, JSON.stringify(normalizeUiSession(state)));
  } catch { /* 存储不可用时安静退化 */ }
}
