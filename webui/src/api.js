// @ts-check
// ── 后端 API 封装 ─────────────────────────────────────
// 同源访问（生产：api_server 服务静态文件；开发：vite proxy 代理到后端 8745，
// 见 vite.config.js）。全部请求走相对路径，无端口硬编码（P2-2）。
// token 自动获取：1) localStorage → 2) URL ?token= → 3) 本机端点 /v1/token 自取。
// 后端不可用时一律抛出带中文描述的异常，由界面明确提示（不提供任何假数据兜底）。
//
// ── 类型契约（P1-4）──────────────────────────────────
// 本文件开启 @ts-check，所有类型以 JSDoc typedef 声明，是「前端字段 ↔ 后端字段」
// 对齐的唯一依据。后端改动字段时**必须**同步更新下方 typedef，否则
// `npm run typecheck`（tsc --noEmit）会直接报错——从根上杜绝 web_search 漏传
// 这类静默失效（v3.8.2 曾发生：streamChat 解构/请求体漏掉该字段）。

const TOKEN_KEY = "whaletalk.api.token";
const REQUEST_TIMEOUT = 15000;

// ── 类型定义 ─────────────────────────────────────────

/**
 * 聊天消息（DeepSeek API 消息链；tools 模式必须完整回传 assistant→tool 对，
 * 缺一环后端 `_sanitize_messages` 会清洗掉，模型将看不到工具结果）。
 * @typedef {Object} ChatMessage
 * @property {"system"|"user"|"assistant"|"tool"} role 消息角色
 * @property {string|null} [content] 正文；assistant 可仅携带 tool_calls（content 为 null）
 * @property {string} [reasoning_content] assistant 的思考增量（前端须一并回传）
 * @property {Array<{id:string, type:"function", function:{name:string, arguments?:string}}>} [tool_calls]
 *   assistant 发起的工具调用
 * @property {string} [tool_call_id] tool 消息回执指向的调用 id（格式 call_0 / call_1 …）
 * @property {string} [name] tool 消息的工具名
 * @property {Array<string>} [images] 会话图片路径/URL（当前模型非视觉时后端自动切视觉模型）
 */

/**
 * SSE 流式事件（POST /v1/chat/stream 的 data 帧）。
 * 字段按事件类型取用：reasoning/content→text；tool_start/tool→name+args(+result)；
 * tool_duration→name+duration；usage→usage 对象；compressed→removed_turns 等；
 * ask/approval→id/kind/提示语；error→message。
 * @typedef {Object} SSEEvent
 * @property {"reasoning"|"content"|"tool_start"|"tool"|"tool_duration"|"usage"|"metrics"|"compressed"|"notice"|"retry"|"stage"|"ask_request"|"approval_request"|"plan_request"|"task_plan"|"task_recall"|"needs_confirmation"|"interrupted"|"replay_end"|"session"|"done"|"error"} type 事件类型
 * @property {string} [text] 增量文本
 * @property {string} [name] 工具名
 * @property {Object} [args] 工具参数
 * @property {Object} [result] 工具结果
 * @property {number} [duration] 工具耗时（秒）
 * @property {{prompt:number, completion:number, cache_hit:number, cache_miss:number}} [usage] token 用量与缓存命中
 * @property {Object} [metrics] 实时速率统计（首次字延迟/输出 tok/s 等）
 * @property {string} [phase] stage 事件阶段（connecting/preparing/planning/planned/awaiting/thinking/writing/tool/retrying/compacting）
 * @property {string} [detail] stage 事件副文案（进度/说明）
 * @property {number} [chars] planning 阶段已起草字数
 * @property {number} [steps] planned 阶段计划总步数
 * @property {string} [tool] tool 阶段工具名
 * @property {number} [elapsed_ms] stage 事件触发时距作业创建的毫秒数（阶段时间线用）
 * @property {{removed_turns:number, removed_msgs?:number, mode:string, archived_path?:string}} [compressed] 上下文压缩信息
 * @property {string} [id] 审批/询问请求 id（回传 /v1/respond）
 * @property {string} [kind] 审批类别（ask/approval）
 * @property {string} [message] 错误信息；needs_confirmation 时为费用提示文案
 * @property {number} [estimated_cost] needs_confirmation：本次请求预估费用（元）
 * @property {number} [threshold] needs_confirmation：触发确认的费用阈值（元）
 */

/**
 * 长任务计划（任务模式）。
 * @typedef {Object} TaskPlan
 * @property {string} plan_id
 * @property {string} session_id
 * @property {string} goal
 * @property {"running"|"paused"|"blocked"|"completed"|"cancelled"} status
 * @property {Array<{id:number,title:string,status:string,evidence:string,verification:Object,attempts:number,last_error:string,updated_at:string}>} steps
 * @property {number} done
 * @property {number} total
 * @property {number} failed
 * @property {number} skipped
 * @property {number|null} current_step
 * @property {string} created_at
 * @property {string} updated_at
 */

/**
 * streamChat 事件处理器集合。
 * @typedef {Object} StreamHandlers
 * @property {(text:string)=>void} [onReasoning] 思考增量
 * @property {(text:string)=>void} [onContent] 正文增量
 * @property {(ev:SSEEvent)=>void} [onToolStart] 工具开始
 * @property {(ev:SSEEvent)=>void} [onTool] 工具完成（同时后端已写 tasklog/审计）
 * @property {(ev:SSEEvent)=>void} [onToolDuration] 工具耗时
 * @property {(ev:SSEEvent)=>void} [onUsage] 用量与缓存命中（同时后端已累计统计）
 * @property {(ev:SSEEvent)=>void} [onMetrics] 实时速率统计（每条回复）
 * @property {(ev:SSEEvent)=>void} [onCompressed] 上下文已压缩
 * @property {(ev:SSEEvent)=>void} [onNotice] 生成过程的可见提示（截断/循环防护/未正常完成等）
 * @property {(ev:SSEEvent)=>void} [onRetry] 模型网关自动重试进度（429/网络/5xx/备用网关）
 * @property {(ev:SSEEvent)=>void} [onStage] AI 当前工作阶段（连接/规划/思考/执行工具/输出/重试…）
 * @property {(ev:SSEEvent)=>void} [onAskRequest] 询问（需 POST /v1/respond 回传）
 * @property {(ev:SSEEvent)=>void} [onApprovalRequest] 审批请求
 * @property {(ev:SSEEvent)=>void} [onPlanRequest] 工具批计划确认（steps，可编辑参数后回传）
 * @property {(ev:SSEEvent)=>void} [onTaskPlan] 长任务计划进度（steps/status/done/total）
 * @property {(ev:SSEEvent)=>void} [onTaskRecall] P6-2 产物直达卡片（历史任务结构化结果，零模型调用）
 * @property {(ev:SSEEvent)=>void} [onNeedsConfirmation] 任务级成本预检需用户确认（确认后带 cost_confirmed 重发）
 * @property {(ev:SSEEvent)=>void} [onInterrupted] R1/R3 本轮生成中断，已保留半截内容，可点「继续」
 * @property {(ev:SSEEvent)=>void} [onReplayEnd] R1 跨重启静态回放结束（作业可能未完成，不伪装成 done）
 * @property {(ev:SSEEvent)=>void} [onSession] 后端分配的会话 id（{id,stream_id}）
 * @property {(ev?:SSEEvent)=>void} [onDone] 正常结束（后端已自动落盘会话）
 * @property {(message:string, meta?:SSEEvent)=>void} [onError] 错误（meta 带 code/retryable/retried）
 */

/**
 * streamChat 请求参数（与后端 /v1/chat/stream 请求体字段一一对应）。
 * @typedef {Object} StreamChatParams
 * @property {ChatMessage[]} messages 消息链（含历史，tools 模式须完整回传 assistant/tool 对）
 * @property {string} [model] 模型名
 * @property {string} [thinking] 思考档位 none/low/medium/high/max/auto
 * @property {boolean} [toolsEnabled] 是否启用工具（后端 tools_enabled）
 * @property {string} [mode] task / dialog（对话模式）
 * @property {string} [persona_id] 角色卡 id（对话模式生效；任务模式下仅开启 task_override 的角色卡生效；空 = 普通对话/默认任务人格）
 * @property {boolean} [web_search] 联网搜索开关（v3.8.1 起对话模式可用）
 * @property {boolean} [quiet_mode] 纯净对话总开关（停用角色卡与个性提示）
 * @property {string} [continue_prefix] 续写前缀（从该文本继续）
 * @property {string} [session_id] 已有会话 id（携带则后端生成后自动落盘）
 * @property {string} [stream_id] 本次生成的稳定标识（后端据此把生成交给独立作业，
 *   切换页面/多标签页不会中断；同 id 的重复请求视为订阅同一作业）
 * @property {string} [session_name] 会话名（后端兜底落盘用）
 * @property {string} [gw_session] 网关会话 id（第三方/OpenCode Go 网关的 x-opencode-session 头）
 * @property {boolean} [cost_confirmed] 费用确认闸：已由用户确认成本，放行本次请求
 * @property {number} [maxToolRounds] 工具轮次预算（0/缺省 = 不限）
 */

