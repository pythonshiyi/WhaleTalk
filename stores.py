"""本地 JSON 数据存取（最近产物/调度/会话/通用列表）。

从 main.py 中拆出，统一使用 persistence.atomic_json_write 保证原子写。
经验库（成功模式/失败记忆/任务日志）已整体移除。
"""
import functools
import hashlib
import json
import logging
import os
import re
import threading
import time

from persistence import atomic_json_write

logger = logging.getLogger("whaletalk.stores")

# 读—改—写复合操作串行化：原子写只保证文件不写坏，不防「两个并发写各自基于旧快照
# 覆盖对方的更新」（丢更新）。这里用可重入锁把所有变更操作串起来；纯读路径不加锁
# （原子写保证读者只会看到完整旧/新文件）。_append_archive 等在锁内调用，RLock 可重入。
_STORE_LOCK = threading.RLock()


def _locked(fn):
    @functools.wraps(fn)
    def _w(*a, **k):
        with _STORE_LOCK:
            return fn(*a, **k)
    return _w


def load_json_list(path):
    """通用 JSON 数组读取（指令库/角色表等；不再用于经验库）。"""
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
    except Exception:
        logger.exception("读取 JSON 列表失败：%s", path)
    return []


def save_json_list(path, items):
    return atomic_json_write(path, items)


def load_recent(path):
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [str(x) for x in data if str(x).strip()]
    except Exception:
        logger.exception("读取最近产物失败")
    return []


def save_recent(path, recent):
    return atomic_json_write(path, recent)


def load_favs(path):
    """读取文件收藏（路径列表）。"""
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [str(x) for x in data if str(x).strip()]
    except Exception:
        logger.exception("读取文件收藏失败")
    return []


def save_favs(path, favs):
    return atomic_json_write(path, favs)


@_locked
def toggle_fav(path, favs_path, max_favs=100):
    """收藏/取消收藏一个路径，返回 (是否已收藏, 新收藏列表)。"""
    favs = load_favs(favs_path)
    p = str(path or "").strip()
    if not p:
        return False, favs
    try:
        p = os.path.abspath(p)
    except Exception:
        pass
    if p in favs:
        favs = [x for x in favs if x != p]
    else:
        favs.append(p)
        if len(favs) > max_favs:
            favs = favs[-max_favs:]
    save_favs(favs_path, favs)
    return (p in favs), favs













# ── 失败模式生命周期（记录 → 复现计数 → 修复验证 → 归档）──────────────────
# 失败记忆必须能"过期"。历史案例：某次 list_dir 因 evolutions 目录不存在而失败，
# 该条被永久写入失败模式并持续注入上下文；目录补建后它仍在注入——AI 被自己的
# 过期记忆反复误导。故失败条目需要指纹（同类归并）、复现计数、消解状态与归档。


# 归一化规则：抹掉随环境/时间漂移的噪声，保留语义。
# 注意顺序——先去路径/时间，再折叠空白；数字只归一 "line N"，
# 其余数字（HTTP 404 / 500、端口）必须保留，否则不同错误会被错误归并。
_FP_RULES = (
    (re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?"), "<ts>"),
    (re.compile(r"[A-Za-z]:\\[^\s\"'<>|]*"), "<path>"),           # Windows 绝对路径
    (re.compile(r"(?<![:/\w])/(?:[\w.\-]+/)+[\w.\-]*"), "<path>"),  # POSIX 路径（排除 URL）
    (re.compile(r"\b(?:line|行)\s*\d+", re.I), "line <n>"),
    (re.compile(r"\b[0-9a-f]{16,}\b", re.I), "<id>"),
    (re.compile(r"0x[0-9a-f]+", re.I), "<hex>"),
    (re.compile(r"[\"'`][^\"'`\r\n]{0,120}[\"'`]"), "<q>"),
    (re.compile(r"\s+"), " "),
)


def _now(now=None):
    return now or time.strftime("%Y-%m-%d %H:%M:%S")






# ── 失败诊断（观测层）──────────────────────────────────────────────────
# 目标：让失败记录从「失败了什么」升级为「模型错在哪、怎么错的」——
# 供持续观测（哪些工具高频失败、哪类错、常见误传），让后续可靠性优化有数据支撑。
# 设计：**只加信息，不改指纹与生命周期语义**；分类纯文本判定、无副作用、不抛异常。
_DIAG_ARG_RE = re.compile(r"unexpected keyword argument '([^']+)'")
_DIAG_MISSING_RE = re.compile(r"missing \d+ required positional argument[s]?: (.+)")







@_locked






@_locked


@_locked


@_locked


@_locked












def load_memory(path):
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("enabled", False)
                data.setdefault("facts", [])
                return data
    except Exception:
        logger.exception("读取长期记忆失败")
    return {"enabled": False, "facts": []}


def save_memory(path, data):
    return atomic_json_write(path, data, indent=2)


def load_schedules(path):
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
    except Exception:
        logger.exception("读取定时任务失败")
    return []


def save_schedules(path, schedules):
    return atomic_json_write(path, schedules, indent=2)
