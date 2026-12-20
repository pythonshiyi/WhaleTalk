// 回归守卫：流式输出的可见性/响应速度约定。
// 1) 前端增量不能只靠 rAF（后台/遮挡时暂停 → 输出完才一次性出现），需定时器兜底
// 2) 首字返回前要有等待占位与耗时计时，避免「以为卡住」
// 3) 实时思考默认展开且生成结束后不自动折叠；思考正文 pre-wrap + 内部滚动
// 4) 消息更新时用 layout effect 贴底跟随，发送时强制回到底部
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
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

describe("流式可见性与响应速度", () => {
  const chat = read("components/ChatPage.jsx");
  const msg = read("components/Message.jsx");
  const status = read("components/StatusBar.jsx");
  const css = read("app.css");

  it("增量刷新有 rAF + 定时器双保险", () => {
    assert.ok(chat.includes("flushTimerRef"));
    assert.ok(chat.includes("setTimeout(flushBatch, 80)"));
    assert.ok(chat.includes("clearFlushTimers"));
  });

  it("发送后立即给出等待反馈与耗时计时", () => {
    assert.ok(chat.includes("等待模型响应"));
    assert.ok(msg.includes("stream-wait"));
    assert.ok(status.includes("genElapsed"));
    assert.ok(status.includes("setInterval(tick, 500)"));
    assert.ok(css.includes(".stream-wait-dots"));
  });

  it("实时思考不自动折叠，长思考内部滚动", () => {
    assert.ok(msg.includes("useState(!!streaming)"));
    assert.ok(!msg.includes("if (!streaming) setOpen(false)"), "生成结束不应强制折叠思考");
    assert.ok(css.includes("white-space: pre-wrap"));
    assert.ok(css.includes("max-height: min(40vh, 380px)"));
  });

  it("流式贴底用 layout effect，发送时强制跟随", () => {
    assert.ok(chat.includes("React.useLayoutEffect"));
    assert.ok(chat.includes("atBottomRef.current = true"));
  });
});

describe("AI 工作过程可视化（stage 动画）", () => {
  const api = read("api.js");
  const chat = read("components/ChatPage.jsx");
  const msg = read("components/Message.jsx");
  const act = read("components/ActivityStage.jsx");
  const css = read("app.css");

  it("SSE stage 事件贯通 api.js → ChatPage → Message（正文只渲染单行 compact 阶段条）", () => {
    assert.ok(api.includes('ev.type === "stage"'));
    assert.ok(api.includes("handlers.onStage?.(ev)"));
    assert.ok(chat.includes("onStage: (ev) =>"));
    assert.ok(chat.includes("appendStage"));
    assert.ok(chat.includes("stageLog"));
    assert.ok(msg.includes("ActivityStage"));
    assert.ok(msg.includes("msg.streaming && msg.stage"));
    assert.ok(msg.includes("<ActivityStage stage={msg.stage} compact />"), "正文阶段条应是 compact 单行，不铺大卡片");
    assert.ok(msg.includes("hideStage"), "思考/回答内容已呈现时不再重复显示阶段条");
    assert.ok(css.includes(".act-stage.act-compact"), "compact 样式必须存在");
  });

  it("规划阶段展示搭建过程节点与起草进度", () => {
    for (const phase of ["connecting", "preparing", "planning", "planned", "awaiting", "thinking", "writing", "tool", "retrying", "compacting"]) {
      assert.ok(act.includes(phase), `缺少阶段 ${phase}`);
    }
    assert.ok(act.includes("act-build"));
    assert.ok(act.includes("已起草"));
    assert.ok(act.includes("fmtSecs"));
    assert.ok(css.includes(".act-stage"));
    assert.ok(css.includes(".act-stage.act-compact"));
    assert.ok(css.includes("@keyframes actNode"));
    assert.ok(css.includes("@keyframes actScan"));
    assert.ok(css.includes("@keyframes actSweep"));
    assert.ok(css.includes("prefers-reduced-motion"));
  });
});
