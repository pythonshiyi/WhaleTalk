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
import extractProducts from "../extractProducts.js";
import { intentToRequest, readIntent } from "../intent.js";

import { silentWarn } from "../quiet.js";
import { createChatStore, useChatBusy, useChatMsgs, useChatGenState, useChatGenTps } from "../chatStore.js";
import { confirmDialog } from "../dialog.js";
import { findMessageMatches, messageSearchText, stepMatch } from "../chatSearch.js";
import { downloadText, messageToMarkdown, safeFileName, sessionToMarkdown } from "../chatExport.js";
import FilePreviewModal from "./FilePreviewModal.jsx";
import GettingStarted from "./GettingStarted.jsx";
import {
  mq, PRODUCT_PATH_KEYS, toSavedStages, toSaveMessages, newGwSessionId, newStreamId,
  computeLiveActivity, computeLiveProducts, computeSessionStats,
} from "./chatPageHelpers.js";
import { useBackendChat, useDataSources, toSessionItem, SESSIONS_PAGE_SIZE } from "./chatHooks.js";

// 响应式：窄屏下侧栏/面板以「浮层抽屉」呈现（见 app.css 的 @media 规则）。
// 初次挂载即按视口决定默认开合，避免窄屏一进来就被抽屉+蒙层盖住对话。
// SSR 安全：window 缺失时按宽屏处理。

// 后端断连横幅：心跳探测到服务不可用时置顶提示，恢复后自动消失；带手动重连入口
export function BackendBanner() {
  const [down, setDown] = React.useState(false);
  const [retrying, setRetrying] = React.useState(false);
  React.useEffect(() => {
    // 保存停止函数并在卸载时清理，避免 StrictMode/卸载后遗留 5s 心跳定时器
    const stop = api.watchBackend(5000, (ok) => setDown(!ok));
    return () => { if (typeof stop === "function") stop(); };
  }, []);
  const retry = () => {
    setRetrying(true);
    (async () => {
      try {
        const ok = await api.probeBackendHealth();
        setDown(!ok);
      } catch (e) { silentWarn(e, "ChatPage"); }
      setRetrying(false);
    })();
  };
  if (!down) return null;
  return (
    <div className="backend-banner">
      <span>⚠️ 后端服务未连接——请启动本机 WhaleTalk 服务，或点击右侧重试</span>
      <button onClick={retry} disabled={retrying}>
        {retrying ? "重连中…" : "立即重连"}
      </button>
    </div>
  );
}

// 全局朗读状态浮标：合成中/开口中/句间呼吸/环境暂停——均有可见反馈，点击可停/续
function SpeakingPill() {
  const [st, setSt] = React.useState({ speaking: false, loading: false, phase: "idle" });
  React.useEffect(() => onSpeechState(setSt), []);
  if (!st.speaking && !st.loading && st.phase !== "paused") return null;
  const paused = st.phase === "paused";
  const breathing = st.phase === "breath";
  const label = paused
    ? "⏸ 已暂停（环境声）· 点击继续"
    : breathing ? "🔊 朗读中…" : (st.speaking ? "🔊 正在朗读 · 点击停止" : "⏳ 正在合成语音…");
  return (
    <div
      className={`speak-pill ${paused ? "paused" : ""}`}
      onClick={() => (paused ? resumeSpeak() : stopSpeak())}
      title={paused ? "点击继续朗读" : "点击停止朗读"}
    >
      {label}
    </div>
  );
}

// ── 真实后端流式对话 ────────────────────────────────
// ══════════════════════════════════════════════════════════════════════════
// 流式会话：从 msgs 派生的数据与订阅组件（仅它们随流式增量重渲染）
// ══════════════════════════════════════════════════════════════════════════

function LiveStatusBar({ store, mode, onSwitchMode }) {
  const genState = useChatGenState(store);
  const genTps = useChatGenTps(store);
  return (
    <StatusBar mode={mode} onSwitchMode={onSwitchMode}
      generating={genState.on} generatingText={genState.text} tps={genTps} />
  );
}

function LiveContextPanel({ store, ctx, loadErr, onClose }) {
  const msgs = useChatMsgs(store);
  const sessionStats = React.useMemo(() => computeSessionStats(msgs), [msgs]);
  return (
    <ContextPanel data={{ ...(ctx || {}), session: sessionStats }} loading={!ctx && !loadErr}
      err={loadErr || ""} onClose={onClose} />
  );
}

function LiveAuxPanel({ store, ...props }) {
  const msgs = useChatMsgs(store);
  const liveActivity = React.useMemo(() => computeLiveActivity(msgs), [msgs]);
  const liveProducts = React.useMemo(() => computeLiveProducts(msgs), [msgs]);
  return <AuxPanel activity={liveActivity} products={liveProducts} {...props} />;
}

function LiveTimelinePanel({ store, ...props }) {
  const msgs = useChatMsgs(store);
  return <TimelinePanel msgs={msgs} {...props} />;
}

function LiveStarPanel({ store, ...props }) {
  const msgs = useChatMsgs(store);
  return <StarPanel msgs={msgs} {...props} />;
}

// 消息列表 + 滚动/虚拟化窗口：唯一订阅 msgs 的大区域；ChatPage 根组件不再随流式刷新重渲染。
// 会话内搜索条（Ctrl+F）：订阅 msgs 计算命中，上/下条循环跳转并高亮当前消息。
// 复用 ChatMessages 的虚拟窗口定位（跨窗口会自动展开窗口再滚动）。
function ChatSearchBar({ store, query, onQuery, activeIdx, onResult, onJump, onClose }) {
  const msgs = useChatMsgs(store);
  const matches = React.useMemo(() => findMessageMatches(msgs, query), [msgs, query]);
  const lastQ = React.useRef("");
  const inputRef = React.useRef(null);
  React.useEffect(() => {
    if (inputRef.current) inputRef.current.focus();
  }, []);
  React.useEffect(() => {
    if (lastQ.current === query) return;
    lastQ.current = query;
    if (!String(query || "").trim()) { onResult(-1, 0); return; }
    if (matches.length) {
      onResult(matches[0], matches.length);
      onJump(matches[0]);
    } else {
      onResult(-1, 0);
    }
  }, [query, matches, onResult, onJump]);
  const pos = matches.indexOf(activeIdx);
  const go = (dir) => {
    const next = stepMatch(matches, activeIdx, dir);
    if (next >= 0) { onResult(next, matches.length); onJump(next); }
  };
  return (
    <div className="chat-search-bar" role="search" aria-label="会话内搜索">
      <input
        ref={inputRef}
        className="csb-input"
        value={query}
        placeholder="在当前会话中搜索消息…（Enter 下一条 · Shift+Enter 上一条 · Esc 关闭）"
        aria-label="搜索当前会话"
        onChange={(e) => onQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") { e.preventDefault(); go(e.shiftKey ? -1 : 1); }
          else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onClose(); }
        }}
      />
      <span className="csb-count" role="status" aria-live="polite">
        {query.trim() ? (matches.length ? `${pos >= 0 ? pos + 1 : "–"}/${matches.length}` : "无匹配") : ""}
      </span>
      <button className="msg-op" title="上一条 (Shift+Enter)" aria-label="上一条匹配" disabled={!matches.length} onClick={() => go(-1)}>↑</button>
      <button className="msg-op" title="下一条 (Enter)" aria-label="下一条匹配" disabled={!matches.length} onClick={() => go(1)}>↓</button>
      <button className="msg-op" title="关闭搜索 (Esc)" aria-label="关闭搜索" onClick={onClose}>✕</button>
    </div>
  );
}

