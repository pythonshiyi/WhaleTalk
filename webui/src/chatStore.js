// 流式会话外部状态仓库：把高频变化的 msgs / busy / genState / genTps 从 ChatPage
// 根组件抽离，只有真正订阅的子树（消息列表 / 状态栏 / 活动面板）在增量刷新时重渲染，
// 顶栏、侧栏、输入区与各类弹层不再随每个流式 token 重渲染。
//
// 说明：
// - setMsgs 同步更新快照并通知订阅者；msgsRef.current 直接读写同一份状态，保证
//   流式回调 / 保存兜底 / 续写立即拿到最新消息（不依赖 React 提交时机）。
// - 所有 setter 返回前不抛异常；订阅者异常隔离，不影响其它订阅者。
import * as React from "react";

export function createChatStore() {
  let state = {
    msgs: [],
    busy: false,
    genState: { on: false, text: "" },
    genTps: 0,
    // 待处理交互（ask / approval / plan / 费用确认）：每个会话独立持有，
    // 后台会话的弹窗不会盖在当前正在看的会话上；切回该会话时自然出现。
    promptReq: null,
  };
  const listeners = new Set();

  const emit = () => {
    for (const fn of Array.from(listeners)) {
      try { fn(); } catch { /* 单个订阅者异常不影响其它订阅者 */ }
    }
  };

  const getState = () => state;

  const subscribe = (fn) => {
    listeners.add(fn);
    return () => { listeners.delete(fn); };
  };

  const setMsgs = (updater) => {
    const prev = state.msgs;
    const next = typeof updater === "function" ? updater(prev) : updater;
    if (next === prev) return;
    state = { ...state, msgs: next };
    emit();
  };

  const setBusy = (v) => {
    const next = typeof v === "function" ? v(state.busy) : v;
    if (next === state.busy) return;
    state = { ...state, busy: next };
    emit();
  };

  const setGenState = (v) => {
    const next = typeof v === "function" ? v(state.genState) : v;
    if (!next || (next.on === state.genState.on && next.text === state.genState.text)) return;
    state = { ...state, genState: { on: !!next.on, text: String(next.text || "") } };
    emit();
  };

  const setGenTps = (v) => {
    const next = typeof v === "function" ? v(state.genTps) : v;
    if (next === state.genTps) return;
    state = { ...state, genTps: next };
    emit();
  };

  const setPrompt = (v) => {
    if (v === state.promptReq) return;
    state = { ...state, promptReq: v || null };
    emit();
  };

  const msgsRef = {
    get current() { return state.msgs; },
    set current(v) { setMsgs(v); },
  };

  return {
    getState,
    getMsgs: () => state.msgs,
    subscribe,
    setMsgs,
    setBusy,
    setGenState,
    setGenTps,
    setPrompt,
    msgsRef,
  };
}

// 细粒度选择器 hooks：每个 hook 只返回对应切片，只有该切片变化时才触发订阅组件重渲染。
function useSlice(store, getSlice) {
  return React.useSyncExternalStore(store.subscribe, () => getSlice(), () => getSlice());
}

export function useChatMsgs(store) {
  return useSlice(store, () => store.getState().msgs);
}
export function useChatBusy(store) {
  return useSlice(store, () => store.getState().busy);
}
export function useChatGenState(store) {
  return useSlice(store, () => store.getState().genState);
}
export function useChatGenTps(store) {
  return useSlice(store, () => store.getState().genTps);
}
export function useChatPrompt(store) {
  return useSlice(store, () => store.getState().promptReq);
}
