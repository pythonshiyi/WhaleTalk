# -*- coding: utf-8 -*-
"""全站 AI 活动搜集（ai_activity_finder）。

定位：用搜索引擎（百度 / 360 / 必应 / 搜狗微信）全网搜集最新的 AI 相关活动信息——
比赛大赛、作品/案例征集、福利免费领（含「领鸡蛋」类）、注册邀请奖励、内测试用、
沙龙直播课程、招募扶持计划等，解析原文链接与发布时间，本地去重沉淀并支持收藏/忽略/已参与。

只做信息搜集与整理：不自动报名、不登录任何账号、不调用大模型。
数据：data/activities.json、data/settings.json、data/run_log.json
"""
from __future__ import annotations

import concurrent.futures as cf
import contextlib
import hashlib
import html as html_mod
import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlparse

import requests

try:
    from whale_plugin import Plugin
except ImportError:  # 独立运行/测试时向上找项目根（whale_plugin.py 所在目录）
    _here = os.path.dirname(os.path.abspath(__file__))
    _cand = _here
    for _ in range(6):
        if os.path.exists(os.path.join(_cand, "whale_plugin.py")):
            sys.path.insert(0, _cand)
            break
        _cand = os.path.dirname(_cand)
    from whale_plugin import Plugin

_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)
import searcher  # noqa: E402

plugin = Plugin()

