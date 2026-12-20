// ── 对话聚焦回归：执行明细收进右侧「过程」，对话只留一行摘要锚点 ──
// 锁定的约定：
// 1. 默认 summary：每条助手消息只渲染一个摘要锚点（不按正文段重复、不内联步骤列表）；
// 2. 思考块在锚点之前，锚点只有一行，不再挤压思考与回答；
// 3. 点击锚点 → 打开右栏「过程」并定位本轮；右栏「过程」页签在流式/失败时有角标；
// 4. 自动切页签不抢用户已选的「过程 / 文件 / 进程」；
// 5. 设置页可切回「完整步骤」（full），full 模式保留内联步骤组；
// 6. 正文阶段条用 compact 单行；思考/回答内容已呈现时不再重复显示。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

describe("对话内只留执行过程摘要锚点", () => {
  const msg = read("components/Message.jsx");
  const css = read("app.css");
  const settings = read("components/SettingsPage.jsx");
  const aux = read("components/AuxPanel.jsx");
  const act = read("components/ActivityStage.jsx");

  it("默认 summary：每条消息只渲染一个摘要锚点，正文段里的 steps 块被跳过", () => {
    assert.ok(msg.includes("useRailView"));
    assert.ok(msg.includes("const railFull = railView === \"full\""));
    assert.ok(msg.includes("!railFull && stepCount > 0"), "摘要模式只渲染一个锚点（整轮全部工具）");
    assert.ok(msg.includes("view=\"summary\""), "摘要锚点显式使用 summary 形态");
    assert.ok(msg.includes("? (!railFull ? null : ("), "摘要模式下按正文分段的步骤组不再渲染");
    assert.ok(msg.includes("view=\"full\""), "full 模式保留内联步骤组");
  });

  it("思考块在锚点之前，思考过程不被步骤挤压", () => {
    const iThink = msg.indexOf("{msg.think && <ThinkBlock");
    const iAnchor = msg.indexOf("!railFull && stepCount > 0");
    assert.ok(iThink > 0 && iAnchor > 0 && iThink < iAnchor, "先在对话流里呈现思考块，再给一行摘要锚点");
  });

  it("摘要锚点不渲染步骤明细 / 展开体，点击交给右栏过程面板", () => {
    const iSummary = msg.indexOf('if (mode === "summary")');
    const iFull = msg.indexOf('return (\n    <div className={`rail ${open ? "rail-open"');
    assert.ok(iSummary > 0 && iFull > iSummary, "summary 分支必须在 full 渲染之前返回");
    const block = msg.slice(iSummary, iFull);
    assert.ok(block.includes("rail-anchor"));
    assert.ok(block.includes("查看过程"));
    assert.ok(block.includes("onClick={() => openPanel()}"));
    assert.ok(!block.includes("rail-body"), "摘要分支不能有展开体");
    assert.ok(!block.includes("<Step "), "摘要分支不能渲染单步明细");
    assert.ok(css.includes(".rail-anchor"), "摘要锚点样式必须存在");
    assert.ok(css.includes(".rail-anchor-btn"));
  });

  it("设置页可切回完整步骤模式", () => {
    assert.ok(settings.includes("useRailView"));
    assert.ok(settings.includes("对话内执行过程"));
    assert.ok(settings.includes('value="summary"') && settings.includes('value="full"'));
  });

  it("右栏「过程 / 活动」同源角标；自动切页签不抢用户已选页签", () => {
    assert.ok(aux.includes('id === "activity" || id === "trace"'), "process 页签也要有 live/失败角标");
    assert.ok(aux.includes('curTabRef.current === "params"'), "只在默认参数页时自动切到活动");
    assert.ok(!aux.includes('if (!wasStreaming.current) setCurTab("activity")'), "不再无条件抢走当前页签");
  });

  it("正文阶段条 compact 单行；思考/回答已呈现时不重复显示", () => {
    assert.ok(act.includes("compact = false"));
    assert.ok(act.includes("act-stage act-compact"));
    assert.ok(msg.includes("<ActivityStage stage={msg.stage} compact />"));
    assert.ok(msg.includes('stagePhase === "thinking" && !!msg.think'));
    assert.ok(msg.includes('stagePhase === "writing" && !!msg.text'));
    assert.ok(css.includes(".act-c-sub"));
  });
});
