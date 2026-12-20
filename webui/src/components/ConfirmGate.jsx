import React from "react";
import { useFocusTrap } from "../useFocusTrap.js";
import { Icon } from "./icons.jsx";

// ── 确认门 / 面向用户选择器（对齐真实项目：ask_user 询问 + 审批）──
// type: "ask" | "approval"
// 一次显示一个；用户响应后调用 onRespond(payload)。
//
// 设计要点（紧急修复 v3.9.1）：
// 1) ask 支持 options：AI 给出一组可点选答案 → 呈现「标准面向用户选择器」，
//    用户一键拍板；无 options 时回退自由文本输入。
// 2) 任何弹窗都可关闭：右上角 ✕ + 点击遮罩即取消（ask=跳过 / approval=拒绝），
//    杜绝"全屏弹窗无法关闭/无法选择"的历史卡死问题。
// 3) 倒计时归零后端会按「未回答」超时回传（ASK_TIMEOUT），界面同时给出明确的
//    「结束/再等」出口——前后端都不会让 AI 工具循环永久阻塞。
// 4) 旧的"白名单"申请对话框已废弃：黑名单主导架构下后端一律放行、不再发
//    对应 SSE 事件，此处已无该类型分支（回归门禁锁定，勿加回）。

const ASK_TIMEOUT_S = 180;   // 与后端 ASK_TIMEOUT 对齐（仅展示用倒计时）

// 谨慎模式下审批卡：把参数格式化为逐行键值，高风险键（命令/路径/URL/代码/SQL）高亮展示
const HIGH_RISK_TOOLS = new Set([
  "run_python", "run_command", "pip_install", "write_file", "edit_file", "delete_file",
  "batch_rename", "restore_snapshot", "database_execute", "send_email", "publish_draft",
  "self_evolve", "create_capability", "start_process", "stop_process",
  "rpa_click", "rpa_type", "rpa_hotkey", "rpa_control", "rpa_uia", "rpa_flow",
  "screen_find_click", "vision_loop",
]);
const HIGH_RISK_KEYS = new Set(["command", "cmd", "cmdline", "path", "file", "file_path",
  "src", "dst", "dest", "url", "code", "script", "query", "sql", "args", "argv"]);

function formatConfirmArgs(raw) {
  const s = String(raw || "").slice(0, 1600);
  try {
    const obj = JSON.parse(s);
    if (obj && typeof obj === "object" && !Array.isArray(obj)) {
      const rows = Object.entries(obj);
      if (rows.length) {
        return rows.map(([k, v]) => {
          const val = typeof v === "string" ? v : JSON.stringify(v);
          const hi = HIGH_RISK_KEYS.has(String(k).toLowerCase());
          return (
            <div key={k} className={`ca-row ${hi ? "ca-row-hi" : ""}`}>
              <span className="ca-k">{k}</span>
              <span className="ca-v">{String(val).slice(0, 900)}</span>
            </div>
          );
        });
      }
    }
  } catch { /* 非 JSON：原样展示 */ }
  return <div className="ca-raw">{s}</div>;
}

