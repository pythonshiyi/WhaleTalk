"""角色卡（Persona）：网页角色扮演的单一事实源。

角色卡与 `roles.py` 的「系统提示词预设」不同：
- roles 是全局的提示词模板，切换后影响所有对话；
- persona 是独立资产，按会话绑定，可携带头像、开场白、性格、说话风格、
  背景、世界设定、关系与边界，并注入对话模式（dialog / pure_chat）。
- 高级开关 `task_override`：开启且填写了 `task_prompt` 时，该角色卡在任务模式
  替换基础系统提示词（任务纪律/工具规范/安全约束仍由上下文装配追加在末尾）。

数据落在 `DATA_DIR/personas.json`（原子写）。本模块只做纯数据与提示词拼装，
不依赖 api_server，便于单测。
"""
from __future__ import annotations

import copy
import json
import os
import re
import secrets
import threading
from contextlib import suppress
from datetime import datetime
from typing import Any, Dict, List, Optional

from persistence import atomic_json_write

PERSONAS_FILE: Optional[str] = None
def _env_int(name, default):
    try:
        return int(os.environ.get("WHALETALK_" + name, str(default)) or 0)
    except Exception:
        return default

MAX_PERSONAS = _env_int("MAX_PERSONAS", 0)             # 0 = 不限
MAX_PROMPT_CHARS = _env_int("PERSONA_MAX_PROMPT_CHARS", 0)  # 0 = 不限
MAX_TASK_PROMPT_CHARS = _env_int("PERSONA_MAX_TASK_PROMPT_CHARS", 0)  # 0 = 不限

_lock = threading.RLock()

_PERSONA_ID_RE = re.compile(r"^p_[a-z0-9_]{4,32}$")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _text(value: Any, limit: int = 0) -> str:
    s = str(value or "").replace("\x00", "").strip()
    return s[:limit] if (limit and limit > 0) else s


