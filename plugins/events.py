"""宿主事件总线 + 插件事件触发器派发。

插件在 manifest.triggers 声明 ``{"type":"event","topic":"chat.message","action":"on_event"}``
即可订阅宿主事件；主题支持通配（``*`` / ``chat.*`` / ``*.message``，按 fnmatch 匹配）。
事件触发是**增量能力**：没有订阅者的主题零开销（只扫一遍已安装插件清单），
派发失败只记日志/最近调用记录，绝不影响宿主主流程。
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Dict, List

logger = logging.getLogger("whaletalk.plugins")


def _match_topic(pattern: str, topic: str) -> bool:
    import fnmatch
    pat = str(pattern or "").strip()
    if not pat:
        return False
    if pat == "*":
        return True
    return fnmatch.fnmatchcase(topic, pat)


def _collect_targets(topic: str) -> List[Dict[str, Any]]:
    """找出所有已启用插件中订阅了 topic 的事件触发器。"""
    import plugin_system as ps
    targets: List[Dict[str, Any]] = []
    for pid, manifest, _path, ok, _errs in ps._installed_records():
        if not ok or not ps._is_enabled(pid):
            continue
        for t in ps.manifest_triggers(manifest):
            if t.get("type") != "event":
                continue
            if not _match_topic(str(t.get("topic") or ""), topic):
                continue
            action = str(t.get("action") or "").strip()
            if not action:
                continue
            targets.append({"plugin_id": pid, "action": action,
                            "trigger_id": str(t.get("id") or "")})
    return targets


def emit_event(topic: str, payload: Any = None, *, source: str = "",
               wait: bool = False) -> Dict[str, Any]:
    """发布事件。wait=False 时异步派发（立即返回投递数）；wait=True 时同步收结果。"""
    topic = str(topic or "").strip()
    if not topic:
        return {"ok": False, "error": "事件主题不能为空", "topic": "", "delivered": 0}
    import plugin_system as ps
    event_id = uuid.uuid4().hex[:12]
    body = payload if isinstance(payload, dict) else ({"value": payload} if payload is not None else {})
    args = {"topic": topic, "payload": body, "source": str(source or ""),
            "event_id": event_id, "at": time.time()}
    try:
        targets = _collect_targets(topic)
    except Exception as e:  # noqa: BLE001 - 事件派发失败不得影响宿主主流程
        logger.warning("收集事件订阅者失败 %s：%s", topic, e)
        return {"ok": False, "error": str(e), "topic": topic, "delivered": 0}
    # 同步推给订阅插件的界面（whale.on("host.event", cb)）
    try:
        from plugins import ui_events as _ui
        _seen = set()
        for _t in targets:
            _pid = _t["plugin_id"]
            if _pid in _seen:
                continue
            _seen.add(_pid)
            _ui.publish(_pid, "host.event", {
                "topic": topic, "payload": body, "event_id": event_id,
                "source": str(source or ""),
            })
    except Exception as e:  # noqa: BLE001 - 界面事件推送失败不影响事件派发
        logger.debug("推送 host.event 到插件界面失败 %s：%s", topic, e)

    def _dispatch(t: Dict[str, Any]) -> Dict[str, Any]:
        try:
            res = ps.invoke(t["plugin_id"], t["action"], dict(args), trigger="event")
        except Exception as e:  # noqa: BLE001 - 单个订阅者失败不影响其他订阅者
            logger.warning("事件 %s 派发到 %s 异常：%s", topic, t["plugin_id"], e)
            return {"plugin_id": t["plugin_id"], "action": t["action"], "ok": False, "error": str(e)}
        return {"plugin_id": t["plugin_id"], "action": t["action"], "ok": bool(res.get("ok")),
                "result": res.get("result", ""), "error": res.get("error", ""),
                "duration_ms": res.get("duration_ms", 0)}

    if wait:
        results = [_dispatch(t) for t in targets]
        return {"ok": True, "topic": topic, "event_id": event_id,
                "delivered": len(results), "results": results}
    for t in targets:
        threading.Thread(target=_dispatch, args=(t,),
                         name=f"plugin-event-{t['plugin_id']}", daemon=True).start()
    return {"ok": True, "topic": topic, "event_id": event_id,
            "delivered": len(targets), "async": True}
