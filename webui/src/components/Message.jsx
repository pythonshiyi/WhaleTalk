import React from "react";
import Markdown from "./Markdown.jsx";
import { initialRailOpen, normalizeRailView, railPreview, readRailPref, writeRailPref } from "../toolRail.js";
import { useRailView } from "../useRailView.js";
import * as api from "../api.js";
import { unwrapLongText } from "../longTextUtil.js";
import {
  captureSelectionOnMouseDown, getSelectedText, normalizeSelectedText, resolveCopyText, writeClipboard,
} from "../selectionText.js";
import { cleanForSpeech, speakText, stopSpeak, primeAudio } from "../ttsUtil.js";
import { extractTurnArtifacts } from "../extractProducts.js";
import { buildTurnFlow } from "../segmentNotes.js";
import { resolveErrorKind, errorActions, retryTipText } from "../errorKinds.js";
import { Icon } from "./icons.jsx";
import ActivityStage from "./ActivityStage.jsx";
import { fmtDur } from "../timeFmt.js";

import { silentWarn } from "../quiet.js";

// ── 小工具 ────────────────────────────────────────────
function fmtTokens(n) {
  const v = Number(n) || 0;
  if (v >= 10000) return `${Math.round(v / 1000)}k`;
  if (v >= 1000) return `${(v / 1000).toFixed(1)}k`;
  return String(v);
}
function fmtSize(n) {
  const v = Number(n) || 0;
  if (v >= 1048576) return `${(v / 1048576).toFixed(1)}MB`;
  if (v >= 1024) return `${Math.round(v / 1024)}KB`;
  return `${v}B`;
}
function durToMs(d) {
  const raw = String(d == null ? "" : d);
  const n = Number(raw.replace(/[^\d.]/g, "")) || 0;
  return /ms/i.test(raw) ? n : n * 1000;
}
function baseName(p) {
  return String(p || "").split(/[\\/]/).pop() || String(p || "");
}
// 工具名 → 图标（按真实工具名前缀归类，未知用 settings 兜底）
function toolIconName(tool) {
  const t = String(tool || "");
  if (/^search_|^net_|^fetch_|^http|^web_|^browser_|^track_web/.test(t)) return "search";
  if (/^read_|^write_|^edit_|^file_|^list_dir|^search_local|^find_images|^asset_|^clipboard|^delete_file|^archive_|^extract_|^batch_rename/.test(t)) return "file";
  if (/^run_|^exec|^code|^dev_|^test|^verify_|^project_|^pip_install|^subagent/.test(t)) return "code";
  if (/^image_|^ocr_|^screen_|^chart_|^scan_|^qrcode|^make_gif/.test(t)) return "image";
  if (/^tts_|^speech_|^voice_/.test(t)) return "mic";
  if (/email|_mail|^send_webhook|^im_send/.test(t)) return "book";
  if (/^schedule_|^watch_|^task_|^run_workflow|^recall_/.test(t)) return "clock";
  if (/memory|self_profile|knowledge_/.test(t)) return "database";
  if (/^git/.test(t)) return "git-branch";
  if (/^media_/.test(t)) return "play";
  return "settings";
}
// 产物类型 → (图标, 标签)
function kindOf(path) {
  const e = String(path || "").split(".").pop().toLowerCase();
  if (/^(png|jpg|jpeg|gif|webp|bmp|svg|ico)$/.test(e)) return { icon: "image", tag: "图片" };
  if (/^(mp4|mov|webm|mkv|avi|wav|mp3|flac)$/.test(e)) return { icon: "play", tag: "媒体" };
  if (/^(zip|rar|7z|tar|gz)$/.test(e)) return { icon: "package", tag: "压缩包" };
  if (/^(py|js|mjs|ts|tsx|jsx|vue|html|htm|css|json|yaml|yml|toml|ini|sql|md)$/.test(e)) return { icon: "code", tag: "代码/文本" };
  return { icon: "file", tag: "文档" };
}

