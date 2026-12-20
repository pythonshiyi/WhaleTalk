// ── 多会话并发运行时（纯状态管理，便于单测）────────────────────────────
// 目标：把「当前视图」与「会话生成」解耦。每个会话拥有自己的 chatStore（消息 /
// busy / 生成状态）、stream_id、AbortController、待发消息与保存上下文；切换会话只是
// 换一个视图观察另一个 runtime，后台会话的流继续更新自己的 store，互不串味。
//
// 约束：
// - 同一业务 session_id 只对应一个 runtime（避免两个流写同一会话/同一份保存）；
// - 新对话是独立 draft runtime（key="draft:..."），后端在 `session` 事件里分配
//   真实 session id 后由 bindSession 建立 `session_id → runtime` 映射，store 对象
//   保持不变（视图不闪断，仍在同一流上）；
// - 所有变更通过订阅通知（React 用 useSyncExternalStore 订阅版本号）；单订阅者
//   异常不影响其他订阅者。
import { createChatStore } from "./chatStore.js";
import { newGwSessionId } from "./components/chatPageHelpers.js";

export function createSessionRuntime(key, sessionId = null) {
  const store = createChatStore();
  return {
    key,
    sessionId: sessionId ? String(sessionId) : null,
    store,
    msgsRef: store.msgsRef,
    sessionIdRef: { current: sessionId ? String(sessionId) : null },
    streamIdRef: { current: null },
    stopSignalRef: { current: null },
    pendingRef: { current: { text: "", images: [], files: [] } },
    historyRef: { current: [] },
    continueRef: { current: { active: false, idx: -1 } },
    gwSessionRef: { current: newGwSessionId() },
    costConfirmedRef: { current: false },
    retryInfoRef: { current: null },
    compactNextRef: { current: false },
    autoAllowRef: { current: new Set() },
    starsRef: { current: new Set() },
    pinsRef: { current: new Set() },
    // 会话从后端加载的状态：loaded=true 后切回直接展示内存消息（含正在流式的部分），
    // 不再用后端落盘的半截数据覆盖；loading 用于合并并发的重复打开请求。
    loaded: false,
    loading: null,
    // 发送时快照的运行配置：后台流完成保存时不能读取「当前视图」的模式/角色。
    chatMode: "task",
    webSearch: false,
    quietMode: false,
    personaId: "",
    persona: "",
    title: "",
    createdAt: Date.now(),
  };
}

export function createRuntimeManager() {
  let version = 0;
  let seq = 0;
  const listeners = new Set();
  const byKey = new Map();
  const bySession = new Map();

  const emit = () => {
    version += 1;
    for (const fn of Array.from(listeners)) {
      try { fn(); } catch { /* 单个订阅者异常隔离 */ }
    }
  };
  const subscribe = (fn) => {
    listeners.add(fn);
    return () => { listeners.delete(fn); };
  };
  const getVersion = () => version;

  const _newKey = (prefix) => `${prefix}:${++seq}:${Date.now().toString(36)}`;

  const getByKey = (key) => byKey.get(String(key || "")) || null;
  const findBySession = (sid) => {
    const s = String(sid || "").trim();
    return s ? (bySession.get(s) || null) : null;
  };

  /** 新建一个独立的新对话运行时（不复用旧 draft）；顺手清掉既空又闲置的旧 draft */
  const ensureDraft = ({ silent = false } = {}) => {
    for (const [k, rt] of Array.from(byKey.entries())) {
      if (rt.sessionId) continue;
      if (rt.store.getState().busy) continue;
      if ((rt.msgsRef.current || []).length > 0 || rt.loaded) continue;
      byKey.delete(k);
    }
    const key = _newKey("draft");
    const rt = createSessionRuntime(key, null);
    byKey.set(key, rt);
    if (!silent) emit();
    return rt;
  };

  /** 取已有会话的运行时；没有则创建一个空壳（由调用方加载/绑定） */
  const ensureSession = (sid, { silent = false } = {}) => {
    const s = String(sid || "").trim();
    if (!s) return null;
    let rt = bySession.get(s);
    if (rt) return rt;
    rt = createSessionRuntime(`s:${s}`, s);
    byKey.set(rt.key, rt);
    bySession.set(s, rt);
    if (!silent) emit();
    return rt;
  };

  /** 后端分配真实 session id 后：把 draft/临时 runtime 绑定到该会话（store 不变） */
  const bindSession = (rt, sid, { silent = false } = {}) => {
    const s = String(sid || "").trim();
    if (!rt || !s) return rt;
    const existing = bySession.get(s);
    if (existing === rt && rt.sessionId === s) return rt;
    if (existing && existing !== rt) {
      // 理论上同一会话 id 唯一；若历史残留了另一个空壳，移除其映射避免双写。
      byKey.delete(existing.key);
    }
    rt.sessionId = s;
    rt.sessionIdRef.current = s;
    bySession.set(s, rt);
    if (!silent) emit();
    return rt;
  };

  const remove = (rtOrKey, { silent = false } = {}) => {
    const rt = typeof rtOrKey === "string" ? byKey.get(rtOrKey) : rtOrKey;
    if (!rt) return false;
    byKey.delete(rt.key);
    if (rt.sessionId && bySession.get(rt.sessionId) === rt) bySession.delete(rt.sessionId);
    // 清掉可能残留的其它 session 映射（防御性）
    for (const [sid, r] of Array.from(bySession.entries())) {
      if (r === rt) bySession.delete(sid);
    }
    if (!silent) emit();
    return true;
  };

  const removeSession = (sid, opts) => {
    const rt = findBySession(sid);
    return rt ? remove(rt, opts) : false;
  };

  /** 所有 runtime（byKey 与 bySession 去重）；用于挂载独立 SessionRunner */
  const all = () => {
    const seen = new Set();
    const out = [];
    for (const rt of bySession.values()) {
      if (!seen.has(rt)) { seen.add(rt); out.push(rt); }
    }
    for (const rt of byKey.values()) {
      if (!seen.has(rt)) { seen.add(rt); out.push(rt); }
    }
    return out;
  };

  return {
    subscribe,
    getVersion,
    getByKey,
    findBySession,
    ensureDraft,
    ensureSession,
    bindSession,
    remove,
    removeSession,
    all,
  };
}
