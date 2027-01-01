import React from "react";
import * as api from "../api.js";
import { takePendingPluginCommands } from "../editorBridge.js";
import { onSoftRefresh } from "../softRefresh.js";

/**
 * 插件应用容器：iframe + 鲸语桥（postMessage）。
 *
 * - 每个打开的插件标签始终挂载；active=false 时仅隐藏，不卸载 iframe，保证
 *   切到对话或其它插件时，插件的界面状态/输入/滚动/后台请求完全不中断。
 * - 桥接协议：iframe 内 `/plugin-ui/_whale_bridge.js` 暴露 window.whale，
 *   通过 postMessage 请求宿主执行 chat / ai / tools / config / plugin.invoke。
 *   宿主使用当前登录态调用本机 API，插件不接触全局 token。
 */
export default function PluginAppFrame({ plugin, active, onClose }) {
  const frameRef = React.useRef(null);
  const pluginRef = React.useRef(plugin);
  pluginRef.current = plugin;
  const ui = (plugin && plugin.ui) || {};
  const url = String(ui.url || "");
  const title = String(ui.title || (plugin && plugin.name) || (plugin && plugin.id) || "插件");

  const postInit = React.useCallback(() => {
    const w = frameRef.current && frameRef.current.contentWindow;
    if (!w) return;
    try {
      w.postMessage({
        type: "whale:init",
        pluginId: (pluginRef.current && pluginRef.current.id) || "",
        theme: (typeof document !== "undefined" && document.documentElement.getAttribute("data-theme")) || "",
      }, "*");
      // 补发 iframe 挂载前排队的主机→插件命令（例如主对话「插入到编辑器」）
      const pending = takePendingPluginCommands((pluginRef.current && pluginRef.current.id) || "");
      pending.forEach((item) => {
        try {
          w.postMessage({ type: "whale:command", command: item.command, payload: item.payload || {} }, "*");
        } catch { /* ignore */ }
      });
    } catch { /* target iframe 可能尚未就绪，等待其 whale:ready 重试 */ }
  }, []);

  // 主机 → 插件命令（window CustomEvent → iframe postMessage）
  React.useEffect(() => {
    const onCmd = (ev) => {
      const d = ev && ev.detail;
      if (!d) return;
      const cur = pluginRef.current || {};
      if (String(d.pluginId || "") !== String(cur.id || "")) return;
      const w = frameRef.current && frameRef.current.contentWindow;
      if (!w) return;
      try {
        w.postMessage({ type: "whale:command", command: String(d.command || ""), payload: d.payload || {} }, "*");
      } catch { /* iframe 已关闭 */ }
    };
    window.addEventListener("whaletalk:plugin-command", onCmd);
    return () => window.removeEventListener("whaletalk:plugin-command", onCmd);
  }, []);

  // 后端 → 插件界面事件：轮询 /v1/plugins/ui-events（host.ui.emit / host.event 推送），
  // 以 whale:event 帧转给 iframe；首次 since=-1 只对齐游标，不回放历史。
  const cursorRef = React.useRef(null);
  React.useEffect(() => {
    let alive = true;
    let timer = null;
    const tick = async () => {
      const cur = pluginRef.current || {};
      const pid = String(cur.id || "");
      if (!pid) {
        if (alive) timer = setTimeout(tick, 1200);
        return;
      }
      try {
        const since = cursorRef.current == null ? -1 : cursorRef.current;
        const r = await api.pluginUiEvents(pid, since);
        if (!alive) return;
        const w = frameRef.current && frameRef.current.contentWindow;
        for (const ev of (r && r.events) || []) {
          if (!ev) continue;
          if (w) {
            try {
              w.postMessage({ type: "whale:event", event: String(ev.event || ""), data: ev.data ?? null }, "*");
            } catch { /* iframe 已关闭 */ }
          }
        }
        if (r && r.cursor != null && Number.isFinite(Number(r.cursor))) cursorRef.current = Number(r.cursor);
      } catch { /* 后端暂不可用时下一轮再试 */ }
      if (alive) timer = setTimeout(tick, 800);
    };
    tick();
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, []);

  // 应用内原生刷新：通知插件界面就地刷新数据（不重载 iframe、不丢界面状态/任务轮询）
  React.useEffect(() => onSoftRefresh((d) => {
    const w = frameRef.current && frameRef.current.contentWindow;
    if (!w) return;
    try {
      w.postMessage({ type: "whale:event", event: "host:refresh", data: { ts: (d && d.ts) || Date.now() } }, "*");
    } catch { /* iframe 已关闭 */ }
  }), []);

  // 宿主 → 插件界面事件（window CustomEvent "whaletalk:plugin-event" {pluginId,event,data}）
  React.useEffect(() => {
    const onEvt = (ev) => {
      const d = ev && ev.detail;
      if (!d) return;
      const cur = pluginRef.current || {};
      const target = String(d.pluginId || "");
      if (target && target !== String(cur.id || "")) return;
      const w = frameRef.current && frameRef.current.contentWindow;
      if (!w) return;
      try {
        w.postMessage({ type: "whale:event", event: String(d.event || ""), data: d.data ?? null }, "*");
      } catch { /* iframe 已关闭 */ }
    };
    window.addEventListener("whaletalk:plugin-event", onEvt);
    return () => window.removeEventListener("whaletalk:plugin-event", onEvt);
  }, []);

  React.useEffect(() => {
    const onMessage = async (ev) => {
      const win = frameRef.current && frameRef.current.contentWindow;
      if (!win || ev.source !== win) return;
      const msg = ev.data;
      if (!msg || typeof msg !== "object") return;
      const cur = pluginRef.current || {};
      if (msg.type === "whale:ready") {
        postInit();
        return;
      }
      if (msg.type !== "whale:request") return;
      const id = msg.id;
      const method = String(msg.method || "");
      const params = (msg.params && typeof msg.params === "object") ? msg.params : {};
      const reply = (ok, result, error) => {
        try {
          win.postMessage({ type: "whale:response", id, ok: !!ok, result, error: error ? String(error) : "" }, "*");
        } catch { /* iframe 已关闭 */ }
      };
      try {
        if (params.pluginId && params.pluginId !== cur.id) throw new Error("pluginId 不匹配");
        if (method === "tool.call") {
          const name = String(params.name || "").trim();
          const allowed = (cur.permissions && Array.isArray(cur.permissions.tools)) ? cur.permissions.tools : [];
          if (!name) throw new Error("缺少工具名");
          const allowAll = allowed.includes("*") || allowed.includes("all");
          if (!allowAll && !allowed.includes(name)) throw new Error(`插件未声明工具权限：${name}（可在 permissions.tools 加 "${name}" 或 "*"）`);
          const r = await api.invokeTool(name, params.args && typeof params.args === "object" ? params.args : {});
          reply(true, r && typeof r === "object" && "result" in r ? r.result : r);
          return;
        }
        if (method === "chat.ask") {
          if (cur.permissions && cur.permissions.ai === false) throw new Error("插件未开启 AI/对话权限");
          const prompt = String(params.prompt || "").trim();
          if (!prompt) throw new Error("prompt 不能为空");
          const opts = (params.options && typeof params.options === "object") ? params.options : {};
          const messages = [];
          if (opts.system) messages.push({ role: "system", content: String(opts.system) });
          messages.push({ role: "user", content: prompt });
          const body = { messages, mode: opts.mode || "task" };
          for (const k of ["thinking", "web_search", "quiet_mode", "scenario", "tools_enabled"]) {
            if (opts[k] !== undefined) body[k] = opts[k];
          }
          const r = await api.pluginChat(body);
          if (r && r.error) throw new Error(String(r.error));
          reply(true, String((r && r.content) || ""));
          return;
        }
        if (method === "chat.stream") {
          if (cur.permissions && cur.permissions.ai === false) throw new Error("插件未开启 AI/对话权限");
          const prompt = String(params.prompt || "").trim();
          if (!prompt) throw new Error("prompt 不能为空");
          const opts = (params.options && typeof params.options === "object") ? params.options : {};
          const messages = [];
          if (opts.system) messages.push({ role: "system", content: String(opts.system) });
          messages.push({ role: "user", content: prompt });
          const push = (event, data) => {
            try { win.postMessage({ type: "whale:stream", id, event, data }, "*"); } catch { /* iframe 已关闭 */ }
          };
          let text = "";
          await api.streamChat({
            messages,
            mode: opts.mode || "task",
            thinking: opts.thinking,
            toolsEnabled: opts.tools_enabled,
            web_search: opts.web_search,
            quiet_mode: opts.quiet_mode,
            model: opts.model,
            maxToolRounds: opts.max_tool_rounds != null ? opts.max_tool_rounds : opts.maxToolRounds,
          }, {
            onReasoning: (t) => push("reasoning", String(t || "")),
            onContent: (t) => { const s = String(t || ""); text += s; push("content", s); },
            onTool: (ev) => push("tool", ev),
            onStage: (ev) => push("stage", ev),
            onNotice: (ev) => push("notice", ev),
            onError: (msg) => push("error", String(msg || "")),
          });
          reply(true, text);
          return;
        }
        if (method === "ai.complete") {
          if (cur.permissions && cur.permissions.ai === false) throw new Error("插件未开启 AI/对话权限");
          const opts = (params.options && typeof params.options === "object") ? params.options : {};
          let messages = Array.isArray(params.messages) ? params.messages : null;
          if (!messages) {
            const p = String(params.prompt || params.text || "").trim();
            if (!p) throw new Error("messages 或 prompt 必填");
            messages = [{ role: "user", content: p }];
          }
          const body = { messages };
          for (const k of ["model", "temperature", "max_tokens", "max_completion_tokens", "reasoning_effort"]) {
            if (opts[k] !== undefined) body[k] = opts[k];
          }
          const r = await api.pluginAiComplete(body);
          if (r && r.error) throw new Error(String(r.error.message || r.error));
          const content = r && r.choices && r.choices[0] && r.choices[0].message ? r.choices[0].message.content : "";
          reply(true, String(content || ""));
          return;
        }
        if (method === "config.get") {
          const r = await api.pluginAction({ plugin_id: cur.id, action: "info" });
          reply(true, (r && r.plugin && r.plugin.config) || cur.config || {});
          return;
        }
        if (method === "config.set") {
          const r = await api.pluginAction({ plugin_id: cur.id, action: "config", config: params.config || {} });
          if (r && r.ok === false) throw new Error(String(r.error || "保存配置失败"));
          reply(true, (r && r.config) || {});
          return;
        }
        if (method === "plugin.invoke") {
          const sec = Number(cur && cur.runtime && cur.runtime.timeout) || 120;
          const timeout = Math.max(60000, sec * 1000 + 15000);
          const r = await api.pluginAction({
            plugin_id: cur.id, action: "invoke",
            call_action: params.action || "", args: params.args && typeof params.args === "object" ? params.args : {},
          }, { timeout });
          if (r && r.ok === false) throw new Error(String(r.error || "插件调用失败"));
          reply(true, r ? (r.result === undefined ? "" : r.result) : "");
          return;
        }
        if (method === "jobs.list") {
          const r = await api.pluginAction({ plugin_id: cur.id, action: "jobs", limit: Number(params.limit) || 20 });
          if (r && r.ok === false) throw new Error(String(r.error || "读取任务失败"));
          reply(true, { ok: true, jobs: (r && r.jobs) || [] });
          return;
        }
        if (method === "editor.send_to_chat") {
          // 编辑器插件 → 鲸语主对话：交给 App 切到会话页并在真实会话里发送；完成后返回 {ok:true}
          try {
            window.dispatchEvent(new CustomEvent("whaletalk:editor-to-chat", {
              detail: { ...params, pluginId: cur.id || "" },
            }));
          } catch { /* ignore */ }
          reply(true, { ok: true });
          return;
        }
        if (method === "notify") {
          try {
            window.dispatchEvent(new CustomEvent("whaletalk:plugin-notify", {
              detail: { pluginId: cur.id, text: String(params.text || "") },
            }));
          } catch { /* 通知事件失败不影响桥接响应 */ }
          reply(true, true);
          return;
        }
        throw new Error(`未知桥接方法：${method}`);
      } catch (e) {
        reply(false, null, (e && e.message) || String(e));
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [postInit]);

  if (!url) {
    return (
      <div className="plugin-frame-wrap" style={{ display: active ? "flex" : "none" }} role="tabpanel" aria-label={title}>
        <div className="plugin-frame-empty">该插件未声明可打开的界面（缺少 ui.entry / ui.url）。</div>
      </div>
    );
  }

  return (
    <div
      className="plugin-frame-wrap"
      style={{ display: active ? "flex" : "none" }}
      role="tabpanel"
      aria-label={title}
      data-plugin-id={plugin && plugin.id}
    >
      <iframe
        ref={frameRef}
        className="plugin-frame"
        title={title}
        src={url}
        onLoad={postInit}
        sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-modals allow-downloads"
        allow="clipboard-read; clipboard-write"
      />
    </div>
  );
}
