import React from "react";
import * as api from "../api.js";
import { usePoll } from "../usePoll.js";
import EmptyState from "./EmptyState.jsx";
import { Icon } from "./icons.jsx";
import TasksPage from "./TasksPage.jsx";
import { silentWarn } from "../quiet.js";
import { onSoftRefresh } from "../softRefresh.js";

// ── 工作台（驾驶舱）──
// 三层结构：
//   1. 现在发生什么：KPI 条 + 正在处理（生成作业 / 任务检查点 / 后台进程）
//   2. 接下来做什么：快捷行动 & 任务模板
//   3. 最近与系统：最近任务记录 / 最近产物 / 最近会话 / 系统与运行环境
// 任务记录独立成「任务记录」页签（支持收藏 / 置顶 / 忽略 / 删除），
// 定时任务独立成「计划任务」页签，不再堆在概览底部。

const STATUS_DOT = { done: "is-ok", error: "is-bad", stopped: "is-warn" };

function greet() {
  const h = new Date().getHours();
  return h < 6 ? "夜深了" : h < 9 ? "早上好" : h < 12 ? "上午好" : h < 14 ? "中午好" : h < 18 ? "下午好" : h < 23 ? "晚上好" : "夜深了";
}

function fileIcon(p) {
  const ext = String(p || "").split(".").pop().toLowerCase();
  if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(ext)) return "image";
  if (["xlsx", "xls", "csv"].includes(ext)) return "table";
  if (["docx", "doc"].includes(ext)) return "file";
  if (["pdf"].includes(ext)) return "file";
  if (["pptx", "ppt"].includes(ext)) return "layout";
  if (["py", "js", "ts", "html", "css", "json"].includes(ext)) return "code";
  if (["zip", "rar", "7z", "gz"].includes(ext)) return "package";
  if (["mp3", "wav", "mp4", "mov"].includes(ext)) return "play";
  if (["md", "txt", "log"].includes(ext)) return "file";
  return "package";
}

function fmtDur(s) {
  const v = Number(s) || 0;
  if (v <= 0) return "—";
  if (v < 60) return `${v.toFixed(1)}s`;
  const m = Math.floor(v / 60);
  return `${m}m${String(Math.round(v - m * 60)).padStart(2, "0")}s`;
}

function shortTime(s) {
  const t = String(s || "");
  return t.length >= 16 ? t.slice(5, 16) : t;
}

