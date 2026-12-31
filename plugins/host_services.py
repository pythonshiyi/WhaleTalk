"""宿主托管服务注册表（whaletalk.plugin host services）。

插件 worker 通过 JSON-RPC 反向调用宿主的全部入口都在本表登记：
- 新增宿主能力 = 新增一条 ``register(...)``，无需修改 plugin_system 的分发逻辑；
- 每条服务自带说明，``host.services`` 可被插件/SDK/AI 用来发现宿主能力；
- handler 签名统一 ``(proc, params, rid) -> result``，异常由分发层统一回写。

本模块不反向 import plugin_system 顶层符号，全部在 handler 内延迟导入，
避免循环依赖并保持测试 monkeypatch 语义。
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List

logger = logging.getLogger("whaletalk.plugins")


@dataclass(frozen=True)
class HostService:
    name: str
    handler: Callable[[Any, Dict[str, Any], Any], Any]
    description: str
    permission: str = ""


_SERVICES: Dict[str, HostService] = {}
_ALIASES: Dict[str, str] = {}


def register(name: str, handler: Callable[[Any, Dict[str, Any], Any], Any], *,
             description: str = "", permission: str = "",
             aliases: tuple = ()) -> HostService:
    svc = HostService(str(name), handler, str(description or ""), str(permission or ""))
    _SERVICES[svc.name] = svc
    for alias in aliases or ():
        _ALIASES[str(alias)] = svc.name
    return svc


def get_service(method: str) -> HostService | None:
    name = str(method or "").strip()
    if not name:
        return None
    if name in _SERVICES:
        return _SERVICES[name]
    target = _ALIASES.get(name)
    return _SERVICES.get(target) if target else None


def list_services() -> List[Dict[str, Any]]:
    return [
        {"name": s.name, "description": s.description, "permission": s.permission}
        for s in sorted(_SERVICES.values(), key=lambda x: x.name)
    ]


def service_names() -> List[str]:
    return [s.name for s in sorted(_SERVICES.values(), key=lambda x: x.name)]


# ── 内置宿主服务实现 ────────────────────────────────────────────────────

def _h_call_tool(proc, params, rid):
    import plugin_system as ps
    name = str(params.get("name") or "").strip()
    args = params.get("args") if isinstance(params.get("args"), dict) else {}
    allowed = ps.manifest_permissions(proc.manifest)["tools"]
    if "*" not in allowed and "all" not in allowed and name not in allowed:
        raise PermissionError(
            f"未声明 tools 权限：{name}（在 permissions.tools 中加入 \"{name}\" 或 \"*\"）"
        )
    import deepseek_client as dc
    fn = (dc.TOOL_CALL_MAP or {}).get(name)
    if not callable(fn):
        raise RuntimeError(f"工具不存在或不可调用：{name}")
    result = fn(**args)
    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False, default=str)


def _h_tools_list(proc, params, rid):
    import plugin_system as ps
    return ps._host_tools_payload(params)


def _h_capabilities_list(proc, params, rid):
    import plugin_system as ps
    return ps._host_capabilities_payload(params)


def _h_host_info(proc, params, rid):
    import plugin_system as ps
    return ps._host_info_payload()


def _h_host_config(proc, params, rid):
    import plugin_system as ps
    return ps._host_config_payload()


def _h_host_services(proc, params, rid):
    import plugin_system as ps
    return {
        "protocol": ps.API_VERSION,
        "rpc": ps.RPC_PROTOCOL,
        "services": list_services(),
        "events": list(ps.HOST_EVENT_TOPICS),
    }


def _h_plugin_invoke(proc, params, rid):
    import plugin_system as ps
    target = str(params.get("plugin_id") or "").strip()
    act = params.get("action")
    call_args = params.get("args") if isinstance(params.get("args"), dict) else {}
    if not target:
        raise ValueError("host.plugin.invoke 缺少 plugin_id")
    res = ps.invoke(target, act, call_args, trigger="plugin")
    if not res.get("ok"):
        raise RuntimeError(str(res.get("error") or f"调用插件 {target} 失败"))
    return {
        "ok": True, "plugin_id": target, "action": res.get("action"),
        "result": res.get("result", ""), "duration_ms": res.get("duration_ms", 0),
    }


def _h_secret(proc, params, rid):
    import plugin_system as ps
    name = str(params.get("name") or "").strip()
    allowed = ps.manifest_permissions(proc.manifest)["secrets"]
    if name not in allowed:
        raise PermissionError(f"未声明 secrets 权限：{name}")
    import deepseek_client as dc
    secrets_map = dc._load_secrets()
    if not isinstance(secrets_map, dict) or name not in secrets_map:
        raise KeyError(f"密钥不存在：{name}")
    return str(secrets_map.get(name) or "")


def _h_ai_complete(proc, params, rid):
    import plugin_system as ps

    def _stream(text):
        try:
            proc._send({"jsonrpc": "2.0", "method": "host.stream", "id": rid,
                        "params": {"text": str(text or "")}})
        except Exception as e:  # noqa: BLE001
            logger.debug("host.stream 通知发送失败（worker 可能已退出）：%s", e)

    return ps._plugin_ai_complete(proc.manifest, params,
                                  log_fn=proc._log_line, stream_fn=_stream)


def _h_ai_budget(proc, params, rid):
    import plugin_system as ps
    return ps._plugin_ai_budget(params)


def _h_event_emit(proc, params, rid):
    import plugin_system as ps
    topic = str(params.get("topic") or "").strip()
    if not topic:
        raise ValueError("host.event.emit 缺少 topic")
    payload = params.get("payload") if isinstance(params.get("payload"), dict) else {}
    return ps.emit_event(topic, payload, source=proc.plugin_id, wait=False)


# ── 界面推送 / 通知 / 剪贴板 ─────────────────────────────────────────────

def _h_ui_emit(proc, params, rid):
    from plugins import ui_events
    event = str(params.get("event") or "").strip()
    if not event:
        raise ValueError("host.ui.emit 缺少 event")
    ev = ui_events.publish(proc.plugin_id, event, params.get("data"))
    return {"ok": True, "seq": ev["seq"]}


def _h_notify(proc, params, rid):
    text = str(params.get("text") or params.get("message") or "")
    title = str(params.get("title") or "鲸语插件通知")
    import deepseek_client as dc
    fn = (dc.TOOL_CALL_MAP or {}).get("notify_desktop")
    if not callable(fn):
        raise RuntimeError("notify_desktop 工具不可用")
    kw = {"title": title, "text": text}
    if params.get("silent"):
        kw["silent"] = True
    if params.get("duration"):
        kw["duration"] = str(params.get("duration"))
    return str(fn(**kw))


def _clipboard_fn():
    import deepseek_client as dc
    fn = (dc.TOOL_CALL_MAP or {}).get("clipboard")
    if not callable(fn):
        raise RuntimeError("clipboard 工具不可用")
    return fn


def _h_clipboard_get(proc, params, rid):
    res = str(_clipboard_fn()(action="get"))
    if res.startswith("["):
        parts = res.split("\n", 1)
        return parts[1] if len(parts) > 1 else ""
    if res.startswith("错误"):
        raise RuntimeError(res)
    return "" if res == "剪贴板为空" else res


def _h_clipboard_set(proc, params, rid):
    res = str(_clipboard_fn()(action="set", text=str(params.get("text") or "")))
    if res.startswith("错误"):
        raise RuntimeError(res)
    return res


# ── 会话读写 / 打开链接 / 主题 ───────────────────────────────────────────

_SID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")


def _sessions_dir():
    import plugin_system as ps
    return os.path.join(ps.data_dir(), "history", "sessions")


def _safe_session_id(sid) -> str:
    s = str(sid or "").strip()
    if not s or ".." in s or not _SID_RE.match(s):
        return ""
    return s


def _session_file(sid: str) -> str:
    return os.path.join(_sessions_dir(), f"{sid}.json")


def _load_session_file(sid: str):
    path = _session_file(sid)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _clean_session_msg(m):
    if not isinstance(m, dict):
        return None
    role = str(m.get("role") or "").strip()
    if role not in ("user", "assistant", "system", "tool"):
        return None
    out = {"role": role, "content": str(m.get("content") or "")}
    if m.get("time"):
        out["time"] = str(m.get("time"))[:32]
    if role == "tool" and m.get("tool_call_id"):
        out["tool_call_id"] = str(m.get("tool_call_id"))[:128]
    if isinstance(m.get("images"), list):
        imgs = [str(x) for x in m["images"] if isinstance(x, str) and x.strip()][:9]
        if imgs:
            out["images"] = imgs
    return out


def _session_meta(sid: str, data: Dict[str, Any]) -> Dict[str, Any]:
    msgs = data.get("messages") if isinstance(data.get("messages"), list) else []
    return {
        "id": sid,
        "name": str(data.get("name") or "未命名会话"),
        "saved_at": str(data.get("saved_at") or ""),
        "model": str(data.get("model") or ""),
        "persona_id": str(data.get("persona_id") or ""),
        "message_count": len(msgs),
        "preview": next((str(m.get("content") or "")[:80] for m in msgs
                         if isinstance(m, dict) and m.get("role") == "user" and m.get("content")), ""),
    }


def _write_session_file(sid: str, data: Dict[str, Any]) -> bool:
    path = _session_file(sid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        from persistence import atomic_json_write
        return bool(atomic_json_write(path, data, compact=True))
    except Exception as e:  # noqa: BLE001 - 原子写不可用时退回普通写
        logger.debug("atomic_json_write 不可用，退回普通写：%s", e)
        try:
            tmp = path + f".tmp-{uuid.uuid4().hex[:6]}"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, path)
            return True
        except OSError as oe:
            logger.warning("写入会话文件失败 %s：%s", sid, oe)
            return False


def _h_sessions_list(proc, params, rid):
    d = _sessions_dir()
    if not os.path.isdir(d):
        return {"ok": True, "sessions": [], "total": 0}
    metas = []
    for fn in os.listdir(d):
        if not fn.endswith(".json"):
            continue
        sid = _safe_session_id(fn[:-5])
        if not sid:
            continue
        data = _load_session_file(sid)
        if data is None:
            continue
        metas.append(_session_meta(sid, data))
    metas.sort(key=lambda m: (m.get("saved_at") or "", m.get("id") or ""), reverse=True)
    try:
        offset = max(0, int(params.get("offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = max(1, min(int(params.get("limit") or 20), 200))
    except (TypeError, ValueError):
        limit = 20
    return {"ok": True, "sessions": metas[offset:offset + limit], "total": len(metas)}


def _h_sessions_get(proc, params, rid):
    sid = _safe_session_id(params.get("session_id"))
    if not sid:
        raise ValueError(f"非法 session_id：{params.get('session_id')!r}")
    data = _load_session_file(sid)
    if data is None:
        raise ValueError(f"会话不存在：{sid}")
    msgs = [_clean_session_msg(m) for m in (data.get("messages") or [])]
    out = _session_meta(sid, data)
    out["messages"] = [m for m in msgs if m is not None]
    return {"ok": True, "session": out}


def _h_sessions_search(proc, params, rid):
    q = str(params.get("query") or "").strip()
    if not q:
        return {"ok": True, "hits": [], "count": 0}
    try:
        limit = max(1, min(int(params.get("limit") or 20), 100))
    except (TypeError, ValueError):
        limit = 20
    ql = q.lower()
    d = _sessions_dir()
    hits: List[Dict[str, Any]] = []
    if os.path.isdir(d):
        for fn in sorted(os.listdir(d), reverse=True):
            if not fn.endswith(".json"):
                continue
            sid = _safe_session_id(fn[:-5])
            if not sid:
                continue
            data = _load_session_file(sid)
            if data is None:
                continue
            sname = str(data.get("name") or "未命名会话")
            saved_at = str(data.get("saved_at") or "")
            for i, m in enumerate(data.get("messages") or []):
                if not isinstance(m, dict):
                    continue
                text = str(m.get("content") or "")
                pos = text.lower().find(ql)
                if pos < 0:
                    continue
                start = max(0, pos - 40)
                snippet = text[start:pos + len(q) + 60].replace("\r", " ").replace("\n", " ")
                hits.append({"session_id": sid, "session_name": sname, "index": i,
                             "role": str(m.get("role") or ""), "snippet": snippet,
                             "saved_at": saved_at})
                if len(hits) >= limit:
                    return {"ok": True, "hits": hits, "count": len(hits)}
    return {"ok": True, "hits": hits, "count": len(hits)}


def _h_sessions_create(proc, params, rid):
    sid = "p" + str(int(time.time() * 1000)) + uuid.uuid4().hex[:4]
    raw_msgs = params.get("messages") if isinstance(params.get("messages"), list) else []
    msgs = [m for m in (_clean_session_msg(x) for x in raw_msgs) if m is not None]
    data = {
        "id": sid,
        "name": str(params.get("name") or "插件创建会话")[:80],
        "messages": msgs,
        "model": str(params.get("model") or ""),
        "scenario": "通用",
        "persona_id": str(params.get("persona_id") or "")[:64],
        "saved_at": datetime.now().isoformat(timespec="seconds"),
    }
    if not _write_session_file(sid, data):
        raise RuntimeError("会话写入失败")
    return {"ok": True, "session_id": sid, "session": _session_meta(sid, data)}


def _h_sessions_append(proc, params, rid):
    sid = _safe_session_id(params.get("session_id"))
    if not sid:
        raise ValueError(f"非法 session_id：{params.get('session_id')!r}")
    data = _load_session_file(sid)
    if data is None:
        raise ValueError(f"会话不存在：{sid}")
    raw_msgs = params.get("messages") if isinstance(params.get("messages"), list) else []
    new_msgs = [m for m in (_clean_session_msg(x) for x in raw_msgs) if m is not None]
    msgs = data.get("messages") if isinstance(data.get("messages"), list) else []
    msgs.extend(new_msgs)
    data["messages"] = msgs
    data["saved_at"] = datetime.now().isoformat(timespec="seconds")
    if not _write_session_file(sid, data):
        raise RuntimeError("会话写入失败")
    return {"ok": True, "session_id": sid, "message_count": len(msgs),
            "appended": len(new_msgs)}


def _h_open_url(proc, params, rid):
    url = str(params.get("url") or "").strip()
    if not re.match(r"^https?://", url, re.IGNORECASE):
        raise ValueError("url 必须是 http(s) 地址")
    import webbrowser
    ok = bool(webbrowser.open(url))
    return {"ok": ok, "url": url}


def _h_theme_get(proc, params, rid):
    try:
        import config_utils
        cfg = config_utils.load_config()
        return {"ok": True, "theme": str(cfg.get("theme") or ""),
                "custom_themes": sorted((cfg.get("custom_themes") or {}).keys())}
    except Exception as e:  # noqa: BLE001 - 配置不可读时返回空主题
        logger.debug("读取主题配置失败：%s", e)
        return {"ok": False, "theme": "", "custom_themes": [], "error": str(e)}


def _h_theme_set(proc, params, rid):
    name = str(params.get("theme") or "").strip()
    if not name:
        raise ValueError("缺少 theme")
    import config_utils
    from themes import THEMES
    cfg = config_utils.mutable_config()
    if name not in THEMES and name not in (cfg.get("custom_themes") or {}):
        raise ValueError(f"未知主题：{name}（可用：{', '.join(list(THEMES) + list((cfg.get('custom_themes') or {}).keys()))}）")
    cfg["theme"] = name
    if hasattr(config_utils, "save_config"):
        config_utils.save_config(cfg)
    else:
        raise RuntimeError("config_utils.save_config 不可用")
    return {"ok": True, "theme": name}


# ── 宿主托管任务账本（host.job.*）────────────────────────────────────────

def _jobs_mod():
    from plugins import jobs as _jobs
    return _jobs


def _h_job_create(proc, params, rid):
    kind = str(params.get("kind") or "task")
    meta = params.get("meta") if isinstance(params.get("meta"), dict) else {}
    jm = _jobs_mod()
    job = jm.create_job(proc.plugin_id, kind, meta,
                        resume_action=str(params.get("resume_action") or ""))
    jm.publish_job_event(proc.plugin_id, job, "job.progress")
    return job


def _h_job_update(proc, params, rid):
    job_id = str(params.get("job_id") or "")
    fields = params.get("fields") if isinstance(params.get("fields"), dict) else params
    jm = _jobs_mod()
    job = jm.update_job(proc.plugin_id, job_id, fields)
    jm.publish_job_event(proc.plugin_id, job, "job.progress")
    return job


def _h_job_finish(proc, params, rid):
    jm = _jobs_mod()
    job = jm.finish_job(
        proc.plugin_id, str(params.get("job_id") or ""),
        status=str(params.get("status") or "done"),
        result=params.get("result"), error=str(params.get("error") or ""),
        cancelled=bool(params.get("cancelled")),
    )
    jm.publish_job_event(proc.plugin_id, job, "job.done")
    return job


def _h_job_get(proc, params, rid):
    return _jobs_mod().get_job(proc.plugin_id, job_id=params.get("job_id"),
                               kind=params.get("kind"))


def _h_job_list(proc, params, rid):
    return {"ok": True, "jobs": _jobs_mod().list_jobs(proc.plugin_id, limit=params.get("limit") or 50)}


def _h_job_cancel(proc, params, rid):
    jm = _jobs_mod()
    job = jm.cancel_job(proc.plugin_id, job_id=params.get("job_id"), kind=params.get("kind"))
    jm.publish_job_event(proc.plugin_id, job, "job.progress" if job and job.get("running") else "job.done")
    return job


def _h_job_cancelled(proc, params, rid):
    return _jobs_mod().is_cancel_requested(proc.plugin_id, str(params.get("job_id") or ""))


def _register_builtins():
    register("host.call_tool", _h_call_tool,
             description="调用宿主工具（需 permissions.tools 声明工具名或 \"*\"）",
             permission="tools", aliases=("host.tool.call",))
    register("host.tools.list", _h_tools_list,
             description="列出宿主可用工具（name/description，可选 schema）")
    register("host.capabilities.list", _h_capabilities_list,
             description="列出宿主能力总览（内置工具 + 能力包 + 插件贡献）")
    register("host.info", _h_host_info, description="宿主运行摘要（模型/主题/工作区/工具数，无密钥）")
    register("host.config.get", _h_host_config, description="宿主非敏感配置（密钥字段已剔除）")
    register("host.services", _h_host_services, description="列出本宿主支持的全部服务与事件主题")
    register("host.plugin.invoke", _h_plugin_invoke, description="调用其他插件的动作")
    register("host.secret", _h_secret, description="读取密钥保险箱（需 permissions.secrets 声明）",
             permission="secrets")
    register("host.ai.complete", _h_ai_complete, description="调用宿主当前模型补全（需 permissions.ai）",
             permission="ai")
    register("host.ai.budget", _h_ai_budget, description="按目标字数请求建议输出预算")
    register("host.event.emit", _h_event_emit, description="向宿主事件总线发布事件（触发订阅插件）")
    register("host.ui.emit", _h_ui_emit, description="向本插件界面推送事件（前端 whale.on 接收）")
    register("host.notify", _h_notify, description="发送桌面通知")
    register("host.clipboard.get", _h_clipboard_get, description="读取系统剪贴板文本")
    register("host.clipboard.set", _h_clipboard_set, description="写入系统剪贴板文本")
    register("host.sessions.list", _h_sessions_list, description="列出宿主会话（id/name/saved_at/message_count/preview）")
    register("host.sessions.get", _h_sessions_get, description="读取宿主会话消息（role/content/tool_call_id 等）")
    register("host.sessions.search", _h_sessions_search, description="在宿主会话消息中按关键字搜索")
    register("host.sessions.create", _h_sessions_create, description="创建宿主会话并写入初始消息")
    register("host.sessions.append", _h_sessions_append, description="向已有宿主会话追加消息")
    register("host.open_url", _h_open_url, description="用系统默认浏览器打开 http(s) 链接")
    register("host.theme.get", _h_theme_get, description="读取宿主当前主题与可用自定义主题名")
    register("host.theme.set", _h_theme_set, description="设置宿主主题（写入配置，可选内置/自定义主题名）")
    register("host.job.create", _h_job_create, description="创建宿主托管的插件后台任务（持久化）")
    register("host.job.update", _h_job_update, description="更新任务进度/阶段/步骤/输出")
    register("host.job.finish", _h_job_finish, description="结束任务并记录结果/错误/取消状态")
    register("host.job.get", _h_job_get, description="查询本插件的任务（按 job_id 或 kind）")
    register("host.job.list", _h_job_list, description="列出本插件最近的后台任务")
    register("host.job.cancel", _h_job_cancel, description="请求取消任务（worker 的 check_cancelled 会感知）")
    register("host.job.cancelled", _h_job_cancelled, description="查询任务是否已请求取消")


_register_builtins()
