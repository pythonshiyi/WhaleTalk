import React from "react";
import * as api from "../api.js";
import ToolTest from "./ToolTest.jsx";
import { Icon } from "./icons.jsx";
import CapabilitiesPage from "./CapabilitiesPage.jsx";
import { silentWarn } from "../quiet.js";

export function AbilitiesPage({ initialQuery = "", onAskTool, onGoSecurity = null }) {
  const [open, setOpen] = React.useState(null);
  const [expanded, setExpanded] = React.useState({});
  const [tab, setTab] = React.useState("tools");
  const [domains, setDomains] = React.useState(null);
  const [health, setHealth] = React.useState({});
  const [total, setTotal] = React.useState(0);
  const [testTool, setTestTool] = React.useState(null);
  const [err, setErr] = React.useState("");
  const [query, setQuery] = React.useState(initialQuery || "");
  const [filter, setFilter] = React.useState("all");
  const [favs, setFavs] = React.useState(() => {
    try {
      const raw = JSON.parse(localStorage.getItem("whaletalk.toolFavs") || "[]");
      return new Set(Array.isArray(raw) ? raw : []);
    } catch { return new Set(); }
  });

  React.useEffect(() => {
    if (initialQuery) setQuery(String(initialQuery));
  }, [initialQuery]);

  React.useEffect(() => {
    let alive = true;
    (async () => {
      const [d, h] = await Promise.all([
        api.listAbilities().catch(() => null),
        api.capabilities().catch(() => null),
      ]);
      if (!alive) return;
      if (d && d.domains) {
        setDomains(d.domains);
        setTotal(d.total || 0);
        setErr("");
      } else {
        setErr("能力清单加载失败：后端未连接，请启动服务后刷新");
      }
      const hm = {};
      for (const it of (h?.health?.items || [])) hm[it.name] = it;
      setHealth(hm);
    })();
    return () => {
      alive = false;
    };
  }, []);

  const toggleFav = (name) => {
    setFavs((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name); else next.add(name);
      try { localStorage.setItem("whaletalk.toolFavs", JSON.stringify([...next])); } catch (e) { silentWarn(e, "AbilitiesPage"); }
      return next;
    });
  };

  const list = domains || [];
  // 口径统一（UX）：164 个内置工具与 5 个能力包工具（p_ 前缀，运行时由能力包装载）分开计数。
  // 旧实现把两者合计 169 显示成「工具库（169）」，与 README/文档的 164 工具口径冲突。
  const allTools = React.useMemo(() => list.flatMap((d) => (d.tools || []).map((t) => ({
    ...t,
    domain: d.name,
    color: d.color,
    health: health[t.name] || null,
    fav: favs.has(t.name),
  }))), [list, health, favs]);
  const packToolsCount = allTools.filter((t) => String(t.name).startsWith("p_")).length;
  const coreToolsCount = allTools.length - packToolsCount;
  const domainCount = list.filter((d) => d.name !== "其他" && d.name !== "能力包").length;
  const q = query.trim().toLowerCase();
  const filteredTools = allTools.filter((t) => {
    if (filter === "fav" && !t.fav) return false;
    if (filter === "failed" && !(t.health?.fail_rate > 0 || t.health?.breaker_open)) return false;
    if (!q) return true;
    return `${t.name} ${t.description || ""} ${t.domain}`.toLowerCase().includes(q);
  });
  const flatMode = !!q || filter !== "all";
  return (
    <div className="page">
      <div className="page-head">
        <h1>能力</h1>
        <p>
          {domainCount || 12} 个工具域 · {coreToolsCount} 个工具
          {packToolsCount ? ` + ${packToolsCount} 个能力包工具` : ""} · 点击工具名可打开测试台直调
        </p>
      </div>
      <div className="ab-tabs" role="tablist" aria-label="能力分区">
        <button role="tab" aria-selected={tab === "tools"} className={`ab-tab ${tab === "tools" ? "ab-tab-on" : ""}`} onClick={() => setTab("tools")}>
          <Icon name="grid" size={15} /> 工具库（{coreToolsCount}{packToolsCount ? ` 工具 + ${packToolsCount} 能力包` : ""}）
        </button>
        <button role="tab" aria-selected={tab === "packs"} className={`ab-tab ${tab === "packs" ? "ab-tab-on" : ""}`} onClick={() => setTab("packs")}>
          <Icon name="package" size={15} /> 能力包
        </button>
        <button role="tab" aria-selected={tab === "perms"} className={`ab-tab ${tab === "perms" ? "ab-tab-on" : ""}`} onClick={() => setTab("perms")}>
          <Icon name="shield" size={15} /> 权限与安全
        </button>
      </div>
      {tab === "tools" && (
        <>
          <div className="tools-bar">
            <input
              className="set-select set-combo tools-search"
              placeholder="搜索工具名 / 描述 / 能力域…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="搜索工具"
            />
            <div className="tools-filters" role="group" aria-label="工具筛选">
              {[
                { id: "all", label: `全部 ${allTools.length}` },
                { id: "fav", label: `收藏 ${favs.size}` },
                { id: "failed", label: "最近失败" },
              ].map((f) => (
                <button
                  key={f.id}
                  className={`ab-tab ${filter === f.id ? "ab-tab-on" : ""}`}
                  aria-pressed={filter === f.id}
                  onClick={() => setFilter(f.id)}
                >{f.label}</button>
              ))}
            </div>
          </div>

          {flatMode ? (
            <div className="tool-flat">
              {filteredTools.length === 0 && (
                <div className="empty-tip tools-empty">
                  <div className="tools-empty-title">
                    {q ? `没有匹配「${query.trim()}」的工具`
                      : filter === "fav" ? "还没有收藏的工具"
                        : filter === "failed" ? "最近没有失败的工具（这是好事）"
                          : "没有匹配的工具"}
                  </div>
                  <div className="tools-empty-hint">
                    {filter === "fav" ? "在工具库里点 ☆ 收藏常用工具，下次就能在这里快速找到。"
                      : filter === "failed" ? "工具调用失败会记录在这里，方便排查。"
                        : "换个关键词，或回到全部工具列表看看。"}
                  </div>
                  <button className="msg-op tools-empty-action"
                    onClick={() => { setQuery(""); setFilter("all"); }}>
                    查看全部 {allTools.length} 个工具
                  </button>
                </div>
              )}
              {filteredTools.map((t) => (
                <div className="tool-flat-row" key={t.name}>
                  <button className="tool-fav" title={t.fav ? "取消收藏" : "收藏"} onClick={() => toggleFav(t.name)}>{t.fav ? "★" : "☆"}</button>
                  <button className="tool-flat-main" onClick={() => setTestTool(t.name)} title="打开测试台">
                    <b>{t.name}</b>
                    <span>{t.domain} · {String(t.description || "").slice(0, 90)}</span>
                  </button>
                  <span className="tool-health">
                    {t.health?.calls ? `${t.health.calls} 次 · 失败 ${Math.round((t.health.fail_rate || 0) * 100)}%` : "未调用"}
                    {t.health?.breaker_open ? <em className="bad">熔断</em> : null}
                  </span>
                  {onAskTool && <button className="pm-op" onClick={() => onAskTool(t.name)}>问 AI</button>}
                  <span className={t.enabled ? "cap-on" : "cap-off"}>{t.enabled ? "开" : "关"}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="domain-grid">
              {list.map((d) => (
                <div
                  key={d.name}
                  className={`domain-card ${open === d.name ? "domain-open" : ""}`}
                  onClick={() => setOpen(open === d.name ? null : d.name)}
                >
                  <div className="domain-head">
                    <span className="domain-icon" style={{ background: d.color ? `${d.color}22` : "var(--brand-soft)" }}>{d.icon || <Icon name="puzzle" size={18} />}</span>
                    <div className="domain-meta">
                      <b>{d.name}</b>
                      <span className="domain-count">{d.count} 项能力</span>
                    </div>
                    {(() => {
                      const tools = d.tools || [];
                      const on = tools.filter((t) => t.enabled).length;
                      return (
                        <span className={`domain-status ${on === tools.length ? "ds-stable" : "ds-muted"}`}>
                          {on === tools.length ? "全部启用" : `${on}/${tools.length} 启用`}
                        </span>
                      );
                    })()}
                  </div>
                  <div className="domain-desc">{domains ? `${(d.tools || []).length} 项 · ${(d.tools || []).slice(0, 3).map((t) => t.name).join(" / ")}${(d.tools || []).length > 3 ? " …" : ""}` : d.desc}</div>
                  {open === d.name && (
                    <div className="domain-actions">
                      {(expanded[d.name] ? (d.tools || []) : (d.tools || []).slice(0, 8)).map((t) => {
                        const h = health[t.name] || {};
                        return (
                          <div
                            className="cap-row cap-clickable"
                            key={t.name}
                            title="打开测试台"
                            onClick={(e) => {
                              e.stopPropagation();
                              setTestTool(t.name);
                            }}
                          >
                            <button className="tool-fav" onClick={(e) => { e.stopPropagation(); toggleFav(t.name); }}>{favs.has(t.name) ? "★" : "☆"}</button>
                            <span className="cap-dot" style={{ background: d.color || "var(--brand)" }} />
                            <span className="cap-name">{t.name}</span>
                            <span className="cap-desc">{String(t.description || "").slice(0, 34)}</span>
                            {h.fail_rate > 0 && <span className="tool-fail">{Math.round(h.fail_rate * 100)}%</span>}
                            <span className={t.enabled ? "cap-on" : "cap-off"}>{t.enabled ? "开" : "关"}</span>
                          </div>
                        );
                      })}
                      {(d.tools || []).length > 8 && (
                        <button
                          className="ctx-action"
                          onClick={(e) => {
                            e.stopPropagation();
                            setExpanded((prev) => ({ ...prev, [d.name]: !prev[d.name] }));
                          }}
                        >
                          {expanded[d.name] ? "收起" : `查看全部 ${d.count} 项 →`}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </>
      )}
      {tab === "packs" && <CapabilitiesPage embedded />}
      {tab === "perms" && (
        <div className="set-card perm-summary-card">
          <div className="svc-title" style={{ marginTop: 0 }}>权限与安全已统一收口到「设置」</div>
          <p className="perm-note" style={{ margin: "8px 0 14px", lineHeight: 1.7 }}>
            黑名单（禁目录 / 禁命令 / 禁网络）、审批动作与「谨慎模式」（任务模式下高危工具执行前逐项确认）
            统一在 设置 → 高级模式 → 安全、权限与通知 中管理，此处不再重复维护一份配置，避免两处不一致。
          </p>
          <button className="confirm-btn confirm-primary" onClick={() => onGoSecurity?.()}>
            打开安全、权限与通知设置 →
          </button>
        </div>
      )}
      {testTool && <ToolTest name={testTool} onClose={() => setTestTool(null)} />}
      {err && <div className="empty-tip is-err">{err}</div>}
    </div>
  );
}

// ── 知识库 RAG（记忆与知识页）：文档建索引 → 语义问答带引用源 ──
function KnowledgeBaseBlock() {
  const [kb, setKb] = React.useState(null);
  const [kquery, setKquery] = React.useState("");
  const [khits, setKhits] = React.useState(null);
  const [kerr, setKerr] = React.useState("");
  const [kberr, setKberr] = React.useState("");
  const [kbusy, setKbusy] = React.useState(false);
  const [kopen, setKopen] = React.useState(false);
  React.useEffect(() => { api.getKnowledge().then((d) => d && setKb(d)).catch(() => setKberr("知识库状态读取失败（后端未连接）")); }, []);
  const doSearch = async () => {
    if (!kquery.trim() || kbusy) return;
    setKerr("");
    setKbusy(true);
    try {
      const d = await api.searchKnowledge(kquery, 5).catch(() => null);
      if (!d) {
        setKerr("检索失败：后端未响应");
        setKhits(null);
        return;
      }
      const hits = Array.isArray(d.hits) ? d.hits : [];
      setKhits(hits);
      if (hits.length === 0) setKerr("知识库未命中相关内容（可先建立索引）");
    } catch (e) {
      setKerr((e && e.message) || "检索失败");
      setKhits(null);
    } finally {
      setKbusy(false);
    }
  };
  return (
    <div className={`acc-item ${kopen ? "open" : ""}`}>
      <button className="acc-head" aria-expanded={kopen} onClick={() => setKopen(!kopen)}>
        <span className="acc-arrow">▸</span>
        <Icon name="book-open" size={14} /> 知识库 RAG（带引用源）
        <span className="acc-desc">{kb && kb.indexed ? `已索引 ${(kb.files || []).length} 个文件` : "文档语义检索"}</span>
      </button>
      {kopen && (
        <div className="acc-body">
          <div className="empty-tip" style={{ marginBottom: 6 }}>
            {kberr
              ? `状态读取失败：${kberr}`
              : `已建立索引：${kb ? (kb.indexed ? ` ${(kb.files || []).length} 个文件` : "未建立") : "查询中…"}`}
            {kb && kb.files && kb.files.length > 0 && <span style={{ opacity: .6 }}>（{kb.files.slice(0, 3).join(" · ")}…）</span>}
          </div>
          <div style={{ display: "flex", gap: 6, marginBottom: 8 }}>
            <input className="set-select set-combo" placeholder="输入问题，如「我们服务器的部署步骤」" value={kquery}
              onChange={(e) => setKquery(e.target.value)} onKeyDown={(e) => e.key === "Enter" && doSearch()} />
            <button className="confirm-btn confirm-primary" onClick={doSearch} disabled={kbusy}>
              {kbusy ? "检索中…" : <><Icon name="search" size={13} /> 检索</>}
            </button>
          </div>
          {kerr && <div className="empty-tip is-err">{kerr}</div>}
          {khits && khits.length > 0 && (
            <div className="mem-list">
              {khits.map((h, i) => (
                <div className="mem-card mem-card-lg" key={i}>
                  <div className="mem-card-head">
                    <span className="mem-id">{h.path ? String(h.path).split(/[\\/]/).pop() : "命中"}</span>
                    <span className="mem-tag">相似度 {h.score}</span>
                    {h.path && <span className="mem-time" style={{ maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", fontSize: "var(--fs-2xs)" }} title={h.path}>{h.path}</span>}
                  </div>
                  <div className="mem-text">{h.snippet || h.text}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// 设置页已独立为 SettingsPage.jsx（分类 tabs + 简单/高级模式 + 外部服务）
export { default as SettingsPage } from "./SettingsPage.jsx";

// 工作台已拆分为独立模块（WorkbenchPage.jsx），保留原导出路径供 App 懒加载。
export { WorkbenchPage } from "./WorkbenchPage.jsx";
