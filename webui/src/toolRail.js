// ── 执行过程的展示策略（纯函数，便于测试）──
//
// 展示形态（v3.24 起）：
//   · summary（默认）——对话里只留「一行摘要锚点」，不展开任何步骤；
//     点击锚点打开右栏「过程」页签并定位到该轮。执行明细属于运行时仪表，
//     不该挤压「思考过程 / 回答正文」。
//   · full            —— 保留旧的正文内联步骤组：默认折叠，失败 / 执行中展开，
//     用户手动展开后记住偏好（给确实喜欢在正文里看时序穿插的用户）。
//
// 关键细节：full 模式的展开判定只在**组件挂载时**做一次（见 StepGroup 的 useState
// 惰性初始化），不随 streaming 状态实时重算。原因是一轮里工具是分段的：第 1 个工具
// 跑完、模型思考、第 2 个工具才启动——中间存在「全部 done」的瞬间。若实时重算，面板
// 会在两次工具调用之间反复折叠/展开，闪烁得非常难受。

export const RAIL_PREF_KEY = "whaletalk.railOpen";
export const RAIL_VIEW_KEY = "whaletalk.railView"; // "summary"(默认) | "full"

/** 归一展示形态：只认 "full"，其余一律退回默认 "summary" */
export function normalizeRailView(v) {
  return v === "full" ? "full" : "summary";
}

const railViewListeners = new Set();

/** 读取展示形态偏好；存储不可用或未设置时退化为 summary */
export function readRailView(storage) {
  const st = storageOf(storage);
  if (!st) return "summary";
  try {
    return normalizeRailView(st.getItem(RAIL_VIEW_KEY));
  } catch {
    return "summary";
  }
}

/** 写入展示形态偏好（summary 时删除键，保持默认值不落存储） */
export function writeRailView(view, storage) {
  const v = normalizeRailView(view);
  const st = storageOf(storage);
  if (st) {
    try {
      if (v === "full") st.setItem(RAIL_VIEW_KEY, "full");
      else st.removeItem(RAIL_VIEW_KEY);
    } catch {
      /* 存储不可用时仅本次生效 */
    }
  }
  for (const fn of railViewListeners) {
    try { fn(); } catch { /* 订阅者异常不影响其他订阅者 */ }
  }
  return v;
}

/** 订阅展示形态变化（供 useSyncExternalStore 使用） */
export function subscribeRailView(fn) {
  railViewListeners.add(fn);
  return () => railViewListeners.delete(fn);
}

/** 该执行组挂载时是否默认展开（不含用户偏好；偏好由 StepGroup 叠加） */
export function shouldOpenByDefault(steps) {
  const list = (steps || []).filter((t) => t && t.tool);
  return list.some((t) => t.status === "failed" || t.status === "running");
}

/**
 * 折叠态下的工具名摘要：`web_search · read_file +2`
 * 目的：折叠不等于信息丢失——用户不展开也能知道「它干了什么类型的事」。
 */
export function railPreview(steps, max = 3) {
  const names = [];
  for (const t of steps || []) {
    if (!t || !t.tool) continue;
    const n = String(t.tool);
    if (!names.includes(n)) names.push(n);
  }
  if (!names.length) return "";
  const head = names.slice(0, max).join(" · ");
  return names.length > max ? `${head} +${names.length - max}` : head;
}

// ── 用户偏好：手动展开过一次，就记住「我习惯看过程」 ──
// 折叠是默认值，不是教条。用户手动展开后，历史会话也按展开呈现——这比让他
// 每轮点一次更符合直觉。存储不可用（隐私模式）时静默退化为默认行为。

function storageOf(s) {
  if (s) return s;
  try {
    return typeof localStorage !== "undefined" ? localStorage : null;
  } catch {
    return null;          // 存储被禁用时访问会抛 SecurityError
  }
}

/** 读取「总是展开执行过程」偏好 */
export function readRailPref(storage) {
  const st = storageOf(storage);
  if (!st) return false;
  try {
    return st.getItem(RAIL_PREF_KEY) === "1";
  } catch {
    return false;
  }
}

/** 记录偏好；传 false 表示用户主动收起，恢复「默认折叠」 */
export function writeRailPref(open, storage) {
  const st = storageOf(storage);
  if (!st) return;
  try {
    if (open) st.setItem(RAIL_PREF_KEY, "1");
    else st.removeItem(RAIL_PREF_KEY);
  } catch {
    /* 存储不可用时仅本次生效 */
  }
}

/** 合并后的初始展开判定：失败 > 用户偏好 > 是否在执行中 */
export function initialRailOpen(steps, pref = false) {
  const list = (steps || []).filter((t) => t && t.tool);
  if (list.some((t) => t.status === "failed")) return true;   // 失败永远展开
  return pref || shouldOpenByDefault(list);
}