/**
 * 角色卡。
 * @typedef {Object} PersonaCard
 * @property {string} id
 * @property {string} name 角色名
 * @property {string} avatar 头像（emoji）
 * @property {string} [tagline] 一句话设定
 * @property {string} [personality] 性格
 * @property {string} [speaking_style] 说话方式
 * @property {string} [background] 背景
 * @property {string} [world] 世界/场景
 * @property {string} [relationship] 与用户的关系
 * @property {string} [greeting] 开场白
 * @property {string} [examples] 对话示例
 * @property {string} [boundaries] 角色边界
 * @property {boolean} [task_override] 是否在任务模式接管系统提示词（高级开关）
 * @property {string} [task_prompt] 任务模式系统提示词（task_override 开启且非空时生效）
 * @property {boolean} [builtin] 内置角色（不可删除）
 * @property {number} [memory_count] 角色记忆条数
 */

/**
 * 指令库条目。
 * @typedef {Object} PromptEntry
 * @property {string} id 唯一 id
 * @property {string} title 标题
 * @property {string} content 指令内容（支持 {{TEXT}}/{{DATE}}/{ASK:} 变量）
 * @property {string} [category] 分类
 * @property {Array<string>} [tags] 标签
 * @property {string} [shortcut] 短命令（输入框 / 触发）
 * @property {boolean} [disabled] 禁用
 */

/**
 * 会话元信息（sessions_index.json 结构）。
 * @typedef {Object} SessionMeta
 * @property {string} id
 * @property {string} name 会话标题
 * @property {string} model 模型名
 * @property {string} [persona_id] 绑定的角色卡 id
 * @property {number} [mtime] 修改时间戳
 * @property {number} [size] 文件大小
 * @property {boolean} [pinned] 置顶
 * @property {Array<string>} [tags] 标签
 * @property {boolean} [starred] 收藏
 */

// ── 通用请求 ─────────────────────────────────────────

import { silentWarn } from "./quiet.js";

// ── SSR/测试安全层（P2-3）─────────────────────────────
// api.js 被组件 import，node/SSR 环境没有 localStorage/location/history：
// 一切浏览器全局访问收敛到下方 helper，模块 import 零副作用、函数级降级。
// localStorage 不可用时退化为内存 Map——token 仍在请求期有效，仅不跨刷新持久化。
const _memStore = new Map();

/** @param {string} k @returns {string} */
function _lsGet(k) {
  try {
    if (typeof localStorage === "undefined") return _memStore.get(k) || "";
    return localStorage.getItem(k) || "";
  } catch {
    return _memStore.get(k) || "";
  }
}

/** @param {string} k @param {string} v */
function _lsSet(k, v) {
  try {
    if (typeof localStorage === "undefined") {
      _memStore.set(k, v);
      return;
    }
    localStorage.setItem(k, v);
  } catch {
    _memStore.set(k, v);
  }
}

/** @param {string} k */
function _lsDel(k) {
  try {
    if (typeof localStorage === "undefined") {
      _memStore.delete(k);
      return;
    }
    localStorage.removeItem(k);
  } catch {
    _memStore.delete(k);
  }
}

/** @returns {{search:string, pathname:string}|null} 非浏览器环境返回 null */
function _winLoc() {
  try {
    if (typeof location === "undefined") return null;
    return { search: location.search, pathname: location.pathname };
  } catch {
    return null;
  }
}

/** @param {string} url 静默 replaceState（SSR/隐私模式下 noop） */
function _histReplace(url) {
  try {
    if (typeof history !== "undefined") history.replaceState(null, "", url);
  } catch {
    /* noop */
  }
}

function getBase() {
  // 生产（api_server 同源）与开发（vite proxy → 8745）统一相对路径（P2-2），
  // 无端口硬编码：dev/prod 拓扑一致。
  return "";
}

/** @returns {string} 本地缓存的访问令牌（无则空串） */
function getToken() {
  let t = "";
  try {
    t = _lsGet(TOKEN_KEY);
    if (!t) {
      const loc = _winLoc();
      const m = loc && loc.search.match(/[?&]token=([^&]+)/);
      if (m) {
        t = decodeURIComponent(m[1]);
        _lsSet(TOKEN_KEY, t);
        if (loc) _histReplace(loc.pathname);
      }
    }
  } catch (e) { silentWarn(e, "api"); }
  return t;
}

/** @type {boolean | null} */
let backendOk = null;

async function _selfFetchToken() {
  try {
    const tr = await fetch(`${getBase()}/v1/token`, { signal: AbortSignal.timeout(2500) });
    if (tr.ok) {
      const tj = await tr.json();
      if (tj.token) {
        try {
          _lsSet(TOKEN_KEY, tj.token);
        } catch (e) { silentWarn(e, "api"); }
        return tj.token;
      }
    }
  } catch (e) { silentWarn(e, "api"); }
  return "";
}

/** 启动期并发请求共享一次 token 预取：避免首屏一批 401 再各自重试。
 * @returns {Promise<void>}
 */
/** @type {Promise<void>|null} */
let _tokenReady = null;
function ensureToken() {
  if (getToken()) return Promise.resolve();
  if (!_tokenReady) {
    _tokenReady = _selfFetchToken().then(() => {}).finally(() => { _tokenReady = null; });
  }
  return _tokenReady;
}

/** @returns {Promise<boolean>} 后端是否可用（结果缓存，可用后自动失效重探） */
export async function checkBackend() {
  if (backendOk !== null) return backendOk;
  const tryHealth = async (/** @type {string} */ token) => {
    const r = await fetch(`${getBase()}/health`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(2500),
    });
    return r;
  };
  try {
    let token = getToken();
    let r = await tryHealth(token);
    if (r.status === 401) {
      // token 缺失或失效：自取新 token 重试
      try {
        _lsDel(TOKEN_KEY);
      } catch (e) { silentWarn(e, "api"); }
      token = await _selfFetchToken();
      r = await tryHealth(token);
    }
    backendOk = r.ok;
  } catch {
    backendOk = false;
  }
  return backendOk;
}

/** @returns {Promise<boolean>} 后端当前是否健康（不缓存结果） */
export async function probeBackendHealth() {
  const tryHealth = async (/** @type {string} */ token) => {
    const r = await fetch(`${getBase()}/health`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(2500),
    });
    return r;
  };
  try {
    let token = getToken();
    let r = await tryHealth(token);
    if (r.status === 401) {
      try { _lsDel(TOKEN_KEY); } catch (e) { silentWarn(e, "api"); }
      token = await _selfFetchToken();
      r = await tryHealth(token);
    }
    return r.ok;
  } catch {
    return false;
  }
}

/**
 * 持续心跳：每 interval 秒探测一次，连接状态翻转时回调。
 * @param {number} [interval] 探测间隔毫秒
 * @param {(ok:boolean)=>void} [onChange] 状态翻转回调
 * @returns {()=>void} 停止探测函数
 */
export function watchBackend(interval = 5000, onChange) {
  let alive = true;
  /** @type {boolean|null} */
  let reported = null;   // 最近一次回调给 onChange 的状态(null=未定)
  let fails = 0;         // 连续失败数
  /** @param {boolean} ok */
  const set = (ok) => {
    if (reported === ok) return;
    reported = ok;
    try { onChange(ok); } catch (e) { silentWarn(e, "api"); }
    if (ok) backendOk = null;  // 恢复连接时重置缓存
  };
  const tick = async () => {
    if (!alive) return;
    let ok = false;
    try { ok = await probeBackendHealth(); } catch { ok = false; }
    if (ok) { fails = 0; }
    else { fails++; }
    // 在线基线：首次即定。
    if (reported === null) { set(ok); return; }
    if (ok && reported === false) { set(true); return; }         // 恢复：1 次成功即翻回
    if (!ok && reported !== false && fails >= 2) { set(false); } // 断开：需连续 2 次失败(防瞬断误报)
  };
  tick();
  const iv = setInterval(tick, interval);
  return () => { alive = false; clearInterval(iv); };
}

// 从错误响应里取出服务端的人话（{error} / {detail} / {error:{message}}），取不到给兜底
/** @param {Response} r @param {string} fallback @returns {Promise<string>} */
async function _errMessage(r, fallback) {
  try {
    const j = await r.json();
    if (j && typeof j === "object") {
      if (typeof j.detail === "string" && j.detail) return j.detail;
      if (typeof j.error === "string" && j.error) return j.error;
      if (j.error && typeof j.error === "object" && typeof j.error.message === "string") return j.error.message;
    }
  } catch (e) { silentWarn(e, "api"); }
  return fallback;
}

/**
 * 通用请求（GET 默认；带 body 时须 method:"POST"）。401 自动自取 token 重试一次。
 * @param {string} path
 * @param {RequestInit & {body?: string, timeout?: number}} [opts] timeout 毫秒，默认 15s；长任务按场景传
 * @returns {Promise<any>} 后端 JSON 响应体
 */
