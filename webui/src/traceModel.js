// ── 执行时间轴的数据整理（纯函数，便于测试）──
// 设计前提：过程是**状态**，不是内容。它不该长在正文里，而该常驻一侧、
// 可回放、可筛选。这里只做「把原始 steps 变成可渲染的时间轴模型」，
// 不含任何 DOM 逻辑。

/** 单步耗时（秒）；"1.2s" / 1200ms / "—" 都能吃 */
export function stepSeconds(step) {
  if (!step) return 0;
  const raw = step.duration;
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : 0;
  const m = String(raw || "").match(/([\d.]+)/);
  return m ? Number(m[1]) || 0 : 0;
}

/** 一组步骤的汇总：步数 / 失败 / 执行中 / 总耗时 */
export function stepsSummary(steps) {
  const list = (steps || []).filter((s) => s && s.tool);
  const failed = list.filter((s) => s.status === "failed").length;
  const running = list.filter((s) => s.status === "running").length;
  const done = list.filter((s) => s.status === "done").length;
  const seconds = list.reduce((n, s) => n + stepSeconds(s), 0);
  return { count: list.length, done, failed, running, seconds };
}

/** 整个会话的汇总（所有轮次） */
export function traceSummary(turns) {
  const list = (turns || []).filter(Boolean);
  let count = 0, failed = 0, running = 0, seconds = 0;
  for (const t of list) {
    const s = stepsSummary(t.steps);
    count += s.count;
    failed += s.failed;
    running += s.running;
    seconds += s.seconds;
  }
  return { turns: list.length, count, failed, running, seconds };
}

/**
 * 按状态筛选轮次。
 * - "all"    全部（默认）
 * - "failed" 只保留含失败的轮次——排查时最常用的入口
 * - "active" 只保留正在执行的轮次
 * 返回的是**原轮次对象**（不复制），保证点击定位时 taskId 仍可对应消息下标。
 */
export function filterTurns(turns, mode = "all") {
  const list = (turns || []).filter(Boolean);
  if (mode === "failed") return list.filter((t) => stepsSummary(t.steps).failed > 0);
  if (mode === "active") return list.filter((t) => stepsSummary(t.steps).running > 0 || t.streaming);
  return list;
}

/** 秒数展示：<60 用 12.3s，否则 1m23s（避免出现 823.4s 这种读不动的数字） */
export function fmtSeconds(sec) {
  const v = Number(sec) || 0;
  if (v <= 0) return "";
  if (v < 60) return `${v.toFixed(1)}s`;
  const m = Math.floor(v / 60);
  const s = Math.round(v - m * 60);
  return `${m}m${String(s).padStart(2, "0")}s`;
}


/**
 * 执行瀑布：把一组步骤按耗时累计排成进度条模型（纯函数）。
 * 返回 { total: 实际累计秒数, bars: [{ id,name,status,duration,left,width }] }；
 * left/width 为 0-100 的百分比；运行中/无耗时步骤给最小可见权重；总宽度限制在 100% 内。
 */
export function buildWaterfall(steps) {
  const list = (steps || []).filter((s) => s && s.tool);
  if (!list.length) return { total: 0, bars: [] };
  const actual = list.map((s) => stepSeconds(s));
  const weights = list.map((s, i) => (actual[i] > 0 ? actual[i] : (s.status === "running" ? 0.6 : 0.05)));
  const totalW = weights.reduce((a, b) => a + b, 0) || 1;
  let cursor = 0;
  const bars = list.map((s, i) => {
    const left = Math.min(98, (cursor / totalW) * 100);
    cursor += weights[i];
    const width = Math.max(2, Math.min(100 - left, (weights[i] / totalW) * 100));
    return {
      id: s.id || `wf-${i}`,
      name: s.tool,
      status: s.status || "done",
      duration: actual[i],
      left: Math.round(left * 100) / 100,
      width: Math.round(width * 100) / 100,
    };
  });
  return { total: actual.reduce((a, b) => a + b, 0), bars };
}


const STAGE_LABELS = {
  connecting: "连接模型",
  preparing: "理解任务",
  planning: "搭建计划",
  planned: "计划完成",
  awaiting: "等待模型",
  thinking: "深度思考",
  writing: "输出回答",
  tool: "执行工具",
  retrying: "自动重试",
  compacting: "压缩上下文",
};
const STAGE_GROUPS = {
  connecting: "connect",
  preparing: "plan",
  planning: "plan",
  planned: "plan",
  compacting: "plan",
  awaiting: "wait",
  thinking: "think",
  writing: "write",
  tool: "tool",
  retrying: "warn",
};

export function stageLabel(phase) {
  return STAGE_LABELS[phase] || String(phase || "阶段");
}

/**
 * 阶段时间线瀑布：stageLog 里记录各阶段「到达时刻」(elapsed_ms)。
 * 每个阶段的持续时间为「到下一阶段开始」；最后阶段给最小尾部。
 * 连续相同阶段合并；全部缺时间时退化为等宽分段。
 */
export function buildStageWaterfall(stages, opts = {}) {
  const list = (Array.isArray(stages) ? stages : []).filter((s) => s && s.phase);
  if (!list.length) return { total: 0, segments: [] };
  const merged = [];
  for (const s of list) {
    const phase = String(s.phase);
    const t = Math.max(0, Number(s.elapsed_ms) || 0);
    const last = merged[merged.length - 1];
    if (last && last.phase === phase) {
      last.lastT = Math.max(last.lastT, t);
      last.text = s.text || last.text;
    } else {
      merged.push({ phase, t, lastT: t, text: s.text || s.detail || "" });
    }
  }
  const sameTime = merged.length > 1 && merged.every((m) => m.t === merged[0].t);
  const bounds = [];
  merged.forEach((m, i) => {
    const start = sameTime ? i * 1000 : m.t;
    let end;
    if (i + 1 < merged.length) end = sameTime ? (i + 1) * 1000 : merged[i + 1].t;
    else {
      const tail = opts.endMs != null
        ? Math.max(0, Number(opts.endMs) || 0)
        : (sameTime ? (i + 1) * 1000 : m.t + Math.max(400, Math.round(m.t * 0.12)));
      end = Math.max(start + 1, tail);
    }
    end = Math.max(start + 1, end);
    bounds.push({ ...m, start, end });
  });
  const total = bounds[bounds.length - 1].end || 1;
  const segments = bounds.map((b) => {
    const left = Math.min(99, (b.start / total) * 100);
    const width = Math.max(2, Math.min(100 - left, ((b.end - b.start) / total) * 100));
    return {
      phase: b.phase,
      group: STAGE_GROUPS[b.phase] || "wait",
      label: stageLabel(b.phase),
      text: b.text || "",
      start: b.start,
      end: b.end,
      duration: (b.end - b.start) / 1000,
      left: Math.round(left * 100) / 100,
      width: Math.round(width * 100) / 100,
    };
  });
  return { total: Math.round(total) / 1000, segments };
}
