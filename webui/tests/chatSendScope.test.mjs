// 回归守卫：useBackendChat 内引用的 *Ref 必须在函数作用域内（参数或局部声明）。
// 此前 retryInfoRef / compactNextRef 定义在 ChatPage 组件体，却被模块级 hook 直接引用，
// 发送时抛 ReferenceError: compactNextRef is not defined（被 catch 吞成「发送失败：后端未响应」）。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const chatPath = path.resolve(__dirname, "../src/components/ChatPage.jsx");
const src = fs.readFileSync(chatPath, "utf8");
// P1-1c：useBackendChat 已拆到 chatHooks.js；调用点仍在 ChatPage.jsx
const hookSrc = fs.readFileSync(path.resolve(__dirname, "../src/components/chatHooks.js"), "utf8");

function extractHook(src) {
  const start = src.indexOf("function useBackendChat({");
  assert.ok(start >= 0, "未找到 useBackendChat");
  const end = src.indexOf("\n// 后端会话 → 左侧列表项", start);
  assert.ok(end > start, "未找到 useBackendChat 结束边界");
  return src.slice(start, end);
}

describe("useBackendChat 作用域回归", () => {
  const hook = extractHook(hookSrc);

  it("hook 内使用的 *Ref 均在参数或局部声明中定义", () => {
    const paramsPart = hook.slice(hook.indexOf("{") + 1, hook.indexOf("}) {"));
    const declared = new Set();
    for (const m of paramsPart.matchAll(/[A-Za-z_$][\w$]*/g)) declared.add(m[0]);
    for (const m of hook.matchAll(/\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=/g)) declared.add(m[1]);
    // 解构赋值：const { a, b } = ...
    for (const m of hook.matchAll(/\b(?:const|let|var)\s*\{([^}]*)\}\s*=/g)) {
      for (const n of m[1].matchAll(/[A-Za-z_$][\w$]*/g)) declared.add(n[0]);
    }
    const used = new Set();
    for (const m of hook.matchAll(/\b([A-Za-z_$][\w$]*Ref)\b/g)) {
      if (m[1] !== "useRef") used.add(m[1]);
    }
    const missing = [...used].filter((n) => !declared.has(n));
    assert.deepEqual(missing, [], "hook 内引用了未定义 ref：" + missing.join(", "));
  });

  it("ChatPage 调用点把 retryInfoRef / compactNextRef 传入 hook", () => {
    const call = src.slice(src.lastIndexOf("useBackendChat({"));
    const callHead = call.slice(0, call.indexOf("});"));
    assert.ok(callHead.includes("retryInfoRef"), "调用点缺少 retryInfoRef");
    assert.ok(callHead.includes("compactNextRef"), "调用点缺少 compactNextRef");
  });

  it("发送失败不再一律误报「后端未响应」", () => {
    assert.ok(src.includes("/failed to fetch|networkerror|load failed|fetch failed|后端服务未连接|请求超时/i"));
  });
});
