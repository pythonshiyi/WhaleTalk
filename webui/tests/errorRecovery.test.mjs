// 错误分级与一键处置门禁（前端）：
// 1. 后端 code / 中文文案兜底归类正确；
// 2. 每类错误有对应处置按钮（去配 Key / 调预算 / 压缩重试+新会话 / 重试 / 检查模型）；
// 3. 生成中自动重试提示文案与后端 retry 事件；
// 4. 源码接线：api.js 派发 retry 与错误 meta、Message 按类型渲染动作、ChatPage 透传处置。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { resolveErrorKind, errorActions, retryTipText } from "../src/errorKinds.js";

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

describe("错误归类 resolveErrorKind", () => {
  it("后端 code 直接映射", () => {
    assert.equal(resolveErrorKind("invalid_key", ""), "auth");
    assert.equal(resolveErrorKind("missing_key", ""), "auth");
    assert.equal(resolveErrorKind("budget_exceeded", ""), "budget");
    assert.equal(resolveErrorKind("context_too_long", ""), "context");
    assert.equal(resolveErrorKind("rate_limited", ""), "rate_limit");
    assert.equal(resolveErrorKind("timeout", ""), "timeout");
    assert.equal(resolveErrorKind("network", ""), "network");
    assert.equal(resolveErrorKind("model_unavailable", ""), "model");
    assert.equal(resolveErrorKind("server_error", ""), "server");
  });

  it("只有旧文案时按关键词兜底归类", () => {
    assert.equal(resolveErrorKind("", "生成中断：API Key 无效或未配置——请到设置检查"), "auth");
    assert.equal(resolveErrorKind("", "生成中断：本月预算已用完（¥1.00/¥1.00）"), "budget");
    assert.equal(resolveErrorKind("", "上下文超出该网关的窗口上限——请调低最大上下文"), "context");
    assert.equal(resolveErrorKind("", "生成中断：请求过于频繁（429 限流）"), "rate_limit");
    assert.equal(resolveErrorKind("", "生成中断：模型网关响应超时"), "timeout");
    assert.equal(resolveErrorKind("", "生成中断：无法连接模型网关"), "network");
    assert.equal(resolveErrorKind("", "生成中断：模型不存在或不可用"), "model");
    assert.equal(resolveErrorKind("", "完全未知的失败"), "generic");
  });

  it("泛化 code（bad_request / error）继续按文案细化", () => {
    assert.equal(resolveErrorKind("bad_request", "maximum context length exceeded"), "context");
    assert.equal(resolveErrorKind("error", "Rate limit reached"), "rate_limit");
  });
});

describe("errorActions 处置按钮", () => {
  it("auth：去填写 API Key（主按钮）", () => {
    const a = errorActions("auth");
    assert.equal(a.length, 1);
    assert.equal(a[0].id, "go_key");
    assert.equal(a[0].label, "去填写 API Key");
    assert.equal(a[0].primary, true);
  });

  it("budget：调高本月预算", () => {
    const a = errorActions("budget");
    assert.deepEqual(a.map((x) => x.id), ["go_budget"]);
    assert.equal(a[0].label, "调高本月预算");
  });

  it("context：压缩上下文并重试 + 新开会话", () => {
    const a = errorActions("context");
    assert.deepEqual(a.map((x) => x.id), ["compact_retry", "new_chat"]);
    assert.deepEqual(a.map((x) => x.label), ["压缩上下文并重试", "新开会话"]);
    assert.equal(a[0].primary, true);
    assert.equal(a[1].primary, false);
  });

  it("限流 / 超时 / 网络 / 5xx / 未知：可重试", () => {
    assert.equal(errorActions("rate_limit")[0].label, "稍后重试");
    for (const k of ["timeout", "network", "server", "generic"]) {
      assert.equal(errorActions(k)[0].id, "retry");
      assert.equal(errorActions(k)[0].label, "重试");
    }
  });

  it("model：检查模型设置", () => {
    const a = errorActions("model");
    assert.equal(a[0].id, "go_model");
    assert.equal(a[0].label, "检查模型设置");
  });
});

