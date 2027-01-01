import React from "react";
import { getPlugins, installPlugin, pluginAction, exportPlugin, getConfig, saveConfig } from "../api.js";
import { confirmDialog } from "../dialog.js";
import { Icon } from "./icons.jsx";
import { onSoftRefresh } from "../softRefresh.js";

/**
 * 插件页（whaletalk.plugin/1）：独立扩展的安装 / 分享 / 启停 / 调用 / 配置 / 日志。
 * 能力包页管「对话工具声明」，本页管「独立插件」——插件可额外贡献对话工具。
 */

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("读取文件失败"));
    reader.onload = () => {
      try {
        const bytes = new Uint8Array(/** @type {ArrayBuffer} */ (reader.result));
        let binary = "";
        const step = 0x8000;
        for (let i = 0; i < bytes.length; i += step) {
          binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
        }
        resolve(btoa(binary));
      } catch (e) {
        reject(e instanceof Error ? e : new Error(String(e)));
      }
    };
    reader.readAsArrayBuffer(file);
  });
}

function statusText(p) {
  if (!p.valid) return "配置无效";
  if (!p.enabled) return "已停用";
  if (p.status === "running") return "运行中";
  if (p.status === "error") return "异常";
  if (p.status === "ready") return "就绪";
  if (p.status === "declared") return "仅声明";
  return "已停止";
}

function statusColor(p) {
  if (!p.valid || p.status === "error") return "var(--danger-text)";
  if (!p.enabled) return "var(--text-3)";
  if (p.status === "running" || p.status === "ready" || p.status === "declared") return "var(--ok-text, var(--brand-strong))";
  return "var(--text-2)";
}

