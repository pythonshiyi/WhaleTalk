// 体验闭环二期回归：执行瀑布 / 可访问性 / 统一覆盖层动效 / 设置页密钥显隐 / 自动刷新
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildWaterfall } from "../src/traceModel.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const ROOT = path.resolve(__dirname, "../..");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

describe("执行瀑布 buildWaterfall", () => {
  it("按耗时比例分配 left/width，累计总耗时正确", () => {
    const wf = buildWaterfall([
      { tool: "read_file", duration: 2, status: "done" },
      { tool: "run_tests", duration: 6, status: "done" },
    ]);
    assert.equal(wf.total, 8);
    assert.equal(wf.bars.length, 2);
    assert.equal(wf.bars[0].left, 0);
    assert.ok(Math.abs(wf.bars[0].width - 25) < 0.01);
    assert.ok(Math.abs(wf.bars[1].left - 25) < 0.01);
    assert.ok(Math.abs(wf.bars[1].width - 75) < 0.01);
  });

  it("运行中/零耗时步骤仍有最小可见宽度，且不超出 100%", () => {
    const wf = buildWaterfall([
      { tool: "slow", duration: 5, status: "done" },
      { tool: "running_tool", duration: 0, status: "running" },
      { tool: "instant", status: "done" },
    ]);
    assert.equal(wf.bars.length, 3);
    for (const b of wf.bars) {
      assert.ok(b.width >= 2 && b.left + b.width <= 100.5, JSON.stringify(b));
    }
    assert.ok(wf.bars[1].width >= 2);
    assert.equal(wf.total, 5);
  });

  it("空输入返回空瀑布", () => {
    assert.deepEqual(buildWaterfall(null), { total: 0, bars: [] });
    assert.deepEqual(buildWaterfall([]), { total: 0, bars: [] });
  });
});

describe("TracePanel 执行瀑布渲染", () => {
  it("每轮包含 waterfall 轨道与无障碍说明", () => {
    const tp = read("components/TracePanel.jsx");
    assert.ok(tp.includes("buildWaterfall"));
    assert.ok(tp.includes("tl-wf-track"));
    assert.ok(tp.includes('className={`tl-wf-bar tl-wf-${b.status}`}'));
    assert.ok(tp.includes('role="img"') && tp.includes("执行瀑布"));
    const css = read("app.css");
    assert.ok(css.includes(".tl-wf-bar") && css.includes("wfPulse"));
  });
});

describe("可访问性与统一覆盖层动效", () => {
  const css = read("app.css");
  const dialog = read("components/DialogHost.jsx");
  const overlay = read("components/Overlay.jsx");
  const taskCenter = read("components/TaskCenter.jsx");
  const pages = read("components/Pages.jsx");
  const settings = read("components/SettingsPage.jsx");

  it("对话框 / 覆盖层 ARIA 语义完整", () => {
    assert.ok(dialog.includes("aria-describedby"));
    assert.ok(dialog.includes("alertdialog"));
    assert.ok(dialog.includes('id="wt-dialog-msg"'));
    assert.ok(overlay.includes("aria-labelledby"));
    assert.ok(overlay.includes('id="wt-overlay-title"'));
  });

  it("任务中心运行中自动刷新（5s）且工作台 15s 半实时刷新", () => {
    assert.ok(taskCenter.includes("setInterval(() => { onRefresh(); }, 5000)"));
    assert.ok(taskCenter.includes('role="dialog"'));
    assert.ok(taskCenter.includes("aria-live"));
    assert.ok(read("components/WorkbenchPage.jsx").includes("usePoll(refresh, 15000)"));
  });

  it("设置页 API Key 支持显隐切换", () => {
    assert.ok(settings.includes("function SecretInput("));
    assert.ok(settings.includes("<SecretInput"));
    assert.ok(settings.includes('"eye-off"'));
    assert.ok(read("components/icons.jsx").includes('"eye-off"'));
    assert.ok(css.includes(".secret-wrap") && css.includes(".secret-eye"));
  });

  it("覆盖层统一入场动效并遵守减少动效偏好", () => {
    for (const k of [".dialog-mask, .overlay-mask", "@keyframes optRise", "@keyframes optDrawerIn", "@keyframes toastIn", ".tc-running .tc-progress-bar i"]) {
      assert.ok(css.includes(k), `缺少 ${k}`);
    }
    const idx = css.lastIndexOf("prefers-reduced-motion");
    const tail = css.slice(idx);
    for (const k of [".dialog-card", ".overlay-panel", ".task-center-drawer", ".toast-item", ".cmdk-panel"]) {
      assert.ok(tail.includes(k), `减少动效块应覆盖 ${k}`);
    }
  });

  it("E2E 冒烟覆盖命令面板拼音匹配/动作/最近使用", () => {
    const smoke = fs.readFileSync(path.join(ROOT, "tools", "ui_smoke_e2e.py"), "utf8");
    assert.ok(smoke.includes('page.keyboard.press("Control+k")'));
    assert.ok(smoke.includes('page.fill(".cmdk-input", "zhuti")'));
    assert.ok(smoke.includes("最近使用"));
  });
});
