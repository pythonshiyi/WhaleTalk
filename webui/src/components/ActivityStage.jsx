import React from "react";
import { Icon } from "./icons.jsx";

// 各阶段的展示元数据：图标 / 色调 / 标题 / 兜底说明
const PHASES = {
  connecting: { icon: "server", tone: "brand", title: "连接模型网关", hint: "建立安全会话并准备模型上下文" },
  preparing: { icon: "layers", tone: "ai", title: "理解任务", hint: "分析目标、附件与历史上下文" },
  planning: { icon: "git-branch", tone: "ai", title: "搭建执行计划", hint: "拆解目标 → 编排步骤 → 分配依赖" },
  planned: { icon: "check", tone: "ok", title: "执行计划已生成", hint: "即将进入任务执行" },
  awaiting: { icon: "cpu", tone: "brand", title: "模型准备响应", hint: "首字即将到达" },
  thinking: { icon: "brain", tone: "ai", title: "模型正在深度思考", hint: "分析问题并推导解法" },
  writing: { icon: "sparkles", tone: "brand", title: "正在输出回答", hint: "结果将逐字实时呈现" },
  tool: { icon: "terminal", tone: "warn", title: "正在执行工具", hint: "调用本地能力并等待回执" },
  retrying: { icon: "refresh", tone: "warn", title: "网关繁忙，自动重试", hint: "稍后自动重新发起请求" },
  compacting: { icon: "archive", tone: "ai", title: "正在压缩上下文", hint: "摘要早期对话并保留关键约束" },
};

// 规划阶段的「搭建动画」节点：由后端阶段事件驱动循环点亮，让等待过程可感知
const PLAN_NODES = ["理解目标", "拆解步骤", "编排依赖", "准备执行"];

function fmtSecs(n) {
  const s = Math.max(0, Math.floor(Number(n) || 0));
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m${String(s % 60).padStart(2, "0")}s`;
}

export default function ActivityStage({ stage, compact = false }) {
  const phase = String((stage && stage.phase) || "awaiting");
  const meta = PHASES[phase] || PHASES.awaiting;
  const startedAtRef = React.useRef(Date.now());
  const [now, setNow] = React.useState(() => Date.now());
  React.useEffect(() => {
    const iv = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(iv);
  }, []);
  const secs = (now - startedAtRef.current) / 1000;
  const chars = Number(stage && stage.chars) || 0;
  const steps = Number(stage && stage.steps) || 0;
  const planning = phase === "planning" || phase === "preparing" || phase === "planned";
  const planDone = phase === "planned";

  // compact：对话正文里的单行等待条。完整阶段信息由右栏「活动 / 过程」承担，
  // 思考/回答内容出现后不再用大卡片挤压阅读区。
  if (compact) {
    const sub = stage && stage.text && stage.text !== meta.title ? stage.text : "";
    return (
      <div
        className={`act-stage act-compact act-${meta.tone} act-phase-${phase}`}
        role="status"
        aria-live="polite"
      >
        <span className="act-c-ic" aria-hidden="true"><Icon name={meta.icon} size={12} /></span>
        <span className="act-title">{meta.title}</span>
        {sub && <span className="act-c-sub" title={meta.hint}>{sub}</span>}
        <span className="act-dots" aria-hidden="true"><i /><i /><i /></span>
        <span className="act-time" title="当前阶段已耗时">⏱ {fmtSecs(secs)}</span>
      </div>
    );
  }

  return (
    <div
      className={`act-stage act-${meta.tone} act-phase-${phase}${planning ? " act-planning" : ""}${planDone ? " act-plan-done" : ""}`}
      role="status"
      aria-live="polite"
    >
      <div className="act-orb" aria-hidden="true">
        <svg viewBox="0 0 64 64">
          <circle className="act-ring act-ring-1" cx="32" cy="32" r="27" />
          <circle className="act-ring act-ring-2" cx="32" cy="32" r="20" />
          <circle className="act-core" cx="32" cy="32" r="7" />
          <circle className="act-sat" cx="32" cy="5" r="2.6" />
        </svg>
        <span className="act-orb-ic"><Icon name={meta.icon} size={15} /></span>
      </div>

      <div className="act-main">
        <div className="act-row">
          <span className="act-title">{meta.title}</span>
          <span className="act-dots" aria-hidden="true"><i /><i /><i /></span>
          <span className="act-time" title="当前阶段已耗时">⏱ {fmtSecs(secs)}</span>
        </div>
        <div className="act-sub">
          {(stage && stage.text && stage.text !== meta.title) ? stage.text : ""}
          {stage && stage.text && stage.text !== meta.title && (stage.detail || meta.hint) ? " · " : ""}
          {(stage && stage.detail) || meta.hint}
        </div>

        {planning && (
          <div className="act-build" aria-hidden="true">
            {PLAN_NODES.map((label, i) => (
              <React.Fragment key={label}>
                {i > 0 && <span className="act-link" style={{ "--i": i }} />}
                <span className="act-node" style={{ "--i": i }}>
                  <i>{planDone ? "✓" : ""}</i>
                  {label}
                </span>
              </React.Fragment>
            ))}
          </div>
        )}

        {phase === "planning" && chars > 0 && (
          <div className="act-draft">
            <span className="act-draft-bar"><i /></span>
            已起草 {chars} 字执行草案…
          </div>
        )}
        {planDone && steps > 0 && (
          <div className="act-draft act-draft-done">共 {steps} 步已编排完成，开始执行</div>
        )}
      </div>

      <span className="act-scan" aria-hidden="true" />
    </div>
  );
}
