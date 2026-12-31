"""宿主 → 插件界面事件队列（worker 用 host.ui.emit 发布，前端轮询消费）。

- 每个插件一个环形队列（最近 200 条），另有 ``*`` 广播队列；
- 事件带全局单调递增 seq，前端用 since 游标增量拉取；
- ``since=-1`` 只返回当前游标、不回放历史（页面首次挂载时对齐用）。
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Dict, List

_LOCK = threading.RLock()
_SEQ = 0
_MAX = 200
_EVENTS: Dict[str, deque] = {}


def publish(plugin_id: str, event: str, data: Any = None) -> Dict[str, Any]:
    """发布事件到指定插件界面队列（plugin_id='*' 表示广播给所有插件界面）。"""
    global _SEQ
    pid = str(plugin_id or "*")
    with _LOCK:
        _SEQ += 1
        ev = {"seq": _SEQ, "event": str(event or ""), "data": data, "ts": time.time()}
        q = _EVENTS.get(pid)
        if q is None:
            q = deque(maxlen=_MAX)
            _EVENTS[pid] = q
        q.append(ev)
        return dict(ev)


def poll(plugin_id: str, since: int = 0, limit: int = 200) -> Dict[str, Any]:
    """拉取 plugin_id 的增量事件（包含 '*' 广播）。since=-1 时只返回当前游标。"""
    pid = str(plugin_id or "")
    try:
        since_i = int(since)
    except (TypeError, ValueError):
        since_i = 0
    try:
        lim = int(limit or 200)
    except (TypeError, ValueError):
        lim = 200
    with _LOCK:
        keys = ["*"] if not pid or pid == "*" else [pid, "*"]
        pool: List[Dict[str, Any]] = []
        for k in keys:
            q = _EVENTS.get(k)
            if q:
                pool.extend(q)
        if since_i < 0:
            cursor = max((e["seq"] for e in pool), default=_SEQ)
            return {"ok": True, "plugin_id": pid, "events": [], "cursor": cursor}
        events = [dict(e) for e in pool if e["seq"] > since_i]
        events.sort(key=lambda e: e["seq"])
        if lim > 0:
            events = events[:lim]
        cursor = events[-1]["seq"] if events else since_i
        return {"ok": True, "plugin_id": pid, "events": events, "cursor": cursor}
