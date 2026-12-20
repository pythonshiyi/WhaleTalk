// P1-1c：从 ChatPage.jsx 抽出的纯辅助（id 生成 / 落盘消息链 / 阶段裁剪）与流式派生计算。
// 无组件状态、无副作用（除 crypto 随机与 Date），可独立单测；路径相对 components/ 目录。
import { unwrapLongText } from "../longTextUtil.js";
import extractProducts from "../extractProducts.js";

export function mq(query) {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia(query).matches
    : false;
}

// 工具参数中的「路径类」键：这些键的值若为绝对路径，视为本会话产物来源。
export const PRODUCT_PATH_KEYS = ["path", "output", "file", "filename", "dst", "dest", "target", "dir", "out"];

// 阶段时间线落盘格式（与后端 _save_session 白名单字段一致，控制大小）
export function toSavedStages(log) {
  if (!Array.isArray(log) || !log.length) return null;
  const rows = [];
  for (const s of log.slice(-96)) {
    if (!s || !s.phase) continue;
    const row = { phase: String(s.phase).slice(0, 24), elapsed_ms: Math.max(0, Number(s.elapsed_ms) || 0) };
    const txt = String(s.text || "").trim().slice(0, 60);
    if (txt) row.text = txt;
    rows.push(row);
  }
  return rows.length ? rows : null;
}

// 落盘用消息链：与 buildMessageChain 结构一致，但额外携带 usage/metrics（速率统计），
// 且**仅用于保存**——绝不送入模型（避免未知字段导致 API 400）。
export function toSaveMessages(msgs) {
  const out = [];
  for (const m of msgs || []) {
    if (m.local) continue; // 本地提示消息（插件执行结果等）：仅 UI 展示，不落盘、不进模型
    if (m.role === "user") {
      const um = { role: "user", content: unwrapLongText(m.text || "") };
      // 附件与正文分开存储：content 保持纯文本（回显不乱），images/files 供重载回显 +
      // 继续对话时 buildMessageChain 重新拼出附件引用。绝不把 files 送进模型字段。
      if (m.images && m.images.length) um.images = m.images;
      if (m.files && m.files.length) {
        um.files = m.files
          .filter((f) => f && f.path)
          .map((f) => ({ path: f.path, name: f.name, size: f.size }));
      }
      out.push(um);
    } else if (m.role === "assistant") {
      const am = { role: "assistant", content: unwrapLongText(m.text || "") };
      if (m.think) am.reasoning_content = m.think;
      if (m.segs && m.segs.length) am.segs = m.segs;
      if (m.usage) am.usage = m.usage;
      if (m.metrics) am.metrics = m.metrics;
      const _stg = toSavedStages(m.stageLog);
      if (_stg) am.stages = _stg;
      if (m.tools && m.tools.length) {
        am.tool_calls = m.tools.map((t, i) => ({
          id: `call_${i}`,
          type: "function",
          function: { name: t.tool, arguments: JSON.stringify(t.args || {}) },
        }));
        out.push(am);
        m.tools.forEach((t, i) => {
          out.push({ role: "tool", tool_call_id: `call_${i}`, name: t.tool, content: String(t.result || "").slice(0, 4000) });
        });
      } else {
        out.push(am);
      }
    }
  }
  return out;
}

// 网关会话 id（不透明、按会话稳定）：供 OpenCode Go/Zen 的 x-opencode-session
// 做路由/缓存亲和；与业务会话 id 无关，仅本标签页内有效。
export function newGwSessionId() {
  try {
    if (window.crypto && window.crypto.randomUUID) return "wt-" + window.crypto.randomUUID();
  } catch { /* 忽略 */ }
  return "wt-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12);
}

