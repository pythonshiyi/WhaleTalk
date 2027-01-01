import React from "react";
import * as api from "../api.js";
import { Icon } from "./icons.jsx";
import { useFocusTrap } from "../useFocusTrap.js";
import { matchScore, splitHighlight } from "../commandSearch.js";
import { silentWarn } from "../quiet.js";

// ── 全局命令面板（Ctrl+K）：页面 / 设置 / 会话 / 工具 / 指令 / 角色 / 文件 + 快捷动作 ──
// v3.33：支持拼音/模糊匹配、最近使用、高亮命中片段、动作项与完整键盘/ARIA 语义。

const PAGES = [
  { key: "page:chat", label: "会话", sub: "继续聊天 / 历史会话", page: "chat", icon: "message", keys: "chat 会话 对话 聊天 首页", py: "huihua duihua liaotian chat shouye" },
  { key: "page:workbench", label: "工作台", sub: "状态 / 任务记录 / 定时任务", page: "workbench", icon: "layout", keys: "workbench 工作台 总览 状态 任务 定时", py: "gongzuotai zonglan renwu ding shi gzt" },
  { key: "page:create", label: "创作", sub: "角色 / 指令库 / 直播 / 资产", page: "create", icon: "sparkles", keys: "create 创作 角色 指令 直播 资产", py: "chuangzuo juese zhiling zhibo zichan" },
  { key: "page:settings", label: "设置", sub: "模型 / 网关 / 工具与能力 / 外观", page: "settings", icon: "settings", keys: "settings 设置 配置 模型 网关 工具 能力", py: "shezhi peizhi moxing wangguang nengli" },
];

const SETTINGS = [
  { key: "set:model", label: "模型与网关", sub: "API Key / 模型 / 思考档位", tab: "model", icon: "sliders", keys: "模型 api key 网关 思考", py: "moxing wangguang api key si kao" },
  { key: "set:service", label: "外部服务", sub: "Webhook / 邮箱 / 数据库", tab: "service", icon: "server", keys: "外部服务 webhook 邮箱 数据库", py: "waibu fuwu youxiang shujuku" },
  { key: "set:channels", label: "消息通道", sub: "QQ / Telegram", tab: "channels", icon: "message", keys: "qq telegram 消息 通道", py: "xiaoxi tongdao qq telegram" },
  { key: "set:persona", label: "系统人格与工具", sub: "系统提示词 / 工具开关", tab: "persona", icon: "brain", keys: "人格 角色 提示词 工具 开关", py: "renge juese tishici gongju" },
  { key: "set:abilities", label: "工具与能力", sub: "工具库 / 能力包 / 工具测试", tab: "abilities", icon: "puzzle", keys: "能力 工具 工具库 能力包 测试台 abilities", py: "nengli gongju gongjuku nenglibao ceshitai" },
  { key: "set:notice", label: "通知、安全与权限", sub: "通知 / 预算 / 权限 / 黑名单", tab: "notice", icon: "shield", keys: "通知 安全 权限 预算 黑名单", py: "tongzhi anquan quanxian yusuan heimingdan" },
  { key: "set:look", label: "外观", sub: "主题 / 密度 / 字号", tab: "look", icon: "palette", keys: "外观 主题 密度 字号", py: "waiguan zhuti midu zihao" },
  { key: "set:deps", label: "可选依赖", sub: "按需安装", tab: "deps", icon: "package", keys: "依赖 可选安装", py: "yilai anzhuang kegun" },
  { key: "set:adv", label: "高级", sub: "调试 / 经验 / 缓存", tab: "adv", icon: "settings", keys: "高级 调试 经验 缓存", py: "gaoji tiaoshi jingyan huancun" },
];