async function api(path, opts = {}) {
  // 先拿到 token 再发请求：启动时各组件并发初始化不再先吃一轮 401
  await ensureToken();
  const { timeout, ...fetchOpts } = opts;
  const timeoutMs = Number(timeout) > 0 ? Number(timeout) : REQUEST_TIMEOUT;
  const attempt = async (/** @type {string} */ token) => {
    const r = await fetch(`${getBase()}${path}`, {
      ...fetchOpts,
      signal: fetchOpts.signal || AbortSignal.timeout(timeoutMs),
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        ...(fetchOpts.headers || {}),
      },
    });
    return r;
  };
  let r;
  try {
    r = await attempt(getToken());
  } catch (e) {
    const why = e && e.name === "TimeoutError" ? "请求超时" : "后端服务未连接";
    throw new Error(why);
  }
  if (r.status === 401) {
    // token 缺失/失效（如启动时预取早于 checkBackend 拿到 token）：自取后重试一次
    try {
      _lsDel(TOKEN_KEY);
    } catch (e) { silentWarn(e, "api"); }
    const token = await _selfFetchToken();
    if (token) r = await attempt(token);
  }
  if (!r.ok) throw new Error(await _errMessage(r, `请求失败（${r.status}）`));
  return r.json();
}

// ── SSE 流式对话 ─────────────────────────────────────

// 多会话并发：同一个浏览器里可能同时有多个进行中的流，按 stream_id 存成一张表。
// 兼容旧格式（单对象 {stream_id,...}）：读取时迁移为表；写入始终写新表。
const ACTIVE_STREAM_KEY = "whaletalk.active.stream";
const ACTIVE_STREAM_TTL = 15 * 60 * 1000;

function _readActiveStreamMap() {
  /** @type {Record<string, any>} */
  const map = {};
  try {
    const raw = _lsGet(ACTIVE_STREAM_KEY);
    if (!raw) return map;
    const d = JSON.parse(raw);
    if (d && d.streams && typeof d.streams === "object") {
      for (const [k, v] of Object.entries(d.streams)) {
        if (v && v.stream_id) map[k] = v;
      }
      return map;
    }
    if (d && d.stream_id) map[String(d.stream_id)] = d;
  } catch (e) { silentWarn(e, "api"); }
  return map;
}

/** @param {any} map */
function _writeActiveStreamMap(map) {
  const now = Date.now();
  /** @type {Record<string, any>} */
  const keep = {};
  for (const [k, v] of Object.entries(map || {})) {
    if (!v || !v.stream_id) continue;
    if (now - Number(v.ts || 0) > ACTIVE_STREAM_TTL) continue;
    keep[k] = v;
  }
  try {
    if (Object.keys(keep).length === 0) _lsDel(ACTIVE_STREAM_KEY);
    else _lsSet(ACTIVE_STREAM_KEY, JSON.stringify({ streams: keep }));
  } catch (e) { silentWarn(e, "api"); }
}

/**
 * 记录进行中的流；刷新后可凭 stream_id + seq 从断点接回来。
 * 支持同一浏览器多个会话并发（按 stream_id 分别记录）。
 * @param {string} streamId
 * @param {string} sessionId
 */
export function setActiveStream(streamId, sessionId) {
  try {
    const id = String(streamId || "");
    if (!id) return;
    const map = _readActiveStreamMap();
    map[id] = {
      stream_id: id, session_id: String(sessionId || ""),
      seq: -1, ts: Date.now(),
    };
    _writeActiveStreamMap(map);
  } catch (e) { silentWarn(e, "api"); }
}

/** @returns {Array<{stream_id:string, session_id:string, seq:number, ts:number}>} */
export function getActiveStreams() {
  const map = _readActiveStreamMap();
  const now = Date.now();
  const out = [];
  for (const v of Object.values(map)) {
    if (!v || !v.stream_id) continue;
    if (now - Number(v.ts || 0) > ACTIVE_STREAM_TTL) continue;
    out.push(v);
  }
  out.sort((a, b) => Number(b.ts || 0) - Number(a.ts || 0));
  return out;
}

/** 最近一条进行中的流（兼容旧调用；多流场景用 getActiveStreams） */
export function getActiveStream() {
  return getActiveStreams()[0] || null;
}

/** 清除一条流的断点；不传 streamId 时清空全部 @param {string} [streamId] */
export function clearActiveStream(streamId) {
  try {
    if (streamId == null) { _lsDel(ACTIVE_STREAM_KEY); return; }
    const id = String(streamId || "");
    const map = _readActiveStreamMap();
    if (!(id in map)) return;
    delete map[id];
    _writeActiveStreamMap(map);
  } catch (e) { silentWarn(e, "api"); }
}

/**
 * @param {string} streamId
 * @param {number} seq
 */
function persistStreamSeq(streamId, seq) {
  try {
    const id = String(streamId || "");
    const map = _readActiveStreamMap();
    const d = map[id];
    if (!d) return;
    d.seq = seq;
    d.ts = Date.now();
    _writeActiveStreamMap(map);
  } catch (e) { silentWarn(e, "api"); }
}

/**
 * 统一的 SSE 事件派发（streamChat 与 replayStream 共用，回放不再丢事件类型）。
 * @param {StreamHandlers} handlers
 * @param {any} ev
 */
function dispatchSSE(handlers, ev) {
  if (!ev || !ev.type) return;
  if (ev.type === "reasoning") handlers.onReasoning?.(ev.text);
  else if (ev.type === "content") handlers.onContent?.(ev.text);
  else if (ev.type === "tool_start") handlers.onToolStart?.(ev);
  else if (ev.type === "tool") handlers.onTool?.(ev);
  else if (ev.type === "tool_duration") handlers.onToolDuration?.(ev);
  else if (ev.type === "usage") handlers.onUsage?.(ev);
  else if (ev.type === "metrics") handlers.onMetrics?.(ev);
  else if (ev.type === "compressed") handlers.onCompressed?.(ev);
  else if (ev.type === "notice") handlers.onNotice?.(ev);
  else if (ev.type === "retry") handlers.onRetry?.(ev);
  else if (ev.type === "stage") handlers.onStage?.(ev);
  else if (ev.type === "ask_request") handlers.onAskRequest?.(ev);
  else if (ev.type === "approval_request") handlers.onApprovalRequest?.(ev);
  else if (ev.type === "plan_request") handlers.onPlanRequest?.(ev);
  else if (ev.type === "task_plan") handlers.onTaskPlan?.(ev);
  else if (ev.type === "task_recall") handlers.onTaskRecall?.(ev);
  else if (ev.type === "needs_confirmation") handlers.onNeedsConfirmation?.(ev);
  else if (ev.type === "interrupted") handlers.onInterrupted?.(ev);
  else if (ev.type === "replay_end") handlers.onReplayEnd?.(ev);
  else if (ev.type === "session") handlers.onSession?.(ev);
  else if (ev.type === "done") handlers.onDone?.(ev);
  else if (ev.type === "error") handlers.onError?.(ev.message, ev);
}

/**
 * 构造带 seq 去重的行派发器。重连后服务端会按 cursor 续发，但边界帧可能重叠，
 * seq 去重保证已显示内容不重复拼接。
 * @param {StreamHandlers} handlers
 * @param {{lastSeq:number}} state
 * @param {string} [streamId] 传入时同步持久化进度
 */
function makeDispatcher(handlers, state, streamId) {
  return (/** @type {string} */ line) => {
    if (!line.startsWith("data: ")) return;
    /** @type {any} */
    let ev;
    try { ev = JSON.parse(line.slice(6)); } catch { return; }
    if (ev && ev.seq != null && Number.isFinite(Number(ev.seq))) {
      const n = Number(ev.seq);
      if (n <= state.lastSeq) return;
      state.lastSeq = n;
      if (streamId) persistStreamSeq(streamId, n);
    }
    // 正常收尾才清除该条断点；异常中断时保留，供刷新后接续（多流互不影响）
    if (streamId && (ev.type === "done" || ev.type === "replay_end")) clearActiveStream(streamId);
    dispatchSSE(handlers, ev);
  };
}

/**
 * 读取一段 SSE 流到结束；连接中途断开会抛错，由上层决定重连。
 * @param {any} reader
 * @param {(line:string)=>void} dispatch
 */
async function readSSE(reader, dispatch) {
  const decoder = new TextDecoder();
  let buf = "";
  const drain = () => {
    const re = /\r?\n\r?\n/;
    let m;
    while ((m = re.exec(buf)) !== null) {
      const frame = buf.slice(0, m.index);
      buf = buf.slice(m.index + m[0].length);
      for (const line of frame.split(/\r?\n/)) dispatch(line);
    }
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    drain();
  }
  buf += decoder.decode();
  drain();
  if (buf.trim()) for (const line of buf.split(/\r?\n/)) dispatch(line);
}

/**
 * 从断点重连到已有作业（绝不新建生成）。
 * @param {string} streamId
 * @param {number} cursor
 * @param {AbortSignal} [signal]
 */
async function replayFetch(streamId, cursor, signal) {
  const payload = JSON.stringify({ stream_id: String(streamId || ""), cursor: Number(cursor) || 0 });
  const attempt = (/** @type {string} */ token) => fetch(`${getBase()}/v1/chat/replay`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: payload,
    signal,
  });
  let r = await attempt(getToken());
  if (r.status === 401) {
    try { _lsDel(TOKEN_KEY); } catch (e) { silentWarn(e, "api"); }
    const token = await _selfFetchToken();
    if (token) r = await attempt(token);
  }
  return r;
}

