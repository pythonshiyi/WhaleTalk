"""插件定时调度（从 plugin_system.py 拆出的独立域模块）。

- ``tick(now=None, run_async=True)``：按 5 字段 cron 触发到点的 schedule 触发器，同一分钟同一触发器只触发一次；
- ``start_scheduler / stop_scheduler``：宿主后台调度线程；
- 所有宿主状态/函数经 ``ps.*`` 动态访问，保持门面 re-export 与测试 monkeypatch 语义。
"""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime

logger = logging.getLogger("whaletalk.plugins")

_LAST_FIRE = {}       # (plugin_id, trigger_id, minute_key) -> True
_SCHED_STOP = threading.Event()
_SCHED_THREAD = None


def tick(now=None, *, run_async=True):
    """调度巡检：按 cron 触发到点的插件动作（同一分钟同一触发器只触发一次）。"""
    import plugin_system as ps
    try:
        import shared
    except Exception:  # noqa: BLE001 - 调度依赖不可用时跳过本轮
        return []
    now = now or datetime.now()
    minute_key = now.strftime("%Y%m%d%H%M")
    fired = []
    with ps._LOCK:
        root = ps.plugins_root()
        if not os.path.isdir(root):
            return []
        ids = [d for d in sorted(os.listdir(root))
               if ps._ID_RE.match(d) and os.path.isdir(os.path.join(root, d))]
        for pid in ids:
            if not ps._is_enabled(pid):
                continue
            try:
                manifest = ps._read_manifest(os.path.join(root, pid))
            except (OSError, ValueError):
                continue
            if ps.runtime_spec(manifest)["mode"] == "none":
                continue
            for t in ps.manifest_triggers(manifest):
                if t.get("type") != "schedule":
                    continue
                if not shared.cron_match(str(t.get("cron") or ""), now):
                    continue
                key = (pid, str(t.get("id")), minute_key)
                if _LAST_FIRE.get(key):
                    continue
                _LAST_FIRE[key] = True
                action = str(t.get("action") or t.get("id"))
                fired.append((pid, action, t))
    for pid, action, t in fired:
        args = {"scheduled_at": now.isoformat(timespec="seconds"), "trigger_id": t.get("id")}
        if run_async:
            threading.Thread(target=ps.invoke, args=(pid, action, args),
                             kwargs={"trigger": "schedule"}, daemon=True,
                             name=f"plugin-sched-{pid}").start()
        else:
            ps.invoke(pid, action, args, trigger="schedule")
    # 限制内存中的触发去重表
    if len(_LAST_FIRE) > 2000:
        cutoff = (now.timestamp() - 3600)
        for k in list(_LAST_FIRE):
            try:
                dt = datetime.strptime(k[2], "%Y%m%d%H%M")
                if dt.timestamp() < cutoff:
                    _LAST_FIRE.pop(k, None)
            except (ValueError, IndexError):
                _LAST_FIRE.pop(k, None)
    return [{"plugin_id": p, "action": a, "trigger_id": t.get("id")} for p, a, t in fired]


def _scheduler_loop():
    while not _SCHED_STOP.is_set():
        try:
            tick()
        except Exception:  # noqa: BLE001 - 单个调度周期异常不得终止调度线程
            logger.exception("插件定时调度周期异常")
        _SCHED_STOP.wait(15.0)


def start_scheduler():
    global _SCHED_THREAD
    import plugin_system as ps
    with ps._LOCK:
        if _SCHED_THREAD is not None and _SCHED_THREAD.is_alive():
            return
        _SCHED_STOP.clear()
        _SCHED_THREAD = threading.Thread(target=_scheduler_loop, daemon=True, name="plugin-scheduler")
        _SCHED_THREAD.start()


def stop_scheduler():
    global _SCHED_THREAD
    _SCHED_STOP.set()
    th = _SCHED_THREAD
    if th is not None and th.is_alive():
        try:
            th.join(timeout=2.0)
        except Exception:  # silent-except: 关闭时尽力等待，不阻塞退出
            pass
    _SCHED_THREAD = None


def reset_state():
    """测试隔离：清空触发去重表。"""
    _LAST_FIRE.clear()
