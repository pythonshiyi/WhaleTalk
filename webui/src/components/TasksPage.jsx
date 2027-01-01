import React from "react";
import * as api from "../api.js";
import { Icon } from "./icons.jsx";
import EmptyState from "./EmptyState.jsx";
import { SkeletonList } from "./Skeleton.jsx";
import Overlay from "./Overlay.jsx";
import { ToastContext } from "./FlashToast.jsx";
import { usePoll } from "../usePoll.js";
import { onSoftRefresh } from "../softRefresh.js";

// ── 任务记录（执行历史）──
// 一轮生成 = 一条作业记录：可查看步骤、跳回会话、重跑；也可收藏 / 置顶 / 忽略 / 删除，
// 支持多选批量操作与撤销。管理标记由后端持久化（jobs 侧车元数据），刷新后仍保留。

const STATUS = {
  done: { label: "完成", cls: "is-ok" },
  error: { label: "出错", cls: "is-bad" },
  stopped: { label: "已停止", cls: "is-warn" },
};

const VIEWS = [
  { id: "all", label: "全部", icon: "list", title: "还没有执行记录", hint: "跑一次带工具的任务，结束后这里会出现一条记录。" },
  { id: "pinned", label: "置顶", icon: "pin", title: "还没有置顶的记录", hint: "点记录右侧的置顶按钮，重要任务会固定在最上面。" },
  { id: "favorite", label: "收藏", icon: "star", title: "还没有收藏的记录", hint: "点记录右侧的星标，把常用任务收在这里。" },
  { id: "ignored", label: "已忽略", icon: "eye-off", title: "没有忽略的记录", hint: "暂时不想看到的记录可以忽略，之后可在这里恢复。" },
  { id: "deleted", label: "已删除", icon: "trash", title: "回收站是空的", hint: "删除的记录会先进入这里，可随时恢复。" },
];
const VIEW_MAP = Object.fromEntries(VIEWS.map((v) => [v.id, v]));

const STATUS_FILTERS = [
  { id: "", label: "全部状态" },
  { id: "done", label: "完成" },
  { id: "error", label: "出错" },
  { id: "stopped", label: "已停止" },
];

const ACTION_TEXT = {
  pin: "已置顶",
  unpin: "已取消置顶",
  favorite: "已收藏",
  unfavorite: "已取消收藏",
  ignore: "已忽略",
  unignore: "已取消忽略",
  delete: "已删除",
  restore: "已恢复",
};

function fmtDur(s) {
  const v = Number(s) || 0;
  if (v <= 0) return "—";
  if (v < 60) return `${v.toFixed(1)}s`;
  const m = Math.floor(v / 60);
  return `${m}m${String(Math.round(v - m * 60)).padStart(2, "0")}s`;
}

function StepRow({ s, i }) {
  return (
    <div className={`job-step ${s.failed ? "is-failed" : ""}`}>
      <span className="job-step-i">{i + 1}</span>
      <span className="job-step-main">
        <b>{s.tool || "未知工具"}</b>
        {s.args_preview && <code>{s.args_preview}</code>}
        {s.error_preview && <span className="job-step-err">{s.error_preview}</span>}
      </span>
      <span className="job-step-meta">
        {s.duration ? `${Number(s.duration).toFixed(1)}s` : ""}
        <span className={s.failed ? "is-bad" : "is-ok"}>{s.failed ? "失败" : "完成"}</span>
      </span>
    </div>
  );
}

