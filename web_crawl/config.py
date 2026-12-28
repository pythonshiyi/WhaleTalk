"""配置层：内置默认信源 + data/web_crawl/sources.json 用户覆盖 + 健康阈值。

用户文件只写要覆盖的键（深合并）：sources 按 id 合并（同 id 覆盖字段，新 id 追加，
enabled=false 停用）。抓哪些站、限速多少属于用户偏好，归配置层；正文多短算无效、
近重复阈值多少属于硬边界，归代码（不开放覆盖，避免调参把质量门调穿）。
"""
from __future__ import annotations

import copy
import json
import logging
import os

logger = logging.getLogger("web_crawl.config")

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DIR = os.path.join(_ROOT, "data", "web_crawl")
DEFAULT_CONFIG_PATH = os.path.join(DEFAULT_DIR, "sources.json")

# 硬边界：不随用户配置变化
MIN_CONTENT_CHARS_FLOOR = 40          # 正文低于此值无条件拒收
DUP_HAMMING_THRESHOLD = 3             # SimHash-64 海明距离 ≤3 判近重复
CHUNK_SIZE = 600
CHUNK_OVERLAP = 80

REQUEST_DEFAULTS = {
    "rps": 1.0,                       # 每域名每秒请求数（令牌桶；进程内生效，多进程并发各自计数）
    "timeout": 10,                    # 单次请求超时（秒，夹在 1–120）；经 _fetch_url_raw 透传给 _safe_stream
    "max_retries": 2,                 # 失败重试次数（指数退避 + 抖动）
    "backoff_base": 1.5,              # 退避基数（秒）
    "blocked_backoff_base": 5.0,      # 429/503/403 时更大的退避基数
    "respect_robots": True,           # 抓取前检查 robots.txt
    "robots_ttl_minutes": 60,         # robots 允许/禁止判定的缓存时长（过期重新抓取）
    "robots_unreachable_ttl_minutes": 10,  # robots.txt 不可达时的短缓存（避免每轮重试）
    "bot_name": "WhaleTalkBot",       # robots.txt 判定用的爬虫标识
    "use_blocked": False,             # 直连失败时是否走 fetch_blocked（仅用户显式开启的出境源）
    "user_agent": (                   # 经 _fetch_url_raw(headers=...) 生效；留空 = 出口默认 UA
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
}

HEALTH_DEFAULTS = {
    "window_runs": 10,                # 健康表只看最近 N 轮
    "min_runs_for_action": 3,         # 少于 N 轮只观察不处置
    "min_success_rate": 0.5,          # 成功率低于此值 → 自动暂停
    "pause_minutes": 180,             # 自动暂停时长
    "parse_fail_rate_alert": 0.3,     # 解析失败率高于此值 → 模板漂移告警
    "blocked_rate_alert": 0.3,        # 封禁/限流占比高于此值 → 降频告警
    "low_yield_new_rate": 0.02,       # 新增率长期低于此值 → 低产出建议停用
    "low_yield_min_runs": 5,
}

DEFAULT_SOURCES = [
    {
        "id": "ruanyifeng",
        "name": "阮一峰的网络日志",
        "kind": "rss",
        "url": "https://www.ruanyifeng.com/blog/atom.xml",
        "enabled": True,
        "min_interval_minutes": 180,
        "recrawl_minutes": 1440,
        "max_items_per_run": 12,
        "detail": False,              # Atom content 自带全文，不需要逐篇再抓详情页
        "min_content_chars": 120,
        "extract": {"content": [], "title": [], "use_jsonld": False},
    },
    {
        "id": "solidot",
        "name": "Solidot 奇客资讯",
        "kind": "rss",
        "url": "https://www.solidot.org/index.rss",
        "enabled": True,
        "min_interval_minutes": 60,
        "recrawl_minutes": 360,
        "max_items_per_run": 15,
        "detail": False,              # RSS description 自带摘要正文（约 200-400 字）
        "min_content_chars": 80,
        "extract": {"content": [], "title": [], "use_jsonld": False},
    },
]

DEFAULT_CONFIG = {
    "request": REQUEST_DEFAULTS,
    "health": HEALTH_DEFAULTS,
    "sources": DEFAULT_SOURCES,
}


def _deep_merge(base, override):
    """dict 递归合并；其它类型（含 list）由 override 整体替换。"""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return copy.deepcopy(override)
    out = copy.deepcopy(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def data_dir() -> str:
    """数据目录：环境变量 > <运行时数据目录>/web_crawl（测试用 WHALETALK_WEB_CRAWL_DIR 隔离）。

    运行时数据目录由 runtime 统一解析：便携/源码版=<程序目录>/data（与 DEFAULT_DIR 等价），
    安装版=%LOCALAPPDATA%/WhaleTalk/data（避免写进只读的程序目录）。
    """
    env = os.environ.get("WHALETALK_WEB_CRAWL_DIR")
    if env:
        return env
    try:
        import runtime
        rt_dir = runtime.get_runtime().data_dir
        if rt_dir:
            return os.path.join(rt_dir, "web_crawl")
    except Exception:  # silent-except: 独立脚本/单测无 runtime 时回落仓库旁默认目录
        pass
    return DEFAULT_DIR


def config_path() -> str:
    return os.path.join(data_dir(), "sources.json")


def db_path() -> str:
    return os.path.join(data_dir(), "index.db")


def snapshot_dir() -> str:
    return os.path.join(data_dir(), "snapshots")


def _merge_sources(base_sources, user_sources):
    """按 id 合并：同 id 覆盖字段，新 id 追加，保持内置顺序。"""
    out = [copy.deepcopy(s) for s in base_sources]
    index = {s.get("id"): i for i, s in enumerate(out)}
    for item in user_sources or []:
        if not isinstance(item, dict) or not str(item.get("id") or "").strip():
            logger.warning("忽略缺少 id 的用户信源配置：%r", item)
            continue
        sid = item["id"]
        if sid in index:
            out[index[sid]] = _deep_merge(out[index[sid]], item)
        else:
            merged = copy.deepcopy(item)
            merged.setdefault("enabled", True)
            out.append(merged)
            index[sid] = len(out) - 1
    return out


def load_config(path: str | None = None) -> dict:
    """默认配置 + 用户文件（缺文件/坏文件均降级为默认并记日志，不抛给调用方）。"""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    p = path or config_path()
    if not os.path.exists(p):
        return cfg
    try:
        with open(p, encoding="utf-8") as f:
            user = json.load(f)
    except Exception:
        logger.exception("读取 web_crawl 用户配置失败，回退默认配置：%s", p)
        return cfg
    if not isinstance(user, dict):
        logger.warning("web_crawl 用户配置必须是对象，已忽略：%s", p)
        return cfg
    request = user.get("request") if isinstance(user.get("request"), dict) else {}
    health = user.get("health") if isinstance(user.get("health"), dict) else {}
    cfg["request"] = _deep_merge(cfg["request"], request)
    cfg["health"] = _deep_merge(cfg["health"], health)
    if isinstance(user.get("sources"), list):
        cfg["sources"] = _merge_sources(cfg["sources"], user["sources"])
    return cfg


def resolve_sources(cfg: dict, selector: str = "") -> list[dict]:
    """按 id / 名称 / 逗号分隔列表筛信源；空选择器返回全部（含停用项，由调用方判定）。"""
    sources = [s for s in (cfg.get("sources") or []) if isinstance(s, dict) and s.get("id")]
    sel = str(selector or "").strip()
    if not sel:
        return sources
    wanted = [x.strip().lower() for x in sel.replace("，", ",").split(",") if x.strip()]
    picked = []
    for s in sources:
        sid = str(s.get("id") or "").lower()
        name = str(s.get("name") or "").lower()
        if any(w == sid or w in name for w in wanted):
            picked.append(s)
    return picked
