# -*- coding: utf-8 -*-
"""搜索引擎适配层：百度 / 360 / 必应 / 搜狗微信。

只做「拿回原始结果、解析跳转链接、抓文章发布时间」，不做分类与打分。
所有网络请求均带超时且失败抛异常，由 main.py 的并发调度层捕获并汇总为引擎错误，
单个引擎不可用不会拖垮整次搜集。
"""
from __future__ import annotations

import html
import re
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urljoin, urlparse, urlunparse

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")

_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
}
_SOGOU_HEADERS = dict(_HEADERS, Referer="https://weixin.sogou.com/")

_TIMEOUT = 12
_RESOLVE_CACHE = {}
_RESOLVE_LOCK = threading.Lock()


# ───────────────────────── 文本 / 日期工具 ─────────────────────────

def clean_text(s):
    """去标签、去 <em> 高亮、反转义实体、压缩空白。"""
    s = str(s or "")
    s = re.sub(r"<script[^>]*>.*?</script>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<style[^>]*>.*?</style>", " ", s, flags=re.S | re.I)
    s = re.sub(r"</?em[^>]*>", "", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


_CN_DATE_RE = re.compile(r"(20\d{2})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*日?")
_MD_DATE_RE = re.compile(r"(?<![\d年/\-.])(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_REL_RE = re.compile(r"(\d+)\s*(分钟|小时|天|周|个月)前|(刚刚|刚才|今天|昨天|前天)")


def parse_date(text, now=None):
    """从文本中提取日期/相对时间 → (unix_ts, 原文片段)。提取不到返回 (0, "")。"""
    s = str(text or "")
    if not s:
        return 0, ""
    now_dt = datetime.fromtimestamp(now if now is not None else time.time())

    m = _CN_DATE_RE.search(s)
    if m:
        try:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            dt = datetime(y, mo, d, 12, 0, 0)
            if dt.timestamp() > now_dt.timestamp() + 86400 * 2:
                # 未来日期大概率不是发布时间，忽略
                return 0, ""
            return int(dt.timestamp()), m.group(0).strip()
        except ValueError:
            pass

    m = _MD_DATE_RE.search(s)
    if m:
        try:
            mo, d = int(m.group(1)), int(m.group(2))
            dt = datetime(now_dt.year, mo, d, 12, 0, 0)
            if dt.timestamp() > now_dt.timestamp() + 86400 * 7:
                dt = datetime(now_dt.year - 1, mo, d, 12, 0, 0)
            return int(dt.timestamp()), m.group(0).strip()
        except ValueError:
            pass

    m = _REL_RE.search(s)
    if m:
        tok = m.group(3)
        if tok in ("刚刚", "刚才"):
            return int(now_dt.timestamp()) - 60, m.group(0).strip()
        if tok == "今天":
            return int(datetime(now_dt.year, now_dt.month, now_dt.day, 12).timestamp()), m.group(0).strip()
        if tok == "昨天":
            return int((datetime(now_dt.year, now_dt.month, now_dt.day, 12) - timedelta(days=1)).timestamp()), m.group(0).strip()
        if tok == "前天":
            return int((datetime(now_dt.year, now_dt.month, now_dt.day, 12) - timedelta(days=2)).timestamp()), m.group(0).strip()
        try:
            n = int(m.group(1))
        except ValueError:
            n = 0
        unit = m.group(2)
        delta = {"分钟": timedelta(minutes=n), "小时": timedelta(hours=n),
                 "天": timedelta(days=n), "周": timedelta(weeks=n),
                 "个月": timedelta(days=30 * n)}.get(unit)
        if delta is not None:
            return int((now_dt - delta).timestamp()), m.group(0).strip()
    return 0, ""


def _abs_url(base, href):
    href = html.unescape(str(href or "").strip())
    if not href:
        return ""
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("/"):
        return urljoin(base, href)
    return href


# ───────────────────────── 跳转链接还原 ─────────────────────────

def is_redirector(url):
    try:
        p = urlparse(str(url or ""))
    except Exception:
        return False
    host = (p.netloc or "").lower()
    path = p.path or ""
    if host.endswith("baidu.com") and path.startswith("/link"):
        return True
    if host.endswith("so.com") and path.startswith("/link"):
        return True
    if host.endswith("sogou.com") and path.startswith("/link"):
        return True
    return False


def _resolve_sogou(url, timeout=8):
    try:
        r = requests.get(url, headers=_SOGOU_HEADERS, timeout=timeout, allow_redirects=True)
    except Exception:
        return url
    if "mp.weixin.qq.com" in r.url:
        return r.url
    txt = r.text or ""
    parts = re.findall(r"url\s*\+=\s*'([^']*)'", txt)
    if parts:
        u = html.unescape("".join(parts)).replace("@", "")
        if u.startswith(("http://", "https://")):
            return u
    m = re.search(r"window\.location\.(?:replace|href)\s*[=(]\s*[\"']([^\"']+)", txt)
    if m:
        return html.unescape(m.group(1))
    return url


def resolve_url(url, timeout=8):
    """还原百度/360/搜狗跳转链接为原文地址；普通 URL 原样返回（带缓存）。"""
    url = str(url or "").strip()
    if not url.startswith(("http://", "https://")):
        return url
    with _RESOLVE_LOCK:
        if url in _RESOLVE_CACHE:
            return _RESOLVE_CACHE[url]
    cur = url
    try:
        for _ in range(4):
            if not is_redirector(cur):
                break
            if "sogou.com/link" in cur:
                cur = _resolve_sogou(cur, timeout=timeout)
                break
            r = requests.get(cur, headers=_HEADERS, timeout=timeout, allow_redirects=False)
            loc = str(r.headers.get("location") or "").strip()
            if r.status_code in (301, 302, 303, 307, 308) and loc:
                cur = _abs_url(cur, loc)
                continue
            txt = r.text or ""
            m = (re.search(r"window\.location\.replace\(\s*[\"']([^\"']+)", txt)
                 or re.search(r"URL=['\"]([^'\"]+)['\"]", txt)
                 or re.search(r"location\.href\s*=\s*[\"']([^\"']+)", txt))
            if m:
                cur = html.unescape(m.group(1))
                continue
            # 360 有时直接 200 返回带真实地址的 meta refresh
            m = re.search(r'content="0;\s*url=([^"\']+)"', txt, re.I)
            if m:
                cur = html.unescape(m.group(1))
                continue
            break
    except Exception:
        pass
    with _RESOLVE_LOCK:
        if len(_RESOLVE_CACHE) > 4000:
            _RESOLVE_CACHE.clear()
        _RESOLVE_CACHE[url] = cur
    return cur


# ───────────────────────── 各搜索引擎 ─────────────────────────

def _pack(title, url, snippet, engine, published_text="", published_ts=0, category_hint=""):
    return {
        "title": clean_text(title),
        "url": url,
        "snippet": clean_text(snippet),
        "engine": engine,
        "published_ts": int(published_ts or 0),
        "published_text": str(published_text or ""),
        "category_hint": category_hint,
    }


def search_baidu(query, num=10, timeout=_TIMEOUT, category_hint=""):
    r = requests.get("https://www.baidu.com/s", params={"wd": query, "rn": 20},
                     headers=_HEADERS, timeout=timeout)
    txt = r.text or ""
    if "百度安全验证" in txt or "wappass.baidu.com" in r.url:
        raise RuntimeError("百度触发安全验证")
    ms = list(re.finditer(
        r'<h3[^>]*>\s*<a[^>]*href="(https?://(?:www\.)?baidu\.com/link\?url=[^"]+)"[^>]*>(.*?)</a>',
        txt, re.S))
    out = []
    for i, m in enumerate(ms):
        if len(out) >= num:
            break
        title = clean_text(m.group(2))
        if len(title) < 4:
            continue
        url = html.unescape(m.group(1))
        end = ms[i + 1].start() if i + 1 < len(ms) else min(len(txt), m.start() + 7000)
        seg = txt[m.end():min(end, m.end() + 7000)]
        snippet = ""
        for cls in ("summary-text", "c-abstract", "content-right", "c-span-last"):
            sm = re.search(r'class="[^"]*' + cls + r'[^"]*"[^>]*>(.*?)</(?:div|span|p)>', seg, re.S)
            if sm:
                snippet = clean_text(sm.group(1))
                if len(snippet) >= 12:
                    break
        time_txt = ""
        tm = re.search(r'class="[^"]*cos-line-clamp[^"]*"[^>]*>(.*?)</', seg, re.S)
        if tm:
            time_txt = clean_text(tm.group(1))
        ts, matched = parse_date((time_txt + " " + seg[:1200]) if time_txt else seg[:2500])
        if not snippet:
            plain = clean_text(re.sub(r"\{[^{}]{0,2000}\}", " ", seg))
            snippet = plain[:180]
        if not ts:
            ts, matched = parse_date(snippet)
        if snippet.startswith(time_txt + " - ") or snippet.startswith(time_txt + " "):
            snippet = snippet[len(time_txt):].lstrip(" -")
        out.append(_pack(title, url, snippet[:320], "baidu",
                         matched or time_txt, ts, category_hint))
    return out


def search_so360(query, num=10, timeout=_TIMEOUT, category_hint=""):
    r = requests.get("https://www.so.com/s", params={"q": query, "pn": 1},
                     headers=_HEADERS, timeout=timeout)
    txt = r.text or ""
    if "验证码" in txt[:3000] or "security.so.com" in r.url:
        raise RuntimeError("360 搜索触发验证码")
    blocks = re.findall(r'<li class="res-list[^"]*"[^>]*>(.*?)</li>', txt, re.S)
    out = []
    for b in blocks:
        if len(out) >= num:
            break
        m = re.search(r'<h3[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not m:
            continue
        title = clean_text(m.group(2))
        if len(title) < 4:
            continue
        url = _abs_url("https://www.so.com", m.group(1))
        if "news.so.com/ns" in url or "so.com/search/so" in url:
            continue
        real = re.search(r'data-mdurl="([^"]+)"', b)
        if real and str(real.group(1)).startswith(("http://", "https://")):
            url = html.unescape(real.group(1))
        sn = re.search(r'<p class="res-desc"[^>]*>(.*?)</p>', b, re.S)
        snippet = clean_text(sn.group(1)) if sn else ""
        ts, matched = parse_date(snippet)
        if not ts:
            ts, matched = parse_date(title)
        out.append(_pack(title, url, snippet[:320], "so360", matched, ts, category_hint))
    return out


def search_bing(query, num=10, timeout=_TIMEOUT, category_hint=""):
    r = requests.get("https://cn.bing.com/search", params={"q": query, "count": 20, "setlang": "zh-CN"},
                     headers=_HEADERS, timeout=timeout)
    txt = r.text or ""
    blocks = re.findall(r'<li class="b_algo".*?</li>', txt, re.S)
    out = []
    for b in blocks:
        if len(out) >= num:
            break
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not m:
            continue
        url = html.unescape(m.group(1))
        if not url.startswith(("http://", "https://")):
            continue
        title = clean_text(m.group(2))
        if len(title) < 4:
            continue
        sn = re.search(r'<p[^>]*>(.*?)</p>', b, re.S)
        snippet = clean_text(sn.group(1)) if sn else ""
        ts, matched = parse_date(snippet)
        if not ts:
            ts, matched = parse_date(title)
        out.append(_pack(title, url, snippet[:320], "bing", matched, ts, category_hint))
    return out


def search_sogou_weixin(query, num=10, timeout=8, category_hint=""):
    r = requests.get("https://weixin.sogou.com/weixin", params={"type": 2, "query": query},
                     headers=_SOGOU_HEADERS, timeout=timeout)
    txt = r.text or ""
    if not txt.strip():
        raise RuntimeError("搜狗微信返回空响应（接口被风控或网络不可达）")
    if "antispider" in str(r.url) or "seccodeImage" in txt or "请输入验证码" in txt[:4000]:
        raise RuntimeError("搜狗微信触发验证码")
    blocks = re.findall(r'<li[^>]*id="sogou_vr_[^"]*"[^>]*>(.*?)</li>', txt, re.S)
    out = []
    for b in blocks:
        if len(out) >= num:
            break
        m = re.search(r'<h3>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not m:
            continue
        title = clean_text(m.group(2))
        if len(title) < 4:
            continue
        url = _abs_url("https://weixin.sogou.com", m.group(1))
        sm = re.search(r'<p class="txt-info"[^>]*>(.*?)</p>', b, re.S)
        snippet = clean_text(sm.group(1)) if sm else ""
        ts, matched = parse_date(snippet)
        if not ts:
            # 搜狗结果里发布时间常见于 <span class="s2"> 或 timestamp
            tm = re.search(r'timestamp[^>]*>\s*(\d{10})', b) or re.search(r"timeConvert\('(\d{10})'\)", b)
            if tm:
                ts = int(tm.group(1))
        out.append(_pack(title, url, snippet[:320], "sogou_weixin", matched, ts, category_hint))
    return out


ENGINES = {
    "baidu": search_baidu,
    "so360": search_so360,
    "bing": search_bing,
    "sogou_weixin": search_sogou_weixin,
}


# ───────────────────────── 文章详情（发布时间 / 公众号名） ─────────────────────────

_ACCOUNT_RES = [
    re.compile(r'var\s+nickname\s*=\s*["\']([^"\']{1,60})["\']'),
    re.compile(r'nickname\s*[:=]\s*htmlDecode\(\s*["\']([^"\']{1,60})["\']'),
    re.compile(r'<meta\s+property="og:article:author"\s+content="([^"]{1,60})"', re.I),
    re.compile(r'<strong[^>]*class="profile_nickname"[^>]*>([^<]{1,60})</strong>'),
]
_META_TITLE_RE = re.compile(r'<meta\s+property="og:title"\s+content="([^"]+)"', re.I)
_META_DESC_RE = re.compile(r'<meta\s+(?:property|name)="(?:og:description|description)"\s+content="([^"]+)"', re.I)
_PUB_RES = [
    re.compile(r'<meta\s+property="article:published_time"\s+content="([^"]+)"', re.I),
    re.compile(r'<meta\s+property="og:release_date"\s+content="([^"]+)"', re.I),
    re.compile(r'"datePublished"\s*:\s*"([^"]+)"'),
    re.compile(r'<time[^>]*datetime="([^"]+)"', re.I),
]
_WX_TS_RES = [
    re.compile(r'var\s+ct\s*=\s*["\'](\d{10})["\']'),
    re.compile(r'create_time\s*[:=]\s*["\']?(\d{10})'),
    re.compile(r'publish_time\s*[:=]\s*["\']?(\d{10})'),
]


def _parse_iso_date(s):
    s = str(s or "").strip()
    if not s:
        return 0
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", s)
    if m:
        try:
            return int(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12).timestamp())
        except ValueError:
            return 0
    if re.match(r"^\d{10}$", s):
        return int(s)
    return 0


def fetch_article_meta(url, timeout=10):
    """抓原文页的发布时间 / 公众号名 / 摘要。失败返回空字段，不抛异常。"""
    info = {"ts": 0, "account": "", "title": "", "description": "", "final_url": ""}
    url = str(url or "").strip()
    if not url.startswith(("http://", "https://")):
        return info
    is_wx = "mp.weixin.qq.com" in url
    headers = dict(_HEADERS)
    if is_wx:
        headers["User-Agent"] = MOBILE_UA
    try:
        r = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    except Exception:
        return info
    if r.status_code != 200:
        return info
    try:
        r.encoding = "utf-8"
    except Exception:
        pass
    txt = r.text or ""
    info["final_url"] = str(r.url or url)
    wx_now = is_wx or "mp.weixin.qq.com" in info["final_url"]
    if wx_now:
        if "环境异常" in txt[:3000] or "访问过于频繁" in txt[:3000]:
            return info
        for pat in _WX_TS_RES:
            m = pat.search(txt)
            if m:
                try:
                    info["ts"] = int(m.group(1))
                    break
                except ValueError:
                    pass
        for pat in _ACCOUNT_RES:
            m = pat.search(txt)
            if m:
                info["account"] = clean_text(html.unescape(m.group(1)))[:40]
                break
    if not info["ts"]:
        for pat in _PUB_RES:
            m = pat.search(txt)
            if m:
                info["ts"] = _parse_iso_date(html.unescape(m.group(1)))
                if info["ts"]:
                    break
    mt = _META_TITLE_RE.search(txt)
    if mt:
        info["title"] = clean_text(html.unescape(mt.group(1)))[:200]
    md = _META_DESC_RE.search(txt)
    if md:
        info["description"] = clean_text(html.unescape(md.group(1)))[:300]
    if not info["description"]:
        om = re.search(r'<meta\s+name="description"\s+content="([^"]+)"', txt, re.I)
        if om:
            info["description"] = clean_text(html.unescape(om.group(1)))[:300]
    # 时间合理性：只接受 2015 年之后且不超过当前 2 天
    if info["ts"]:
        if info["ts"] < 1420070400 or info["ts"] > time.time() + 2 * 86400:
            info["ts"] = 0
    return info