function SchedulesPanel({ schedules, setSchedules, loaded, err, refetch }) {
  const [newS, setNewS] = React.useState({ action: "message", time: "09:00", text: "", name: "", off_peak: false, every: "", cron: "", command: "" });
  const [saveErr, setSaveErr] = React.useState("");
  const [busy, setBusy] = React.useState(false);

  const save = async (items) => {
    setSchedules(items);
    setSaveErr("");
    try {
      await api.saveSchedules(items);
      await refetch();
    } catch (e) {
      silentWarn(e, "WorkbenchPage");
      setSaveErr("保存失败：后端未连接");
    }
  };

  const add = () => {
    const isCommand = newS.action === "command";
    if (isCommand ? !newS.command.trim() : (!newS.text && newS.action !== "notify")) {
      setSaveErr(isCommand ? "请填写本机命令" : "请填写任务内容");
      return;
    }
    const item = {
      name: newS.name || "定时任务",
      enabled: true,
      action: newS.action,
      off_peak: newS.off_peak,
      text: isCommand ? "" : (newS.text || (newS.action === "notify" ? "定时提醒" : "")),
      ...(isCommand ? { command: newS.command.trim() } : {}),
    };
    if (newS.cron) item.cron = newS.cron;
    else if (newS.every) item.every = newS.every;
    else item.time = newS.time;
    save([...schedules, item]);
    setNewS({ action: "message", time: "09:00", text: "", name: "", off_peak: false, every: "", cron: "", command: "" });
  };

  const del = (idx) => save(schedules.filter((_, i) => i !== idx));
  const toggle = (idx) => save(schedules.map((s, i) => (i === idx ? { ...s, enabled: s.enabled === false } : s)));
  const runNow = async (s) => {
    if (!s.id) { refetch(); return; }
    try {
      await api.runSchedule(s.id);
      setSchedules((prev) => prev.map((x) => (x.id === s.id ? { ...x, last_status: "running", last_result: "" } : x)));
      setTimeout(refetch, 800);
    } catch (e) { silentWarn(e, "WorkbenchPage"); }
  };

  const enabledCount = schedules.filter((s) => s.enabled !== false).length;

  return (
    <div className="wbx-schedules">
      <div className="wbx-card">
        <div className="wbx-card-head">
          <div className="wbx-card-title"><Icon name="clock" size={15} /> 计划与定时任务<span className="wbx-count">{enabledCount} 启用 / 共 {schedules.length}</span></div>
          <button className="msg-op" onClick={() => refetch()} disabled={busy}>刷新</button>
        </div>
        <div className="sched-list">
          {!loaded && <div className="empty-tip is-loading">正在加载定时任务…</div>}
          {loaded && err && <div className="empty-tip is-err">{err}　<button className="msg-op" onClick={refetch}>重试</button></div>}
          {schedules.map((s, i) => (
            <div className="sched-item" key={s.id || i}>
              <div className="sched-line1">
                <b>{s.name}</b>
                <span className={`sched-mode ${s.cron ? "sched-cron" : ""} ${s.enabled === false ? "sched-off" : ""}`}>
                  {s.cron ? `cron ${s.cron}` : s.every ? `每 ${s.every} 分钟` : s.time}
                  {s.enabled === false ? "（已停用）" : s.next_run ? ` · 下次 ${s.next_run}` : ""}
                </span>
                {s.off_peak && <span className="sched-badge">错峰</span>}
                <span className="sched-action">{s.action}</span>
                {s.last && <span className="sched-last" title="上次运行">上次 {s.last}</span>}
                <span className="wbx-sched-ops">
                  <button className="msg-op" onClick={() => toggle(i)}>{s.enabled === false ? "启用" : "停用"}</button>
                  <button className="msg-op" disabled={s.last_status === "running"} onClick={() => runNow(s)}>
                    {s.last_status === "running" ? "运行中…" : "立即运行"}
                  </button>
                  <button className="msg-op is-danger" onClick={() => del(i)} title="删除定时任务" aria-label="删除定时任务"><Icon name="trash" size={13} /></button>
                </span>
              </div>
              {s.text && <div className="sched-text">{s.text}</div>}
              {s.command && <div className="sched-text">命令：{s.command}</div>}
              {s.last_status && s.last_status !== "running" && (
                <div className={`sched-text ${s.last_status === "error" ? "is-err" : ""}`}>
                  上次结果：{s.last_status === "ok" ? "成功" : "失败"}
                  {s.last_duration ? ` · ${s.last_duration}s` : ""}
                  {s.last_result ? ` · ${s.last_result}` : ""}
                </div>
              )}
            </div>
          ))}
          {loaded && !err && schedules.length === 0 && (
            <EmptyState icon="clock" title="还没有定时任务" hint="在下方添加，或让 AI 用 schedule_task 工具创建定时任务。" compact />
          )}
        </div>
      </div>

      <div className="wbx-card">
        <div className="wbx-card-head">
          <div className="wbx-card-title"><Icon name="plus" size={15} /> 新建定时任务</div>
        </div>
        <div className="sched-form wbx-sched-form">
          <input className="set-select set-combo" placeholder="名称（可选）" value={newS.name} onChange={(e) => setNewS({ ...newS, name: e.target.value })} aria-label="任务名称" />
          <select className="set-select" value={newS.action} onChange={(e) => setNewS({ ...newS, action: e.target.value })} aria-label="任务动作">
            <option value="message">消息任务</option>
            <option value="notify">推送提醒</option>
            <option value="backup">备份</option>
            <option value="workflow">流程</option>
            <option value="command">本机命令</option>
          </select>
          <select className="set-select" value={newS.every ? "every" : newS.cron ? "cron" : "time"} onChange={(e) => setNewS({ ...newS, every: "", cron: "", time: e.target.value === "time" ? "09:00" : newS.time })} aria-label="触发方式">
            <option value="time">每日时间</option>
            <option value="every">间隔分钟</option>
            <option value="cron">Cron 表达式</option>
          </select>
          {!newS.every && !newS.cron && <input className="set-select set-combo" value={newS.time} onChange={(e) => setNewS({ ...newS, time: e.target.value })} aria-label="每日时间" />}
          {newS.every !== "" && <input className="set-select set-combo" type="number" placeholder="分钟" value={newS.every} onChange={(e) => setNewS({ ...newS, every: e.target.value })} aria-label="间隔分钟" />}
          {newS.cron && <input className="set-select set-combo" placeholder="分 时 日 月 周，如 30 9 * * 1" value={newS.cron} onChange={(e) => setNewS({ ...newS, cron: e.target.value })} aria-label="Cron 表达式" />}
          {newS.action === "command"
            ? <input className="set-select set-combo" placeholder="本机命令（如 python run_once.py --any-topic）" value={newS.command} onChange={(e) => setNewS({ ...newS, command: e.target.value })} aria-label="本机命令" />
            : <input className="set-select set-combo" placeholder="内容" value={newS.text} onChange={(e) => setNewS({ ...newS, text: e.target.value })} aria-label="任务内容" />}
          <button className={`msg-op${newS.off_peak ? " is-on" : ""}`} onClick={() => setNewS({ ...newS, off_peak: !newS.off_peak })}>{newS.off_peak ? "错峰 ✓" : "高峰错峰"}</button>
          <button className="confirm-btn confirm-primary" onClick={add}><Icon name="plus" size={13} />添加</button>
        </div>
        {saveErr && <div className="empty-tip is-err">{saveErr}</div>}
      </div>
    </div>
  );
}

