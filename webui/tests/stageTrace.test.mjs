// 全链路阶段可观测性回归：阶段时间线瀑布模型 + 后端 elapsed_ms / 前端 stageLog 接线
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildStageWaterfall, stageLabel } from "../src/traceModel.js";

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

describe("buildStageWaterfall 阶段时间线", () => {
  it("按到达时刻切分阶段时长，连续相同阶段合并", () => {
    const wf = buildStageWaterfall([
      { phase: "connecting", elapsed_ms: 0 },
      { phase: "planning", elapsed_ms: 500, text: "开始规划" },
      { phase: "planning", elapsed_ms: 2000, text: "起草中" },
      { phase: "thinking", elapsed_ms: 4000 },
      { phase: "writing", elapsed_ms: 9000 },
    ]);
    assert.equal(wf.segments.length, 4);
    assert.deepEqual(wf.segments.map((s) => s.phase), ["connecting", "planning", "thinking", "writing"]);
    assert.equal(wf.segments[0].start, 0);
    assert.equal(wf.segments[1].start, 500);
    assert.equal(wf.segments[1].end, 4000);
    assert.equal(wf.segments[2].end, 9000);
    assert.ok(wf.total > 9);
    for (const seg of wf.segments) {
      assert.ok(seg.left >= 0 && seg.width >= 2 && seg.left + seg.width <= 100.5, JSON.stringify(seg));
      assert.ok(seg.label && seg.group, JSON.stringify(seg));
    }
    assert.ok(wf.segments[0].left < wf.segments[1].left);
  });

  it("endMs 可指定终态时长；全零时间退化为等宽分段", () => {
    const a = buildStageWaterfall(
      [{ phase: "thinking", elapsed_ms: 1000 }, { phase: "writing", elapsed_ms: 5000 }],
      { endMs: 9000 }
    );
    assert.equal(a.segments[1].end, 9000);
    assert.equal(a.total, 9);
    const b = buildStageWaterfall([
      { phase: "connecting", elapsed_ms: 0 },
      { phase: "thinking", elapsed_ms: 0 },
      { phase: "writing", elapsed_ms: 0 },
    ]);
    assert.equal(b.segments.length, 3);
    assert.deepEqual(b.segments.map((s) => Math.round(s.width)), [33, 33, 33]);
    assert.ok(Math.abs(b.segments.reduce((n, s) => n + s.width, 0) - 100) < 2);
    assert.ok(b.segments.every((s) => s.left + s.width <= 100.5));
  });

  it("空输入与未知阶段安全降级", () => {
    assert.deepEqual(buildStageWaterfall(null), { total: 0, segments: [] });
    assert.equal(stageLabel("mystery"), "mystery");
  });
});

describe("阶段可观测性接线", () => {
  it("后端 stage 事件附带 elapsed_ms", () => {
    const server = fs.readFileSync(path.join(ROOT, "api_server.py"), "utf8");
    assert.ok(server.includes('"elapsed_ms": int(max(0.0, time.time() - float(job.created or time.time())) * 1000)'));
    assert.ok(fs.readFileSync(path.join(ROOT, "tests", "test_chat_jobs.py"), "utf8").includes('d.get("elapsed_ms")'));
  });
  it("前端 onStage 写入 stageLog 并在 TracePanel 渲染阶段瀑布", () => {
    const chat = read("components/ChatPage.jsx");
    assert.ok(chat.includes("stageLog"));
    assert.ok(chat.includes("elapsed_ms: elapsedMs"));
    assert.ok(chat.includes("stages: Array.isArray(m.stageLog)"));
    const tp = read("components/TracePanel.jsx");
    assert.ok(tp.includes("buildStageWaterfall"));
    assert.ok(tp.includes("tl-stagebar") && tp.includes("tl-stg-"));
    assert.ok(read("app.css").includes(".tl-stg-think"));
    assert.ok(read("api.js").includes("@property {number} [elapsed_ms]"));
  });
});