export default function PluginsPage({ embedded = false, onOpenApp = null, onTogglePin = null, onPluginsLoaded = null }) {
  const [data, setData] = React.useState(null);
  const [err, setErr] = React.useState("");
  const [tip, setTip] = React.useState("");
  const [busy, setBusy] = React.useState("");
  const [openId, setOpenId] = React.useState("");
  const [callAction, setCallAction] = React.useState("");
  const [callArgs, setCallArgs] = React.useState("{}");
  const [callResult, setCallResult] = React.useState("");
  const [configText, setConfigText] = React.useState("{}");
  const [updates, setUpdates] = React.useState({});
  const [indexUrl, setIndexUrl] = React.useState("");
  const [indexKey, setIndexKey] = React.useState("");
  const [showSource, setShowSource] = React.useState(false);
  const fileRef = React.useRef(null);
  const aliveRef = React.useRef(true);

  const load = React.useCallback(async () => {
    try {
      const d = await getPlugins();
      if (!aliveRef.current) return;
      setData(d || null);
      setErr("");
      if (onPluginsLoaded && d && Array.isArray(d.plugins)) onPluginsLoaded(d.plugins);
      if (!d || d.ok === false) setErr((d && d.error) || "插件列表读取失败");
    } catch (e) {
      if (!aliveRef.current) return;
      setErr(String((e && e.message) || e));
    }
  }, []);

  React.useEffect(() => {
    aliveRef.current = true;
    load();
    return () => { aliveRef.current = false; };
  }, [load]);
  React.useEffect(() => onSoftRefresh(() => { load(); }), [load]);

  React.useEffect(() => {
    let alive = true;
    getConfig().then((c) => {
      if (!alive || !c) return;
      setIndexUrl(String(c.plugin_index_url || ""));
      setIndexKey(String(c.plugin_index_public_key || ""));
    }).catch(() => {});
    return () => { alive = false; };
  }, []);

  const flash = (text) => {
    setTip(text);
    setTimeout(() => setTip(""), 2600);
  };

  const plugins = (data && data.plugins) || [];

  const act = async (body, okText) => {
    setBusy(String(body.plugin_id || body.action || "op"));
    setErr("");
    try {
      const timeout = body.action === "invoke" ? 330000 : 60000;
      const r = await pluginAction(body, { timeout });
      if (r && r.ok === false) setErr(String(r.error || "操作失败"));
      else flash(okText || "操作完成");
      await load();
      return r;
    } catch (e) {
      setErr(String((e && e.message) || e));
      return null;
    } finally {
      setBusy("");
      setCallResult("");
    }
  };

  const installFile = async (file) => {
    if (!file) return;
    setBusy("install");
    setErr("");
    try {
      const package_base64 = await fileToBase64(file);
      const r = await installPlugin({ package_base64, overwrite: true, enable: true });
      if (r && r.ok === false) setErr(String(r.error || "安装失败"));
      else flash(`已安装 ${(r && r.plugin && r.plugin.name) || file.name}`);
      await load();
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const togglePin = async (p) => {
    const id = `pin:${p.id}`;
    setBusy(id);
    setErr("");
    try {
      if (onTogglePin) {
        await onTogglePin(p);
      } else {
        const r = await pluginAction({ plugin_id: p.id, action: p.pinned ? "unpin" : "pin" });
        if (!r || r.ok === false) throw new Error((r && r.error) || "固定操作失败");
      }
      flash(p.pinned ? `已取消固定 ${p.name || p.id}` : `已固定到左侧栏：${p.name || p.id}`);
      await load();
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const doExport = async (p) => {
    setBusy(`export:${p.id}`);
    setErr("");
    try {
      const r = await exportPlugin(p.id);
      if (!r || r.ok === false) {
        setErr(String((r && r.error) || "导出失败"));
        return;
      }
      const bin = atob(r.package_base64 || "");
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const blob = new Blob([bytes], { type: "application/octet-stream" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = r.filename || `${p.id}.wtp`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      flash(`已导出 ${r.filename || p.id}（${r.signed ? "已签名" : "未签名"} · sha256 ${String(r.sha256 || "").slice(0, 12)}…）`);
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const checkUpdates = async () => {
    setBusy("check_updates");
    setErr("");
    try {
      const r = await pluginAction({ action: "check_updates" }, { timeout: 30000 });
      if (!r || r.ok === false) {
        setUpdates({});
        setErr(String((r && r.error) || "检查更新失败（可在 config.json 配置 plugin_index_url）"));
        return;
      }
      const map = {};
      for (const u of (r.updates || [])) if (u && u.id) map[u.id] = u;
      setUpdates(map);
      const n = Object.keys(map).length;
      flash(n ? `发现 ${n} 个可用更新` : "所有插件均为最新");
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const saveSource = async () => {
    setBusy("save_source");
    setErr("");
    try {
      const r = await saveConfig({
        plugin_index_url: indexUrl.trim(),
        plugin_index_public_key: indexKey.trim(),
      });
      if (r && r.ok === false) throw new Error(r.error || "保存失败");
      flash("更新源已保存");
    } catch (e) {
      setErr(String((e && e.message) || e));
    } finally {
      setBusy("");
    }
  };

  const updatePlugin = async (p) => {
    const r = await act({ plugin_id: p.id, action: "update" }, `已更新 ${p.name || p.id}`);
    if (r && r.ok) {
      setUpdates((prev) => {
        const next = { ...(prev || {}) };
        delete next[p.id];
        return next;
      });
    }
  };

  const toggleOpen = (p) => {
    if (openId === p.id) {
      setOpenId("");
      return;
    }
    setOpenId(p.id);
    setCallResult("");
    setConfigText(JSON.stringify(p.config || {}, null, 2));
    const first = (p.triggers || []).find((t) => t && t.action);
    setCallAction((first && first.action) || "");
    setCallArgs("{}");
  };

  const runCall = async (p) => {
    let parsed;
    try {
      parsed = JSON.parse(callArgs || "{}");
    } catch (e) {
      setErr(`参数不是合法 JSON：${(e && e.message) || e}`);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setErr("参数必须是 JSON 对象");
      return;
    }
    const r = await act({
      plugin_id: p.id, action: "invoke", call_action: callAction.trim(), args: parsed,
    }, "调用完成");
    if (r && r.ok) {
      setCallResult(typeof r.result === "string" ? r.result : JSON.stringify(r.result, null, 2));
    } else if (r && r.error) {
      setCallResult(String(r.error));
    }
  };

  const saveConfig = async (p) => {
    let parsed;
    try {
      parsed = JSON.parse(configText || "{}");
    } catch (e) {
      setErr(`配置不是合法 JSON：${(e && e.message) || e}`);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setErr("配置必须是 JSON 对象");
      return;
    }
    await act({ plugin_id: p.id, action: "config", config: parsed }, "配置已保存");
  };

  const uninstall = async (p) => {
    const ok = await confirmDialog(
      `卸载插件「${p.name || p.id}」？\n将停止进程、注销其工具贡献并删除插件目录与私有数据。\n私有数据删除前会自动备份到 data/backups/plugin_data/，仍可从备份恢复。`,
      { danger: true, okText: "卸载" },
    );
    if (!ok) return;
    await act({ plugin_id: p.id, action: "uninstall", confirm: true }, `已卸载 ${p.name || p.id}`);
    if (openId === p.id) setOpenId("");
  };

  const card = {
    background: "var(--bg-1)",
    border: "1px solid var(--border)",
    borderRadius: "var(--r-lg)",
    padding: "14px 16px",
    marginBottom: 12,
  };
  const muted = { color: "var(--text-3)", fontSize: "var(--fs-sm)" };
  const rowStyle = {
    borderTop: "1px solid var(--border)",
    padding: "10px 0",
  };
  const opBtn = (disabled) => ({
    opacity: disabled ? 0.5 : 1,
    cursor: disabled ? "not-allowed" : "pointer",
  });

  return (
    <div className={embedded ? "page-embedded" : "page"}>
      {!embedded && (
        <div className="page-head">
          <h2 style={{ fontSize: "var(--fs-lg)", fontWeight: 500, margin: "0 0 4px" }}>插件中心</h2>
          <p style={{ ...muted, margin: "0 0 16px" }}>以鲸语为底座的独立应用：可带自己的界面、后台进程、数据库，并随时在标签中调用鲸语对话、AI 与工具。</p>
        </div>
      )}

      {err && <div style={{ ...card, color: "var(--danger-text)" }}>{err}</div>}

      <div style={card}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8, flexWrap: "wrap" }}>
          <div style={{ fontSize: "var(--fs-md)", fontWeight: 500 }}>
            已安装插件 {plugins.length} 个
            {plugins.length ? ` · 运行中 ${plugins.filter((p) => p.status === "running").length} 个` : ""}
          </div>
          <span style={{ flex: 1 }} />
          <input
            ref={fileRef}
            type="file"
            accept=".wtp,application/zip,application/octet-stream"
            style={{ display: "none" }}
            onChange={(e) => { installFile(e.target.files && e.target.files[0]); e.target.value = ""; }}
          />
          <button type="button" className="pm-op" disabled={!!busy} onClick={() => load()} style={opBtn(!!busy)}>刷新</button>
          <button type="button" className="pm-op" disabled={!!busy} onClick={() => checkUpdates()} style={opBtn(!!busy)}>检查更新</button>
          <button type="button" className="confirm-btn" disabled={!!busy} onClick={() => fileRef.current && fileRef.current.click()} style={opBtn(!!busy)}>
            ＋ 安装插件（.wtp）
          </button>
        </div>
        <div style={{ marginBottom: 8 }}>
          <button type="button" className="pm-op" onClick={() => setShowSource((s) => !s)} style={opBtn(false)}>
            {showSource ? "▾" : "▸"} 更新源设置
          </button>
          {showSource && (
            <div style={{ marginTop: 8, display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              <input
                className="set-select"
                style={{ flex: "1 1 320px", minWidth: 220 }}
                value={indexUrl}
                onChange={(e) => setIndexUrl(e.target.value)}
                placeholder="插件索引地址（留空使用内置默认索引）"
                aria-label="插件索引地址"
              />
              <input
                className="set-select"
                style={{ flex: "1 1 260px", minWidth: 200 }}
                value={indexKey}
                onChange={(e) => setIndexKey(e.target.value)}
                placeholder="索引/包验签公钥（可选，base64 或 PEM）"
                aria-label="插件索引公钥"
              />
              <button type="button" className="pm-op" disabled={!!busy} onClick={() => saveSource()} style={opBtn(!!busy)}>保存更新源</button>
            </div>
          )}
        </div>
        {plugins.length === 0 && (
          <div style={{ ...muted, lineHeight: 1.8 }}>
            还没有安装插件。上传 `.wtp` 分享包即可安装（同 id 自动升级）；也可以直接对鲸语说「帮我做一个 XX 插件（带界面/后端/定时）」，或用命令行：
            <code style={{ marginLeft: 6 }}>python plugin_system.py scaffold my_plugin</code>
          </div>
        )}
        {plugins.map((p) => {
          const open = openId === p.id;
          const running = p.status === "running";
          return (
            <div key={p.id} style={rowStyle}>
              <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <button type="button" className="pm-op" onClick={() => toggleOpen(p)} aria-expanded={open} style={opBtn(false)}>
                  {open ? "▾" : "▸"} {p.name || p.id}
                </button>
                <span style={{ ...muted }}>{p.id} · v{p.version || "?"}{(p.author ? ` · ${p.author}` : "")}</span>
                {p.bundled && <span style={{ ...muted, fontSize: "var(--fs-2xs)", padding: "1px 6px", border: "1px solid var(--border)", borderRadius: 4 }}>自带</span>}
                <span style={{ ...muted, color: statusColor(p), fontWeight: 600 }}>{statusText(p)}</span>
                {p.ui && p.ui.url && <span style={muted}>有界面</span>}
                {p.capabilities && p.capabilities.length > 0 && <span style={muted}>贡献 {p.capabilities.length} 工具</span>}
                {updates[p.id] && (
                  <span style={{ ...muted, color: "var(--brand-strong, var(--ok-text))", fontWeight: 600 }}>
                    可更新 v{updates[p.id].latest}
                  </span>
                )}
                <span style={{ flex: 1 }} />
                {updates[p.id] && (
                  <button type="button" className="confirm-btn confirm-primary" disabled={!!busy} onClick={() => updatePlugin(p)} style={opBtn(!!busy)}>
                    更新到 v{updates[p.id].latest}
                  </button>
                )}
                {p.ui && p.ui.url && (
                  <button
                    type="button"
                    className={`pm-op ${p.pinned ? "pm-op-pinned" : ""}`}
                    disabled={!!busy}
                    onClick={() => togglePin(p)}
                    style={opBtn(!!busy)}
                    title={p.pinned ? "取消固定（从左侧栏移除）" : "固定到左侧栏（位于插件中心下方）"}
                  >
                    <Icon name="pin" size={13} /> {p.pinned ? "取消固定" : "固定到侧栏"}
                  </button>
                )}
                {p.ui && p.ui.url && onOpenApp && p.enabled && p.valid && (
                  <button type="button" className="confirm-btn confirm-primary" disabled={!!busy} onClick={() => onOpenApp(p)} style={opBtn(!!busy)}>打开界面</button>
                )}
                {p.enabled ? (
                  <button type="button" className="pm-op" disabled={!!busy} onClick={() => act({ plugin_id: p.id, action: "disable" }, "已停用插件")} style={opBtn(!!busy)}>停用</button>
                ) : (
                  <button type="button" className="pm-op" disabled={!!busy} onClick={() => act({ plugin_id: p.id, action: "enable" }, "已启用插件")} style={opBtn(!!busy)}>启用</button>
                )}
                {p.enabled && p.runtime && p.runtime.mode === "worker" && (
                  running ? (
                    <button type="button" className="pm-op" disabled={!!busy} onClick={() => act({ plugin_id: p.id, action: "stop" }, "已停止进程")} style={opBtn(!!busy)}>停止</button>
                  ) : (
                    <button type="button" className="pm-op" disabled={!!busy} onClick={() => act({ plugin_id: p.id, action: "start" }, "已启动进程")} style={opBtn(!!busy)}>启动</button>
                  )
                )}
                <button type="button" className="pm-op" disabled={!!busy} onClick={() => act({ plugin_id: p.id, action: "reload" }, "已重载插件")} style={opBtn(!!busy)}>重载</button>
                <button type="button" className="pm-op" disabled={!!busy} onClick={() => doExport(p)} style={opBtn(!!busy)}>导出 .wtp</button>
                {!p.bundled && (
                  <button type="button" className="pm-op pm-op-danger" disabled={!!busy} onClick={() => uninstall(p)} style={opBtn(!!busy)}>卸载</button>
                )}
              </div>
              {p.description && <div style={{ ...muted, marginTop: 4, marginLeft: 28 }}>{p.description}</div>}
              {p.last_error && <div style={{ color: "var(--danger-text)", fontSize: "var(--fs-sm)", marginTop: 4, marginLeft: 28 }}>{p.last_error}</div>}

              {open && (
                <div style={{ marginTop: 10, marginLeft: 16, paddingLeft: 12, borderLeft: "2px solid var(--border)" }}>
                  <div style={{ ...muted, marginBottom: 8 }}>
                    触发：{(p.triggers || []).length ? (p.triggers || []).map((t) => `${t.type}:${t.command || t.id || t.action}${t.cron ? `(${t.cron})` : ""}`).join(" · ") : "无（仅手动调用/工具贡献）"}
                  </div>
                  {p.ui && p.ui.url && (
                    <div style={{ ...muted, marginBottom: 8 }}>
                      界面：{p.ui.title || p.name}（{p.ui.kind === "static" ? "包内静态页面" : "外部网页"}）
                    </div>
                  )}
                  {(p.contributed_tools || []).length > 0 && (
                    <div style={{ ...muted, marginBottom: 8 }}>已注册对话工具：{(p.contributed_tools || []).join(" / ")}</div>
                  )}
                  {(p.webhooks || []).length > 0 && (
                    <div style={{ ...muted, marginBottom: 8 }}>
                      Webhook：{(p.webhooks || []).map((w) => `POST /v1/plugins/webhook/${p.id}/${w.path || w.id}`).join(" · ")}（需 Bearer token）
                    </div>
                  )}

                  {p.runtime && p.runtime.mode !== "none" && (
                    <div style={{ marginBottom: 12 }}>
                      <div style={{ fontSize: "var(--fs-sm)", fontWeight: 600, marginBottom: 6 }}>调用动作</div>
                      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-start" }}>
                        <input
                          className="set-select"
                          style={{ width: 160 }}
                          value={callAction}
                          onChange={(e) => setCallAction(e.target.value)}
                          placeholder="动作名，如 hello"
                          aria-label="调用动作名"
                        />
                        <textarea
                          className="set-select"
                          rows={2}
                          style={{ flex: 1, minWidth: 180, fontFamily: "monospace" }}
                          value={callArgs}
                          onChange={(e) => setCallArgs(e.target.value)}
                          placeholder='参数 JSON，如 {"text":"hi"}'
                          aria-label="调用参数 JSON"
                        />
                        <button type="button" className="confirm-btn confirm-primary" disabled={!!busy} onClick={() => runCall(p)} style={opBtn(!!busy)}>调用</button>
                      </div>
                      {callResult && (
                        <pre style={{ background: "var(--bg-2)", border: "1px solid var(--border)", borderRadius: 8, padding: 10, marginTop: 8, whiteSpace: "pre-wrap", wordBreak: "break-word", maxHeight: 220, overflow: "auto", fontSize: "var(--fs-sm)" }}>
                          {callResult}
                        </pre>
                      )}
                    </div>
                  )}

                  {(p.jobs || []).length > 0 && (
                    <div style={{ marginBottom: 12 }}>
                      <div style={{ fontSize: "var(--fs-sm)", fontWeight: 600, marginBottom: 6 }}>后台任务（宿主托管）</div>
                      {(p.jobs || []).slice(0, 6).map((j) => (
                        <div key={j.id} style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 4 }}>
                          <span style={{ ...muted }}>
                            {j.kind || "task"} · {j.status || (j.running ? "running" : "")}
                            {j.progress != null && j.total != null ? ` · ${j.progress}/${j.total}` : ""}
                            {j.message ? ` · ${j.message}` : ""}
                            {j.error && !j.running ? ` · ${String(j.error).slice(0, 60)}` : ""}
                          </span>
                          <span style={{ flex: 1 }} />
                          {j.running && (
                            <button type="button" className="pm-op" disabled={!!busy} onClick={() => act({ plugin_id: p.id, action: "cancel_job", job_id: j.id }, "已请求取消任务")} style={opBtn(!!busy)}>取消</button>
                          )}
                          {!j.running && j.resumable && (
                            <button type="button" className="pm-op" disabled={!!busy} onClick={() => act({ plugin_id: p.id, action: "resume_job", job_id: j.id }, "已发起恢复")} style={opBtn(!!busy)}>恢复</button>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  {p.config_schema && (
                    <div style={{ marginBottom: 12 }}>
                      <div style={{ fontSize: "var(--fs-sm)", fontWeight: 600, marginBottom: 6 }}>配置（JSON，保存后自动重载进程）</div>
                      <textarea
                        className="set-select"
                        rows={4}
                        style={{ width: "100%", fontFamily: "monospace" }}
                        value={configText}
                        onChange={(e) => setConfigText(e.target.value)}
                        aria-label="插件配置 JSON"
                      />
                      <button type="button" className="pm-op" disabled={!!busy} onClick={() => saveConfig(p)} style={{ ...opBtn(!!busy), marginTop: 6 }}>保存配置</button>
                    </div>
                  )}

                  <div>
                    <div style={{ fontSize: "var(--fs-sm)", fontWeight: 600, marginBottom: 6 }}>最近日志</div>
                    <pre style={{ background: "var(--bg-2)", border: "1px solid var(--border)", borderRadius: 8, padding: 10, margin: 0, whiteSpace: "pre-wrap", wordBreak: "break-word", maxHeight: 180, overflow: "auto", fontSize: "var(--fs-xs, 12px)" }}>
                      {(p.logs || []).length ? (p.logs || []).join("\n") : "暂无日志"}
                    </pre>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>

      <p style={{ ...muted, margin: "4px 0 0", lineHeight: 1.7 }}>
        插件协议 <code>whaletalk.plugin/1</code>：manifest（plugin.json）+ 独立子进程入口 + 可选独立界面（<code>ui.entry</code> 静态页或 <code>ui.url</code> 网页应用）；
        在「插件中心」点击「打开界面」后，插件会作为独立标签常驻，切换不打断对话与其它插件。也可以直接在对话里许愿：「帮我做一个 XX 插件」由 AI 生成并安装。开发见 <code>docs/插件系统.md</code>。
      </p>
      {tip && <div className="set-saved-tip">{tip}</div>}
    </div>
  );
}
