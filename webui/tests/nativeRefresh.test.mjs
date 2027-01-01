// 应用内原生刷新（Soft Refresh）与界面会话态恢复回归
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { normalizeUiSession, UI_SESSION_KEY } from "../src/uiSession.js";
import { SOFT_REFRESH_EVENT } from "../src/softRefresh.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => fs.readFileSync(path.join(ROOT, p), "utf8");

test("uiSession：合法状态归一化、未知页面回退、插件标签去重", () => {
  assert.equal(UI_SESSION_KEY, "whaletalk.ui.session.v1");
  assert.equal(SOFT_REFRESH_EVENT, "whaletalk:soft-refresh");
  const s = normalizeUiSession({
    page: "plugins",
    pluginTabs: ["ai_activity_finder", "ai_activity_finder", "wechat_pub", ""],
    activePluginTab: "ai_activity_finder",
    workbenchTab: "tasks",
    createTab: "prompts",
    settingsTab: "notice",
  });
  assert.equal(s.page, "plugins");
  assert.deepEqual(s.pluginTabs, ["ai_activity_finder", "wechat_pub"]);
  assert.equal(s.activePluginTab, "ai_activity_finder");
  assert.equal(s.workbenchTab, "tasks");
  assert.equal(s.createTab, "prompts");
  assert.equal(s.settingsTab, "notice");
  const bad = normalizeUiSession({ page: "hacker", pluginTabs: "x" });
  assert.equal(bad.page, "chat");
  assert.deepEqual(bad.pluginTabs, []);
  assert.equal(bad.activePluginTab, null);
});

test("App 原生刷新接线：按钮/快捷键/命令面板/插件通知/会话态持久化", () => {
  const app = read("src/App.jsx");
  assert.ok(app.includes("emitSoftRefresh") && app.includes("onSoftRefresh"));
  assert.ok(app.includes("nativeRefresh"));
  assert.ok(app.includes('key === "r"') && app.includes('key === "f5"'));
  assert.ok(app.includes("Shift+F5 / Ctrl+Shift+R"));
  assert.ok(app.includes("onRefresh={() => nativeRefresh({ source: \"sidebar\" })}"));
  assert.ok(app.includes("plugin-tab-refresh"));
  assert.ok(app.includes("loadUiSession") && app.includes("saveUiSession"));
  assert.ok(app.includes("tabsRestoredRef") && app.includes("bootUi.pluginTabs"));
  assert.ok(app.includes("SoftRefreshHost"));
  const side = read("src/components/Sidebar.jsx");
  assert.ok(side.includes("onRefresh") && side.includes("应用内刷新"));
  assert.ok(side.includes("onSoftRefresh"));
  const cmd = read("src/components/CommandPalette.jsx");
  assert.ok(cmd.includes('key: "act:refresh"') && cmd.includes("softRefresh: true"));
  const help = read("src/components/ShortcutsHelp.jsx");
  assert.ok(help.includes("Ctrl / ⌘ + R 或 F5"));
  const frame = read("src/components/PluginAppFrame.jsx");
  assert.ok(frame.includes("host:refresh") && frame.includes("onSoftRefresh"));
});

test("页面订阅原生刷新：会话/插件中心/工作台/任务/设置/状态栏", () => {
  for (const file of [
    "src/components/ChatPage.jsx",
    "src/components/PluginsPage.jsx",
    "src/components/WorkbenchPage.jsx",
    "src/components/TasksPage.jsx",
    "src/components/SettingsPage.jsx",
    "src/components/StatusBar.jsx",
  ]) {
    const src = read(file);
    assert.ok(src.includes("onSoftRefresh"), `${file} 应订阅应用内刷新`);
  }
  const css = read("src/app.css");
  assert.ok(css.includes(".plugin-tab-refresh"));
  assert.ok(css.includes(".sb-icon-btn.is-spinning"));
});