/**
 * 断线后带指数退避的自动重连循环。
 * @param {any} initialReader
 * @param {(line:string)=>void} dispatch
 * @param {{lastSeq:number}} state
 * @param {string} streamId
 * @param {AbortSignal} [signal]
 * @returns {Promise<boolean>}
 */
async function withReconnect(initialReader, dispatch, state, streamId, signal) {
  let reader = initialReader;
  let tries = 0;
  for (;;) {
    try {
      await readSSE(reader, dispatch);
      return true;
    } catch (e) {
      if (signal && signal.aborted) throw e;
      if (tries >= 4) throw e;
      tries += 1;
      await new Promise((res) => setTimeout(res, Math.min(700 * (2 ** (tries - 1)), 5000)));
      const r = await replayFetch(streamId, state.lastSeq + 1, signal);
      if (r.status === 404) throw new Error("流式作业已过期，本轮内容已保留在会话中");
      if (!r.ok || !r.body) throw new Error(await _errMessage(r, `chat/replay → ${r.status}`));
      reader = r.body.getReader();
    }
  }
}

/**
 * 流式对话（POST /v1/chat/stream）。断线时在内部按 seq 自动重连，不重新进入调用方闭包。
 * @param {StreamChatParams} params 请求参数（字段与后端请求体一一对应，改动必须同步 typedef）
 * @param {StreamHandlers} handlers 事件回调
 * @param {AbortSignal} [signal] 停止生成信号（前端 AbortController）
 * @returns {Promise<void>} 流结束后 resolve；HTTP 错误时 throw
 */