// ── 用户消息附件（图片缩略图 + 文件 chip）──────────────
function UserAttachments({ images, files }) {
  const imgList = images || [];
  const fileList = files || [];
  const [loaded, setLoaded] = React.useState([]);
  const [zoom, setZoom] = React.useState(null);
  React.useEffect(() => {
    if (!imgList.length) { setLoaded([]); return undefined; }
    let alive = true;
    const urls = [];
    setLoaded([]);
    (async () => {
      const got = [];
      for (const p of imgList) {
        if (!alive) break;
        try {
          const r = await api.fetchFileBlob(p);
          if (!alive) return;
          if (r && r.ok && r.blob) {
            const u = URL.createObjectURL(r.blob);
            if (!alive) { URL.revokeObjectURL(u); return; }
            urls.push(u);
            got.push({ path: p, url: u });
            setLoaded([...got]);
          } else {
            got.push({ path: p, url: "", missing: true });
            setLoaded([...got]);
          }
        } catch (e) { silentWarn(e, "Message"); }
      }
    })();
    return () => {
      alive = false;
      urls.forEach((u) => { try { URL.revokeObjectURL(u); } catch (e) { /* noop */ } });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [images]);

  const shown = loaded.length ? loaded : imgList.map((p) => ({ path: p, url: "" }));
  if (!shown.length && !fileList.length) return null;
  return (
    <>
      {shown.length > 0 && (
        <div className="msg-att-imgs">
          {shown.map((it, i) => (
            <button key={it.path || i} type="button" className="msg-att-img"
              title={it.missing ? "图片已失效" : "查看大图"} onClick={() => it.url && setZoom(it.url)}>
              {it.url ? <img src={it.url} alt="" loading="lazy" /> : <span className="msg-att-img-load">…</span>}
            </button>
          ))}
        </div>
      )}
      {fileList.length > 0 && (
        <div className="msg-att-files">
          {fileList.map((f, i) => (
            <span className="msg-att-file" key={f.path || i} title={f.path}>
              <Icon name="file" size={13} />
              <span className="msg-att-file-name">{f.name || baseName(f.path)}</span>
              {f.size ? <span className="msg-att-file-size">{fmtSize(f.size)}</span> : null}
              <button type="button" className="msg-att-file-open" title="用系统程序打开" aria-label="打开文件"
                onClick={() => f.path && api.openFile(f.path).catch(() => {})}><Icon name="external" size={12} /></button>
            </span>
          ))}
        </div>
      )}
      {zoom && (
        <div className="msg-img-lightbox" role="dialog" aria-label="图片预览" onClick={() => setZoom(null)}>
          <img src={zoom} alt="" />
        </div>
      )}
    </>
  );
}

// ── 思考块（生成中展开+脉冲；结束自动收起）─────────────
function ThinkBlock({ text, streaming }) {
  // 实时生成默认展开；生成结束后保持用户当前的开合状态（不再自动折叠，
  // 否则用户回看时「看不到思考」）。历史消息挂载时 streaming=false，默认折叠。
  const [open, setOpen] = React.useState(!!streaming);
  const bodyRef = React.useRef(null);
  React.useEffect(() => {
    if (!streaming) return;
    const el = bodyRef.current;
    if (!el || el.scrollHeight <= el.clientHeight + 2) return;
    // 仅当用户没有手动往上翻时，跟随最新思考行
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 96) el.scrollTop = el.scrollHeight;
  }, [text, streaming]);
  const chars = (text || "").length;
  const meta = chars >= 1000 ? `${(chars / 1000).toFixed(1)}k 字` : `${chars} 字`;
  return (
    <div className={`think-block ${open ? "think-open" : ""} ${streaming ? "think-live" : ""}`}>
      <div className="think-head" role="button" tabIndex={0} aria-expanded={open}
        onClick={() => setOpen(!open)}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen(!open); } }}>
        <span className="think-dot" />
        <span>思考过程</span>
        {!streaming && <span className="think-meta">{meta}</span>}
        <svg className="think-chev" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M6 9l6 6 6-6" />
        </svg>
      </div>
      {open && <div className="think-body" ref={bodyRef}>{text}</div>}
    </div>
  );
}

