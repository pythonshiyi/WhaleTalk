// 第 4 轮 A 回归：阶段轨迹持久化 / 任务轨迹直达 / 设置搜索快捷键
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const ROOT = path.resolve(__dirname, "../..");
const read = (rel) => {
  const t = fs.readFileSync(path.join(SRC, rel), "utf8");
  // P1-1c：ChatPage 的 hooks/纯工具已拆到 chatHooks.js / chatPageHelpers.js，源码断言合并读取
  if (rel === "components/ChatPage.jsx") {
    return t
      + "\n" + fs.readFileSync(path.join(SRC, "components/chatHooks.js"), "utf8")
      + "\n" + fs.readFileSync(path.join(SRC, "components/chatPageHelpers.js"), "utf8");
  }
  return t;
};

describe("阶段轨迹持久化（前端）", () => {
  const chat = read("components/ChatPage.jsx");
  it("保存消息携带 stages，加载会话恢复 stageLog", () => {
    assert.ok(chat.includes("function toSavedStages("));
    assert.ok(chat.includes("const _stg = toSavedStages(m.stageLog)"));
    assert.ok(chat.includes("toSavedStages(msg.stageLog)"));
    assert.ok(chat.includes("stageLog: Array.isArray(m.stages) ? m.stages : []"));
  });
  it("历史轮次仅有阶段日志时也会进入轨迹面板", () => {
    assert.ok(chat.includes("hasStages"));
    assert.ok(chat.includes("total_ms: Number((m.metrics && m.metrics.total_ms) || 0) || 0"));
  });
  it("API 客户端提供 jobTrace 端点", () => {
    const api = read("api.js");
    assert.ok(api.includes("export async function jobTrace(id)"));
    assert.ok(api.includes("/v1/jobs/${encodeURIComponent(String(id))}/trace"));
  });
});

describe("任务中心 → 执行轨迹直达", () => {
  const chat = read("components/ChatPage.jsx");
  const tc = read("components/TaskCenter.jsx");
  it("计划卡新增「执行轨迹」入口并定位到对应轮次", () => {
    assert.ok(tc.includes("onTrace={onTrace}"));
    assert.ok(tc.includes("执行轨迹"));
    assert.ok(chat.includes("const openPlanTrace ="));
    assert.ok(chat.includes("const tp = list[i] && list[i].taskPlan"));
    assert.ok(chat.includes("onTrace={openPlanTrace}"));
  });
});

describe("设置页搜索快捷入口", () => {
  const settings = read("components/SettingsPage.jsx");
  it("按 / 聚焦搜索并带清空按钮无障碍标签", () => {
    assert.ok(settings.includes("searchRef"));
    assert.ok(settings.includes('e.key !== "/"'));
    assert.ok(settings.includes('aria-label="清空搜索"'));
  });
});

describe("E2E 冒烟：会话阶段轨迹落盘断言", () => {
  it("冒烟脚本读取会话消息并验证 stages / elapsed_ms", () => {
    const smoke = fs.readFileSync(path.join(ROOT, "tools", "ui_smoke_e2e.py"), "utf8");
    assert.ok(smoke.includes("/messages"));
    assert.ok(smoke.includes('"stages"'));
    assert.ok(smoke.includes("elapsed_ms"));
  });
});