// 一次生成的稳定标识：后端据此把生成交给独立作业——切换页面/多标签页都不会
// 中断，同 id 的重复请求视为订阅同一作业（不会重复跑一遍生成）。每「轮」生成一个。
export function newStreamId() {
  try {
    if (window.crypto && window.crypto.randomUUID) return "st-" + window.crypto.randomUUID();
  } catch { /* 忽略 */ }
  return "st-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12);
}


export function computeLiveActivity(msgs) {
  const mapSteps = (last) => (last.tools || []).map((t) => ({
    tool: t.tool || "?",
    status: t.status || (last.streaming ? "running" : "done"),
    duration: t.duration,
    result: t.result,
    args: t.args,
    argsText: t.args ? JSON.stringify(t.args).slice(0, 200) : undefined,
  }));
  const turns = [];
  msgs.forEach((m, i) => {
    if (!m || m.role !== "assistant") return;
    const hasStages = !!(Array.isArray(m.stageLog) && m.stageLog.length);
    if (!((m.tools && m.tools.length > 0) || m.streaming || hasStages)) return;
    const steps = mapSteps(m);
    const failed = steps.filter((s) => s.status === "failed").length;
    turns.push({
      taskId: i,
      time: m.time || "",
      steps,
      stages: Array.isArray(m.stageLog) ? m.stageLog : [],
      total_ms: Number((m.metrics && m.metrics.total_ms) || 0) || 0,
      streaming: !!m.streaming,
      failed,
      label: m.streaming ? "AI 正在执行" : failed ? "含失败步骤" : "已完成",
    });
  });
  if (!turns.length) return { steps: [], streaming: false, text: "", taskId: -1, turns: [] };
  const last = turns[turns.length - 1];
  return {
    steps: last.steps,
    streaming: last.streaming,
    text: msgs[last.taskId]?.text || "",
    taskId: last.taskId,
    label: last.streaming ? "AI 正在执行" : "最近一次工具调用",
    turns,
  };
}

export function computeLiveProducts(msgs) {
  const seen = new Set();
  const list = [];
  for (let i = msgs.length - 1; i >= 0; i--) {
    const m = msgs[i];
    if (!m || m.role === "user") continue;
    const textParts = [m.text || ""];
    (m.tools || []).forEach((t) => {
      if (t.result) textParts.push(String(t.result));
      const a = t.args;
      if (a && typeof a === "object") {
        for (const k of PRODUCT_PATH_KEYS) if (a[k]) textParts.push(String(a[k]));
        if (Array.isArray(a.paths)) textParts.push(a.paths.join("\n"));
        if (typeof a.code === "string") textParts.push(a.code);
      }
    });
    const paths = extractProducts(textParts.join("\n"), 0);
    for (const p of paths) {
      if (seen.has(p)) continue;
      seen.add(p);
      list.push({ path: p, name: String(p).split(/[\\/]/).pop(), at: i, from: m.role });
    }
  }
  return list;
}

export function computeSessionStats(msgs) {
  const usage = { prompt: 0, completion: 0, cache_hit: 0, cache_miss: 0 };
  let gen_ms = 0;
  let total_ms = 0;
  let ttft = null;
  let turns = 0;
  for (const m of msgs) {
    if (!m || m.role !== "assistant") continue;
    turns += 1;
    const mt = m.metrics || {};
    const u = (mt.prompt || mt.completion) ? mt : (m.usage || {});
    usage.prompt += u.prompt || 0;
    usage.completion += u.completion || 0;
    usage.cache_hit += u.cache_hit || 0;
    usage.cache_miss += u.cache_miss || 0;
    if (mt.gen_ms || mt.total_ms || mt.ttft_ms != null) {
      gen_ms += mt.gen_ms || 0;
      total_ms += mt.total_ms || 0;
      if (ttft == null && mt.ttft_ms != null) ttft = mt.ttft_ms;
    }
  }
  const tps = gen_ms > 50 ? Math.round((usage.completion / (gen_ms / 1000)) * 10) / 10 : 0;
  return { usage, gen_ms, total_ms, ttft, tps, turns };
}