const ACTIONS = [
  { key: "act:refresh", label: "刷新界面", sub: "应用内刷新：保持当前页面、任务与已打开插件", icon: "refresh", keys: "刷新 刷新界面 同步 refresh f5", py: "shuaxin shuaxinjiemian tongbu refresh", dest: { softRefresh: true } },
  { key: "act:new-chat", label: "新建对话", sub: "清空当前对话并开启新会话", icon: "plus", keys: "新建 对话 会话 新会话", py: "xinjian duihua xinhuihua new chat", dest: { page: "chat", newChat: true } },
  { key: "act:toggle-theme", label: "切换主题", sub: "在 星穹黑 / 极地白 之间切换", icon: "palette", keys: "切换 主题 深色 浅色 外观", py: "qiehuan zhuti shense qianse waiguan theme", dest: { theme: "__toggle__" } },
  { key: "act:api-key", label: "配置 API Key", sub: "打开 设置 → 模型与网关 → API Key", icon: "key", keys: "api key 配置 模型 网关 密钥", py: "peizhi api key moxing wangguang miyao", dest: { page: "settings", settingsTab: "model", focusField: "api_key" } },
  { key: "act:budget", label: "调整月度预算", sub: "打开 设置 → 通知与安全 → 月度预算", icon: "yen", keys: "预算 费用 月度 额度", py: "yusuan feiyong yuedu edu", dest: { page: "settings", settingsTab: "notice", focusField: "monthly_budget" } },
  { key: "act:tasks", label: "查看任务记录", sub: "打开工作台的任务执行记录", icon: "list", keys: "任务 记录 后台 执行", py: "renwu jilu houtai zhixing", dest: { page: "workbench", workbenchTab: "tasks" } },
  { key: "act:prompts", label: "打开指令库", sub: "管理常用指令模板", icon: "zap", keys: "指令 模板 指令库", py: "zhiling moban zhilingku", dest: { page: "create", createTab: "prompts" } },
  { key: "act:assets", label: "打开资产", sub: "浏览工作区产物与文件", icon: "folder", keys: "资产 文件 产物 工作区", py: "zichan wenjian chanwu gongzuoqu", dest: { page: "create", createTab: "assets" } },
];

const RECENT_KEY = "whaletalk.cmdk.recent";
const LIMIT = 6;

