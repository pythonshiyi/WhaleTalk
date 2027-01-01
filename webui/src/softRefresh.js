// ── 应用内原生刷新（Soft Refresh）────────────────────────────
// 浏览器刷新（F5 / Ctrl+R）会重载整个文档：页面状态、已打开的插件标签、流式任务视图
// 全部重置。这里提供一套轻量事件总线：各页面/组件订阅后只重新拉取自己的数据，
// 不卸载组件、不重启任务、不关闭插件 iframe。

export const SOFT_REFRESH_EVENT = "whaletalk:soft-refresh";

export function emitSoftRefresh(detail = {}) {
  if (typeof window === "undefined") return;
  try {
    window.dispatchEvent(new CustomEvent(SOFT_REFRESH_EVENT, {
      detail: { ts: Date.now(), source: "manual", ...detail },
    }));
  } catch { /* 事件派发失败不影响业务 */ }
}

export function onSoftRefresh(handler) {
  if (typeof window === "undefined" || typeof handler !== "function") return () => {};
  const listener = (e) => {
    try { handler((e && e.detail) || {}); } catch { /* 单个订阅者异常不影响其它页面 */ }
  };
  window.addEventListener(SOFT_REFRESH_EVENT, listener);
  return () => window.removeEventListener(SOFT_REFRESH_EVENT, listener);
}
