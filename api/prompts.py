"""指令库（提示词资产）域：规范化、读写、排序、导入、启用、恢复内置

P1-1 迁出：原 api_server.py 第 1630-1821 行；api_server 端显式 re-export，
外部仍可经 api_server.<name> / api_server._Handler 访问。本模块内对 api_server 模块级
全局（路径、开关、日志器、其它 helper）一律经 `_s.<NAME>` 在调用期读取——测试
monkeypatch api_server.X 依然生效；区域内部互相引用的名保持本地。
"""
from __future__ import annotations

import api_server as _s


# ── 指令库（prompts.json：用户指令 + 内置指令，统一管理与调用）──────────
# 数据模型向后兼容：老数据仅 {name, text}，缺字段一律补默认值（绝不丢数据）。
_PROMPT_MAX_TEXT = 0  # 0 = 不限
_PROMPT_MAX_NAME = 0  # 0 = 不限


def _prompt_new_id():
    import uuid
    return "p_" + uuid.uuid4().hex[:10]


def _prompt_normalize(p):
    """规范化单条指令：老数据（仅 name/text）自动补全新字段。"""
    if not isinstance(p, dict):
        return None
    name = str(p.get("name") or "").strip()
    if _s._PROMPT_MAX_NAME and _s._PROMPT_MAX_NAME > 0:
        name = name[:_s._PROMPT_MAX_NAME]
    if not name:
        return None
    try:
        cnt = int(p.get("use_count") or 0)
    except (TypeError, ValueError):
        cnt = 0
    sc = str(p.get("shortcut") or "").strip()
    if sc and not sc.startswith("/"):
        sc = "/" + sc.lstrip("/")
    item = {
        "id": str(p.get("id") or "").strip() or _s._prompt_new_id(),
        "name": name,
        "text": (str(p.get("text") or "")[:_s._PROMPT_MAX_TEXT] if (_s._PROMPT_MAX_TEXT and _s._PROMPT_MAX_TEXT > 0) else str(p.get("text") or "")),
        "desc": str(p.get("desc") or "").strip(),
        "category": str(p.get("category") or "").strip() or "未分类",
        "tags": [str(t).strip() for t in (p.get("tags") or []) if str(t).strip()],
        "icon": str(p.get("icon") or "").strip(),
        "shortcut": sc,
        "enabled": p.get("enabled", True) is not False,
        "auto_send": bool(p.get("auto_send")),
        "use_count": max(0, cnt),
        "created": str(p.get("created") or ""),
        "updated": str(p.get("updated") or ""),
    }
    from datetime import datetime
    now = datetime.now().isoformat(timespec="seconds")
    if not item["created"]:
        item["created"] = now
    item["updated"] = now
    return item


def _prompts_load_user():
    """用户指令（prompts.json），已规范化。"""
    import stores
    items = stores.load_json_list(_s.PROMPTS_PATH)
    out = []
    for p in items:
        n = _s._prompt_normalize(p)
        if n:
            out.append(n)
    return out


def _prompts_builtin():
    """内置指令（config_defaults.BUILTIN_PROMPTS）：只读，可复制为我的指令。"""
    import config_defaults as cd
    out = []
    for p in list(getattr(cd, "BUILTIN_PROMPTS", []) or []):
        n = _s._prompt_normalize(p)
        if n:
            n["builtin"] = True
            out.append(n)
    return out


def _prompts_full():
    """内置 + 用户（内置在前，带 builtin 标记）。"""
    return _s._prompts_builtin() + _s._prompts_load_user()


def _prompts_save_user(items):
    import stores
    clean = []
    for p in items:
        n = _s._prompt_normalize(p)
        if n:
            n.pop("builtin", None)
            clean.append(n)
    stores.save_json_list(_s.PROMPTS_PATH, clean)
    return clean


def _prompts():
    """指令列表（内置 + 用户）。"""
    return {"prompts": _s._prompts_full()}


def _prompt_upsert(body):
    """新增/修改单条用户指令（按 id 定位；无 id 或 id 不存在则新建）。"""
    p = body.get("prompt")
    if not isinstance(p, dict):
        return None, "prompt 必须是对象"
    items = _s._prompts_load_user()
    n = _s._prompt_normalize(p)
    if not n:
        return None, "指令名称不能为空"
    pid = str(p.get("id") or "").strip()
    hit = False
    for i, old in enumerate(items):
        if old["id"] == pid:
            n["created"] = old.get("created") or n["created"]
            n["use_count"] = old.get("use_count", 0)
            items[i] = n
            hit = True
            break
    if not hit:
        items.append(n)
    _s._prompts_save_user(items)
    return {"ok": True, "id": n["id"], "created": not hit}, None


def _prompt_delete(body):
    """删除单条用户指令（内置指令不可删）。"""
    pid = str(body.get("id") or "").strip()
    if not pid:
        return None, "id 必填"
    items = _s._prompts_load_user()
    left = [p for p in items if p["id"] != pid]
    if len(left) == len(items):
        return None, "未找到该指令（内置指令不可删除）"
    _s._prompts_save_user(left)
    return {"ok": True}, None


def _prompts_reorder(body):
    """排序：按给定 id 顺序重排用户指令（未列出的保持相对顺序附在末尾）。"""
    ids = body.get("ids")
    if not isinstance(ids, list):
        return None, "ids 必须是列表"
    items = _s._prompts_load_user()
    by_id = {p["id"]: p for p in items}
    out = [by_id.pop(i) for i in ids if i in by_id]
    out += [p for p in items if p["id"] in by_id]
    _s._prompts_save_user(out)
    return {"ok": True}, None


def _prompts_import(body):
    """导入指令：mode=merge（默认，跳过同名）/ replace（覆盖全部用户指令）。"""
    incoming = body.get("prompts")
    if not isinstance(incoming, list):
        return None, "prompts 必须是列表"
    mode = str(body.get("mode") or "merge").strip().lower()
    items = _s._prompts_load_user()
    if mode == "replace":
        items = []
    added = 0
    for p in incoming:
        n = _s._prompt_normalize(p)
        if not n:
            continue
        if mode == "merge" and any(x["name"] == n["name"] for x in items):
            continue
        items.append(n)
        added += 1
    _s._prompts_save_user(items)
    return {"ok": True, "added": added, "total": len(items)}, None


def _prompt_use(body):
    """使用计数（常用指令置顶排序用）。"""
    pid = str(body.get("id") or "").strip()
    items = _s._prompts_load_user()
    for p in items:
        if p["id"] == pid:
            p["use_count"] = int(p.get("use_count") or 0) + 1
            break
    _s._prompts_save_user(items)
    return {"ok": True}, None


def _prompts_restore_builtin():
    """恢复内置指令：只补缺失项（按名称），绝不覆盖用户已有/改动过的指令。"""
    import config_defaults as cd
    items = _s._prompts_load_user()
    have = {p["name"] for p in items}
    added = 0
    for p in list(getattr(cd, "BUILTIN_PROMPTS", []) or []):
        n = _s._prompt_normalize(p)
        if n and n["name"] not in have:
            items.append(n)
            have.add(n["name"])
            added += 1
    _s._prompts_save_user(items)
    return {"ok": True, "added": added}, None