const ChatMessages = React.forwardRef(function ChatMessages({
  store, density, fontSize, isTask, activePersona, activeId, multiSel,
  toggleSelect, toggleMulti, multiDelete, multiExport, multiStar, openMsgMenu,
  onSend, onStarMsg, onPinMsg, onQuoteMsg, onForkMsg, onEditMsg, onRegenerate,
  onCompactRetry, onStartNewChat, onGoSettings, onGoCreate, onContinue, focusActivity,
  handlePlanControl, openTrace, composerH, searchQ = "", searchActiveIdx = -1,
  onExportMsg, onPreview,
}, ref) {
  const msgs = useChatMsgs(store);
  const VIRT_WINDOW = 60;       // 贴底时保留的尾部窗口
  const VIRT_LOAD = 40;         // 每次向上加载的条数
  const VIRT_MAX_RENDER = 100;  // DOM 中最多渲染的消息条数（有界滑动窗口）
  const VIRT_EST_H = 90;        // 未渲染条目的估算高度（上下 spacer）
  const [win, setWin] = React.useState({ start: 0, end: 0 });
  const winRef = React.useRef(win);
  winRef.current = win;
  const atBottomRef = React.useRef(true);
  const forceBottomRef = React.useRef(false);
  const anchorRef = React.useRef(null); // 加载更早消息时保持视口锚点 {top,height}
  const scrollRef = React.useRef(null);
  const topSentinelRef = React.useRef(null);
  const pendingScrollRef = React.useRef(null);
  const [showJump, setShowJump] = React.useState(false);

  const tailWindow = (len) => ({ start: Math.max(0, len - VIRT_WINDOW), end: len });
  const focusWindow = (idx, len) => {
    let start = Math.max(0, Math.min(idx, Math.max(0, len - 1)) - Math.floor(VIRT_WINDOW / 2));
    if (idx < start) start = Math.max(0, idx - 5);
    const end = Math.min(len, Math.max(idx + 1, start + VIRT_WINDOW));
    return { start, end };
  };
  const applyWindow = (next) => {
    winRef.current = next;
    setWin(next);
  };

  // 长会话滚动优化：原生 passive 监听 + rAF 合并；atBottomRef 立即更新（发送依赖），
  // setShowJump 仅跨阈值时更新一次；滚回真实底部时窗口复位到尾部（裁剪远端 DOM）。
  React.useEffect(() => {
    const el = scrollRef.current;
    if (!el) return undefined;
    let raf = 0;
    const onScroll = () => {
      const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 120;
      atBottomRef.current = atBottom;
      if (atBottom) {
        const len = store.getMsgs().length;
        if (winRef.current.end < len) {
          anchorRef.current = null;
          forceBottomRef.current = true;
          applyWindow(tailWindow(len));
          setShowJump(false);
          return;
        }
      }
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        if (!el.isConnected) return;
        const need = !atBottomRef.current && el.scrollHeight > el.clientHeight + 240;
        setShowJump((prev) => (prev === need ? prev : need));
      });
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      el.removeEventListener("scroll", onScroll);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [store]);

  // 会话切换：渲染窗口重置到末尾（有定位目标时不覆盖窗口）
  React.useEffect(() => {
    if (pendingScrollRef.current != null) return;
    const list = store.getMsgs();
    const w = tailWindow(list.length);
    applyWindow(w);
    atBottomRef.current = true;
    forceBottomRef.current = true;
  }, [activeId, store]);

  // 贴底 / 窗口维护用 layout effect：在浏览器绘制前完成滚动与锚点校正
  React.useLayoutEffect(() => {
    const len = msgs.length;
    const sc = scrollRef.current;
    if (len === 0) {
      if (win.start !== 0 || win.end !== 0) applyWindow({ start: 0, end: 0 });
      return;
    }
    // 1) 加载更早消息后恢复阅读位置：scrollTop 补偿新增内容高度
    if (anchorRef.current && sc) {
      const a = anchorRef.current;
      anchorRef.current = null;
      sc.scrollTop = a.top + (sc.scrollHeight - a.height);
    }
    let w = win;
    let changed = false;
    if (!(w.end > w.start) || w.start >= len || w.end > len) {
      // 初始窗口 / 会话删除后越界：覆盖末尾
      w = tailWindow(len);
      changed = true;
    } else if (atBottomRef.current || forceBottomRef.current) {
      // 贴底跟随：窗口锁定尾部（DOM 有界，旧消息交给顶部占位）
      const tw = tailWindow(len);
      if (w.start !== tw.start || w.end !== tw.end) { w = tw; changed = true; }
    }
    if (changed) applyWindow(w);
    if (sc && (atBottomRef.current || forceBottomRef.current)) {
      sc.scrollTop = sc.scrollHeight;
      forceBottomRef.current = false;
    } else if (len > w.end) {
      setShowJump((prev) => (prev ? prev : true));
    }
  }, [msgs, win]);

  // 顶部哨兵：滚动到窗口顶部时增量加载更早消息（保持 DOM 上界，裁剪远端）
  React.useEffect(() => {
    const sentinel = topSentinelRef.current;
    if (!sentinel || win.start === 0) return undefined;
    const obs = new IntersectionObserver(
      (entries) => {
        if (!(entries[0] && entries[0].isIntersecting)) return;
        const el = scrollRef.current;
        if (el) anchorRef.current = { top: el.scrollTop, height: el.scrollHeight };
        setWin((w) => {
          const newStart = Math.max(0, w.start - VIRT_LOAD);
          if (newStart === w.start) return w;
          const newEnd = Math.max(newStart, Math.min(w.end, newStart + VIRT_MAX_RENDER));
          const nw = { start: newStart, end: newEnd };
          winRef.current = nw;
          return nw;
        });
      },
      { root: scrollRef.current, rootMargin: "160px 0px" }
    );
    obs.observe(sentinel);
    return () => obs.disconnect();
  }, [win.start, win.end, msgs.length]);

  // 定位等待：窗口包含目标后把消息滚到视口中间
  React.useEffect(() => {
    if (pendingScrollRef.current == null) return undefined;
    const idx = pendingScrollRef.current;
    const t = setTimeout(() => {
      const el = document.querySelector(`[data-msg-idx="${idx}"]`);
      if (el) {
        pendingScrollRef.current = null;
        el.scrollIntoView({ behavior: mq("(prefers-reduced-motion: reduce)") ? "auto" : "smooth", block: "center" });
      }
    }, 60);
    return () => clearTimeout(t);
  }, [win.start, win.end, msgs]);

  React.useImperativeHandle(ref, () => ({
    gotoMessage(idx) {
      if (!scrollRef.current) return;
      const list = store.getMsgs();
      if (!(idx >= 0) || idx >= list.length) return;
      const w = winRef.current;
      if (idx < w.start || idx >= w.end) {
        pendingScrollRef.current = idx;
        atBottomRef.current = false;
        forceBottomRef.current = false;
        applyWindow(focusWindow(idx, list.length));
        return;
      }
      const el = document.querySelector(`[data-msg-idx="${idx}"]`);
      if (el) el.scrollIntoView({ behavior: mq("(prefers-reduced-motion: reduce)") ? "auto" : "smooth", block: "center" });
    },
    setPendingScroll(idx) {
      const list = store.getMsgs();
      if (!(idx >= 0) || idx >= list.length) return;
      pendingScrollRef.current = idx;
      atBottomRef.current = false;
      forceBottomRef.current = false;
      applyWindow(focusWindow(idx, list.length));
    },
    stickBottom() {
      atBottomRef.current = true;
      forceBottomRef.current = true;
      anchorRef.current = null;
      const list = store.getMsgs();
      applyWindow(tailWindow(list.length));
      setShowJump(false);
      const sc = scrollRef.current;
      if (sc) sc.scrollTop = sc.scrollHeight;
    },
  }), [store]);

  return (
    <>
      <div
        className="chat-scroll"
        ref={scrollRef}
        role="log"
        aria-live="polite"
        aria-relevant="additions text"
        data-density={density}
        style={{ fontSize: `${fontSize}px` }}
      >
        {multiSel && multiSel.size > 0 && (
          <div className="multi-bar">
            <span>已选 {multiSel.size} 条</span>
            <button className="msg-op" onClick={multiDelete}><Icon name="trash" size={13} /> 删除选中</button>
            <button className="msg-op" onClick={multiExport}><Icon name="download" size={13} /> 导出选中</button>
            <button className="msg-op" onClick={multiStar}><Icon name="star" size={13} /> 收藏选中</button>
            <button className="msg-op" onClick={toggleMulti}><Icon name="x" size={13} /> 退出多选</button>
          </div>
        )}
        <div className="chat-spacer" aria-hidden="true" />
        {msgs.length === 0 && (
          <div className="chat-empty">
            <div className="empty-whale" aria-hidden="true">
              <svg width="52" height="52" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <path d="M3 12c1.5-4 4-6 7-6 3.5 0 5.5 2 9 2 1.6 0 2.8-.6 4-1.5-1 3-3 4.5-5 4.8.6 1.4.9 2.9.9 4.5 0 .8-.1 1.6-.3 2.3-1-.4-1.8-1-2.2-1.8-.9 1-2.4 1.7-4.2 1.7s-3.3-.7-4.2-1.7c-.4.8-1.2 1.4-2.2 1.8A11 11 0 015 15c0-1.6.3-3.1.9-4.5C4.7 10.2 3.3 8.7 3 12z" />
              </svg>
            </div>
            <div className="empty-kicker">
              <span className="empty-kicker-dot" aria-hidden="true" />
              {isTask ? "WhaleTalk 工作台 · 本地 AI 智能体" : activePersona ? "角色对话 · 沉浸式陪伴" : "WhaleTalk · 轻量对话"}
            </div>
            <h1>{isTask ? "今天想做点什么？" : activePersona ? `和${activePersona.name}聊聊` : "随便聊聊"}</h1>
            <p>
              {isTask
                ? "看得见屏幕、听得见语音、动得了鼠标键盘与浏览器 · 全量能力随叫随到"
                : activePersona
                ? (activePersona.tagline || "角色对话 · 不调用工具 · 可随时在头部切换角色")
                : "纯问答 · 不调用工具 · 适合聊天、翻译、写作、答疑"}
            </p>
            {!isTask && activePersona?.greeting ? (
              <div className="persona-empty-greeting">“{activePersona.greeting}”</div>
            ) : null}
            <GettingStarted
              activePersona={activePersona}
              onGoSettings={onGoSettings}
              onGoCreate={onGoCreate}
            />
            <div className="empty-suggest">
              {(isTask
                ? ["帮我调研一个主题并输出报告", "把这个文件夹整理成Markdown索引", "分析这张图片的内容", "帮我定时巡检一个网站"]
                : activePersona
                ? ["介绍一下你自己", "今天有点累", "陪我聊会儿天", "你记得我什么？"]
                : ["用一句话介绍你自己", "翻译：Knowledge is power", "帮我写一首关于海的短诗", "帮我解释一个概念，比如 HTTP"]
              ).map((s, i) => {
                const icon = isTask
                  ? ["search", "folder", "image", "clock"][i]
                  : activePersona
                  ? ["user", "message", "book", "help"][i]
                  : ["sparkles", "book", "pencil", "help"][i];
                return (
                  <button key={s} className="suggest-chip" style={{ "--i": i }} onClick={() => onSend(s)}>
                    <span className="sc-icon" aria-hidden="true"><Icon name={icon || "sparkles"} size={13} /></span>
                    {s}
                  </button>
                );
              })}
            </div>
          </div>
        )}
        {win.start > 0 && (
          <>
            <div ref={topSentinelRef} style={{ height: 1 }} />
            <div className="vir-spacer" style={{ height: win.start * VIRT_EST_H }} />
          </>
        )}
        {msgs.slice(win.start, win.end).map((m, i) => {
          const gi = win.start + i;
          const sq = String(searchQ || "").trim().toLowerCase();
          const isHit = !!sq && messageSearchText(m).toLowerCase().includes(sq);
          const isActiveHit = isHit && gi === searchActiveIdx;
          return (
            <div
              key={gi}
              data-msg-idx={gi}
              className={`msg-wrap ${multiSel && multiSel.has(gi) ? "msg-wrap-selected" : ""}${isHit ? " msg-wrap-search" : ""}${isActiveHit ? " msg-wrap-search-active" : ""}`}
              role={multiSel ? "checkbox" : undefined}
              aria-checked={multiSel ? multiSel.has(gi) : undefined}
              tabIndex={multiSel ? 0 : undefined}
              onClick={multiSel ? (e) => {
                if (e.target && e.target.closest && e.target.closest("button, a, input, textarea, select, .msg-ops")) return;
                toggleSelect(gi);
              } : undefined}
              onContextMenu={multiSel ? undefined : (e) => {
                if (e.target && e.target.closest && e.target.closest("input, textarea, select, a, button")) return;
                openMsgMenu(e, gi);
              }}
              onKeyDown={multiSel ? (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggleSelect(gi); } } : undefined}
            >
              <Message
                msg={m}
                enter={gi >= msgs.length - 2}
                onOpenTrace={() => openTrace(gi)}
                onResend={onSend}
                onStar={() => onStarMsg(gi)}
                onPin={() => onPinMsg(gi)}
                onQuote={() => onQuoteMsg(gi)}
                onFork={() => onForkMsg(gi)}
                onEdit={() => onEditMsg(gi)}
                onRegenerate={m.role === "assistant" ? onRegenerate : undefined}
                onCompactRetry={onCompactRetry}
                onNewChat={onStartNewChat}
                onGoSettings={onGoSettings}
                onContinue={m.role === "assistant" && !m.streaming ? () => onContinue(gi) : undefined}
                onFocusActivity={focusActivity}
                onPlanControl={handlePlanControl}
                onExport={onExportMsg ? () => onExportMsg(gi) : undefined}
                onPreview={onPreview}
              />
            </div>
          );
        })}
        {win.end < msgs.length && (
          <div className="vir-spacer vir-spacer-bottom" aria-hidden="true"
            style={{ height: (msgs.length - win.end) * VIRT_EST_H }} />
        )}
      </div>

      {showJump && msgs.length > 0 && (
        <button
          className="jump-bottom"
          title="回到最新"
          style={composerH ? { bottom: composerH + 14 } : undefined}
          onClick={() => {
            const len = store.getMsgs().length;
            atBottomRef.current = true;
            forceBottomRef.current = true;
            anchorRef.current = null;
            applyWindow(tailWindow(len));
            setShowJump(false);
          }}
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M12 5v14M6 13l6 6 6-6" />
          </svg>
        </button>
      )}
    </>
  );
});