function JobRow({ job, view, checked, onCheck, onDetail, onAction, disabled }) {
  const st = STATUS[job.status] || { label: job.status || "—", cls: "" };
  const hasFail = (job.failed_count || 0) > 0;
  const stop = (e) => e.stopPropagation();
  return (
    <div className={`jobx-row${job.pinned ? " is-pinned" : ""}${job.ignored ? " is-ignored" : ""}${job.deleted ? " is-deleted" : ""}${checked ? " is-selected" : ""}`}>
      <input
        type="checkbox"
        className="jobx-check"
        checked={checked}
        onChange={(e) => onCheck(job.id, e.target.checked)}
        aria-label={`选择任务：${job.user_text || job.id}`}
      />
      <button type="button" className="jobx-main" onClick={() => onDetail(job)} title="查看任务详情">
        <span className={`job-dot ${st.cls}`} aria-hidden="true" />
        <span className="jobx-text">
          <span className="jobx-title">{job.user_text || "（无输入文本）"}</span>
          <span className="jobx-meta">
            <span>{job.started_at || ""}</span>
            <span className="job-sep">·</span>
            <span>{job.step_count || 0} 步</span>
            {hasFail ? <span className="job-fail">· {job.failed_count} 失败</span> : null}
            <span className="job-sep">·</span>
            <span>{fmtDur(job.duration_s)}</span>
            {job.model ? <><span className="job-sep">·</span><span>{job.model}</span></> : null}
            {job.deleted_at ? <><span className="job-sep">·</span><span>删除于 {job.deleted_at}</span></> : null}
          </span>
        </span>
      </button>
      <span className="jobx-flags">
        {job.pinned && <span className="jobx-flag is-pin"><Icon name="pin" size={11} />置顶</span>}
        {job.favorite && <span className="jobx-flag is-fav"><Icon name="star" size={11} />收藏</span>}
        {job.ignored && !job.deleted && <span className="jobx-flag is-ign">已忽略</span>}
        {job.deleted && <span className="jobx-flag is-del">已删除</span>}
      </span>
      <span className={`job-tag ${st.cls}`}>{st.label}</span>
      <span className="jobx-ops" onClick={stop}>
        {job.deleted ? (
          <button type="button" className="jobx-op is-restore" disabled={disabled} onClick={() => onAction("restore", [job.id])} title="恢复到任务记录">
            <Icon name="rotate" size={13} /><span>恢复</span>
          </button>
        ) : (
          <>
            <button type="button" className={`jobx-op${job.favorite ? " is-on" : ""}`} disabled={disabled}
              onClick={() => onAction(job.favorite ? "unfavorite" : "favorite", [job.id])}
              title={job.favorite ? "取消收藏" : "收藏"} aria-label={job.favorite ? "取消收藏" : "收藏"} aria-pressed={!!job.favorite}>
              <Icon name="star" size={14} fill={job.favorite ? "currentColor" : "none"} />
            </button>
            <button type="button" className={`jobx-op${job.pinned ? " is-on" : ""}`} disabled={disabled}
              onClick={() => onAction(job.pinned ? "unpin" : "pin", [job.id])}
              title={job.pinned ? "取消置顶" : "置顶"} aria-label={job.pinned ? "取消置顶" : "置顶"} aria-pressed={!!job.pinned}>
              <Icon name="pin" size={14} fill={job.pinned ? "currentColor" : "none"} />
            </button>
            <button type="button" className={`jobx-op${job.ignored ? " is-on" : ""}`} disabled={disabled}
              onClick={() => onAction(job.ignored ? "unignore" : "ignore", [job.id])}
              title={job.ignored ? "取消忽略" : "忽略（默认列表隐藏）"} aria-label={job.ignored ? "取消忽略" : "忽略"} aria-pressed={!!job.ignored}>
              <Icon name={job.ignored ? "eye" : "eye-off"} size={14} />
            </button>
            <button type="button" className="jobx-op is-danger" disabled={disabled}
              onClick={() => onAction("delete", [job.id])} title="删除（可在「已删除」恢复）" aria-label="删除">
              <Icon name="trash" size={14} />
            </button>
          </>
        )}
      </span>
      {view === "deleted" && <span className="jobx-right-arrow"><Icon name="chevron-right" size={13} /></span>}
    </div>
  );
}