export function WorkbenchPage({ onApply, onPickSession, tab: tabProp, onTab, onOpenChat }) {
  const [status, setStatus] = React.useState(null);
  const [sys, setSys] = React.useState(null);
  const [sessions, setSessions] = React.useState([]);
  const [files, setFiles] = React.useState({ recent: [] });
  const [procs, setProcs] = React.useState({});
  const [checkpoint, setCheckpoint] = React.useState(null);
  const [missingDeps, setMissingDeps] = React.useState([]);
  const [backups, setBackups] = React.useState([]);
  const [budget, setBudget] = React.useState(0);
  const [showAllArtifacts, setShowAllArtifacts] = React.useState(false);
  const [prompts, setPrompts] = React.useState([]);
  const [templates, setTemplates] = React.useState({});
  const [runningJobs, setRunningJobs] = React.useState([]);
  const [recentJobs, setRecentJobs] = React.useState([]);
  const [jobCounts, setJobCounts] = React.useState(null);
  const [schedules, setSchedules] = React.useState([]);
  const [schedulesLoaded, setSchedulesLoaded] = React.useState(false);
  const [schedulesErr, setSchedulesErr] = React.useState("");
  const [updatedAt, setUpdatedAt] = React.useState("");
  const [backingUp, setBackingUp] = React.useState(false);
  const [taskFocus, setTaskFocus] = React.useState(null);
  const [tabState, setTabState] = React.useState("overview");
  const tab = tabProp ?? tabState;
  const setTab = React.useCallback((next) => {
    setTabState(next);
    onTab?.(next);
  }, [onTab]);

  const loadSchedules = React.useCallback(async () => {
    try {
      const d = await api.getSchedules();
      setSchedules((d && d.schedules) || []);
      setSchedulesErr("");
    } catch {
      setSchedulesErr("定时任务加载失败（后端未连接）");
    } finally {
      setSchedulesLoaded(true);
    }
  }, []);

  // 全量刷新：态势走 /v1/situation 单一事实源（人+AI 同源），15s 轮询（页面隐藏时自动暂停）
  const refresh = React.useCallback(async () => {
    const [sit, pm, tk, st2, run, jb] = await Promise.all([
      api.getSituation().catch(() => null),
      api.getPrompts().catch(() => null),
      api.getTasks().catch(() => null),
      api.getStatus().catch(() => null),
      api.runningJobs().catch(() => null),
      api.jobs({ limit: 6 }).catch(() => null),
    ]);
    loadSchedules();
    if (st2) {
      setSys(st2);
      setBudget(Number(st2.monthly_budget) || 0);
    }
    if (sit) {
      setStatus({
        monthly_cost: (sit.usage && sit.usage.month_cost) || 0,
        usage_total: {
          cache_hit: (sit.usage && sit.usage.cache_hit) || 0,
          prompt: (sit.usage && sit.usage.prompt_tokens) || 0,
          completion: (sit.usage && sit.usage.completion_tokens) || 0,
        },
        mode: (sit.system && sit.system.mode) || "dialog",
        model: (sit.system && sit.system.model) || "",
      });
      setSessions(((sit.recent && sit.recent.sessions) || []).slice(0, 6));
      setFiles({ recent: (sit.recent && sit.recent.files) || [] });
      setProcs(sit.processes || {});
      setCheckpoint(sit.checkpoint && (sit.checkpoint.name || sit.checkpoint.status || sit.checkpoint.pending || sit.checkpoint.notes) ? sit.checkpoint : null);
      setMissingDeps(((sit.health && sit.health.missing_deps) || []).map((n) => ({ name: n, ok: false })));
      setBackups(sit.health && sit.health.last_backup ? [{ mtime: sit.health.last_backup }] : []);
    }
    if (pm) setPrompts(pm);
    if (tk && tk.templates) setTemplates(tk.templates);
    setRunningJobs((run && run.jobs) || []);
    if (jb) {
      setRecentJobs(jb.jobs || []);
      setJobCounts(jb.counts || null);
    }
    setUpdatedAt(new Date().toTimeString().slice(0, 5));
  }, [loadSchedules]);

  usePoll(refresh, 15000);
  React.useEffect(() => onSoftRefresh(() => { refresh(); loadSchedules(); }), [refresh, loadSchedules]);

  const u = (status && status.usage_total) || {};
  const runningProcs = Object.values(procs || {}).filter((p) => !p.exited);
  const allRunning = runningJobs.length + runningProcs.length;
  const counts = jobCounts || { all: 0, favorite: 0, pinned: 0, ignored: 0, deleted: 0 };
  const recentFilesAll = ((files && files.recent) || []).map((f) => {
    if (f && typeof f === "object") {
      const p = f.path || "";
      return { ...f, path: p, name: f.name || String(p).split(/[\\/]/).pop() || "未命名文件" };
    }
    const p = String(f || "");
    return { path: p, name: p.split(/[\\/]/).pop() || "未命名文件" };
  }).filter((f) => f.path);
  const isToolArtifact = (f) => /\.(exe|dll|pyd|pyc|sys|msi)$/i.test(f.name || "")
    || /(^|[\\/])(site-packages|node_modules|\.venv|venv)([\\/]|$)/i.test(f.path || "");
  const deliverableFiles = recentFilesAll.filter((f) => !isToolArtifact(f));
  const hiddenArtifacts = recentFilesAll.length - deliverableFiles.length;
  const recentFiles = showAllArtifacts ? recentFilesAll : deliverableFiles;
  const used = (prompts || []).filter((p) => p.enabled !== false && p.use_count > 0)
    .sort((a, b) => (b.use_count || 0) - (a.use_count || 0));
  const unused = (prompts || []).filter((p) => p.enabled !== false && !p.use_count);
  const quickActs = used.slice(0, 4).concat(unused.slice(0, Math.max(0, 4 - used.length)));
  const tplEntries = Object.entries(templates || {}).slice(0, 4);
  const enabledSchedules = schedules.filter((s) => s.enabled !== false);
  const nextSchedule = enabledSchedules.find((s) => s.next_run);
  const today = new Date();
  const summaryBits = [
    allRunning ? `${allRunning} 个任务处理中` : "当前空闲",
    counts.all ? `${counts.all} 条任务记录` : "还没有任务记录",
    missingDeps.length ? `${missingDeps.length} 项依赖缺失` : "依赖完整",
  ];

  const stopProc = async (name) => {
    try {
      await api.stopProcess(name).catch(() => null);
      refresh();
    } catch (e) { silentWarn(e, "WorkbenchPage"); }
  };
  const openFile = async (path, dir = false) => {
    try {
      await (dir ? api.openDir(path) : api.openFile(path)).catch(() => null);
    } catch (e) { silentWarn(e, "WorkbenchPage"); }
  };
  const doBackup = async () => {
    if (backingUp) return;
    setBackingUp(true);
    try {
      const d = await api.createBackup().catch(() => null);
      if (d && d.ok !== false) {
        const bl = await api.listBackups().catch(() => null);
        if (bl && Array.isArray(bl.backups) && bl.backups.length) setBackups(bl.backups);
        else setBackups([{ mtime: new Date().toTimeString().slice(0, 5) }]);
      }
    } catch (e) { silentWarn(e, "WorkbenchPage"); }
    setBackingUp(false);
  };
  const resumeCheckpoint = () => {
    if (!checkpoint) return;
    const lines = [
      `任务：${checkpoint.name || "未命名任务"}`,
      checkpoint.status ? `状态：${checkpoint.status}` : "",
      checkpoint.pending && checkpoint.pending.length ? `剩余待办：${checkpoint.pending.join("；")}` : "",
      checkpoint.notes ? `备注：${checkpoint.notes}` : "",
    ].filter(Boolean);
    onApply && onApply(`请继续完成以下任务（从检查点恢复）：\n${lines.join("\n")}`);
  };
  const openRecentJob = (job) => {
    setTaskFocus(job.id);
    setTab("tasks");
  };

  return (
    <div className="page wbx-page">
      <div className="page-head wbx-head">
        <div>
          <h1>工作台</h1>
          <p>
            {greet()} · {today.getMonth() + 1}月{today.getDate()}日{" "}
            {["日", "一", "二", "三", "四", "五", "六"][today.getDay()]}
            <span className="wbx-head-summary"> · {summaryBits.join(" · ")}</span>
          </p>
        </div>
        <div className="wbx-head-actions">
          <button className="confirm-btn" onClick={refresh} title="手动刷新态势与任务记录">
            <Icon name="refresh" size={13} />刷新{updatedAt ? ` · ${updatedAt}` : ""}
          </button>
          {onOpenChat && (
            <button className="confirm-btn confirm-primary" onClick={onOpenChat}>
              <Icon name="message" size={13} />回到会话
            </button>
          )}
        </div>
      </div>

      <div className="ab-tabs" role="tablist" aria-label="工作台分区">
        <button role="tab" aria-selected={tab === "overview"} className={`ab-tab ${tab === "overview" ? "ab-tab-on" : ""}`} onClick={() => setTab("overview")}>
          <Icon name="layout" size={15} /> 总览
        </button>
        <button role="tab" aria-selected={tab === "tasks"} className={`ab-tab ${tab === "tasks" ? "ab-tab-on" : ""}`} onClick={() => setTab("tasks")}>
          <Icon name="activity" size={15} /> 任务记录
          {counts.all > 0 && <span className="wbx-tab-badge">{counts.all}</span>}
        </button>
        <button role="tab" aria-selected={tab === "schedules"} className={`ab-tab ${tab === "schedules" ? "ab-tab-on" : ""}`} onClick={() => setTab("schedules")}>
          <Icon name="clock" size={15} /> 计划任务
          {enabledSchedules.length > 0 && <span className="wbx-tab-badge">{enabledSchedules.length}</span>}
        </button>
      </div>

      {tab === "tasks" ? (
        <TasksPage
          embedded
          focusId={taskFocus}
          onFocusHandled={() => setTaskFocus(null)}
          onOpenSession={onPickSession}
          onRetry={(job) => onApply?.(job.user_text)}
        />
      ) : tab === "schedules" ? (
        <SchedulesPanel
          schedules={schedules}
          setSchedules={setSchedules}
          loaded={schedulesLoaded}
          err={schedulesErr}
          refetch={loadSchedules}
        />
      ) : (
        <>
          {/* ① KPI 条：现在发生什么 */}
          <div className="wbx-kpis">
            <button className={`wbx-kpi${allRunning ? " is-active" : ""}`} onClick={() => setTab("tasks")} title="查看任务记录">
              <span className="wbx-kpi-ic is-brand"><Icon name="activity" size={18} /></span>
              <span className="wbx-kpi-txt">
                <b>{allRunning}</b>
                <span>{runningJobs.length ? "处理中任务" : "进行中"}</span>
                <em>{runningJobs.length ? `${runningJobs.length} 个生成 · ${runningProcs.length} 个进程` : (runningProcs.length ? `${runningProcs.length} 个后台进程` : "当前没有正在处理的作业")}</em>
              </span>
            </button>
            <button className="wbx-kpi" onClick={() => setTab("tasks")} title="打开任务记录管理">
              <span className="wbx-kpi-ic is-ok"><Icon name="list" size={18} /></span>
              <span className="wbx-kpi-txt">
                <b>{counts.all}</b>
                <span>任务记录</span>
                <em>收藏 {counts.favorite} · 置顶 {counts.pinned}{counts.ignored ? ` · 忽略 ${counts.ignored}` : ""}{counts.deleted ? ` · 已删除 ${counts.deleted}` : ""}</em>
              </span>
            </button>
            <div className="wbx-kpi" title={budget > 0 ? `本月累计成本 · 预算 ¥${budget}（达预算可拦截发送）` : "本月累计成本"}>
              <span className="wbx-kpi-ic is-warn"><Icon name="yen" size={18} /></span>
              <span className="wbx-kpi-txt">
                <b>¥{status ? Number(status.monthly_cost || 0).toFixed(2) : "…"}</b>
                <span>本月成本</span>
                {budget > 0 ? (
                  <>
                    <span className="wbx-kpi-bar" aria-hidden="true"><i style={{ width: `${Math.min(100, Math.round(((status?.monthly_cost || 0) / budget) * 100))}%` }} /></span>
                    <em>预算 ¥{budget} · 已用 {Math.min(100, Math.round(((status?.monthly_cost || 0) / budget) * 100))}%</em>
                  </>
                ) : <em>未设置月度预算</em>}
              </span>
            </div>
            <button className="wbx-kpi" onClick={() => setTab("schedules")} title="管理计划任务">
              <span className="wbx-kpi-ic is-ai"><Icon name="clock" size={18} /></span>
              <span className="wbx-kpi-txt">
                <b>{enabledSchedules.length}</b>
                <span>启用计划</span>
                <em>{nextSchedule ? `下次：${nextSchedule.next_run}` : (schedules.length ? "已全部停用" : "还没有定时任务")}</em>
              </span>
            </button>
          </div>

          <div className="wbx-grid wbx-grid-main">
            {/* 正在处理 */}
            <section className="wbx-card wbx-focus">
              <div className="wbx-card-head">
                <div className="wbx-card-title"><Icon name="activity" size={15} /> 正在处理<span className="wbx-count">{allRunning}</span></div>
                <button className="msg-op" onClick={() => setTab("tasks")}>全部任务记录 →</button>
              </div>
              {runningJobs.length > 0 && (
                <div className="wbx-run-list">
                  {runningJobs.map((j) => (
                    <div className="wbx-run-item" key={j.id}>
                      <span className="bg-jobs-dot" aria-hidden="true" />
                      <div className="wbx-run-main">
                        <b>{j.last_tool ? `正在执行 ${j.last_tool}` : "模型思考中"}</b>
                        <span>会话 {String(j.session_id || "").slice(0, 12) || "—"} · {Math.round(j.seconds || 0)}s · {j.events || 0} 个事件</span>
                      </div>
                      {j.session_id && <button className="confirm-btn" onClick={() => onPickSession?.(j.session_id)}>打开会话</button>}
                    </div>
                  ))}
                </div>
              )}
              {checkpoint && (
                <div className="wbx-checkpoint">
                  <div className="wbx-checkpoint-head">
                    <span className="wbx-flag is-warn"><Icon name="save" size={11} />可恢复检查点</span>
                    <b>{checkpoint.name || "未命名任务"}</b>
                    {checkpoint.status && <span className="pm-cat">{checkpoint.status}</span>}
                  </div>
                  {checkpoint.pending && checkpoint.pending.length > 0 && <div className="wbx-checkpoint-text">待办：{checkpoint.pending.join("；")}</div>}
                  {checkpoint.notes && <div className="wbx-checkpoint-text">{checkpoint.notes}</div>}
                  <button className="confirm-btn confirm-primary" onClick={resumeCheckpoint}><Icon name="play" size={12} />恢复任务</button>
                </div>
              )}
              {Object.keys(procs || {}).length > 0 && (
                <div className="wbx-proc-list">
                  {Object.entries(procs).map(([name, p]) => (
                    <div className="wbx-proc-item" key={name}>
                      <span className={`wbx-dot ${p.exited ? "is-off" : ""}`} />
                      <b>{name}</b>
                      <span className="wbx-proc-state">{p.exited ? "已退出" : "运行中"}</span>
                      {!p.exited && <button className="msg-op" onClick={() => stopProc(name)}>停止</button>}
                    </div>
                  ))}
                </div>
              )}
              {allRunning === 0 && !checkpoint && Object.keys(procs || {}).length === 0 && (
                <EmptyState icon="check" title="现在没有正在处理的任务" hint="在会话里发起任务后，生成进度、检查点与后台进程会实时出现在这里。" compact />
              )}
            </section>

            {/* 快捷行动 */}
            <section className="wbx-card wbx-actions">
              <div className="wbx-card-head">
                <div className="wbx-card-title"><Icon name="zap" size={15} /> 快捷行动</div>
              </div>
              {quickActs.length > 0 ? (
                <div className="wbx-act-list">
                  {quickActs.map((p) => (
                    <button className="wbx-act-row" key={p.id} title={p.desc || p.text} onClick={() => onApply && onApply(p.text)}>
                      <span className="wbx-act-ic">{p.icon || <Icon name="zap" size={15} />}</span>
                      <span className="wbx-act-main">
                        <b>{p.name}</b>
                        <span>{p.desc || String(p.text || "").slice(0, 34)}</span>
                      </span>
                      {p.use_count > 0 && <span className="wbx-act-use">×{p.use_count}</span>}
                      <Icon name="chevron-right" size={13} />
                    </button>
                  ))}
                </div>
              ) : (
                <EmptyState icon="zap" title="还没有快捷行动" hint="在「指令库」添加指令，或使用后高频指令会自动出现在这里。" compact />
              )}
              {tplEntries.length > 0 && (
                <>
                  <div className="wbx-subtitle"><Icon name="layers" size={13} /> 任务模板</div>
                  <div className="wbx-tpl-grid">
                    {tplEntries.map(([n, txt]) => (
                      <button className="wbx-tpl-card" key={n} title={String(txt).slice(0, 80)} onClick={() => onApply && onApply(txt)}>
                        <b>{n}</b>
                        <span>{String(txt).slice(0, 28)}…</span>
                      </button>
                    ))}
                  </div>
                </>
              )}
            </section>
          </div>

          <div className="wbx-grid wbx-grid-main">
            {/* 最近任务 */}
            <section className="wbx-card">
              <div className="wbx-card-head">
                <div className="wbx-card-title"><Icon name="list" size={15} /> 最近任务<span className="wbx-count">{counts.all}</span></div>
                <button className="msg-op" onClick={() => { setTaskFocus(null); setTab("tasks"); }}>管理全部记录 →</button>
              </div>
              <div className="wbx-recent-jobs">
                {recentJobs.map((j) => (
                  <button type="button" className={`wbx-job-row${j.pinned ? " is-pinned" : ""}`} key={j.id} onClick={() => openRecentJob(j)} title="查看任务详情">
                    <span className={`job-dot ${STATUS_DOT[j.status] || ""}`} aria-hidden="true" />
                    <span className="wbx-job-main">
                      <b>{j.user_text || "（无输入文本）"}</b>
                      <span>{shortTime(j.started_at)} · {j.step_count || 0} 步 · {fmtDur(j.duration_s)}{j.failed_count ? ` · ${j.failed_count} 失败` : ""}</span>
                    </span>
                    <span className="wbx-job-flags">
                      {j.pinned && <span className="wbx-flag is-pin"><Icon name="pin" size={11} />置顶</span>}
                      {j.favorite && <span className="wbx-flag is-fav"><Icon name="star" size={11} />收藏</span>}
                      {j.ignored && <span className="wbx-flag">已忽略</span>}
                    </span>
                    <Icon name="chevron-right" size={13} />
                  </button>
                ))}
                {recentJobs.length === 0 && (
                  <EmptyState icon="list" title="还没有任务记录" hint="在会话里跑一次任务，结束后这里会出现最近记录，可进入任务记录页进一步管理。" compact />
                )}
              </div>
            </section>

            {/* 最近产物 */}
            <section className="wbx-card">
              <div className="wbx-card-head">
                <div className="wbx-card-title">
                  <Icon name="package" size={15} /> 最近产物<span className="wbx-count">{deliverableFiles.length}{showAllArtifacts && hiddenArtifacts ? ` + ${hiddenArtifacts}` : ""}</span>
                </div>
                {hiddenArtifacts > 0 && (
                  <button className="msg-op" onClick={() => setShowAllArtifacts((v) => !v)}>
                    {showAllArtifacts ? "仅看交付物" : `显示全部（含 ${hiddenArtifacts} 工具产物）`}
                  </button>
                )}
              </div>
              <div className="wbx-file-list">
                {recentFiles.slice(0, 6).map((f) => (
                  <div className="wbx-file-item" key={f.path}>
                    <span className="wbx-file-ic"><Icon name={fileIcon(f.name || f.path)} size={14} /></span>
                    <span className="wbx-file-name" title={f.path}>{f.name}</span>
                    <span className="wbx-file-ops">
                      <button className="msg-op" onClick={() => openFile(f.path)}>打开</button>
                      <button className="msg-op" onClick={() => openFile(f.path, true)}>定位</button>
                    </span>
                  </div>
                ))}
                {recentFiles.length === 0 && (
                  <EmptyState icon="package" title="还没有产物" hint={deliverableFiles.length === 0 && hiddenArtifacts > 0 ? "最近只有工具/依赖产物（已隐藏）；AI 生成的文件会出现在这里。" : "AI 生成的文件会出现在这里。"} compact />
                )}
              </div>
              {!showAllArtifacts && hiddenArtifacts > 0 && (
                <div className="wbx-note" title="已过滤 .exe/.dll 等工具链文件与依赖目录（如 pyftmerge.exe / py7zr.exe）">
                  已隐藏 {hiddenArtifacts} 个工具/依赖产物（.exe 等，非交付物）· 可点右上角「显示全部」
                </div>
              )}
            </section>
          </div>

          <div className="wbx-grid wbx-grid-main">
            {/* 最近会话 */}
            <section className="wbx-card">
              <div className="wbx-card-head">
                <div className="wbx-card-title"><Icon name="message" size={15} /> 最近会话<span className="wbx-count">{sessions.length}</span></div>
                {onOpenChat && <button className="msg-op" onClick={onOpenChat}>打开会话页 →</button>}
              </div>
              <div className="wbx-sess-list">
                {sessions.map((s) => (
                  <button type="button" className="wbx-sess-item" key={s.id} onClick={() => onPickSession && onPickSession(s.id)}>
                    <span className="wbx-sess-ic"><Icon name="message" size={14} /></span>
                    <b>{s.name || "未命名会话"}</b>
                    <span className="wbx-sess-meta">
                      {s.msg_count} 条
                      {s.saved_at ? ` · ${String(s.saved_at).slice(5, 16).replace("T", " ")}` : ""}
                    </span>
                    <Icon name="chevron-right" size={13} />
                  </button>
                ))}
                {sessions.length === 0 && (
                  <EmptyState icon="message" title="还没有历史会话" hint="在「会话」页发出第一条消息后，最近会话会出现在这里，点一下即可继续。" compact />
                )}
              </div>
            </section>

            {/* 系统与运行环境 */}
            <section className="wbx-card">
              <div className="wbx-card-head">
                <div className="wbx-card-title"><Icon name="cpu" size={15} /> 系统与运行环境</div>
                {!backups.length && (
                  <button className="msg-op" disabled={backingUp} onClick={doBackup} title="立即创建数据与配置备份（可在 设置 → 高级 → 备份 恢复）">
                    {backingUp ? "备份中…" : "立即备份"}
                  </button>
                )}
              </div>
              <div className="wbx-facts">
                <div className="wbx-fact"><span>模型</span><b title={status?.model || sys?.model || ""}>{status?.model || sys?.model || "…"}</b></div>
                <div className="wbx-fact"><span>模式</span><b>{status && status.mode === "task" ? "任务模式" : "对话模式"}</b></div>
                <div className="wbx-fact"><span>累计输入</span><b>{(u.prompt || 0).toLocaleString()}</b></div>
                <div className="wbx-fact"><span>累计输出</span><b>{(u.completion || 0).toLocaleString()}</b></div>
                <div className="wbx-fact"><span>缓存命中</span><b>{(u.cache_hit || 0).toLocaleString()}</b></div>
                <div className="wbx-fact"><span>最近备份</span><b>{backups.length ? backups[0].mtime : "未备份"}</b></div>
                <div className="wbx-fact"><span>可选依赖</span><b className={missingDeps.length ? "warn-text" : "ok-text"}>{missingDeps.length ? `${missingDeps.length} 项缺失` : "完整"}</b></div>
                <div className="wbx-fact"><span>安全状态</span><b className={sys?.privacy ? "ok-text" : ""}>{sys?.privacy ? "隐私模式" : (sys?.cautious_mode ? "谨慎模式" : "标准")}</b></div>
              </div>
            </section>
          </div>
        </>
      )}
    </div>
  );
}

export default WorkbenchPage;