describe("retryTipText 自动重试进度文案", () => {
  it("429 限流带等待秒数与次数", () => {
    const t = retryTipText({ reason: "rate_limit", attempt: 1, max_retries: 1, wait_s: 1 });
    assert.ok(t.includes("429"), t);
    assert.ok(t.includes("1 秒后自动重试"), t);
    assert.ok(t.includes("第 1/1 次"), t);
  });

  it("主网关失败切备用网关", () => {
    const t = retryTipText({ reason: "fallback" });
    assert.ok(t.includes("备用网关"), t);
  });

  it("连接中断立即重试（wait=0）", () => {
    const t = retryTipText({ reason: "stream_dropped", attempt: 1, max_retries: 1, wait_s: 0 });
    assert.ok(t.includes("连接中断"), t);
    assert.ok(t.includes("正在自动重试"), t);
  });

  it("未知原因也有兜底文案", () => {
    assert.ok(retryTipText({}).includes("网关请求失败"), retryTipText({}));
  });
});

describe("前后端接线（静态门禁）", () => {
  const apiJs = read("api.js");
  const message = read("components/Message.jsx");
  const chat = read("components/ChatPage.jsx");
  const settings = read("components/SettingsPage.jsx");
  const css = read("app.css");
  const server = fs.readFileSync(path.join(ROOT, "api_server.py"), "utf8");

  it("api.js 派发 retry 事件，并把 error 事件 meta 传给 onError", () => {
    assert.ok(apiJs.includes('ev.type === "retry"'), "需派发 retry 事件");
    assert.ok(apiJs.includes("handlers.onRetry?.(ev)"));
    assert.ok(apiJs.includes("handlers.onError?.(ev.message, ev)"), "错误需带 code/retried 元信息");
  });

  it("Message 按错误类型渲染动作按钮与生成中重试提示", () => {
    assert.ok(message.includes("../errorKinds.js"));
    assert.ok(message.includes("resolveErrorKind(msg.errorCode, msg.error)"));
    assert.ok(message.includes("msg-retry-tip"));
    assert.ok(message.includes("retryTipText(msg.retryInfo)"));
    assert.ok(message.includes("me-actions"));
    assert.ok(message.includes("msg.errorRetried"));
    assert.ok(message.includes('id === "go_key"') && message.includes('focusField: "api_key"'));
    assert.ok(message.includes('id === "go_budget"') && message.includes('focusField: "monthly_budget"'));
    assert.ok(message.includes('id === "compact_retry"'));
    assert.ok(message.includes('id === "new_chat"'));
  });

  it("ChatPage 接收 retry / 结构化错误，并接线压缩重试与新会话", () => {
    assert.ok(chat.includes("onRetry: (ev) =>"), "需监听 retry 事件");
    assert.ok(chat.includes("retryTipText") === false, "提示文案在 Message 中渲染");
    assert.ok(chat.includes("errorCode: _code") && chat.includes("errorRetried: _retried"));
    assert.ok(chat.includes("compact_context: compactReq"), "压缩重试需带 compact_context");
    assert.ok(chat.includes("const onCompactRetry = () =>"));
    assert.ok(chat.includes("const onStartNewChat = () =>"));
    assert.ok(chat.includes("onCompactRetry={onCompactRetry}"));
    assert.ok(chat.includes("onNewChat={onStartNewChat}"));
    assert.ok(chat.includes("onGoSettings={onGoSettings}"));
  });

  it("设置页支持按 focusField 定位 api_key / monthly_budget", () => {
    assert.ok(settings.includes('document.querySelector(`[data-settings-field="${field}"]`)'));
    assert.ok(settings.includes('field="monthly_budget"'));
    const dataAttrs = settings.match(/data-settings-field=/g) || [];
    assert.ok(dataAttrs.length >= 3, "api_key（两处）+ monthly_budget 均应有 data-settings-field");
  });

  it("CSS 提供重试提示与错误动作样式；后端提供结构化错误 code", () => {
    assert.ok(css.includes(".msg-retry-tip"));
    assert.ok(css.includes(".me-actions"));
    assert.ok(server.includes('"code": "context_too_long"'));
    assert.ok(server.includes('"code": "budget_exceeded"'));
    assert.ok(server.includes('"code": "rate_limited"'));
    assert.ok(server.includes('"code": "invalid_key"'));
  });
});