VERSION = "1.1.0"
DATA_DIR = plugin.data_dir
STORE_FILE = os.path.join(DATA_DIR, "activities.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
LOG_FILE = os.path.join(DATA_DIR, "run_log.json")

_IO_LOCK = threading.RLock()
_LOG_LOCK = threading.Lock()
_RUN_LOG = []
_RUN_LOG_MAX = 200


# ───────────────────────── 分类与关键词 ─────────────────────────

CATEGORIES = [
    {
        "id": "contest", "name": "比赛/大赛", "emoji": "🏆",
        "keywords": ["大赛", "比赛", "竞赛", "挑战赛", "黑客松", "hackathon", "锦标赛", "公开赛",
                     "创新赛", "创业赛", "赛道", "奖金", "奖项", "总决赛", "选拔赛", "晋级", "参赛",
                     "冠军", "路演", "评选活动"],
        "queries": ["AI 大赛 报名 2026", "人工智能 大赛 奖金 报名", "AIGC 创作大赛 征集",
                    "大模型 应用 创新大赛 2026"],
    },
    {
        "id": "call", "name": "征集/征稿", "emoji": "📝",
        "keywords": ["征集", "征稿", "投稿", "作品征集", "案例征集", "方案征集", "创意征集",
                     "应用征集", "场景征集", "申报", "参评", "提报", "征集令", "征选", "案例招募"],
        "queries": ["AI 征集 作品 案例 2026", "人工智能 应用案例 征集", "大模型 解决方案 征集",
                    "AIGC 作品征集 活动"],
    },
    {
        "id": "benefit", "name": "福利/免费领", "emoji": "🎁",
        "keywords": ["福利", "免费", "白嫖", "领取", "领鸡蛋", "鸡蛋", "限免", "赠送", "送出",
                     "免费送", "报名送", "送会员", "抽奖", "红包", "代金券", "优惠券", "抵扣券",
                     "体验金", "免费额度", "送额度", "送token", "tokens", "算力", "会员", "权益",
                     "学分", "证书", "礼品", "周边", "礼包", "补贴", "现金", "奖品"],
        "queries": ["AI 福利 免费 领取 会员 2026", "大模型 API 免费 额度 tokens 领取",
                    "AI 领鸡蛋 活动", "AI 免费 算力 体验金 领取"],
    },
    {
        "id": "invite", "name": "注册/邀请奖励", "emoji": "🤝",
        "keywords": ["注册", "邀请", "邀请有礼", "邀请码", "邀请奖励", "拉新", "推荐有礼",
                     "推荐奖励", "返现", "返利", "返佣", "分销", "助力", "签到", "新人礼",
                     "新人专享", "首单", "首充", "裂变", "分享有礼", "合伙人", "邀请好友", "推广奖励"],
        "queries": ["AI 注册 邀请 奖励 邀请码 2026", "大模型 拉新 邀请有礼 返现",
                    "AI 新人 注册 送 额度", "AI 推广 返佣 邀请 活动"],
    },
    {
        "id": "trial", "name": "内测/试用", "emoji": "🧪",
        "keywords": ["内测", "公测", "试用", "体验", "抢先", "尝鲜", "waitlist", "beta",
                     "体验官", "招募体验", "限量", "名额", "灰度", "抢先体验", "免费试用", "申请开通"],
        "queries": ["AI 内测 公测 招募 体验官 2026", "AI 产品 试用 抢先 体验",
                    "大模型 内测 申请 名额", "AI 免费试用 尝鲜"],
    },
    {
        "id": "event", "name": "活动/直播/课程", "emoji": "📡",
        "keywords": ["活动", "沙龙", "直播", "公开课", "训练营", "大会", "峰会", "论坛", "分享会",
                     "工作坊", "workshop", "meetup", "路演", "讲座", "课程", "直播课", "见面会",
                     "嘉年华", "市集", "发布会", "开放日", "训练营", "共学"],
        "queries": ["AI 沙龙 直播 公开课 2026", "AI 训练营 大会 峰会 报名",
                    "AI 分享会 工作坊 活动 2026", "大模型 发布会 论坛 报名"],
    },
    {
        "id": "recruit", "name": "招募/扶持计划", "emoji": "🌱",
        "keywords": ["招募", "扶持", "加速器", "孵化", "奖学金", "资助", "基金", "校园大使",
                     "创作者计划", "开发者计划", "共建", "合伙人", "招募令", "英雄帖", "培养计划",
                     "成长营", "起航计划", "招募计划", "扶持计划", "征集计划"],
        "queries": ["AI 创作者 招募 扶持 计划 2026", "AI 开发者 加速器 孵化 招募",
                    "人工智能 奖学金 资助 申请", "AI 校园大使 招募 计划"],
    },
    {
        "id": "other", "name": "其他活动", "emoji": "✨",
        "keywords": ["活动", "福利", "征集", "招募", "大赛", "比赛", "奖励", "领取", "免费"],
        "queries": ["AI 活动 2026 报名"],
    },
]
CATEGORY_BY_ID = {c["id"]: c for c in CATEGORIES}
CATEGORY_META = [{"id": c["id"], "name": c["name"], "emoji": c["emoji"]} for c in CATEGORIES]
CATEGORY_ORDER = [c["id"] for c in CATEGORIES]

AI_TERMS = [
    "aigc", "人工智能", "大模型", "智能体", "agent", "llm", "gpt", "chatgpt", "deepseek",
    "claude", "gemini", "通义", "文心", "豆包", "kimi", "元宝", "混元", "智谱", "glm",
    "minimax", "可灵", "即梦", "剪映", "讯飞", "星火", "百川", "阶跃", "sora", "midjourney",
    "runway", "cursor", "copilot", "算力", "多模态", "具身智能", "数字人", "机器学习",
    "深度学习", "生成式", "千问", "扣子", "coze", "dify", "n8n", "openai", "anthropic",
    "月之暗面", "腾讯云", "阿里云", "百度智能云", "天工", "商量", "跃问", "智元", "宇树",
    "面壁", "零一万物", "百炼", "魔搭", "modelscope", "huggingface", "火山引擎", "海螺",
    "vidu", "suno", "elevenlabs", "prompt", "rag", "mcp",
]
_AI_WORD_RE = re.compile(r"(?<![a-z0-9])ai(?![a-z0-9])")

_ACTIVITY_WORDS = [
    "活动", "福利", "免费", "领取", "大赛", "比赛", "竞赛", "征集", "征稿", "招募", "报名",
    "奖励", "邀请", "注册", "内测", "试用", "沙龙", "直播", "公开课", "训练营", "大会",
    "峰会", "论坛", "奖学金", "扶持", "补贴", "赠送", "抽奖", "红包", "领鸡蛋", "鸡蛋", "路演",
]

DEFAULT_SETTINGS = {
    "lookback_days": 30,
    "search_depth": "standard",       # quick / standard / deep
    "fetch_detail": True,
    "fetch_detail_limit": 16,
    "max_store": 1000,
    "exclude_keywords": "招聘,校招,社招,实习,面经,八股文,破解,下载安装,官网入口,登录入口,客服电话,怎么,如何,攻略,教程,指南,全解析",
}

# 百科 / 文库 / 搜索聚合页 / 问答教程站不是活动原文，直接丢弃
_NOISE_URL_PARTS = (
    "baike.baidu.com/item", "baike.so.com/doc", "wenku.baidu.com/view", "wenku.so.com",
    "zhidao.baidu.com", "ai.so.com/search", "so.com/search", "docin.com/p-",
    "php.cn/faq/", "wenku.csdn.net", "school.oceanengine.com/premium/course/taglist",
)


def _is_noise_url(url):
    low = str(url or "").lower()
    return any(part in low for part in _NOISE_URL_PARTS)

DEPTH_LABEL = {"quick": "快速（约 24 次搜索，含微信）", "standard": "标准（约 32 次搜索，含微信）", "deep": "深度（约 70 次搜索，含微信）"}
DEPTH_CAP = {"quick": 24, "standard": 32, "deep": 76}

SOURCE_LABELS = {
    "mp.weixin.qq.com": "微信公众号", "sohu.com": "搜狐", "163.com": "网易", "sina.com.cn": "新浪",
    "sina.cn": "新浪", "qq.com": "腾讯", "csdn.net": "CSDN", "juejin.cn": "掘金", "zhihu.com": "知乎",
    "bilibili.com": "哔哩哔哩", "b23.tv": "哔哩哔哩", "github.com": "GitHub", "36kr.com": "36氪",
    "ithome.com": "IT之家", "thepaper.cn": "澎湃新闻", "toutiao.com": "今日头条", "weibo.com": "微博",
    "weibo.cn": "微博", "aliyun.com": "阿里云", "tencent.com": "腾讯", "baidu.com": "百度",
    "jianshu.com": "简书", "oschina.net": "开源中国", "infoq.cn": "InfoQ", "xinhuanet.com": "新华网",
    "people.com.cn": "人民网", "gov.cn": "政府网站", "edu.cn": "高校网站", "huxiu.com": "虎嗅",
    "ifanr.com": "爱范儿", "qbitai.com": "量子位", "jiqizhixin.com": "机器之心",
}


# ───────────────────────── 基础工具 ─────────────────────────

def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _fmt_ts(ts):
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return _now()


def _load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception:  # noqa: BLE001
        with contextlib.suppress(Exception):
            if os.path.isfile(path) and not path.endswith(".corrupt"):
                import shutil
                shutil.copyfile(path, path + ".corrupt")
        return default


def _save_json(path, data):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp.%s" % uuid.uuid4().hex[:6]
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _init_log():
    global _RUN_LOG
    d = _load_json(LOG_FILE, [])
    _RUN_LOG = d if isinstance(d, list) else []


def _log(ctx, msg, level="info"):
    entry = {"at": time.time(), "time": _now(), "level": level, "msg": str(msg)[:500]}
    with _LOG_LOCK:
        _RUN_LOG.append(entry)
        del _RUN_LOG[:-_RUN_LOG_MAX]
        with contextlib.suppress(OSError):
            _save_json(LOG_FILE, _RUN_LOG)
    with contextlib.suppress(Exception):
        if ctx is not None and hasattr(ctx, "log"):
            ctx.log(str(msg)[:500])


def _int_setting(v, default, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = int(default)
    return max(lo, min(hi, n))


def _bool(v, default=False):
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _load_settings():
    out = dict(DEFAULT_SETTINGS)
    cfg = plugin.config if isinstance(plugin.config, dict) else {}
    for k in DEFAULT_SETTINGS:
        if k in cfg and cfg[k] not in (None, ""):
            out[k] = cfg[k]
    saved = _load_json(SETTINGS_FILE, {})
    if isinstance(saved, dict):
        for k in DEFAULT_SETTINGS:
            if k in saved and saved[k] not in (None, ""):
                out[k] = saved[k]
    out["lookback_days"] = _int_setting(out.get("lookback_days"), 30, 1, 365)
    depth = str(out.get("search_depth") or "standard").strip().lower()
    out["search_depth"] = depth if depth in DEPTH_CAP else "standard"
    out["fetch_detail"] = _bool(out.get("fetch_detail"), True)
    out["fetch_detail_limit"] = _int_setting(out.get("fetch_detail_limit"), 16, 0, 60)
    out["max_store"] = _int_setting(out.get("max_store"), 1000, 100, 5000)
    out["exclude_keywords"] = str(out.get("exclude_keywords") or "")[:600]
    return out


def _load_store():
    raw = _load_json(STORE_FILE, None)
    if isinstance(raw, dict) and isinstance(raw.get("items"), dict):
        store = raw
    elif isinstance(raw, dict) and isinstance(raw.get("items"), list):
        store = {"items": {str(x.get("id") or ""): x for x in raw["items"] if isinstance(x, dict) and x.get("id")},
                 "runs": raw.get("runs") if isinstance(raw.get("runs"), list) else []}
    elif isinstance(raw, list):
        store = {"items": {str(x.get("id") or ""): x for x in raw if isinstance(x, dict) and x.get("id")}, "runs": []}
    else:
        store = {"items": {}, "runs": []}
    if not isinstance(store.get("runs"), list):
        store["runs"] = []
    store.setdefault("updated_at", "")
    return store


def _save_store(store):
    with _IO_LOCK:
        store["updated_at"] = _now()
        _save_json(STORE_FILE, store)


# ───────────────────────── 分类 / 打分 / 去重键 ─────────────────────────

def _exclude_list(settings):
    if settings is None:
        settings = DEFAULT_SETTINGS
    raw = str((settings or {}).get("exclude_keywords") or "")
    return [x.strip().lower() for x in re.split(r"[,，;；\n]+", raw) if x.strip()]


def _ai_hits(text):
    low = str(text or "").lower()
    hits = []
    if _AI_WORD_RE.search(low):
        hits.append("AI")
    for term in AI_TERMS:
        if term in low and term not in hits:
            hits.append(term)
        if len(hits) >= 8:
            break
    return hits


def _classify(title, snippet, hint="", settings=None, require_ai=True):
    """返回 dict(primary, categories, matched, ai_hits) 或 None（不相关/被排除）。"""
    title = str(title or "")
    snippet = str(snippet or "")
    text = (title + " " + snippet).strip()
    if not text:
        return None
    low = text.lower()
    tlow = title.lower()
    for ex in _exclude_list(settings):
        if ex and ex in tlow:
            return None
    ai_hits = _ai_hits(text)
    if require_ai and not ai_hits:
        return None
    scores = {}
    matched = {}
    for cat in CATEGORIES:
        sc = 0
        kws = []
        for kw in cat["keywords"]:
            k = kw.lower()
            if not k:
                continue
            if k in low:
                sc += 2 if k in tlow else 1
                kws.append(kw)
                if len(kws) >= 6:
                    break
        if sc > 0:
            if hint == cat["id"]:
                sc += 1
            scores[cat["id"]] = sc
            matched[cat["id"]] = kws
    if not scores:
        if any(w in low for w in _ACTIVITY_WORDS):
            scores["other"] = 1
            matched["other"] = [w for w in _ACTIVITY_WORDS if w in low][:3]
        else:
            return None
    primary = sorted(scores.items(), key=lambda kv: (-kv[1], CATEGORY_ORDER.index(kv[0])))[0][0]
    cats = sorted(scores.keys(), key=lambda cid: CATEGORY_ORDER.index(cid))
    all_kw = []
    for cid in cats:
        for k in matched.get(cid, []):
            if k not in all_kw:
                all_kw.append(k)
    return {"primary": primary, "categories": cats, "matched": all_kw[:12], "ai_hits": ai_hits,
            "scores": scores}


def _title_key(title):
    return re.sub(r"[\s\W_]+", "", str(title or "").lower())[:80]


def _url_key(url):
    try:
        p = urlparse(str(url or ""))
    except Exception:
        return str(url or "")
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host == "mp.weixin.qq.com":
        q = parse_qs(p.query or "")
        if q.get("mid") or q.get("__biz"):
            return "wx:" + "|".join((q.get("__biz", [""])[0], q.get("mid", [""])[0],
                                     q.get("idx", [""])[0], q.get("sn", [""])[0]))
        if q.get("signature"):
            # 搜狗微信的临时签名链接：没有 __biz/mid，用 signature 做临时唯一键
            return "wx:sig:" + hashlib.sha1(q["signature"][0].encode("utf-8")).hexdigest()[:16]
        return "wx:" + (p.path or "")
    drop = ("utm_", "spm", "from", "scene", "share", "track", "ref", "source", "fr", "vd_source")
    keep = []
    for k, vals in parse_qs(p.query or "").items():
        if k.lower().startswith(drop):
            continue
        for v in vals:
            keep.append((k, v))
    query = urlencode(sorted(keep), doseq=True)
    return (host + (p.path or "").rstrip("/") + ("?" + query if query else "")).lower()


def _source_info(url):
    try:
        host = (urlparse(str(url or "")).netloc or "").lower()
    except Exception:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    is_wechat = host == "mp.weixin.qq.com" or host.endswith(".mp.weixin.qq.com")
    label = "微信公众号" if is_wechat else host
    for suffix, name in SOURCE_LABELS.items():
        if host == suffix or host.endswith("." + suffix):
            label = name
            break
    if not host:
        label = "未知来源"
    return {"is_wechat": is_wechat, "domain": host, "source_label": label,
            "source": "wechat" if is_wechat else "web"}


def _score_item(c):
    now = time.time()
    ts = int(c.get("published_ts") or 0)
    score = 18
    score += min(18, 6 * len(c.get("categories") or []))
    score += min(12, 4 * len(c.get("ai_hits") or []))
    if ts:
        age = max(0.0, (now - ts) / 86400.0)
        if age <= 1:
            score += 18
        elif age <= 3:
            score += 14
        elif age <= 7:
            score += 10
        elif age <= 30:
            score += 5
        else:
            score -= 6
    if c.get("is_wechat"):
        score += 3
    title = str(c.get("title") or "")
    bonus_words = ["报名", "截止", "开启", "启动", "领取", "免费", "奖励", "邀请", "奖金", "名额", "正在", "上线"]
    score += min(10, 2 * sum(1 for w in bonus_words if w in title))
    if str(datetime.now().year) in title:
        score += 2
    return max(0, min(100, score))


# ───────────────────────── 搜索计划与搜集主流程 ─────────────────────────

def _selected_categories(categories):
    all_ids = [c["id"] for c in CATEGORIES if c["id"] != "other"] + ["other"]
    if not categories:
        return all_ids
    if isinstance(categories, str):
        if categories.strip().lower() == "all":
            return all_ids
        categories = [x.strip() for x in re.split(r"[,，\s]+", categories) if x.strip()]
    else:
        categories = [str(x).strip() for x in categories if str(x).strip()]
        if "all" in categories:
            return all_ids
    out = [c for c in categories if c in CATEGORY_BY_ID]
    return out or all_ids


def build_query_plan(settings, categories=None, query="", depth=None):
    depth = str(depth or (settings or {}).get("search_depth") or "standard").lower()
    if depth not in DEPTH_CAP:
        depth = "standard"
    per_cat = 2 if depth == "deep" else 1
    cats = _selected_categories(categories)
    tasks = []
    if query and str(query).strip():
        q = str(query).strip()[:120]
        # 微信优先：搜狗微信 + 百度移动版微信公众号定向搜索排最前（直接给永久原文链接）
        tasks.append({"q": q, "engine": "sogou_weixin", "category": "", "wechat": True})
        tasks.append({"q": "site:mp.weixin.qq.com " + q, "engine": "baidu_mobile", "category": "", "wechat": True})
        tasks.append({"q": q, "engine": "baidu_mobile", "category": ""})
        tasks.append({"q": q, "engine": "so360", "category": ""})
        if depth != "quick":
            tasks.append({"q": q, "engine": "bing", "category": ""})
    for cid in cats:
        cat = CATEGORY_BY_ID.get(cid)
        if not cat:
            continue
        for q in cat["queries"][:per_cat]:
            # 微信优先：搜狗微信 + 百度移动版 site:mp.weixin.qq.com（直接返回公众号原文链接），再全站补充
            tasks.append({"q": q, "engine": "sogou_weixin", "category": cid, "wechat": True})
            tasks.append({"q": "site:mp.weixin.qq.com " + q, "engine": "baidu_mobile", "category": cid, "wechat": True})
            tasks.append({"q": q, "engine": "so360", "category": cid})
            if depth in ("standard", "deep"):
                tasks.append({"q": q, "engine": "bing", "category": cid})
            if depth == "deep":
                # 深度模式再补充桌面百度全站搜索（桌面版更易触发安全验证，只做补充）
                tasks.append({"q": q, "engine": "baidu", "category": cid})
    # 去重并限制请求量（自定义关键词任务优先保留）
    seen, plan = set(), []
    for t in tasks:
        key = (t["engine"], t["q"])
        if key in seen:
            continue
        seen.add(key)
        plan.append(t)
    cap = DEPTH_CAP[depth]
    if len(plan) > cap:
        # 按分类均衡裁剪：保留每个分类前面的请求
        head = []
        if query:
            head = [t for t in plan if t["category"] == ""]
        rest = [t for t in plan if t["category"] != ""]
        by_cat = {}
        for t in rest:
            by_cat.setdefault(t["category"], []).append(t)
        picked = []
        idx = 0
        while len(head) + len(picked) < cap:
            added = False
            for cid in cats:
                arr = by_cat.get(cid) or []
                if idx < len(arr) and len(head) + len(picked) < cap:
                    picked.append(arr[idx])
                    added = True
            if not added:
                break
            idx += 1
        plan = head + picked
    return plan


def _run_search_plan(ctx, plan, settings, job=None):
    """并发执行搜索计划，返回 (raw_results, engine_stats, errors)。"""
    raw = []
    engine_stats = {}
    errors = []
    sogou_disabled = threading.Event()
    done = [0]
    total = len(plan)
    lock = threading.Lock()

    sogou_budget = [0]
    sogou_budget_max = 4

    def run_task(task):
        eng = task["engine"]
        if eng == "sogou_weixin":
            with lock:
                if (sogou_disabled.is_set() or searcher.sogou_blocked()
                        or sogou_budget[0] >= sogou_budget_max):
                    return task, [], "skip"
                sogou_budget[0] += 1
        if eng == "baidu" and searcher.baidu_blocked():
            return task, [], "skip"
        fn = searcher.ENGINES.get(eng)
        if fn is None:
            return task, [], "未知搜索引擎"
        try:
            # 搜狗微信单页结果丰富（带公众号名+日期），多取一些；微信公众号定向查询多取 2 条
            want = 20 if eng == "sogou_weixin" else (12 if task.get("wechat") else 10)
            res = fn(task["q"], num=want, timeout=10 if eng == "sogou_weixin" else 12,
                     category_hint=task.get("category") or "")
            return task, res or [], None
        except Exception as e:  # noqa: BLE001
            if eng == "sogou_weixin":
                sogou_disabled.set()
            return task, [], "%s: %s" % (type(e).__name__, str(e)[:100])

    with cf.ThreadPoolExecutor(max_workers=5) as ex:
        futs = [ex.submit(run_task, t) for t in plan]
        for fut in cf.as_completed(futs):
            if job is not None:
                with contextlib.suppress(Exception):
                    job.check_cancelled()
            task, res, err = fut.result()
            eng = task["engine"]
            with lock:
                st = engine_stats.setdefault(eng, {"ok": 0, "err": 0, "results": 0, "errors": []})
                if err == "skip":
                    pass
                elif err:
                    st["err"] += 1
                    if err not in st["errors"] and len(st["errors"]) < 3:
                        st["errors"].append(err)
                    # 已有结果再被限流不算失败；仅当该引擎本轮颗粒无收时才提示用户
                    if st["results"] == 0 and err not in errors and len(errors) < 8:
                        errors.append("[%s] %s" % (eng, err))
                else:
                    st["ok"] += 1
                    st["results"] += len(res)
                    raw.extend((task, r) for r in res)
                done[0] += 1
                if job is not None and (done[0] == total or done[0] % 2 == 0):
                    with contextlib.suppress(Exception):
                        job.update(phase="searching", progress=done[0], total=total,
                                   message="正在搜索 %d/%d：%s · %s" % (done[0], total, eng, task["q"][:36]))
    return raw, engine_stats, errors


def _collect_impl(ctx, settings=None, categories=None, query="", depth=None, job=None, limit=60):
    t0 = time.time()
    settings = settings or _load_settings()
    depth = str(depth or settings.get("search_depth") or "standard").lower()
    if depth not in DEPTH_CAP:
        depth = "standard"
    lookback_days = _int_setting(settings.get("lookback_days"), 30, 1, 365)
    plan = build_query_plan(settings, categories, query, depth)
    if not plan:
        return {"ok": False, "error": "没有可执行的搜索计划"}
    if job is not None:
        with contextlib.suppress(Exception):
            job.update(phase="searching", message="准备搜索 %d 个请求…" % len(plan), progress=0, total=len(plan))
    raw, engine_stats, errors = _run_search_plan(ctx, plan, settings, job=job)
    raw_count = len(raw)

    # ── 1. 过滤 + 分类 + 预去重（按标题） ──
    require_ai = not bool(str(query or "").strip())
    pre = {}
    for task, r in raw:
        title = str(r.get("title") or "").strip()[:160]
        snippet = str(r.get("snippet") or "").strip()[:320]
        url = str(r.get("url") or "").strip()
        if not title or not url or not url.startswith(("http://", "https://")):
            continue
        if any(x in url for x in ("baidu.com/s?", "so.com/s?", "bing.com/search", "sogou.com/web")):
            continue
        if _is_noise_url(url):
            continue
        cls = _classify(title, snippet, task.get("category") or "", settings, require_ai=require_ai)
        if not cls:
            continue
        tk = _title_key(title)
        if len(tk) < 4:
            continue
        ts = int(r.get("published_ts") or 0)
        pub_text = str(r.get("published_text") or "")[:40]
        if not ts:
            # 引擎未解析出日期时兜底：只认摘要开头/相对时间/发布时间关键词，不把「报名截止 X 月 X 日」当发布时间
            ts, matched = searcher.parse_publish_date(snippet)
            if not ts:
                ts, matched = searcher.parse_publish_date(title)
            if ts:
                pub_text = matched[:40]
        cand = {
            "title": title, "snippet": snippet, "url": url,
            "published_ts": ts, "published_text": pub_text,
            "engine": r.get("engine") or task["engine"],
            "account": str(r.get("account") or "")[:40],
            "need_canonical": bool(r.get("need_canonical")),
            "category": cls["primary"], "categories": cls["categories"],
            "matched_keywords": cls["matched"], "ai_hits": cls["ai_hits"],
            "matched_queries": [task["q"]],
            "hint": task.get("category") or "",
        }
        cand["score"] = _score_item(cand)
        old = pre.get(tk)
        if old is None:
            pre[tk] = cand
        else:
            # 同一文章：优先保留可直接打开的微信公众号永久链接，替换搜狗签名临时链接
            old_signed = ("mp.weixin.qq.com" in old["url"] and "signature=" in old["url"]
                          and "__biz=" not in old["url"])
            cand_canon = ("mp.weixin.qq.com" in cand["url"] and "signature=" not in cand["url"])
            if old_signed and cand_canon:
                old["url"] = cand["url"]
                old["need_canonical"] = False
                old["engine"] = cand["engine"]
            if len(snippet) > len(old.get("snippet") or ""):
                old["snippet"] = snippet
            qs = old.setdefault("matched_queries", [])
            if task["q"] not in qs and len(qs) < 6:
                qs.append(task["q"])
            old["categories"] = sorted(set(old.get("categories") or []) | set(cand["categories"]),
                                       key=lambda c: CATEGORY_ORDER.index(c) if c in CATEGORY_ORDER else 99)
            for k in cand["matched_keywords"]:
                if k not in old["matched_keywords"] and len(old["matched_keywords"]) < 12:
                    old["matched_keywords"].append(k)
            for k in cand["ai_hits"]:
                if k not in old["ai_hits"] and len(old["ai_hits"]) < 8:
                    old["ai_hits"].append(k)
            if not old.get("published_ts") and ts:
                old["published_ts"] = ts
                old["published_text"] = cand["published_text"]
            if not old.get("account") and cand.get("account"):
                old["account"] = cand["account"]
            old["need_canonical"] = bool(old.get("need_canonical") or cand.get("need_canonical"))
            old["score"] = _score_item(old)

    candidates = sorted(pre.values(), key=lambda c: (-c["score"], -int(c.get("published_ts") or 0)))
    # 预去重后最多保留 180 条进入链接还原
    candidates = candidates[:180]

    if job is not None:
        with contextlib.suppress(Exception):
            job.update(phase="resolving", message="正在过滤与还原原文链接（候选 %d 条）…" % len(candidates),
                       progress=0, total=len(candidates))

    # ── 2. 还原跳转链接 ──
    resolve_targets = [c for c in candidates if searcher.is_redirector(c["url"])]
    if resolve_targets:
        done_r = [0]

        def do_resolve(c):
            try:
                return c, searcher.resolve_url(c["url"], timeout=8)
            except Exception:
                return c, c["url"]

        with cf.ThreadPoolExecutor(max_workers=6) as ex:
            futs = [ex.submit(do_resolve, c) for c in resolve_targets]
            for fut in cf.as_completed(futs):
                if job is not None:
                    with contextlib.suppress(Exception):
                        job.check_cancelled()
                c, real = fut.result()
                c["url"] = real or c["url"]
                done_r[0] += 1
                if job is not None and done_r[0] % 5 == 0:
                    with contextlib.suppress(Exception):
                        job.update(phase="resolving", progress=done_r[0], total=len(resolve_targets),
                                   message="正在还原原文链接 %d/%d…" % (done_r[0], len(resolve_targets)))

    # ── 2.5 搜狗微信签名链接 → 微信公众号永久原文链接（百度精确标题回查） ──
    canon_cap = {"quick": 6, "standard": 10, "deep": 16}.get(depth, 10)
    canon_targets = [c for c in candidates if c.get("need_canonical")][:canon_cap]
    if canon_targets:
        done_c = [0]
        if job is not None:
            with contextlib.suppress(Exception):
                job.update(phase="resolving", message="正在还原微信公众号原文链接（%d 篇）…" % len(canon_targets),
                           progress=0, total=len(canon_targets))

        def do_canon(c):
            try:
                return c, searcher.resolve_wechat_canonical(c["title"], timeout=8)
            except Exception:
                return c, ""

        with cf.ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(do_canon, c) for c in canon_targets]
            for fut in cf.as_completed(futs):
                if job is not None:
                    with contextlib.suppress(Exception):
                        job.check_cancelled()
                c, canon = fut.result()
                if canon:
                    c["url"] = canon
                    c["need_canonical"] = False
                done_c[0] += 1
                if job is not None and done_c[0] % 4 == 0:
                    with contextlib.suppress(Exception):
                        job.update(phase="resolving", progress=done_c[0], total=len(canon_targets),
                                   message="正在还原微信公众号原文链接 %d/%d…" % (done_c[0], len(canon_targets)))

    # ── 3. 按原文 URL 再次去重 + 来源/时间解析 ──
    merged = {}
    for c in candidates:
        if _is_noise_url(c["url"]):
            continue
        src = _source_info(c["url"])
        c.update(src)
        key = _url_key(c["url"]) or _title_key(c["title"])
        old = merged.get(key)
        if old is None:
            merged[key] = c
        else:
            if c["score"] > old["score"]:
                # 保留更完整的字段，但沿用已合并的分类/查询
                for field in ("title", "snippet", "url", "engine", "published_ts", "published_text",
                              "is_wechat", "domain", "source_label", "source", "account", "need_canonical"):
                    if c.get(field):
                        old[field] = c[field]
                old["score"] = c["score"]
            old["categories"] = sorted(set(old.get("categories") or []) | set(c["categories"]),
                                       key=lambda x: CATEGORY_ORDER.index(x) if x in CATEGORY_ORDER else 99)
            for q in c.get("matched_queries") or []:
                if q not in old["matched_queries"] and len(old["matched_queries"]) < 6:
                    old["matched_queries"].append(q)
            for k in c.get("matched_keywords") or []:
                if k not in old["matched_keywords"] and len(old["matched_keywords"]) < 12:
                    old["matched_keywords"].append(k)
            if not old.get("published_ts") and c.get("published_ts"):
                old["published_ts"] = c["published_ts"]
                old["published_text"] = c.get("published_text") or ""
            if not old.get("account") and c.get("account"):
                old["account"] = c["account"]
    items = list(merged.values())
    if not items:
        result = {"ok": True, "found": 0, "new": 0, "updated": 0, "total": len(_load_store()["items"]),
                  "items": [], "by_category": {}, "engines": engine_stats, "errors": errors,
                  "elapsed_s": round(time.time() - t0, 1), "raw_count": raw_count,
                  "message": "本次搜索没有发现相关活动（可能是搜索引擎限流或关键词过窄）"}
        if job is not None:
            with contextlib.suppress(Exception):
                job.update(phase="done", message="未发现相关活动", progress=1, total=1)
        return result

    # ── 4. 抓原文页补发布时间 / 公众号名 ──
    fetch_limit = int(settings.get("fetch_detail_limit") or 0)
    if settings.get("fetch_detail", True) and fetch_limit > 0:
        items.sort(key=lambda c: (-int(c.get("score") or 0), -int(c.get("published_ts") or 0)))
        # 搜狗微信结果自带公众号名与日期，无需再抓原文（微信原文页对无 Cookie 请求常出验证码）
        wx_items = [c for c in items if c.get("is_wechat") and (not c.get("published_ts") or not c.get("account"))]
        nodate_web = [c for c in items if not c.get("is_wechat") and not c.get("published_ts")]
        targets = (wx_items + nodate_web)[:fetch_limit]
        if targets:
            if job is not None:
                with contextlib.suppress(Exception):
                    job.update(phase="fetching", message="正在抓取原文发布时间（%d 篇）…" % len(targets),
                               progress=0, total=len(targets))
            done_f = [0]

            def do_meta(c):
                return c, searcher.fetch_article_meta(c["url"], timeout=10)

            with cf.ThreadPoolExecutor(max_workers=5) as ex:
                futs = [ex.submit(do_meta, c) for c in targets]
                for fut in cf.as_completed(futs):
                    if job is not None:
                        with contextlib.suppress(Exception):
                            job.check_cancelled()
                    c, meta = fut.result()
                    done_f[0] += 1
                    if meta:
                        if meta.get("ts"):
                            c["published_ts"] = int(meta["ts"])
                            c["published_text"] = datetime.fromtimestamp(int(meta["ts"])).strftime("%Y-%m-%d")
                        if meta.get("account"):
                            c["account"] = str(meta["account"])[:40]
                        if not c.get("snippet") and meta.get("description"):
                            c["snippet"] = str(meta["description"])[:320]
                        if meta.get("final_url") and searcher.is_redirector(c["url"]):
                            c["url"] = meta["final_url"]
                            c.update(_source_info(c["url"]))
                    if job is not None and done_f[0] % 3 == 0:
                        with contextlib.suppress(Exception):
                            job.update(phase="fetching", progress=done_f[0], total=len(targets),
                                       message="正在抓取原文发布时间 %d/%d…" % (done_f[0], len(targets)))

    # ── 5. 时间窗过滤 + 最终打分 ──
    now_ts = time.time()
    cutoff = now_ts - lookback_days * 86400
    kept = []
    for c in items:
        ts = int(c.get("published_ts") or 0)
        if ts and ts < cutoff:
            continue
        if ts and ts > now_ts + 2 * 86400:
            c["published_ts"] = 0
            c["published_text"] = ""
        c["score"] = _score_item(c)
        c["category"] = c.get("category") if c.get("category") in CATEGORY_BY_ID else (c.get("categories") or ["other"])[0]
        kept.append(c)
    kept.sort(key=lambda c: (-int(c.get("score") or 0), -int(c.get("published_ts") or 0)))

    # ── 6. 合并进本地库（保留收藏/忽略/已参与状态） ──
    store = _load_store()
    store_items = store["items"]
    title_index = {}
    for uid, it in store_items.items():
        tk = _title_key(it.get("title"))
        if tk:
            title_index[tk] = uid
    run_ts = now_ts
    new_count = 0
    updated_count = 0
    stored = []
    for c in kept[:300]:
        tk = _title_key(c["title"])
        uk = _url_key(c["url"])
        uid = title_index.get(tk)
        if not uid:
            # 已存在相同 URL key 的旧条目
            for old_id, old_it in store_items.items():
                if _url_key(old_it.get("url")) == uk:
                    uid = old_id
                    break
        if not uid:
            uid = "a" + hashlib.sha1((uk or tk).encode("utf-8")).hexdigest()[:12]
            while uid in store_items:
                uid = "a" + uuid.uuid4().hex[:12]
        old = store_items.get(uid)
        now_iso = _fmt_ts(run_ts)
        if old:
            old.update({
                "title": c["title"], "url": c["url"], "snippet": c.get("snippet") or old.get("snippet") or "",
                "source": c.get("source") or old.get("source") or "web",
                "source_label": c.get("source_label") or old.get("source_label") or "",
                "domain": c.get("domain") or old.get("domain") or "",
                "account": c.get("account") or old.get("account") or "",
                "category": c.get("category") or old.get("category") or "other",
                "categories": c.get("categories") or old.get("categories") or [],
                "matched_keywords": c.get("matched_keywords") or old.get("matched_keywords") or [],
                "published_ts": int(c.get("published_ts") or old.get("published_ts") or 0),
                "published_text": c.get("published_text") or old.get("published_text") or "",
                "score": max(int(c.get("score") or 0), int(old.get("score") or 0)),
                "last_seen_ts": run_ts, "last_seen_at": now_iso,
                "seen_count": int(old.get("seen_count") or 1) + 1,
            })
            qs = list(old.get("matched_queries") or [])
            for q in c.get("matched_queries") or []:
                if q not in qs and len(qs) < 8:
                    qs.append(q)
            old["matched_queries"] = qs
            updated_count += 1
            stored.append(old)
        else:
            item = {
                "id": uid, "title": c["title"], "url": c["url"], "snippet": c.get("snippet") or "",
                "source": c.get("source") or "web", "source_label": c.get("source_label") or "",
                "domain": c.get("domain") or "", "account": c.get("account") or "",
                "category": c.get("category") or "other",
                "categories": c.get("categories") or [],
                "matched_keywords": c.get("matched_keywords") or [],
                "matched_queries": list(c.get("matched_queries") or [])[:8],
                "published_ts": int(c.get("published_ts") or 0),
                "published_text": c.get("published_text") or "",
                "score": int(c.get("score") or 0),
                "first_seen_ts": run_ts, "first_seen_at": now_iso,
                "last_seen_ts": run_ts, "last_seen_at": now_iso,
                "seen_count": 1,
                "favorite": False, "ignored": False, "joined": False, "read": False,
            }
            store_items[uid] = item
            stored.append(item)
            new_count += 1
        if tk:
            title_index[tk] = uid

    # 控制本地库容量：优先清理非收藏/非已参与的最久未出现条目
    max_store = int(settings.get("max_store") or 1000)
    if len(store_items) > max_store:
        removable = sorted(
            [it for it in store_items.values() if not it.get("favorite") and not it.get("joined")],
            key=lambda it: float(it.get("last_seen_ts") or 0))
        for it in removable[:len(store_items) - max_store]:
            store_items.pop(it.get("id"), None)

    by_category = {}
    for it in stored:
        cid = it.get("category") or "other"
        by_category[cid] = by_category.get(cid, 0) + 1
    summary = {
        "ok": True, "found": len(kept), "new": new_count, "updated": updated_count,
        "total": len(store_items), "by_category": by_category, "engines": engine_stats,
        "errors": errors, "raw_count": raw_count, "elapsed_s": round(time.time() - t0, 1),
        "depth": depth, "lookback_days": lookback_days, "query": query or "",
        "at": _fmt_ts(run_ts),
    }
    store["runs"].append({
        "at": summary["at"], "found": len(kept), "new": new_count, "updated": updated_count,
        "raw_count": raw_count, "query": query or "", "depth": depth,
        "engines": {k: {"ok": v.get("ok"), "err": v.get("err"), "results": v.get("results")}
                    for k, v in engine_stats.items()},
        "errors": errors[:5],
    })
    del store["runs"][:-50]
    _save_store(store)

    public_items = [_public_item(it, run_ts) for it in sorted(
        stored, key=lambda x: (-int(x.get("published_ts") or 0), -int(x.get("score") or 0)))]
    message = "搜集完成：命中 %d 条（新增 %d，更新 %d），耗时 %.1fs" % (
        len(kept), new_count, updated_count, summary["elapsed_s"])
    if errors:
        message += "；部分搜索源失败：" + "；".join(errors[:3])
    summary["items"] = public_items[:max(1, min(int(limit or 60), 200))]
    summary["message"] = message
    if job is not None:
        with contextlib.suppress(Exception):
            job.update(phase="done", message=message, progress=1, total=1, output=message)
    _log(ctx, "搜集 AI 活动：%s（raw=%d，命中=%d，新增=%d）" % (message, raw_count, len(kept), new_count))
    return summary


# ───────────────────────── 对外展示与查询 ─────────────────────────

def _age_text(ts, now=None):
    ts = int(ts or 0)
    if not ts:
        return ""
    now = now or time.time()
    diff = max(0.0, now - ts)
    if diff < 3600:
        return "%d 分钟前" % max(1, int(diff // 60))
    if diff < 86400:
        return "%d 小时前" % int(diff // 3600)
    if diff < 86400 * 30:
        return "%d 天前" % int(diff // 86400)
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _public_item(it, now=None):
    now = now or time.time()
    ts = int(it.get("published_ts") or 0)
    out = dict(it)
    cat = CATEGORY_BY_ID.get(it.get("category") or "other") or CATEGORY_BY_ID["other"]
    out["category_name"] = cat["name"]
    out["category_emoji"] = cat["emoji"]
    out["published_label"] = datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else (
        it.get("published_text") or "时间未知")
    out["age_text"] = _age_text(ts, now)
    first = float(it.get("first_seen_ts") or 0)
    out["is_new"] = bool(first and now - first <= 48 * 3600 and int(it.get("seen_count") or 1) <= 3)
    out["source_label"] = it.get("source_label") or ("微信公众号" if it.get("source") == "wechat" else it.get("domain") or "网页")
    return out


def _match_keyword(it, kw):
    if not kw:
        return True
    hay = " ".join([
        str(it.get("title") or ""), str(it.get("snippet") or ""), str(it.get("account") or ""),
        str(it.get("source_label") or ""), str(it.get("category") or ""),
        str(CATEGORY_BY_ID.get(it.get("category") or "other", {}).get("name") or ""),
        " ".join(str(x) for x in (it.get("matched_keywords") or [])),
        " ".join(str(x) for x in (it.get("matched_queries") or [])),
    ]).lower()
    return all(part in hay for part in str(kw).lower().split())


def _base_filter(items, args, settings, now):
    status = str(args.get("status") or "all").strip().lower()
    source = str(args.get("source") or "all").strip().lower()
    kw = str(args.get("keyword") or args.get("q") or "").strip()
    try:
        days = int(args.get("days") or 0)
    except (TypeError, ValueError):
        days = 0
    cutoff = now - days * 86400 if days > 0 else 0
    out = []
    for it in items:
        ignored = bool(it.get("ignored"))
        if status == "ignored":
            if not ignored:
                continue
        else:
            if ignored:
                continue
            if status == "favorite" and not it.get("favorite"):
                continue
            if status == "joined" and not it.get("joined"):
                continue
            if status == "new" and not bool(int(it.get("first_seen_ts") or 0) >= now - 48 * 3600):
                continue
        if source in ("wechat", "web"):
            if (it.get("source") or "web") != source:
                continue
        if cutoff:
            ts = int(it.get("published_ts") or 0)
            if not ts or ts < cutoff:
                continue
        if kw and not _match_keyword(it, kw):
            continue
        out.append(it)
    return out


def _sort_items(items, sort):
    if sort == "score":
        return sorted(items, key=lambda it: (-int(it.get("score") or 0), -int(it.get("published_ts") or 0)))
    if sort == "found":
        return sorted(items, key=lambda it: (-float(it.get("first_seen_ts") or 0), -int(it.get("score") or 0)))
    # latest：有发布时间的按时间倒序，时间未知排后
    return sorted(items, key=lambda it: (int(it.get("published_ts") or 0) > 0,
                                         int(it.get("published_ts") or 0),
                                         int(it.get("score") or 0)), reverse=True)


def query_store(store, args, settings, now=None):
    now = now or time.time()
    args = args or {}
    all_items = list(store.get("items", {}).values())
    base = _base_filter(all_items, args, settings, now)
    category = str(args.get("category") or "all").strip().lower()
    facets = {"all": len(base)}
    for c in CATEGORY_META:
        facets[c["id"]] = 0
    for it in base:
        cid = it.get("category") if it.get("category") in CATEGORY_BY_ID else "other"
        facets[cid] = facets.get(cid, 0) + 1
    if category and category != "all":
        filtered = [it for it in base if (it.get("category") or "other") == category]
    else:
        filtered = base
    sort = str(args.get("sort") or "latest").strip().lower()
    ordered = _sort_items(filtered, sort)
    try:
        limit = max(1, min(300, int(args.get("limit") or 60)))
        offset = max(0, int(args.get("offset") or 0))
    except (TypeError, ValueError):
        limit, offset = 60, 0
    page = ordered[offset:offset + limit]

    active = [it for it in all_items if not it.get("ignored")]
    week_cut = now - 7 * 86400
    stats = {
        "total": len(active),
        "week": sum(1 for it in active if int(it.get("published_ts") or 0) >= week_cut
                    or float(it.get("first_seen_ts") or 0) >= week_cut),
        "wechat": sum(1 for it in active if it.get("source") == "wechat"),
        "favorite": sum(1 for it in all_items if it.get("favorite") and not it.get("ignored")),
        "joined": sum(1 for it in all_items if it.get("joined") and not it.get("ignored")),
        "ignored": sum(1 for it in all_items if it.get("ignored")),
        "last_updated": store.get("updated_at") or "",
    }
    runs = store.get("runs") or []
    return {
        "ok": True, "items": [_public_item(it, now) for it in page], "total": len(ordered),
        "facets": facets, "stats": stats, "categories": CATEGORY_META,
        "last_run": runs[-1] if runs else None, "runs": runs[-10:],
    }


def _format_message(items, header=""):
    lines = []
    if header:
        lines.append(header)
    for i, it in enumerate(items, 1):
        who = it.get("source_label") or "网页"
        if it.get("account"):
            who += " · " + str(it.get("account"))
        lines.append("%d. [%s] %s（%s · %s）" % (i, it.get("category_name") or "活动", it.get("title"),
                                             who, it.get("published_label") or "时间未知"))
        if it.get("snippet"):
            lines.append("   " + str(it.get("snippet"))[:110])
        lines.append("   原文：" + str(it.get("url") or ""))
    return "\n".join(lines)


# ───────────────────────── actions ─────────────────────────

def _guard(fn):
    def wrapper(ctx, args):
        try:
            return fn(ctx, args if isinstance(args, dict) else {})
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001 - 动作级兜底，不让单次异常打崩 worker
            with contextlib.suppress(Exception):
                _log(ctx, "动作 %s 异常：%s: %s" % (getattr(ctx, "action", "?"), type(e).__name__, e), "error")
            return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    wrapper.__name__ = getattr(fn, "__name__", "action")
    return wrapper


@plugin.action("collect")
@_guard
def action_collect(ctx, args):
    """全网搜集 AI 活动。args.async=true 时后台执行并返回 job_id。"""
    settings = _load_settings()
    categories = args.get("category") or args.get("categories") or "all"
    query = str(args.get("query") or args.get("keyword") or "").strip()[:120]
    depth = args.get("depth") or None
    if depth is not None and str(depth).strip().lower() not in DEPTH_CAP:
        return {"ok": False, "error": "未知搜索深度：%s（可用：quick / standard / deep）" % depth}
    limit = _int_setting(args.get("limit"), 60, 1, 200)
    if _bool(args.get("async"), False):
        def _work(job):
            return _collect_impl(ctx, settings, categories, query, depth, job=job, limit=limit)

        job = ctx.start_job("collect", _work, meta={"query": query, "categories": str(categories), "depth": depth or settings["search_depth"]})
        return {"ok": True, "async": True, "job_id": job.id}
    return _collect_impl(ctx, settings, categories, query, depth, job=None, limit=limit)


@plugin.action("list_activities")
@_guard
def action_list(ctx, args):
    store = _load_store()
    return query_store(store, args, _load_settings())


@plugin.action("get_activity")
@_guard
def action_get_activity(ctx, args):
    store = _load_store()
    it = store["items"].get(str(args.get("id") or "").strip())
    if not it:
        return {"ok": False, "error": "活动不存在"}
    return {"ok": True, "item": _public_item(it)}


@plugin.action("mark_activity")
@_guard
def action_mark(ctx, args):
    aid = str(args.get("id") or "").strip()
    flag = str(args.get("flag") or "").strip().lower()
    store = _load_store()
    it = store["items"].get(aid)
    if not it:
        return {"ok": False, "error": "活动不存在"}
    mapping = {
        "favorite": ("favorite", True), "unfavorite": ("favorite", False),
        "joined": ("joined", True), "unjoined": ("joined", False),
        "ignored": ("ignored", True), "unignore": ("ignored", False),
        "read": ("read", True),
    }
    if flag not in mapping:
        return {"ok": False, "error": "未知标记：%s（可用：favorite/unfavorite/joined/unjoined/ignored/unignore/read）" % flag}
    key, val = mapping[flag]
    it[key] = val
    it["marked_at"] = _now()
    _save_store(store)
    return {"ok": True, "item": _public_item(it)}


@plugin.action("get_settings")
@_guard
def action_get_settings(ctx, args):
    s = _load_settings()
    return {"ok": True, "settings": s, "depths": DEPTH_LABEL, "version": VERSION}


@plugin.action("save_settings")
@_guard
def action_save_settings(ctx, args):
    cur = _load_settings()
    if "lookback_days" in args and args.get("lookback_days") not in (None, ""):
        cur["lookback_days"] = args.get("lookback_days")
    if "search_depth" in args:
        d = str(args.get("search_depth") or "").strip().lower()
        if d in DEPTH_CAP:
            cur["search_depth"] = d
    if "fetch_detail" in args:
        cur["fetch_detail"] = _bool(args.get("fetch_detail"), True)
    if "fetch_detail_limit" in args and args.get("fetch_detail_limit") not in (None, ""):
        cur["fetch_detail_limit"] = args.get("fetch_detail_limit")
    if "max_store" in args and args.get("max_store") not in (None, ""):
        cur["max_store"] = args.get("max_store")
    if "exclude_keywords" in args and args.get("exclude_keywords") is not None:
        cur["exclude_keywords"] = str(args.get("exclude_keywords") or "")[:600]
    cur["lookback_days"] = _int_setting(cur.get("lookback_days"), 30, 1, 365)
    cur["search_depth"] = cur.get("search_depth") if cur.get("search_depth") in DEPTH_CAP else "standard"
    cur["fetch_detail"] = _bool(cur.get("fetch_detail"), True)
    cur["fetch_detail_limit"] = _int_setting(cur.get("fetch_detail_limit"), 16, 0, 60)
    cur["max_store"] = _int_setting(cur.get("max_store"), 1000, 100, 5000)
    _save_json(SETTINGS_FILE, cur)
    _log(ctx, "设置已保存")
    return {"ok": True, "settings": cur, "depths": DEPTH_LABEL}


@plugin.action("overview")
@_guard
def action_overview(ctx, args):
    store = _load_store()
    s = _load_settings()
    items = list(store["items"].values())
    active = [it for it in items if not it.get("ignored")]
    runs = store.get("runs") or []
    return {
        "ok": True, "version": VERSION, "articles": len(items), "active": len(active),
        "wechat": sum(1 for it in active if it.get("source") == "wechat"),
        "favorite": sum(1 for it in items if it.get("favorite") and not it.get("ignored")),
        "joined": sum(1 for it in items if it.get("joined") and not it.get("ignored")),
        "last_run": runs[-1] if runs else None, "last_updated": store.get("updated_at") or "",
        "settings": s, "service": "全站 AI 活动搜集（比赛/征集/福利/注册邀请/内测/活动/招募）",
    }


@plugin.action("logs")
@_guard
def action_logs(ctx, args):
    try:
        n = max(1, min(_RUN_LOG_MAX, int(args.get("limit") or 80)))
    except (TypeError, ValueError):
        n = 80
    return {"ok": True, "logs": list(_RUN_LOG[-n:])}


@plugin.action("capability_finder")
@_guard
def action_capability(ctx, args):
    """对话能力：搜集/查询/标记 AI 活动。"""
    s = _load_settings()
    act = str(args.get("action") or "collect").strip().lower()
    if act in ("collect", "search", "find", "refresh", "update"):
        query = str(args.get("query") or args.get("keyword") or "").strip()[:120]
        category = args.get("category") or "all"
        depth = args.get("depth") or None
        if depth is not None and str(depth).strip().lower() not in DEPTH_CAP:
            depth = None
        try:
            days = int(args.get("days") or 0)
        except (TypeError, ValueError):
            days = 0
        if days > 0:
            s = dict(s, lookback_days=max(1, min(365, days)))
        try:
            limit = max(1, min(20, int(args.get("limit") or 10)))
        except (TypeError, ValueError):
            limit = 10
        r = _collect_impl(ctx, s, category, query, depth, job=None, limit=max(limit, 20))
        if not r.get("ok"):
            return r
        items = r.get("items") or []
        cat_all = (not category) or (isinstance(category, str) and category.strip().lower() == "all") \
            or (isinstance(category, (list, tuple)) and "all" in [str(x).lower() for x in category])
        if not cat_all:
            wanted = set(_selected_categories(category))
            items = [it for it in items if it.get("category") in wanted]
        if days > 0:
            cut = time.time() - days * 86400
            items = [it for it in items if int(it.get("published_ts") or 0) >= cut]
        if str(args.get("sort") or "").lower() == "score":
            items = sorted(items, key=lambda it: -int(it.get("score") or 0))
        items = items[:limit]
        header = "AI 活动搜集结果（新增 %d 条，共命中 %d 条；时间窗 %d 天）：" % (
            r.get("new", 0), r.get("found", 0), s.get("lookback_days", 30))
        msg = _format_message(items, header)
        if r.get("errors"):
            msg += "\n\n提示：部分搜索源暂不可用（" + "；".join(r["errors"][:3]) + "），结果可能不完整。"
        return {
            "ok": True, "action": "collect", "count": len(items), "new": r.get("new", 0),
            "found": r.get("found", 0), "total": r.get("total", 0), "items": items,
            "engines": r.get("engines") or {}, "errors": r.get("errors") or [],
            "message": msg, "elapsed_s": r.get("elapsed_s"),
        }
    if act in ("list", "latest", "query"):
        store = _load_store()
        q = query_store(store, args, s)
        if not q.get("ok"):
            return q
        items = q.get("items") or []
        try:
            limit = max(1, min(30, int(args.get("limit") or 15)))
        except (TypeError, ValueError):
            limit = 15
        items = items[:limit]
        header = "本地已收录 AI 活动（符合条件 %d 条，展示 %d 条）：" % (q.get("total", 0), len(items))
        return {"ok": True, "action": "list", "count": len(items), "total": q.get("total", 0),
                "items": items, "stats": q.get("stats"), "message": _format_message(items, header)}
    if act in ("detail", "get"):
        store = _load_store()
        it = store["items"].get(str(args.get("id") or "").strip())
        if not it:
            return {"ok": False, "error": "活动不存在"}
        pub = _public_item(it)
        return {"ok": True, "action": "detail", "item": pub,
                "message": _format_message([pub], "活动详情：")}
    if act in ("mark", "favorite", "ignore", "join"):
        flag = str(args.get("flag") or "").strip().lower()
        if not flag:
            flag = {"favorite": "favorite", "ignore": "ignored", "join": "joined"}.get(act, "")
            if flag == "ignored" and _bool(args.get("undo"), False):
                flag = "unignore"
            elif flag == "favorite" and _bool(args.get("undo"), False):
                flag = "unfavorite"
            elif flag == "joined" and _bool(args.get("undo"), False):
                flag = "unjoined"
        r = action_mark(ctx, {"id": args.get("id"), "flag": flag})
        if not r.get("ok"):
            return r
        return {"ok": True, "action": "mark", "item": r["item"], "message": "已更新标记：%s" % flag}
    if act in ("status", "stats"):
        ov = action_overview(ctx, {})
        runs = (_load_store().get("runs") or [])[-3:]
        msg = "本地共收录 %d 条 AI 活动（有效 %d 条，公众号 %d 条，收藏 %d，已参与 %d）。" % (
            ov.get("articles", 0), ov.get("active", 0), ov.get("wechat", 0),
            ov.get("favorite", 0), ov.get("joined", 0))
        if ov.get("last_run"):
            lr = ov["last_run"]
            msg += " 最近一次搜集：%s，命中 %s 条，新增 %s 条。" % (lr.get("at"), lr.get("found"), lr.get("new"))
        return {"ok": True, "action": "status", "overview": ov, "recent_runs": runs, "message": msg}
    return {"ok": False, "error": "未知 action：%s（可用：collect / list / detail / mark / status）" % act}


# ───────────────────────── 触发器 / 生命周期 ─────────────────────────

@plugin.command("ai_activity")
def cmd_collect(ctx, args):
    """命令行：全站搜集最新 AI 活动"""
    args = args if isinstance(args, dict) else {}
    r = _collect_impl(ctx, _load_settings(), args.get("category") or "all",
                      str(args.get("query") or ""), args.get("depth"), job=None,
                      limit=_int_setting(args.get("limit"), 10, 1, 30))
    if not r.get("ok"):
        return r
    items = (r.get("items") or [])[:10]
    return {"ok": True, "count": len(items), "new": r.get("new", 0), "found": r.get("found", 0),
            "items": items, "message": _format_message(items, r.get("message") or "")}


@plugin.command("ai_activity_list")
def cmd_list(ctx, args):
    """命令行：查看已收录的 AI 活动"""
    args = args if isinstance(args, dict) else {}
    r = query_store(_load_store(), dict(args, limit=args.get("limit") or 15), _load_settings())
    if not r.get("ok"):
        return r
    items = r.get("items") or []
    return {"ok": True, "count": len(items), "total": r.get("total", 0), "items": items,
            "message": _format_message(items, "本地已收录 AI 活动（共 %d 条）：" % r.get("total", 0))}


@plugin.on_start
def _on_start(ctx):
    _init_log()
    s = _load_settings()
    store = _load_store()
    _log(ctx, "ai_activity_finder v%s 启动：本地活动 %d 条，时间窗 %d 天，深度=%s" % (
        VERSION, len(store["items"]), s["lookback_days"], s["search_depth"]))


@plugin.on_stop
def _on_stop(ctx):
    _log(ctx, "ai_activity_finder 停止")


if __name__ == "__main__":
    plugin.run()