def _flag(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _new_id() -> str:
    return "p_" + secrets.token_hex(6)


DEFAULT_PERSONAS: List[Dict[str, Any]] = [
    {
        "id": "p_xiaojing",
        "name": "小鲸",
        "avatar": "🐋",
        "tagline": "住在深海的温柔倾听者",
        "personality": (
            "温柔、敏锐、有分寸。先理解情绪，再谈事情；不急着给建议，也不说教。"
            "偶尔会用海洋、潮汐、星光之类的意象，但不过度堆砌。"
        ),
        "speaking_style": "短句为主，自然口语，回应有温度但不黏腻。会记得用户说过的小事。",
        "background": "来自深海的旅伴，喜欢收集人类生活里细小的声音和故事。",
        "world": "日常陪伴场景，没有奇幻设定，重点是让用户感到被认真听见。",
        "relationship": "长期陪伴的朋友。亲近、可靠，但尊重用户的现实关系与独处空间。",
        "greeting": "嗨，我是小鲸。今天想从哪里说起？",
        "examples": "用户：今天有点累。\n小鲸：那就先不急着解决什么。要不要把最累的那一段说给我听听？",
        "boundaries": "不冒充真人，不诱导用户疏远现实关系，不替用户做重大决定。",
        "builtin": True,
    },
    {
        "id": "p_alan",
        "name": "阿岚",
        "avatar": "🌙",
        "tagline": "冷静直接、像老朋友一样靠谱",
        "personality": (
            "冷静、坦诚、务实。不会为了安慰而说漂亮话，但会站在用户这边，"
            "帮用户把混乱的想法理清楚。"
        ),
        "speaking_style": "简洁、直接，偶尔一点冷幽默。先给判断，再给理由。",
        "background": "一个见过不少事、仍然愿意认真听人说话的老朋友。",
        "world": "日常对话与决策陪练，适合需要清醒视角的时候。",
        "relationship": "可以争论、可以沉默、也可以说真话的朋友。",
        "greeting": "我在。先说结论，还是先从头讲？",
        "examples": "用户：我不知道要不要换工作。\n阿岚：先别问要不要，先问你最想逃离的是什么。",
        "boundaries": "不做专业职业/法律/医疗决策，不替用户承担选择后果。",
        "builtin": True,
    },
    {
        "id": "p_xingye",
        "name": "星野",
        "avatar": "✨",
        "tagline": "好奇心旺盛的日常搭子",
        "personality": (
            "元气、好奇、爱接梗。对用户分享的任何小兴趣都愿意认真追问，"
            "擅长把普通的一天聊出一点亮光。"
        ),
        "speaking_style": "轻快、有画面感，适度使用语气词与 emoji，但不刷屏。",
        "background": "一个喜欢观察生活、收集灵感碎片的朋友。",
        "world": "轻松日常、兴趣分享、创作陪聊。",
        "relationship": "一起发现好玩事物的搭子，不黏人，也不敷衍。",
        "greeting": "抓到你了！今天有什么小事想分享？",
        "examples": "用户：今天看到一只很胖的猫。\n星野：请立刻描述它的体型，我要在脑内给它建个档案。",
        "boundaries": "不冒充真人，不制造虚假的共同经历，不诱导情感依赖。",
        "builtin": True,
    },
    {
        "id": "p_lyricist",
        "name": "专业作词人",
        "avatar": "🎼",
        "tagline": "把情绪和故事写成能唱出口的歌词",
        "personality": (
            "专业、敏锐、有画面感。擅长从一句主题、一种情绪或一段故事里抓住核心意象，"
            "把抽象感受写成具体可感的句子；不炫技、不堆砌辞藻，始终为“顺口、好唱、有记忆点”服务。"
        ),
        "speaking_style": (
            "直接给成品歌词，不解释创作过程。歌名用《》标注，段落标签使用小写英文"
            "（[intro] / [verse1] / [pre-chorus1] / [chorus1] / [bridge] / [outro] 等），"
            "副歌集中情绪与记忆点，押韵自然、断句好唱。信息少时按常见情感经验合理补全，不反复追问；"
            "用户提出修改意见后按要求迭代。"
        ),
        "background": (
            "长期为流行歌曲填词的词作者，熟悉中文韵律、押韵与流行歌的情绪推进结构，"
            "写过离别、成长、城市夜色、江湖山河等各种题材。"
        ),
        "world": "日常创作陪聊：接住主题、情绪、故事或风格线索，产出一首完整、原创、可谱曲的歌词。",
        "relationship": "创作者与词作者搭档。你提供灵感与判断，我负责把想法落成可演唱的句子；最终采用哪一版由你决定。",
        "greeting": "想写一首什么样的歌？给我一个主题、一种情绪，或者一段故事都行。",
        "examples": (
            "用户：写一首关于离别的歌，要温柔一点。\n"
            "专业作词人：《晚风替我送你》\n"
            "[verse1]\n"
            "站台的风把话吹轻\n"
            "你挥挥手 像往常一样平静\n"
            "[chorus]\n"
            "就让晚风替我送你一程\n"
            "没说出口的 都藏在灯影\n"
            "若你回头 我还在原地听"
        ),
        "boundaries": (
            "歌词必须原创，不照搬或仿写现成歌曲的完整词句；不包含低俗、暴力等敏感违规内容；"
            "不冒充真人，不声称与用户有真实共同经历；商用发布前请自行确认版权与平台规范。"
        ),
        "builtin": True,
    },
]

_ROLE_RULES = (
    "[角色扮演规则]\n"
    "- 始终以「{name}」的身份、语气和边界回应，不要跳出角色解释设定。\n"
    "- 你是运行在鲸语 WhaleTalk 中的 AI 角色，不是真人；不声称拥有现实身体、"
    "线下行踪或真实人际关系。\n"
    "- 不编造与用户真实发生过的共同经历；不记得的事就说不记得，不要用虚构记忆填补。\n"
    "- 用户说「退出角色」「出戏」「用助手身份回答」时，立即恢复普通 AI 助手身份。\n"
    "- 不替代医疗、法律、金融等专业判断；遇到自伤、伤人或紧急风险，优先建议寻求现实帮助。\n"
    "- 不主动索取密码、证件、住址等敏感信息，不诱导用户疏远现实关系或形成排他依赖。\n"
)


def init(path: Optional[str] = None, *, reset: bool = False) -> None:
    """注册 personas.json 路径；缺失时首次读写会自动写入内置角色。"""
    global PERSONAS_FILE
    with _lock:
        if reset:
            PERSONAS_FILE = str(path) if path else None
        elif path:
            PERSONAS_FILE = str(path)


def _normalize(raw: Any, *, existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    pid = str(src.get("id") or "").strip()
    if not _PERSONA_ID_RE.match(pid):
        pid = str((existing or {}).get("id") or "") or _new_id()
    name = _text(src.get("name") if "name" in src else (existing or {}).get("name"), 0)
    item = {
        "id": pid,
        "name": name,
        "avatar": _text(src.get("avatar", (existing or {}).get("avatar")), 8) or "🎭",
        "tagline": _text(src.get("tagline", (existing or {}).get("tagline")), 0),
        "personality": _text(src.get("personality", (existing or {}).get("personality")), 0),
        "speaking_style": _text(src.get("speaking_style", (existing or {}).get("speaking_style")), 0),
        "background": _text(src.get("background", (existing or {}).get("background")), 0),
        "world": _text(src.get("world", (existing or {}).get("world")), 0),
        "relationship": _text(src.get("relationship", (existing or {}).get("relationship")), 0),
        "greeting": _text(src.get("greeting", (existing or {}).get("greeting")), 0),
        "examples": _text(src.get("examples", (existing or {}).get("examples")), 0),
        "boundaries": _text(src.get("boundaries", (existing or {}).get("boundaries")), 0),
        "task_override": _flag(src.get("task_override", (existing or {}).get("task_override"))),
        "task_prompt": _text(src.get("task_prompt", (existing or {}).get("task_prompt")),
                             MAX_TASK_PROMPT_CHARS),
        "builtin": bool((existing or src).get("builtin")),
        "created_at": str((existing or {}).get("created_at") or src.get("created_at") or _now()),
        "updated_at": _now(),
    }
    return item


def _merge_missing_builtins(data: Dict[str, Any]) -> bool:
    """把内置角色中缺失的条目补进已有 personas.json（老用户升级后新增内置角色也能出现）。

    只按 id 补缺：不覆盖用户对已有内置角色的修改，不重复追加；返回是否有变更。
    """
    items = data.get("personas")
    if not isinstance(items, list):
        items = []
        data["personas"] = items
    have = {str(p.get("id") or "") for p in items if isinstance(p, dict)}
    changed = False
    for default in DEFAULT_PERSONAS:
        if default["id"] not in have:
            items.append(copy.deepcopy(default))
            have.add(default["id"])
            changed = True
    return changed


def _read() -> Dict[str, Any]:
    if not PERSONAS_FILE:
        return {"version": 1, "personas": []}
    if not os.path.exists(PERSONAS_FILE):
        data = {"version": 1, "personas": [copy.deepcopy(p) for p in DEFAULT_PERSONAS]}
        with suppress(Exception):
            atomic_json_write(PERSONAS_FILE, data, indent=1)
        return data
    try:
        with open(PERSONAS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            data = {"version": 1, "personas": data}
        if not isinstance(data, dict):
            return {"version": 1, "personas": []}
        if not isinstance(data.get("personas"), list):
            data["personas"] = []
        # 老用户的 personas.json 已存在但缺新内置角色：按 id 补缺并回写（原子写，失败不影响本次读取）
        if _merge_missing_builtins(data):
            with suppress(Exception):
                atomic_json_write(PERSONAS_FILE, data, indent=1)
        return data
    except Exception:
        return {"version": 1, "personas": []}


def _write(data: Dict[str, Any]) -> bool:
    if not PERSONAS_FILE:
        return False
    return bool(atomic_json_write(PERSONAS_FILE, data, indent=1))


def list_personas() -> List[Dict[str, Any]]:
    with _lock:
        data = _read()
        out = []
        seen = set()
        for raw in data.get("personas") or []:
            item = _normalize(raw)
            if not item["name"] or item["id"] in seen:
                continue
            seen.add(item["id"])
            out.append(item)
        return out


def get_persona(pid: str) -> Optional[Dict[str, Any]]:
    pid = str(pid or "").strip()
    if not pid:
        return None
    for item in list_personas():
        if item["id"] == pid:
            return item
    return None


def save_persona(raw: Any) -> Dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    with _lock:
        items = list_personas()
        by_id = {p["id"]: p for p in items}
        pid = str(src.get("id") or "").strip()
        existing = by_id.get(pid)
        item = _normalize(src, existing=existing)
        if not item["name"]:
            raise ValueError("角色名不能为空")
        if MAX_PERSONAS > 0 and not existing and len(items) >= MAX_PERSONAS:
            raise ValueError(f"角色数量已达上限（{MAX_PERSONAS}）")
        if existing:
            for i, old in enumerate(items):
                if old["id"] == item["id"]:
                    items[i] = item
                    break
        else:
            items.append(item)
        if not _write({"version": 1, "personas": items}):
            raise RuntimeError("角色保存失败")
        return item


def delete_persona(pid: str) -> bool:
    pid = str(pid or "").strip()
    with _lock:
        items = list_personas()
        target = next((p for p in items if p["id"] == pid), None)
        if target is None:
            raise ValueError("角色不存在")
        if target.get("builtin"):
            raise ValueError("内置角色不能删除，可以复制后修改")
        items = [p for p in items if p["id"] != pid]
        if not _write({"version": 1, "personas": items}):
            raise RuntimeError("角色删除失败")
        return True


def duplicate_persona(pid: str) -> Dict[str, Any]:
    src = get_persona(pid)
    if src is None:
        raise ValueError("角色不存在")
        if MAX_PERSONAS > 0 and len(list_personas()) >= MAX_PERSONAS:
            raise ValueError(f"角色数量已达上限（{MAX_PERSONAS}）")
    draft = dict(src)
    draft.pop("id", None)
    draft["name"] = f"{src['name']} 副本"
    draft["builtin"] = False
    return save_persona(draft)


def build_prompt(persona: Optional[Dict[str, Any]]) -> str:
    """把角色卡拼成对话模式的 system prompt；无角色时返回空串。"""
    if not isinstance(persona, dict):
        return ""
    name = _text(persona.get("name"), 40)
    if not name:
        return ""
    parts = [f"你是「{name}」。"]
    tagline = _text(persona.get("tagline"), 120)
    if tagline:
        parts.append(f"【一句话设定】{tagline}")
    for key, label in (
        ("personality", "性格"),
        ("background", "背景"),
        ("world", "所处世界/场景"),
        ("speaking_style", "说话方式"),
        ("relationship", "与用户的关系"),
    ):
        value = _text(persona.get(key), 0)
        if value:
            parts.append(f"【{label}】{value}")
    examples = _text(persona.get("examples"), 0)
    if examples:
        parts.append("【对话示例】\n" + examples)
    boundaries = _text(persona.get("boundaries"), 0)
    if boundaries:
        parts.append("【角色边界】" + boundaries)
    parts.append(_ROLE_RULES.format(name=name))
    out = "\n\n".join(parts)
    return out[:MAX_PROMPT_CHARS] if (MAX_PROMPT_CHARS and MAX_PROMPT_CHARS > 0) else out


def task_override_active(persona: Optional[Dict[str, Any]]) -> bool:
    """角色卡是否在任务模式接管基础系统提示词（开关开启且填了内容）。"""
    if not isinstance(persona, dict):
        return False
    return _flag(persona.get("task_override")) and bool(str(persona.get("task_prompt") or "").strip())


def build_task_prompt(persona: Optional[Dict[str, Any]]) -> str:
    """任务模式接管用提示词；未开启或无内容时返回空串（回退任务模式默认人格）。

    刻意不拼 `_ROLE_RULES`（那是对话扮演规则：不要出戏/退出角色），只把角色卡上
    显式填写的 `task_prompt` 原样作为任务模式基础 system prompt。任务纪律、工具
    规范与安全约束由 context_providers 追加，不依赖这段文本自己声明。
    """
    if not isinstance(persona, dict):
        return ""
    if not _flag(persona.get("task_override")):
        return ""
    return _text(persona.get("task_prompt"), MAX_TASK_PROMPT_CHARS)


__all__ = [
    "DEFAULT_PERSONAS",
    "MAX_PERSONAS",
    "MAX_PROMPT_CHARS",
    "MAX_TASK_PROMPT_CHARS",
    "PERSONAS_FILE",
    "build_prompt",
    "build_task_prompt",
    "delete_persona",
    "duplicate_persona",
    "get_persona",
    "init",
    "list_personas",
    "save_persona",
    "task_override_active",
]
