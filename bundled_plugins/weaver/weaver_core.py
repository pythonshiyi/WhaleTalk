# -*- coding: utf-8 -*-
"""织网者（weaver）采集核心。

四块职责（不依赖宿主，可单独 import 测试）：
- 登录态：AuthStore（data_dir/auth.json，本地私有、按名分区）
- 取数：fetch() 阶梯升级 curl_cffi → httpx → requests；is_blocked() 识别风控页
- 抽取：extract_blocks() 多候选回退（css / anchor / semantic / regex）；
         auto_discover() 无配方时启发式发现列表；learn_from_result() 把本轮命中的候选前移自愈
- 存储：RecipeStore（sqlite：recipes / runs / healing）
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from urllib.parse import urljoin

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

BLOCK_HINTS = (
    "验证码", "人机验证", "安全验证", "请完成验证", "滑动验证", "访问过于频繁",
    "访问受限", "captcha", "access denied", "too many requests", "forbidden",
    "just a moment", "cf-chl",
)


# ── 基础工具 ────────────────────────────────────────────────────────────────

def norm_text(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def page_title(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", str(html or ""), re.S | re.I)
    return norm_text(m.group(1)) if m else ""


def parse_cookie_header(text):
    """把 "a=1; b=2" 解析成 dict。"""
    out = {}
    for part in str(text or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, _, v = part.partition("=")
        k = k.strip()
        if k:
            out[k] = v.strip()
    return out


def normalize_cookies(raw):
    """统一收口：支持 cookie 头字符串 / cookie 数组（浏览器导出）/ dict / 上面几种的 JSON 文本。"""
    if raw is None:
        return {}
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return {}
        if s[:1] in ("{", "["):
            try:
                raw = json.loads(s)
            except ValueError:
                return parse_cookie_header(s)
        else:
            return parse_cookie_header(s)
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items() if str(k)}
    out = {}
    if isinstance(raw, list):
        for c in raw:
            if isinstance(c, dict) and c.get("name"):
                out[str(c["name"])] = str(c.get("value", ""))
    return out


# ── 登录态档案 ──────────────────────────────────────────────────────────────

class AuthStore:
    """登录态档案：data_dir/auth.json，按名字存档（cookies + headers）。"""

    def __init__(self, data_dir):
        self.data_dir = str(data_dir or ".")
        os.makedirs(self.data_dir, exist_ok=True)
        self.path = os.path.join(self.data_dir, "auth.json")
        self._lock = threading.Lock()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        if not isinstance(data.get("profiles"), dict):
            data["profiles"] = {}
        return data

    def _save(self, data):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        # silent-except: Windows chmod 只尽力设置只读标记，失败不影响登录态保存
        except OSError:
            pass

    def list_profiles(self):
        """列表只暴露元信息，不回传 cookie 值。"""
        with self._lock:
            data = self._load()
        out = []
        for name, prof in sorted(data.get("profiles", {}).items()):
            if not isinstance(prof, dict):
                continue
            out.append({
                "name": name,
                "cookie_count": len(prof.get("cookies") or {}),
                "header_count": len(prof.get("headers") or {}),
                "note": str(prof.get("note") or ""),
                "updated_at": prof.get("updated_at") or 0,
            })
        return out

    def get(self, name):
        name = str(name or "").strip()
        with self._lock:
            data = self._load()
        prof = data.get("profiles", {}).get(name)
        if not isinstance(prof, dict):
            return None
        return {
            "cookies": dict(prof.get("cookies") or {}),
            "headers": dict(prof.get("headers") or {}),
            "note": str(prof.get("note") or ""),
            "updated_at": prof.get("updated_at") or 0,
        }

    def save(self, name, *, cookies=None, headers=None, note=""):
        name = str(name or "").strip()
        if not name:
            raise ValueError("缺少档案名")
        if len(name) > 64:
            raise ValueError("档案名过长（≤64）")
        prof = {
            "cookies": {str(k): str(v) for k, v in (cookies or {}).items()},
            "headers": {str(k): str(v) for k, v in (headers or {}).items()},
            "note": str(note or "")[:200],
            "updated_at": time.time(),
        }
        with self._lock:
            data = self._load()
            data["profiles"][name] = prof
            self._save(data)
        return {"name": name, "cookies": len(prof["cookies"]), "headers": len(prof["headers"]),
                "updated_at": prof["updated_at"]}

    def delete(self, name):
        name = str(name or "").strip()
        with self._lock:
            data = self._load()
            existed = name in data.get("profiles", {})
            data.get("profiles", {}).pop(name, None)
            self._save(data)
        return existed


# ── 取数阶梯 ────────────────────────────────────────────────────────────────

def _header(resp, name):
    h = getattr(resp, "headers", None) or {}
    try:
        return str(h.get(name) or h.get(name.title()) or "")
    except Exception:  # noqa: BLE001 - 不同 HTTP 库 headers 行为差异
        return ""


def _fetch_curl_cffi(url, headers, cookies, timeout):
    from curl_cffi import requests as creq
    kw = {"timeout": timeout, "impersonate": "chrome", "allow_redirects": True}
    if headers:
        kw["headers"] = headers
    if cookies:
        kw["cookies"] = cookies
    r = creq.get(url, **kw)
    return int(r.status_code), r.text or "", str(r.url), _header(r, "content-type")


def _fetch_httpx(url, headers, cookies, timeout):
    import httpx
    with httpx.Client(follow_redirects=True, timeout=timeout,
                      headers=headers or None, cookies=cookies or None) as client:
        r = client.get(url)
    return int(r.status_code), r.text or "", str(r.url), _header(r, "content-type")


def _fetch_requests(url, headers, cookies, timeout):
    import requests
    r = requests.get(url, headers=headers or {}, cookies=cookies or None,
                     timeout=timeout, allow_redirects=True)
    r.encoding = r.apparent_encoding or r.encoding
    return int(r.status_code), r.text or "", str(r.url), _header(r, "content-type")


def _fetch_playwright(url, headers, cookies, timeout, wait_ms=1800):
    """可选 L3 浏览器渲染：curl/httpx 拿不到 SPA 正文时再启用。

    Playwright 为可选依赖；未安装时抛 RuntimeError，由上层记录并保留 HTTP 结果。
    """
    from playwright.sync_api import sync_playwright
    wait_ms = max(0, min(int(wait_ms or 1800), 15000))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(
                locale="zh-CN",
                user_agent=(headers or {}).get("User-Agent") or UA,
                extra_http_headers={
                    k: v for k, v in (headers or {}).items()
                    if str(k).lower() not in ("user-agent", "cookie")
                } or None,
            )
            if cookies:
                ctx.add_cookies([{"name": str(k), "value": str(v), "url": url} for k, v in cookies.items()])
            page = ctx.new_page()
            resp = page.goto(url, wait_until="domcontentloaded", timeout=max(1000, int(float(timeout) * 1000)))
            try:
                page.wait_for_load_state("networkidle", timeout=min(4000, wait_ms + 1500))
            # silent-except: 有长连接/轮询时 networkidle 可能永不触发，继续固定等待即可
            except Exception:  # noqa: BLE001 - 有长连接时 networkidle 可能永不触发
                pass
            page.wait_for_timeout(wait_ms)
            html = page.content() or ""
            status = int(resp.status) if resp is not None else 200
            final_url = page.url or url
            return status, html, final_url, "text/html"
        finally:
            browser.close()


_ENGINES = {
    "curl_cffi": _fetch_curl_cffi,
    "httpx": _fetch_httpx,
    "requests": _fetch_requests,
}


def looks_like_spa(html):
    """轻量判断：返回壳几乎无正文但带脚本与常见前端根节点。"""
    raw = str(html or "")
    if "<script" not in raw.lower():
        return False
    low = raw.lower()
    if not any(x in low for x in ('id="app"', "id='app'", 'id="root"', "id='root'",
                                  'id="__next"', "id='__next'")):
        return False
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return len(norm_text(text)) < 180


def is_blocked(status, text):
    """返回 (是否疑似被风控/未登录, 原因)。"""
    try:
        st = int(status or 0)
    except (TypeError, ValueError):
        st = 0
    low = str(text or "")[:6000].lower()
    if st == 401:
        return True, "HTTP 401（可能需要登录态）"
    if st in (403, 429, 503):
        return True, f"HTTP {st}"
    for h in BLOCK_HINTS:
        if h in low:
            return True, f"页面含风控提示：{h}"
    return False, ""


def _fetch_result(name, status, text, final, ctype, url, t0, headers=None):
    blocked, reason = is_blocked(status, text)
    return {
        "ok": 200 <= status < 400,
        "status": status,
        "url": final or url,
        "request_url": url,
        "engine": name,
        "elapsed_ms": int((time.time() - t0) * 1000),
        "bytes": len(text or ""),
        "content_type": ctype,
        "html": text or "",
        "blocked": blocked,
        "block_reason": reason,
        "error": "" if 200 <= status < 400 else f"HTTP {status}",
    }


def fetch(url, *, headers=None, cookies=None, timeout=20.0, engine="auto", retry=1,
          render_fallback=False, render_wait_ms=1800):
    """按阶梯取数：curl_cffi（TLS 指纹）→ httpx → requests；可选 Playwright 渲染。

    - engine="playwright"：直接走浏览器渲染（适合纯 JS/SPA）。
    - auto + render_fallback=True：HTTP 返回空壳/风控时自动尝试 Playwright，仍失败则保留原结果。
    """
    t0 = time.time()
    hdrs = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if str(k or "").strip():
                hdrs[str(k)] = str(v)
    ck = cookies if isinstance(cookies, dict) and cookies else None
    if str(engine or "").strip().lower() == "playwright":
        try:
            status, text, final, ctype = _fetch_playwright(url, hdrs, ck, timeout, wait_ms=render_wait_ms)
            return _fetch_result("playwright", status, text, final, ctype, url, t0)
        except Exception as e:  # noqa: BLE001 - Playwright 不可用/渲染失败时降级 HTTP
            last_err = f"playwright: {type(e).__name__}: {e}"
            engine = "auto"
    else:
        last_err = ""
    order = [engine] if engine and engine != "auto" else ["curl_cffi", "httpx", "requests"]
    result = None
    for name in order:
        fn = _ENGINES.get(str(name or "").strip())
        if fn is None:
            last_err = f"未知引擎：{name}"
            continue
        for attempt in range(int(retry or 0) + 1):
            try:
                status, text, final, ctype = fn(url, hdrs, ck, timeout)
            except Exception as e:  # noqa: BLE001 - 引擎失败换下一个
                last_err = f"{name}: {type(e).__name__}: {e}"
                break
            blocked, reason = is_blocked(status, text)
            if blocked and attempt < int(retry or 0):
                time.sleep(1.5 * (attempt + 1))
                continue
            result = _fetch_result(name, status, text, final, ctype, url, t0)
            break
        if result is not None:
            break
    if result is None:
        result = {
            "ok": False, "status": 0, "url": url, "request_url": url, "engine": "",
            "elapsed_ms": int((time.time() - t0) * 1000), "bytes": 0, "content_type": "",
            "html": "", "blocked": False, "block_reason": "", "error": last_err or "取数失败",
        }
    need_render = bool(render_fallback) and (
        (result.get("ok") and not result.get("blocked") and looks_like_spa(result.get("html")))
        or (not result.get("ok") or result.get("blocked"))
    )
    if need_render:
        try:
            status, text, final, ctype = _fetch_playwright(url, hdrs, ck, timeout, wait_ms=render_wait_ms)
            rendered = _fetch_result("playwright", status, text, final, ctype, url, t0)
            rendered["rendered_from"] = result.get("engine") or ""
            if rendered.get("ok") and not rendered.get("blocked"):
                return rendered
        except Exception as e:  # noqa: BLE001 - 可选依赖/渲染失败不影响 HTTP 结果
            result["render_error"] = f"{type(e).__name__}: {e}"
    return result


def make_soup(html):
    from bs4 import BeautifulSoup
    try:
        return BeautifulSoup(str(html or ""), "lxml")
    except Exception:  # noqa: BLE001 - lxml 缺失时退回内置解析器
        return BeautifulSoup(str(html or ""), "html.parser")


# ── 候选求值（抗改版的核心）────────────────────────────────────────────────

def _node_value(node, attr):
    attr = str(attr or "text").lower()
    if attr == "text":
        return norm_text(node.get_text(" ", strip=True))
    v = node.get(attr)
    if isinstance(v, (list, tuple)):
        v = " ".join(str(x) for x in v)
    return norm_text(v)


def _strip_label(text, label):
    t = norm_text(text)
    i = t.find(label)
    if i < 0:
        return t
    t = t[:i] + t[i + len(label):]
    return norm_text(t).lstrip("：: -—|").strip()


def _find_anchor(scope, text):
    """找包含锚点文本的最深（文本最短）元素。"""
    hits = []
    for el in scope.find_all(True):
        own = norm_text(el.get_text(" ", strip=True))
        if text in own:
            hits.append((len(own), el))
    if not hits:
        own = norm_text(scope.get_text(" ", strip=True)) if hasattr(scope, "get_text") else ""
        return scope if text in own else None
    hits.sort(key=lambda t: t[0])
    return hits[0][1]


def _eval_css(scope, cand):
    attr = str(cand.get("attr") or "text")
    sel = str(cand.get("selector") or "").strip()
    if not sel:
        return _node_value(scope, attr) if cand.get("self") else ""
    try:
        node = scope.select_one(sel)
    except Exception:  # noqa: BLE001 - 非法选择器视为未命中
        return ""
    if node is None:
        return ""
    return _node_value(node, attr)


def _eval_anchor(scope, cand):
    text = str(cand.get("text") or "").strip()
    if not text:
        return ""
    pick = str(cand.get("pick") or "next").lower()
    el = _find_anchor(scope, text)
    if el is None:
        return ""
    own = norm_text(el.get_text(" ", strip=True))
    if pick == "self":
        val = _strip_label(own, text)
        if val:
            return val
        pick = "next"
    elif pick == "parent":
        p = el.parent
        if p is None:
            return ""
        return _strip_label(norm_text(p.get_text(" ", strip=True)), text)
    elif pick == "prev":
        sib = el.find_previous_sibling()
        if sib is not None:
            return norm_text(sib.get_text(" ", strip=True))
        return _strip_label(own, text)
    # next
    for sib in el.next_siblings:
        if getattr(sib, "name", None):
            v = norm_text(sib.get_text(" ", strip=True))
        else:
            v = norm_text(str(sib))
        if v and v not in ("：", ":", "-", "—", "|", "/"):
            return v
    p = el.parent
    if p is not None:
        nxt = p.find_next_sibling()
        if nxt is not None:
            v = norm_text(nxt.get_text(" ", strip=True))
            if v:
                return v
    return _strip_label(own, text)


def _eval_semantic(scope, cand):
    kws = [str(k).lower() for k in (cand.get("keywords") or []) if str(k).strip()]
    if not kws:
        return ""
    attr = str(cand.get("attr") or "text")
    found = ""
    for el in scope.find_all(True):
        blob = " ".join([
            " ".join(el.get("class") or []), str(el.get("id") or ""), str(el.get("name") or ""),
            str(el.get("itemprop") or ""), str(el.get("data-testid") or ""),
            str(el.get("data-test") or ""), str(el.get("aria-label") or ""),
        ]).lower()
        if any(k in blob for k in kws):
            v = _node_value(el, attr)
            if v:
                found = v
    return found


def _eval_regex(scope, cand):
    pat = str(cand.get("pattern") or "")
    if not pat:
        return ""
    text = norm_text(scope.get_text(" ", strip=True)) if hasattr(scope, "get_text") else str(scope)
    m = re.search(pat, text, re.S | re.I)
    if not m:
        return ""
    try:
        return norm_text(m.group(int(cand.get("group", 0))))
    except (IndexError, ValueError):
        return norm_text(m.group(0))


_EVAL = {
    "css": _eval_css,
    "anchor": _eval_anchor,
    "semantic": _eval_semantic,
    "regex": _eval_regex,
}


def eval_candidate(scope, cand):
    if not isinstance(cand, dict):
        return ""
    fn = _EVAL.get(str(cand.get("kind") or "css").lower())
    if fn is None:
        return ""
    try:
        return fn(scope, cand)
    except Exception:  # noqa: BLE001 - 单个候选求值失败不阻断其它候选
        return ""


def _post_value(v, fspec, base_url):
    v = norm_text(v)
    if not v:
        return ""
    if str((fspec or {}).get("type") or "").lower() == "url" and base_url:
        v = urljoin(base_url, v)
    pat = (fspec or {}).get("regex")
    if pat:
        m = re.search(str(pat), v)
        if not m:
            return ""
        v = m.group(1) if m.groups() else m.group(0)
    return norm_text(v)


def _field_value(block, fspec, base_url):
    """按候选顺序尝试，第一个非空值胜出。返回 (value, 命中候选序号 或 -1)。"""
    fspec = fspec if isinstance(fspec, dict) else {}
    for idx, cand in enumerate(fspec.get("candidates") or []):
        v = eval_candidate(block, cand)
        if not v:
            continue
        v = _post_value(v, fspec, base_url)
        if v:
            return v, idx
    return "", -1


# ── 无配方时的启发式发现 ───────────────────────────────────────────────────

def default_fields():
    """通用字段候选（title / link / text），作为配方草稿。"""
    return {
        "title": {"type": "text", "candidates": [
            {"kind": "css", "selector": "h1, h2, h3, h4", "attr": "text"},
            {"kind": "css", "selector": "a[href]", "attr": "text"},
            {"kind": "anchor", "text": "标题", "pick": "next"},
            {"kind": "semantic", "keywords": ["title", "name", "标题", "名称"], "attr": "text"},
        ]},
        "link": {"type": "url", "candidates": [
            {"kind": "css", "selector": "a[href]", "attr": "href"},
        ]},
        "text": {"type": "text", "candidates": [
            {"kind": "css", "self": True, "attr": "text"},
        ]},
    }


def _css_path(el):
    parts = []
    cur = el
    while cur is not None and getattr(cur, "name", None) and cur.name != "html":
        parent = cur.parent
        if parent is None or getattr(parent, "name", None) in (None, "[document]"):
            break
        sibs = parent.find_all(cur.name, recursive=False)
        try:
            idx = sibs.index(cur) + 1
        except ValueError:
            idx = 1
        parts.append(f"{cur.name}:nth-of-type({idx})")
        cur = parent
    return " > ".join(reversed(parts))


def auto_selector(soup, parent, tag, blocks):
    """把启发式发现的列表转成可复用 css 选择器（先在页面上验证等价）。"""
    try:
        p = _css_path(parent)
        if not p:
            return ""
        sel = f"{p} > {tag}"
        got = soup.select(sel)
        if len(got) == len(blocks) and all(a is b for a, b in zip(got, blocks)):
            return sel
    # silent-except: 路径构造/校验失败时不返回自动选择器，由调用方回退
    except Exception:  # noqa: BLE001 - 路径不可用就不带回
        pass
    return ""


def auto_discover(soup):
    """找页面里重复的兄弟块（列表）。返回 (blocks, 描述, info)。"""
    best = None
    for parent in soup.find_all(True):
        if parent.name in ("html", "head", "body"):
            continue
        kids = parent.find_all(True, recursive=False)
        if len(kids) < 3:
            continue
        groups = {}
        for k in kids:
            groups.setdefault(k.name, []).append(k)
        for tag, items in groups.items():
            if len(items) < 3:
                continue
            texts = [norm_text(it.get_text(" ", strip=True)) for it in items]
            nonempty = [t for t in texts if len(t) >= 6]
            if len(nonempty) < 3:
                continue
            avg = sum(len(t) for t in nonempty) / float(len(nonempty))
            links = sum(1 for it in items if it.find("a", href=True))
            score = len(items) * min(avg, 160.0) + links * 40.0
            if best is None or score > best[0]:
                best = (score, parent, tag, items)
    if best is None:
        return [], "", {}
    _, parent, tag, items = best
    sel = auto_selector(soup, parent, tag, items)
    desc = f"{parent.name} > {tag}"
    return items, desc, {"parent": parent, "tag": tag, "selector": sel, "score": best[0]}


# ── 抗改版抽取 ──────────────────────────────────────────────────────────────

def extract_blocks(soup, recipe, base_url=""):
    """按配方抽取列表。多候选回退 + 自愈事件上报。

    返回：
      {ok, count, items, used_list, used_fields, missing, events}
      used_fields: {字段: 本轮多数行命中的候选序号}；-1 表示全空
    """
    recipe = recipe if isinstance(recipe, dict) else {}
    events = []
    list_spec = recipe.get("list") if isinstance(recipe.get("list"), dict) else {}
    sel = str(list_spec.get("selector") or "").strip()
    blocks = []
    used_list = ""
    if sel:
        try:
            blocks = soup.select(sel)
        except Exception:  # noqa: BLE001
            blocks = []
        if blocks:
            used_list = "selector"
        else:
            events.append({"type": "list_miss", "selector": sel})
    if not blocks:
        blocks, desc, info = auto_discover(soup)
        if blocks:
            used_list = "auto"
            new_sel = info.get("selector") or ""
            events.append({"type": "list_heal", "old": sel, "new": new_sel, "desc": desc})

    fields = recipe.get("fields") if isinstance(recipe.get("fields"), dict) else {}
    if not fields:
        fields = default_fields()

    items = []
    counts = {f: {} for f in fields}
    for blk in blocks:
        row = {}
        for fname, fspec in fields.items():
            val, idx = _field_value(blk, fspec or {}, base_url)
            row[fname] = val
            counts[fname][idx] = counts[fname].get(idx, 0) + 1
        items.append(row)

    used_fields = {}
    for fname, cnt in counts.items():
        best_idx, best_n = -1, -1
        for idx in sorted(cnt):
            if cnt[idx] > best_n:
                best_idx, best_n = idx, cnt[idx]
        used_fields[fname] = best_idx

    missing = {f: sum(1 for it in items if not it.get(f)) for f in fields}
    return {
        "ok": True, "count": len(items), "items": items,
        "used_list": used_list, "used_fields": used_fields,
        "missing": missing, "events": events,
    }


def learn_from_result(recipe, result):
    """把本轮成功命中的候选前移（配方自愈），返回变化说明列表。"""
    changes = []
    if not isinstance(recipe, dict) or not isinstance(result, dict):
        return changes
    for ev in result.get("events") or []:
        if ev.get("type") == "list_heal" and ev.get("new"):
            lst = recipe.setdefault("list", {})
            old = str(lst.get("selector") or "")
            if old != ev["new"]:
                lst["selector"] = ev["new"]
                changes.append(f"列表选择器改为 {ev['new']}（旧：{old or '空'}）")
    used = result.get("used_fields") or {}
    fields = recipe.get("fields") if isinstance(recipe.get("fields"), dict) else {}
    for fname, idx in used.items():
        if not isinstance(idx, int) or idx <= 0:
            continue
        spec = fields.get(fname)
        if not isinstance(spec, dict):
            continue
        cands = spec.get("candidates") or []
        if idx < len(cands):
            cands.insert(0, cands.pop(idx))
            changes.append(f"字段 {fname} 首选候选改为原第 {idx} 个（原首选已失效）")
    return changes


def parse_pages(spec, default=(1,)):
    """'1-3,7' → [1,2,3,7]；空/非法 → default。"""
    s = str(spec or "").strip()
    if not s:
        return list(default)
    out = []
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            try:
                a, b = int(a), int(b)
            except ValueError:
                continue
            if b < a:
                a, b = b, a
            out.extend(range(a, min(b, a + 100) + 1))
        else:
            try:
                out.append(int(part))
            # silent-except: 非法页码片段忽略，最终回退默认页码
            except ValueError:
                pass
    return out or list(default)


def dedup_key(row):
    if not isinstance(row, dict):
        return ""
    link = str(row.get("link") or row.get("url") or "").strip()
    if link:
        return "u:" + link
    title = str(row.get("title") or "").strip()
    txt = str(row.get("text") or "").strip()
    return "t:" + (title or txt[:160])


def diff_items(old_items, new_items, limit=50):
    """按 dedup_key 对比两次抓取结果，返回新增/删除/变更。"""
    old_map = {}
    for it in old_items or []:
        if isinstance(it, dict):
            old_map[dedup_key(it)] = it
    new_map = {}
    for it in new_items or []:
        if isinstance(it, dict):
            new_map[dedup_key(it)] = it
    added = [new_map[k] for k in new_map if k not in old_map]
    removed = [old_map[k] for k in old_map if k not in new_map]
    changed = []
    for k in new_map:
        if k not in old_map:
            continue
        a, b = old_map[k], new_map[k]
        if any(norm_text(a.get(f)) != norm_text(b.get(f)) for f in set(a) | set(b)):
            changed.append({"key": k, "old": a, "new": b})
    try:
        limit = max(1, min(int(limit or 50), 500))
    except (TypeError, ValueError):
        limit = 50
    return {
        "added": added[:limit], "removed": removed[:limit], "changed": changed[:limit],
        "counts": {"added": len(added), "removed": len(removed), "changed": len(changed),
                   "unchanged": max(0, len(new_map) - len(added) - len(changed))},
        "changed_any": bool(added or removed or changed),
    }


# ── 配方 / 运行 / 自愈 / 快照 存储 ─────────────────────────────────────────

class RecipeStore:
    def __init__(self, data_dir):
        os.makedirs(str(data_dir or "."), exist_ok=True)
        self.path = os.path.join(str(data_dir or "."), "weaver.sqlite3")
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS recipes ("
                "id TEXT PRIMARY KEY, name TEXT, url TEXT, auth TEXT, data TEXT, "
                "created_at REAL, updated_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS runs ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id TEXT, url TEXT, ok INTEGER, "
                "count INTEGER, engine TEXT, healed INTEGER, duration_ms INTEGER, error TEXT, "
                "created_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS healing ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id TEXT, detail TEXT, created_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS snapshots ("
                "recipe_id TEXT PRIMARY KEY, data TEXT, updated_at REAL)")

    def close(self):
        with self._lock:
            try:
                self._conn.close()
            # silent-except: 关闭 sqlite 连接失败不影响进程退出
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _recipe_id(recipe):
        rid = str(recipe.get("id") or "").strip()
        if not rid:
            rid = "r_" + time.strftime("%Y%m%d_%H%M%S", time.localtime()) + "_" + \
                re.sub(r"[^a-z0-9]", "", str(time.time_ns())[-6:])
        return rid[:64]

    def save_recipe(self, recipe):
        if not isinstance(recipe, dict):
            raise ValueError("recipe 必须是对象")
        recipe = dict(recipe)
        recipe["id"] = self._recipe_id(recipe)
        now = time.time()
        recipe.setdefault("created_at", now)
        recipe["updated_at"] = now
        data = json.dumps(recipe, ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO recipes (id, name, url, auth, data, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "name=excluded.name, url=excluded.url, auth=excluded.auth, data=excluded.data, "
                "updated_at=excluded.updated_at",
                (recipe["id"], str(recipe.get("name") or ""), str(recipe.get("url") or ""),
                 str(recipe.get("auth") or ""), data, float(recipe["created_at"]), now))
        return recipe

    def get_recipe(self, rid):
        rid = str(rid or "").strip()
        with self._lock:
            row = self._conn.execute("SELECT data FROM recipes WHERE id=?", (rid,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["data"])
        except (TypeError, ValueError):
            return None

    def list_recipes(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, url, auth, updated_at FROM recipes ORDER BY updated_at DESC").fetchall()
        return [{"id": r["id"], "name": r["name"], "url": r["url"], "auth": r["auth"],
                 "updated_at": r["updated_at"]} for r in rows]

    def delete_recipe(self, rid):
        rid = str(rid or "").strip()
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM recipes WHERE id=?", (rid,))
        return cur.rowcount > 0

    def count_recipes(self):
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM recipes").fetchone()
        return int(row["n"] if row else 0)

    def add_run(self, record):
        rec = record if isinstance(record, dict) else {}
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO runs (recipe_id, url, ok, count, engine, healed, duration_ms, error, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (str(rec.get("recipe_id") or ""), str(rec.get("url") or ""),
                 1 if rec.get("ok") else 0, int(rec.get("count") or 0),
                 str(rec.get("engine") or ""), 1 if rec.get("healed") else 0,
                 int(rec.get("duration_ms") or 0), str(rec.get("error") or "")[:500], time.time()))

    def list_runs(self, limit=20):
        try:
            limit = max(1, min(int(limit or 20), 200))
        except (TypeError, ValueError):
            limit = 20
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, recipe_id, url, ok, count, engine, healed, duration_ms, error, created_at "
                "FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def add_healing(self, recipe_id, changes):
        items = [str(c) for c in (changes or []) if str(c).strip()]
        if not items:
            return
        now = time.time()
        with self._lock, self._conn:
            for c in items[:20]:
                self._conn.execute("INSERT INTO healing (recipe_id, detail, created_at) VALUES (?,?,?)",
                                   (str(recipe_id or ""), c[:300], now))

    def list_healing(self, limit=20):
        try:
            limit = max(1, min(int(limit or 20), 200))
        except (TypeError, ValueError):
            limit = 20
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, recipe_id, detail, created_at FROM healing ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_snapshot(self, recipe_id):
        rid = str(recipe_id or "").strip()
        if not rid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT data, updated_at FROM snapshots WHERE recipe_id=?", (rid,)).fetchone()
        if row is None:
            return None
        try:
            items = json.loads(row["data"])
        except (TypeError, ValueError):
            items = []
        return {"items": items if isinstance(items, list) else [], "updated_at": row["updated_at"]}

    def save_snapshot(self, recipe_id, items):
        rid = str(recipe_id or "").strip()
        if not rid:
            return False
        data = json.dumps(items if isinstance(items, list) else [], ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO snapshots (recipe_id, data, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(recipe_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                (rid, data, time.time()))
        return True

    def stats(self):
        healed = 0
        snapshots = 0
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM healing").fetchone()
            healed = int(row["n"] if row else 0)
            row2 = self._conn.execute("SELECT COUNT(*) AS n FROM snapshots").fetchone()
            snapshots = int(row2["n"] if row2 else 0)
        return {"recipes": self.count_recipes(), "healing_events": healed, "snapshots": snapshots}
