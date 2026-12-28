# -*- coding: utf-8 -*-
"""搜索引擎适配层：百度 / 360 / 必应 / 搜狗微信。

只做「拿回原始结果、解析跳转链接、抓文章发布时间」，不做分类与打分。
所有网络请求均带超时且失败抛异常，由 main.py 的并发调度层捕获并汇总为引擎错误，
单个引擎不可用不会拖垮整次搜集。
"""
from __future__ import annotations

import difflib
import hashlib
import html
import json
import re
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urljoin, urlparse, urlunparse

import requests

# 搜狗系对普通 requests 的 TLS 指纹会直接返回验证码；宿主环境自带 curl_cffi 时用它模拟 Chrome
try:
    from curl_cffi import requests as cffi_requests
except Exception:  # pragma: no cover - 缺少时仍可运行，只是搜狗更易触发验证码
    cffi_requests = None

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
_CANON_CACHE = {}
_CANON_LOCK = threading.Lock()
_BAIDU_BLOCKED_UNTIL = 0.0
_BAIDU_LOCK = threading.Lock()
_BAIDU_BLOCK_SECONDS = 300
_SOGOU_BLOCKED_UNTIL = 0.0
_SOGOU_LOCK = threading.Lock()
_SOGOU_SESSION = None
_SOGOU_LAST_REQ = 0.0
_SOGOU_INTERVAL = 0.9
_SOGOU_BLOCK_SECONDS = 180


def sogou_blocked():
    return time.time() < _SOGOU_BLOCKED_UNTIL


def mark_sogou_blocked():
    global _SOGOU_BLOCKED_UNTIL
    with _SOGOU_LOCK:
        _SOGOU_BLOCKED_UNTIL = max(_SOGOU_BLOCKED_UNTIL, time.time() + _SOGOU_BLOCK_SECONDS)


def baidu_blocked():
    return time.time() < _BAIDU_BLOCKED_UNTIL


def mark_baidu_blocked():
    global _BAIDU_BLOCKED_UNTIL
    with _BAIDU_LOCK:
        _BAIDU_BLOCKED_UNTIL = max(_BAIDU_BLOCKED_UNTIL, time.time() + _BAIDU_BLOCK_SECONDS)


def _is_baidu_captcha(resp):
    url = str(getattr(resp, "url", "") or "")
    txt = str(getattr(resp, "text", "") or "")
    if any(x in url for x in ("bioc-static", "wappass", "/captcha", "verify")):
        return True
    if "百度安全验证" in txt[:4000] or "安全验证码" in txt[:4000]:
        return True
    if len(txt) < 20000 and ("验证" in txt[:4000] or "captcha" in txt[:4000].lower()):
        return True
    return False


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


def parse_publish_date(text, now=None):
    """从搜索摘要中提取**发布时间**，避免把「报名截止 1 月 15 日」这类活动日期误当发布时间。

    规则：
    - 相对时间（N 分钟/小时/天/周前、昨天、前天、今天、刚刚）直接认作发布时间；
    - 绝对日期只接受出现在摘要开头（如「2026年12月20日 · ...」「12月25日 - ...」）或紧跟
      「发布/更新/发表于」等关键词的；正文中间的日期（多为截止/活动日期）忽略。
    """
    s = str(text or "").strip()
    if not s:
        return 0, ""
    m = _REL_RE.search(s)
    if m:
        return parse_date(m.group(0), now=now)
    tm = re.match(r"^\s*((?:20\d{2}\s*[年\-/.]\s*)?\d{1,2}\s*[月\-/.]\s*\d{1,2}\s*日?)", s)
    if tm:
        g = tm.group(1)
        if _CN_DATE_RE.fullmatch(g.strip()) or _MD_DATE_RE.fullmatch(g.strip()):
            ts, txt = parse_date(g, now=now)
            if ts:
                return ts, txt or g.strip()
    pm = re.search(r"(?:发布(?:时间|于)?|更新(?:时间|于)?|发表于|发布时间\s*[:：])\s*[:：]?\s*"
                   r"((?:20\d{2}\s*[年\-/.]\s*)?\d{1,2}\s*[月\-/.]\s*\d{1,2}\s*日?)", s)
    if pm:
        return parse_date(pm.group(1), now=now)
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