export async function streamChat({ messages, model, thinking, toolsEnabled, mode, persona_id, web_search, quiet_mode, continue_prefix, session_id, stream_id, session_name, gw_session, cost_confirmed, maxToolRounds }, handlers, signal) {
  /** @type {any} */
  const body = { messages, model, thinking, tools_enabled: toolsEnabled, mode, persona_id, web_search, quiet_mode, continue_prefix, session_id, stream_id, session_name, gw_session, cost_confirmed };
  // 本轮预算：只有用户明确设了才带，未设时后端回退到全局配置（不塞 undefined 字段）
  if (maxToolRounds != null && Number(maxToolRounds) > 0) body.max_tool_rounds = Number(maxToolRounds);
  const payload = JSON.stringify(body);
  /** @param {string} token */
  const attempt = (token) => fetch(`${getBase()}/v1/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: payload,
    signal,
  });
  let r = await attempt(getToken());
  if (r.status === 401) {
    // 与 api() 一致：token 缺失/失效时自取后重试一次（不吞 AbortError）
    try {
      _lsDel(TOKEN_KEY);
    } catch (e) { silentWarn(e, "api"); }
    const token = await _selfFetchToken();
    if (token) r = await attempt(token);
  }
  if (!r.ok || !r.body) throw new Error(await _errMessage(r, `chat/stream → ${r.status}`));
  // R1：记住进行中的流；断线时 streamChat 内部自动按 seq 从断点重连，
  // 不重新进入 ChatPage 的生成闭包，因此 acc/patchLast 连续、已显示内容不重复。
  if (stream_id) setActiveStream(stream_id, session_id);
  const state = { lastSeq: -1 };
  const dispatch = makeDispatcher(handlers, state, String(stream_id || ""));
  await withReconnect(r.body.getReader(), dispatch, state, String(stream_id || ""), signal);
}

/**
 * 只回放已有作业事件（刷新后同步长任务进度），绝不新建生成。
 * @param {string} streamId
 * @param {StreamHandlers} handlers
 * @param {AbortSignal} [signal]
 * @param {number} [cursor] 从该 seq 之后开始回放（刷新后从断点接续）
 */
export async function replayStream(streamId, handlers, signal, cursor = 0) {
  const r = await replayFetch(streamId, cursor, signal);
  if (r.status === 404) throw new Error("流式作业已过期，本轮内容已保留在会话中");
  if (!r.ok || !r.body) throw new Error(await _errMessage(r, `chat/replay → ${r.status}`));
  const state = { lastSeq: Number(cursor || 0) - 1 };
  // R1：回放与实时流共用完整派发器，不再丢 reasoning/usage/审批/成本确认等事件
  const dispatch = makeDispatcher(handlers, state, String(streamId || ""));
  await withReconnect(r.body.getReader(), dispatch, state, String(streamId || ""), signal);
}

// ── 会话 ─────────────────────────────────────────────

/**
 * 会话列表（分页）。
 * @param {{offset?:number, limit?:number}} [opts]
 * @returns {Promise<{sessions:SessionMeta[], total:number, offset:number, limit:number, hasMore:boolean}>}
 */
export async function listSessions({ offset = 0, limit = 200 } = {}) {
  const qs = new URLSearchParams({ offset: String(offset), limit: String(limit) });
  const d = await api(`/v1/sessions?${qs.toString()}`);
  return {
    sessions: d.sessions || [],
    total: Number(d.total) || 0,
    offset: Number(d.offset) || 0,
    limit: Number(d.limit) || limit,
    hasMore: !!d.has_more,
  };
}

/**
 * 保存/追加会话（带 session_id 的流式对话结束后后端也会自动落盘）。
 * `turn_id` 传本次生成的 stream_id：后端据此把生成期周期落盘的「在制回合」就地替换为
 * 最终回合，既防崩溃丢失、也不重复追加 user。
 * @param {{id?:string, name?:string, messages:ChatMessage[], model?:string, persona_id?:string, append?:boolean, turn_id?:string, stars?:number, pinned?:boolean, tags?:string[]}} p
 * @returns {Promise<string>} 会话 id
 */
export async function saveSession({ id, name, messages, model, persona_id, append, turn_id, stars, pinned, tags }) {
  const d = await api("/v1/sessions", {
    method: "POST",
    body: JSON.stringify({
      id,
      name,
      messages,
      model,
      persona_id,
      append,
      ...(turn_id !== undefined ? { turn_id } : {}),
      ...(stars !== undefined ? { stars } : {}),
      ...(pinned !== undefined ? { pinned } : {}),
      ...(tags !== undefined ? { tags } : {}),
    }),
  });
  return d.id;
}

/** @param {string} id @returns {Promise<any>} */
export async function deleteSession(id) {
  return api("/v1/sessions/delete", { method: "POST", body: JSON.stringify({ id }) });
}

/** @param {string[]} ids @returns {Promise<{ok:boolean, removed:number}>} */
export async function deleteSessionsBatch(ids) {
  return api("/v1/sessions/delete_batch", { method: "POST", body: JSON.stringify({ ids }) });
}

/** 从回收站恢复会话（撤销删除）。 @param {string[]} ids */
export async function restoreSessionsBatch(ids) {
  return api("/v1/sessions/restore_batch", { method: "POST", body: JSON.stringify({ ids }) });
}

/** 批量置顶/取消置顶。 @param {string[]} ids @param {boolean} pinned */
export async function pinSessionsBatch(ids, pinned) {
  return api("/v1/sessions/pin_batch", { method: "POST", body: JSON.stringify({ ids, pinned }) });
}

/** 批量打标签。 @param {string[]} ids @param {string[]} tags @param {"add"|"remove"|"set"} mode */
export async function tagSessionsBatch(ids, tags, mode = "add") {
  return api("/v1/sessions/tags_batch", { method: "POST", body: JSON.stringify({ ids, tags, mode }) });
}

/** @param {string} id @param {boolean} pinned @returns {Promise<any>} */
export async function pinSession(id, pinned) {
  return api("/v1/sessions/pin", { method: "POST", body: JSON.stringify({ id, pinned }) });
}

/** @param {string} id @param {string} name @returns {Promise<any>} */
export async function renameSession(id, name) {
  return api("/v1/sessions/rename", { method: "POST", body: JSON.stringify({ id, name }) });
}

/** @param {string} id @param {string[]} tags @returns {Promise<any>} */
export async function tagSession(id, tags) {
  return api("/v1/sessions/tags", { method: "POST", body: JSON.stringify({ id, tags }) });
}

/**
 * 读取会话完整消息。
 * @param {string} id
 * @returns {Promise<{id:string, name:string, messages:ChatMessage[], model:string}>}
 */
export async function getSession(id) {
  return api(`/v1/sessions/${encodeURIComponent(id)}/messages`);
}

/** @returns {Promise<{dir:string, workspace?:string, data?:string}>} 上下文信息 */
export async function getContext() {
  return api("/v1/context");
}

/** @returns {Promise<Object>} 配置全量 */
export async function getConfig() {
  return api("/v1/config");
}

/** @returns {Promise<{mode:string, version:string, model?:string}>} 运行状态 */
export async function getStatus() {
  return api("/v1/status");
}

/** @param {string} mode task | dialog @returns {Promise<any>} */
export async function setMode(mode) {
  return api("/v1/mode", { method: "POST", body: JSON.stringify({ mode }) });
}

/** @returns {Promise<Object>} 能力清单 */
export async function listAbilities() {
  return api("/v1/abilities");
}

/**
 * 回传审批/询问的答案（配合 SSE 的 ask/approval_request）。
 * @param {{id:string, kind?:string, answer?:any, action?:string, reason?:string}} payload
 * @returns {Promise<any>}
 */
export async function respond(payload) {
  return api("/v1/respond", { method: "POST", body: JSON.stringify(payload) });
}

/** 停止进行中的流式对话（服务端作业停止句柄随之置位，长工具调用/子进程能收敛）。
 * @param {{gwSession?:string, sessionId?:string, streamId?:string}} [opts]
 * @returns {Promise<{ok?:boolean, stopped?:number}>} */
export async function stopChat(opts = {}) {
  return api("/v1/chat/stop", {
    method: "POST",
    body: JSON.stringify({ gw_session: opts.gwSession, session_id: opts.sessionId, stream_id: opts.streamId }),
  });
}

// ── 指令库 ───────────────────────────────────────────

/** @returns {Promise<PromptEntry[]>} */
export async function getPrompts() {
  const d = await api("/v1/prompts");
  return d.prompts || [];
}

/** @param {PromptEntry} prompt @returns {Promise<any>} */
export async function savePrompt(prompt) {
  return api("/v1/prompts/save", { method: "POST", body: JSON.stringify({ prompt }) });
}

/** @param {string} id @returns {Promise<any>} */
export async function deletePrompt(id) {
  return api("/v1/prompts/delete", { method: "POST", body: JSON.stringify({ id }) });
}

/** @param {string[]} ids @returns {Promise<any>} */
export async function reorderPrompts(ids) {
  return api("/v1/prompts/reorder", { method: "POST", body: JSON.stringify({ ids }) });
}

/** @param {PromptEntry[]} prompts @param {"merge"|"replace"} [mode] @returns {Promise<any>} */
export async function importPrompts(prompts, mode = "merge") {
  return api("/v1/prompts/import", { method: "POST", body: JSON.stringify({ prompts, mode }) });
}

/** @returns {Promise<PromptEntry[]>} */
export async function exportPrompts() {
  const d = await api("/v1/prompts/export");
  return d.prompts || [];
}

/** @param {string} id @returns {Promise<any>} */
export async function usePrompt(id) {
  return api("/v1/prompts/use", { method: "POST", body: JSON.stringify({ id }) });
}

/** @returns {Promise<any>} 恢复内置指令模板 */
export async function restoreBuiltinPrompts() {
  return api("/v1/prompts/restore_builtin", { method: "POST", body: JSON.stringify({}) });
}

// ── 长任务计划中心 ─────────────────────────────
/**
 * 任务计划列表（任务中心）。
 * @param {{status?:string, session_id?:string, limit?:number}} [q]
 * @returns {Promise<{plans:TaskPlan[], count:number, active:number}>}
 */
export async function listTaskPlans(q = {}) {
  const p = new URLSearchParams();
  if (q.status) p.set("status", String(q.status));
  if (q.session_id) p.set("session_id", String(q.session_id));
  if (q.limit) p.set("limit", String(q.limit));
  const qs = p.toString();
  return api(`/v1/task_plans${qs ? `?${qs}` : ""}`);
}

/** @param {string} planId @returns {Promise<{plan:TaskPlan}>} */
export async function getTaskPlan(planId) {
  return api(`/v1/task_plans/${encodeURIComponent(planId)}`);
}

/**
 * 控制任务计划：pause / resume / cancel / retry / skip。
 * @param {string} planId
 * @param {"pause"|"resume"|"cancel"|"retry"|"skip"} action
 * @param {{step?:number, reason?:string}} [opts]
 * @returns {Promise<{ok:boolean, message:string, plan:TaskPlan}>}
 */
export async function controlTaskPlan(planId, action, opts = {}) {
  return api("/v1/task_plans/control", {
    method: "POST",
    body: JSON.stringify({
      plan_id: planId,
      action,
      step: opts.step,
      reason: opts.reason,
    }),
  });
}

/**
 * 回滚任务产物（dry_run=true 时只预览，不落盘）。
 * @param {string} planId
 * @param {{paths?:string[], dry_run?:boolean}} [opts]
 */
export async function rollbackTaskPlan(planId, opts = {}) {
  return api("/v1/task_plans/rollback", {
    method: "POST",
    body: JSON.stringify({
      plan_id: planId,
      paths: opts.paths || [],
      dry_run: !!opts.dry_run,
    }),
  });
}

/** 任务队列快照：并发上限、排队位置、运行中任务。 */
export async function getTaskQueue() {
  return api("/v1/task_queue");
}

// ── 任务 / 执行历史 ─────────────────────────────
/**
 * 执行历史列表。
 * @param {{limit?:number, status?:string, session_id?:string, view?:string, q?:string}} [q]
 *   view: all（默认，隐藏忽略/删除）| pinned | favorite | ignored | deleted
 */
export async function jobs(q = {}) {
  const p = new URLSearchParams();
  if (q.limit) p.set("limit", String(q.limit));
  if (q.status) p.set("status", String(q.status));
  if (q.session_id) p.set("session_id", String(q.session_id));
  if (q.view && q.view !== "all") p.set("view", String(q.view));
  if (q.q) p.set("q", String(q.q));
  const qs = p.toString();
  return api(`/v1/jobs${qs ? `?${qs}` : ""}`);
}

/**
 * 管理任务记录（收藏 / 置顶 / 忽略 / 删除，支持批量）。
 * @param {{id?:string, ids?:string[], action:"pin"|"unpin"|"favorite"|"unfavorite"|"ignore"|"unignore"|"delete"|"restore"}} body
 * @returns {Promise<{ok:boolean, updated:number, ids:string[], action:string}>}
 */
export async function manageJobs(body) {
  return api("/v1/jobs/manage", { method: "POST", body: JSON.stringify(body) });
}

/** 单条执行记录
 * @param {string} id
 */
export async function jobDetail(id) {
  return api(`/v1/jobs/${encodeURIComponent(String(id))}`);
}

/** 作业执行轨迹（阶段时间线 + 工具步骤 + 用量） @param {string} id */
export async function jobTrace(id) {
  return api(`/v1/jobs/${encodeURIComponent(String(id))}/trace`);
}

/** 当前仍在生成的后台聊天作业（不含正文/参数）
 * @returns {Promise<{jobs:Array<{id:string,session_id:string,seconds:number,last_tool:string,events:number}>}>} */
export async function runningJobs() {
  return api("/v1/jobs/running");
}

// ── 能力（运行时装载的工具）─────────────────────────────
/** @returns {Promise<{packages:Array<Object>, items:Array<Object>, health:Object}>} 能力包 / 清单 / 健康度 */
export async function capabilities() {
  return api("/v1/capabilities");
}

/** 装载 / 重载 / 卸载能力包。action: load|reload|unload
 * @param {{action:string, file?:string, pack_id?:string}} body */
export async function capabilityAction(body) {
  return api("/v1/capabilities", { method: "POST", body: JSON.stringify(body) });
}

// ── 插件（独立扩展：安装 / 分享 / 启停 / 调用 / 配置）──────────────
/** @returns {Promise<{ok:boolean, plugins:Array<Object>, count:number}>} 已安装插件 */
export async function getPlugins() {
  return api("/v1/plugins");
}

/** 安装/升级插件：package_base64 为 .wtp 分享包；path 为服务端本地路径
 * @param {{package_base64?:string, path?:string, overwrite?:boolean, enable?:boolean}} body */
export async function installPlugin(body) {
  return api("/v1/plugins/install", { method: "POST", body: JSON.stringify(body) });
}

/** 插件管理/调用统一动作：enable/disable/start/stop/reload/uninstall/config/invoke/info
 * 默认 60s；同步 invoke 可能跑长任务，调用方应按插件 runtime.timeout 传入 timeout（毫秒）。
 * @param {Object} body @param {{timeout?: number}} [opts] */
export async function pluginAction(body, opts = {}) {
  const ms = Number(opts.timeout) > 0 ? Number(opts.timeout) : 60000;
  return api("/v1/plugins/action", { method: "POST", body: JSON.stringify(body), timeout: ms });
}

/** 导出 .wtp 分享包（base64）
 * @param {string} pluginId @returns {Promise<{ok:boolean, filename?:string, package_base64?:string, sha256?:string}>} */
export async function exportPlugin(pluginId) {
  return api(`/v1/plugins/export?plugin_id=${encodeURIComponent(String(pluginId || ""))}`);
}

/** 拉取插件界面事件队列增量（host.ui.emit / host.event → whale.on）
 * since=-1 只返回当前游标不回放历史；后续用返回的 cursor 作为 since。
 * @param {string} pluginId @param {number} [since] @returns {Promise<{ok:boolean, events:Array<Object>, cursor:number}>} */
export async function pluginUiEvents(pluginId, since = 0) {
  const qs = new URLSearchParams({ plugin_id: String(pluginId || ""), since: String(Number(since) || 0) });
  return api(`/v1/plugins/ui-events?${qs.toString()}`);
}

/** 插件界面鲸语桥：调用鲸语对话（/v1/chat 非流式整段返回）
 * @param {Object} body @param {{timeout?: number}} [opts] @returns {Promise<{content?:string, error?:string, code?:string}>} */
export async function pluginChat(body, opts = {}) {
  const ms = Number(opts.timeout) > 0 ? Number(opts.timeout) : 180000;
  return api("/v1/chat", { method: "POST", body: JSON.stringify(body), timeout: ms });
}

/** 插件界面鲸语桥：纯模型补全（OpenAI 兼容端点）
 * @param {Object} body @param {{timeout?: number}} [opts] @returns {Promise<Object>} */
export async function pluginAiComplete(body, opts = {}) {
  const ms = Number(opts.timeout) > 0 ? Number(opts.timeout) : 180000;
  return api("/v1/chat/completions", { method: "POST", body: JSON.stringify(body), timeout: ms });
}

// ── 诊断包 ───────────────────────────────────────────

/** 诊断摘要（degrade 计数 / 工具与路由规模 / 错误日志行数），高频轮询用。
 * @returns {Promise<Object>} */
export async function getDiagnosticsSummary() {
  return api("/v1/diagnostics?summary=1");
}

/** 导出完整诊断包到 DATA_DIR/diagnostics/。
 * @returns {Promise<{ok:boolean, path?:string, bytes?:number, error?:string}>} */
export async function exportDiagnostics() {
  return api("/v1/diagnostics", { method: "POST", body: JSON.stringify({ action: "export" }) });
}

// ── 目录与文件 ───────────────────────────────────────

/** @returns {Promise<{path:string, entries?:Array<{name:string, type:string, size?:number}>}>} 当前工作目录 */
export async function getDirs() {
  return api("/v1/dir");
}

/** @param {string} path @returns {Promise<any>} 切换工作目录 */
export async function setDir(path) {
  return api("/v1/dir", { method: "POST", body: JSON.stringify({ path }) });
}

/** @param {string} imageB64 @param {string} name @returns {Promise<{path?:string}>} 上传图片 */
export async function uploadImage(imageB64, name) {
  return api("/v1/upload", { method: "POST", body: JSON.stringify({ image: imageB64, name }) });
}

/** 上传任意类型文件（拖拽/粘贴用）：原样落盘到 uploads/files，不做转换。
 * @param {string} fileB64 base64（可含 data: 前缀）
 * @param {string} name 原始文件名
 * @returns {Promise<{path?:string, name?:string, size?:number}>} */
export async function uploadFile(fileB64, name) {
  return api("/v1/files/upload", { method: "POST", body: JSON.stringify({ data: fileB64, name }) });
}

/** @param {string} path @returns {Promise<{content?:string, preview?:string, error?:string}>} 预览文件 */
export async function previewFile(path) {
  return api("/v1/files/preview", { method: "POST", body: JSON.stringify({ path }) });
}

/** @param {string} query @param {Object} [filters] @returns {Promise<Object>} 全局搜索会话/产物 */
export async function searchSessions(query, filters = {}) {
  return api("/v1/search", { method: "POST", body: JSON.stringify({ query, filters }) });
}

// ── 定时任务 ─────────────────────────────────────────

/** @returns {Promise<Object>} 定时任务列表 */
export async function getSchedules() {
  return api("/v1/schedules");
}

/** @param {Object} schedules @returns {Promise<any>} */
export async function saveSchedules(schedules) {
  return api("/v1/schedules", { method: "POST", body: JSON.stringify({ schedules }) });
}

/** 立即运行一条定时任务（后台执行，列表轮询 last_status）
 * @param {string} id */
export async function runSchedule(id) {
  return api("/v1/schedules", { method: "POST", body: JSON.stringify({ action: "run_now", id }) });
}

/**
 * FIM 补全（代码中间补全）。
 * @param {string} prompt @param {string} [suffix] @returns {Promise<{text?:string}>}
 */
export async function fimComplete(prompt, suffix = "") {
  return api("/v1/fim", { method: "POST", body: JSON.stringify({ prompt, suffix }) });
}

// ── 自主能力（进化/审批/行为/自我） ──────────────────

/** @returns {Promise<Object>} 进化提案列表（含已忽略归档 ignored） */
export async function getEvolutions() {
  return api("/v1/evolutions");
}

/**
 * 恢复被忽略（软删除）的提案。
 * @param {string} archived 归档目录名（来自 getEvolutions().ignored[].archived）
 * @returns {Promise<Object>} {ok, name}
 */
export async function restoreEvolution(archived) {
  return api("/v1/evolutions/restore", { method: "POST", body: JSON.stringify({ archived }) });
}
/** @param {string} name @returns {Promise<any>} */
export async function applyEvolution(name) {
  return api("/v1/evolutions/apply", { method: "POST", body: JSON.stringify({ name }) });
}
/** @param {string} name @returns {Promise<any>} */
export async function ignoreEvolution(name) {
  return api("/v1/evolutions/ignore", { method: "POST", body: JSON.stringify({ name }) });
}
/** @param {string} name @returns {Promise<Object>} 单个进化提案详情（差异预览） */
export async function getEvolutionDetail(name) {
  return api(`/v1/evolutions/${encodeURIComponent(name)}`);
}
/** @returns {Promise<Object>} 审批历史 */
export async function getApprovals() {
  return api("/v1/approvals");
}
/** @returns {Promise<Object>} 进化分支列表 */
export async function getEvolveBranches() {
  return api("/v1/evolve_branches");
}
/** @param {string} name @returns {Promise<{diff?:string, files?:string[]}>} 分支详情 */
export async function getEvolveBranchDetail(name) {
  return api("/v1/evolve_branches/detail", { method: "POST", body: JSON.stringify({ name }) });
}
/** @param {string} name @returns {Promise<any>} 合并进化分支（合入权在用户） */
export async function mergeEvolveBranch(name) {
  return api("/v1/evolve_branches/merge", { method: "POST", body: JSON.stringify({ name }) });
}
/** @param {string} name @returns {Promise<any>} 删除进化分支 */
export async function deleteEvolveBranch(name) {
  return api("/v1/evolve_branches/delete", { method: "POST", body: JSON.stringify({ name }) });
}
/**
 * 交付物清单（规范化去重 + 类型/大小/时间）。
 * @param {string} [sessionId] 传入时只列该会话产出，缺省为跨会话最近产出
 * @returns {Promise<{items:Array<{path:string,name:string,type:string,size_label?:string,mtime?:number,mtime_label?:string}>}>}
 */
export async function getDeliverables(sessionId) {
  if (sessionId != null) return api(`/v1/deliverables?session=${encodeURIComponent(sessionId)}`);
  return api("/v1/deliverables");
}
/** @returns {Promise<Object>} 审计日志 */
export async function getAudit() {
  return api("/v1/audit");
}
/**
 * 信任内核状态 + 故事线时间轴（账本 + 未声明事件合并，新→旧）。
 * @returns {Promise<Object>} {state, mode, protected, changed, ok, timeline:[{ts,label,...}]}
 */
export async function getTrustTimeline() {
  return api("/v1/trust?timeline=1");
}

// ── 权限 / 任务 / 态势 ───────────────────────────────

/** @returns {Promise<Object>} 权限与黑名单配置 */
export async function getPermissions() {
  return api("/v1/permissions");
}

/** @param {Object} patch 权限增量（blocked_dirs/shell_blocklist/network_blocklist/approval_actions/blocklist_enabled）
 * @returns {Promise<{ok?:boolean}>} */
export async function savePermissions(patch) {
  return api("/v1/permissions", { method: "POST", body: JSON.stringify(patch) });
}

/** @returns {Promise<{templates?:Array<Object>, playground?:Array<Object>}>} 任务模板与试玩 */
export async function getTasks() {
  return api("/v1/tasks");
}

/** @returns {Promise<Object>} 工作台态势（单一事实源：usage/system/recent/processes/health） */
export async function getSituation() {
  return api("/v1/situation");
}

/** @returns {Promise<Object>} 依赖安装状态（软核心静默安装进度） */
export async function getDeps() {
  return api("/v1/deps");
}

// ── 首次启动引导 ─────────────────────────────────────

/** @returns {Promise<{first_run?:boolean}>} 是否首次启动 */
export async function getFirstRun() {
  return api("/v1/first_run");
}

/** @returns {Promise<any>} 完成首次启动引导 */
export async function completeFirstRun() {
  return api("/v1/first_run/complete", { method: "POST", body: JSON.stringify({}) });
}

/**
 * 安装进度事件（NDJSON 每行一种）。
 * @typedef {{type:"batch_start", total:number} | {type:"item_start", index:number, label:string} | {type:"line", message:string} | {type:"item_done", ok:boolean, index:number, label:string} | {type:"batch_done", ok:boolean, failed:Array<string>} | {type:"error", message:string}} InstallEvent
 */

/**
 * 批量安装依赖（首次启动向导）：NDJSON 流式进度。
 * @typedef {Object} InstallHandlers
 * @property {(ev:{total:number})=>void} [onBatchStart]
 * @property {(ev:{index:number,label:string})=>void} [onItemStart]
 * @property {(message:string)=>void} [onLine]
 * @property {(ev:{ok:boolean,index:number,label:string})=>void} [onItemDone]
 * @property {(ev:{ok:boolean,failed:Array<string>})=>void} [onBatchDone]
 * @property {(message:string)=>void} [onError]
 * @param {string[]} keys
 * @param {InstallHandlers} handlers
 * @returns {Promise<void>}
 */
export async function installMany(keys, handlers) {
  const r = await fetch(`${getBase()}/v1/deps/install_many`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${getToken()}` },
    body: JSON.stringify({ keys }),
    signal: AbortSignal.timeout(7200000),
  });
  if (!r.ok || !r.body) throw new Error(`install_many → ${r.status}`);
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let nl;
    while ((nl = buf.indexOf("\n")) !== -1) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (!line) continue;
      /** @type {InstallEvent} */
      let ev;
      try {
        ev = JSON.parse(line);
      } catch {
        continue;
      }
      if (ev.type === "batch_start") handlers.onBatchStart?.(ev);
      else if (ev.type === "item_start") handlers.onItemStart?.(ev);
      else if (ev.type === "line") handlers.onLine?.(ev.message);
      else if (ev.type === "item_done") handlers.onItemDone?.(ev);
      else if (ev.type === "batch_done") handlers.onBatchDone?.(ev);
      else if (ev.type === "error") handlers.onError?.(ev.message);
    }
  }
}

