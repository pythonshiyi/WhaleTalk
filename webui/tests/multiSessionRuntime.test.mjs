// ── 多会话并发运行时回归 ──────────────────────────────────────────────
// 修复目标：一个会话生成时，其它会话不再被全局 busy 拦住；多个会话各自拥有
// 独立的 store / stream_id / 停止句柄，后台继续跑、完成按自己的会话保存，互不串味。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { createRuntimeManager } from "../src/chatRuntime.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

describe("运行时管理器：每会话独立 store / stream", () => {
  it("新对话是独立 draft；ensureSession 同 id 返回同一 runtime", () => {
    const mgr = createRuntimeManager();
    const d1 = mgr.ensureDraft();
    const d2 = mgr.ensureDraft();
    assert.notEqual(d1.key, d2.key);
    assert.notEqual(d1.store, d2.store);
    // 空且闲置的旧 draft 会被清理
    assert.equal(mgr.getByKey(d1.key), null);
    assert.equal(mgr.getByKey(d2.key), d2);

    const a = mgr.ensureSession("sess-a");
    assert.equal(mgr.ensureSession("sess-a"), a);
    assert.equal(mgr.findBySession("sess-a"), a);
    assert.notEqual(a.store, mgr.ensureSession("sess-b").store);
  });

  it("各会话状态完全隔离：busy / msgs / streamId / 停止句柄 / prompt", () => {
    const mgr = createRuntimeManager();
    const a = mgr.ensureSession("a");
    const b = mgr.ensureSession("b");
    a.store.setBusy(true);
    a.store.setMsgs([{ role: "user", text: "A 的问题" }]);
    a.streamIdRef.current = "st-a";
    a.store.setPrompt({ type: "ask", id: "p-a" });

    assert.equal(b.store.getState().busy, false);
    assert.deepEqual(b.store.getMsgs(), []);
    assert.equal(b.streamIdRef.current, null);
    assert.equal(b.store.getState().promptReq, null);
    assert.notEqual(a.stopSignalRef, b.stopSignalRef);
    assert.notEqual(a.gwSessionRef.current, b.gwSessionRef.current);
  });

  it("draft 绑定后端 session id：store 不变，按键/按会话都能取到同一个 runtime", () => {
    const mgr = createRuntimeManager();
    const draft = mgr.ensureDraft();
    draft.store.setMsgs([{ role: "user", text: "hi" }]);
    draft.store.setBusy(true);
    const before = draft.store;
    mgr.bindSession(draft, "sess-new");
    assert.equal(draft.sessionId, "sess-new");
    assert.equal(draft.sessionIdRef.current, "sess-new");
    assert.equal(mgr.findBySession("sess-new"), draft);
    assert.equal(mgr.getByKey(draft.key), draft);
    assert.equal(draft.store, before, "绑定不得替换 store（视图/流不闪断）");
    assert.equal(mgr.all().filter((r) => r === draft).length, 1, "all() 不得重复列出同一 runtime");
  });

  it("remove / removeSession 清理映射并通知订阅者", () => {
    const mgr = createRuntimeManager();
    let n = 0;
    const off = mgr.subscribe(() => { n += 1; });
    const rt = mgr.ensureSession("x");
    assert.ok(n >= 1);
    const before = n;
    assert.equal(mgr.removeSession("x"), true);
    assert.equal(mgr.findBySession("x"), null);
    assert.equal(mgr.getByKey(rt.key), null);
    assert.ok(n > before);
    off();
    mgr.ensureSession("y");
    assert.equal(n, before + 1);
  });

  it("同一 session id 被另一个 runtime 绑定时移除旧映射（避免双写同一会话）", () => {
    const mgr = createRuntimeManager();
    const old = mgr.ensureSession("dup");
    const draft = mgr.ensureDraft();
    mgr.bindSession(draft, "dup");
    assert.equal(mgr.findBySession("dup"), draft);
    assert.equal(mgr.getByKey(old.key), null);
  });
});

