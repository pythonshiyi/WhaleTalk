"""插件 manifest 的纯函数声明解析（从 plugin_system.py 拆出的第一块核心）。

无全局状态、无 IO（除依赖元数据探测），供 plugin_system 门面 re-export 与
其它模块（events/doctor/distribution）直接复用。
"""
from __future__ import annotations

import re


def manifest_triggers(manifest):
    """规范化触发器列表：每项至少含 type/id/action (+ command/cron/path/topic)。"""
    out = []
    raw = manifest.get("triggers")
    if not isinstance(raw, list):
        return out
    for i, t in enumerate(raw):
        if not isinstance(t, dict):
            continue
        typ = str(t.get("type") or "").strip().lower()
        item = dict(t)
        item["type"] = typ
        if typ == "command":
            cmd = str(t.get("command") or t.get("id") or "").strip().lower()
            item["command"] = cmd
            item["id"] = str(t.get("id") or cmd).strip()
            item["action"] = str(t.get("action") or cmd).strip()
        elif typ in ("schedule", "webhook", "event"):
            tid = str(t.get("id") or t.get("topic") or t.get("action") or f"{typ}_{i}").strip()
            item["id"] = tid
            item["action"] = str(t.get("action") or tid).strip()
            if typ == "webhook":
                item["path"] = str(t.get("path") or tid).strip().strip("/")
            elif typ == "event":
                item["topic"] = str(t.get("topic") or tid).strip()
        out.append(item)
    return out


def manifest_permissions(manifest):
    p = manifest.get("permissions") if isinstance(manifest.get("permissions"), dict) else {}
    return {
        "tools": [str(x) for x in (p.get("tools") or []) if str(x).strip()],
        "secrets": [str(x) for x in (p.get("secrets") or []) if str(x).strip()],
        "net": bool(p.get("net")),
        "files": [str(x) for x in (p.get("files") or []) if str(x).strip()],
        # 插件 UI / 后端调用鲸语对话与 AI：默认允许，显式 false 才拒绝
        "ai": bool(p.get("ai", True)),
    }


def manifest_dependencies(manifest):
    """规范化插件声明的 pip 依赖列表。

    兼容两种写法：``["requests>=2.31"]`` 或 ``{"python": ["requests>=2.31"]}``
    （自带插件/旧清单使用后者）。
    """
    raw = manifest.get("dependencies") if isinstance(manifest, dict) else None
    if isinstance(raw, dict):
        raw = raw.get("python")
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if str(x or "").strip()]


def _dep_dist_name(spec):
    """从 pip 需求规格提取发行包名（去版本约束/extras）。"""
    m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", str(spec or ""))
    return m.group(1) if m else ""


def missing_dependencies(manifest):
    """返回尚未安装的依赖规格列表（按 importlib.metadata 检查发行包）。"""
    missing = []
    for spec in manifest_dependencies(manifest):
        dist = _dep_dist_name(spec)
        if not dist:
            missing.append(spec)
            continue
        try:
            import importlib.metadata as _md
            _md.version(dist)
        except Exception:  # noqa: BLE001 - 未安装/元数据不可读都按缺失处理
            missing.append(spec)
    return missing
