"""鲸语插件 SDK（供插件入口 ``from whale_plugin import Plugin`` 使用）。

设计目标：插件作者只关心动作函数本身，其他由宿主处理：

    from whale_plugin import Plugin

    plugin = Plugin()

    @plugin.action("hello")           # 也可用 @plugin.command / @plugin.webhook / @plugin.schedule
    def hello(ctx, args):
        ctx.log("hello")
        return {"message": "你好，鲸语！"}

    @plugin.on_start
    def start(ctx): ...

    @plugin.on_stop
    def stop(ctx): ...

    if __name__ == "__main__":
        plugin.run()

协议：stdio 上逐行 JSON（JSON-RPC 2.0 风格）。SDK 导入时把 ``sys.stdout`` 重定向到
stderr，避免插件里的 ``print()`` 污染协议；所有协议输出走内部保存的原始 stdout。
"""
from __future__ import annotations

import inspect
import json
import os
import re
import sys
import threading

_PROTO_OUT = sys.stdout
sys.stdout = sys.stderr  # print() 进 stderr，宿主按日志收集

PROTOCOL = "whaletalk.plugin.rpc/1"


class PluginContext:
    """一次动作/生命周期回调的上下文（配置、私有目录、日志、宿主服务）。"""

    def __init__(self, plugin, *, trigger="api", action=""):
        self.plugin = plugin
        self.plugin_id = plugin.plugin_id
        self.plugin_dir = plugin.plugin_dir
        self.data_dir = plugin.data_dir
        self.config = plugin.config
        self.trigger = trigger
        self.action = action

    def cfg(self, key, default=None):
        return self.config.get(key, default)

    def log(self, message, level="info"):
        self.plugin.log(message, level=level)

    def call_tool(self, name, **args):
        """调用鲸语内置工具：需在 plugin.json 的 permissions.tools 中声明工具名。"""
        return self.plugin._call_host("host.call_tool", {"name": str(name), "args": dict(args)})

    def secret(self, name):
        """读取鲸语密钥保险箱：需在 permissions.secrets 中声明名称。"""
        return self.plugin._call_host("host.secret", {"name": str(name)})

    def data_path(self, *parts):
        path = os.path.join(self.data_dir, *[str(p) for p in parts])
        os.makedirs(os.path.dirname(path) or self.data_dir, exist_ok=True)
        return path

    def state_load(self, name, default=None):
        path = self.data_path("state_" + re.sub(r"[^A-Za-z0-9_.-]", "_", str(name or "default")) + ".json")
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def state_save(self, name, value):
        path = self.data_path("state_" + re.sub(r"[^A-Za-z0-9_.-]", "_", str(name or "default")) + ".json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return path


class Plugin:
    def __init__(self, plugin_id=None):
        self.plugin_id = str(plugin_id or os.environ.get("WHALETALK_PLUGIN_ID") or "plugin")
        self.plugin_dir = os.path.abspath(os.environ.get("WHALETALK_PLUGIN_DIR") or os.getcwd())
        self.data_dir = os.path.abspath(
            os.environ.get("WHALETALK_PLUGIN_DATA_DIR") or os.path.join(self.plugin_dir, "data"))
        self._actions = {}
        self._start_hooks = []
        self._stop_hooks = []
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending = {}
        self._seq = 0
        self.config = self._load_config()
        self._running = False

    def _load_config(self):
        path = os.environ.get("WHALETALK_PLUGIN_CONFIG") or os.path.join(self.data_dir, "config.json")
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    # ── 装饰器 ──
    def action(self, name=None):
        def deco(fn):
            key = str(name or fn.__name__).strip()
            self._actions[key] = fn
            return fn
        if callable(name):
            fn = name
            self._actions[fn.__name__] = fn
            return fn
        return deco

    def command(self, name=None):
        return self.action(name)

    def webhook(self, name=None):
        return self.action(name)

    def schedule(self, name=None):
        return self.action(name)

    def on_start(self, fn=None):
        def deco(f):
            self._start_hooks.append(f)
            return f
        return deco(fn) if callable(fn) else deco

    def on_stop(self, fn=None):
        def deco(f):
            self._stop_hooks.append(f)
            return f
        return deco(fn) if callable(fn) else deco

    # ── 协议输出 ──
    def _send(self, obj):
        line = json.dumps(obj, ensure_ascii=False, default=str) + "\n"
        with self._write_lock:
            _PROTO_OUT.write(line)
            _PROTO_OUT.flush()

    def log(self, message, level="info"):
        self._send({"jsonrpc": "2.0", "method": "log",
                    "params": {"level": str(level or "info"), "message": str(message)[:2000]}})

    def _call_host(self, method, params, timeout=30.0):
        with self._pending_lock:
            self._seq += 1
            rid = f"c-{self._seq}"
            event = threading.Event()
            box = {}
            self._pending[rid] = (event, box)
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params if isinstance(params, dict) else {}})
        if not event.wait(float(timeout or 30.0)):
            with self._pending_lock:
                self._pending.pop(rid, None)
            raise TimeoutError(f"宿主调用超时：{method}")
        resp = box.get("resp") or {}
        if not resp.get("ok"):
            raise RuntimeError(str(resp.get("error") or f"宿主调用失败：{method}"))
        return resp.get("result")

    def _finish_host_response(self, msg):
        with self._pending_lock:
            entry = self._pending.pop(str(msg.get("id")), None)
        if entry is not None:
            event, box = entry
            box["resp"] = msg
            event.set()

    # ── 请求处理 ──
    def _handle_call(self, msg):
        rid = msg.get("id")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        action = str(params.get("action") or "").strip()
        args = params.get("args") if isinstance(params.get("args"), dict) else {}
        fn = self._actions.get(action)
        if fn is None:
            self.log(f"未注册动作：{action}（可用：{', '.join(sorted(self._actions))}）", level="error")
            self._send({"jsonrpc": "2.0", "id": rid, "ok": False,
                        "error": f"插件 {self.plugin_id} 未注册动作：{action}"})
            return
        ctx = PluginContext(self, trigger=str(params.get("trigger") or "api"), action=action)
        try:
            res = fn(ctx, args)
            if inspect.isawaitable(res):
                import asyncio
                res = asyncio.run(res)
            if res is None:
                res = ""
            if not isinstance(res, (str, int, float, bool, list, dict)):
                res = str(res)
            self._send({"jsonrpc": "2.0", "id": rid, "ok": True, "result": res})
        except Exception as e:  # noqa: BLE001 - 插件动作异常转为错误响应，进程继续存活
            self.log(f"动作 {action} 异常：{type(e).__name__}: {e}", level="error")
            self._send({"jsonrpc": "2.0", "id": rid, "ok": False, "error": f"{type(e).__name__}: {e}"})

    def run(self):
        """启动协议循环（插件入口 ``if __name__ == '__main__': plugin.run()``）。"""
        if self._running:
            return 0
        self._running = True
        os.makedirs(self.data_dir, exist_ok=True)
        for fn in self._start_hooks:
            try:
                fn(PluginContext(self, trigger="start", action="on_start"))
            except Exception as e:  # noqa: BLE001 - 启动钩子失败记录日志但不阻断协议就绪
                self.log(f"on_start 钩子异常：{type(e).__name__}: {e}", level="error")
        self._send({"jsonrpc": "2.0", "method": "ready",
                    "params": {"protocol": PROTOCOL, "plugin_id": self.plugin_id,
                               "actions": sorted(self._actions)}})
        try:
            for raw in sys.stdin:
                line = str(raw or "").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    self.log(f"收到非法协议行：{line[:160]}", level="warning")
                    continue
                if not isinstance(msg, dict):
                    continue
                if "id" in msg and "method" not in msg and ("ok" in msg or "result" in msg or "error" in msg):
                    self._finish_host_response(msg)
                    continue
                method = str(msg.get("method") or "")
                if method == "call":
                    threading.Thread(target=self._handle_call, args=(msg,), daemon=True).start()
                elif method == "shutdown":
                    self._send({"jsonrpc": "2.0", "id": msg.get("id"), "ok": True, "result": "bye"})
                    break
        except KeyboardInterrupt:  # silent-except: Ctrl+C 正常退出协议循环
            pass
        for fn in self._stop_hooks:
            try:
                fn(PluginContext(self, trigger="stop", action="on_stop"))
            except Exception as e:  # noqa: BLE001 - 停止钩子异常不影响退出
                self.log(f"on_stop 钩子异常：{type(e).__name__}: {e}", level="error")
        self._running = False
        return 0


__all__ = ["Plugin", "PluginContext", "PROTOCOL"]
