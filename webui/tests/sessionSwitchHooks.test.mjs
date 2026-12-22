// ── 会话切换 Hook 顺序回归（React #310）──────────────────────────────
// 真实事故：两个会话同时生成时切换会话，消息列表按槽位复用 <Message>，同一槽位从
// user 变成 assistant 后组件内 Hook 数量变多 → React #310「Rendered more hooks than
// during the previous render」，错误边界卸载 ChatPage，两个会话的流全部中断。
// 约束：Message 内所有 Hook 必须位于按 role 的条件 return 之前；消息 key 需带会话维度。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { renderMessage } from "./ssrRender.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

const HOOK_RE = /\buse[A-Z]\w*\s*\(/g;

describe("Message 组件 Hook 顺序（会话切换不触发 #310）", () => {
  const src = read("components/Message.jsx");
  const start = src.indexOf("function Message({");
  const end = src.indexOf("export default React.memo(Message", start);
  const body = src.slice(start, end);
  const userReturn = body.indexOf('if (msg.role === "user")');
  const assistantReturn = body.indexOf('msg-assistant', userReturn);

  it("定位到 Message 组件体与 user 分支", () => {
    assert.ok(start > 0 && end > start, "应能定位 Message 组件");
    assert.ok(userReturn > 0, "应有 user 角色提前返回分支");
  });

  it("user 提前返回之前之后都没有条件 Hook：所有 Hook 都在返回之前", () => {
    const before = body.slice(0, userReturn);
    const after = body.slice(userReturn, assistantReturn);
    const hooksBefore = (before.match(HOOK_RE) || []).length;
    const hooksAfter = (after.match(HOOK_RE) || []).length;
    assert.ok(hooksBefore >= 4, "应能识别到 useState/useMemo/useRailView 等 Hook");
    assert.equal(hooksAfter, 0, "按 role 条件 return 之后不得再调用任何 Hook");
  });

  it("useRailView / buildTurnFlow 的 useMemo 位于 user 分支之前", () => {
    assert.ok(body.indexOf("useRailView()") < userReturn);
    assert.ok(body.indexOf("buildTurnFlow(") < userReturn);
  });

  it("消息列表 key 带会话维度，切换会话不跨会话复用组件实例", () => {
    const chat = read("components/ChatPage.jsx");
    assert.match(chat, /key=\{`\$\{activeId \|\| "__new__"\}:\$\{gi\}`\}/);
  });
});

describe("Message 两种角色均可真实渲染", () => {
  it("user 消息渲染气泡与操作条", async () => {
    const html = await renderMessage({ msg: { role: "user", text: "你好", time: "12:00" } });
    assert.match(html, /msg-user/);
    assert.match(html, /你好/);
  });

  it("assistant 消息渲染正文与执行过程锚点", async () => {
    const html = await renderMessage({
      msg: {
        role: "assistant",
        text: "回答内容",
        tools: [{ tool: "read_file", status: "done", duration: "1.0s", result: "ok" }],
      },
    });
    assert.match(html, /msg-assistant/);
    assert.match(html, /回答内容/);
    assert.match(html, /rail-anchor/);
  });
});