export default function ConfirmGate({ req, onRespond }) {
  const [answer, setAnswer] = React.useState("");
  const [sel, setSel] = React.useState([]); // 多选已勾选项（字符串数组）
  const [seconds, setSeconds] = React.useState(ASK_TIMEOUT_S);
  const [planSteps, setPlanSteps] = React.useState([]); // ③b 计划步骤（可编辑 args）
  const [remember, setRemember] = React.useState(false);

  // 切换请求时重置
  React.useEffect(() => {
    if (!req) return;
    setAnswer("");
    setSel([]);
    setSeconds(ASK_TIMEOUT_S);
    setRemember(false);
    setPlanSteps(Array.isArray(req.steps)
      ? req.steps.map((s) => ({
          name: String((s && s.name) || ""),
          args: typeof (s && s.args) === "string" ? s.args : JSON.stringify((s && s.args) || {}, null, 0),
        }))
      : []);
  }, [req]);

  // 倒计时
  React.useEffect(() => {
    if (!req) return;
    const iv = setInterval(() => setSeconds((s) => Math.max(0, s - 1)), 1000);
    return () => clearInterval(iv);
  }, [req]);

  // 焦点陷阱：Tab 只在弹窗内循环，关闭后归还焦点
  const cardRef = React.useRef(null);
  useFocusTrap(cardRef, !!req);

  if (!req) return null;

  const expired = seconds === 0;
  // 归一 type：SSE 事件本身带 type="ask_request"/"approval_request"，而 ChatPage 拼
  // `{ type:"ask", ...ev }` 时会被 ...ev 里的 type 覆盖成 "ask_request"。故这里同时
  // 认语义名(ask/approval)与原始 SSE 名(ask_request/approval_request)，避免误判成
  // approval 分支导致响应格式错配 → 后端 _respond 判空拒绝 → AI 永久等待（历史卡死根因）。
  const rt = String(req.type || "");
  const isAsk = rt === "ask" || rt === "ask_request";
  const isApproval = rt === "approval" || rt === "approval_request";
  const isPlan = rt === "plan" || rt === "plan_request";
  const isConfirm = rt === "confirm";
  const options = isAsk && Array.isArray(req.options) && req.options.length ? req.options.slice(0, 6) : null;
  // 多选：仅当 AI 声明 multi 且有 options 时启用（否则单选一点即提交）
  const multi = !!(isAsk && options && (req.multi === true || req.multi === "true"));

  const toggleSel = (opt) => {
    setSel((prev) => (prev.includes(opt) ? prev.filter((x) => x !== opt) : [...prev, opt]));
  };

  const finish = (payload) => {
    try { onRespond(payload); } catch (e) { /* 上层兜底 */ }
  };

  // 用户主动关闭（✕ 或点击遮罩）
  const dismiss = () => {
    if (isConfirm) finish({ confirm: false });
    else if (isPlan) finish({ id: req.id, approve: false });
    else if (isAsk) finish({ id: req.id, answer: "（用户跳过了该询问）" });
    else finish({ id: req.id, allow: false, reason: "用户关闭了请求框" });
  };

  const handleMaskClick = (e) => {
    if (e.target === e.currentTarget) dismiss(); // 仅点遮罩空白处取消，点卡片不触发
  };

  return (
    <div className="confirm-mask" onClick={handleMaskClick}>
      <div ref={cardRef} className="confirm-card" role="dialog" aria-modal="true"
        aria-label={isConfirm ? "费用确认" : isAsk ? "Agent 询问" : isPlan ? "工具计划确认" : "权限确认"}>
        <div className="confirm-head">
          <b><Icon name={isConfirm ? "activity" : isAsk ? "help" : isPlan ? "activity" : "shield"} size={15} /> {isConfirm ? "费用确认" : isAsk ? "Agent 需要你确认" : isPlan ? "工具计划确认" : "权限请求"}</b>
          <span className="confirm-head-right">
            <span className={`confirm-timer ${expired ? "confirm-timer-over" : ""}`}>
              {expired ? "已超时" : `${seconds}s`}
            </span>
            <button className="confirm-x" title="关闭并跳过" aria-label="关闭" onClick={dismiss}><Icon name="x" size={14} /></button>
          </span>
        </div>

        {isConfirm ? (
          // 任务级成本预检（后端 _cost_gate 发 needs_confirmation）：确认后前端带
          // cost_confirmed 重发同一条消息；取消则不发送、不产生空回复。
          <>
            <div className="confirm-prompt">{req.message || "本次请求预估费用超过阈值，确认后继续。"}</div>
            {(req.estimated_cost != null || req.threshold != null) && (
              <div className="confirm-note">
                预估 ¥{Number(req.estimated_cost || 0).toFixed(2)} · 阈值 ¥{Number(req.threshold || 0).toFixed(2)}
                （可在「设置 → 通知与安全」调整）
              </div>
            )}
            <div className="confirm-foot">
              <button className="confirm-btn" onClick={dismiss}>取消</button>
              <button className="confirm-btn confirm-primary" onClick={() => finish({ confirm: true })}>
                确认并继续
              </button>
            </div>
          </>
        ) : expired ? (
          // 超时：给出明确收尾，避免"卡死无出口"
          <div className="confirm-timeout-actions">
            <p className="confirm-prompt">已超时，请选择是否继续等待 AI 处理？</p>
            <div className="confirm-foot">
              <button className="confirm-btn" onClick={dismiss}>结束该次询问</button>
              <button className="confirm-btn confirm-primary" onClick={() => { setSeconds(ASK_TIMEOUT_S); }}>
                再等 {ASK_TIMEOUT_S}s
              </button>
            </div>
          </div>
        ) : isAsk ? (
          <>
            <div className="confirm-prompt">{req.prompt}</div>

            {options ? (
              // ── 标准面向用户选择器 ──
              // 单选：点一下即提交；多选(multi)：勾选多项后点「确认选择」一次提交
              <>
                <div className={`confirm-options ${multi ? "confirm-options-multi" : ""}`}>
                  {options.map((opt, i) => (
                    <button key={i}
                      className={`confirm-opt ${multi && sel.includes(opt) ? "confirm-opt-on" : ""}`}
                      onClick={() => (multi ? toggleSel(opt) : finish({ id: req.id, option: opt, answer: opt }))}>
                      {multi && <span className={`confirm-opt-check ${sel.includes(opt) ? "on" : ""}`} aria-hidden="true">✓</span>}
                      {opt}
                    </button>
                  ))}
                </div>
                {multi && (
                  <div className="confirm-multi-hint">可多选（已选 {sel.length} 项）</div>
                )}
              </>
            ) : null}

            {multi ? (
              // 多选：不需要自由文本分隔线，直接确认提交
              <div className="confirm-foot" style={{ marginTop: 2 }}>
                <button className="confirm-btn" onClick={dismiss}>取消</button>
                <button className="confirm-btn confirm-primary"
                  disabled={sel.length === 0}
                  onClick={() => finish({ id: req.id, selections: sel, answer: sel.join("、") })}>
                  确认选择{sel.length > 0 ? `（${sel.length}）` : ""}
                </button>
              </div>
            ) : (
              <>
                <div className="confirm-ask-or">
                  <div className="confirm-ask-line" />
                  <span>或输入自定义回答</span>
                  <div className="confirm-ask-line" />
                </div>
                <input
                  className="confirm-input"
                  placeholder="输入你的回答…"
                  value={answer}
                  autoFocus={!options}
                  onChange={(e) => setAnswer(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      const v = answer.trim();
                      if (v) finish({ id: req.id, answer: v });
                    }
                  }}
                />
                <div className="confirm-foot">
                  <button className="confirm-btn" onClick={dismiss}>跳过</button>
                  <button className="confirm-btn confirm-primary" disabled={!answer.trim()}
                    onClick={() => finish({ id: req.id, answer: answer.trim() })}>
                    提交
                  </button>
                </div>
              </>
            )}
          </>
        ) : isPlan ? (
          <>
            <div className="confirm-prompt">
              本轮将执行 <b>{planSteps.length}</b> 个工具调用，可修改参数后执行：
            </div>
            <div className="confirm-args" style={{ maxHeight: 280, overflow: "auto" }}>
              {planSteps.map((s, i) => (
                <div key={i} style={{ marginBottom: 8 }}>
                  <div className="confirm-tool" style={{ fontSize: 12 }}>{i + 1}. {s.name}</div>
                  <input
                    className="confirm-input"
                    value={s.args}
                    onChange={(e) => setPlanSteps((prev) =>
                      prev.map((p, j) => (j === i ? { ...p, args: e.target.value } : p)))}
                  />
                </div>
              ))}
            </div>
            <div className="confirm-note">仅可修改参数（工具名不变）；确认后立即执行本轮计划。</div>
            <div className="confirm-foot">
              <button className="confirm-btn" onClick={dismiss}>取消</button>
              <button className="confirm-btn confirm-primary"
                disabled={planSteps.length === 0}
                onClick={() => finish({
                  id: req.id, approve: true,
                  edits: planSteps.map((s, i) => ({ index: i, args: s.args })),
                })}>
                执行计划
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="confirm-prompt">
              请求调用工具 <b className="confirm-tool">{req.name || "(未知工具)"}</b>
            </div>
            <div className={`confirm-risk-hint ${HIGH_RISK_TOOLS.has(String(req.name || "")) ? "is-high" : ""}`}>
              {HIGH_RISK_TOOLS.has(String(req.name || ""))
                ? "⚠ 高危操作：会执行本机命令 / 写入或删除文件 / 外发内容 / 修改应用自身，请核对下方参数后再允许。"
                : "该操作在权限范围内，确认后执行（可点 ✕ 或遮罩关闭以拒绝）。"}
            </div>
            {req.args ? (
              <div className="confirm-args">
                {typeof req.args === "string" ? formatConfirmArgs(req.args) : JSON.stringify(req.args || {}, null, 2)}
              </div>
            ) : null}
            <label className="confirm-remember">
              <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
              <span>本会话内记住允许「{req.name || "该工具"}」（后续同类调用不再逐次询问；重启/新会话后失效）</span>
            </label>
            <div className="confirm-foot">
              <button className="confirm-btn" onClick={dismiss}>拒绝</button>
              <button className="confirm-btn confirm-primary" onClick={() => finish({
                id: req.id, allow: true,
                reason: remember ? "用户允许（本会话记住）" : "用户允许",
                remember: remember ? String(req.name || "") : "",
              })}>
                允许
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
