// P1-1c：从 ChatPage.jsx 抽出的数据钩子——真实后端流式对话（useBackendChat）与
// 会话/上下文数据源（useDataSources）以及后端会话映射；逻辑与原实现逐行一致。
import React from "react";
import { createPortal } from "react-dom";
import Message from "./Message.jsx";
import { capLiveWindow, findToolCard, makePatchLast, trimHistory } from "../msgUpdates.js";
import { useOverlayExclusive } from "../overlayBus.js";
import Composer from "./Composer.jsx";
import SessionList from "./SessionList.jsx";
import ContextPanel from "./ContextPanel.jsx";
import StatusBar from "./StatusBar.jsx";
import { Icon } from "./icons.jsx";
import ContextMenu, { useContextMenu } from "./ContextMenu.jsx";
import ConfirmGate from "./ConfirmGate.jsx";
import AuxPanel from "./AuxPanel.jsx";
import { BatchPanel, CmdPanel, TimelinePanel, FimPanel, VariantPanel, SearchPanel, StarPanel } from "./ChatPanels.jsx";
import TaskCenter from "./TaskCenter.jsx";
import { FlashContext, ToastContext } from "./FlashToast.jsx";
import { ModeContext, DisplayContext } from "../App.jsx";
import * as api from "../api.js";
import { unwrapLongText } from "../longTextUtil.js";
import { buildHistory, withAttachRefs, withSegmentBreak } from "../chatChain.js";
import { speakText, getVoiceConfig, onSpeechState, stopSpeak, resumeSpeak } from "../ttsUtil.js";
import { nowClock } from "../timeFmt.js";
import formatToolResult from "../formatToolResult.js";
import { safeSlice } from "../safeText.js";
import extractProducts from "../extractProducts.js";
import { intentToRequest, readIntent } from "../intent.js";

import { silentWarn } from "../quiet.js";
import { createChatStore, useChatBusy, useChatMsgs, useChatGenState, useChatGenTps } from "../chatStore.js";
import { confirmDialog } from "../dialog.js";
import { mq, PRODUCT_PATH_KEYS, toSavedStages, toSaveMessages, newGwSessionId, newStreamId, computeLiveActivity, computeLiveProducts, computeSessionStats } from "./chatPageHelpers.js";