def _pack(title, url, snippet, engine, published_text="", published_ts=0, category_hint="", **extra):
    item = {
        "title": clean_text(title),
        "url": url,
        "snippet": clean_text(snippet),
        "engine": engine,
        "published_ts": int(published_ts or 0),
        "published_text": str(published_text or ""),
        "category_hint": category_hint,
    }
    if extra:
        item.update(extra)
    return item


def search_baidu(query, num=10, timeout=_TIMEOUT, category_hint=""):
    if baidu_blocked():
        raise RuntimeError("百度触发安全验证，本次已暂停百度搜索（约 5 分钟后自动恢复）")
    r = requests.get("https://www.baidu.com/s", params={"wd": query, "rn": 20},
                     headers=_HEADERS, timeout=timeout)
    txt = r.text or ""
    if _is_baidu_captcha(r):
        mark_baidu_blocked()
        raise RuntimeError("百度触发安全验证，本次已暂停百度搜索（约 5 分钟后自动恢复）")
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
        # 优先用百度明确给出的时间字段（如「7天前」「2026年12月20日」），不要从摘要正文里乱抓日期（可能是报名截止日）
        ts, matched = parse_date(time_txt) if time_txt else (0, "")
        if not snippet:
            plain = clean_text(re.sub(r"\{[^{}]{0,2000}\}", " ", seg))
            snippet = plain[:180]
        if not ts:
            ts, matched = parse_publish_date(snippet)
        if snippet.startswith(time_txt + " - ") or snippet.startswith(time_txt + " "):
            snippet = snippet[len(time_txt):].lstrip(" -")
        out.append(_pack(title, url, snippet[:320], "baidu",
                         matched or time_txt, ts, category_hint))
    return out