// ── 文件系统（树/产物操作）────────────────────────────

/** @param {string} [dir] 指定目录时列子目录，缺省返回根/最近产物
 * @param {string} [sessionId] 缺省根视图时「最近产物」只列该会话产出
 * @returns {Promise<any>} 后端文件树原始结构 */
export async function listFiles(dir, sessionId) {
  if (dir) return api(`/v1/files?dir=${encodeURIComponent(dir)}`);
  if (sessionId != null) return api(`/v1/files?session=${encodeURIComponent(sessionId)}`);
  return api("/v1/files");
}

/** @param {string} path @returns {Promise<any>} 用系统程序打开 */
export async function openFile(path) {
  return api("/v1/files/open", { method: "POST", body: JSON.stringify({ path }) });
}

/** @param {string} path @returns {Promise<any>} 打开所在文件夹 */
export async function openDir(path) {
  return api("/v1/files/opendir", { method: "POST", body: JSON.stringify({ path }) });
}

/** @param {string} path @returns {Promise<{ok:boolean, faved:boolean}>} 收藏/取消收藏文件或目录 */
export async function favFile(path) {
  return api("/v1/files/fav", { method: "POST", body: JSON.stringify({ path }) });
}

/** @param {string} path @returns {Promise<{content?:string, truncated?:boolean, error?:string}>} 读文件正文 */
export async function readFile(path) {
  return api("/v1/files/read", { method: "POST", body: JSON.stringify({ path }) });
}