function loadRecent() {
  try {
    const raw = localStorage.getItem(RECENT_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr.filter((x) => x && x.title && x.dest).slice(0, 6) : [];
  } catch (e) {
    silentWarn(e, "CommandPalette");
    return [];
  }
}

function saveRecent(item) {
  try {
    const key = item.key || `${item.group || ""}|${item.title}|${JSON.stringify(item.dest || {})}`;
    const prev = loadRecent().filter((x) => (x.key || `${x.group || ""}|${x.title}|${JSON.stringify(x.dest || {})}`) !== key);
    const next = [{ key, group: item.group, title: item.title, sub: item.sub || "", icon: item.icon || "search", dest: item.dest }, ...prev].slice(0, 6);
    localStorage.setItem(RECENT_KEY, JSON.stringify(next));
  } catch (e) {
    silentWarn(e, "CommandPalette");
  }
}

function Hl({ text, query }) {
  const parts = splitHighlight(text, query);
  return (
    <>
      {parts.map((p, i) => (p.hit
        ? <mark key={i} className="cmdk-hl">{p.text}</mark>
        : <React.Fragment key={i}>{p.text}</React.Fragment>))}
    </>
  );
}

export default function CommandPalette({ open, onClose, onNavigate }) {
  const [q, setQ] = React.useState("");
  const [items, setItems] = React.useState([]);
  const [active, setActive] = React.useState(0);
  const [busy, setBusy] = React.useState(false);
  const inputRef = React.useRef(null);
  const panelRef = React.useRef(null);
  const listRef = React.useRef(null);
  const seqRef = React.useRef(0);
  useFocusTrap(panelRef, open);

  React.useEffect(() => {
    if (!open) return;
    setQ("");
    setItems([]);
    setActive(0);
    const t = setTimeout(() => inputRef.current?.focus(), 30);
    return () => clearTimeout(t);
  }, [open]);

  React.useEffect(() => {
    if (!open) return undefined;
    const seq = ++seqRef.current;
    const query = q.trim();
    const pages = PAGES.map((p) => ({ group: "页面", title: p.label, sub: p.sub, icon: p.icon, key: p.key, keys: p.keys, py: p.py, dest: { page: p.page } }));
    const settings = SETTINGS.map((s) => ({ group: "设置", title: s.label, sub: s.sub, icon: s.icon, key: s.key, keys: s.keys, py: s.py, dest: { page: "settings", settingsTab: s.tab } }));
    const actions = ACTIONS.map((a) => ({ group: "快捷动作", title: a.label, sub: a.sub, icon: a.icon, key: a.key, keys: a.keys, py: a.py, dest: a.dest }));

    if (!query) {
      const recents = loadRecent().map((r) => ({ ...r, group: "最近使用" }));
      setItems([...recents, ...actions, ...pages, ...settings]);
      setActive(0);
      setBusy(false);
      return undefined;
    }

    const scoreLocal = (it) => matchScore([it.title, it.sub, it.keys, it.py], query);
    const scoreStatic = [...actions, ...pages, ...settings]
      .map((it) => ({ it, sc: scoreLocal(it) + (it.group === "快捷动作" ? 60 : 0) }))
      .filter((x) => x.sc > 0)
      .sort((a, b) => b.sc - a.sc)
      .map((x) => x.it);
    const recents = loadRecent()
      .map((r) => ({ it: { ...r, group: "最近使用" }, sc: scoreLocal(r) }))
      .filter((x) => x.sc > 0)
      .sort((a, b) => b.sc - a.sc)
      .map((x) => x.it);
    // 先展示本地命中的页面/动作/设置，远端检索随后补齐（不阻塞首屏）
    setItems([...recents.slice(0, 3), ...scoreStatic]);
    setActive(0);
    setBusy(true);

    const timer = setTimeout(async () => {
      const [sess, prompts, personas, abilities, files] = await Promise.allSettled([
        api.searchSessions(query, { type: "message" }),
        api.getPrompts(),
        api.listPersonas(),
        api.listAbilities(),
        api.searchFiles(query, undefined, LIMIT),
      ]);
      if (seq !== seqRef.current) return;

      const seen = new Set();
      const sessions = [];
      if (sess.status === "fulfilled") {
        for (const r of (sess.value?.results || [])) {
          const key = `${r.session_id}:${r.snippet}`;
          if (seen.has(key)) continue;
          seen.add(key);
          sessions.push({
            group: "会话", title: r.session_name || r.session_id,
            sub: r.snippet || "", icon: "message", key: `sess:${key}`,
            dest: { page: "chat", sessionId: r.session_id },
          });
          if (sessions.length >= LIMIT) break;
        }
      }
      const toolItems = [];
      const qLow = query.toLowerCase();
      if (abilities.status === "fulfilled") {
        for (const d of (abilities.value?.domains || [])) {
          for (const t of (d.tools || [])) {
            if (!(t.name + " " + (t.description || "") + " " + d.name).toLowerCase().includes(qLow)) continue;
            toolItems.push({
              group: "工具", title: t.name, sub: `${d.name} · ${String(t.description || "").slice(0, 70)}`,
              icon: "puzzle", key: `tool:${t.name}`, dest: { page: "settings", settingsTab: "abilities", toolQuery: t.name },
            });
            if (toolItems.length >= LIMIT) break;
          }
          if (toolItems.length >= LIMIT) break;
        }
      }
      const promptItems = [];
      if (prompts.status === "fulfilled") {
        for (const p of (prompts.value || [])) {
          if (!(p.name + " " + (p.desc || "") + " " + (p.text || "")).toLowerCase().includes(qLow)) continue;
          promptItems.push({
            group: "指令", title: p.name, sub: p.desc || String(p.text || "").slice(0, 70),
            icon: "zap", key: `prompt:${p.id || p.name}`, dest: { page: "create", createTab: "prompts" },
          });
          if (promptItems.length >= LIMIT) break;
        }
      }
      const personaItems = [];
      if (personas.status === "fulfilled") {
        for (const p of (personas.value?.personas || [])) {
          if (!(p.name + " " + (p.tagline || "") + " " + (p.personality || "")).toLowerCase().includes(qLow)) continue;
          personaItems.push({
            group: "角色", title: p.name, sub: p.tagline || p.personality || "",
            icon: "user", key: `persona:${p.id}`, dest: { page: "chat", personaId: p.id },
          });
          if (personaItems.length >= LIMIT) break;
        }
      }
      const fileItems = [];
      if (files.status === "fulfilled") {
        for (const f of (files.value?.entries || [])) {
          fileItems.push({
            group: "文件", title: f.name || f.path, sub: f.path || "",
            icon: "file", key: `file:${f.path || f.name}`, dest: { page: "create", createTab: "assets", assetPath: f.path },
          });
          if (fileItems.length >= LIMIT) break;
        }
      }
      if (seq !== seqRef.current) return;
      setItems([...recents.slice(0, 3), ...scoreStatic, ...sessions, ...toolItems, ...promptItems, ...personaItems, ...fileItems]);
      setActive(0);
      setBusy(false);
    }, 180);
    return () => clearTimeout(timer);
  }, [q, open]);

  const select = React.useCallback((it) => {
    if (!it) return;
    saveRecent(it);
    onNavigate?.(it.dest);
    onClose();
  }, [onNavigate, onClose]);

  React.useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => {
      if (e.isComposing) return;
      if (e.key === "Escape") { e.preventDefault(); onClose(); return; }
      if (!items.length) return;
      if (e.key === "ArrowDown") { e.preventDefault(); setActive((i) => (i + 1) % items.length); }
      else if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => (i - 1 + items.length) % items.length); }
      else if (e.key === "Home") { e.preventDefault(); setActive(0); }
      else if (e.key === "End") { e.preventDefault(); setActive(items.length - 1); }
      else if (e.key === "Enter") {
        e.preventDefault();
        select(items[active]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, items, active, onClose, select]);

  React.useEffect(() => {
    if (!open || !listRef.current) return;
    const el = listRef.current.querySelector(".cmdk-item.is-active");
    if (el && typeof el.scrollIntoView === "function") {
      try { el.scrollIntoView({ block: "nearest" }); } catch (e) { silentWarn(e, "CommandPalette"); }
    }
  }, [active, items, open]);

  if (!open) return null;
  const query = q.trim();
  let lastGroup = "";
  return (
    <div className="cmdk-mask" onClick={onClose}>
      <div ref={panelRef} className="cmdk-panel" role="dialog" aria-modal="true" aria-label="全局命令面板" onClick={(e) => e.stopPropagation()}>
        <div className="cmdk-head">
          <Icon name="search" size={17} />
          <input
            ref={inputRef}
            className="cmdk-input"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="搜索页面 / 设置 / 会话 / 工具 / 指令 / 角色 / 文件，或输入动作（新建对话、主题…）"
            aria-label="全局搜索"
            role="combobox"
            aria-expanded="true"
            aria-controls="cmdk-list"
            aria-activedescendant={items[active] ? `cmdk-item-${active}` : undefined}
            autoComplete="off"
            spellCheck="false"
          />
          {busy && <span className="cmdk-busy-dot" aria-hidden="true" />}
          <kbd className="cmdk-kbd">Esc</kbd>
        </div>
        <div className="cmdk-body" id="cmdk-list" role="listbox" aria-label="搜索结果" ref={listRef}>
          {!items.length && <div className="cmdk-empty">{busy ? "正在搜索…" : "没有匹配结果，试试拼音首字母或更短的关键词"}</div>}
          {items.map((it, i) => {
            const showGroup = it.group !== lastGroup;
            lastGroup = it.group;
            return (
              <React.Fragment key={`${it.key || it.group}-${it.title}-${i}`}>
                {showGroup && <div className="cmdk-group" role="presentation">{it.group}</div>}
                <button
                  type="button"
                  id={`cmdk-item-${i}`}
                  role="option"
                  aria-selected={i === active}
                  className={`cmdk-item ${i === active ? "is-active" : ""}`}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => select(it)}
                >
                  <span className="cmdk-ic"><Icon name={it.icon || "search"} size={15} /></span>
                  <span className="cmdk-main">
                    <b><Hl text={it.title} query={query} /></b>
                    {it.sub && <span><Hl text={it.sub} query={query} /></span>}
                  </span>
                  <span className="cmdk-enter">↵</span>
                </button>
              </React.Fragment>
            );
          })}
        </div>
        <div className="cmdk-foot">
          <span>↑↓ 选择</span><span>↵ 打开</span><span>Esc 关闭</span>
          <span className="cmdk-hint">支持拼音 / 模糊匹配</span>
          <span className="cmdk-hint">Ctrl+K</span>
        </div>
      </div>
    </div>
  );
}