// ── 计划（来自 plan_request 的待执行工具计划）───────────
function PlanBlock({ plan, tools }) {
  if (!plan || !plan.length) return null;
  const byName = (name) => (tools || []).filter((t) => t && t.tool === name);
  let done = 0;
  const items = plan.map((s, i) => {
    const hits = byName(s.name);
    let st = "wait";
    if (hits.some((t) => t.status === "failed")) st = "fail";
    else if (hits.some((t) => t.status === "running")) st = "run";
    else if (hits.some((t) => t.status === "done")) { st = "done"; done += 1; }
    return { ...s, st, i };
  });
  return (
    <div className="plan-block">
      <div className="plan-head"><Icon name="list" size={13} /><span>执行计划</span>
        <span className="plan-cnt">{done}/{plan.length}</span></div>
      <ol className="plan-list">
        {items.map((it, i) => (
          <li key={i} className={`plan-item plan-${it.st}`}>
            <span className="plan-node">{it.st === "done" ? "✓" : it.st === "fail" ? "✕" : it.i + 1}</span>
            <span className="plan-name">{it.name}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

// ── 长任务计划（自动拆步 + 结构化验收 + 可控执行）────────
const TASK_STATUS_LABEL = {
  queued: "排队中",
  running: "进行中",
  paused: "已暂停",
  blocked: "已阻塞",
  completed: "已完成",
  cancelled: "已取消",
};

// P6-2：产物直达卡片——历史任务追问强命中时后端零模型直接返回，可一键打开产物。
function TaskRecallBlock({ card }) {
  if (!card || card.type !== "task_recall") return null;
  const arts = Array.isArray(card.artifacts) ? card.artifacts : [];
  const steps = Array.isArray(card.steps) ? card.steps : [];
  return (
    <div className="task-recall-block">
      <div className="task-recall-head">
        <Icon name="list" size={13} />
        <span>历史任务产物</span>
        {card.zero_model && <span className="task-recall-zero">零模型调用</span>}
        {card.completed_at && <span className="task-recall-time">{card.completed_at}</span>}
      </div>
      {card.goal && (
        <details className="task-recall-raw">
          <summary>查看原始任务</summary>
          <div className="task-recall-goal">{card.goal}</div>
        </details>
      )}
      {arts.length > 0 && (
        <div className="task-recall-arts">
          {arts.map((a, i) => (
            <button key={(a && a.path) || i} className="task-recall-art" title={(a && a.path) || ""}
              onClick={() => api.openFile(String((a && a.path) || "")).catch(() => {})}>
              {(a && a.name) || (a && a.path) || "产物"}
            </button>
          ))}
        </div>
      )}
      {steps.length > 0 && (
        <details className="task-recall-detail">
          <summary>步骤与结论（{steps.length}）</summary>
          {steps.map((s, i) => (
            <div key={i} className="task-recall-ev">
              <b>{(s && s.title) || ""}</b>{(s && s.evidence) ? `：${s.evidence}` : ""}
            </div>
          ))}
        </details>
      )}
    </div>
  );
}

function TaskPlanBlock({ plan, onControl }) {
  const [open, setOpen] = React.useState({});
  if (!plan || !Array.isArray(plan.steps) || !plan.steps.length) return null;
  const done = plan.steps.filter((s) => s && s.status === "done").length;
  const active = ["queued", "running", "paused", "blocked"].includes(plan.status);
  const strategy = plan.strategy && plan.strategy !== "general" ? plan.strategy : "";
  const artifactCount = Array.isArray(plan.artifacts) ? plan.artifacts.length : Number(plan.artifact_count || 0);
  const ctl = (action, step) => onControl && onControl(plan.plan_id, action, step);
  const statusLabel = TASK_STATUS_LABEL[plan.status] || plan.status;
  return (
    <div className="task-plan-block">
      <div className="task-plan-head">
        <Icon name="list" size={13} />
        <span>任务计划</span>
        <span className={`task-plan-state task-plan-state-${plan.status}`}>{statusLabel}</span>
        <span className="task-plan-cnt">{done}/{plan.steps.length}</span>
        {strategy && <span className="task-plan-strategy">{strategy}</span>}
        {artifactCount > 0 && <span className="task-plan-artifacts" title="产物清单见任务中心">产物 {artifactCount}</span>}
        {active && (
          <span className="task-plan-ctl-wrap">
            {plan.status === "running" ? (
              <button className="task-plan-ctl" title="暂停任务" onClick={() => ctl("pause")}>暂停</button>
            ) : (
              <button className="task-plan-ctl" title="恢复任务" onClick={() => ctl("resume")}>继续</button>
            )}
            <button className="task-plan-ctl task-plan-ctl-danger" title="取消任务" onClick={() => ctl("cancel")}>取消</button>
          </span>
        )}
      </div>
      {plan.goal && <div className="task-plan-goal">{plan.goal}</div>}
      <ol className="task-plan-list">
        {plan.steps.map((s, i) => {
          const st = (s && s.status) || "pending";
          const v = s && s.verification;
          const hasDetail = !!(s && (s.evidence || s.last_error || (v && v.checks && v.checks.length)));
          return (
            <li key={(s && s.id) || i} className={`task-plan-item task-plan-${st}`}>
              <div className="task-plan-step-row">
                <span className="task-plan-node">
                  {st === "done" ? "✓" : st === "skipped" ? "↷" : st === "waiting" ? "⧗" : ["failed", "blocked"].includes(st) ? "✕" : i + 1}
                </span>
                <span className="task-plan-title">{s && s.title}</span>
                {s && Array.isArray(s.depends_on) && s.depends_on.length > 0 && (
                  <span className="task-plan-dep">依赖 #{s.depends_on.join(",#")}</span>
                )}
                {s && s.parallel_group && <span className="task-plan-dep">并行 {s.parallel_group}</span>}
                {Number(s && s.attempts) > 0 && (
                  <span className="task-plan-attempts" title="失败次数">×{s.attempts}</span>
                )}
                {hasDetail && (
                  <button className="task-plan-evidence" title="查看验收证据"
                    onClick={() => setOpen((o) => ({ ...o, [s.id]: !o[s.id] }))}>
                    {v && v.ok ? "已验收" : "证据"}
                  </button>
                )}
                {active && ["failed", "blocked", "done", "skipped"].includes(st) && (
                  <button className="task-plan-ctl" title="重置此步骤后重试"
                    onClick={() => ctl("retry", s.id)}>重试</button>
                )}
                {active && ["pending", "failed", "blocked"].includes(st) && (
                  <button className="task-plan-ctl" title="跳过此步骤"
                    onClick={() => ctl("skip", s.id)}>跳过</button>
                )}
              </div>
              {open[s.id] && hasDetail && (
                <div className="task-plan-detail">
                  {s.last_error && <div className="task-plan-error">失败原因：{s.last_error}</div>}
                  {s.evidence && <div className="task-plan-evidence-text">{s.evidence}</div>}
                  {v && Array.isArray(v.checks) && v.checks.length > 0 && (
                    <div className="task-plan-checks">
                      {v.checks.map((c, ci) => <div key={ci}>· {c}</div>)}
                    </div>
                  )}
                  {v && v.path && (
                    <button className="msg-op" onClick={() => api.openFile(v.path).catch(() => {})}>打开产物</button>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

// ── 多智能体流水线步骤面板 ──────────────────────────
// team_run 的结果尾部带 `__TEAM_JSON__{...}` 结构化段（见 agent_tools/tool_desktop.py）。
// 这里把它解析成步骤条，避免用户直接看到原始 JSON；解析失败则静默降级为纯文本。
function TeamRunSteps({ result }) {
  const steps = React.useMemo(() => {
    if (!result) return null;
    const m = String(result).match(/__TEAM_JSON__(\{.*\})/);
    if (!m) return null;
    try {
      const d = JSON.parse(m[1]);
      return Array.isArray(d.team_steps) && d.team_steps.length ? d.team_steps : null;
    } catch (e) {
      return null;
    }
  }, [result]);
  if (!steps) return null;
  return (
    <div style={{ marginTop: 6 }}>
      <div className="sd-lbl"><Icon name="layers" size={13} /> 多智能体流水线</div>
      <ol style={{ margin: "4px 0 0", paddingLeft: 20, fontSize: "var(--fs-xs)" }}>
        {steps.map((s, i) => (
          <li key={i} style={{ marginBottom: 6 }}>
            <b>[{s.role}]</b> {s.task}
            {s.output && (
              <div style={{ opacity: .85, whiteSpace: "pre-wrap", margin: "3px 0" }}>
                {String(s.output).slice(0, 300)}
              </div>
            )}
          </li>
        ))}
      </ol>
    </div>
  );
}

// ── 单个步骤 ─────────────────────────────────────────
function Step({ t, index }) {
  const status = t.status === "failed" ? "fail" : t.status === "running" ? "run" : "done";
  const [open, setOpen] = React.useState(status === "fail");
  const [copied, setCopied] = React.useState(false);
  const stepRef = React.useRef(null);
  const selRef = React.useRef("");
  const argsText = React.useMemo(() => {
    try { return JSON.stringify(t.args || {}, null, 2); } catch (e) { return String(t.args || ""); }
  }, [t.args]);
  const argsSummary = React.useMemo(() => {
    const a = t.args || {};
    const parts = Object.entries(a).slice(0, 2).map(([k, v]) => `${k}=${String(v).length > 24 ? String(v).slice(0, 24) + "…" : String(v)}`);
    return parts.join("  ") || "";
  }, [t.args]);
  const result = t.result == null ? "" : String(t.result);
  const copyStep = async () => {
    const full = `# ${t.tool}\n参数：${argsText}\n结果：\n${String(result).replace(/__TEAM_JSON__\{.*\}/, "").trim()}`;
    const text = resolveCopyText(stepRef.current, selRef.current, full);
    selRef.current = "";
    if (await writeClipboard(text)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    }
  };
  return (
    <div ref={stepRef} className={`step step-${status} ${open ? "step-open" : ""}`}>
      <span className="step-node">{status === "done" ? "✓" : status === "fail" ? "✕" : index}</span>
      <div className="step-row" role="button" tabIndex={0} aria-expanded={open}
        onClick={() => setOpen(!open)}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen(!open); } }}>
        <span className="step-ic"><Icon name={toolIconName(t.tool)} size={13} /></span>
        <span className="step-name">{t.tool}</span>
        {argsSummary && <span className="step-args">{argsSummary}</span>}
        <span className="step-right">
          {status === "run" ? <span className="step-run">执行中…</span>
            : t.duration && t.duration !== "—" ? <span className="step-dur">{fmtDur(durToMs(t.duration))}</span> : null}
          <span className="step-chev">{open ? "收起" : "详情"}</span>
        </span>
      </div>
      {open && (
        <div className="step-detail">
          {argsText !== "{}" && <div className="sd-args"><span className="sd-lbl">参数</span>{argsText}</div>}
          {result && <div className="sd-result">
            <span className="sd-lbl">结果</span>
            {String(result).replace(/__TEAM_JSON__\{.*\}/, "").trim()}
            <TeamRunSteps result={result} />
          </div>}
          {!result && status === "run" && <div className="sd-result"><span className="sd-lbl">结果</span>等待中…</div>}
          <div className="sd-ops">
            <button className="msg-op" title="复制选中内容；未选中则复制完整步骤" onMouseDown={captureSelectionOnMouseDown(stepRef, selRef)} onClick={(e) => { e.stopPropagation(); copyStep(); }}>{copied ? "已复制" : "复制"}</button>
          </div>
        </div>
      )}
    </div>
  );
}

// ── 步骤组：按展示形态渲染 ──
// v3.24 起默认 summary：对话里只保留**一行摘要锚点**，完整步骤交给右侧「过程」时间轴。
// 之前即使默认折叠，实时那一轮与失败仍会展开步骤列表、把思考过程/回答正文挤下去；
// 而右侧「过程 / 活动」已经完整呈现了步骤、参数、耗时，正文里再渲染一份纯属重复。
//   · summary：一行「执行过程 · 8 步 · 共 12.3s · 查看过程 ▸」，点击打开右栏并定位本轮；
//     失败时保留红色标记与「N 步失败」，异常仍然第一眼可见；不渲染步骤明细。
//   · full：保留旧的正文内联步骤组（默认折叠，失败/执行中展开，记住手展偏好）。
export function StepGroup({ steps, start = 0, streaming, view, onFocusActivity, showMore, onOpenTrace }) {
  const list = (steps || []).filter((t) => t && t.tool);
  const [prefView] = useRailView();
  const mode = normalizeRailView(view == null ? prefView : view);
  // 惰性初始化 = 只在挂载时判定一次：实时那一轮展开，历史会话折叠，
  // 且不会在两次工具调用之间（短暂的「全部完成」瞬间）来回折叠闪烁。
  // 用户手动展开过就记住偏好（折叠是默认值，不是教条）。
  const [open, setOpen] = React.useState(() => initialRailOpen(list, readRailPref()));
  // 用 ref 读当前值再切换：不在 setState 的 updater 里写存储（updater 必须纯，
  // StrictMode 会双调用它）。收起 = 恢复默认；展开 = 记住「我习惯看过程」。
  const openRef = React.useRef(open);
  openRef.current = open;
  const toggle = React.useCallback(() => {
    const next = !openRef.current;
    openRef.current = next;
    writeRailPref(next);
    setOpen(next);
  }, []);
  if (!list.length) return null;
  const done = list.filter((t) => t.status === "done").length;
  const failed = list.filter((t) => t.status === "failed").length;
  const running = list.filter((t) => t.status === "running").length;
  const inProgress = !!(streaming && running);
  const durMsSum = list.reduce((n, t) => n + durToMs(t.duration), 0);
  const preview = open ? "" : railPreview(list);
  const summaryText = `${inProgress ? `${done}/${list.length}` : `${list.length} 步`}${failed ? ` · ${failed} 失败` : ""}${!inProgress && durMsSum > 0 ? ` · 共 ${fmtDur(durMsSum)}` : ""}`;

  if (mode === "summary") {
    const openPanel = onOpenTrace || onFocusActivity;
    const aria = `执行过程，${list.length} 步${failed ? `，${failed} 步失败` : ""}${openPanel ? "，点击在右侧过程面板查看" : ""}`;
    const content = (
      <>
        <span className="rail-ic"><Icon name="settings" size={13} /></span>
        <span className="rail-title">执行过程</span>
        <span className="rail-sub">{summaryText}</span>
        {preview && <span className="rail-preview" title={preview}>{preview}</span>}
        {streaming && running ? <span className="rail-live" /> : null}
        {openPanel && <span className="rail-trace">查看过程 ▸</span>}
      </>
    );
    return (
      <div className={`rail rail-anchor rail-collapsed${failed ? " rail-has-fail" : ""}`}>
        {openPanel ? (
          <button type="button" className="rail-head rail-anchor-btn" title="在右侧「过程」时间轴中查看并定位到这一轮"
            aria-label={aria} onClick={() => openPanel()}>
            {content}
          </button>
        ) : (
          <div className="rail-head" aria-label={aria}>{content}</div>
        )}
      </div>
    );
  }

  return (
    <div className={`rail ${open ? "rail-open" : "rail-collapsed"}${failed ? " rail-has-fail" : ""}`}>
      <div className="rail-head" role="button" tabIndex={0} aria-expanded={open}
        aria-label={`执行过程，${list.length} 步${failed ? `，${failed} 步失败` : ""}，点击${open ? "收起" : "展开"}`}
        onClick={toggle}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } }}>
        <span className="rail-ic"><Icon name="settings" size={13} /></span>
        <span className="rail-title">执行过程</span>
        <span className="rail-sub">{summaryText}</span>
        {preview && <span className="rail-preview" title={preview}>{preview}</span>}
        {onOpenTrace && (
          <span
            className="rail-trace"
            role="button"
            tabIndex={0}
            title="在右侧「过程」时间轴中查看并定位到这一轮"
            onClick={(e) => { e.stopPropagation(); onOpenTrace(); }}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); onOpenTrace(); }
            }}
          >时间轴</span>
        )}
        {streaming && running ? <span className="rail-live" /> : null}
        <svg className="rail-chev" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M6 9l6 6 6-6" /></svg>
      </div>
      {open && (
        <div className="rail-body">
          {list.map((t, i) => <Step key={t.id || i} t={t} index={start + i + 1} />)}
          {showMore && onFocusActivity && (
            <button className="rail-more" onClick={onFocusActivity}>在右侧「活动」查看全部与筛选 ▸</button>
          )}
        </div>
      )}
    </div>
  );
}

// ── 产物（从工具参数/结果/正文中提取，回合内联）──────────
function Artifacts({ paths, onPreview }) {
  if (!paths || !paths.length) return null;
  return (
    <div className="ta-wrap">
      <div className="ta-head"><Icon name="package" size={13} /><span>本回合产物</span><span className="ta-cnt">{paths.length}</span></div>
      <div className="ta-grid">
        {paths.map((p) => {
          const k = kindOf(p);
          return (
            <div className="ta-item" key={p} title={p}>
              <span className="ta-ic"><Icon name={k.icon} size={14} /></span>
              <span className="ta-meta"><span className="ta-name">{baseName(p)}</span><span className="ta-tag">{k.tag}</span></span>
              <span className="ta-ops">
                {onPreview && <button className="msg-op" title="在页内预览（图片 / 文本）" onClick={() => onPreview(p)}>预览</button>}
                <button className="msg-op" title="打开" onClick={() => api.openFile(p).catch(() => {})}>打开</button>
                <button className="msg-op" title="定位到文件夹" onClick={() => api.openDir(p).catch(() => {})}>定位</button>
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ── 正文/步骤的因果标注 ──────────────────────────────
function SegNote({ n }) {
  return (
    <div className="seg-note"><Icon name="refresh" size={11} /><span>基于第 {n} 步结果</span></div>
  );
}

// ── 悬停操作条 ────────────────────────────────────────
function Message({ msg, enter = false, onOpenTrace, onResend, onStar, onPin, onQuote, onFork, onEdit, onRegenerate, onContinue, onFocusActivity, onPlanControl, onCompactRetry, onNewChat, onGoSettings, onExport, onPreview, onInsertEditor }) {
  const [copied, setCopied] = React.useState(false);
  const [diagMsg, setDiagMsg] = React.useState("");
  const rootRef = React.useRef(null);
  const selRef = React.useRef("");
  const takeSelection = () => {
    const sel = normalizeSelectedText(selRef.current) || getSelectedText(rootRef.current);
    selRef.current = "";
    return sel;
  };
  const copy = async () => {
    const text = resolveCopyText(rootRef.current, selRef.current, unwrapLongText(msg.text || ""));
    selRef.current = "";
    if (await writeClipboard(text)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    }
  };
  const quote = () => {
    const selected = takeSelection();
    if (onQuote) onQuote(selected);
  };

  const [speaking, setSpeaking] = React.useState(false);
  const [loading, setLoading] = React.useState(false);
  const [err, setErr] = React.useState("");
  const toggleSpeak = () => {
    if (speaking || loading) { stopSpeak(); setLoading(false); setSpeaking(false); return; }
    primeAudio();
    if (!cleanForSpeech(unwrapLongText(msg.text))) return;
    stopSpeak();
    setErr("");
    setLoading(true);
    speakText(msg.text, {}, {
      onSpeak: () => { setLoading(false); setSpeaking(true); },
      onDone: () => { setLoading(false); setSpeaking(false); },
      onError: (e) => { setErr(e && e.message ? e.message : "朗读失败"); setTimeout(() => setErr(""), 4000); setLoading(false); setSpeaking(false); },
    });
  };

  const time = msg.time || "";
  const isStarred = msg.starred;
  const isPinned = msg.pinned;

  // 产物：仅在本回合结束后提取（避免流式每帧重算）。
  // 来源=产出型工具的结果 + 参数(路径键/code) + 正文。图片/视频/音频/文档多由
  // run_python 脚本生成，路径只在 args.code 里，旧的「只扫 result + 正文」会全漏掉，
  // 只剩 write_file/edit_file 的 .py。详见 extractTurnArtifacts。
  const artifacts = React.useMemo(() => {
    if (msg.role !== "assistant" || msg.streaming) return [];
    if (!(msg.tools && msg.tools.length) && !msg.text) return [];
    return extractTurnArtifacts(msg.tools, msg.text, 12);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [msg.role, msg.streaming, msg.tools, msg.text]);

  // 所有 Hook 必须在任何条件 return 之前调用：同一条消息槽位在切换会话时可能从
  // user 变成 assistant（旧实现把 useRailView/useMemo 放在 user 分支之后，切换会话
  // 会触发 React #310「Rendered more hooks than during the previous render」整页崩溃）。
  const [railView] = useRailView();
  const railFull = railView === "full";
  // 按时间顺序把「步骤」与「正文段」交错排列（信息流）；无锚点时退化为步骤在前。
  const flow = React.useMemo(
    () => (msg.role === "assistant" ? buildTurnFlow(msg.text, msg.segs, msg.tools) : []),
    [msg.role, msg.text, msg.segs, msg.tools]
  );

  if (msg.role === "user") {
    const hasAtt = (msg.images && msg.images.length) || (msg.files && msg.files.length);
    return (
      <div ref={rootRef} className={`msg msg-user${enter ? " msg-enter" : ""}`}>
        <div className="msg-user-bubble">
          {isPinned && <span className="msg-flag msg-flag-pin" aria-hidden="true"><Icon name="pin" size={12} fill="currentColor" /></span>}
          {hasAtt ? <UserAttachments images={msg.images} files={msg.files} /> : null}
          {msg.text}
        </div>
        <div className="msg-user-avatar">我</div>
        <div className="msg-ops">
          {time && <span className="msg-time">{time}</span>}
          <button className="msg-op" title="复制（有选区时只复制选中内容）" aria-label="复制" onMouseDown={captureSelectionOnMouseDown(rootRef, selRef)} onClick={copy}><Icon name={copied ? "check" : "copy"} size={14} /></button>
          <button className="msg-op" title={isPinned ? "取消固定" : "固定（压缩时保留进摘要）"} aria-label="固定" onClick={() => onPin && onPin()}><Icon name="pin" size={14} fill={isPinned ? "currentColor" : "none"} /></button>
          <button className="msg-op" title="从此分叉为新会话" aria-label="分叉" onClick={() => onFork && onFork()}><Icon name="git-branch" size={14} /></button>
          <button className="msg-op" title="编辑并重发" aria-label="编辑" onClick={() => onEdit && onEdit()}><Icon name="pencil" size={14} /></button>
          <button className="msg-op" title="引用选中内容；未选中则引用整条消息" aria-label="引用" onMouseDown={captureSelectionOnMouseDown(rootRef, selRef)} onClick={quote}><Icon name="quote" size={14} /></button>
          <button className="msg-op" title="重新发送（保留原附件）" aria-label="重新发送" onClick={() => onResend && onResend(msg.text, [
            ...(msg.images || []).map((p) => ({ path: p, kind: "image" })),
            ...(msg.files || []).map((f) => ({ path: f.path, name: f.name, size: f.size, kind: "file" })),
          ])}><Icon name="rotate" size={14} /></button>
        </div>
      </div>
    );
  }

  const stepCount = (msg.tools || []).filter((t) => t && t.tool).length;
  const failedCount = (msg.tools || []).filter((t) => t && t.status === "failed").length;
  const totalMs = msg.metrics && msg.metrics.total_ms;
  // 阶段条是「思考/输出内容尚未出现时的等待反馈」：对应内容已实时呈现时不再重复占行
  const stagePhase = msg.stage && msg.stage.phase;
  const hideStage = (stagePhase === "thinking" && !!msg.think) || (stagePhase === "writing" && !!msg.text);
  const lastStepBlock = flow.reduce((acc, b, idx) => (b.type === "steps" ? idx : acc), -1);
  // 错误分级：按类型给「一键处置」按钮（旧消息只有文案时按关键词兜底归类）
  const errKind = msg.error ? resolveErrorKind(msg.errorCode, msg.error) : "";
  const errActions = msg.error ? errorActions(errKind) : [];
  const runErrAction = (id) => {
    if (id === "go_key") onGoSettings?.({ tab: "model", focusField: "api_key" });
    else if (id === "go_budget") onGoSettings?.({ tab: "notice", focusField: "monthly_budget" });
    else if (id === "go_model") onGoSettings?.({ tab: "model" });
    else if (id === "compact_retry") (onCompactRetry || onRegenerate)?.();
    else if (id === "new_chat") onNewChat?.();
    else onRegenerate?.();
  };

  return (
    <div ref={rootRef} className={`msg msg-assistant${enter ? " msg-enter" : ""}${msg.streaming ? " msg-streaming" : ""}`}>
      <div className="msg-avatar" aria-hidden="true">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 12c1.5-4 4-6 7-6 3.5 0 5.5 2 9 2 1.6 0 2.8-.6 4-1.5-1 3-3 4.5-5 4.8.6 1.4.9 2.9.9 4.5 0 .8-.1 1.6-.3 2.3-1-.4-1.8-1-2.2-1.8-.9 1-2.4 1.7-4.2 1.7s-3.3-.7-4.2-1.7c-.4.8-1.2 1.4-2.2 1.8A11 11 0 015 15c0-1.6.3-3.1.9-4.5C4.7 10.2 3.3 8.7 3 12z" />
        </svg>
      </div>
      <div className="msg-body">
        <div className="msg-head">
          <span className="msg-role">助手</span>
          {msg.streaming && <span className="turn-badge turn-badge-run"><span className="turn-live" />生成中</span>}
          {!msg.streaming && msg.error && <span className="turn-badge turn-badge-err">生成中断</span>}
          {!msg.streaming && !msg.error && stepCount > 0 && (
            <span className={`turn-badge ${failedCount ? "turn-badge-warn" : "turn-badge-ok"}`}>
              {failedCount ? `⚠ 完成 · ${failedCount} 步失败` : `✓ 已完成 · ${stepCount} 步`}
            </span>
          )}
          {isStarred && <span className="msg-flag-emoji" title="已收藏" aria-hidden="true"><Icon name="star" size={13} fill="currentColor" /></span>}
          {isPinned && <span className="msg-flag-emoji" title="已固定" aria-hidden="true"><Icon name="pin" size={13} fill="currentColor" /></span>}
          {time && <span className="msg-time">{time}</span>}
          {!msg.streaming && totalMs > 0 && <span className="msg-time">· {fmtDur(totalMs)}</span>}
        </div>

        {msg.streaming && msg.stage && !hideStage && <ActivityStage stage={msg.stage} compact />}
        <TaskPlanBlock plan={msg.taskPlan} onControl={onPlanControl} />
        <TaskRecallBlock card={msg.taskRecall} />
        <PlanBlock plan={msg.plan} tools={msg.tools} />
        {msg.streaming && !msg.stage && !msg.think && !msg.text && stepCount === 0 && !(msg.plan && msg.plan.length) && !msg.taskPlan && (
          <div className="stream-wait" role="status" aria-live="polite">
            <span className="stream-wait-dots" aria-hidden="true"><i /><i /><i /></span>
            <span>正在连接模型并思考…</span>
          </div>
        )}
        {msg.think && <ThinkBlock text={msg.think} streaming={msg.streaming} />}
        {!railFull && stepCount > 0 && (
          <StepGroup steps={msg.tools} streaming={msg.streaming} view="summary" onOpenTrace={onOpenTrace} />
        )}
        {flow.map((b, i) => (b.type === "steps"
          ? (!railFull ? null : (
            <StepGroup key={`s${i}`} steps={b.steps} start={b.start || 0} view="full"
              streaming={msg.streaming} onFocusActivity={onFocusActivity} showMore={i === lastStepBlock}
              onOpenTrace={onOpenTrace} />
          ))
          : (
            <React.Fragment key={`t${i}`}>
              {b.note != null && <SegNote n={b.note} />}
              <Markdown text={b.text} deferCode={msg.streaming} streaming={msg.streaming} />
            </React.Fragment>
          )
        ))}
        {msg.streaming && msg.retryInfo && (
          <div className="msg-retry-tip" role="status">{retryTipText(msg.retryInfo)}</div>
        )}
        {msg.streaming && <span className="caret" />}
        {!msg.streaming && <Artifacts paths={artifacts} onPreview={onPreview} />}

        {msg.error && (
          <div className={`msg-error msg-error-${errKind || "generic"}`} role="alert">
            <span className="me-icon">⚠</span>
            <div className="me-body">
              <span className="me-text">{msg.error}</span>
              {msg.errorRetried > 0 && (
                <span className="me-meta">已自动重试 {msg.errorRetried} 次仍失败</span>
              )}
              {errActions.length > 0 && (
                <div className="me-actions">
                  {errActions.map((a) => (
                    <button
                      key={a.id}
                      type="button"
                      className={`me-retry${a.primary ? " me-retry-primary" : ""}`}
                      onClick={() => runErrAction(a.id)}
                    >
                      {a.label}
                    </button>
                  ))}
                </div>
              )}
              <div className="me-actions me-diag-actions">
                <button
                  type="button"
                  className="me-retry"
                  onClick={async () => {
                    const text = `鲸语 WhaleTalk 诊断信息\n时间：${new Date().toLocaleString()}\n错误类型：${msg.errorCode || errKind || "error"}\n错误：${msg.error || ""}\n已自动重试：${msg.errorRetried || 0} 次\n本轮工具：${(msg.tools || []).map((t) => t.tool).join(", ") || "无"}\n用量：↑${msg.usage?.prompt || 0} / ↓${msg.usage?.completion || 0} tokens`;
                    try {
                      await navigator.clipboard.writeText(text);
                      setDiagMsg("已复制脱敏诊断信息");
                    } catch (e) { setDiagMsg("复制失败（剪贴板不可用）"); }
                    setTimeout(() => setDiagMsg(""), 2800);
                  }}
                >复制脱敏诊断</button>
                <button
                  type="button"
                  className="me-retry"
                  onClick={async () => {
                    const r = await api.exportDiagnostics().catch(() => null);
                    setDiagMsg(r && r.ok ? `诊断包已导出${r.path ? "：" + r.path : ""}` : "诊断包导出失败");
                    setTimeout(() => setDiagMsg(""), 5000);
                  }}
                >导出诊断包</button>
                {diagMsg && <span className="me-diag-msg" role="status">{diagMsg}</span>}
              </div>
            </div>
          </div>
        )}

        {msg.interrupted && (
          <div className="msg-interrupted" role="status">
            <span>⚠ 本轮生成中断，已保留已输出内容。</span>
            {onRegenerate && <button className="msg-op" onClick={() => onRegenerate()}>继续 →</button>}
          </div>
        )}

        {(msg.notices || []).length > 0 && (
          <div className="msg-notices">
            {(msg.notices || []).map((t, i) => (
              <div className="msg-notice" key={i}>
                <span className="mn-text">{t}</span>
              </div>
            ))}
          </div>
        )}

        {!msg.streaming && msg.text && (msg.usage || msg.metrics) && (() => {
          const mt = msg.metrics || {};
          const u = (mt.prompt || mt.completion) ? mt : (msg.usage || {});
          const cachePct = u.prompt > 0 ? Math.round((u.cache_hit || 0) / u.prompt * 100) : 0;
          return (
            <details className="msg-metrics-details">
              <summary>用量与耗时</summary>
              <div className="msg-metrics" title="本轮用量与速率：输入/输出 tokens · 输出速率 · 首字延迟 · 总耗时">
                {(u.prompt || u.completion) ? <span className="mm-item">↑{fmtTokens(u.prompt)} ↓{fmtTokens(u.completion)}</span> : null}
                {cachePct > 0 && <span className="mm-item mm-cache">缓存 {cachePct}%</span>}
                {mt.tps > 0 && <span className="mm-item mm-tps"><Icon name="zap" size={12} /> {mt.tps} tok/s</span>}
                {mt.ttft_ms != null && <span className="mm-item">首字 {fmtDur(mt.ttft_ms)}</span>}
                {mt.total_ms > 0 && <span className="mm-item">耗时 {fmtDur(mt.total_ms)}</span>}
                {mt.interrupted && <span className="mm-item mm-interrupted">已中断</span>}
              </div>
            </details>
          );
        })()}

        {!msg.streaming && msg.text && (
          <div className="msg-ops">
            {onInsertEditor && (
              <button className="msg-op msg-op-editor" title="把这条回复写回公众号编辑器（会先确认）" onClick={() => onInsertEditor()}>
                <Icon name="pencil" size={14} /> 插入到编辑器
              </button>
            )}
            <button className="msg-op" title="复制（有选区时只复制选中内容）" aria-label="复制" onMouseDown={captureSelectionOnMouseDown(rootRef, selRef)} onClick={copy}>
              <Icon name={copied ? "check" : "copy"} size={14} />
            </button>
            {onExport && (
              <button className="msg-op" title="导出此条为 Markdown" aria-label="导出 Markdown" onClick={() => onExport()}>
                <Icon name="download" size={14} />
              </button>
            )}
            <button className="msg-op" title={err ? ("朗读失败：" + err) : loading ? "正在合成语音…" : speaking ? "停止朗读" : "朗读回复（服务端合成，跟随语音设置）"} aria-label="朗读" style={err ? { color: "var(--danger-text)" } : undefined} onClick={toggleSpeak}>
              <Icon name={err ? "warning" : speaking ? "stop" : "volume"} size={14} />
            </button>
            <button className="msg-op" title={isStarred ? "取消收藏" : "收藏"} aria-label="收藏" onClick={() => onStar && onStar()}>
              <Icon name="star" size={14} fill={isStarred ? "currentColor" : "none"} />
            </button>
            <button className="msg-op" title="引用选中内容；未选中则引用整条消息" aria-label="引用" onMouseDown={captureSelectionOnMouseDown(rootRef, selRef)} onClick={quote}><Icon name="quote" size={14} /></button>
            <button className="msg-op" title="重新生成（旧版存变体）" aria-label="重新生成" onClick={() => onRegenerate && onRegenerate()}><Icon name="rotate" size={14} /></button>
            <button className="msg-op" title="继续生成（Beta 续写）" aria-label="继续" onClick={() => onContinue && onContinue()}><Icon name="play" size={14} /> 继续</button>
            <button className="msg-op" title="从此分叉为新会话" aria-label="分叉" onClick={() => onFork && onFork()}><Icon name="git-branch" size={14} /></button>
          </div>
        )}
      </div>
    </div>
  );
}
export default React.memo(Message, (a, b) => (
  a.msg === b.msg && a.enter === b.enter && !!a.onInsertEditor === !!b.onInsertEditor
));