/** 按文件名递归检索（默认在 active_dir 下）。
 * @param {string} query @param {string} [dir] @param {number} [limit]
 * @returns {Promise<{path?:string, query?:string, entries?:any[], scanned?:number, truncated?:boolean, error?:string}>} */
export async function searchFiles(query, dir, limit) {
  const qs = new URLSearchParams({ q: String(query || "") });
  if (dir) qs.set("dir", dir);
  if (limit) qs.set("limit", String(limit));
  return api(`/v1/files/search?${qs.toString()}`);
}

/** 重命名文件/目录（同目录内）。
 * @param {string} path @param {string} newName @returns {Promise<{ok?:boolean, path?:string, error?:string}>} */
export async function renameFile(path, newName) {
  return api("/v1/files/rename", { method: "POST", body: JSON.stringify({ path, new_name: newName }) });
}

// ── 进程管理 ─────────────────────────────────────────

/** @returns {Promise<Array<any>>} 进程列表 */
export async function listProcesses() {
  return api("/v1/processes");
}

/** @param {string} command @param {{name?:string, cwd?:string}} [opts] @returns {Promise<any>} 启动进程 */
export async function startProcess(command, opts = {}) {
  const body = /** @type {any} */ ({ command });
  if (opts && opts.name) body.name = opts.name;
  if (opts && opts.cwd) body.cwd = opts.cwd;
  return api("/v1/processes/start", { method: "POST", body: JSON.stringify(body) });
}

/** @param {string} name @returns {Promise<any>} 停止进程 */
export async function stopProcess(name) {
  return api("/v1/processes/stop", { method: "POST", body: JSON.stringify({ name }) });
}

// ── 工具 schema / 调试调用 ───────────────────────────

/** @param {string} name @returns {Promise<any>} 工具 schema（含 parameters） */
export async function getToolSchema(name) {
  return api(`/v1/tools/${encodeURIComponent(name)}`);
}

/** @param {string} name @param {Object} [args] @returns {Promise<{result?:any, error?:string}>} 直接调用工具 */
export async function invokeTool(name, args = {}) {
  return api(`/v1/tools/${encodeURIComponent(name)}/invoke`, { method: "POST", body: JSON.stringify({ args }) });
}

/** @param {string} path 取本地文件原始字节（经 /v1/files/raw，带 Bearer）。
 * @returns {Promise<{ok:boolean, blob?:Blob, type?:string, error?:string}>} */
export async function fetchFileBlob(path) {
  const url = `${getBase()}/v1/files/raw?path=${encodeURIComponent(path)}`;
  try {
    const r = await fetch(url, { headers: { Authorization: `Bearer ${getToken()}` } });
    if (!r.ok) {
      let msg = `HTTP ${r.status}`;
      try { const j = await r.json(); if (j && j.error) msg = j.error; } catch (e) { /* 非 JSON */ }
      return { ok: false, error: msg };
    }
    const type = r.headers.get("Content-Type") || "";
    const blob = await r.blob();
    return { ok: true, blob, type };
  } catch (e) {
    return { ok: false, error: (e && e.message) || "读取失败" };
  }
}

// ── 配置 ─────────────────────────────────────────────

/** @param {Object} patch 配置增量（与 GET /v1/config 同字段集）
 * @returns {Promise<{ok:boolean, error?:string}>} */
export async function saveConfig(patch) {
  return api("/v1/config", { method: "POST", body: JSON.stringify(patch) });
}

/** @returns {Promise<any>} 恢复默认配置（带副作用，仅 POST） */
export async function resetConfig() {
  return api("/v1/config/reset", { method: "POST", body: JSON.stringify({}) });
}

/**
 * 保存并验证 API Key / 第三方网关（首次启动向导 / 设置用）：用候选或已保存的 Key 发一次最小真实请求。
 * 只有验证通过才会保存新配置；错误已归类为可操作文案（不返回 Key 原文）。
 * @param {string} [apiKey] 留空 = 测试当前已保存的 Key（本地 Ollama 可留空）
 * @param {{baseUrl?:string, model?:string}} [opts] 可选：第三方网关 / 本地 Ollama 的 base_url 与模型名
 * @returns {Promise<{ok:boolean, code?:string, error?:string, model?:string, latency_ms?:number, saved?:boolean}>}
 */
export async function testLlm(apiKey = "", opts = {}) {
  const body = {};
  if (apiKey) body.api_key = apiKey;
  if (opts && opts.baseUrl) body.base_url = String(opts.baseUrl).trim();
  if (opts && opts.model) body.model = String(opts.model).trim();
  // 后端最长等 20s 真实请求；这里给 30s，避免默认短超时先报「请求超时」掩盖真实原因
  return api("/v1/config/test_llm", {
    method: "POST",
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(30000),
  });
}

// ── 方案 / 角色 / 模型 ───────────────────────────────

/** @returns {Promise<Object>} 保存的方案列表 */
export async function getProfiles() {
  return api("/v1/profiles");
}

/** @param {string} action save | apply | delete @param {string} name @returns {Promise<any>} */
export async function profileAction(action, name) {
  return api("/v1/profiles", { method: "POST", body: JSON.stringify({ action, name }) });
}

/** @returns {Promise<Object>} 角色定义 */
export async function getRoles() {
  return api("/v1/roles");
}

/** @param {Object} roles @returns {Promise<any>} */
export async function saveRoles(roles) {
  return api("/v1/roles", { method: "POST", body: JSON.stringify({ roles }) });
}

/** @returns {Promise<{personas:PersonaCard[], count:number}>} 角色卡列表 */
export async function listPersonas() {
  return api("/v1/personas");
}

/** @param {Object} persona @returns {Promise<{ok:boolean, persona:PersonaCard, personas:PersonaCard[]}>} */
export async function savePersona(persona) {
  return api("/v1/personas", { method: "POST", body: JSON.stringify({ action: "save", persona }) });
}

/** @param {string} id @returns {Promise<{ok:boolean, personas:PersonaCard[]}>} */
export async function deletePersona(id) {
  return api("/v1/personas", { method: "POST", body: JSON.stringify({ action: "delete", id }) });
}

/** @param {string} id @returns {Promise<{ok:boolean, persona:PersonaCard, personas:PersonaCard[]}>} */
export async function duplicatePersona(id) {
  return api("/v1/personas", { method: "POST", body: JSON.stringify({ action: "duplicate", id }) });
}

