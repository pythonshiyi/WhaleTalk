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
import time
import uuid

_PROTO_OUT = sys.stdout
sys.stdout = sys.stderr  # print() 进 stderr，宿主按日志收集

PROTOCOL = "whaletalk.plugin.rpc/1"


class JobCancelled(RuntimeError):
    """任务函数调用 ``job.check_cancelled()`` 检测到取消请求时抛出。"""


class PluginJob:
    """插件后台任务句柄：任务函数通过 ``job.update(...)`` 上报阶段，UI 轮询进度。"""

    def __init__(self, kind, meta=None):
        self.id = uuid.uuid4().hex[:12]
        self.kind = str(kind or "task")
        self._lock = threading.Lock()
        self._cancel_ev = threading.Event()
        self._data = {
            "id": self.id, "kind": self.kind, "running": True, "phase": "queued",
            "message": "", "progress": None, "total": None,
            "steps": [], "output": "",
            "meta": dict(meta) if isinstance(meta, dict) else {},
            "result": None, "error": "", "cancelled": False,
            "started_at": time.time(), "finished_at": None,
        }

    def update(self, **fields):
        """更新阶段/消息/进度/步骤/流式输出：支持 phase、message、progress、total、steps、output。线程安全。"""
        with self._lock:
            for key in ("phase", "message", "progress", "total"):
                if key in fields:
                    self._data[key] = fields[key]
            if "steps" in fields:
                steps = fields.get("steps")
                self._data["steps"] = [dict(x) if isinstance(x, dict) else str(x) for x in (steps or [])][:50]
            if "output" in fields:
                self._data["output"] = str(fields.get("output") or "")[-40000:]

    @property
    def cancelled(self):
        return self._cancel_ev.is_set()

    def check_cancelled(self):
        """在任务循环里调用；收到 ``__job_cancel`` 后抛出 JobCancelled 结束任务。"""
        if self._cancel_ev.is_set():
            raise JobCancelled("任务已取消")

    def request_cancel(self):
        self._cancel_ev.set()

    def _finish(self, *, result=None, error="", cancelled=False):
        with self._lock:
            self._data.update({
                "running": False, "finished_at": time.time(), "result": result,
                "error": str(error or ""), "cancelled": bool(cancelled),
            })

    def snapshot(self):
        with self._lock:
            data = dict(self._data)
            end = data["finished_at"] or time.time()
            data["elapsed_s"] = round(max(0.0, end - data["started_at"]), 2)
            data["started_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(data["started_at"]))
            if data["finished_at"]:
                data["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(data["finished_at"]))
            return data


class JobManager:
    """插件内统一的后台任务管理：自动注册 ``__job_status`` / ``__job_cancel`` 动作。

    用法::

        @plugin.action("pick")
        def pick(ctx, args):
            def work(job):
                job.update(phase="searching", message="检索中")
                job.check_cancelled()
                return {"items": [...]}          # 结果进入 job_status.result
            job = ctx.start_job("pick", work, meta={"date": "..."})
            return {"ok": True, "job_id": job.id, "async": True}

    前端 ``whale.plugin.invoke("__job_status", {job_id})`` 轮询，直到 ``running=false``。
    任务线程是 daemon：reload/stop 会随 worker 退出而中断，持久化由插件自己负责。
    """

    def __init__(self, keep=30):
        self._lock = threading.Lock()
        self._jobs = {}
        self._keep = max(1, int(keep or 30))

    def start(self, kind, fn, meta=None):
        if not callable(fn):
            raise TypeError("任务函数必须可调用")
        job = PluginJob(kind, meta=meta)
        with self._lock:
            self._jobs[job.id] = job
            if len(self._jobs) > self._keep:
                for jid in list(self._jobs):
                    if len(self._jobs) <= self._keep:
                        break
                    if not self._jobs[jid].snapshot()["running"]:
                        self._jobs.pop(jid, None)

        def _run():
            job.update(phase="running")
            try:
                result = fn(job)
                job._finish(result=result, cancelled=job.cancelled)
            except JobCancelled as e:
                job._finish(error=str(e) or "任务已取消", cancelled=True)
            except Exception as e:  # noqa: BLE001 - 任务异常写进 job.error 供轮询方读取
                job._finish(error=f"{type(e).__name__}: {e}")

        threading.Thread(target=_run, name=f"plugin-job-{job.kind}", daemon=True).start()
        return job

    def _pick(self, job_id=None, kind=None):
        with self._lock:
            jobs = list(self._jobs.values())
        if job_id:
            for job in jobs:
                if job.id == str(job_id):
                    return job
            return None
        if kind:
            jobs = [j for j in jobs if j.kind == str(kind)]
        if not jobs:
            return None
        active = [j for j in jobs if j.snapshot()["running"]]
        return (active or jobs)[-1]

    def status(self, job_id=None, kind=None):
        job = self._pick(job_id, kind)
        return job.snapshot() if job is not None else None

    def cancel(self, job_id=None, kind=None):
        job = self._pick(job_id, kind)
        if job is None:
            return None
        job.request_cancel()
        return job.snapshot()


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
        """调用鲸语内置工具：在 permissions.tools 声明工具名，或填 ``"*"`` 授权全部工具。"""
        return self.plugin._call_host("host.call_tool", {"name": str(name), "args": dict(args)})

    def list_tools(self, *, with_schema=False, query=""):
        """列出宿主当前可用工具（name/description，可选完整 parameters schema）。"""
        return self.plugin._call_host("host.tools.list", {
            "with_schema": bool(with_schema), "query": str(query or ""),
        }, timeout=15.0)

    def list_capabilities(self):
        """列出宿主能力总览：内置工具 + 能力包（含插件贡献的能力）。"""
        return self.plugin._call_host("host.capabilities.list", {}, timeout=15.0)

    def host_info(self):
        """读取宿主运行摘要（模型、主题、工作区、工具数量等；不含任何密钥）。"""
        return self.plugin._call_host("host.info", {}, timeout=15.0)

    def host_config(self):
        """读取宿主配置的非敏感部分（已剔除 API Key/secret/token/cookie 等字段）。"""
        return self.plugin._call_host("host.config.get", {}, timeout=15.0)

    def call_plugin(self, plugin_id, action=None, args=None):
        """调用其他插件的动作（由宿主 plugin_system 编排，返回含 result 的字典）。"""
        return self.plugin._call_host("host.plugin.invoke", {
            "plugin_id": str(plugin_id or ""), "action": action,
            "args": args if isinstance(args, dict) else {},
        }, timeout=300.0)

    def secret(self, name):
        """读取鲸语密钥保险箱：需在 permissions.secrets 中声明名称。"""
        return self.plugin._call_host("host.secret", {"name": str(name)})

    def ai_complete(self, messages, *, max_tokens=None, temperature=None, timeout=90.0,
                    thinking=None, return_meta=False, on_chunk=None):
        """调用鲸语当前模型补全（host.ai.complete）：官方唯一 AI 入口，勿 import deepseek_client。

        需要 permissions.ai 不为 false；messages 可为字符串或 [{role, content}] 数组。
        thinking 可选 none/minimal/low/medium/high/xhigh/max/ultra/auto，默认 none。
        on_chunk 可选：模型流式文本回调（逐块收到增量）。
        return_meta=True 时返回 {ok, text, finish_reason, usage, truncated, timed_out, elapsed_ms, error}，
        默认仍返回纯文本（向后兼容）。
        """
        return self.plugin.ai_complete(messages, max_tokens=max_tokens,
                                       temperature=temperature, timeout=timeout,
                                       thinking=thinking, return_meta=return_meta,
                                       on_chunk=on_chunk)

    def ai_budget(self, target_chars, json_output=True):
        """向宿主请求建议输出预算（max_tokens），插件无需自行猜字数→token 系数。"""
        try:
            chars = max(0, int(target_chars or 0))
        except (TypeError, ValueError):
            chars = 0
        try:
            return int(self.plugin._call_host(
                "host.ai.budget", {"target_chars": chars, "json_output": bool(json_output)},
                timeout=15.0))
        except Exception:  # noqa: BLE001 - 预算辅助不可用时由插件回退默认
            return max(1024, int(chars * 1.25) + (800 if json_output else 200))

    def start_job(self, kind, fn, meta=None):
        """启动后台任务（fn(job)），返回 PluginJob；用 ``__job_status`` 轮询进度。"""
        return self.plugin.jobs.start(kind, fn, meta=meta)

    def job_status(self, job_id=None, kind=None):
        return self.plugin.jobs.status(job_id=job_id, kind=kind)

    def cancel_job(self, job_id=None, kind=None):
        return self.plugin.jobs.cancel(job_id=job_id, kind=kind)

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


def _describe_action(fn, name):
    """从动作函数提取简短描述与参数名（供宿主的 plugin_info.actions 展示）。"""
    desc = ""
    try:
        doc = inspect.getdoc(fn) or ""
        desc = doc.strip().splitlines()[0].strip() if doc.strip() else ""
    except Exception:  # noqa: BLE001 - 文档提取失败不影响注册
        desc = ""
    params = []
    try:
        sig = inspect.signature(fn)
        for p in list(sig.parameters.values())[2:]:
            if p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue
            params.append({
                "name": p.name,
                "required": p.default is inspect.Parameter.empty,
            })
    # silent-except: 动作函数签名无法内省时只返回名称/描述，不阻断注册
    except (TypeError, ValueError):
        pass
    return {"name": str(name), "description": desc[:200], "params": params[:20]}


class Plugin:
    def __init__(self, plugin_id=None):
        self.plugin_id = str(plugin_id or os.environ.get("WHALETALK_PLUGIN_ID") or "plugin")
        self.plugin_dir = os.path.abspath(os.environ.get("WHALETALK_PLUGIN_DIR") or os.getcwd())
        self.data_dir = os.path.abspath(
            os.environ.get("WHALETALK_PLUGIN_DATA_DIR") or os.path.join(self.plugin_dir, "data"))
        self._actions = {}
        self._action_meta = {}
        self._config_migrate_hooks = []
        self._start_hooks = []
        self._stop_hooks = []
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending = {}
        self._stream_cbs = {}
        self._seq = 0
        self.config = self._load_config()
        self._running = False
        self.jobs = JobManager()
        # 内置任务动作：插件作者不用每次自己写 job_status / 状态字典 / 轮询协议
        self._register_action("__job_status", self._action_job_status)
        self._register_action("__job_cancel", self._action_job_cancel)
        self._register_action("__config_migrate", self._action_config_migrate)

    def _register_action(self, name, fn):
        key = str(name).strip()
        self._actions[key] = fn
        self._action_meta[key] = _describe_action(fn, key)

    def ai_complete(self, messages, *, max_tokens=None, temperature=None, timeout=90.0,
                    thinking=None, return_meta=False, on_chunk=None):
        """调用鲸语当前模型：走宿主 host.ai.complete，受 permissions.ai 约束并统一超时。"""
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        try:
            wait = float(timeout or 90.0)
        except (TypeError, ValueError):
            wait = 90.0
        options = {"timeout": max(5.0, min(wait, 600.0))}
        if max_tokens is not None:
            options["max_tokens"] = int(max_tokens)
        if temperature is not None:
            options["temperature"] = float(temperature)
        if thinking is not None:
            options["thinking"] = str(thinking)
        if return_meta:
            options["return_meta"] = True
        if callable(on_chunk):
            options["stream"] = True
        res = self._call_host("host.ai.complete", {"messages": messages, "options": options},
                              timeout=options["timeout"] + 15.0, on_stream=on_chunk)
        if return_meta:
            if isinstance(res, dict):
                return res
            return {"ok": True, "text": str(res or ""), "finish_reason": "stop",
                    "usage": {}, "truncated": False, "timed_out": False}
        if isinstance(res, dict):
            return str(res.get("text") or "")
        return str(res if res is not None else "")

    def _action_job_status(self, ctx, args):
        args = args if isinstance(args, dict) else {}
        job = self.jobs.status(args.get("job_id") or None, args.get("kind") or None)
        if job is None:
            return {"ok": False, "error": "任务不存在"}
        return {"ok": True, "job": job}

    def _action_job_cancel(self, ctx, args):
        args = args if isinstance(args, dict) else {}
        job = self.jobs.cancel(args.get("job_id") or None, args.get("kind") or None)
        if job is None:
            return {"ok": False, "error": "任务不存在"}
        return {"ok": True, "job": job}

    def _action_config_migrate(self, ctx, args):
        """宿主在 reload 时调用：运行插件 on_config_migrate 钩子迁移旧配置。"""
        args = args if isinstance(args, dict) else {}
        old = dict(args.get("config") or {}) if isinstance(args.get("config"), dict) else {}
        schema = args.get("schema") if isinstance(args.get("schema"), dict) else {}
        cur = dict(old)
        for fn in self._config_migrate_hooks:
            try:
                res = fn(ctx, dict(cur), schema)
                if inspect.isawaitable(res):
                    import asyncio
                    res = asyncio.run(res)
                if isinstance(res, dict):
                    cur = dict(res)
            except Exception as e:  # noqa: BLE001 - 钩子异常时保留当前配置并记日志
                self.log(f"on_config_migrate 钩子异常：{type(e).__name__}: {e}", level="error")
        return {"ok": True, "config": cur}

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
            self._register_action(key, fn)
            return fn
        if callable(name):
            fn = name
            self._register_action(fn.__name__, fn)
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

    def on_config_migrate(self, fn=None):
        """可选钩子：fn(ctx, old_config, schema) -> new_config；reload 时用于自定义配置迁移。"""
        def deco(f):
            self._config_migrate_hooks.append(f)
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

    def _call_host(self, method, params, timeout=30.0, on_stream=None):
        with self._pending_lock:
            self._seq += 1
            rid = f"c-{self._seq}"
            event = threading.Event()
            box = {}
            self._pending[rid] = (event, box)
            if callable(on_stream):
                self._stream_cbs[rid] = on_stream
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params if isinstance(params, dict) else {}})
        if not event.wait(float(timeout or 30.0)):
            with self._pending_lock:
                self._pending.pop(rid, None)
                self._stream_cbs.pop(rid, None)
            raise TimeoutError(f"宿主调用超时：{method}")
        resp = box.get("resp") or {}
        if not resp.get("ok"):
            raise RuntimeError(str(resp.get("error") or f"宿主调用失败：{method}"))
        return resp.get("result")

    def _finish_host_response(self, msg):
        rid = str(msg.get("id"))
        with self._pending_lock:
            entry = self._pending.pop(rid, None)
            self._stream_cbs.pop(rid, None)
        if entry is not None:
            event, box = entry
            box["resp"] = msg
            event.set()

    def _handle_host_stream(self, msg):
        rid = str(msg.get("id"))
        with self._pending_lock:
            cb = self._stream_cbs.get(rid)
        if callable(cb):
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            try:
                cb(str(params.get("text") or ""))
            except Exception as e:  # noqa: BLE001 - 流式回调异常不影响最终响应
                self.log(f"流式回调异常：{type(e).__name__}: {e}", level="warning")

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
                               "actions": sorted(self._actions),
                               "action_meta": dict(self._action_meta)}})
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
                method = str(msg.get("method") or "")
                if method == "host.stream":
                    self._handle_host_stream(msg)
                    continue
                if "id" in msg and "method" not in msg and ("ok" in msg or "result" in msg or "error" in msg):
                    self._finish_host_response(msg)
                    continue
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


__all__ = ["Plugin", "PluginContext", "PluginJob", "JobManager", "JobCancelled", "PROTOCOL"]
