// v3.33 体验升级纯函数与关键 UI 接线回归（无 DOM 依赖）
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { messageSearchText, findMessageMatches, stepMatch } from "../src/chatSearch.js";
import { messageToMarkdown, sessionToMarkdown, safeFileName } from "../src/chatExport.js";
import { ACCENTS, applyAccent, getAccentId, setAccentId } from "../src/accent.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => fs.readFileSync(path.join(ROOT, p), "utf8");

test("会话内搜索：提取文本 / 命中下标 / 循环跳转", () => {
  const msgs = [
    { role: "user", text: "帮我写一个关于鲸鱼的故事" },
    { role: "assistant", text: "从前有一只鲸鱼……", think: "思考鲸鱼意象", tools: [{ tool: "write_file", args: { path: "whale.md" }, result: "已写入" }] },
    { role: "assistant", text: "完成", plan: [{ name: "整理鲸鱼资料" }] },
    { role: "user", text: "谢谢" },
  ];
  assert.ok(messageSearchText(msgs[1]).includes("whale.md"));
  assert.deepEqual(findMessageMatches(msgs, "鲸鱼"), [0, 1, 2]);
  assert.deepEqual(findMessageMatches(msgs, "WHALE.MD"), [1]);
  assert.deepEqual(findMessageMatches(msgs, "  "), []);
  assert.deepEqual(findMessageMatches(msgs, "不存在的词"), []);
  assert.equal(stepMatch([0, 1, 2], 0, 1), 1);
  assert.equal(stepMatch([0, 1, 2], 2, 1), 0);
  assert.equal(stepMatch([0, 1, 2], 0, -1), 2);
  assert.equal(stepMatch([0, 1, 2], -1, 1), 0);
  assert.equal(stepMatch([], 0, 1), -1);
});

test("导出 Markdown：单条 / 整段会话 / 文件名清洗", () => {
  const md = messageToMarkdown({
    role: "assistant", time: "10:00", text: "答案正文",
    think: "推理过程", tools: [{ tool: "run_python", status: "ok", duration: "12ms" }],
  });
  assert.ok(md.includes("### 助手 · 10:00"));
  assert.ok(md.includes("答案正文"));
  assert.ok(md.includes("<details><summary>思考过程</summary>"));
  assert.ok(md.includes("run_python"));
  const session = sessionToMarkdown([
    { role: "user", text: "你好" },
    { role: "assistant", text: "你好，有什么可以帮你？" },
    { role: "assistant", text: "", local: true },
  ], "测试会话");
  assert.ok(session.startsWith("# 测试会话"));
  assert.ok(session.includes("### 用户"));
  assert.ok(session.includes("### 助手"));
  assert.equal(safeFileName("a/b:c*?d", ".md"), "a_b_c_d.md");
  assert.equal(safeFileName("已经.md", ".md"), "已经.md");
  assert.equal(safeFileName("", ".md"), "whaletalk.md");
});

test("自定义强调色：预设列表 / 写入与清除 CSS 变量", () => {
  assert.ok(ACCENTS.length >= 5);
  assert.equal(ACCENTS[0].id, "default");
  const props = new Map();
  const fakeRoot = { style: { setProperty: (k, v) => props.set(k, v), removeProperty: (k) => props.delete(k) } };
  assert.equal(applyAccent("violet", fakeRoot), true);
  assert.equal(props.get("--brand"), "#8b5cf6");
  assert.equal(typeof props.get("--brand-rgb"), "string");
  assert.equal(applyAccent("default", fakeRoot), true);
  assert.equal(props.has("--brand"), false);
  assert.equal(applyAccent("不存在", fakeRoot), true); // 回退到 default
  assert.equal(typeof getAccentId(), "string");
  assert.equal(setAccentId("不存在"), "default");
});

test("关键 UI 接线存在：搜索 / 草稿 / 预览 / 导出 / 审批记忆 / 错误诊断", () => {
  const chat = read("src/components/ChatPage.jsx");
  assert.ok(chat.includes("ChatSearchBar") && chat.includes('k === "f"'));
  assert.ok(chat.includes("gotoMessage(idx)") && chat.includes("draftKey={activeId"));
  assert.ok(chat.includes("<FilePreviewModal") && chat.includes("exportSession"));
  assert.ok(chat.includes("autoAllowRef") && chat.includes("remember"));
  assert.ok(chat.includes("<GettingStarted"));
  const composer = read("src/components/Composer.jsx");
  assert.ok(composer.includes("whaletalk.draft.") && composer.includes("已恢复草稿"));
  const msg = read("src/components/Message.jsx");
  assert.ok(msg.includes("复制脱敏诊断") && msg.includes("导出诊断包") && msg.includes("onExport"));
  assert.ok(msg.includes("onPreview(p)"));
  const aux = read("src/components/AuxPanel.jsx");
  assert.ok(aux.includes('icon="eye" label="预览"'));
  const confirm = read("src/components/ConfirmGate.jsx");
  assert.ok(confirm.includes("formatConfirmArgs") && confirm.includes("confirm-remember"));
  const hooks = read("src/components/chatHooks.js");
  assert.ok(hooks.includes("autoAllowRef") && hooks.includes("本会话已记住允许该工具"));
  const preview = read("src/components/FilePreviewModal.jsx");
  assert.ok(preview.includes("api.previewFile") && preview.includes("preview-img"));
});

test("关键 UI 接线存在：侧栏折叠 / 安全速览 / 主题 / 首启 / 工作台 / 可访问性", () => {
  const app = read("src/App.jsx");
  assert.ok(app.includes("sidebarCollapsed") && app.includes('key === "b"'));
  assert.ok(app.includes("ShortcutsHelp") && app.includes("beforeinstallprompt"));
  assert.ok(app.includes('theme !== "auto"') && app.includes("applyAccent"));
  const side = read("src/components/Sidebar.jsx");
  assert.ok(side.includes("sb-collapse") && side.includes("sb-sec-pop") && side.includes("sb-mode-chip"));
  const status = read("src/components/StatusBar.jsx");
  assert.ok(!status.includes("onClick={() => onSwitchMode"), "状态栏模式应为静态显示，避免与顶栏重复入口");
  const settings = read("src/components/SettingsPage.jsx");
  assert.ok(settings.includes('id: "auto"') && settings.includes("accent-swatches") && settings.includes("安装到桌面"));
  assert.ok(settings.includes("最近使用") && settings.includes("whaletalk.settings.recent"));
  const first = read("src/components/FirstRunPage.jsx");
  assert.ok(first.includes("applyReadyPreset") && first.includes("从最近备份恢复"));
  const workbench = read("src/components/WorkbenchPage.jsx");
  assert.ok(workbench.includes("showAllArtifacts") && workbench.includes("wbx-kpi-bar") && workbench.includes("显示全部"));
  const html = read("index.html");
  assert.ok(html.includes("viewport-fit=cover") && html.includes("prefers-color-scheme: light"));
  const css = read("src/app.css");
  for (const k of [".chat-search-bar", ".preview-card", ".getting-started", ".sb-sec-pop", "focus-visible", "safe-area-inset-bottom", ".sidebar-collapsed"]) {
    assert.ok(css.includes(k), `缺少样式 ${k}`);
  }
  const start = read("src/components/GettingStarted.jsx");
  assert.ok(start.includes("whaletalk.firstMsgSent") && start.includes("快速上手"));
  const sc = read("src/components/ShortcutsHelp.jsx");
  assert.ok(sc.includes("键盘快捷键") && sc.includes("Ctrl / ⌘ + F"));
});