describe("多会话并发接线（源码回归）", () => {
  const chat = read("components/ChatPage.jsx");
  const store = read("chatStore.js");
  const api = read("api.js");
  const sessionList = read("components/SessionList.jsx");
  const app = read("App.jsx");
  const css = read("app.css");

  it("切换会话不再被 busy 拦截，且按 runtime 切换视图", () => {
    const i = chat.indexOf("const onPickSession = async");
    assert.ok(i > 0);
    const block = chat.slice(i, i + 1200);
    assert.ok(!block.includes("if (busy) return"), "onPickSession 不得再被全局 busy 拦截");
    assert.ok(block.includes("runtimeMgr.ensureSession(sid)"), "历史会话切换应取/建自己的 runtime");
    assert.ok(block.includes("if (id == null)"), "新对话应切到独立 draft runtime");
    assert.ok(chat.includes("const switchToFreshDraft = React.useCallback"), "删除/新对话需切全新 draft");
  });

  it("每个 runtime 挂独立 SessionRunner（真实并发流）", () => {
    assert.ok(chat.includes("const SessionRunner = React.memo"));
    assert.ok(chat.includes("useChatBusy(rt.store)"));
    assert.ok(chat.includes("runtimeMgr.all().map((rt) =>"), "所有 runtime 必须常驻挂载运行器");
    assert.ok(chat.includes("const busy = useChatBusy(chatStore)"), "UI busy 只反映当前视图的会话");
    assert.ok(chat.includes("rt.store.setBusy(true)"), "发送只置位所属 runtime 的 busy");
    const call = chat.slice(chat.lastIndexOf("useBackendChat({"));
    const callHead = call.slice(0, call.indexOf("});"));
    for (const token of ["retryInfoRef", "compactNextRef", "pendingRef", "stopSignalRef", "streamIdRef", "onFinished"]) {
      assert.ok(callHead.includes(token), `SessionRunner 调用点缺少 ${token}`);
    }
  });

  it("发送/停止/续写都只操作当前 runtime", () => {
    assert.ok(chat.includes("const rt = activeRtRef.current;"));
    assert.ok(chat.includes("rt.store.setBusy(true)"));
    assert.ok(chat.includes("sessionId: rt.sessionIdRef.current || activeIdRef.current"), "停止按所属会话定位");
    assert.ok(chat.includes("rt.store.setPrompt(null)"), "停止应清理该会话的待确认弹窗");
    const stopBlock = chat.slice(chat.indexOf("const onStop = ()"), chat.indexOf("const switchToFreshDraft"));
    assert.ok(!stopBlock.includes("sessionId: activeIdRef.current,"), "停止不得只按当前视图会话 id 命中");
  });

  it("后台会话完成按自己的 session 保存（不写错会话/不抢当前视图）", () => {
    assert.ok(chat.includes("const handleRunnerFinished = React.useCallback((rt, payload)"));
    assert.ok(chat.includes("const isActive = activeRtRef.current === rt;"));
    assert.ok(chat.includes("const sid0 = rt.sessionIdRef.current || rt.sessionId || \"\";"));
    assert.ok(chat.includes("if (isActive && !activeIdRef.current)"), "只有 active 的新会话才更新 activeId");
    assert.ok(chat.includes("runtimeMgr.bindSession(rt, sid)"));
    assert.ok(chat.includes("rt.historyRef.current = trimHistory(buildHistory("), "续写历史按 runtime 更新");
  });

  it("每个会话独立 promptReq：后台弹窗不盖住当前会话", () => {
    assert.ok(store.includes("promptReq: null"));
    assert.ok(store.includes("setPrompt"));
    assert.ok(store.includes("export function useChatPrompt"));
    assert.ok(chat.includes("const promptReq = useChatPrompt(chatStore)"));
    assert.ok(chat.includes("rt.store.setPrompt"), "Runner 的 onPrompt 应写所属会话的 store");
    assert.ok(!chat.includes("const [promptReq, setPromptReq] = React.useState"));
  });

  it("多流断点表 + 刷新恢复支持多条流；旧单流格式兼容", () => {
    assert.ok(api.includes("export function getActiveStreams"));
    assert.ok(api.includes("ACTIVE_STREAM_TTL"));
    assert.ok(api.includes("clearActiveStream(streamId)"));
    assert.ok(chat.includes("api.getActiveStreams"), "刷新恢复应遍历多条进行中的流");
    assert.ok(chat.includes("api.clearActiveStream(a.stream_id)"), "只清完成的那条流，不误删其它流");
  });

  it("api 多流断点表：两路并发互不覆盖、单条清除不影响其它、兼容旧格式", async () => {
    const mem = {};
    globalThis.localStorage = {
      getItem: (k) => (k in mem ? mem[k] : null),
      setItem: (k, v) => { mem[k] = String(v); },
      removeItem: (k) => { delete mem[k]; },
    };
    globalThis.location = { search: "" };
    const api = await import("../src/api.js");
    api.setActiveStream("st-a", "sess-a");
    api.setActiveStream("st-b", "sess-b");
    const list = api.getActiveStreams();
    assert.equal(list.length, 2);
    assert.deepEqual(new Set(list.map((x) => x.stream_id)), new Set(["st-a", "st-b"]));
    api.clearActiveStream("st-a");
    const rest = api.getActiveStreams();
    assert.deepEqual(rest.map((x) => x.stream_id), ["st-b"], "清一条不得误删另一条");
    // 旧格式（单对象）仍可读取
    mem["whaletalk.active.stream"] = JSON.stringify({ stream_id: "st-legacy", session_id: "s-old", seq: 3, ts: Date.now() });
    assert.deepEqual(api.getActiveStreams().map((x) => x.stream_id), ["st-legacy"]);
    api.clearActiveStream();
    assert.deepEqual(api.getActiveStreams(), []);
  });

  it("新会话拿到后端 id 后立即刷新侧栏列表（避免生成期间不在列表里像消失）", () => {
    const i = chat.indexOf("const handleRunnerSession = React.useCallback");
    assert.ok(i > 0);
    const block = chat.slice(i, i + 1500);
    assert.ok(block.includes("runtimeMgr.bindSession(rt, sid)"));
    assert.ok(block.includes("refreshSessionsRef.current?.()"), "新会话出现必须立刻刷新侧栏");
    assert.ok(block.includes("setTimeout"), "需要兜底二次刷新（列表请求/索引极短竞态）");
  });

  it("侧栏会话列表对运行中会话显示小圆点（含其它标签页后台作业）", () => {
    assert.ok(sessionList.includes("runningIds"));
    assert.ok(sessionList.includes("sl-running"));
    assert.ok(chat.includes("runningIds={runningIds}"));
    assert.ok(app.includes("runningJobs={runningJobs}"));
    assert.ok(css.includes(".sl-running"));
  });
});