// ── 真实后端流式对话 ────────────────────────────────
// P0-3：17 个位置参数改为 options 对象——调用点自描述、加参数不再数位；
// 内部闭包语义与重构前完全一致（effect 仍只依赖 [busy]，所有依赖经对象解构注入）。
export function useBackendChat({
  busy, setBusy, setMsgs, msgsRef,
  pendingRef, historyRef,
  chatMode, webSearch, quietMode, personaId,
  onFinished, stopSignalRef, onPrompt, setGenState,
  continueRef, sessionIdRef, gwSessionRef, streamIdRef, costConfirmedRef, onSession, setGenTps, toast,
  retryInfoRef, compactNextRef, autoAllowRef,
}) {

  const updateMsgs = (fn) => {
    setMsgs(fn);
  };
  const stopRef = React.useRef(false);
  // ── SSE 高频增量合并（P2）：reasoning/content 每帧可达几十次回调，
  // 每次都 setState 会触发整树重渲染；改为 rAF 帧批量 flush。
  const batchRef = React.useRef({ think: "", text: "", gen: "" });
  const rafRef = React.useRef(null);
  const flushTimerRef = React.useRef(null);

  React.useEffect(() => {
    if (!busy) return;
    let alive = true;
    stopRef.current = false;
    const userText = pendingRef.current.text;
    const images = pendingRef.current.images || [];
    const files = pendingRef.current.files || [];
    // 一次性消费续写意图：effect 启动即取走并清零，杜绝任何遗留标记泄漏到下一次发送。
    // 再对目标 idx 做有效性校验——标记与目标消息不匹配时一律按正常发送处理（宁可不续写，
    // 也绝不把用户的正常消息吞成续写：那会表现为「输入什么都不显示、AI 收不到」）。
    const _cont = (continueRef && continueRef.current) || { active: false, idx: -1 };
    continueRef.current = { active: false, idx: -1 };
    const _carr = msgsRef.current || [];
    const isContinue = !!(_cont.active && Number.isInteger(_cont.idx) && _cont.idx >= 0
      && _carr[_cont.idx] && _carr[_cont.idx].role === "assistant");
    const continueIdx = isContinue ? _cont.idx : -1;
    // 本轮生成的稳定标识（effect 重跑复用同一个，避免重复开新作业）
    if (!streamIdRef.current) streamIdRef.current = newStreamId();
    const streamId = streamIdRef.current;

    // 非续写分支统一走不可变更新（见 makePatchLast 的说明）
    const patchLast = makePatchLast(updateMsgs);

    // 取「当前流式消息」的最新快照。
    // 改用不可变更新后，闭包里的 msg 永远停在初始对象（内容为空），不能再拿它
    // 去落盘；而 updateMsgs 会同步更新 msgsRef 镜像，故从镜像取最后一条即为终态。
    const currentMsg = () => {
      const arr = msgsRef.current || [];
      return arr.length ? arr[arr.length - 1] : null;
    };

    if (isContinue) {
      updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, streaming: true, stage: null } : x)));
    } else {
      const t0 = nowClock();
      // 不再保留局部 msg 变量：后续一律经 patchLast 不可变更新，
      // 落盘用 currentMsg() 从实时镜像取终态（见上）。
      updateMsgs((m) => [...m,
        { role: "user", text: userText, time: t0, ...(images.length ? { images } : {}), ...(files.length ? { files } : {}) },
        { role: "assistant", think: "", tools: [], text: "", streaming: true, time: t0 }]);
    }
    // 立即进入可见的等待态：首字返回前状态栏就有反馈（含耗时计时），避免显得卡住
    setGenState({ on: true, text: "⏳ 已发送，等待模型响应…" });
    if (!stopSignalRef.current || stopSignalRef.current.signal.aborted) stopSignalRef.current = new AbortController();

    const targetIdx = () => (isContinue ? continueIdx : -1);

    // 批量 flush：一帧内累积的 thinking/content 增量合并为一次状态更新。
    // 不能只依赖 requestAnimationFrame——窗口被遮挡/最小化/后台标签时 rAF 会被暂停，
    // 事件全攒到结束才一次性出现（表现为「卡住，输出完才看到」）。用 rAF + 80ms
    // 定时器双保险：可见时逐帧刷新，不可见时也按定时器持续推进。
    const clearFlushTimers = () => {
      if (rafRef.current) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      if (flushTimerRef.current) {
        clearTimeout(flushTimerRef.current);
        flushTimerRef.current = null;
      }
    };
    const flushBatch = () => {
      clearFlushTimers();
      const b = batchRef.current;
      batchRef.current = { think: "", text: "", gen: "" };
      if (!b.think && !b.text && !b.gen) return;
      if (isContinue) {
        updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, think: (x.think || "") + b.think, text: (x.text || "") + b.text } : x)));
      } else {
        patchLast((x) => ({
          ...x,
          think: (x.think || "") + b.think,
          text: (x.text || "") + b.text,
        }));
      }
      if (b.gen) setGenState({ on: true, text: b.gen });
    };
    const scheduleBatch = (patch) => {
      batchRef.current.think += patch.think || "";
      batchRef.current.text += patch.text || "";
      if (patch.gen) batchRef.current.gen = patch.gen;
      if (!rafRef.current && !flushTimerRef.current) {
        rafRef.current = requestAnimationFrame(flushBatch);
        flushTimerRef.current = setTimeout(flushBatch, 80);
      }
    };
    const flushNow = () => {
      if (rafRef.current || flushTimerRef.current) flushBatch();
    };

    // ── 自动朗读（跟随设置 voice_config.auto_mode：off/on）──
    let voiceSettings = null;
    getVoiceConfig().then((v) => { voiceSettings = v; });
    let acc = "";              // 本轮流式全文累加
    // 段间分隔：一轮里 AI 会跨多个工具轮次输出多段文字（各自是一条 assistant 消息），
    // 前端合并进同一气泡时若不加分隔会粘成一整块。规则：某段之后发生过工具调用，
    // 则下一段文字开头补一个空行（Markdown 段落分隔）——观感分段，且随文本持久化。
    let needSegBreak = false;
    // 关键：自动朗读不在流式过程中逐句读（那会因流式重切分/缓冲累积导致同段被读多次）。
    // 统一改为「本条回复生成完成时，把最终稳定文本整段读一次」→ 每条消息恰好朗读一次，绝不重复。
    const feedAuto = () => { /* 流式过程不朗读：避免增量竞态导致重复 */ };
    const maybeAutoReadOnce = () => {
      if (!voiceSettings || voiceSettings.auto_mode === "off" || !acc.trim()) return;
      stopSpeak();
      speakText(acc, voiceSettings, {}).catch(() => {});
    };

    (async () => {
      let done = false;
      let needsConfirm = false;   // 后端费用确认闸拦截：不落盘、不提示完成，等待确认重发
      const finish = (ok) => {
        if (done || !alive) return;
        flushNow();  // 冲刷 rAF 残余增量（防末尾半截内容丢失）
        done = true;
        // 本轮结束即复位续写标记。否则一旦续写被「停止/报错/切会话」打断，
        // continueRef 会永久停留 active=true，导致之后每次正常发送都被当成续写
        // （不追加用户消息、请求沿用旧 continue 前缀）——表现为「输入什么都不显示、
        // AI 也收不到，只能点继续」。
        continueRef.current = { active: false, idx: -1 };
        // 费用确认：移除空的 assistant 占位、不保存、不弹「回复完成」；
        // 用户确认后由 resendLastUser 以 cost_confirmed 重发。
        if (needsConfirm) {
          if (costConfirmedRef) costConfirmedRef.current = false;
          if (!isContinue) updateMsgs((m) => (m.length && m[m.length - 1].role === "assistant" ? m.slice(0, -1) : m));
          updateMsgs((m) => m.map((x, i) => (i === (isContinue ? continueIdx : m.length - 1) ? { ...x, streaming: false, stage: null } : x)));
          setBusy(false);
          setGenState({ on: false, text: "" });
          setGenTps(0);
          return;
        }
        updateMsgs((m) => m.map((x, i) => (i === (isContinue ? continueIdx : m.length - 1) ? { ...x, streaming: false, stage: null } : x)));
        setBusy(false);
        setGenState({ on: false, text: "" });
        setGenTps(0);
        // 自动朗读收尾：本条回复完成后，整段恰好朗读一次（sentence/full 均整段读，杜绝重复）
        try {
          maybeAutoReadOnce();
        } catch (e) { silentWarn(e, "ChatPage"); }
        // msg 传实时镜像的最后一条（不可变更新后闭包 msg 已非终态）
        onFinished && onFinished({ userText, msg: currentMsg(), ok, isContinue, images, files });
      };
      try {
        // 续写：从原始消息（msgsRef 镜像）重建到 continueIdx 为止——historyRef 里可能
        // 是已构建的链，再 buildMessageChain 一次会把 assistant 变空、tool 消息丢光。
        // 截断统一走 trimHistory（按回合边界、保底保留最后一个回合）——旧的
        // `slice(-80)` 会把工具密集的一轮从中间腰斩，导致模型彻底失忆。
        const rawHistory = isContinue
          ? buildHistory((msgsRef.current || []).slice(0, continueIdx + 1), chatMode)
          : (historyRef.current || []);
        const history = trimHistory(rawHistory);
        // 纯图片（无文字）时给一句占位，避免部分网关拒绝空 content
        const userContent = withAttachRefs(userText, files) || (images.length ? "[图片]" : "");
        // 费用确认闸：本次请求是否已带用户确认；读取后立即复位（只作用于这一次发送）
        const costConfirmed = !!(costConfirmedRef && costConfirmedRef.current);
        if (costConfirmedRef) costConfirmedRef.current = false;
        // 压缩重试标记只作用于这一次请求（读取即复位）
        const compactReq = !!compactNextRef.current;
        compactNextRef.current = false;
        retryInfoRef.current = null;
        await api.streamChat(
          {
            messages: isContinue ? history : [...history, { role: "user", content: userContent, ...(images.length ? { images } : {}) }],
            // 不传 thinking：后端 _chat_kwargs 使用 config.json 的 thinking（控制台/设置选择的档位即时生效）
            mode: chatMode,
            // 角色卡：对话模式走角色扮演提示词；任务模式仅对开启「接管任务模式系统提示词」
            // 的角色卡生效（后端按 task_override 判定，未开启的卡在任务模式不注入）。
            persona_id: personaId || undefined,
            toolsEnabled: chatMode === "task",
            // 对话模式联网开关：仅对话模式生效（后端 pure_chat 分支注入 search_web）
            web_search: chatMode === "dialog" && webSearch,
            // 纯净对话总开关：开启后后端停止注入长期记忆/核心自我/大脑，也不自动回写记忆
            quiet_mode: quietMode,
            // 已有会话继续对话时带上会话 id：后端生成完成后自动落盘（前端卸载/断连不丢结果）
            session_id: (sessionIdRef && sessionIdRef.current) || undefined,
            // 本次生成的稳定标识：后端把生成交给独立作业（切页/关标签/多标签页都不打断），
            // 同 id 重复请求视为订阅同一作业，不会重复跑生成。
            stream_id: streamId,
            // 会话名（后端无人订阅时兜底落盘用）
            session_name: safeSlice((userText || "").replace(/\s+/g, " "), 0, 24) || undefined,
            // 网关会话 id（OpenCode Go/Zen 的 x-opencode-session）：每个会话稳定，
            // 供网关做路由/缓存亲和；与业务 session_id 解耦（后端不用于落盘）。
            gw_session: (gwSessionRef && gwSessionRef.current) || undefined,
            continue_prefix: isContinue,
            cost_confirmed: costConfirmed,
            // 本轮预算（意图面板设置，未设则不带 → 后端用全局配置）
            ...intentToRequest(readIntent()),
            // 「压缩上下文并重试」：只对本次请求强制触发上下文压缩（后端按配置保留轮数）
            compact_context: compactReq,
          },
          {
            onReasoning: (t) => {
              if (!alive || stopRef.current) return;
              if (retryInfoRef.current) {
                retryInfoRef.current = null;
                if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, retryInfo: null } : x)));
                else patchLast((x) => ({ ...x, retryInfo: null }));
              }
              scheduleBatch({ think: t, gen: "🤔 思考中…" });
            },
            onContent: (t) => {
              if (!alive || stopRef.current) return;
              if (retryInfoRef.current) {
                retryInfoRef.current = null;
                if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, retryInfo: null } : x)));
                else patchLast((x) => ({ ...x, retryInfo: null }));
              }
              // 新一段（前面已出过文字、且其间调用了工具）：补段间空行，避免多轮输出粘连。
              // 同时记录「分段锚点」{i: 段起点字符偏移, n: 该段之前的工具步数}——
              // 供渲染层在段间插入「↳ 基于第 N 步结果」，把输出与步骤的因果显式化。
              const wasBreak = needSegBreak;
              needSegBreak = false;
              const segIndex = acc.length;
              const chunk = withSegmentBreak(acc, t, wasBreak);
              if (wasBreak && !isContinue) {
                const _cur = currentMsg();
                const stepN = _cur && _cur.tools ? _cur.tools.length : 0;
                patchLast((x) => ({ ...x, segs: [...(x.segs || []), { i: segIndex, n: stepN }] }));
              }
              acc += chunk;
              feedAuto();
              scheduleBatch({ text: chunk, gen: "✍ 正在输出…" });
            },
            onToolStart: ({ name, args, id }) => {
              if (!alive || stopRef.current) return;
              // 工具调用发生 → 之后的文字属于新的一段（段间补空行）
              needSegBreak = true;
              let parsed = args;
              try {
                parsed = typeof args === "string" && args ? JSON.parse(args) : args;
              } catch (e) { silentWarn(e, "ChatPage"); }
              // 记录后端 tool_call_id：同轮并发调用同名工具时，结果/耗时按 id 精确回填
              const card = { tool: name, args: parsed, status: "running", ...(id ? { id } : {}) };
              if (isContinue) {
                updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, tools: [...(x.tools || []), card] } : x)));
              } else {
                patchLast((x) => ({ ...x, tools: [...(x.tools || []), card] }));
              }
              setGenState({ on: true, text: "⚙ 正在执行「" + name + "」…" });
            },
            onTool: ({ name, result, id }) => {
              if (!alive || stopRef.current) return;
              // 工具完成：按 tool_call_id 精确配对，退化到「最后一张同名 running 卡片」。
              // 注意必须替换对象而非改 card.status——card 是 state 内 tools 数组里
              // 的共享对象，原地改会污染旧快照（isContinue 分支此前即如此）。
              const finishTools = (tools) => {
                const out = [...(tools || [])];
                const res = safeSlice(formatToolResult(result), 0, 8000);
                const idx = findToolCard(out, { id, name, status: "running" });
                if (idx >= 0) out[idx] = { ...out[idx], status: "done", result: res };
                else out.push({ tool: name, result: res, status: "done", ...(id ? { id } : {}) });
                return out;
              };
              if (isContinue) {
                updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, tools: finishTools(x.tools) } : x)));
              } else {
                patchLast((x) => ({ ...x, tools: finishTools(x.tools) }));
              }
            },
            onToolDuration: ({ name, duration, id }) => {
              if (!alive || stopRef.current) return;
              // 补写耗时：同样替换对象，不原地改卡片（非续写分支此前甚至不触发更新，
              // 耗时只能等下一次重渲染才出现——现改为立即不可变落地）
              const withDuration = (tools) => {
                const out = [...(tools || [])];
                const idx = findToolCard(out, { id, name, status: "done" });
                if (idx >= 0) out[idx] = { ...out[idx], duration };
                return out;
              };
              if (isContinue) {
                updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, tools: withDuration(x.tools) } : x)));
              } else {
                patchLast((x) => ({ ...x, tools: withDuration(x.tools) }));
              }
            },
            onUsage: (u) => {
              if (alive) {
                if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, usage: u } : x)));
                else patchLast((x) => ({ ...x, usage: u }));
              }
            },
            onMetrics: (mt) => {
              if (!alive || stopRef.current) return;
              // 本轮累计（跨工具轮）的 TTFT/输出速率/输入输出：写到最后一条 assistant
              if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, metrics: mt } : x)));
              else patchLast((x) => ({ ...x, metrics: mt }));
              setGenTps(mt?.tps || 0);
            },
            onNotice: (ev) => {
              if (!alive || stopRef.current) return;
              const text = String((ev && ev.text) || "").trim();
              if (!text) return;
              // 生成提前结束/循环防护等真实原因：挂到当前助手消息的 notices，随消息可见
              if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, notices: [...(x.notices || []), text] } : x)));
              else patchLast((x) => ({ ...x, notices: [...(x.notices || []), text] }));
            },
            onRetry: (ev) => {
              // 网关 429/网络/5xx 自动重试进度：生成中显示「n 秒后自动重试（1/1）」
              if (!alive || stopRef.current) return;
              const info = ev || {};
              retryInfoRef.current = info;
              if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, retryInfo: info } : x)));
              else patchLast((x) => ({ ...x, retryInfo: info }));
            },
            onStage: (ev) => {
              // AI 当前工作阶段（连接/规划/思考/执行工具/输出/重试…）：
              // 展示过程动画，让长等待（尤其任务规划）可见、可感知
              if (!alive || stopRef.current) return;
              const phase = String((ev && ev.phase) || "").trim();
              if (!phase) return;
              const elapsedMs = Math.max(0, Number(ev && ev.elapsed_ms) || 0);
              const stage = {
                phase,
                text: String((ev && ev.text) || ""),
                detail: String((ev && ev.detail) || ""),
                elapsed_ms: elapsedMs,
                ...(ev && ev.chars ? { chars: Number(ev.chars) || 0 } : {}),
                ...(ev && ev.steps ? { steps: Number(ev.steps) || 0 } : {}),
                ...(ev && ev.tool ? { tool: String(ev.tool) } : {}),
              };
              // 阶段时间线：保留每个阶段的到达时刻（后端 elapsed_ms），供 TracePanel 画阶段瀑布
              const appendStage = (x) => {
                const log = Array.isArray(x.stageLog) ? x.stageLog.slice(-95) : [];
                log.push({ phase: stage.phase, elapsed_ms: elapsedMs, text: stage.text, detail: stage.detail });
                return { ...x, stage, stageLog: log };
              };
              if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? appendStage(x) : x)));
              else patchLast(appendStage);
              const label = stage.text || "";
              const extra = stage.detail ? (label ? ` · ${stage.detail}` : stage.detail) : "";
              setGenState({ on: true, text: `${label}${extra}`.trim() || "AI 正在工作…" });
            },
            onCompressed: (ev) => {
              if (!alive) return;
              if (!isContinue) {
                const n = ev.removed_msgs || 0;
                if (n > 0) {
                  let hist = historyRef.current || [];
                  let removed = 0;
                  while (removed < n && hist.length) {
                    if (hist[0].role !== "system") removed += 1;
                    hist = hist.slice(1);
                  }
                  historyRef.current = hist;
                }
              }
              toast("🧠 上下文压缩：" + (ev.mode === "summary" ? "已用 LLM 摘要替换" : "已硬裁剪") + "最早 " + ev.removed_turns + " 轮对话（" + ev.removed_msgs + " 条消息）" + (ev.archived_path ? "（已归档 " + ev.archived_path + "）" : ""));
            },
            onAskRequest: (ev) => {
              if (alive && !stopRef.current) onPrompt && onPrompt({ ...ev, type: "ask" });
            },
            onApprovalRequest: (ev) => {
              if (!(alive && !stopRef.current)) return;
              // 本会话已记住允许的工具：直接回传允许，不再弹审批卡（按会话生效，切换会话即清空）
              const nm = String((ev && ev.name) || "");
              if (nm && autoAllowRef && autoAllowRef.current && autoAllowRef.current.has(nm)) {
                api.respond({ id: ev.id, allow: true, reason: "本会话已记住允许该工具" }).catch(() => {});
                return;
              }
              onPrompt && onPrompt({ ...ev, type: "approval" });
            },
            onPlanRequest: (ev) => {
              if (alive && !stopRef.current) {
                // 待执行工具计划：落到当前助手消息（渲染为 checklist，状态由已执行工具推导）
                const steps = Array.isArray(ev && ev.steps)
                  ? ev.steps.map((s) => ({ name: String((s && s.name) || ""), args: s && s.args })).filter((s) => s.name)
                  : [];
                if (steps.length) {
                  if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, plan: steps } : x)));
                  else patchLast((x) => ({ ...x, plan: steps }));
                }
                onPrompt && onPrompt({ ...ev, type: "plan" });
              }
            },
            onTaskPlan: (ev) => {
              if (!alive || stopRef.current) return;
              // 长任务计划：实时更新步骤状态/验收证据，渲染为独立进度卡
              if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, taskPlan: ev } : x)));
              else patchLast((x) => ({ ...x, taskPlan: ev }));
            },
            onTaskRecall: (ev) => {
              // P6-2 产物直达：归档结果直接渲染成可打开产物的卡片（本轮零模型调用）
              if (!alive || stopRef.current) return;
              if (isContinue) updateMsgs((m) => m.map((x, i) => (i === continueIdx ? { ...x, taskRecall: ev } : x)));
              else patchLast((x) => ({ ...x, taskRecall: ev }));
            },
            onInterrupted: (ev) => {
              // R1/R3：生成中断不再伪装完成，保留半截内容并给出显式继续入口
              if (!alive || stopRef.current) return;
              const text = String((ev && ev.text) || "本轮生成中断，已保留已输出内容，可点「继续」接着生成。");
              patchLast((x) => ({ ...x, interrupted: true,
                notices: [...(x.notices || []), text] }));
              toast("⚠️ 本轮生成中断，已保留已输出内容");
            },
            onNeedsConfirmation: (ev) => {
              // 成本预检拦截：标记本次为「待确认」，由 finish() 移除空占位并等待用户决定。
              if (alive && !stopRef.current) {
                needsConfirm = true;
                onPrompt && onPrompt({ ...ev, type: "confirm" });
              }
            },
            onSession: (ev) => {
              // 后端分配的会话 id（新会话也能拿到）：采用它统一落盘 id，避免
              // 「前端另存一份」与「后端无人订阅时兜底落盘」各生成一个 id → 重复会话。
              if (alive && ev && ev.id) {
                try { onSession && onSession(ev.id); } catch (e) { silentWarn(e, "ChatPage"); }
              }
            },
            onDone: () => finish(true),
            onError: (e, meta) => {
              if (!alive) return;
              if (done) return;  // 已被 finish/其他错误终结，防重复处理
              done = true;       // 错误即终结：短路 streamChat resolve 后误走 finish(true)
              flushNow();
              silentWarn(e, "ChatPage.stream");
              // 展示后端返回的**真实**错误（此前固定成一句通用文案，真正原因被吞掉，无从排查）；
              // 无详情时才回退到通用提示。错误写入独立字段，不污染会话历史/导出。
              const _detail = (typeof e === "string" ? e : (e && e.message) || "").trim();
              const _errText = _detail
                ? `生成中断：${_detail}`
                : "生成中断：后端返回错误，请重试或检查「设置 → 网关 / API Key」。";
              // 结构化错误：code（决定「一键处置」动作）+ 已自动重试次数（后端 retry 事件累计）
              const _code = String((meta && meta.code) || "").trim();
              const _retried = Math.max(0, Number(meta && meta.retried) || 0);
              retryInfoRef.current = null;
              updateMsgs((m) => m.map((x, i) => (i === (isContinue ? continueIdx : m.length - 1)
                ? { ...x, error: _errText, errorCode: _code, errorRetried: _retried, retryInfo: null, streaming: false, stage: null }
                : x)));
              setBusy(false);
              setGenState({ on: false, text: "" });
              setGenTps(0);
              continueRef.current = { active: false, idx: -1 };
              try {
                onFinished?.({ userText, msg: currentMsg(), ok: false, isContinue, error: String(e), images, files });
              } catch (err2) { silentWarn(err2, "ChatPage"); }
            },
          },
          stopSignalRef.current ? stopSignalRef.current.signal : undefined
        );
        finish(true);
      } catch (err) {
        // 用户主动停止（AbortError）：不算失败，不弹错误 toast；streaming 状态由 onStop 统一清理
        if (err && (err.name === "AbortError" || err.code === 20)) {
          continueRef.current = { active: false, idx: -1 };
          return;
        }
        if (!alive) return;
        setBusy(false);
        setGenState({ on: false, text: "" });
        setGenTps(0);
        continueRef.current = { active: false, idx: -1 };
        try {
          onFinished?.({
            userText: pendingRef.current.text,
            msg: null,
            ok: false,
            isContinue: false,
            error: err.message || String(err),
            images: pendingRef.current.images || [],
            files: pendingRef.current.files || [],
          });
        } catch (e) { silentWarn(e, "ChatPage"); }
      }
    })();

    return () => {
      alive = false;
      stopRef.current = true;
      // 取消挂起的 rAF 批处理：防止停止/卸载后下一帧仍执行 updateMsgs（多冒半帧 / 卸载后 setState）
      clearFlushTimers();
      // 清空累积缓冲：停止/中断走 AbortError 分支直接 return 不 flushNow，
      // 残留的 think/text 会被下一轮 scheduleBatch 累加进新回复开头（串味）——必须复位。
      batchRef.current = { think: "", text: "", gen: "" };
      // 中止进行中的流式请求：组件卸载/切换页面时立即断开，避免后台空跑
      try {
        if (stopSignalRef.current) stopSignalRef.current.abort();
      } catch (e) { silentWarn(e, "ChatPage"); }
    };
  }, [busy]);
}