/** @param {string} id @returns {Promise<{persona_id:string, count:number, facts:Object[]}>} */
export async function getPersonaMemory(id) {
  return api(`/v1/personas/memory?id=${encodeURIComponent(id)}`);
}

/** @param {string} id @returns {Promise<{ok:boolean, count:number}>} */
export async function clearPersonaMemory(id) {
  return api("/v1/personas/memory", { method: "POST", body: JSON.stringify({ action: "clear", id }) });
}

/** @param {string} id @param {string} factId @returns {Promise<{ok:boolean, count:number}>} */
export async function deletePersonaMemory(id, factId) {
  return api("/v1/personas/memory", { method: "POST", body: JSON.stringify({ action: "delete", id, fact_id: factId }) });
}

/** @returns {Promise<Object>} QQ OneBot 状态与配置（不含访问令牌） */
export async function getQqStatus() {
  return api("/v1/qq");
}

/** @param {Object} config @returns {Promise<Object>} */
export async function saveQqConfig(config) {
  return api("/v1/qq", { method: "POST", body: JSON.stringify({ action: "save", config }) });
}

/** @param {"start"|"stop"} action @returns {Promise<Object>} */
export async function setQqEnabled(action) {
  return api("/v1/qq", { method: "POST", body: JSON.stringify({ action }) });
}

/** @param {string} userId @param {string} text @returns {Promise<Object>} */
export async function testQq(userId, text) {
  return api("/v1/qq", { method: "POST", body: JSON.stringify({ action: "test", user_id: userId, text }) });
}

/** @returns {Promise<{ok:boolean, message:string, status:Object}>} */
export async function probeQq() {
  return api("/v1/qq", { method: "POST", body: JSON.stringify({ action: "probe" }) });
}

/** @returns {Promise<Object>} QQ 官方 Bot 状态与配置（不含 AppSecret） */
export async function getQqOfficialStatus() {
  return api("/v1/qq-official");
}

/** @param {Object} config @returns {Promise<Object>} */
export async function saveQqOfficialConfig(config) {
  return api("/v1/qq-official", { method: "POST", body: JSON.stringify({ action: "save", config }) });
}

/** @param {"start"|"stop"} action @returns {Promise<Object>} */
export async function setQqOfficialEnabled(action) {
  return api("/v1/qq-official", { method: "POST", body: JSON.stringify({ action }) });
}

/** @returns {Promise<{ok:boolean, message:string, status:Object}>} */
export async function probeQqOfficial() {
  return api("/v1/qq-official", { method: "POST", body: JSON.stringify({ action: "probe" }) });
}

/** @param {string} openid @param {string} text @returns {Promise<Object>} */
export async function testQqOfficial(openid, text) {
  return api("/v1/qq-official", { method: "POST", body: JSON.stringify({ action: "test", user_id: openid, text }) });
}

// ── 统一通道接口（新增平台自动可用，前端无需再加函数）────────────

/** @returns {Promise<{channels:Array<Object>, count:number}>} 全部通道能力与运行状态 */
export async function listChannels() {
  return api("/v1/channels");
}

/** @param {string} name 通道名（qq / qq_official / telegram / …）
 *  @returns {Promise<Object>} 该通道完整状态（含 contacts） */
export async function getChannelStatus(name) {
  return api(`/v1/channels/status?name=${encodeURIComponent(name)}`);
}

/** 统一通道操作：save / start / stop / probe / test
 *  @param {string} channel @param {Object} body @returns {Promise<Object>} */
export async function channelAction(channel, body) {
  return api("/v1/channels", {
    method: "POST",
    body: JSON.stringify({ channel, ...(body || {}) }),
  });
}

// ── 直播角色（虚拟角色求生玩法）────────────────────────────────

/** @returns {Promise<Object>} 当前生存状态快照（吃饱度/打赏/额度） */
export async function getLiveSnapshot() {
  return api("/v1/live/snapshot");
}

/** @returns {Promise<{events:Array<Object>}>} 最近打赏事件 */
export async function getLiveEvents() {
  return api("/v1/live/events");
}

/** 记录一次打赏（真实接入前可手动模拟）
 *  @param {{giver:string, doucoin:number, gift?:string, count?:number, say?:boolean}} body */
export async function sendLiveGift(body) {
  return api("/v1/live/gift", { method: "POST", body: JSON.stringify(body || {}) });
}

/** 记录一条弹幕并让角色回复
 *  @param {{user:string, text:string, say?:boolean}} body */
export async function sendLiveChat(body) {
  return api("/v1/live/chat", { method: "POST", body: JSON.stringify(body || {}) });
}

/** @returns {Promise<Object>} 最近一句台词（HUD 轮询用） */
export async function getLiveLine() {
  return api("/v1/live/line");
}

/** @returns {Promise<{config:Object}>} 数值参数 */
export async function getLiveSettings() {
  return api("/v1/live/settings");
}

/** @param {Object} config @returns {Promise<Object>} 更新数值参数 */
export async function saveLiveSettings(config) {
  return api("/v1/live/settings", {
    method: "POST",
    body: JSON.stringify({ config }),
  });
}

/** @returns {Promise<Array<string>>} 可用模型名 */
export async function getModels() {
  return api("/v1/models");
}

// ── TTS / 声音 ───────────────────────────────────────

/** @returns {Promise<Object>} 可用声音列表 */
export async function getTtsVoices() {
  return api("/v1/tts/voices");
}

/** @param {string} voice @returns {Promise<{ok?:boolean, message?:string}>} 下载 Piper 语音模型 */
export async function downloadPiperVoice(voice) {
  return api("/v1/tts/download_piper", { method: "POST", body: JSON.stringify({ voice }) });
}

// ── 外部服务 / 备份 / 清理 ───────────────────────────

/** @returns {Promise<Object>} 外部服务配置（敏感字段后端加密） */
export async function getServices() {
  return api("/v1/services");
}

/** @param {Object} svc webhooks/im/db/email/agent_mail/image/inbound/search 分组
 * @returns {Promise<{ok?:boolean}>} */
export async function saveServices(svc) {
  return api("/v1/services", { method: "POST", body: JSON.stringify(svc) });
}

/** @returns {Promise<{backups:Array<any>}>} 备份列表 */
export async function listBackups() {
  return api("/v1/backup");
}

/** @returns {Promise<{ok?:boolean}>} 立即备份 */
export async function createBackup() {
  return api("/v1/backup", { method: "POST", body: JSON.stringify({ action: "create" }) });
}

/** @param {string} name @returns {Promise<{ok?:boolean}>} 删除备份 */
export async function deleteBackup(name) {
  return api("/v1/backup", { method: "POST", body: JSON.stringify({ action: "delete", name }) });
}

/** 恢复备份。scope: data（数据与配置）| all（含程序源码，需重启）
 * @param {string} name @param {"data"|"all"} scope */
export async function restoreBackup(name, scope = "data") {
  return api("/v1/backup", { method: "POST", body: JSON.stringify({ action: "restore", name, scope }) });
}

/** @returns {Promise<{update?:boolean, latest?:string}>} 版本更新检查 */
export async function getUpdateCheck() {
  return api("/v1/update/check");
}

/** @returns {Promise<{state:string, stage:string, progress:{done:number,total:number}, error?:string, result?:Object}>} 自动更新任务状态 */
export async function getUpdateStatus() {
  return api("/v1/update/status");
}

/** 启动应用内自动更新（后台下载校验安装，需轮询 getUpdateStatus） @returns {Promise<{ok:boolean, started?:boolean, error?:string}>} */
export async function installUpdate() {
  return api("/v1/update/install", { method: "POST", body: JSON.stringify({}) });
}

/** @param {Array<string>} items @returns {Promise<{ok?:boolean, removed?:Array<string>}>} 清理数据 */
export async function cleanupItems(items) {
  return api("/v1/cleanup", { method: "POST", body: JSON.stringify({ items }) });
}

// ── 流程 / 检查点 / 知识 ─────────────────────────────

/** @returns {Promise<{workflows?:Object}>} 流程定义 */
export async function getWorkflows() {
  return api("/v1/workflows");
}

/** @param {Object} workflows @returns {Promise<{ok?:boolean}>} */
export async function saveWorkflows(workflows) {
  return api("/v1/workflows", { method: "POST", body: JSON.stringify({ workflows }) });
}

/** @returns {Promise<Object>} 检查点状态 */
export async function getCheckpoint() {
  return api("/v1/checkpoint");
}

/** @returns {Promise<{ok?:boolean}>} 保存检查点 */
export async function saveCheckpoint() {
  return api("/v1/checkpoint", { method: "POST", body: JSON.stringify({}) });
}

/** @returns {Promise<Object>} 知识库列表 */
export async function getKnowledge() {
  return api("/v1/knowledge");
}

/** @param {string} query @param {number} [top_k] @returns {Promise<{hits?:Array<any>}>} 知识库语义检索（带引用源） */
export async function searchKnowledge(query, top_k = 5) {
  return api("/v1/knowledge/search", { method: "POST", body: JSON.stringify({ query, top_k }) });
}

export { getToken, getBase, api };