_MOBILE_HEADERS = {
    "User-Agent": MOBILE_UA,
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def search_baidu_mobile(query, num=10, timeout=_TIMEOUT, category_hint=""):
    """百度移动版（m.baidu.com）搜索。

    关键用途：`site:mp.weixin.qq.com ...` 查询能直接返回带 __biz/mid/idx/sn 的
    微信公众号**永久原文链接**与摘要，且风控强度远低于桌面版百度（桌面版常触发
    安全验证，移动版实测稳定）。结果卡片里的 dataUrl 字段就是真实原文地址。
    """
    r = requests.get("https://m.baidu.com/s", params={"word": query},
                     headers=_MOBILE_HEADERS, timeout=timeout)
    txt = r.text or ""
    if len(txt) < 50000 or ("wappass.baidu.com" in str(r.url) and "dataUrl" not in txt):
        raise RuntimeError("百度移动搜索返回异常或触发验证")
    ms = list(re.finditer(
        r'dataUrl(?:&quot;|")\s*:\s*(?:&quot;|")(https?://[^"&]+(?:&amp;[^"&]+)*)(?:&quot;|")', txt))
    out = []
    for i, m in enumerate(ms):
        if len(out) >= num:
            break
        url = html.unescape(m.group(1))
        if not url.startswith(("http://", "https://")):
            continue
        end = ms[i + 1].start() if i + 1 < len(ms) else min(len(txt), m.start() + 7000)
        seg = txt[m.end():min(end, m.end() + 6500)]
        hm = re.search(r"<h3[^>]*>(.*?)</h3>", seg, re.S)
        if not hm:
            continue
        title = re.sub(r"[\ue000-\uf8ff]", "", html.unescape(re.sub(r"<[^>]+>|<!--.*?-->", " ", hm.group(1), flags=re.S)))
        title = clean_text(title)
        if len(title) < 4:
            continue
        snippet = ""
        sm = re.search(r'"text"\s*:\s*"((?:[^"\\]|\\.)*)"', seg)
        if sm:
            try:
                snippet = clean_text(json.loads('"' + sm.group(1) + '"'))
            except Exception:
                snippet = clean_text(sm.group(1))
        if not snippet:
            # 摘要字段缺席时退化为卡片文本（去掉标题后的部分）
            plain = clean_text(seg)
            snippet = plain.replace(title, "", 1).strip()[:200]
        account = ""
        am = re.search(r'"(?:sourceName|source_name|authorName)"\s*:\s*"([^"]{2,40})"', seg)
        if am:
            account = clean_text(am.group(1))[:40]
        date_txt = ""
        ts, matched = parse_publish_date(snippet)
        out.append(_pack(title, url, snippet[:320], "baidu_mobile", date_txt or matched, ts,
                         category_hint, account=account))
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
        ts, matched = parse_publish_date(snippet)
        if not ts:
            ts, matched = parse_publish_date(title)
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
        ts, matched = parse_publish_date(snippet)
        if not ts:
            ts, matched = parse_publish_date(title)
        out.append(_pack(title, url, snippet[:320], "bing", matched, ts, category_hint))
    return out


def _sogou_get(url, params, timeout=10):
    """搜狗页面用 curl_cffi 模拟 Chrome 访问。

    普通 requests 会被 TLS 指纹识别直接跳验证码；即使 curl_cffi，短时间连续请求
    3~5 次后也会触发验证码，所以这里用共享 Session + 串行节流（约 0.9s/次），
    命中验证码后熔断 10 分钟，避免后续请求继续撞墙。
    """
    global _SOGOU_SESSION, _SOGOU_LAST_REQ, _SOGOU_BLOCKED_UNTIL
    if sogou_blocked():
        raise RuntimeError("搜狗微信触发验证码，已熔断（约 3 分钟后自动恢复）")
    with _SOGOU_LOCK:
        if sogou_blocked():
            raise RuntimeError("搜狗微信触发验证码，已熔断（约 3 分钟后自动恢复）")
        wait = _SOGOU_INTERVAL - (time.time() - _SOGOU_LAST_REQ)
        if wait > 0:
            time.sleep(wait)
        try:
            if cffi_requests is not None:
                if _SOGOU_SESSION is None:
                    _SOGOU_SESSION = cffi_requests.Session(impersonate="chrome")
                resp = _SOGOU_SESSION.get(url, params=params, timeout=timeout, allow_redirects=True)
            else:
                resp = requests.get(url, params=params, headers=_SOGOU_HEADERS, timeout=timeout, allow_redirects=True)
        finally:
            _SOGOU_LAST_REQ = time.time()
        if "captcha" in str(getattr(resp, "url", "") or "") or "/antispider" in str(getattr(resp, "url", "") or ""):
            _SOGOU_BLOCKED_UNTIL = max(_SOGOU_BLOCKED_UNTIL, time.time() + _SOGOU_BLOCK_SECONDS)
            _SOGOU_SESSION = None
        return resp


def _parse_sogou_card(block):
    """解析搜狗新版微信搜索卡片（<article class="result-card">）。"""
    title, href, snippet, account, date_txt = "", "", "", "", ""
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", block, re.S):
        attrs, inner = m.group(1), m.group(2)
        if "linkid" not in attrs:
            continue
        hm = re.search(r'href="([^"]+)"', attrs)
        link = html.unescape(hm.group(1)) if hm else ""
        if "title" in attrs and not title:
            title = clean_text(inner)
            href = link
        elif "summary" in attrs and not snippet:
            snippet = clean_text(inner)
        elif "metainfo" in attrs and not (account or date_txt):
            spans = [clean_text(x) for x in re.findall(r"<span[^>]*>(.*?)</span>", inner, re.S)]
            for s in spans:
                if not s:
                    continue
                if re.search(r"20\d{2}[-/年.]\d{1,2}[-/月.]\d{1,2}|^\d+天前$|^昨天$|^前天$", s):
                    date_txt = s
                elif not account:
                    account = s
    return title, href, snippet, account, date_txt


def search_sogou_weixin(query, num=10, timeout=10, category_hint=""):
    """搜狗微信搜索（新版入口 www.sogou.com/iweixin）。

    返回结果自带公众号名与发布日期，链接是 mp.weixin.qq.com 的签名跳转地址；
    main.py 会进一步用百度精确标题回查把链接还原成 __biz/mid/idx/sn 永久原文地址。
    """
    r = _sogou_get("https://www.sogou.com/iweixin",
                   {"tab": "weixin_vertical", "query": query, "s_from": "input"}, timeout=timeout)
    txt = r.text or ""
    final_url = str(getattr(r, "url", "") or "")
    if "captcha" in final_url or "/antispider" in final_url or "seccodeImage" in txt:
        mark_sogou_blocked()
        raise RuntimeError("搜狗微信触发验证码（curl_cffi %s），本次已暂停搜狗微信（约 3 分钟后自动恢复）" % (
            "可用" if cffi_requests is not None else "不可用"))
    if not txt.strip():
        raise RuntimeError("搜狗微信返回空响应（接口被风控或网络不可达）")
    out = []
    # 新版卡片式结果
    for b in re.findall(r'<article class="result-card".*?</article>', txt, re.S):
        if len(out) >= num:
            break
        title, href, snippet, account, date_txt = _parse_sogou_card(b)
        if len(title) < 4 or not href:
            continue
        if "mp.weixin.qq.com" not in href:
            continue
        url = href.replace("http://mp.weixin.qq.com", "https://mp.weixin.qq.com", 1)
        ts, matched = parse_date(date_txt) if date_txt else parse_publish_date(snippet)
        out.append(_pack(title, url, snippet[:320], "sogou_weixin", date_txt or matched, ts,
                         category_hint, account=account[:40], need_canonical=True))
    if out:
        return out
    # 兼容旧版结果页（<li id="sogou_vr_...">）
    blocks = re.findall(r'<li[^>]*id="sogou_vr_[^"]*"[^>]*>(.*?)</li>', txt, re.S)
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
        ts, matched = parse_publish_date(snippet)
        if not ts:
            tm = re.search(r"timestamp[^>]*>\s*(\d{10})", b) or re.search(r"timeConvert\('(\d{10})'\)", b)
            if tm:
                ts = int(tm.group(1))
        out.append(_pack(title, url, snippet[:320], "sogou_weixin", matched, ts, category_hint,
                         need_canonical=("mp.weixin.qq.com" in url)))
    return out


def _norm_title(s):
    return re.sub(r"[\s\W_]+", "", str(s or "").lower())


def resolve_wechat_canonical(title, timeout=8):
    """把搜狗微信的签名跳转链接还原为微信公众号永久原文链接。

    做法：用百度 `"标题" site:mp.weixin.qq.com` 精确回查，标题匹配（>=0.72 相似度）后
    解析百度跳转得到 __biz/mid/idx/sn 规范链接。失败返回空串。
    """
    t = str(title or "").strip()
    if not t:
        return ""
    key = _norm_title(t)[:80]
    with _CANON_LOCK:
        if key in _CANON_CACHE:
            return _CANON_CACHE[key]
    target = key
    qt = re.sub(r'["“”\'\r\n]', " ", t)
    qt = re.sub(r"\s+", " ", qt).strip()[:60]
    queries = ['"%s" site:mp.weixin.qq.com' % qt]
    short = qt[:24].strip()
    if short and short != qt:
        queries.append(short + " site:mp.weixin.qq.com")
    result = ""
    if baidu_blocked():
        return ""
    for q in queries:
        try:
            r = requests.get("https://www.baidu.com/s", params={"wd": q, "rn": 10},
                             headers=_HEADERS, timeout=timeout)
        except Exception:
            continue
        if _is_baidu_captcha(r):
            mark_baidu_blocked()
            break
        txt = r.text or ""
        ms = list(re.finditer(
            r'<h3[^>]*>\s*<a[^>]*href="(https?://(?:www\.)?baidu\.com/link\?url=[^"]+)"[^>]*>(.*?)</a>',
            txt, re.S))
        best, best_score = "", 0.0
        for m in ms[:6]:
            ct = clean_text(m.group(2))
            nt = _norm_title(ct)
            if not nt:
                continue
            if target and (target in nt or nt in target):
                score = 1.0
            else:
                score = difflib.SequenceMatcher(None, target[:40], nt[:40]).ratio()
            if score > best_score:
                best_score, best = score, m.group(1)
            if score >= 0.95:
                break
        if best and best_score >= 0.72:
            u = resolve_url(html.unescape(best), timeout=timeout)
            if "mp.weixin.qq.com" in u and not is_redirector(u):
                result = u
                break
    # 只缓存成功结果，失败下次可重试
    if result:
        with _CANON_LOCK:
            if len(_CANON_CACHE) > 3000:
                _CANON_CACHE.clear()
            _CANON_CACHE[key] = result
    return result


ENGINES = {
    "baidu": search_baidu,
    "baidu_mobile": search_baidu_mobile,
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
