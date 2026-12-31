"""plugin UI hosting: static UI file serving + bridge JS.

Extracted from plugin_system.py; keeps BRIDGE_JS/_UI_MIME/bridge_script/read_ui_file
re-exported from the facade.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger("whaletalk.plugins")


_UI_MIME = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8", ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".ico": "image/x-icon",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8", ".md": "text/markdown; charset=utf-8",
    ".wasm": "application/wasm", ".map": "application/json",
}

_BRIDGE_SCRIPT_TAG = '<script src="/plugin-ui/_whale_bridge.js"></script>'

BRIDGE_JS = r"""/* 鲸语插件 UI 桥（由宿主在 /plugin-ui/_whale_bridge.js 提供；不依赖任何构建工具） */
(function () {
  if (window.whale && window.whale.__ob) return;
  var pending = {};
  var seq = 0;
  var listeners = {};
  var initResolve;
  var initPromise = new Promise(function (r) { initResolve = r; });

  window.addEventListener("message", function (ev) {
    var msg = ev && ev.data;
    if (!msg || typeof msg !== "object") return;
    if (msg.type === "whale:init") {
      if (initResolve) { initResolve(msg); initResolve = null; }
      return;
    }
    if (msg.type === "whale:stream" && msg.id != null && pending[msg.id]) {
      var sp = pending[msg.id];
      if (typeof sp.onStream === "function") {
        try { sp.onStream(msg.event, msg.data); } catch (e) { /* 回调异常不影响流 */ }
      }
      return;
    }
    if (msg.type === "whale:event") {
      var arr = listeners[msg.event] || [];
      arr.slice().forEach(function (cb) {
        try { cb(msg.data); } catch (e) { /* 单个监听器异常不影响其他监听器 */ }
      });
      return;
    }
    if (msg.type === "whale:response" && msg.id != null && pending[msg.id]) {
      var p = pending[msg.id];
      delete pending[msg.id];
      if (msg.ok) p.resolve(msg.result); else p.reject(new Error(msg.error || "鲸语桥调用失败"));
    }
  });

  function call(method, params) {
    return initPromise.then(function (init) {
      return new Promise(function (resolve, reject) {
        var id = ++seq;
        pending[id] = { resolve: resolve, reject: reject };
        window.parent.postMessage({
          type: "whale:request", id: id, pluginId: init.pluginId || "", method: method, params: params || {}
        }, "*");
      });
    });
  }

  function streamCall(method, params, onStream) {
    return initPromise.then(function (init) {
      return new Promise(function (resolve, reject) {
        var id = ++seq;
        pending[id] = { resolve: resolve, reject: reject, onStream: onStream };
        window.parent.postMessage({
          type: "whale:request", id: id, pluginId: init.pluginId || "", method: method, params: params || {}
        }, "*");
      });
    });
  }

  function parseMaybe(v) {
    if (typeof v === "string") {
      try { return JSON.parse(v); } catch (e) { return v; }
    }
    return v;
  }

  function callJob(action, params) {
    return call("plugin.invoke", { action: action, args: params || {} }).then(parseMaybe);
  }

  function on(type, cb) {
    var t = String(type || "");
    if (!t || typeof cb !== "function") return function () {};
    (listeners[t] = listeners[t] || []).push(cb);
    return function () { off(t, cb); };
  }

  function off(type, cb) {
    var arr = listeners[String(type || "")];
    if (!arr) return;
    var i = arr.indexOf(cb);
    if (i >= 0) arr.splice(i, 1);
  }

  var api = {
    __ob: true,
    ready: initPromise.then(function (i) { return { pluginId: i.pluginId, theme: i.theme || "" }; }),
    call: call,
    on: on,
    off: off,
    chat: {
      ask: function (prompt, options) { return call("chat.ask", { prompt: String(prompt || ""), options: options || {} }); },
      stream: function (prompt, options, handlers) {
        var h = handlers || {};
        return streamCall("chat.stream", { prompt: String(prompt || ""), options: options || {} }, function (ev, data) {
          if (ev === "content") { if (h.onContent) h.onContent(String(data || "")); }
          else if (ev === "reasoning") { if (h.onReasoning) h.onReasoning(String(data || "")); }
          else if (ev === "tool") { if (h.onTool) h.onTool(data); }
          else if (ev === "stage") { if (h.onStage) h.onStage(data); }
          else if (ev === "notice") { if (h.onNotice) h.onNotice(data); }
          else if (ev === "error") { if (h.onError) h.onError(data); }
        }).then(function (text) {
          if (h.onDone) h.onDone(String(text || ""));
          return String(text || "");
        }, function (err) {
          if (h.onError) h.onError(err);
          throw err;
        });
      }
    },
    ai: {
      complete: function (messages, options) { return call("ai.complete", { messages: messages, options: options || {} }); }
    },
    tools: {
      call: function (name, args) { return call("tool.call", { name: String(name || ""), args: args || {} }); }
    },
    config: {
      get: function () { return call("config.get", {}); },
      set: function (config) { return call("config.set", { config: config || {} }); }
    },
    plugin: {
      invoke: function (action, args) { return call("plugin.invoke", { action: String(action || ""), args: args || {} }); }
    },
    jobs: {
      status: function (jobId, kind) {
        return callJob("__job_status", { job_id: jobId || undefined, kind: kind || undefined }).then(function (r) {
          return r && r.job ? r.job : null;
        });
      },
      cancel: function (jobId, kind) {
        return callJob("__job_cancel", { job_id: jobId || undefined, kind: kind || undefined }).then(function (r) {
          return r && r.job ? r.job : null;
        });
      },
      list: function (limit) {
        return call("jobs.list", { limit: limit || 20 }).then(function (r) { return (r && r.jobs) || []; });
      },
      watch: function (jobId, onUpdate, options) {
        var interval = Math.max(200, Number((options && options.interval_ms) || 1000));
        var stopped = false;
        var timer = null;
        var promise = new Promise(function (resolve, reject) {
          function tick() {
            if (stopped) return;
            api.jobs.status(jobId).then(function (job) {
              if (stopped) return;
              if (job && typeof onUpdate === "function") { try { onUpdate(job); } catch (e) { /* 回调异常不终止轮询 */ } }
              if (!job || !job.running) { resolve(job); return; }
              timer = setTimeout(tick, interval);
            }, function (err) { reject(err); });
          }
          tick();
        });
        promise.stop = function () { stopped = true; if (timer) clearTimeout(timer); };
        return promise;
      }
    },
    notify: function (text) { return call("notify", { text: String(text || "") }); }
  };
  window.whale = api;
  try { window.parent.postMessage({ type: "whale:ready" }, "*"); } catch (e) {}
})();
"""


def bridge_script():
    return BRIDGE_JS


def read_ui_file(plugin_id, rel=""):
    """读取插件静态 UI 文件。返回 (http_status, bytes, content_type)。

    - 仅当插件 manifest 声明 ``ui.entry`` 时可用；
    - 只允许读取插件安装目录内文件（realpath 校验，拒绝穿越/隐藏文件）；
    - HTML 文件自动注入鲸语桥脚本（已包含则不重复注入）。
    """
    import plugin_system as ps
    try:
        pid = ps._safe_id(plugin_id)
        p = ps.plugin_dir(pid)
        if not os.path.isdir(p):
            return 404, b'{"error":"plugin not found"}', "application/json"
        manifest = ps._read_manifest(p)
        ui = ps.ui_spec(manifest)
        if not ui or ui.get("kind") != "static":
            return 404, b'{"error":"plugin has no static ui"}', "application/json"
        raw = str(rel or "").replace("\\", "/").strip("/")
        if not raw or raw.endswith("/"):
            raw = (raw + ui["entry"]).strip("/")
        safe = ps._safe_rel_path(raw)
        if not safe or any(part.startswith(".") for part in safe.split("/")):
            return 403, b'{"error":"forbidden"}', "application/json"
        root_real = os.path.realpath(p)
        full = os.path.realpath(os.path.join(p, *safe.split("/")))
        if not (full == root_real or full.startswith(root_real + os.sep)):
            return 403, b'{"error":"forbidden"}', "application/json"
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            return 404, b'{"error":"not found"}', "application/json"
        ext = os.path.splitext(full)[1].lower()
        ctype = _UI_MIME.get(ext, "application/octet-stream")
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            return 500, b'{"error":"read failed"}', "application/json"
        if ext in (".html", ".htm") and _BRIDGE_SCRIPT_TAG.encode("utf-8") not in data:
            tag = (_BRIDGE_SCRIPT_TAG + "\n").encode("utf-8")
            low = data.lower()
            idx = low.rfind(b"</body>")
            data = data[:idx] + tag + data[idx:] if idx >= 0 else data + tag
        return 200, data, ctype
    except ValueError:
        return 404, b'{"error":"not found"}', "application/json"
    except Exception:  # noqa: BLE001 - 静态 UI 读取失败只返回 500，不拖垮服务
        logger.exception("读取插件 UI 文件失败 %s %s", plugin_id, rel)
        return 500, b'{"error":"internal error"}', "application/json"


# ── 开发脚手架 ────────────────────────────────────────────────────────────