// 后端会话 → 左侧列表项（后端一旦可用就以真实数据为准，空列表也必须清干净）
export const toSessionItem = (s) => ({
  id: s.id,
  title: s.name,
  time: (s.saved_at || "").replace("T", " ").slice(5, 16),
  pinned: s.pinned,
  tag: s.scenario || "会话",
  model: s.model,
  brief: `${s.msg_count} 条消息`,
  tags: s.tags || [],
});

export const SESSIONS_PAGE_SIZE = 80;

export function useDataSources() {
  const [mode, setMode] = React.useState("auto");
  const [sessions, setSessions] = React.useState([]);
  const [hasMore, setHasMore] = React.useState(false);
  const [total, setTotal] = React.useState(0);
  const loadedRef = React.useRef(0);   // 已加载条数（刷新时保持同等深度）
  const [ctx, setCtx] = React.useState(null);
  const [history, setHistory] = React.useState({});
  const [loadErr, setLoadErr] = React.useState("");
  const [peakInfo, setPeakInfo] = React.useState({ on: false, warn: true });

  // 可重复调用：探测后端并加载会话/上下文/状态。返回是否在线。
  // 用 probeBackendHealth（不缓存）而非 checkBackend（缓存）——否则「加载时后端恰好没起来」
  // 会把 offline 永久钉死，之后即使服务恢复、所有发送仍被 dataMode 拦截（无任何反应）。
  const loadAll = React.useCallback(async () => {
    try {
      const ok = await api.probeBackendHealth();
      if (!ok) {
        setMode("offline");
        setLoadErr("后端服务未连接：请启动「鲸语 WhaleTalk」(web_app.py) 后刷新页面");
        return false;
      }
      setMode("backend");
      setLoadErr("");
      try {
        const d = await api.listSessions({ offset: 0, limit: SESSIONS_PAGE_SIZE });
        setSessions((d.sessions || []).map(toSessionItem));
        setHasMore(d.hasMore);
        setTotal(d.total);
        loadedRef.current = (d.sessions || []).length;
      } catch (e) {
        setLoadErr(`会话列表加载失败：${e.message || "网络异常"}`);
      }
      try {
        const c = await api.getContext();
        if (c) {
          setCtx({
            tools: (c.tools || []).slice(0, 12).map((name) => ({ name, desc: "", state: "on" })),
            memory: (c.memory?.facts || []).map((f, i) => ({ id: `MEM#${i}`, text: f, tag: "记忆" })),
            usage: c.usage,
            injection: c.last_injection || null,
          });
        }
      } catch (e) { silentWarn(e, "ChatPage"); }
      try {
        const st = await api.getStatus();
        if (st) setPeakInfo({ on: !!st.peak_hour, warn: st.peak_warning !== false });
      } catch (e) { silentWarn(e, "ChatPage"); }
      setLoadErr("");
      return true;
    } catch {
      setMode("offline");
      setLoadErr("后端服务未连接：请启动「鲸语 WhaleTalk」(web_app.py) 后刷新页面");
      return false;
    }
  }, []);

  React.useEffect(() => { loadAll(); }, [loadAll]);

  // 后端恢复即自动回到在线（无需刷新页面）：监听健康探测「断开→恢复」的翻转，重新加载。
  const onlineRef = React.useRef(null);
  React.useEffect(() => {
    const stop = api.watchBackend(5000, (ok) => {
      const was = onlineRef.current;
      onlineRef.current = ok;
      if (ok && was === false) loadAll();  // 仅从「已知离线」翻回时重载，避免与首轮重复
    });
    return () => { if (typeof stop === "function") stop(); };
  }, [loadAll]);

  const pickSession = React.useCallback(
    async (id) => {
      if (mode !== "backend") return null;
      try {
        const d = await api.getSession(id);
        if (d && d.messages) {
          // tool_call_id 只在单轮内唯一（call_0 起步会跨轮重复），按顺序指针向前消费，
          // 保证每轮 assistant 拿到的是自己那一轮的工具结果
          let searchFrom = 0;
          const usedToolIdx = new Set();
          const mapped = [];
          const asstByOrig = new Map();   // 原始下标 → 映射后的 assistant 对象（孤儿归属用）
          d.messages.forEach((m, origIdx) => {
            if (m.role === "tool" || m.role === "system") return;
            if (m.role === "user") {
              mapped.push({
                role: "user",
                text: m.content,
                ...(m.images && m.images.length ? { images: m.images } : {}),
                ...(m.files && m.files.length ? { files: m.files } : {}),
              });
              return;
            }
            const tools = (m.tool_calls || []).map((tc) => {
              let args = {};
              try {
                args = JSON.parse(tc.function?.arguments || "{}");
              } catch (e) { silentWarn(e, "ChatPage"); }
              let hit = -1;
              for (let i = searchFrom; i < d.messages.length; i++) {
                const mm = d.messages[i];
                if (mm.role === "tool" && mm.tool_call_id === tc.id) {
                  hit = i;
                  break;
                }
              }
              if (hit >= 0) {
                searchFrom = hit + 1;
                usedToolIdx.add(hit);
              }
              return {
                tool: tc.function?.name || "?",
                args,
                status: "done",
                result: hit >= 0 ? safeSlice(String(d.messages[hit].content || ""), 0, 500) : "",
                duration: "—",
                ...(tc.id ? { id: tc.id } : {}),
              };
            });
            const obj = {
              role: "assistant",
              think: m.reasoning_content || "",
              tools,
              text: m.content,
              streaming: false,
              // 多段输出的分段锚点（用于重载后还原「↳ 基于第 N 步」）
              ...(Array.isArray(m.segs) && m.segs.length ? { segs: m.segs } : {}),
              // 历史会话回显：单条用量/速率 + 阶段时间线（阶段瀑布回放）
              usage: m.usage,
              metrics: m.metrics,
              stageLog: Array.isArray(m.stages) ? m.stages : [],
            };
            asstByOrig.set(origIdx, obj);
            mapped.push(obj);
          });
          // 兜底：历史后端曾把 tool_calls 截断（截到 16 条），孤儿 tool 消息按
          // 「前面最近的一条 assistant」归属——绝不能挂到整个会话的最后一条 assistant，
          // 否则会把上一轮的工具结果错记到下一轮（跨任务串味）。
          let curAsst = null;
          d.messages.forEach((mm, i) => {
            if (mm.role === "assistant") {
              curAsst = asstByOrig.get(i) || curAsst;
              return;
            }
            if (mm.role === "tool" && !usedToolIdx.has(i) && curAsst) {
              curAsst.tools.push({
                tool: mm.name || mm.tool_call_id || "tool",
                args: {},
                status: "done",
                result: safeSlice(String(mm.content || ""), 0, 500),
                duration: "—",
              });
            }
          });
          return { messages: mapped, usage: d.usage_total, stars: d.stars, pinned: d.pinned, tags: d.tags, persona_id: d.persona_id || "" };
        }
      } catch (e) { silentWarn(e, "ChatPage"); }
      return null;
    },
    [mode]
  );

  const refreshSessions = React.useCallback(async () => {
    if (mode !== "backend") return;
    try {
      // 刷新保持已加载深度（避免「加载更多」后一刷新被打回第一页）
      const limit = Math.max(SESSIONS_PAGE_SIZE, loadedRef.current);
      const d = await api.listSessions({ offset: 0, limit });
      setSessions((d.sessions || []).map(toSessionItem));
      setHasMore(d.hasMore);
      setTotal(d.total);
      loadedRef.current = (d.sessions || []).length;
    } catch {
      setLoadErr("会话列表刷新失败：后端未响应");
      setTimeout(() => setLoadErr((e) => (e.startsWith("会话列表刷新失败") ? "" : e)), 3000);
    }
  }, [mode]);

  const loadMoreSessions = React.useCallback(async () => {
    if (mode !== "backend") return;
    const off = loadedRef.current;
    try {
      const d = await api.listSessions({ offset: off, limit: SESSIONS_PAGE_SIZE });
      const more = (d.sessions || []).map(toSessionItem);
      setSessions((prev) => [...prev, ...more]);
      loadedRef.current = off + more.length;
      setHasMore(d.hasMore);
      setTotal(d.total);
    } catch (e) { silentWarn(e, "ChatPage"); }
  }, [mode]);

  return { mode, sessions, hasMore, total, loadMoreSessions, ctx, history, pickSession, refreshSessions, reload: loadAll, setCtx, loadErr, peakInfo };
}