export default function ChatPage({ onGoWorkbench, onGoSettings, onGoCreate, applyPrompt, onApplyDone, openSessionId, onOpenSessionDone, openPersonaId, onOpenPersonaDone, quietMode, onToggleQuiet, active = true }) {
  const { mode, switchMode } = React.useContext(ModeContext);
  // 组件内统一用 chatMode 指代当前工作模式（"task" | "dialog"），与 useBackendChat
  // 的入参同名，避免组件层引用到一个不存在的变量（chatMode）而抛 ReferenceError。
  const chatMode = mode;
  const { density, fontSize } = React.useContext(DisplayContext);
  const { flash } = React.useContext(FlashContext);
  const { toast } = React.useContext(ToastContext);

  // 流式会话外部 store：msgs / busy / genState / genTps 高频状态不放在根组件，
  // 只有订阅它们的子树（ChatMessages / LiveStatusBar / LiveAuxPanel 等）重渲染。
  const chatStoreRef = React.useRef(null);
  if (chatStoreRef.current === null) chatStoreRef.current = createChatStore();
  const chatStore = chatStoreRef.current;
  const setGenState = chatStore.setGenState;
  const setGenTps = chatStore.setGenTps;
  const setMsgs = chatStore.setMsgs;
  const setBusy = chatStore.setBusy;
  const busy = useChatBusy(chatStore);
  const chatViewRef = React.useRef(null);
  const [activeId, setActiveId] = React.useState(null);
  // 会话内搜索（Ctrl+F）与产物内联预览状态
  const [searchOpen, setSearchOpen] = React.useState(false);
  const [searchQ, setSearchQ] = React.useState("");
  const [searchResult, setSearchResult] = React.useState({ idx: -1, count: 0 });
  const [previewPath, setPreviewPath] = React.useState(null);
  const jumpMsgRef = React.useRef(-1); // j/k 消息跳转游标
  const openPreview = React.useCallback((p) => setPreviewPath(String(p || "")), []);
  React.useEffect(() => { autoAllowRef.current.clear(); jumpMsgRef.current = -1; }, [activeId]);
  // 角色卡：清单用于头部选择器；personaId 为当前会话绑定（空 = 普通对话）。
  const [personas, setPersonas] = React.useState([]);
  const [personaId, setPersonaId] = React.useState(() => {
    try { return localStorage.getItem("whaletalk.persona") || ""; } catch { return ""; }
  });
  // 最新会话 id 转发给 useBackendChat（避免 effect 闭包过期）：已有会话生成完成后由后端自动落盘
  const activeIdRef = React.useRef(null);
  activeIdRef.current = activeId;
  // 本轮生成的稳定标识：后端用它把生成交给独立作业（切页/多标签页不打断）。
  // 每「轮」在 onSend/onContinue 时重新生成，同一轮内 effect 重跑复用同一个。
  const streamIdRef = React.useRef(null);
  // 费用确认闸：用户确认成本后置 true，仅作用于紧接着的那一次请求（发送后复位）。
  const costConfirmedRef = React.useRef(false);
  // 网关会话 id（OpenCode Go/Zen 的 x-opencode-session）：每次「新对话」重新生成，
  // 同一会话内跨轮稳定。与业务 session_id 解耦，后端只用于请求头，不用于落盘。
  const gwSessionRef = React.useRef(null);
  if (gwSessionRef.current == null) gwSessionRef.current = newGwSessionId();
  // 实时镜像 msgs 与外部 store 同源（getter 直接读最新快照，无需 effect 同步）
  const msgsRef = chatStore.msgsRef;
  const getMsgs = () => chatStore.getMsgs();
  // 每次回到会话页刷新角色清单（角色页新增/删除后立即可见）；持久化上次选择。
  React.useEffect(() => {
    if (!active) return undefined;
    let alive = true;
    api.listPersonas()
      .then((d) => {
        if (!alive) return;
        const list = Array.isArray(d?.personas) ? d.personas : [];
        setPersonas(list);
        setPersonaId((prev) => (prev && !list.some((p) => p.id === prev) ? "" : prev));
      })
      .catch((e) => silentWarn(e, "ChatPage"));
    return () => { alive = false; };
  }, [active]);
  React.useEffect(() => {
    try { localStorage.setItem("whaletalk.persona", personaId || ""); } catch (e) { silentWarn(e, "ChatPage"); }
  }, [personaId]);
  const [bgJob, setBgJob] = React.useState(null);
  // 时间预算提醒：到点只在界面上说一句，**不中断**执行。
  // 没有后端时钟就没有真正的中止能力——与其假装能拦，不如老实提醒。
  // 注意：必须放在 busy 声明**之后**——依赖数组在渲染期求值，提前引用会命中 TDZ
  // （v3.24.0 曾因此整页崩溃：Cannot access 'busy' before initialization）。
  React.useEffect(() => {
    if (!busy) return undefined;
    const min = readIntent().timeBudgetMin;
    if (!min) return undefined;
    const timer = setTimeout(() => {
      toast(`本次任务已运行 ${min} 分钟：可在右侧「过程」查看进度，或点停止按钮收手`, 6000);
    }, min * 60000);
    return () => clearTimeout(timer);
  }, [busy, toast]);  const [ctxOpen, setCtxOpen] = React.useState(false);
  const [listOpen, setListOpen] = React.useState(() => !mq("(max-width: 860px)"));
  // 体验：首屏默认收起右侧「过程/参数」面板，先让用户看到对话，而不是一堆配置。
  // 点右上角控制台、正文锚点或活动提醒仍会按需打开。
  const [auxOpen, setAuxOpen] = React.useState(false);
  // 记忆上次停留的控制台页签（程序化切到 activity 时不覆盖，仅用户点击时由 AuxPanel 写入）
  const [auxTab, setAuxTab] = React.useState(() => {
    try {
      const v = localStorage.getItem("wt_aux_tab");
      return ["activity", "params", "files", "procs"].includes(v) ? v : "params";
    } catch { return "params"; }
  });
  const focusActivity = React.useCallback(() => setAuxTab("activity"), []);
  // 控制台弹出为独立窗口（P2）
  const [auxPop, setAuxPop] = React.useState(false);
  // 「过程」时间轴：点击正文锚点时打开右栏并定位到该轮（-1 = 不定位）
  const [traceTurn, setTraceTurn] = React.useState(-1);
  const openTrace = React.useCallback((gi) => {
    setAuxOpen(true);
    setAuxTab("trace");
    // 用对象包装：同一轮反复点击也能再次触发滚动高亮（数字相同 React 会跳过）
    setTraceTurn({ turn: Number.isInteger(gi) ? gi : -1, at: Date.now() });
  }, []);
  const [popoutEl, setPopoutEl] = React.useState(null);
  const popWinRef = React.useRef(null);
  const [promptReq, setPromptReq] = React.useState(null);
  const [backendNote, setBackendNote] = React.useState("");
  const [multiSel, setMultiSel] = React.useState(null); // null=关闭, Set(index)
  const [starPanel, setStarPanel] = React.useState(false);
  const [searchPanel, setSearchPanel] = React.useState(false);
  const [searchQuery, setSearchQuery] = React.useState("");
  const [searchType, setSearchType] = React.useState("message");
  const [searchResults, setSearchResults] = React.useState([]);
  const [searchBusy, setSearchBusy] = React.useState(false);
  const [fimPanel, setFimPanel] = React.useState(false);
  const [fimPrompt, setFimPrompt] = React.useState("");
  const [fimSuffix, setFimSuffix] = React.useState("");
  const [fimResult, setFimResult] = React.useState("");
  const [fimBusy, setFimBusy] = React.useState(false);
  const [variants, setVariants] = React.useState([]);
  const [variantPanel, setVariantPanel] = React.useState(false);
  const [timelinePanel, setTimelinePanel] = React.useState(false);
  const [cmdPanel, setCmdPanel] = React.useState(false);
  const [taskCenterOpen, setTaskCenterOpen] = React.useState(false);
  const [taskPlans, setTaskPlans] = React.useState([]);
  const [taskQueue, setTaskQueue] = React.useState([]);
  const [taskRecoverable, setTaskRecoverable] = React.useState(0);
  const [taskCenterLoading, setTaskCenterLoading] = React.useState(false);
  const [moreOpen, setMoreOpen] = React.useState(false);
  const moreRef = React.useRef(null);
  const msgMenu = useContextMenu();   // 消息右键菜单
  const [cmdQuery, setCmdQuery] = React.useState("");
  const [batchPanel, setBatchPanel] = React.useState(false);
  const [batchFiles, setBatchFiles] = React.useState("");
  const [batchTpl, setBatchTpl] = React.useState("请处理以下文件：{file}");
  // 长会话「回到最新」浮钮：向上翻阅后出现，避免手动拖到底
  // 拖拽文件到对话区时的高亮遮罩状态（全局 dragenter/leave 计数维护）
  const [dropActive, setDropActive] = React.useState(false);
  // 体验：浮层互斥——任一模态打开时自动收起其他浮层，避免遮罩叠加导致点击无响应。
  useOverlayExclusive("task-center", taskCenterOpen, () => setTaskCenterOpen(false));
  useOverlayExclusive("cmd-panel", cmdPanel, () => setCmdPanel(false));
  useOverlayExclusive("batch", batchPanel, () => setBatchPanel(false));
  useOverlayExclusive("star", starPanel, () => setStarPanel(false));
  useOverlayExclusive("search", searchPanel, () => setSearchPanel(false));
  useOverlayExclusive("fim", fimPanel, () => setFimPanel(false));
  useOverlayExclusive("variant", variantPanel, () => setVariantPanel(false));
  useOverlayExclusive("timeline", timelinePanel, () => setTimelinePanel(false));
  useOverlayExclusive("ctx", ctxOpen, () => setCtxOpen(false));
  useOverlayExclusive("more", moreOpen, () => setMoreOpen(false));

  // 输入区实测高度：供「回到最新」浮钮定位（避免硬编码 bottom 遮挡多行输入/附件）
  const [composerH, setComposerH] = React.useState(0);
  const composerDockRef = React.useRef(null);
  React.useEffect(() => {
    const el = composerDockRef.current;
    if (!el || typeof ResizeObserver === "undefined") return undefined;
    const ro = new ResizeObserver(() => setComposerH(el.offsetHeight || 0));
    ro.observe(el);
    setComposerH(el.offsetHeight || 0);
    return () => ro.disconnect();
  }, []);

  // 视口由宽变窄时自动收起内联侧栏/面板（转为抽屉，避免遮挡对话）；
  // 仅在跨越断点那一刻收起，不干扰用户在窄屏下主动打开。
  React.useEffect(() => {
    let wasNarrowList = mq("(max-width: 860px)");
    let wasNarrowAux = mq("(max-width: 1000px)");
    const onResize = () => {
      const narrowList = mq("(max-width: 860px)");
      const narrowAux = mq("(max-width: 1000px)");
      if (narrowList && !wasNarrowList) setListOpen(false);
      if (narrowAux && !wasNarrowAux) setAuxOpen(false);
      wasNarrowList = narrowList;
      wasNarrowAux = narrowAux;
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  // Esc 一键收起所有浮层/抽屉（此前只关 3 个，命令面板/任务中心/各面板会残留遮罩）
  React.useEffect(() => {
    if (!active) return;  // 常驻挂载（切页只隐藏）时，隐藏页不响应全局快捷键
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      setTaskCenterOpen(false);
      setCmdPanel(false);
      setBatchPanel(false);
      setStarPanel(false);
      setSearchPanel(false);
      setFimPanel(false);
      setVariantPanel(false);
      setTimelinePanel(false);
      setCtxOpen(false);
      setMoreOpen(false);
      if (mq("(max-width: 860px)")) setListOpen(false);
      if (mq("(max-width: 1000px)")) setAuxOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active]);

  // ── 控制台弹出为独立窗口（P2）：把同一份 React 树 portal 到新窗口 ──
  // 复制主文档样式 + data-theme，主窗口不再内嵌渲染（面板“搬家”而非复制），
  // 因此活动/产物等实时状态无需跨窗口同步。
  React.useEffect(() => {
    if (!auxPop || !auxOpen) {
      if (popWinRef.current) {
        try { popWinRef.current.close(); } catch (e) { silentWarn(e, "ChatPage"); }
        popWinRef.current = null;
      }
      setPopoutEl(null);
      return undefined;
    }
    const win = window.open("", "wt-console", "width=580,height=940,menubar=no,toolbar=no,location=no,status=no");
    if (!win) { setAuxPop(false); return undefined; }  // 被拦截 → 回退内嵌
    popWinRef.current = win;
    try {
      win.document.title = "鲸语 · 控制台";
      document.querySelectorAll('link[rel="stylesheet"], style').forEach((node) => {
        win.document.head.appendChild(node.cloneNode(true));
      });
      win.document.documentElement.setAttribute("data-theme", document.documentElement.getAttribute("data-theme") || "");
      win.document.body.className = "wt-popout";
      const root = win.document.createElement("div");
      root.className = "aux-popout-root";
      win.document.body.appendChild(root);
      setPopoutEl(root);
    } catch (e) {
      silentWarn(e, "ChatPage");
      setAuxPop(false);
    }
    const iv = setInterval(() => {
      if (win.closed) {
        clearInterval(iv);
        popWinRef.current = null;
        setPopoutEl(null);
        setAuxPop(false);
      }
    }, 600);
    return () => {
      clearInterval(iv);
      // 依赖变化/卸载时关闭本 effect 打开的窗口（StrictMode 双调用下避免残留窗口）
      if (popWinRef.current === win) {
        try { win.close(); } catch (e) { silentWarn(e, "ChatPage"); }
        popWinRef.current = null;
      }
    };
  }, [auxPop, auxOpen]);

  const doBatch = () => {
    const files = batchFiles.split("\n").map((s) => s.trim()).filter(Boolean);
    if (!files.length) return;
    const tpl = batchTpl.includes("{file}") ? batchTpl : batchTpl + " {file}";
    const msg = `[批量任务] 请对以下 ${files.length} 个文件逐个执行同一指令：\n指令：${tpl}\n文件列表：\n${files.map((f) => `- ${f}`).join("\n")}`;
    setBatchPanel(false);
    setBatchFiles("");
    composerRef.current?.insertText(msg);
  };

  // Ctrl+K 统一由 App 层的全局命令面板处理（此前两处同时监听会各开一个面板，
  // 互斥生效后互相关闭 → 反而打不开）。快捷命令面板改从「更多工具」进入。
  // 顶栏「更多」菜单：点击外部 / Esc 关闭
  React.useEffect(() => {
    if (!moreOpen) return undefined;
    const onDoc = (e) => {
      if (moreRef.current && moreRef.current.contains(e.target)) return;
      setMoreOpen(false);
    };
    const onKey = (e) => { if (e.key === "Escape") setMoreOpen(false); };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [moreOpen]);

  const pendingRef = React.useRef({ text: "", images: [], files: [] });
  const historyRef = React.useRef([]);
  const stopSignalRef = React.useRef(null);
  // ── 对话模式联网搜索开关（localStorage 持久化）──
  const [webSearch, setWebSearch] = React.useState(() => {
    try { return localStorage.getItem("whaletalk.webSearch") === "1"; }
    catch { return false; }
  });
  const toggleWebSearch = React.useCallback(() => {
    setWebSearch((v) => {
      const nv = !v;
      try { localStorage.setItem("whaletalk.webSearch", nv ? "1" : ""); }
      catch { /* 存储不可用时仅本次会话生效 */ }
      return nv;
    });
  }, []);
  const MAX_LIVE_TURNS = 40;
  const composerRef = React.useRef(null);
  // 最近一次网关自动重试进度（retry 事件）与「压缩上下文并重试」标记
  const retryInfoRef = React.useRef(null);
  const compactNextRef = React.useRef(false);
  const autoAllowRef = React.useRef(new Set()); // 本会话内「记住允许」的工具名（切换会话清空）
  // 是否已配置 API Key：发送前据此引导（未配置时不再等后端返回错误）
  const [hasKey, setHasKey] = React.useState(null);
  React.useEffect(() => {
    if (!active) return undefined;
    let alive = true;
    (async () => {
      try {
        const c = await api.getConfig();
        if (alive && c && typeof c.has_key === "boolean") setHasKey(c.has_key);
      } catch (e) { silentWarn(e, "ChatPage"); }
    })();
    return () => { alive = false; };
  }, [active]);
  // 指令库「应用」带入的指令内容：填入输入框并聚焦，用户补充内容后发送
  React.useEffect(() => {
    if (!applyPrompt) return;
    composerRef.current?.insertText(applyPrompt);
    onApplyDone?.();
  }, [applyPrompt, onApplyDone]);
  const resendIdxRef = React.useRef(null);
  // 编辑重发时暂存被编辑消息的附件（编辑文字不应丢原图/原文件）
  const editAttRef = React.useRef(null);
  const starsRef = React.useRef(new Set());
  const pinsRef = React.useRef(new Set());
  const genStateRef = React.useRef({ on: false, text: "" });
  const continueRef = React.useRef({ active: false, idx: -1 });

  // ── 拖拽文件到应用任意位置 → 交给输入区上传（图片→视觉，其它→路径给 AI）──
  // 全局监听：阻止浏览器「打开文件」默认行为（否则拖歪一点就跳走），并用计数
  // 抵消 dragenter/dragleave 在子元素间来回触发的抖动。仅在确实携带文件时接管。
  const dragDepthRef = React.useRef(0);
  // 拖入「文件路径」时复用的注入函数（在下方定义；用 ref 避开 effect 首渲染闭包）
  const onInjectFileRef = React.useRef(null);
  React.useEffect(() => {
    // 拖拽载荷两类：真实文件（Files）+ 控制台文件行拖出的路径（自定义 MIME）
    const WT_PATH_MIME = "application/x-whaletalk-path";
    const hasFiles = (e) => {
      const dt = e && e.dataTransfer;
      if (!dt) return false;
      try {
        const types = Array.from(dt.types || []);
        return types.indexOf("Files") !== -1 || types.indexOf(WT_PATH_MIME) !== -1;
      } catch (err) { return false; }
    };
    // 仅接管落在对话区（.chat-main）内的拖拽：其它区域的 file input（如大脑导入）
    // 保持浏览器原生行为，不被全局 preventDefault 干扰。
    const inChat = (t) => !!(t && t.closest && t.closest(".chat-main"));
    const onEnter = (e) => { if (!hasFiles(e) || !inChat(e.target)) return; e.preventDefault(); dragDepthRef.current += 1; setDropActive(true); };
    const onOver = (e) => { if (!hasFiles(e) || !inChat(e.target)) return; e.preventDefault(); if (e.dataTransfer) e.dataTransfer.dropEffect = "copy"; setDropActive(true); };
    const onLeave = (e) => {
      if (!hasFiles(e)) return;
      dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
      if (dragDepthRef.current === 0) setDropActive(false);
    };
    const onDrop = (e) => {
      if (!hasFiles(e) || !inChat(e.target)) return;
      e.preventDefault();
      dragDepthRef.current = 0;
      setDropActive(false);
      const dt = e.dataTransfer;
      let path = "";
      try { path = (dt && dt.getData && dt.getData(WT_PATH_MIME)) || ""; } catch (err) { path = ""; }
      if (path) { onInjectFileRef.current?.(path); return; }
      const fs = dt && dt.files;
      if (fs && fs.length) composerRef.current?.addFiles(fs);
    };
    window.addEventListener("dragenter", onEnter);
    window.addEventListener("dragover", onOver);
    window.addEventListener("dragleave", onLeave);
    window.addEventListener("drop", onDrop);
    return () => {
      window.removeEventListener("dragenter", onEnter);
      window.removeEventListener("dragover", onOver);
      window.removeEventListener("dragleave", onLeave);
      window.removeEventListener("drop", onDrop);
    };
  }, []);

  // ── 粘贴图片/文件到对话区 → 输入区上传（普通文本粘贴不拦截，仍进输入框）──
  const onPasteFiles = (e) => {
    const dt = e.clipboardData;
    if (!dt) return;
    let files = [];
    if (dt.files && dt.files.length) files = Array.from(dt.files);
    else if (dt.items) {
      for (const it of dt.items) {
        if (it.kind === "file") { const f = it.getAsFile(); if (f) files.push(f); }
      }
    }
    if (files.length) {
      e.preventDefault();
      composerRef.current?.addFiles(files);
    }
  };

  const setGenStateThrottled = React.useCallback((s) => {
    const prev = genStateRef.current;
    if (prev.on === s.on && prev.text === s.text) return;
    genStateRef.current = s;
    setGenState(s);
  }, []);

  const { mode: dataMode, sessions, hasMore: sessionsHasMore, total: sessionsTotal, loadMoreSessions, ctx, history, pickSession, refreshSessions, reload: reloadDataSources, setCtx, loadErr, peakInfo } = useDataSources();

  React.useEffect(() => {
    setBackendNote(
      dataMode === "offline"
        ? "后端未连接：请启动「鲸语 WhaleTalk」(web_app.py) 后刷新页面"
        : loadErr || ""
    );
  }, [dataMode, loadErr]);

  // 保存回调用 ref 转发最新版本：useBackendChat 的 effect 只依赖 [busy]，
  // 若直接传正文箭头函数，会捕获发送时刻的陈旧闭包（msgs/activeId/sessions 过期）。
  const onFinishedRef = React.useRef(null);
  const invokeFinished = React.useCallback(
    (payload) => onFinishedRef.current && onFinishedRef.current(payload),
    []
  );
  // 后端分配的会话 id 转发（新会话采用后端 id，落盘/停止与兜底落盘共用同一 id）
  const onSessionRef = React.useRef(null);
  onSessionRef.current = (sid) => {
    if (sid && !activeIdRef.current) setActiveId(sid);
  };

  useBackendChat({
    busy: dataMode === "backend" && busy,
    setBusy,
    setMsgs,
    msgsRef,
    pendingRef,
    historyRef,
    chatMode: mode,
    webSearch,
    quietMode,
    personaId,
    onFinished: invokeFinished,
    stopSignalRef,
    onPrompt: setPromptReq,
    setGenState: setGenStateThrottled,
    continueRef,
    sessionIdRef: activeIdRef,
    gwSessionRef,
    streamIdRef,
    costConfirmedRef,
    onSession: (sid) => onSessionRef.current && onSessionRef.current(sid),
    setGenTps,
    toast,
    retryInfoRef,
    compactNextRef,
    autoAllowRef,
  });

  // 会话保存：每次 render 同步到 ref，保证 useBackendChat 用的是最新闭包
  onFinishedRef.current = ({ userText, msg, ok, isContinue, error, images = [], files = [] }) => {
    const saveChatFinished = async () => {
      if (ok) {
        toast("✅ 回复完成");
      } else if (error) {
        toast(`⚠️ 发送失败：${error}`);
        const _err = String(error || "").trim();
        const _offline = /failed to fetch|networkerror|load failed|fetch failed|后端服务未连接|请求超时/i.test(_err);
        setBackendNote(_offline
          ? "⚠️ 发送失败：后端未响应，请确认「鲸语 WhaleTalk」服务在运行"
          : `⚠️ 发送失败：${_err}`);
        return;
      }
      if (!ok) return;
      if (dataMode !== "backend") return;
      if (isContinue) {
        // 续写：用 msgsRef 实时镜像（含续写流式内容）重建完整消息链保存；
        // 续写不产生新 user 消息、msg 为空，直接以镜像消息链为准
        try {
          const updated = toSaveMessages(
            msgsRef.current.length ? msgsRef.current : getMsgs()
          );
          await api.saveSession({
            id: activeId || undefined,
            name: activeSession?.title || userText.replace(/\s+/g, " ").slice(0, 24),
            messages: updated,
            persona_id: personaId || undefined,
          });
          refreshSessions();
        } catch (e) { silentWarn(e, "ChatPage"); }
        continueRef.current = { active: false, idx: -1 };
        return;
      }
      // 用实参 msg（由 currentMsg() 从实时镜像取的流式终态）而非闭包 msgs（陈旧/可能为空）保存会话
      if (!msg || msg.role !== "assistant" || !msg.text) return;
      try {
        const calls = msg.tools.map((t, i) => ({
          id: `call_${i}`,
          type: "function",
          function: { name: t.tool, arguments: JSON.stringify(t.args || {}) },
        }));
        const toolMsgs = msg.tools.map((t, i) => ({
          role: "tool",
          tool_call_id: `call_${i}`,
          name: t.tool,
          content: String(t.result || "").slice(0, 4000),
        }));
        // 连续对话：若已有 activeId（历史会话/当前会话），写回同一会话并 append（后端合并旧消息）；
        // 仅当无 activeId（新对话）时才新建，名称取首条用户消息。
        const isExisting = !!activeId;
        const sid = await api.saveSession({
          id: activeId || undefined,
          append: isExisting,
          // 本次生成的 stream_id：后端据此把生成期「在制回合」就地替换为最终回合
          turn_id: streamIdRef.current || undefined,
          persona_id: personaId || undefined,
          name: isExisting
            ? (activeSession?.title || userText.replace(/\s+/g, " ").slice(0, 24))
            : userText.replace(/\s+/g, " ").slice(0, 24),
          messages: [
            {
              role: "user",
              content: userText,
              ...(images.length ? { images } : {}),
              ...(files.length ? { files } : {}),
            },
            {
              role: "assistant",
              content: msg.text,
              reasoning_content: msg.think || "",
              ...(calls.length ? { tool_calls: calls } : {}),
              // 多段输出的分段锚点（段起点字符偏移 + 该段前工具步数）：重载后可还原因果标注
              ...(msg.segs && msg.segs.length ? { segs: msg.segs } : {}),
              // 用量/速率随消息落盘（历史会话回显；后端据此汇总会话级统计）
              ...(msg.usage ? { usage: msg.usage } : {}),
              ...(msg.metrics ? { metrics: msg.metrics } : {}),
              ...(toSavedStages(msg.stageLog) ? { stages: toSavedStages(msg.stageLog) } : {}),
            },
            ...toolMsgs,
          ],
          stars: [...starsRef.current].map((k) => {
            const [role, ...rest] = k.split("\u0000");
            return { role, content: rest.join("\u0000"), time: "" };
          }),
          pinned: [...pinsRef.current].map((k) => k.split("\u0000").slice(1).join("\u0000")),
        });
        if (sid) {
          setActiveId(sid);
          historyRef.current = trimHistory(buildHistory(
            msgsRef.current.length ? msgsRef.current : [userText, msg], chatMode
          ));
          refreshSessions();
        }
      } catch (e) { silentWarn(e, "ChatPage"); }
    };
    saveChatFinished();
    // 长会话内存上界（在**保存之后**执行，确保完整历史已落盘）：只保留最近
    // MAX_LIVE_TURNS 个回合的活动消息。窗口化渲染不回收消息对象，单轮长任务的
    // 上百条 tool 结果会一直驻留内存（实测某会话 820 条 / 1MB JSON）——这里做上界。
    // 只 slice 不改对象，保持 memo 引用语义；被裁掉的旧回合仍可重开会话查看。
    if (msgsRef.current && msgsRef.current.length) {
      const { msgs: capped, dropped } = capLiveWindow(msgsRef.current, { maxTurns: MAX_LIVE_TURNS });
      if (dropped > 0) setMsgs(capped);
    }
  };

  const onSend = async (text, attachments = []) => {
    // busy 一律拦截：busy 期间即使带 resendIdxRef 也会覆盖 pendingRef 且 effect 不重跑（新流不会启动），
    // 导致当前流结束后保存时 userText 错乱。编辑重发需等当前生成结束后再操作。
    if (busy) return;
    try { localStorage.setItem("whaletalk.firstMsgSent", "1"); } catch (e) { silentWarn(e, "ChatPage"); }
    // 正常发送绝不是续写：显式复位，杜绝残留的 continue 标记把本次当成续写。
    continueRef.current = { active: false, idx: -1 };
    // 新消息 → 永久停止正在进行的朗读/自动朗读（真人对话：我开口，AI 就不该继续念）
    stopSpeak();
    // 高峰提示（每天首次发送；受「高峰提醒」开关与后端实时峰值判定控制）
    try {
      const today = new Date().toISOString().slice(0, 10);
      const last = localStorage.getItem("whaletalk.peak.notified");
      if (last !== today && peakInfo.warn && peakInfo.on) {
        toast("⏰ 当前为 DeepSeek 高峰时段，按高峰价计费（空闲时段为一半）");
        localStorage.setItem("whaletalk.peak.notified", today);
      }
    } catch (e) { silentWarn(e, "ChatPage"); }
    let base = msgsRef.current || [];
    let editedAtt = null;
    if (resendIdxRef.current != null) {
      // 编辑重发：删除该消息及之后；保留原消息附件（编辑文字不该丢掉原图/原文件）
      editedAtt = editAttRef.current;
      base = msgsRef.current.slice(0, resendIdxRef.current);
      resendIdxRef.current = null;
      editAttRef.current = null;
    }
    starsRef.current = new Set();
    pinsRef.current = new Set();
    if (dataMode !== "backend") {
      // 加载时后端恰好没起来 → 发送即重连一次；成功就继续发送，不再要求用户刷新页面。
      // （此前 dataMode 一旦为 offline 就被永久钉死，导致「输入无任何反应、前后端都无请求」。）
      toast("🔄 正在重连后端…");
      const online = reloadDataSources ? await reloadDataSources() : false;
      if (!online) {
        toast("⚠️ 后端未连接：请启动「鲸语 WhaleTalk」后重试");
        setBackendNote("后端未连接：请启动「鲸语 WhaleTalk」(web_app.py)");
        return;
      }
    }
    // 未配置 API Key：发送前引导去设置（而不是等后端报错）；草稿与附件保持不动
    if (hasKey === false) {
      const go = await confirmDialog(
        "尚未配置 API Key，无法开始对话。现在去「设置 → 模型与网关」填写？",
        { okText: "去配置", cancelText: "稍后再说" }
      );
      if (go && onGoSettings) onGoSettings({ tab: "model", focusField: "api_key" });
      return;
    }
    // 附件分流：图片走视觉链路（images），其余文件以路径随消息交给 AI 工具层（files）
    let images = (attachments || [])
      .filter((a) => a && a.path && a.kind !== "file")
      .map((a) => a.path);
    let files = (attachments || [])
      .filter((a) => a && a.path && a.kind === "file")
      .map((a) => ({ path: a.path, name: a.name, size: a.size }));
    // 编辑重发且未新选附件时，沿用被编辑消息原有的附件
    if (editedAtt && images.length === 0 && files.length === 0) {
      images = editedAtt.images || [];
      files = editedAtt.files || [];
    }
    pendingRef.current = { text, images, files };
    historyRef.current = buildHistory(base.filter((m) => !m.streaming), chatMode);
    // 发送即回到底部跟随：即便此前翻看历史，也不应错过新回复的流式输出
    chatViewRef.current?.stickBottom?.();
    // 新一轮生成：分配新的 stream_id（后端据此新建独立作业）
    streamIdRef.current = newStreamId();
    // 连续对话：保留已有消息（useBackendChat 在 base 上追加本轮 user+assistant），
    // 实现常规聊天记录连续滚动；只有「新对话」(onPickSession(null)) 才清空。
    setMsgs(base);
    setBusy(true);
    setBackendNote("");
  };

  const nowTime = () => nowClock();

  const onInjectFile = async (path) => {
    try {
      const d = await api.readFile(path);
      if (d && d.content) {
        const note = d.truncated ? `\n[文件较大，已截断前 ${d.content.length} 字符]` : "";
        composerRef.current?.insertText(`[文件] ${String(path).split(/[\\/]/).pop()}:\n${d.content}${note}`);
      } else if (d && d.error) {
        composerRef.current?.insertText(d.error);
      }
    } catch (e) { silentWarn(e, "ChatPage"); }
  };
  onInjectFileRef.current = onInjectFile;

    const onContinue = (idx) => {
    const cur = getMsgs();
    if (busy || !cur[idx] || cur[idx].role !== "assistant") return;
    // 不再预构建历史：续写效果会从 msgsRef 原始消息重建到 idx（避免二次构建把内容清空）
    continueRef.current = { active: true, idx };
    streamIdRef.current = newStreamId();
    setBusy(true);
  };

  const onStop = () => {
    if (stopSignalRef.current) {
      try {
        stopSignalRef.current.abort();
      } catch (e) { silentWarn(e, "ChatPage"); }
    }
    // 同时通知服务端停止：生成在独立作业线程里跑，仅靠 abort 前端连接不会让
    // 服务端停——必须显式置位作业的停止句柄（长工具调用期间 SSE 无事件可写）。
    try {
      api.stopChat({
        gwSession: gwSessionRef.current,
        sessionId: activeIdRef.current,
        streamId: streamIdRef.current,
      }).catch(() => {});
    } catch (e) { silentWarn(e, "ChatPage"); }
    // 同步终结流式状态：把仍在 streaming 的 assistant 消息置为完成态，
    // 避免光标永久闪烁 / code-open 占位 / 操作条隐藏（停止不依赖 abort 竞态）。
    // updater 保持纯函数：msgsRef 由 useMsgs 同步 effect 统一维护。
    // 关键：同时复位续写标记——续写被「停止」打断时不会走到 finish()，否则标记会永久残留。
    continueRef.current = { active: false, idx: -1 };
    // R3：主动停止也标记中断，消息上会出现「继续」入口，而不是无声消失
    setMsgs((m) => m.map((x) => (x.streaming
      ? { ...x, streaming: false, interrupted: true, stage: null } : x)));
    setBusy(false);
    setGenStateThrottled({ on: false, text: "" });
    setGenTps(0);
    toast("⏹ 已停止生成");
  };

  const onPickSession = async (id) => {
    if (busy) return;
    // 切换/新建会话 → 更换网关会话 id（新对话上下文，路由亲和按会话走）
    // 同时复位续写标记：绝不把上一个会话残留的「续写中」带进新打开的会话。
    continueRef.current = { active: false, idx: -1 };
    gwSessionRef.current = newGwSessionId();
    setActiveId(id);
    setBackendNote("");
    if (dataMode !== "backend" || id == null) {
      setMsgs(id ? (history[id] || []).map((m) => ({ ...m, tools: [], streaming: false })) : []);
      return;
    }
    const got = await pickSession(id);
    if (got) {
      setPersonaId(got.persona_id || "");
      starsRef.current = new Set((got.stars || []).map((s) => `${s.role}\u0000${s.content}`));
      pinsRef.current = new Set((got.pinned || []).map((p) => `\u0000${p}`));
      setMsgs(got.messages.map((m) => {
        const key = `${m.role}\u0000${m.text || ""}`;
        return {
          ...m,
          starred: starsRef.current.has(key),
          pinned: pinsRef.current.has(key),
          time: m.time || "",
        };
      }));
      const u = got.usage || {};
      // 后端 usage_total 字段为 {prompt, completion, cache_hit, cache_miss}（非 OpenAI 的 *_tokens）
      if (u && (u.prompt || u.completion)) {
        setCtx((prev) => ({
          ...prev,
          usage: {
            prompt: u.prompt || 0,
            completion: u.completion || 0,
            cached: (u.prompt && u.cache_hit) ? `${((u.cache_hit / u.prompt) * 100).toFixed(1)}%` : "—",
            cost: "—",
          },
        }));
      }
    } else {
      setMsgs((history[id] || []).map((m) => ({ ...m, tools: [], streaming: false })));
    }
  };

  const refreshTaskPlans = React.useCallback(async () => {
    setTaskCenterLoading(true);
    try {
      const d = await api.listTaskPlans({ status: "all", limit: 100 });
      setTaskPlans(Array.isArray(d && d.plans) ? d.plans : []);
      setTaskQueue(Array.isArray(d && d.queue) ? d.queue : []);
      setTaskRecoverable(Number(d && d.recoverable) || 0);
    } catch (e) { silentWarn(e, "ChatPage.taskPlans"); }
    finally { setTaskCenterLoading(false); }
  }, []);

  const handlePlanControl = async (planId, action, step) => {
    try {
      const d = await api.controlTaskPlan(planId, action, step ? { step } : {});
      if (d && d.plan) {
        updateMsgs((list) => list.map((x) => (
          x && x.taskPlan && x.taskPlan.plan_id === planId ? { ...x, taskPlan: d.plan } : x
        )));
        setTaskPlans((list) => list.map((p) => (p.plan_id === planId ? d.plan : p)));
      }
      toast((d && d.message) || "任务计划已更新");
      if (taskCenterOpen) refreshTaskPlans();
    } catch (e) {
      silentWarn(e, "ChatPage.taskControl");
      toast("⚠️ 任务控制失败：" + ((e && e.message) || "后端未连接"));
    }
  };

  const resumeTaskPlan = async (plan) => {
    if (!plan || !plan.plan_id) return;
    try {
      const d = await api.controlTaskPlan(plan.plan_id, "resume");
      setTaskCenterOpen(false);
      if (plan.session_id && plan.session_id !== activeId && !busy) {
        await onPickSession(plan.session_id);
      }
      composerRef.current?.insertText(`继续任务计划 ${plan.plan_id}`, true);
      toast((d && d.message) || "计划已恢复，继续指令已填入输入框");
      refreshTaskPlans();
    } catch (e) {
      silentWarn(e, "ChatPage.taskResume");
      toast("⚠️ 恢复任务失败：" + ((e && e.message) || "后端未连接"));
    }
  };

  // 任务计划 → 执行轨迹：打开侧栏「轨迹」并定位到该计划所在轮次（历史阶段瀑布/工具瀑布）
  const openPlanTrace = async (plan) => {
    if (!plan) return;
    setTaskCenterOpen(false);
    setAuxOpen(true);
    setAuxTab("trace");
    if (plan.session_id && plan.session_id !== activeId && !busy) {
      await onPickSession(plan.session_id);
    }
    const list = getMsgs();
    let idx = -1;
    for (let i = list.length - 1; i >= 0; i--) {
      const tp = list[i] && list[i].taskPlan;
      if (tp && String(tp.plan_id || "") === String(plan.plan_id || "")) { idx = i; break; }
    }
    setTraceTurn({ turn: idx, at: Date.now() });
  };

  // R1：浏览器刷新 / 崩溃后自动从断点接回上一次流式作业。
  // 只回放已发生的事件（绝不新建生成），增量内容作为一条「恢复的内容」追加，
  // 不与会话里已落盘的消息重复拼接。
  React.useEffect(() => {
    const a = api.getActiveStream();
    if (!a || !a.stream_id || Date.now() - Number(a.ts || 0) > 15 * 60 * 1000) {
      api.clearActiveStream();
      return;
    }
    let alive = true;
    const cursor = Number(a.seq) >= 0 ? Number(a.seq) + 1 : 0;
    api.replayStream(a.stream_id, {
      onContent: (t) => {
        if (!alive) return;
        updateMsgs((m) => {
          const last = m[m.length - 1];
          if (last && last.role === "assistant" && last.recovered) {
            return [...m.slice(0, -1), { ...last, text: String(last.text || "") + t }];
          }
          return [...m, { role: "assistant", text: t, recovered: true, streaming: false, time: "" }];
        });
      },
      onTaskPlan: (ev) => setTaskPlans((list) => list.map(
        (x) => (x.plan_id === ev.plan_id ? { ...x, ...ev } : x))),
      onNotice: (ev) => { if (alive && ev && ev.text) toast(ev.text); },
      onInterrupted: () => { if (alive) toast("⚠️ 上次生成中断，已保留已输出内容，可点「继续」"); },
      onReplayEnd: () => { if (alive) toast("已同步上次生成的最新进度；本轮可能未完成，可点「继续」"); },
      onDone: () => api.clearActiveStream(),
      onError: () => api.clearActiveStream(),
    }, undefined, cursor).catch(() => api.clearActiveStream());
    return () => { alive = false; };
  }, []);

  const syncTaskPlan = async (plan) => {
    if (!plan || !plan.plan_id) return;
    try {
      const d = await api.getTaskPlan(plan.plan_id);
      const latest = d && d.plan;
      const streamId = latest && latest.runtime && latest.runtime.stream_id;
      if (!streamId) {
        toast("该任务没有可回放的进度，点「续跑」即可从断点继续");
        refreshTaskPlans();
        return;
      }
      if (latest.session_id && latest.session_id !== activeId && !busy) {
        await onPickSession(latest.session_id);
      }
      setTaskCenterOpen(false);
      toast("正在同步任务进度…");
      await api.replayStream(streamId, {
        onTaskPlan: (ev) => {
          setTaskPlans((list) => list.map((x) => (x.plan_id === ev.plan_id ? { ...x, ...ev } : x)));
          updateMsgs((list) => list.map((x) => (
            x && x.taskPlan && x.taskPlan.plan_id === ev.plan_id ? { ...x, taskPlan: ev } : x
          )));
        },
        onTaskRecall: (ev) => {
          updateMsgs((list) => {
            for (let i = list.length - 1; i >= 0; i--) {
              if (list[i] && list[i].role === "assistant") {
                return list.map((x, j) => (j === i ? { ...x, taskRecall: ev } : x));
              }
            }
            return list;
          });
        },
        onNotice: (ev) => { if (ev && ev.text) toast(ev.text); },
        onError: (msg) => toast("⚠️ 进度同步失败：" + (msg || "后端未连接")),
      });
      refreshTaskPlans();
    } catch (e) {
      silentWarn(e, "ChatPage.taskSync");
      toast("⚠️ 进度同步失败：" + ((e && e.message) || "后端未连接"));
    }
  };

  const handlePlanRollback = async (plan, art) => {
    if (!plan || !plan.plan_id || !art) return;
    try {
      const d = await api.rollbackTaskPlan(plan.plan_id, { paths: [art.path] });
      toast((d && d.message) || "产物已回滚");
      if (d && d.plan) {
        updateMsgs((list) => list.map((x) => (
          x && x.taskPlan && x.taskPlan.plan_id === plan.plan_id ? { ...x, taskPlan: d.plan } : x
        )));
        setTaskPlans((list) => list.map((p) => (p.plan_id === plan.plan_id ? d.plan : p)));
      }
      refreshTaskPlans();
    } catch (e) {
      silentWarn(e, "ChatPage.taskRollback");
      toast("⚠️ 回滚失败：" + ((e && e.message) || "后端未连接"));
    }
  };

  // 刷新/断线后：轮询后端仍在跑的作业。后端每 4s 把在制回合落盘，
  // 点「同步进度」即可重新拉取会话，看到当前已完成的部分。
  React.useEffect(() => {
    if (!activeId || busy) { setBgJob(null); return undefined; }
    let alive = true;
    const check = async () => {
      try {
        const d = await api.runningJobs();
        const job = (d?.jobs || []).find((j) => j.session_id === activeId) || null;
        if (alive) setBgJob(job);
      } catch { /* 后端暂时不可用：保持现状，不误报 */ }
    };
    check();
    const iv = setInterval(check, 5000);
    return () => { alive = false; clearInterval(iv); };
  }, [activeId, busy]);

  // 工作台「最近会话」直达：onPickSession 已定义，这里引用最新闭包
  React.useEffect(() => {
    if (!openSessionId) return;
    onPickSession(openSessionId === "__new__" ? null : openSessionId);
    onOpenSessionDone?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openSessionId, onOpenSessionDone]);

  // 角色页「开始对话」：切到该角色并新开一个空会话。
  React.useEffect(() => {
    if (!openPersonaId) return;
    setPersonaId(openPersonaId);
    onPickSession(null);
    onOpenPersonaDone?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openPersonaId, onOpenPersonaDone]);

  const undoDeleteSessions = (ids, n) => {
    toast(`已删除 ${n} 个会话`, 6000, {
      label: "撤销",
      onClick: async () => {
        try {
          await api.restoreSessionsBatch(ids);
          refreshSessions();
          toast("已恢复会话");
        } catch {
          toast("恢复失败：后端未响应");
        }
      },
    });
  };

  const onDeleteSession = async (id) => {
    try {
      await api.deleteSession(id);
      if (activeId === id) {
        setActiveId(null);
        setMsgs([]);
      }
      refreshSessions();
      undoDeleteSessions([id], 1);
    } catch {
      toast(`删除失败：${"后端未响应，请确认服务在运行"}`);
    }
  };

  const onBatchDeleteSessions = async (ids) => {
    try {
      const res = await api.deleteSessionsBatch(ids);
      const removed = Number(res && res.removed) || 0;
      if (activeId && ids.includes(activeId)) {
        setActiveId(null);
        setMsgs([]);
      }
      refreshSessions();
      if (removed > 0) undoDeleteSessions(ids, removed);
      else toast("没有会话被删除");
    } catch {
      toast("删除失败：后端未响应，请确认服务在运行");
    }
  };

  const onBatchPinSessions = async (ids, pinned) => {
    try {
      await api.pinSessionsBatch(ids, pinned);
      refreshSessions();
      toast(pinned ? `已置顶 ${ids.length} 个会话` : `已取消置顶 ${ids.length} 个会话`);
    } catch {
      toast("批量置顶失败：后端未响应");
    }
  };

  const onBatchTagSessions = async (ids, tags) => {
    try {
      await api.tagSessionsBatch(ids, tags, "add");
      refreshSessions();
      toast(`已为 ${ids.length} 个会话添加标签`);
    } catch {
      toast("批量打标签失败：后端未响应");
    }
  };

  const onDeleteMsg = (idx) => {
    setMsgs((m) => m.filter((_, i) => i !== idx));
    toast("已删除该消息");
  };

  // 消息右键菜单（与 hover 操作条等价，触屏/键盘更可达）
  const openMsgMenu = (e, gi) => {
    const cur = getMsgs();
    const m = cur[gi];
    if (!m || m.streaming) return;
    const isUser = m.role === "user";
    const isLast = gi === cur.length - 1;
    msgMenu.open(e, [
      { label: "复制", icon: "copy", onClick: () => { try { navigator.clipboard?.writeText(unwrapLongText(m.text || "")); } catch (err) { silentWarn(err, "ChatPage"); } } },
      isUser
        ? { label: m.pinned ? "取消固定" : "固定", icon: "pin", onClick: () => onPinMsg(gi) }
        : { label: m.starred ? "取消收藏" : "收藏", icon: "star", onClick: () => onStarMsg(gi) },
      { label: "引用", icon: "quote", onClick: () => onQuoteMsg(gi) },
      isUser
        ? { label: "编辑并重发", icon: "pencil", onClick: () => onEditMsg(gi) }
        : (isLast ? { label: "重新生成", icon: "rotate", onClick: () => onRegenerate() } : null),
      !isUser && isLast ? { label: "继续生成", icon: "play", onClick: () => onContinue(gi) } : null,
      { label: "从此分叉", icon: "git-branch", onClick: () => onForkMsg(gi) },
      { label: "多选消息", icon: "list", onClick: () => setMultiSel((prev) => new Set(prev || []).add(gi)) },
      { label: "删除该消息", icon: "trash", danger: true, onClick: () => onDeleteMsg(gi) },
    ]);
  };

  // ── 消息操作（对齐原程序右键菜单）──
  const markMsg = (idx, patch) => setMsgs((m) => m.map((x, i) => (i === idx ? { ...x, ...patch } : x)));

  const onStarMsg = (idx) => {
    const m = getMsgs()[idx];
    if (!m) return;
    const key = `${m.role}\u0000${m.text || ""}`;
    const starred = !starsRef.current.has(key);
    if (starred) starsRef.current.add(key);
    else starsRef.current.delete(key);
    markMsg(idx, { starred });
  };

  const onPinMsg = (idx) => {
    const m = getMsgs()[idx];
    if (!m) return;
    const key = `${m.role}\u0000${m.text || ""}`;
    const pinned = !pinsRef.current.has(key);
    if (pinned) pinsRef.current.add(key);
    else pinsRef.current.delete(key);
    markMsg(idx, { pinned });
  };

  const onQuoteMsg = (idx) => {
    const m = getMsgs()[idx];
    if (!m) return;
    const lines = (m.text || "").split("\n").slice(0, 8);
    const quote = lines.map((l) => `> ${l}`).join("\n");
    composerRef.current?.insertText(`请结合以下内容回答：\n${quote}\n\n`);
  };

  const onForkMsg = (idx) => {
    if (busy) return;
    starsRef.current = new Set();
    pinsRef.current = new Set();
    continueRef.current = { active: false, idx: -1 };
    const cur = getMsgs();
    historyRef.current = buildHistory(cur.slice(0, idx + 1), chatMode);
    setActiveId(null);
    setMsgs(cur.slice(0, idx + 1));
    setBackendNote("分支会话：已从此处创建新会话");
  };

  const onEditMsg = (idx) => {
    const m = getMsgs()[idx];
    if (!m) return;
    // 只允许编辑「用户」消息并重发；编辑助手消息会被当成新的 user 回合，语义错乱
    if (m.role !== "user") return;
    resendIdxRef.current = idx;
    editAttRef.current = (m.images && m.images.length) || (m.files && m.files.length)
      ? { images: m.images || [], files: m.files || [] }
      : null;
    composerRef.current?.insertText(m.text || "");
  };

  const doFim = async () => {
    if (!fimPrompt.trim() || fimBusy) return;
    setFimBusy(true);
    setFimResult("");
    try {
      const d = await api.fimComplete(fimPrompt, fimSuffix);
      setFimResult(d.result || "");
    } catch (e) {
      setFimResult(`⚠️ 失败：${e.message}`);
    }
    setFimBusy(false);
  };

  // ── A4 回复变体（重新生成存旧版，可浏览/恢复）──
  const saveVariant = (m) => {
    if (!m || m.role !== "assistant" || !m.text) return;
    const key = `whaletalk.variants.${activeId || "draft"}`;
    let list = [];
    try {
      list = JSON.parse(localStorage.getItem(key) || "[]");
    } catch (e) { silentWarn(e, "ChatPage"); }
    list.push({ text: m.text, think: m.think || "", ts: new Date().toISOString() });
    if (list.length > 20) list = list.slice(-20);
    try {
      localStorage.setItem(key, JSON.stringify(list));
    } catch (e) { silentWarn(e, "ChatPage"); }
  };

  const openVariants = () => {
    const key = `whaletalk.variants.${activeId || "draft"}`;
    try {
      setVariants(JSON.parse(localStorage.getItem(key) || "[]"));
    } catch {
      setVariants([]);
    }
    setVariantPanel(true);
  };

  const restoreVariant = (v) => {
    if (!getMsgs().length) return;
    setMsgs((m) => m.map((x, i) => (i === m.length - 1 ? { ...x, text: v.text, think: v.think, streaming: false } : x)));
    setVariantPanel(false);
    toast("已恢复该版本");
  };

  const onRegenerate = () => {
    if (busy) return;
    const cur = getMsgs();
    let lastUser = -1;
    for (let i = cur.length - 1; i >= 0; i--) {
      if (cur[i].role === "user") {
        lastUser = i;
        break;
      }
    }
    if (lastUser < 0) return;
    // 保存旧版到变体
    const lastAssistant = cur[cur.length - 1];
    if (lastAssistant && lastAssistant.role === "assistant") saveVariant(lastAssistant);
    const text = cur[lastUser].text;
    const base = cur.slice(0, lastUser);
    starsRef.current = new Set();
    pinsRef.current = new Set();
    continueRef.current = { active: false, idx: -1 };
    historyRef.current = buildHistory(base, chatMode);
    setActiveId(null);
    setMsgs(base);
    pendingRef.current = { text, images: cur[lastUser].images || [], files: cur[lastUser].files || [] };
    setBusy(true);
    setBackendNote("");
  };

  // 「压缩上下文并重试」：本次请求强制压缩（后端按保留轮数摘要更早对话）后再生成
  const onCompactRetry = () => {
    if (busy) return;
    compactNextRef.current = true;
    onRegenerate();
  };

  // 「新开会话」：把刚才的问题带入新会话输入框，避免重打；清空旧上下文避免再次超窗
  const onStartNewChat = () => {
    if (busy) return;
    const cur = msgsRef.current || [];
    let lastUser = null;
    for (let i = cur.length - 1; i >= 0; i--) {
      if (cur[i] && cur[i].role === "user") { lastUser = cur[i]; break; }
    }
    const text = lastUser ? String(lastUser.text || "") : "";
    onPickSession(null);
    if (text) {
      setTimeout(() => {
        try { composerRef.current?.insertText(text); } catch (e) { silentWarn(e, "ChatPage"); }
      }, 30);
      toast("🆕 已开启新会话，刚才的问题已填入输入框");
    }
  };

  const onPinSession = async (id, pinned) => {
    try {
      await api.pinSession(id, pinned);
      refreshSessions();
    } catch (e) { silentWarn(e, "ChatPage"); }
  };

  // 费用确认后重发最后一条 user（不新增用户消息、不重置会话 id；空 assistant 占位已由 finish 移除）。
  const resendLastUser = () => {
    if (busy) return;
    const cur = msgsRef.current || [];
    let lastUser = -1;
    for (let i = cur.length - 1; i >= 0; i--) {
      if (cur[i].role === "user") { lastUser = i; break; }
    }
    if (lastUser < 0) return;
    const text = cur[lastUser].text;
    const base = cur.slice(0, lastUser);
    starsRef.current = new Set();
    pinsRef.current = new Set();
    continueRef.current = { active: false, idx: -1 };
    historyRef.current = buildHistory(base, chatMode);
    setMsgs(base);
    pendingRef.current = { text, images: cur[lastUser].images || [], files: cur[lastUser].files || [] };
    // 后端旧作业已结束，必须换新 stream_id 新建作业，否则会被当作订阅已完成作业。
    streamIdRef.current = newStreamId();
    setBusy(true);
    setBackendNote("");
  };

  // ── A7 多选消息模式（对齐原程序 multi-bar）──
  const toggleMulti = () => setMultiSel(multiSel === null ? new Set() : null);

  const toggleSelect = (idx) => {
    setMultiSel((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  };

  const multiDelete = async () => {
    if (!multiSel || !multiSel.size) return;
    const idxs = [...multiSel].sort((a, b) => b - a);
    if (!(await confirmDialog(`删除选中的 ${idxs.length} 条消息？`, { danger: true, okText: "删除" }))) return;
    setMsgs((m) => m.filter((_, i) => !multiSel.has(i)));
    starsRef.current = new Set();
    pinsRef.current = new Set();
    setMultiSel(null);
  };

  const multiExport = () => {
    if (!multiSel || !multiSel.size) return;
    const sel = getMsgs().filter((_, i) => multiSel.has(i));
    const md = sel.map((m) => (m.role === "user" ? `## 我\n\n${m.text || ""}` : `## 助手\n\n${m.think ? `（思考）${m.think}\n\n` : ""}${m.text || ""}`)).join("\n\n");
    navigator.clipboard.writeText(md).then(() => toast("已复制选中消息到剪贴板")).catch(() => {});
  };

  const multiStar = () => {
    if (!multiSel || !multiSel.size) return;
    setMsgs((m) => m.map((x, i) => {
      if (!multiSel.has(i)) return x;
      const key = `${x.role}\u0000${x.text || ""}`;
      starsRef.current.add(key);
      return { ...x, starred: true };
    }));
    setMultiSel(null);
    toast(`已收藏 ${multiSel.size} 条消息`);
  };

  // ── 收藏/固定查看面板 ──
  const toggleStarPanel = () => setStarPanel(!starPanel);

  const doSearch = async () => {
    if (!searchQuery.trim()) return;
    setSearchBusy(true);
    try {
      const d = await api.searchSessions(searchQuery.trim(), { type: searchType });
      setSearchResults(d.results || []);
    } catch (e) { silentWarn(e, "ChatPage"); toast("搜索失败：后端未响应，请稍后重试"); }
    setSearchBusy(false);
  };

  const doSearchWithQuery = async (q) => {
    setSearchQuery(q);
    setCmdPanel(false);
    setSearchPanel(true);
    setSearchBusy(true);
    try {
      const d = await api.searchSessions(q);
      setSearchResults(d.results || []);
    } catch (e) { silentWarn(e, "ChatPage"); toast("搜索失败：后端未响应，请稍后重试"); }
    setSearchBusy(false);
  };

  const openSearchResult = async (r) => {
    setSearchPanel(false);
    setSearchQuery("");
    setSearchResults([]);
    const got = await pickSession(r.session_id);
    if (got) {
      setActiveId(r.session_id);
      starsRef.current = new Set((got.stars || []).map((s) => `${s.role}\u0000${s.content}`));
      pinsRef.current = new Set((got.pinned || []).map((p) => `\u0000${p}`));
      setMsgs(got.messages.map((m) => {
        const key = `${m.role}\u0000${m.text || ""}`;
        return { ...m, starred: starsRef.current.has(key), pinned: pinsRef.current.has(key), time: m.time || "" };
      }));
      // 搜索定位：目标在窗口外时先展开渲染窗口（渲染后由 pendingScrollRef 定位）
      const targetIdx = Number(r.index) || 0;
      chatViewRef.current?.setPendingScroll?.(targetIdx);
    }
  };

  const gotoMessage = (idx) => {
    chatViewRef.current?.gotoMessage?.(idx);
  };

  const onRenameSession = async (id, name) => {
    try {
      await api.renameSession(id, name);
      refreshSessions();
    } catch (e) { silentWarn(e, "ChatPage"); }
  };

  const onEditTags = async (id, tags) => {
    try {
      await api.tagSession(id, tags);
      refreshSessions();
    } catch (e) { silentWarn(e, "ChatPage"); }
  };

  const onExportSession = () => {
    import("../exporters.js").then(({ exportSession, exportSessionJson }) => {
      const meta = { model: activeSession?.model || "", name: activeSession?.title || "" };
      const cur = getMsgs();
      exportSession(cur, meta);
      exportSessionJson(cur);
    });
  };

  const onImportSession = async (raw) => {
    try {
      const { parseImportedText } = await import("../exporters.js");
      const parsed = parseImportedText(raw).filter((m) => m && ["user", "assistant", "system", "tool"].includes(m.role)).slice(0, 2000);
      if (!parsed.length) {
        toast("未解析到有效消息（支持 JSON 数组 / {\"messages\":[...]} / JSONL）");
        return;
      }
      const userMsg = parsed.find((m) => m.role === "user");
      const sid = await api.saveSession({
        name: (userMsg?.content || "导入会话").replace(/\s+/g, " ").slice(0, 24),
        messages: parsed.map((m) => ({ role: m.role, content: String(m.content || "") })),
      });
      if (sid) refreshSessions();
    } catch (e) { silentWarn(e, "ChatPage"); }
  };

  const activeSession = sessions.find((s) => s.id === activeId);
  const isTask = mode === "task";
  const activePersona = personas.find((p) => p.id === personaId);

  // 稳定回调壳：把随状态变化的闭包放进 ref，让 SessionList / Composer 在流式
  // 增量刷新 ChatPage 时由 React.memo 跳过重渲染（长会话滚动不必每帧重画侧栏/输入区）。
  const composerCbRef = React.useRef({});
  composerCbRef.current = { onSend, onStop };
  const composerOnSend = React.useCallback((...args) => composerCbRef.current.onSend?.(...args), []);
  const composerOnStop = React.useCallback((...args) => composerCbRef.current.onStop?.(...args), []);

  // 导出：单条消息 / 整段会话为 Markdown（downloadText 触发浏览器下载）
  const exportMessage = React.useCallback((gi) => {
    const m = chatStore.getMsgs()[gi];
    if (!m) return;
    const name = safeFileName(`whaletalk-msg-${gi + 1}`, ".md");
    downloadText(name, messageToMarkdown(m));
    toast(`已导出 ${name}`);
  }, [chatStore, toast]);
  const exportSession = React.useCallback(() => {
    const list = chatStore.getMsgs();
    if (!list.length) { toast("当前会话还没有可导出的消息"); return; }
    const title = activeSession?.title || "会话记录";
    const name = safeFileName(`whaletalk-${title}`, ".md");
    downloadText(name, sessionToMarkdown(list, title));
    toast(`已导出 ${name}`);
  }, [chatStore, toast, activeSession]);

  // Ctrl+F：会话内搜索（仅会话页激活时接管，避免抢其它页面/浏览器查找）；Esc 关闭
  React.useEffect(() => {
    const onSearchKey = (e) => {
      const k = String(e.key || "").toLowerCase();
      if ((e.ctrlKey || e.metaKey) && k === "f" && active) {
        e.preventDefault();
        setSearchOpen(true);
        return;
      }
      if (e.key === "Escape" && active && searchOpen) {
        setSearchOpen(false);
        setSearchQ("");
        setSearchResult({ idx: -1, count: 0 });
      }
    };
    window.addEventListener("keydown", onSearchKey);
    return () => window.removeEventListener("keydown", onSearchKey);
  }, [active, searchOpen]);

  // j / k：在消息间按条跳转（输入中不触发；与 vim 习惯一致）
  React.useEffect(() => {
    const onNavKey = (e) => {
      if (!active || e.ctrlKey || e.metaKey || e.altKey) return;
      const k = String(e.key || "");
      if (k !== "j" && k !== "k") return;
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (e.target && e.target.isContentEditable)) return;
      const total = chatStore.getMsgs().length;
      if (!total) return;
      e.preventDefault();
      const dir = k === "j" ? 1 : -1;
      const cur = jumpMsgRef.current;
      const next = cur < 0 ? (dir > 0 ? 0 : total - 1) : Math.min(total - 1, Math.max(0, cur + dir));
      jumpMsgRef.current = next;
      if (chatViewRef.current) chatViewRef.current.gotoMessage(next);
      toast(`定位到第 ${next + 1} / ${total} 条消息`);
    };
    window.addEventListener("keydown", onNavKey);
    return () => window.removeEventListener("keydown", onNavKey);
  }, [active, chatStore, toast]);

  const slCbRef = React.useRef({});
  slCbRef.current = {
    onPick: onPickSession,
    onClose: () => setListOpen(false),
    onDelete: onDeleteSession,
    onPin: onPinSession,
    onRename: onRenameSession,
    onEditTags,
    onExport: onExportSession,
    onImport: onImportSession,
    onBatchDelete: onBatchDeleteSessions,
    onBatchPin: onBatchPinSessions,
    onBatchTag: onBatchTagSessions,
    onLoadMore: loadMoreSessions,
  };
  const slStable = React.useMemo(() => {
    const mk = (k) => (...args) => slCbRef.current[k]?.(...args);
    return {
      onPick: mk("onPick"), onClose: mk("onClose"), onDelete: mk("onDelete"),
      onPin: mk("onPin"), onRename: mk("onRename"), onEditTags: mk("onEditTags"),
      onExport: mk("onExport"), onImport: mk("onImport"),
      onBatchDelete: mk("onBatchDelete"), onBatchPin: mk("onBatchPin"),
      onBatchTag: mk("onBatchTag"), onLoadMore: mk("onLoadMore"),
    };
  }, []);

  return (
    <div className="chat-page">
      <SpeakingPill />
      <div className="chat-row">
        {listOpen && <div className="drawer-scrim scrim-list" onClick={() => setListOpen(false)} />}
        {listOpen && (
          <SessionList
            sessions={sessions}
            activeId={activeId}
            onPick={slStable.onPick}
            onClose={slStable.onClose}
            onDelete={slStable.onDelete}
            onPin={slStable.onPin}
            onRename={slStable.onRename}
            onEditTags={slStable.onEditTags}
            onExport={slStable.onExport}
            onImport={slStable.onImport}
            onBatchDelete={slStable.onBatchDelete}
            onBatchPin={slStable.onBatchPin}
            onBatchTag={slStable.onBatchTag}
            hasMore={sessionsHasMore}
            total={sessionsTotal}
            onLoadMore={slStable.onLoadMore}
          />
        )}
        <div className="chat-main" onPaste={onPasteFiles}>
          {dropActive && (
            <div className="drop-overlay" aria-hidden="true">
              <div className="drop-overlay-inner">
                <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M21.4 11.05l-9.19 9.19a5 5 0 01-7.07-7.07l9.19-9.19a3.5 3.5 0 014.95 4.95l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48" />
                </svg>
                <div className="drop-overlay-title">松开即可添加附件</div>
                <div className="drop-overlay-sub">图片将作为视觉输入 · 其它文件随消息提供路径 · 控制台拖出的文件读入输入框</div>
              </div>
            </div>
          )}
          <div className="chat-header">
            <button className="icon-btn" title="会话列表" aria-label="会话列表" onClick={() => setListOpen(!listOpen)}>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                <path d="M4 6h16M4 12h16M4 18h16" />
              </svg>
            </button>
            <div className="chat-header-title">
              <div className="cht-top">
                <span
                  className={`ch-live ${dataMode === "backend" ? "on" : "off"}`}
                  role="img"
                  aria-label={dataMode === "backend" ? "服务已连接" : "服务未连接"}
                  title={dataMode === "backend" ? "服务已连接" : "服务未连接"}
                />
                <b>{activeId ? activeSession?.title || "历史会话" : "新会话"}</b>
              </div>
              <span className="chat-header-sub">
                {backendNote
                  ? backendNote
                  : activeId
                  ? `${activeSession?.model || ""} · ${activeSession?.time || ""}`
                  : isTask
                  ? "任务模式：全部工具自动可用，目录内全自动"
                  : activePersona
                  ? `${activePersona.avatar || "🎭"} ${activePersona.name} · 角色对话`
                  : "对话模式：纯问答，不开联网时不调用工具"}
              </span>
            </div>

            <div className="chat-header-right">
              <button
                className="task-center-btn"
                title="任务中心：查看/恢复/控制长任务计划"
                onClick={() => { setTaskCenterOpen(true); refreshTaskPlans(); }}
              >
                <Icon name="list" size={13} />
                <span>任务中心{taskRecoverable > 0 ? ` · ${taskRecoverable} 可恢复` : ""}</span>
                {taskPlans.some((p) => ["queued", "running", "paused", "blocked"].includes(p.status)) && (
                  <span className="task-center-dot" />
                )}
              </button>
              {/* 主操作：模式切换 + 运行开关 */}
              <div className="ch-actions">
                <label
                  className={`persona-picker ${isTask ? "persona-picker-disabled" : ""}`}
                  title={isTask ? "角色卡仅在「对话」模式生效；任务模式使用系统提示词角色预设（设置 → 高级模式 → 角色预设与工具）" : "选择角色卡（仅对话模式生效）"}
                >
                  <span className="persona-picker-avatar" aria-hidden="true">{activePersona?.avatar || "🎭"}</span>
                  <select
                    className="persona-picker-select"
                    value={personaId}
                    disabled={isTask}
                    onChange={(e) => setPersonaId(e.target.value)}
                    aria-label={isTask ? "角色卡（仅对话模式生效）" : "选择角色卡（仅对话模式生效）"}
                  >
                    <option value="">{isTask ? "角色卡（仅对话模式）" : "无角色卡"}</option>
                    {personas.map((p) => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                </label>
                <div className="mode-switch" role="group" aria-label="工作模式">
                  <button
                    className={`mode-btn ${!isTask ? "mode-on" : ""}`}
                    aria-pressed={!isTask}
                    onClick={() => isTask && switchMode("dialog")}
                  >
                    对话
                  </button>
                  <button
                    className={`mode-btn ${isTask ? "mode-on" : ""}`}
                    aria-pressed={isTask}
                    onClick={() => !isTask && switchMode("task")}
                  >
                    任务
                  </button>
                </div>
                {/* 低频开关收进二级选项，顶部只留主操作 */}
                <details className="ch-opts">
                  <summary>选项 ▾</summary>
                  <div className="ch-opts-body">
                    {!isTask && (
                      <button
                        className={`web-switch ${webSearch ? "web-on" : ""}`}
                        onClick={toggleWebSearch}
                        title="对话模式联网搜索：开启后 AI 可实时搜索最新信息（天气/新闻/行情/网页），大幅减弱幻觉"
                      >
                        <span className={`web-dot ${webSearch ? "web-dot-on" : ""}`} />
                        <span className="web-label">联网</span>
                      </button>
                    )}
                    <button
                      className={`web-switch ${quietMode ? "web-on" : ""}`}
                      onClick={onToggleQuiet}
                      title="纯净对话：开启后不注入长期记忆/核心自我/大脑，AI 以全新姿态应答，也不会自动写入记忆（设置 → 高级 可同步配置）"
                    >
                      <span className={`web-dot ${quietMode ? "web-dot-on" : ""}`} />
                      <span className="web-label">纯净</span>
                    </button>
                    <button
                      className="web-switch"
                      onClick={() => setSearchOpen(true)}
                      title="当前会话内搜索消息（快捷键 Ctrl+F）"
                    >
                      <span className="web-label">🔍 搜索会话 (Ctrl+F)</span>
                    </button>
                    <button
                      className="web-switch"
                      onClick={exportSession}
                      title="把当前会话导出为 Markdown 文件（.md）"
                    >
                      <span className="web-label">⬇ 导出会话 MD</span>
                    </button>
                  </div>
                </details>
              </div>

              <span className="ch-sep" aria-hidden="true" />

              {/* 高频面板 */}
              <div className="ch-actions">
                <button className="icon-btn" title="控制台（参数/文件/进程）" aria-label="控制台（参数/文件/进程）" onClick={() => setAuxOpen(!auxOpen)}>
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <rect x="3" y="3" width="18" height="18" rx="2" />
                    <path d="M3 9h18M3 15h18M9 3v18" />
                  </svg>
                </button>
                <button className="icon-btn" title="上下文面板" aria-label="上下文面板" onClick={() => setCtxOpen(!ctxOpen)}>
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <rect x="3" y="4" width="18" height="16" rx="2" />
                    <path d="M3 9h18M9 4v16" />
                  </svg>
                </button>
              </div>

              {/* 低频工具溢出菜单 */}
              <div className="ch-more" ref={moreRef}>
                <button
                  className={`icon-btn ${moreOpen ? "is-on" : ""}`}
                  title="更多工具"
                  aria-label="更多工具"
                  aria-haspopup="menu"
                  aria-expanded={moreOpen}
                  onClick={() => setMoreOpen((v) => !v)}
                >
                  <Icon name="more" size={16} fill="currentColor" />
                </button>
                {moreOpen && (
                  <div className="ch-menu" role="menu">
                    <button role="menuitem" className="ch-menu-item" onClick={() => { setMoreOpen(false); setCmdQuery(""); setCmdPanel(true); }}>
                      <Icon name="zap" size={15} /><span className="ch-menu-label">快捷命令</span>
                    </button>
                    <button role="menuitem" className="ch-menu-item" onClick={() => { setMoreOpen(false); setBatchPanel(true); }}>
                      <Icon name="layers" size={15} /><span className="ch-menu-label">批量任务</span>
                    </button>
                    <button role="menuitem" className="ch-menu-item" onClick={() => { setMoreOpen(false); setTimelinePanel(!timelinePanel); }}>
                      <Icon name="activity" size={15} /><span className="ch-menu-label">会话轨迹</span>
                    </button>
                    <button role="menuitem" className="ch-menu-item" onClick={() => { setMoreOpen(false); openVariants(); }}>
                      <Icon name="git-branch" size={15} /><span className="ch-menu-label">回复变体</span>
                    </button>
                    <button role="menuitem" className="ch-menu-item" onClick={() => { setMoreOpen(false); setFimPanel(true); }}>
                      <Icon name="code" size={15} /><span className="ch-menu-label">FIM 代码补全</span>
                    </button>
                    <button role="menuitem" className="ch-menu-item" onClick={() => { setMoreOpen(false); setSearchPanel(!searchPanel); }}>
                      <Icon name="search" size={15} /><span className="ch-menu-label">全局搜索</span>
                    </button>
                    <button role="menuitem" className={`ch-menu-item ${multiSel ? "is-on" : ""}`} onClick={() => { setMoreOpen(false); toggleMulti(); }}>
                      <Icon name="list" size={15} /><span className="ch-menu-label">多选消息</span>
                      {multiSel && <Icon name="check" size={13} className="ch-menu-check" />}
                    </button>
                    <button role="menuitem" className={`ch-menu-item ${starPanel ? "is-on" : ""}`} onClick={() => { setMoreOpen(false); toggleStarPanel(); }}>
                      <Icon name="star" size={15} /><span className="ch-menu-label">收藏与固定</span>
                      {starPanel && <Icon name="check" size={13} className="ch-menu-check" />}
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>

          {bgJob && (
            <div className="chat-bg-banner" role="status">
              <span className="bg-jobs-dot" aria-hidden="true" />
              <b>这轮仍在后台生成</b>
              <span>{bgJob.last_tool ? `当前工具：${bgJob.last_tool}` : "模型思考中"} · 已 {Math.round(bgJob.seconds || 0)}s</span>
              <button className="msg-op" onClick={() => onPickSession(activeId)}>同步进度</button>
              <button className="msg-op" onClick={() => api.stopChat({ sessionId: activeId, streamId: bgJob.id }).catch(() => {})}>停止</button>
            </div>
          )}

          {searchOpen && (
            <ChatSearchBar
              store={chatStore}
              query={searchQ}
              onQuery={setSearchQ}
              activeIdx={searchResult.idx}
              onResult={(idx, count) => setSearchResult((prev) => (
                prev.idx === idx && prev.count === count ? prev : { idx, count }
              ))}
              onJump={(idx) => chatViewRef.current && chatViewRef.current.gotoMessage(idx)}
              onClose={() => { setSearchOpen(false); setSearchQ(""); setSearchResult({ idx: -1, count: 0 }); }}
            />
          )}
          <ChatMessages
            ref={chatViewRef}
            store={chatStore}
            density={density}
            fontSize={fontSize}
            isTask={isTask}
            activePersona={activePersona}
            activeId={activeId}
            multiSel={multiSel}
            toggleSelect={toggleSelect}
            toggleMulti={toggleMulti}
            multiDelete={multiDelete}
            multiExport={multiExport}
            multiStar={multiStar}
            openMsgMenu={openMsgMenu}
            onSend={onSend}
            onStarMsg={onStarMsg}
            onPinMsg={onPinMsg}
            onQuoteMsg={onQuoteMsg}
            onForkMsg={onForkMsg}
            onEditMsg={onEditMsg}
            onRegenerate={onRegenerate}
            onCompactRetry={onCompactRetry}
            onStartNewChat={onStartNewChat}
            onGoSettings={onGoSettings}
            onGoCreate={onGoCreate}
            onContinue={onContinue}
            focusActivity={focusActivity}
            handlePlanControl={handlePlanControl}
            openTrace={openTrace}
            composerH={composerH}
            searchQ={searchQ}
            searchActiveIdx={searchResult.idx}
            onExportMsg={exportMessage}
            onPreview={openPreview}
          />

          <div className="composer-dock" ref={composerDockRef}>
            <Composer ref={composerRef} busy={busy} onSend={composerOnSend} onStop={composerOnStop} isTask={isTask} draftKey={activeId || "__new__"} />
          </div>
        </div>

        {ctxOpen && <div className="drawer-scrim scrim-ctx" onClick={() => setCtxOpen(false)} />}
        {ctxOpen && (
          <LiveContextPanel store={chatStore} ctx={ctx} loadErr={loadErr} onClose={() => setCtxOpen(false)} />
        )}

        {auxOpen && !auxPop && <div className="drawer-scrim scrim-aux" onClick={() => setAuxOpen(false)} />}
        {auxOpen && !auxPop && (
          <LiveAuxPanel store={chatStore} onClose={() => setAuxOpen(false)} onInjectFile={onInjectFile} onGoSettings={onGoSettings}
            sessionId={activeId}
            tab={auxTab} onTabChange={setAuxTab} onPopout={() => setAuxPop(true)}
            focusTurn={traceTurn} onPreview={openPreview} />
        )}
        {auxOpen && auxPop && popoutEl && createPortal(
          <LiveAuxPanel store={chatStore} onClose={() => { setAuxPop(false); setAuxOpen(false); }} onInjectFile={onInjectFile} onGoSettings={onGoSettings}
            sessionId={activeId}
            tab={auxTab} onTabChange={setAuxTab} onPopout={() => setAuxPop(false)} inPopout
            focusTurn={traceTurn} onPreview={openPreview} />,
          popoutEl
        )}
      </div>

      <ContextMenu menu={msgMenu.menu} onClose={msgMenu.close} />
      <FilePreviewModal path={previewPath} onClose={() => setPreviewPath(null)} />

      <LiveStatusBar store={chatStore} mode={mode} onSwitchMode={switchMode} />

      <ConfirmGate
        req={promptReq}
        onRespond={async (payload) => {
          const isCost = promptReq && String(promptReq.type || "") === "confirm";
          setPromptReq(null);
          if (isCost) {
            // 费用确认：本地闸门，不走 /v1/respond（后端作业已结束）。确认则带
            // cost_confirmed 重发；取消则静默丢弃（已移除了空 assistant 占位）。
            if (payload && payload.confirm) {
              costConfirmedRef.current = true;
              resendLastUser();
            }
            return;
          }
          try {
            const { remember, ...rest } = payload || {};
            if (remember) autoAllowRef.current.add(String(remember));
            await api.respond(rest);
          } catch (e) { silentWarn(e, "ChatPage"); }
        }}
      />

      <BatchPanel
        open={batchPanel}
        onClose={() => setBatchPanel(false)}
        files={batchFiles}
        onFiles={setBatchFiles}
        tpl={batchTpl}
        onTpl={setBatchTpl}
        onDo={doBatch}
      />

      <CmdPanel
        open={cmdPanel}
        onClose={() => setCmdPanel(false)}
        query={cmdQuery}
        onQuery={setCmdQuery}
        onSearch={doSearchWithQuery}
        onNewChat={() => onPickSession(null)}
        onOpenSearch={() => setSearchPanel(true)}
        onGoWorkbench={onGoWorkbench}
        onOpenTimeline={() => setTimelinePanel(true)}
        onOpenVariants={openVariants}
        onOpenFim={() => setFimPanel(true)}
        onOpenStar={() => setStarPanel(true)}
        onExport={onExportSession}
        onGoSettings={onGoSettings}
      />

      <LiveTimelinePanel
        store={chatStore}
        open={timelinePanel}
        onClose={() => setTimelinePanel(false)}
        onGoto={gotoMessage}
      />

      <FimPanel
        open={fimPanel}
        onClose={() => setFimPanel(false)}
        prompt={fimPrompt}
        onPrompt={setFimPrompt}
        suffix={fimSuffix}
        onSuffix={setFimSuffix}
        result={fimResult}
        busy={fimBusy}
        onDo={doFim}
        onInsert={(text) => composerRef.current?.insertText(text)}
      />

      <VariantPanel
        open={variantPanel}
        onClose={() => setVariantPanel(false)}
        variants={variants}
        onRestore={restoreVariant}
      />

      <SearchPanel
        open={searchPanel}
        onClose={() => setSearchPanel(false)}
        query={searchQuery}
        onQuery={setSearchQuery}
        type={searchType}
        onType={setSearchType}
        results={searchResults}
        onResults={setSearchResults}
        busy={searchBusy}
        onBusy={setSearchBusy}
        onSearch={doSearch}
        onOpen={openSearchResult}
      />

      <LiveStarPanel
        store={chatStore}
        open={starPanel}
        onClose={toggleStarPanel}
        onStar={onStarMsg}
        onPin={onPinMsg}
        onGoto={gotoMessage}
      />

      <TaskCenter
        open={taskCenterOpen}
        onClose={() => setTaskCenterOpen(false)}
        plans={taskPlans}
        queue={taskQueue}
        recoverable={taskRecoverable}
        loading={taskCenterLoading}
        onRefresh={refreshTaskPlans}
        onControl={handlePlanControl}
        onResume={resumeTaskPlan}
        onSync={syncTaskPlan}
        onTrace={openPlanTrace}
        onRollback={handlePlanRollback}
      />
    </div>
  );
}