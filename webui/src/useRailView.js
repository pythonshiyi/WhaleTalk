import * as React from "react";
import { normalizeRailView, readRailView, subscribeRailView, writeRailView } from "./toolRail.js";

// 对话内执行过程展示形态：summary（默认，仅一行摘要锚点）| full（正文内联步骤组）。
// 用 useSyncExternalStore 订阅 localStorage 偏好：设置页切换后，已挂载的消息立即跟随；
// SSR / 测试环境没有 localStorage 时退化为默认 summary。
export function useRailView() {
  const view = React.useSyncExternalStore(
    subscribeRailView,
    () => readRailView(),
    () => "summary",
  );
  return [normalizeRailView(view), writeRailView];
}
