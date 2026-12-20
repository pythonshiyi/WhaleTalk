// ── 执行过程面板的「真实渲染」回归（SSR）──
// 默认 summary：对话里只有一行摘要锚点（不渲染步骤明细、不展开），点击交给右栏「过程」；
// 失败仍用红边 + 「N 步失败」标出；执行中带进度与 live 点。
// full 模式：保留旧的折叠/展开策略（历史折叠、失败/执行中展开、带工具名摘要）。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { renderStepGroup } from "./ssrRender.mjs";

const done = (tool, extra = {}) => ({ tool, status: "done", duration: "1.2s", args: { q: "x" }, result: "ok", ...extra });

describe("StepGroup 默认摘要锚点（summary）", () => {
  it("默认（未传 view / 服务端快照）只渲染一行锚点，不渲染步骤明细与展开态", async () => {
    const html = await renderStepGroup({
      steps: [done("read_file"), done("web_search"), done("write_file")],
      streaming: false,
      showMore: false,
      onOpenTrace: () => {},
    });
    assert.match(html, /rail-anchor/, "应渲染摘要锚点");
    assert.match(html, /rail-trace/, "锚点要带「查看过程」入口");
    assert.match(html, /查看过程/);
    assert.doesNotMatch(html, /class="step /, "摘要模式不渲染步骤明细");
    assert.doesNotMatch(html, /rail-body/, "摘要模式没有展开体");
    assert.doesNotMatch(html, /aria-expanded/, "摘要锚点不是折叠开关");
    assert.match(html, /3 步/, "必须仍有步数摘要");
    assert.match(html, /共 3\.6s/, "必须仍有总耗时摘要");
    assert.match(html, /read_file/, "摘要仍有工具名预览");
    assert.match(html, /<button/, "整行锚点应可点击打开右栏过程");
  });

  it("有失败 → 保留红边与失败数量（异常仍然第一眼可见）", async () => {
    const html = await renderStepGroup({
      steps: [done("a"), { tool: "b", status: "failed", duration: "0.3s", result: "错误：boom" }],
      streaming: false,
      view: "summary",
      onOpenTrace: () => {},
    });
    assert.match(html, /rail-has-fail/, "失败组要有可见标记");
    assert.match(html, /1 步失败/, "失败数量要写出来");
    assert.doesNotMatch(html, /class="step /, "默认不把失败步骤整组摊开");
  });

  it("执行中 → 显示 done/total 与 live 点", async () => {
    const html = await renderStepGroup({
      steps: [done("a"), { tool: "b", status: "running" }],
      streaming: true,
      view: "summary",
      onOpenTrace: () => {},
    });
    assert.match(html, /1\/2/);
    assert.match(html, /rail-live/);
    assert.doesNotMatch(html, /class="step /);
  });

  it("空步骤组 → 不渲染任何东西", async () => {
    const html = await renderStepGroup({ steps: [], streaming: false });
    assert.equal(html, "");
  });
});

describe("StepGroup 完整步骤模式（full）", () => {
  it("历史（全部完成）→ 折叠，且头部带步数与工具名摘要", async () => {
    const html = await renderStepGroup({
      steps: [done("read_file"), done("web_search"), done("write_file")],
      streaming: false,
      showMore: false,
      view: "full",
    });
    assert.match(html, /rail-collapsed/, "应折叠渲染");
    assert.doesNotMatch(html, /rail-anchor/, "full 模式不是摘要锚点");
    assert.doesNotMatch(html, /class="step /, "折叠时不应渲染步骤明细");
    assert.match(html, /3 步/, "折叠态必须仍有步数摘要");
    assert.match(html, /read_file/, "折叠态必须显示工具名摘要（不能是信息黑洞）");
    assert.match(html, /aria-expanded="false"/, "展开状态要暴露给无障碍工具");
  });

  it("有失败 → 展开，并带失败标记", async () => {
    const html = await renderStepGroup({
      steps: [done("a"), { tool: "b", status: "failed", duration: "0.3s", result: "错误：boom" }],
      streaming: false,
      view: "full",
    });
    assert.match(html, /rail-open/, "失败必须展开");
    assert.match(html, /rail-has-fail/, "失败组要有可见标记");
    assert.match(html, /1 失败/, "失败数量要写出来");
  });

  it("挂载时正在执行 → 展开", async () => {
    const html = await renderStepGroup({
      steps: [done("a"), { tool: "b", status: "running" }],
      streaming: true,
      view: "full",
    });
    assert.match(html, /rail-open/);
    assert.match(html, /rail-live/);
  });
});
