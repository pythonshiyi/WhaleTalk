import React from "react";
import * as api from "../api.js";
import { silentWarn } from "../quiet.js";
import { Icon } from "./icons.jsx";

// ── 首次启动向导 ─────────────────────────────────────────
// 第 1 步「安装组件」（全自动，无需用户选择/点击；失败项可重试）。
// 第 2 步「配置模型 API Key」：粘贴 Key → 真实最小请求验证 → 通过后才加密保存；
//          已有可用 Key 可直接继续；也可「稍后配置」跳过。
// 第 3 步「准备就绪」：点示例填入输入框（或直接开始），进入主界面。
// 核心安装有失败项时不自动进入，列出清单可重试，确保"装完才进程序"。
const READY_SAMPLES = [
  "用一句话介绍你自己，并告诉我你能帮我做什么",
  "帮我写一首关于海的短诗",
  "列出当前工作目录里的文件，用 Markdown 表格展示",
];

export default function FirstRunPage({ onDone }) {
  const [data, setData] = React.useState(null);       // {first_run, deps:{core,heavy,install}}
  const [err, setErr] = React.useState("");
  const [phase, setPhase] = React.useState("loading"); // loading | installing | done
  const [prog, setProg] = React.useState({ done: 0, total: 0, current: "" });
  const [logs, setLogs] = React.useState([]);
  const [failed, setFailed] = React.useState([]);       // 失败显示名
  const [failedKeys, setFailedKeys] = React.useState([]); // 失败 key（重试用）
  const [autoErr, setAutoErr] = React.useState("");

  const [step, setStep] = React.useState("install");   // install | key | ready
  const [cfgKey, setCfgKey] = React.useState(null);    // {has_key, key_hint} | null=读取中
  const [editingKey, setEditingKey] = React.useState(false);
  const [keyInput, setKeyInput] = React.useState("");
  const [showKey, setShowKey] = React.useState(false);
  const [keyBusy, setKeyBusy] = React.useState(false);
  const [keyErr, setKeyErr] = React.useState("");
  const [keyInfo, setKeyInfo] = React.useState(null);  // {model, latency_ms}（本次验证结果）
  // 首启向导也支持第三方网关 / 本地 Ollama（可选折叠区；默认仍走 DeepSeek 官方）
  const [gwOpen, setGwOpen] = React.useState(false);
  const [gwBase, setGwBase] = React.useState("");
  const [gwModel, setGwModel] = React.useState("");
  const gwBaseTrim = gwBase.trim();
  const isLocalGw = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(gwBaseTrim);
  // 就绪页：使用场景偏好（直接套用配置）+ 从备份恢复（换机/重装场景）
  const [readyPreset, setReadyPreset] = React.useState("");
  const [backups, setBackups] = React.useState([]);
  const [restoreAsk, setRestoreAsk] = React.useState(false);

  // prompt 仅接受字符串：兼容既有 onClick={finish} 传入事件对象的写法
  const finish = React.useCallback(async (prompt) => {
    const p = typeof prompt === "string" ? prompt : "";
    setAutoErr("");
    try {
      await api.completeFirstRun();
    } catch (e) {
      setAutoErr("⚠ 未能记录首次完成状态（" + e.message + "），请点击下方按钮重试。");
      return;
    }
    onDone(p || undefined);
  }, [onDone]);

  // 核心组件自动安装（调用即开始，不做选择）
  const startInstall = React.useCallback(
    async (keys) => {
      if (!keys || !keys.length) {
        setPhase("done");
        setStep("key"); // 组件已就绪 → 进入 API Key 步骤
        return;
      }
      setPhase("installing");
      setLogs([]);
      setFailed([]);
      setFailedKeys([]);
      setAutoErr("");
      setProg({ done: 0, total: keys.length, current: "" });
      try {
        await api.installMany(keys, {
          onBatchStart: (ev) => setProg({ done: 0, total: ev.total || keys.length, current: "" }),
          onItemStart: (ev) => setProg((p) => ({ ...p, current: ev.label || "" })),
          onLine: (msg) => setLogs((l) => [...l.slice(-60), msg]),
          onItemDone: (ev) => {
            setProg((p) => ({ ...p, done: p.done + 1 }));
            if (!ev.ok) {
              setFailed((f) => [...f, ev.label]);
              setFailedKeys((k) => [...k, ev.key || ev.label]);
            }
          },
          onBatchDone: (ev) => {
            const fl = ev.failed || [];
            setFailed(fl);
            // 同步 failedKeys：若本次未逐项上报失败（仅 batch_done 汇总），
            // 用汇总清单兜底，保证「重试失败项」拿得到 keys 而非空数组
            setFailedKeys((k) => {
              const merged = [...k, ...fl.filter((f) => !k.includes(f))];
              return merged;
            });
            setPhase("done");
            if (fl.length) {
              // 核心有失败：不自动进入（确保装完才进），展示清单供重试/确认
            } else {
              setStep("key"); // 全部成功 → 配置 API Key
            }
          },
          onError: (msg) => {
            setLogs((l) => [...l.slice(-60), "" + msg]);
            setPhase("done");
            finish(); // 安装中断：尝试标记完成并进入（失败可重试）
          },
        });
      } catch (e) {
        setLogs((l) => [...l.slice(-60), "安装中断：" + e.message]);
        setPhase("done");
        finish();
      }
    },
    [finish]
  );

  React.useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const d = await api.getFirstRun();
        if (!alive) return;
        setData(d.deps || {});
        // 核心缺失项全部自动安装（零操作）
        const miss = (d.deps?.core || []).filter((c) => !c.ok).map((c) => c.key);
        if (miss.length) {
          // 让界面先渲染一次再自动开装
          setTimeout(() => {
            if (alive) startInstall(miss);
          }, 300);
        } else {
          setPhase("done");
          setStep("key");
        }
      } catch (e) {
        if (alive) setErr("无法读取依赖状态：" + e.message);
      }
    })();
    return () => {
      alive = false;
    };
  }, [startInstall]);

  // 进入 Key 步骤时读取当前是否已有 Key（重装/已有配置时无需重复填写）
  React.useEffect(() => {
    if (step !== "key") return undefined;
    let alive = true;
    (async () => {
      try {
        const c = await api.getConfig();
        if (alive) setCfgKey({ has_key: !!(c && c.has_key), key_hint: (c && c.key_hint) || "" });
      } catch (e) {
        silentWarn(e, "FirstRunPage");
        if (alive) setCfgKey({ has_key: false, key_hint: "" });
      }
    })();
    return () => {
      alive = false;
    };
  }, [step]);

  const submitKey = async () => {
    const k = keyInput.trim();
    const useGw = gwOpen && !!gwBaseTrim;
    const baseUrl = useGw ? gwBaseTrim : "";
    const model = useGw ? gwModel.trim() : "";
    if (!k && !(useGw && isLocalGw)) {
      setKeyErr(useGw ? "请粘贴 API Key（本地 Ollama 可留空）" : "请先粘贴 API Key");
      return;
    }
    setKeyBusy(true);
    setKeyErr("");
    try {
      const r = await api.testLlm(k, { baseUrl, model });
      if (r && r.ok) {
        setKeyInfo({
          model: r.model || "",
          latency_ms: Number(r.latency_ms) || 0,
          base_url: r.base_url || "",
        });
        setKeyInput("");
        setEditingKey(false);
        setStep("ready");
      } else {
        setKeyErr((r && r.error) || "验证失败——请检查 API Key 与网络后重试");
      }
    } catch (e) {
      setKeyErr("验证请求失败：" + (e && e.message ? e.message : "后端未响应"));
    } finally {
      setKeyBusy(false);
    }
  };

  const coreMiss = (data?.core || []).filter((c) => !c.ok);

  // 就绪步骤：读取历史备份列表（用于「从备份恢复」入口）
  React.useEffect(() => {
    if (step !== "ready") return undefined;
    let alive = true;
    api.listBackups().then((d) => { if (alive) setBackups((d && d.backups) || []); }).catch(() => {});
    return () => { alive = false; };
  }, [step]);

  const applyReadyPreset = async (p) => {
    try {
      const d = await api.saveConfig(p.cfg).catch(() => null);
      if (d && d.ok) setReadyPreset(p.id);
    } catch (e) { silentWarn(e, "FirstRunPage"); }
  };
  const restoreLatestBackup = async () => {
    const b = backups[0];
    if (!b || !b.name) return;
    if (!restoreAsk) { setRestoreAsk(true); return; }
    try {
      await api.restoreBackup(b.name, "data");
      setAutoErr("已从备份恢复数据与配置，正在刷新…");
      setTimeout(() => { try { window.location.reload(); } catch (e) { /* ignore */ } }, 900);
    } catch (e) {
      setAutoErr("恢复失败：" + ((e && e.message) || "未知错误"));
    }
  };
  const coreOk = (data?.core || []).filter((c) => c.ok);
  const heavy = data?.heavy || [];
  const hasSavedKey = !!(cfgKey && cfgKey.has_key);
  const readyOk = !!(keyInfo || hasSavedKey);

  // 样式
  const card = {
    width: "min(720px, 92vw)",
    maxHeight: "88vh",
    overflowY: "auto",
    background: "var(--bg-2)",
    border: "1px solid var(--border)",
    borderRadius: 20,
    boxShadow: "var(--shadow-3)",
    padding: "28px 32px",
  };
  const sub = { margin: "8px 0 20px", fontSize: "var(--fs-sm)", color: "var(--text-2)", lineHeight: 1.6 };
  const groupTitle = { fontSize: "var(--fs-sm)", fontWeight: 700, color: "var(--text-1)", marginBottom: 8, display: "flex", alignItems: "center", gap: 6 };
  const item = { display: "flex", alignItems: "flex-start", gap: 10, padding: "9px 12px", borderRadius: 10, background: "var(--bg-1)", border: "1px solid var(--border)", marginBottom: 6 };
  const itemLabel = { fontSize: "var(--fs-sm)", fontWeight: 600, color: "var(--text-1)" };
  const itemDesc = { fontSize: "var(--fs-xs)", color: "var(--text-2)", marginTop: 2, lineHeight: 1.5 };
  const chip = (color) => ({ fontSize: "var(--fs-3xs)", padding: "1px 8px", borderRadius: "var(--r-full)", background: "var(--bg-3)", color: "var(--text-2)", marginLeft: 8, whiteSpace: "nowrap" });
  const chipOk = { ...chip(), background: "var(--ok-soft)", color: "var(--ok-text)" };
  const noticeBox = (ok) => ({
    padding: "10px 14px",
    borderRadius: 10,
    background: ok ? "var(--ok-soft)" : "var(--warn-soft)",
    color: ok ? "var(--ok-text)" : "var(--warn-text)",
    fontSize: "var(--fs-sm)",
    lineHeight: 1.6,
    marginBottom: 12,
  });
  const stepSub = step === "install"
    ? (data ? "第 1 步 / 2 · 首次启动自动安装核心组件，完成后配置模型 Key。" : "正在初始化…")
    : step === "key"
      ? "第 2 步 / 2 · 配置模型 API Key（加密保存在本机，仅发一次最小验证请求）"
      : "一切就绪 · 选一个示例填入输入框，或直接开始使用。";

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 1000,
        background: "var(--bg-0)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 16,
      }}
    >
      <div style={card}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span style={{ fontSize: 30 }}>鲸</span>
          <div style={{ flex: 1 }}>
            <h1 style={{ margin: 0, fontSize: 22, fontWeight: 700, color: "var(--text-1)" }}>欢迎使用鲸语</h1>
            <p style={{ ...sub, margin: "2px 0 0", fontSize: "var(--fs-xs)" }}>{stepSub}</p>
          </div>
          {step === "install" && (
            <button
              className="confirm-btn"
              style={{ fontSize: "var(--fs-xs)", padding: "4px 12px" }}
              onClick={finish}
              disabled={phase === "installing"}
            >
              跳过，直接进入
            </button>
          )}
        </div>

        {err && (
          <div style={{ padding: "10px 14px", borderRadius: 10, background: "var(--danger-soft)", color: "var(--danger-text)", fontSize: "var(--fs-sm)", marginBottom: 16 }}>
            {err}
          </div>
        )}

        {step === "install" && data && (
          <>
            {/* 核心组件区 */}
            <div style={{ marginBottom: 18 }}>
              <div style={groupTitle}>
                核心组件
                {phase === "installing" && (
                  <span style={chip()}>自动安装中（{prog.done}/{prog.total}）…</span>
                )}
                {phase === "done" && failed.length === 0 && <span style={chipOk}>✓ 全部就绪</span>}
                {phase === "done" && failed.length > 0 && <span style={{ ...chip(), background: "var(--danger-soft)", color: "var(--danger-text)" }}>⚠ {failed.length} 项失败</span>}
              </div>

              {/* 进度区 */}
              {phase === "installing" && (
                <div style={{ padding: "12px 14px", borderRadius: 12, background: "var(--bg-1)", border: "1px solid var(--border)", marginBottom: 10 }}>
                  <div style={{ fontSize: "var(--fs-sm)", fontWeight: 600, color: "var(--text-1)", marginBottom: 6 }}>
                    {prog.current ? `正在安装：${prog.current}` : "准备安装…"}
                  </div>
                  <div style={{ height: 8, borderRadius: 4, background: "var(--bg-3)", overflow: "hidden" }}>
                    <div
                      style={{
                        height: "100%",
                        width: `${prog.total ? Math.round((prog.done / prog.total) * 100) : 0}%`,
                        background: "linear-gradient(90deg, var(--brand), var(--brand-strong))",
                        transition: "width .3s",
                      }}
                    />
                  </div>
                  <div
                    style={{
                      marginTop: 8,
                      maxHeight: 150,
                      overflowY: "auto",
                      fontFamily: "var(--font-mono)",
                      fontSize: "var(--fs-2xs)",
                      color: "var(--text-2)",
                      whiteSpace: "pre-wrap",
                      lineHeight: 1.5,
                    }}
                  >
                    {logs.join("\n")}
                  </div>
                </div>
              )}

              {phase === "done" && failed.length === 0 && (
                <div style={{ padding: "10px 14px", borderRadius: 10, background: "var(--ok-soft)", color: "var(--ok-text)", fontSize: "var(--fs-sm)", marginBottom: 10 }}>
                  核心组件全部就绪
                </div>
              )}
              {phase === "done" && failed.length > 0 && (
                <div style={{ padding: "10px 14px", borderRadius: 10, background: "var(--warn-soft)", color: "var(--warn-text)", fontSize: "var(--fs-sm)", marginBottom: 10 }}>
                  ⚠ 以下核心组件安装失败：<b>{failed.join("、")}</b>。可重试失败项，或稍后在「设置 → 常规组件」重试。
                </div>
              )}
              {autoErr && (
                <div style={{ padding: "10px 14px", borderRadius: 10, background: "var(--danger-soft)", color: "var(--danger-text)", fontSize: "var(--fs-sm)", marginBottom: 10 }}>
                  {autoErr}
                </div>
              )}

              {/* 已就绪清单（折叠展示） */}
              {phase !== "installing" && (
                <div style={{ fontSize: "var(--fs-2xs)", color: "var(--text-3)" }}>
                  {coreOk.length > 0 && <div style={{ marginBottom: 4 }}>✓ 已就绪 {coreOk.length} 项：{coreOk.map((c) => c.label).join("、")}</div>}
                  {coreMiss.length > 0 && <div>待安装 {coreMiss.length} 项（自动安装中）</div>}
                </div>
              )}
            </div>

            {/* 可选能力（只读展示，进入后到设置中心安装） */}
            <div>
              <div style={groupTitle}>可选能力（进入后可在「设置 → 可选能力」按需安装）</div>
              {heavy.map((h) => (
                <div key={h.key} style={{ ...item, cursor: "default" }}>
                  <div style={{ flex: 1 }}>
                    <span style={itemLabel}>{h.label}</span>
                    {h.ok ? <span style={chipOk}>✓ 已启用</span> : <span style={chip()}>未安装</span>}
                    <div style={itemDesc}>{h.desc}</div>
                  </div>
                </div>
              ))}
            </div>

            {/* 底部操作 */}
            <div style={{ display: "flex", gap: 10, justifyContent: "flex-end", marginTop: 18 }}>
              {phase === "installing" && (
                <button className="confirm-btn" disabled>
                  自动安装中，完成后继续…
                </button>
              )}
              {phase === "done" && failed.length > 0 && (
                <>
                  <button className="confirm-btn" onClick={finish}>
                    仍要进入
                  </button>
                  <button
                    className="confirm-btn confirm-primary"
                    onClick={() => startInstall(failedKeys)}
                  >
                    ↻ 重试失败项（{failed.length}）
                  </button>
                </>
              )}
            </div>

            {/* 默认自由说明：任务模式 = 无限权限，黑名单主导（默认空 = 0 限制），可随时切换 */}
            {phase === "done" && (
              <div style={{ marginTop: 14, padding: "10px 14px", borderRadius: 10, background: "var(--bg-1)", border: "1px solid var(--border)", fontSize: "var(--fs-xs)", color: "var(--text-2)", lineHeight: 1.6 }}>
                <Icon name="sparkles" size={13} /> <b style={{ color: "var(--text-1)" }}>默认任务模式（法无禁止皆可为）</b>：AI 拥有完整行动能力，
                黑名单为唯一限制来源（默认空 = 零限制）。你可在「权限」页添加黑名单 / 审批清单
                （均带一键开关），或随时切换「对话模式」收紧权限。
              </div>
            )}
          </>
        )}

        {step === "key" && (
          <div style={{ marginTop: 14 }}>
            <div style={groupTitle}>模型 API Key</div>
            <div style={{ ...sub, margin: "4px 0 14px" }}>
              鲸语默认使用 DeepSeek V4.1 Flash（<code>deepseek-flash</code>，原生多模态），也可在设置中切换 DeepSeek V4 Pro（<code>deepseek-v4-pro</code>，纯文本）。
              还没有 Key？到{" "}
              <a
                href="https://platform.deepseek.com"
                target="_blank"
                rel="noopener noreferrer"
                style={{ color: "var(--brand-strong)", textDecoration: "underline" }}
              >
                platform.deepseek.com
              </a>
              {" "}注册并创建一个 API Key，粘贴到下面。点「验证并继续」会发一次最小的真实请求，
              通过后才保存（验证失败不会覆盖已有的 Key）。
            </div>

            {cfgKey === null ? (
              <div style={{ fontSize: "var(--fs-sm)", color: "var(--text-3)" }}>正在读取当前配置…</div>
            ) : hasSavedKey && !editingKey ? (
              <div>
                <div style={noticeBox(true)}>
                  已配置 API Key{cfgKey.key_hint ? `（${cfgKey.key_hint}）` : ""}——可以直接继续。
                </div>
                <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                  <button className="confirm-btn confirm-primary" onClick={() => setStep("ready")}>
                    继续 →
                  </button>
                  <button
                    className="confirm-btn"
                    onClick={() => { setEditingKey(true); setKeyErr(""); }}
                  >
                    更换 API Key
                  </button>
                  <button
                    className="confirm-btn"
                    onClick={() => { setEditingKey(true); setGwOpen(true); setKeyErr(""); }}
                    title="使用 OpenCode Go / Kimi / 本地 Ollama 等 OpenAI 兼容网关"
                  >
                    使用第三方网关 / 本地 Ollama
                  </button>
                </div>
              </div>
            ) : (
              <div>
                <div style={{ marginBottom: 8 }}>
                  <button
                    type="button"
                    className="msg-op"
                    aria-expanded={gwOpen}
                    disabled={keyBusy}
                    onClick={() => { setGwOpen((v) => !v); if (keyErr) setKeyErr(""); }}
                  >
                    {gwOpen ? "▲ 收起第三方网关 / 本地 Ollama 配置" : "使用第三方网关 / 本地 Ollama？点此配置（可选）"}
                  </button>
                </div>
                {gwOpen && (
                  <div style={{ display: "grid", gap: 8, marginBottom: 10, padding: "10px 12px", borderRadius: 10, background: "var(--bg-1)", border: "1px solid var(--border)" }}>
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                      {[
                        { name: "OpenCode Go", base: "https://opencode.ai/zen/go/v1", model: "deepseek-flash" },
                        { name: "Ollama 本地（无需 Key）", base: "http://localhost:11434/v1", model: "qwen2.5" },
                        { name: "Kimi", base: "https://api.moonshot.cn/v1", model: "moonshot-v1-8k" },
                      ].map((g) => (
                        <button
                          key={g.name}
                          type="button"
                          className="ab-tab"
                          disabled={keyBusy}
                          onClick={() => { setGwBase(g.base); setGwModel(g.model); if (keyErr) setKeyErr(""); }}
                        >
                          {g.name}
                        </button>
                      ))}
                    </div>
                    <input
                      className="set-select set-combo"
                      value={gwBase}
                      placeholder="API 网关地址 base_url（如 https://opencode.ai/zen/go/v1 或 http://localhost:11434/v1）"
                      aria-label="API 网关地址"
                      disabled={keyBusy}
                      autoComplete="off"
                      spellCheck={false}
                      onChange={(e) => { setGwBase(e.target.value); if (keyErr) setKeyErr(""); }}
                    />
                    <input
                      className="set-select set-combo"
                      value={gwModel}
                      placeholder="模型名（如 deepseek-flash / qwen2.5）"
                      aria-label="模型名"
                      disabled={keyBusy}
                      autoComplete="off"
                      spellCheck={false}
                      onChange={(e) => { setGwModel(e.target.value); if (keyErr) setKeyErr(""); }}
                    />
                    <span style={{ fontSize: "var(--fs-2xs)", color: "var(--text-3)" }}>
                      验证通过后会把网关地址与模型一并保存；本地 Ollama 的 API Key 可留空。不填写网关时默认使用 DeepSeek 官方端点。
                    </span>
                  </div>
                )}
                <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8 }}>
                  <input
                    className="set-select set-combo"
                    style={{ flex: 1, minWidth: 0, padding: "10px 12px", fontSize: "var(--fs-sm)" }}
                    type={showKey ? "text" : "password"}
                    value={keyInput}
                    placeholder={isLocalGw ? "sk-…（本地 Ollama 可留空）" : "sk-…（粘贴 API Key）"}
                    autoFocus
                    autoComplete="off"
                    spellCheck={false}
                    disabled={keyBusy}
                    aria-label="API Key"
                    data-firstrun="api-key"
                    onChange={(e) => { setKeyInput(e.target.value); if (keyErr) setKeyErr(""); }}
                    onKeyDown={(e) => { if (e.key === "Enter" && !keyBusy) submitKey(); }}
                  />
                  <button
                    type="button"
                    className="confirm-btn"
                    style={{ fontSize: "var(--fs-xs)", padding: "9px 12px" }}
                    onClick={() => setShowKey((v) => !v)}
                    disabled={keyBusy}
                    aria-label={showKey ? "隐藏 API Key" : "显示 API Key"}
                  >
                    {showKey ? "隐藏" : "显示"}
                  </button>
                </div>
                {keyErr && (
                  <div role="alert" style={{ padding: "10px 14px", borderRadius: 10, background: "var(--danger-soft)", color: "var(--danger-text)", fontSize: "var(--fs-sm)", marginBottom: 10, lineHeight: 1.6 }}>
                    {keyErr}
                  </div>
                )}
                {autoErr && (
                  <div role="alert" style={{ padding: "10px 14px", borderRadius: 10, background: "var(--danger-soft)", color: "var(--danger-text)", fontSize: "var(--fs-sm)", marginBottom: 10 }}>
                    {autoErr}
                  </div>
                )}
                <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", marginTop: 12 }}>
                  <button
                    className="confirm-btn confirm-primary"
                    onClick={submitKey}
                    disabled={keyBusy || (!keyInput.trim() && !(gwOpen && gwBaseTrim && isLocalGw))}
                  >
                    {keyBusy ? "正在连接模型网关…" : "验证并继续 →"}
                  </button>
                  {hasSavedKey && (
                    <button
                      className="confirm-btn"
                      onClick={() => { setEditingKey(false); setKeyErr(""); }}
                      disabled={keyBusy}
                    >
                      取消更换
                    </button>
                  )}
                  <button
                    className="msg-op"
                    style={{ marginLeft: "auto" }}
                    onClick={() => finish()}
                    disabled={keyBusy}
                    title="先进入主界面，之后可在「设置 → 模型与网关」填写"
                  >
                    稍后配置，先进入 →
                  </button>
                </div>
              </div>
            )}

            <div style={{ marginTop: 16, padding: "10px 14px", borderRadius: 10, background: "var(--bg-1)", border: "1px solid var(--border)", fontSize: "var(--fs-xs)", color: "var(--text-2)", lineHeight: 1.6 }}>
              API Key 经 Windows DPAPI 加密保存在本机 config.json，不会上传到除模型网关外的任何地方；
              也可以随时在「设置 → 模型与网关」修改。
            </div>
          </div>
        )}

        {step === "ready" && (
          <div style={{ marginTop: 14 }}>
            <div style={noticeBox(readyOk)}>
              {keyInfo
                ? `API Key 已验证并加密保存${keyInfo.model ? ` · ${keyInfo.model}` : ""}${keyInfo.latency_ms ? ` · ${keyInfo.latency_ms} ms` : ""}`
                : hasSavedKey
                  ? `已配置 API Key${cfgKey.key_hint ? `（${cfgKey.key_hint}）` : ""}`
                  : "⚠ 已跳过 API Key 配置——进入后请到「设置 → 模型与网关」填写，否则无法对话。"}
            </div>
            <div style={groupTitle}>使用偏好（可选，点击立即应用）</div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
              {[
                { id: "balanced", name: "均衡", desc: "高思考 · 推荐", cfg: { thinking: "high" } },
                { id: "save", name: "省钱", desc: "低思考 · token 最省", cfg: { thinking: "low" } },
                { id: "power", name: "性能", desc: "最大思考", cfg: { thinking: "max" } },
                { id: "creative", name: "创作", desc: "无思考 · 高温度", cfg: { thinking: "none", custom_temperature: 1.3, custom_top_p: 0.95 } },
              ].map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={`ab-tab ${readyPreset === p.id ? "ab-tab-on" : ""}`}
                  title={p.desc}
                  onClick={() => applyReadyPreset(p)}
                >
                  {p.name}{readyPreset === p.id ? " ✓" : ""}
                </button>
              ))}
            </div>
            <div style={groupTitle}>试试这些（点击后填入输入框，可先修改再发送）</div>
            {READY_SAMPLES.map((s) => (
              <button
                key={s}
                type="button"
                className="set-select set-combo"
                style={{ display: "block", width: "100%", textAlign: "left", padding: "10px 14px", marginBottom: 8, cursor: "pointer", fontSize: "var(--fs-sm)" }}
                onClick={() => finish(s)}
              >
                {s}
              </button>
            ))}
            {backups.length > 0 && (
              <div style={{ marginTop: 12, padding: "10px 14px", borderRadius: 10, background: "var(--bg-1)", border: "1px solid var(--border)", fontSize: "var(--fs-xs)", color: "var(--text-2)", lineHeight: 1.6 }}>
                检测到 {backups.length} 个历史备份（最新：{backups[0].name}）。
                <button
                  type="button"
                  className="msg-op"
                  style={{ marginLeft: 8, color: restoreAsk ? "var(--danger-text)" : undefined }}
                  onClick={restoreLatestBackup}
                >
                  {restoreAsk ? "再次点击确认：恢复会覆盖当前数据与配置" : "从最近备份恢复数据与配置"}
                </button>
              </div>
            )}
            {autoErr && (
              <div role="alert" style={{ padding: "10px 14px", borderRadius: 10, background: "var(--danger-soft)", color: "var(--danger-text)", fontSize: "var(--fs-sm)", marginTop: 10 }}>
                {autoErr}
              </div>
            )}
            <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 16 }}>
              <button className="confirm-btn confirm-primary" onClick={() => finish()}>
                开始使用 →
              </button>
            </div>
            <div style={{ marginTop: 14, padding: "10px 14px", borderRadius: 10, background: "var(--bg-1)", border: "1px solid var(--border)", fontSize: "var(--fs-xs)", color: "var(--text-2)", lineHeight: 1.6 }}>
              <Icon name="sparkles" size={13} /> <b style={{ color: "var(--text-1)" }}>默认任务模式（法无禁止皆可为）</b>：AI 拥有完整行动能力，
              黑名单为唯一限制来源（默认空 = 零限制）。之后可在「权限」页收紧，或切换「对话模式」。
            </div>
          </div>
        )}

        {step === "install" && !data && !err && (
          <div style={{ padding: 40, textAlign: "center", color: "var(--text-3)" }}>
            <div style={{ fontSize: "var(--fs-sm)", marginBottom: 8 }}>正在初始化…</div>
            <div style={{ fontSize: "var(--fs-2xs)" }}>（首次启动需先安装核心组件，请稍候）</div>
          </div>
        )}
      </div>
    </div>
  );
}