export default function TasksPage({ onOpenSession, onRetry, embedded = false, focusId = null, onFocusHandled = null }) {
  const { toast } = React.useContext(ToastContext);
  const [data, setData] = React.useState(null);
  const [running, setRunning] = React.useState([]);
  const [err, setErr] = React.useState("");
  const [view, setView] = React.useState("all");
  const [status, setStatus] = React.useState("");
  const [limit, setLimit] = React.useState(50);
  const [q, setQ] = React.useState("");
  const [debouncedQ, setDebouncedQ] = React.useState("");
  const [onlyFailed, setOnlyFailed] = React.useState(false);
  const [detail, setDetail] = React.useState(null);
  const [selected, setSelected] = React.useState(() => new Set());
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q.trim()), 280);
    return () => clearTimeout(t);
  }, [q]);

  const load = React.useCallback(async () => {
    try {
      const [r, run] = await Promise.all([
        api.jobs({ limit, status, view, q: debouncedQ }),
        api.runningJobs().catch(() => ({ jobs: [] })),
      ]);
      if (r) { setData(r); setErr(""); }
      setRunning((run && run.jobs) || []);
    } catch {
      setErr("执行记录加载失败（后端未连接）");
    }
  }, [limit, status, view, debouncedQ]);

  React.useEffect(() => { load(); }, [load]);
  usePoll(load, 10000);
  React.useEffect(() => onSoftRefresh(() => { load(); }), [load]);
  React.useEffect(() => { setSelected(new Set()); }, [view, status, debouncedQ]);

  const openDetail = async (job) => {
    setDetail({ ...job, steps: job.steps || [], loading: true });
    try {
      const full = await api.jobDetail(job.id);
      if (full && full.id) setDetail({ ...full, steps: full.steps || [], loading: false });
      else setDetail((d) => (d ? { ...d, loading: false } : d));
    } catch {
      setDetail((d) => (d ? { ...d, loading: false } : d));
    }
  };

  // 工作台「最近任务」点击后直达指定记录详情
  React.useEffect(() => {
    if (!focusId) return undefined;
    let alive = true;
    (async () => {
      try {
        const full = await api.jobDetail(focusId);
        if (alive && full && full.id) setDetail({ ...full, steps: full.steps || [], loading: false });
        else if (alive) setErr("该任务记录不存在或已被清理");
      } catch {
        if (alive) setErr("任务详情加载失败（后端未连接）");
      } finally {
        if (alive) onFocusHandled && onFocusHandled();
      }
    })();
    return () => { alive = false; };
  }, [focusId]); // eslint-disable-line react-hooks/exhaustive-deps

  const doAction = async (action, ids) => {
    const idList = (Array.isArray(ids) ? ids : [ids]).filter(Boolean);
    if (!idList.length || busy) return;
    setBusy(true);
    try {
      const res = await api.manageJobs({ ids: idList, action });
      if (!res || res.ok === false) throw new Error((res && res.error) || "操作失败");
      const label = ACTION_TEXT[action] || "已更新";
      const undo = action === "delete" ? "restore" : action === "ignore" ? "unignore" : null;
      const text = `${label} ${idList.length} 条任务记录`;
      const act = undo ? { label: "撤销", onClick: () => { doAction(undo, idList); } } : null;
      toast(act ? `${text} · 可撤销` : text, act ? 5000 : 2600, act);
      setSelected(new Set());
      await load();
      if (detail && idList.includes(detail.id)) {
        const full = await api.jobDetail(detail.id).catch(() => null);
        if (full && full.id) setDetail((d) => (d && d.id === full.id ? { ...d, ...full, steps: full.steps || d.steps || [], loading: false } : d));
      }
    } catch (e) {
      toast(`操作失败：${(e && e.message) || "后端未连接"}`);
    } finally {
      setBusy(false);
    }
  };

  const allJobs = (data && data.jobs) || [];
  const counts = (data && data.counts) || { all: allJobs.length, favorite: 0, pinned: 0, ignored: 0, deleted: 0 };
  const query = debouncedQ.toLowerCase();
  const jobs = allJobs.filter((j) => {
    if (onlyFailed && !(j.failed_count > 0 || j.status === "error")) return false;
    if (!query) return true;
    return `${j.user_text || ""} ${j.error || ""} ${j.id || ""} ${j.session_id || ""} ${(j.steps || []).map((s) => s.tool).join(" ")}`.toLowerCase().includes(query);
  });
  const sum = (data && data.summary) || { count: 0, failed: 0, seconds: 0 };
  const viewMeta = VIEW_MAP[view] || VIEW_MAP.all;
  const viewCount = Number.isFinite(Number(counts[view])) ? Number(counts[view]) : jobs.length;

  const selectedJobs = allJobs.filter((j) => selected.has(j.id));
  const allSelected = jobs.length > 0 && jobs.every((j) => selected.has(j.id));
  const allFav = selectedJobs.length > 0 && selectedJobs.every((j) => j.favorite);
  const allPin = selectedJobs.length > 0 && selectedJobs.every((j) => j.pinned);

  const toggleOne = (id, checked) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id); else next.delete(id);
      return next;
    });
  };
  const toggleAll = () => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (allSelected) jobs.forEach((j) => next.delete(j.id));
      else jobs.forEach((j) => next.add(j.id));
      return next;
    });
  };
  const resetFilters = () => { setView("all"); setStatus(""); setQ(""); setDebouncedQ(""); setOnlyFailed(false); };

  const filtersActive = !!(query || onlyFailed || status || view !== "all");

  return (
    <div className={embedded ? "page-embedded jobx-page" : "page jobx-page"}>
      {!embedded && (
        <div className="page-head">
          <h1>任务记录</h1>
          <p>每一次执行都是一条可管理的记录：查看步骤、收藏置顶、忽略或删除，也可以跳回会话或重跑。</p>
        </div>
      )}

      {running.length > 0 && (
        <div className="job-running jobx-running">
          <span className="bg-jobs-dot" aria-hidden="true" />
          <b>{running.length} 个任务正在运行</b>
          {running.slice(0, 3).map((j) => (
            <span key={j.id} className="job-running-item">
              {j.last_tool ? `执行 ${j.last_tool}` : "模型思考中"} · {Math.round(j.seconds || 0)}s
              {j.session_id && <button className="msg-op" onClick={() => onOpenSession?.(j.session_id)}>打开</button>}
            </span>
          ))}
        </div>
      )}

      <div className="jobx-stats" role="tablist" aria-label="任务记录视图">
        {VIEWS.map((v) => (
          <button
            key={v.id}
            type="button"
            role="tab"
            aria-selected={view === v.id}
            className={`jobx-stat${view === v.id ? " is-on" : ""} is-${v.id}`}
            onClick={() => { setView(v.id); setLimit(50); }}
          >
            <span className="jobx-stat-ic"><Icon name={v.icon} size={16} /></span>
            <span className="jobx-stat-txt">
              <b>{counts[v.id] ?? 0}</b>
              <span>{v.label}</span>
            </span>
          </button>
        ))}
      </div>

      <div className="jobx-toolbar">
        <div className="jobx-search-wrap">
          <Icon name="search" size={14} />
          <input
            className="jobx-search"
            placeholder="搜索任务文本 / 工具名 / 会话 ID…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            aria-label="搜索任务记录"
          />
          {q && <button className="jobx-search-clear" onClick={() => setQ("")} aria-label="清空搜索">×</button>}
        </div>
        <div className="jobx-status-filter" role="group" aria-label="按状态筛选">
          {STATUS_FILTERS.map((f) => (
            <button
              key={f.id || "all"}
              type="button"
              className={`jobx-chip${status === f.id ? " is-on" : ""}`}
              aria-pressed={status === f.id}
              onClick={() => setStatus(f.id)}
            >{f.label}</button>
          ))}
          <button
            type="button"
            className={`jobx-chip${onlyFailed ? " is-on" : ""}`}
            aria-pressed={onlyFailed}
            onClick={() => setOnlyFailed((v) => !v)}
          >有失败步骤</button>
        </div>
        <button className="jobx-icon-btn" onClick={load} title="刷新" aria-label="刷新任务记录"><Icon name="refresh" size={14} /></button>
      </div>

      {data && jobs.length > 0 && (
        <div className="jobx-bulkbar" role="region" aria-label="批量管理任务记录">
          <label className="jobx-selectall">
            <input type="checkbox" className="jobx-check" checked={allSelected} onChange={toggleAll} aria-label="全选当前列表" />
            <span>{selected.size > 0 ? `已选 ${selected.size} 条` : "全选本页"}</span>
          </label>
          {selected.size > 0 ? (
            <div className="jobx-bulk-ops">
              {view === "deleted" ? (
                <button className="jobx-bulk-btn" disabled={busy} onClick={() => doAction("restore", [...selected])}><Icon name="rotate" size={13} />恢复</button>
              ) : (
                <>
                  <button className="jobx-bulk-btn" disabled={busy} onClick={() => doAction(allFav ? "unfavorite" : "favorite", [...selected])}>
                    <Icon name="star" size={13} />{allFav ? "取消收藏" : "收藏"}
                  </button>
                  <button className="jobx-bulk-btn" disabled={busy} onClick={() => doAction(allPin ? "unpin" : "pin", [...selected])}>
                    <Icon name="pin" size={13} />{allPin ? "取消置顶" : "置顶"}
                  </button>
                  {view !== "ignored" && (
                    <button className="jobx-bulk-btn" disabled={busy} onClick={() => doAction("ignore", [...selected])}><Icon name="eye-off" size={13} />忽略</button>
                  )}
                  {view === "ignored" && (
                    <button className="jobx-bulk-btn" disabled={busy} onClick={() => doAction("unignore", [...selected])}><Icon name="eye" size={13} />取消忽略</button>
                  )}
                  <button className="jobx-bulk-btn is-danger" disabled={busy} onClick={() => doAction("delete", [...selected])}><Icon name="trash" size={13} />删除</button>
                </>
              )}
              <button className="jobx-bulk-btn is-ghost" onClick={() => setSelected(new Set())}>取消选择</button>
            </div>
          ) : (
            <span className="jobx-bulk-hint">{viewCount} 条{view === "deleted" ? "已删除记录" : view === "ignored" ? "已忽略记录" : "记录"}{allJobs.length < viewCount ? `（已加载 ${allJobs.length} 条）` : ""} · 勾选后可批量收藏、置顶、忽略或删除</span>
          )}
        </div>
      )}

      {err && <div className="empty-tip is-err">{err}</div>}
      {!data && !err && <SkeletonList rows={5} />}
      {data && jobs.length === 0 && (
        <EmptyState
          icon={viewMeta.icon}
          title={filtersActive ? "没有匹配的记录" : viewMeta.title}
          hint={filtersActive ? "换个筛选条件看看，或清除筛选查看全部记录。" : viewMeta.hint}
          action={filtersActive ? <button className="confirm-btn" onClick={resetFilters}>清除筛选</button> : null}
        />
      )}
      {jobs.length > 0 && (
        <div className="job-list jobx-list">
          {jobs.map((j) => (
            <JobRow
              key={j.id}
              job={j}
              view={view}
              disabled={busy}
              checked={selected.has(j.id)}
              onCheck={toggleOne}
              onDetail={openDetail}
              onAction={doAction}
            />
          ))}
        </div>
      )}
      {data && allJobs.length >= limit && (
        <div className="jobs-more">
          <button className="msg-btn" onClick={() => setLimit((v) => Math.min(500, v + 50))}>加载更多（已显示 {allJobs.length} 条）</button>
        </div>
      )}
      {data && jobs.length > 0 && (
        <div className="jobx-foot">
          当前视图共 {viewCount} 条 · 本次已加载 {allJobs.length} 条{sum.failed ? ` · 含失败 ${sum.failed} 条` : ""}
        </div>
      )}

      {detail && (
        <Overlay title={`任务详情 · ${detail.started_at || ""}`} onClose={() => setDetail(null)} wide>
          <div className="job-detail jobx-detail">
            <div className="job-detail-head">
              <div className="jobx-detail-title">
                {(detail.favorite || detail.pinned || detail.ignored || detail.deleted) && (
                  <div className="jobx-detail-flags">
                    {detail.pinned && <span className="jobx-flag is-pin"><Icon name="pin" size={11} />置顶</span>}
                    {detail.favorite && <span className="jobx-flag is-fav"><Icon name="star" size={11} />收藏</span>}
                    {detail.ignored && <span className="jobx-flag is-ign">已忽略</span>}
                    {detail.deleted && <span className="jobx-flag is-del">已删除（可恢复）</span>}
                  </div>
                )}
                <b>{detail.user_text || "（无输入文本）"}</b>
                <div className="job-meta">
                  <span>{STATUS[detail.status]?.label || detail.status || "—"}</span>
                  <span className="job-sep">·</span>
                  <span>{detail.step_count || 0} 步</span>
                  <span className="job-sep">·</span>
                  <span>{fmtDur(detail.duration_s)}</span>
                  {typeof detail.model_wait_seconds === "number" && (
                    <>
                      <span className="job-sep">·</span>
                      <span>模型等待 {fmtDur(detail.model_wait_seconds)}</span>
                      <span className="job-sep">·</span>
                      <span>工具 {fmtDur(detail.tool_seconds)}</span>
                      {detail.model_rounds ? <><span className="job-sep">·</span><span>{detail.model_rounds} 轮模型</span></> : null}
                    </>
                  )}
                  {detail.failed_count ? <span className="job-fail"> · {detail.failed_count} 失败</span> : null}
                </div>
              </div>
              <div className="job-detail-ops jobx-detail-ops">
                {detail.deleted ? (
                  <button className="confirm-btn" disabled={busy} onClick={() => doAction("restore", [detail.id])}><Icon name="rotate" size={13} />恢复记录</button>
                ) : (
                  <>
                    <button className="confirm-btn" disabled={busy} onClick={() => doAction(detail.favorite ? "unfavorite" : "favorite", [detail.id])}>
                      <Icon name="star" size={13} fill={detail.favorite ? "currentColor" : "none"} />{detail.favorite ? "取消收藏" : "收藏"}
                    </button>
                    <button className="confirm-btn" disabled={busy} onClick={() => doAction(detail.pinned ? "unpin" : "pin", [detail.id])}>
                      <Icon name="pin" size={13} fill={detail.pinned ? "currentColor" : "none"} />{detail.pinned ? "取消置顶" : "置顶"}
                    </button>
                    <button className="confirm-btn" disabled={busy} onClick={() => doAction(detail.ignored ? "unignore" : "ignore", [detail.id])}>
                      <Icon name={detail.ignored ? "eye" : "eye-off"} size={13} />{detail.ignored ? "取消忽略" : "忽略"}
                    </button>
                    <button className="confirm-btn confirm-danger" disabled={busy} onClick={() => doAction("delete", [detail.id])}>
                      <Icon name="trash" size={13} />删除
                    </button>
                  </>
                )}
                {detail.session_id && <button className="confirm-btn" onClick={() => { setDetail(null); onOpenSession?.(detail.session_id); }}>打开会话</button>}
                {detail.user_text && <button className="confirm-btn confirm-primary" onClick={() => { setDetail(null); onRetry?.(detail); }}>带入输入框重跑</button>}
              </div>
            </div>
            {detail.error && <div className="empty-tip is-err">{detail.error}</div>}
            {detail.loading ? <div className="empty-tip is-loading">读取步骤…</div> : (
              <div className="job-steps">
                {(detail.steps || []).length === 0 && <div className="empty-tip">这次作业没有工具步骤。</div>}
                {(detail.steps || []).map((s, i) => <StepRow key={i} s={s} i={i} />)}
              </div>
            )}
          </div>
        </Overlay>
      )}
    </div>
  );
}
