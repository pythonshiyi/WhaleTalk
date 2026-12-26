# -*- coding: utf-8 -*-
"""织网者（weaver）采集核心。

四块职责（不依赖宿主，可单独 import 测试）：
- 登录态：AuthStore（data_dir/auth.json，本地私有、按名分区，支持 allowed domains）
- 取数：fetch() 阶梯升级 curl_cffi → httpx → requests；is_blocked() 识别风控页；
        URL 安全校验（SSRF / scheme / 重定向逐跳）、可选 robots.txt、按域名限速、
        可选 Playwright 渲染（浏览器复用 + 请求拦截）
- 抽取：extract_blocks() 多候选回退（css / anchor / semantic / regex）；
        auto_discover() 无配方时启发式发现列表；learn_from_result() 带护栏的候选前移自愈
- 存储：RecipeStore（sqlite：recipes / recipe_revisions / runs / healing / snapshots）
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import socket
import sqlite3
import threading
import time
import uuid
from urllib.parse import urljoin, urlparse

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

BLOCK_HINTS = (
    "验证码", "人机验证", "安全验证", "请完成验证", "滑动验证", "访问过于频繁",
    "访问受限", "captcha", "access denied", "too many requests", "forbidden",
    "just a moment", "cf-chl",
)

MAX_REDIRECTS = 5
MIN_HEAL_ROWS = 3
MIN_HEAL_RATE = 0.8
_REVISION_KEEP = 10


class UrlBlockedError(RuntimeError):
    """URL 被安全策略（SSRF / 协议 / robots）拦截。"""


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


# ── URL 安全校验（SSRF / scheme）────────────────────────────────────────────

_NUMERIC_LABEL_RE = re.compile(r"0x[0-9a-f]+|\d+", re.IGNORECASE)
_STRICT_LABEL_RE = re.compile(r"0|[1-9]\d{0,2}")
_SAFE_SCHEMES = ("http", "https")


def _classify_numeric_host(host):
    """区分规范点分十进制与非规范数值型主机（整数/十六进制/缺段等）。"""
    h = host[:-1] if (len(host) > 1 and host.endswith(".")) else host
    labels = h.split(".")
    if not all(_NUMERIC_LABEL_RE.fullmatch(p) for p in labels):
        return (None, None)
    if len(labels) == 4 and all(
        _STRICT_LABEL_RE.fullmatch(p) and int(p) <= 255 for p in labels
    ):
        return ("clean", ".".join(labels))
    return ("ambiguous", None)


def host_of(url):
    try:
        return str(urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def host_matches_domains(host, domains):
    host = str(host or "").strip().lower().rstrip(".")
    if not host:
        return False
    for d in normalize_domains(domains):
        if d == "*":
            return True
        if d.startswith("*."):
            base = d[2:]
            if base and host.endswith("." + base):
                return True
        elif host == d or host.endswith("." + d):
            return True
    return False


def normalize_domains(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = re.split(r"[,;\s]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        parts = [str(x) for x in raw]
    else:
        parts = [str(raw)]
    out = []
    for p in parts:
        s = str(p or "").strip().lower()
        if not s:
            continue
        if "://" in s:
            try:
                s = str(urlparse(s).hostname or "").lower()
            except ValueError:
                continue
        s = s.split("/")[0].rstrip(".")
        if s and s not in out:
            out.append(s)
    return out[:30]


def _is_metadata_or_link_local(addr):
    return bool(addr.is_link_local)


def _ip_block_reason(ip, allow_private):
    """IP 字面量的拦截原因；允许内网时仍拦截链路本地/元数据地址。"""
    if _is_metadata_or_link_local(ip) or ip.is_unspecified or ip.is_multicast:
        return "云元数据/链路本地地址"
    if allow_private:
        return ""
    if ip.is_loopback:
        return "回环地址"
    if ip.is_private or ip.is_reserved:
        return "内网/保留地址"
    return ""


def check_url(url, *, allow_private=False):
    """URL 安全校验：仅 http/https，默认阻止回环/内网/链路本地/保留段（含 DNS 重绑定）。"""
    s = str(url or "").strip()
    if not s:
        return "URL 为空"
    try:
        u = urlparse(s)
    except ValueError:
        return f"URL 解析失败：{s[:80]}"
    scheme = str(u.scheme or "").lower()
    if scheme not in _SAFE_SCHEMES:
        return f"只允许 http/https 协议（SSRF 防护）：{s[:80]}"
    host = str(u.hostname or "").lower()
    if not host:
        return f"URL 主机名解析失败：{s[:80]}"
    if host in ("metadata.google.internal", "metadata"):
        return f"已阻止访问云元数据地址（SSRF 防护）：{s[:80]}"
    kind, canon = _classify_numeric_host(host)
    if kind == "ambiguous":
        return f"已阻止非规范数值型主机（SSRF 防护）：{s[:80]}"
    if kind == "clean":
        host = canon
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        reason = _ip_block_reason(ip, allow_private)
        if reason:
            return f"已阻止访问{reason}（SSRF 防护）：{s[:80]}"
        return ""
    if host in ("localhost", "ipv6-localhost") or host.endswith(".localhost"):
        if not allow_private:
            return f"已阻止访问本地地址（SSRF 防护）：{s[:80]}"
        return ""
    # 域名先解析，任一解析结果落内网/元数据即拦截（防 DNS 重绑定）
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET | socket.AF_INET6, socket.SOCK_STREAM)
    except Exception:  # noqa: BLE001 - 离线/DNS 不可用时 fail-open，避免误杀
        return ""
    seen = set()
    for info in infos:
        try:
            addr_s = (info[4] or ["", ""])[0]
            addr_s = str(addr_s).split("%")[0]
            if addr_s in seen:
                continue
            seen.add(addr_s)
            addr = ipaddress.ip_address(addr_s)
        except (ValueError, IndexError, TypeError):
            continue
        if _is_metadata_or_link_local(addr) or addr.is_unspecified or addr.is_multicast:
            return f"已阻止访问内网/链路本地地址（SSRF 防护）：{s[:80]}"
        if allow_private:
            continue
        if addr.is_loopback or addr.is_private or addr.is_reserved:
            return f"已阻止访问内网/回环/保留地址（SSRF 防护）：{s[:80]}"
    return ""


def _ensure_url_allowed(url, allow_private=False):
    reason = check_url(url, allow_private=allow_private)
    if reason:
        raise UrlBlockedError(reason)


# ── robots.txt / 按域名限速 ─────────────────────────────────────────────────

_ROBOTS_LOCK = threading.Lock()
_ROBOTS_CACHE = {}


def robots_allowed(url, ua=UA, timeout=3.0, cache_ttl=600):
    """检查 robots.txt 是否允许抓取；取不到 robots.txt 时放行。"""
    try:
        u = urlparse(str(url or ""))
        origin = f"{u.scheme}://{u.netloc}"
    except ValueError:
        return True
    if not origin or origin == "://":
        return True
    now = time.time()
    with _ROBOTS_LOCK:
        entry = _ROBOTS_CACHE.get(origin)
    if entry and now - entry[0] < cache_ttl:
        rp = entry[1]
    else:
        rp = None
        try:
            import urllib.request

            class _NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    return None

            req = urllib.request.Request(origin + "/robots.txt", headers={"User-Agent": ua})
            opener = urllib.request.build_opener(_NoRedirect)
            with opener.open(req, timeout=max(1.0, min(float(timeout or 3.0), 5.0))) as resp:
                body = resp.read(200000).decode("utf-8", "replace")
            from urllib.robotparser import RobotFileParser
            rp = RobotFileParser()
            rp.parse(body.splitlines())
        except Exception:  # noqa: BLE001 - robots 不可达/无 robots.txt 直接放行
            rp = None
        with _ROBOTS_LOCK:
            _ROBOTS_CACHE[origin] = (now, rp)
    if rp is None:
        return True
    try:
        return bool(rp.can_fetch(ua or UA, url))
    except Exception:  # noqa: BLE001 - robotparser 解析异常时放行
        return True


_THROTTLE_LOCK = threading.Lock()
_HOST_NEXT_TS = {}


def _throttle_host(url, min_interval_ms):
    """按主机名限速：同一 host 的两次请求至少间隔 min_interval_ms。"""
    try:
        interval = float(min_interval_ms or 0) / 1000.0
    except (TypeError, ValueError):
        return
    if interval <= 0:
        return
    interval = min(interval, 60.0)
    host = host_of(url)
    if not host:
        return
    now = time.time()
    with _THROTTLE_LOCK:
        last = _HOST_NEXT_TS.get(host, 0.0)
        if last <= now:
            _HOST_NEXT_TS[host] = now + interval
            return
        wait = last - now
        _HOST_NEXT_TS[host] = last + interval
    if wait > 0:
        time.sleep(wait)


# ── 登录态档案 ──────────────────────────────────────────────────────────────

class AuthStore:
    """登录态档案：data_dir/auth.json，按名字存档（cookies + headers + domains）。"""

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
                "domains": list(prof.get("domains") or []),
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
            "domains": list(prof.get("domains") or []),
            "note": str(prof.get("note") or ""),
            "updated_at": prof.get("updated_at") or 0,
        }

    def save(self, name, *, cookies=None, headers=None, note="", domains=None):
        name = str(name or "").strip()
        if not name:
            raise ValueError("缺少档案名")
        if len(name) > 64:
            raise ValueError("档案名过长（≤64）")
        with self._lock:
            data = self._load()
            existing = data["profiles"].get(name)
            existing = existing if isinstance(existing, dict) else {}
            if domains is None:
                doms = list(existing.get("domains") or [])
            else:
                doms = normalize_domains(domains)
            prof = {
                "cookies": {str(k): str(v) for k, v in (cookies or {}).items()},
                "headers": {str(k): str(v) for k, v in (headers or {}).items()},
                "domains": doms,
                "note": str(note or "")[:200],
                "updated_at": time.time(),
            }
            data["profiles"][name] = prof
            self._save(data)
        return {"name": name, "cookies": len(prof["cookies"]), "headers": len(prof["headers"]),
                "domains": doms, "updated_at": prof["updated_at"]}

    def delete(self, name):
        name = str(name or "").strip()
        with self._lock:
            data = self._load()
            existed = name in data.get("profiles", {})
            data.get("profiles", {}).pop(name, None)
            self._save(data)
        return existed


# ── 取数阶梯 ────────────────────────────────────────────────────────────────

def _resp_headers(resp):
    h = getattr(resp, "headers", None)
    out = {}
    if h is None:
        return out
    try:
        items = h.items()
    except Exception:  # noqa: BLE001 - 不同 HTTP 库 headers 行为差异
        return out
    for k, v in items:
        try:
            out[str(k).lower()] = str(v)
        except Exception:  # noqa: BLE001
            continue
    return out


def _fetch_curl_cffi(url, headers, cookies, timeout):
    from curl_cffi import requests as creq
    kw = {"timeout": timeout, "impersonate": "chrome", "allow_redirects": False}
    if headers:
        kw["headers"] = headers
    if cookies:
        kw["cookies"] = cookies
    r = creq.get(url, **kw)
    hdrs = _resp_headers(r)
    return int(r.status_code), r.text or "", str(r.url), hdrs.get("content-type", ""), hdrs


def _fetch_httpx(url, headers, cookies, timeout):
    import httpx
    with httpx.Client(follow_redirects=False, timeout=timeout,
                      headers=headers or None, cookies=cookies or None) as client:
        r = client.get(url)
    hdrs = _resp_headers(r)
    return int(r.status_code), r.text or "", str(r.url), hdrs.get("content-type", ""), hdrs


def _fetch_requests(url, headers, cookies, timeout):
    import requests
    r = requests.get(url, headers=headers or {}, cookies=cookies or None,
                     timeout=timeout, allow_redirects=False)
    r.encoding = r.apparent_encoding or r.encoding
    hdrs = _resp_headers(r)
    return int(r.status_code), r.text or "", str(r.url), hdrs.get("content-type", ""), hdrs


class PlaywrightSession:
    """可复用的浏览器会话：首次 fetch 时才启动浏览器，多页采集复用同一浏览器。"""

    def __init__(self):
        self._pw = None
        self._browser = None
        self._lock = threading.Lock()

    def _ensure(self):
        with self._lock:
            if self._browser is not None:
                return
            from playwright.sync_api import sync_playwright
            pw = sync_playwright().start()
            try:
                self._browser = pw.chromium.launch(headless=True)
            except Exception:
                pw.stop()
                raise
            self._pw = pw

    def fetch(self, url, headers, cookies, timeout, wait_ms, guard):
        self._ensure()
        guard(url)
        browser = self._browser
        ctx = browser.new_context(
            locale="zh-CN",
            user_agent=(headers or {}).get("User-Agent") or UA,
            extra_http_headers={
                k: v for k, v in (headers or {}).items()
                if str(k).lower() not in ("user-agent", "cookie")
            } or None,
        )
        blocked = {"reason": ""}

        def _route(route):
            req = route.request
            req_url = str(req.url or "")
            if req.resource_type in ("image", "media", "font"):
                return route.abort()
            if req_url.startswith(("http://", "https://")):
                try:
                    guard(req_url)
                except UrlBlockedError as exc:
                    blocked["reason"] = str(exc)
                    return route.abort()
                return route.continue_()
            if req_url.startswith("data:"):
                return route.continue_()
            blocked["reason"] = f"已阻止非 http(s) 子资源请求：{req_url[:80]}"
            return route.abort()

        try:
            ctx.route("**/*", _route)
            if cookies:
                ctx.add_cookies([{"name": str(k), "value": str(v), "url": url}
                                 for k, v in cookies.items()])
            page = ctx.new_page()
            try:
                resp = page.goto(
                    url, wait_until="domcontentloaded",
                    timeout=max(1000, int(float(timeout) * 1000)),
                )
            except Exception as e:  # noqa: BLE001 - 路由拦截会导致导航失败
                if blocked["reason"]:
                    raise UrlBlockedError(blocked["reason"]) from e
                raise
            if blocked["reason"]:
                raise UrlBlockedError(blocked["reason"])
            if resp is None:
                raise RuntimeError("页面未返回响应（可能被安全策略拦截）")
            try:
                page.wait_for_load_state("networkidle", timeout=min(4000, wait_ms + 1500))
            # silent-except: 有长连接/轮询时 networkidle 可能永不触发，继续固定等待即可
            except Exception:  # noqa: BLE001 - 有长连接时 networkidle 可能永不触发
                pass
            page.wait_for_timeout(wait_ms)
            html = page.content() or ""
            status = int(resp.status)
            final_url = page.url or url
            guard(final_url)
            return status, html, final_url, "text/html"
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001 - 关闭上下文失败不影响结果
                pass

    def close(self):
        with self._lock:
            browser, pw = self._browser, self._pw
            self._browser = None
            self._pw = None
        if browser is not None:
            try:
                browser.close()
            # silent-except: 关闭浏览器失败不影响退出
            except Exception:  # noqa: BLE001
                pass
        if pw is not None:
            try:
                pw.stop()
            # silent-except: 停止 playwright 失败不影响退出
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _fetch_playwright(url, headers, cookies, timeout, wait_ms=1800, session=None, guard=None):
    """可选 L3 浏览器渲染：curl/httpx 拿不到 SPA 正文时再启用。

    Playwright 为可选依赖；未安装时抛 RuntimeError，由上层记录并保留 HTTP 结果。
    """
    wait_ms = max(0, min(int(wait_ms or 1800), 15000))
    guard_fn = guard or (lambda u: _ensure_url_allowed(u))
    if session is not None:
        return session.fetch(url, headers, cookies, timeout, wait_ms, guard_fn)
    sess = PlaywrightSession()
    try:
        return sess.fetch(url, headers, cookies, timeout, wait_ms, guard_fn)
    finally:
        sess.close()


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


def _visible_text(html):
    raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", str(html or ""))
    return norm_text(re.sub(r"(?s)<[^>]+>", " ", raw))


def is_blocked(status, text):
    """返回 (是否疑似被风控/未登录, 原因)。"""
    try:
        st = int(status or 0)
    except (TypeError, ValueError):
        st = 0
    raw = str(text or "")
    if st == 401:
        return True, "HTTP 401（可能需要登录态）"
    if st in (403, 429, 503):
        return True, f"HTTP {st}"
    # 200 页面只检查可见正文/标题；正常长文（≥4000 可见字符）不因关键词误判
    visible = _visible_text(raw)
    if len(visible) >= 4000:
        return False, ""
    hay = (page_title(raw) + "\n" + visible[:6000]).lower()
    for h in BLOCK_HINTS:
        if h in hay:
            return True, f"页面含风控提示：{h}"
    return False, ""


def _fetch_result(name, status, text, final, ctype, url, t0, headers=None):
    blocked, reason = is_blocked(status, text)
    hdrs = headers if isinstance(headers, dict) else {}
    ok = 200 <= status < 400 and not blocked
    return {
        "ok": ok,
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
        "error": reason if blocked else ("" if ok else f"HTTP {status}"),
        "etag": str(hdrs.get("etag") or ""),
        "last_modified": str(hdrs.get("last-modified") or ""),
    }


def _fetch_error(url, error, t0):
    return {
        "ok": False, "status": 0, "url": url, "request_url": url, "engine": "",
        "elapsed_ms": int((time.time() - t0) * 1000), "bytes": 0, "content_type": "",
        "html": "", "blocked": False, "block_reason": "", "error": str(error or "取数失败"),
        "etag": "", "last_modified": "",
    }


def _retry_delay_s(attempt, headers, cap=30.0):
    """解析 Retry-After（秒），没有则指数退避式递增；上限 cap。"""
    ra = str((headers or {}).get("retry-after") or "").strip()
    if ra:
        try:
            return max(0.0, min(float(ra), cap))
        except ValueError:
            pass
    return min(1.5 * (int(attempt) + 1), cap)


def fetch(url, *, headers=None, cookies=None, timeout=20.0, engine="auto", retry=1,
          render_fallback=False, render_wait_ms=1800, allow_private=False,
          min_interval_ms=0, respect_robots=False, pw_session=None):
    """按阶梯取数：curl_cffi（TLS 指纹）→ httpx → requests；可选 Playwright 渲染。

    - engine="playwright"：直接走浏览器渲染（适合纯 JS/SPA）。
    - auto + render_fallback=True：HTTP 返回空壳/风控时自动尝试 Playwright，仍失败则保留原结果。
    - 默认只允许 http/https 且拦截回环/内网/链路本地/保留地址（含重定向与子资源）。
    - timeout 为整次 fetch 的总预算（含重定向/重试/渲染兜底）。
    """
    t0 = time.time()
    try:
        budget_s = max(0.5, float(timeout or 20.0))
    except (TypeError, ValueError):
        budget_s = 20.0
    deadline = t0 + budget_s
    hdrs = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if str(k or "").strip():
                hdrs[str(k)] = str(v)
    ck = cookies if isinstance(cookies, dict) and cookies else None

    def remaining():
        return deadline - time.time()

    def guard(u):
        _ensure_url_allowed(u, allow_private=allow_private)

    try:
        guard(url)
    except UrlBlockedError as e:
        return _fetch_error(url, str(e), t0)
    if respect_robots and not robots_allowed(url, ua=hdrs.get("User-Agent") or UA,
                                             timeout=min(3.0, max(0.5, remaining()))):
        return _fetch_error(url, "robots.txt 禁止抓取该 URL", t0)

    engine = str(engine or "").strip().lower()
    last_err = ""
    result = None
    blocked_result = None
    if engine == "playwright":
        try:
            guard(url)
            if remaining() <= 0.2:
                raise TimeoutError("请求超时")
            if min_interval_ms:
                _throttle_host(url, min_interval_ms)
            req_to = min(budget_s, max(0.5, remaining()))
            wait_eff = max(0, min(int(render_wait_ms or 1800),
                                  int(max(0.0, remaining() - 1.0) * 1000)))
            status, text, final, ctype = _fetch_playwright(
                url, hdrs, ck, req_to, wait_ms=wait_eff,
                session=pw_session, guard=guard)
            return _fetch_result("playwright", status, text, final, ctype, url, t0)
        except UrlBlockedError as e:
            return _fetch_error(url, str(e), t0)
        except Exception as e:  # noqa: BLE001 - Playwright 不可用/渲染失败时降级 HTTP
            last_err = f"playwright: {type(e).__name__}: {e}"
            engine = "auto"
    order = [engine] if engine and engine != "auto" else ["curl_cffi", "httpx", "requests"]
    timed_out = False
    for name in order:
        fn = _ENGINES.get(str(name or "").strip())
        if fn is None:
            last_err = f"未知引擎：{name}"
            continue
        for attempt in range(int(retry or 0) + 1):
            if remaining() <= 0.2:
                timed_out = True
                break
            cur = url
            cur_hdrs = dict(hdrs)
            cur_ck = dict(ck) if ck else None
            status = text = final = ctype = None
            resp_hdrs = {}
            try:
                hop = 0
                while True:
                    guard(cur)
                    if remaining() <= 0.2:
                        raise TimeoutError("请求超时")
                    if min_interval_ms:
                        _throttle_host(cur, min_interval_ms)
                    req_to = min(budget_s, max(0.2, remaining()))
                    status, text, final, ctype, resp_hdrs = fn(cur, cur_hdrs, cur_ck, req_to)
                    final = final or cur
                    loc = str((resp_hdrs or {}).get("location") or "")
                    if status in (301, 302, 303, 307, 308) and loc:
                        hop += 1
                        if hop > MAX_REDIRECTS:
                            raise RuntimeError("重定向次数过多")
                        nxt = urljoin(cur, loc)
                        guard(nxt)
                        if host_of(nxt) != host_of(url):
                            cur_ck = None
                            cur_hdrs = {k: v for k, v in cur_hdrs.items()
                                        if str(k).lower() not in ("cookie", "authorization")}
                        cur = nxt
                        continue
                    break
            except UrlBlockedError as e:
                return _fetch_error(url, str(e), t0)
            except Exception as e:  # noqa: BLE001 - 引擎失败换下一个
                last_err = f"{name}: {type(e).__name__}: {e}"
                if remaining() <= 0.2:
                    timed_out = True
                break
            blocked, _reason = is_blocked(status, text)
            if blocked:
                blocked_result = _fetch_result(name, status, text, final, ctype, url, t0,
                                               headers=resp_hdrs)
                if status in (429, 503) and attempt < int(retry or 0) and remaining() > 0.5:
                    delay = _retry_delay_s(attempt, resp_hdrs)
                    if delay > 0:
                        time.sleep(min(delay, max(0.0, remaining() - 0.2)))
                    continue
                break
            result = _fetch_result(name, status, text, final, ctype, url, t0, headers=resp_hdrs)
            break
        if result is not None or timed_out:
            break
    if result is None and blocked_result is not None:
        result = blocked_result
    if result is None:
        result = _fetch_error(url, last_err or ("请求超时" if timed_out else "取数失败"), t0)
    need_render = bool(render_fallback) and remaining() > 0.5 and (
        (result.get("ok") and not result.get("blocked") and looks_like_spa(result.get("html")))
        or (not result.get("ok") or result.get("blocked"))
    )
    if need_render:
        try:
            guard(url)
            if min_interval_ms:
                _throttle_host(url, min_interval_ms)
            req_to = min(budget_s, max(0.5, remaining()))
            wait_eff = max(0, min(int(render_wait_ms or 1800),
                                  int(max(0.0, remaining() - 1.0) * 1000)))
            status, text, final, ctype = _fetch_playwright(
                url, hdrs, ck, req_to, wait_ms=wait_eff,
                session=pw_session, guard=guard)
            rendered = _fetch_result("playwright", status, text, final, ctype, url, t0)
            rendered["rendered_from"] = result.get("engine") or ""
            if rendered.get("ok") and not rendered.get("blocked"):
                return rendered
        except UrlBlockedError as e:
            return _fetch_error(url, str(e), t0)
        except Exception as e:  # noqa: BLE001 - 可选依赖/渲染失败不影响 HTTP 结果
            result["render_error"] = f"{type(e).__name__}: {e}"
    return result


def make_soup(html):
    from bs4 import BeautifulSoup
    try:
        return BeautifulSoup(str(html or ""), "lxml")
    except Exception:  # noqa: BLE001 - lxml 缺失时退回内置解析器
        return BeautifulSoup(str(html or ""), "html.parser")


def extract_main_text(html):
    """提取正文：去脚本/导航/页脚/侧栏，优先 article/main 容器。"""
    soup = make_soup(html)
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "form",
                     "nav", "footer", "header", "aside"]):
        try:
            tag.decompose()
        except Exception:  # noqa: BLE001 - 单个节点销毁失败不阻断正文提取
            continue
    candidates = []
    try:
        nodes = soup.select("article, main, [role=main]")
    except Exception:  # noqa: BLE001 - 选择器异常时回退 body
        nodes = []
    for n in nodes:
        t = norm_text(n.get_text(" ", strip=True))
        if len(t) >= 100:
            candidates.append((len(t), t))
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    node = soup.body or soup
    return norm_text(node.get_text(" ", strip=True))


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


def _tokenize_attr(text):
    raw = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text or ""))
    raw = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", raw)
    return [t.lower() for t in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", raw) if t]


def _element_attr_blob(el):
    classes = el.get("class") or []
    if isinstance(classes, str):
        classes = [classes]
    parts = [str(c) for c in classes]
    for key in ("id", "name", "itemprop", "data-testid", "data-test", "aria-label"):
        v = el.get(key)
        if v:
            parts.append(str(v))
    return " ".join(parts)


def _eval_semantic(scope, cand):
    kws = [str(k).strip().lower() for k in (cand.get("keywords") or []) if str(k).strip()]
    if not kws:
        return ""
    attr = str(cand.get("attr") or "text")
    best = None
    for order, el in enumerate(scope.find_all(True)):
        blob_raw = _element_attr_blob(el)
        if not blob_raw:
            continue
        blob = blob_raw.lower()
        tokens = set(_tokenize_attr(blob_raw))
        score_kw = 0
        for k in kws:
            if k.isascii():
                if k in tokens:
                    score_kw = max(score_kw, 3)
                elif k in blob:
                    score_kw = max(score_kw, 1)
            elif k in blob:
                score_kw = max(score_kw, 2)
        if not score_kw:
            continue
        v = _node_value(el, attr)
        if not v:
            continue
        key = (score_kw, -len(v), -order)
        if best is None or key > best[0]:
            best = (key, v)
    return best[1] if best else ""


def _regex_search(pattern, text):
    """安全正则搜索：优先 regex 模块（带超时），否则校验嵌套量词后走 re。"""
    pat = str(pattern or "")
    s = str(text or "")
    if not pat:
        return None
    try:
        import regex as _regex
    except ImportError:
        _regex = None
    if _regex is not None:
        try:
            return _regex.search(pat, s, _regex.S | _regex.I, timeout=0.5)
        except TimeoutError:
            return None
        except _regex.error:
            return None
    if not _regex_safe(pat):
        return None
    try:
        return re.search(pat, s[:100000], re.S | re.I)
    except re.error:
        return None


def _regex_safe(pattern):
    """在无 regex 模块时拒绝嵌套量词（灾难性回溯风险）。"""
    if not isinstance(pattern, str) or not pattern or len(pattern) > 500:
        return False
    try:
        from re import _parser as sre_parse
    except ImportError:  # pragma: no cover - 旧 Python 兜底
        return not re.search(r"\)[+*?{]", pattern)
    try:
        parsed = sre_parse.parse(pattern)
    except Exception:  # noqa: BLE001 - 无法解析视为不安全
        return False

    def walk(node, in_repeat):
        for op, av in node:
            if op in (sre_parse.MAX_REPEAT, sre_parse.MIN_REPEAT):
                if in_repeat:
                    return False
                if not walk(av[2], True):
                    return False
            elif op == sre_parse.SUBPATTERN:
                if not walk(av[3], in_repeat):
                    return False
            elif op == sre_parse.BRANCH:
                for b in av[1]:
                    if not walk(b, in_repeat):
                        return False
            elif op in (sre_parse.ASSERT, sre_parse.ASSERT_NOT):
                if not walk(av[1], in_repeat):
                    return False
        return True

    try:
        return bool(walk(parsed, False))
    except Exception:  # noqa: BLE001 - 解析树异常按不安全处理
        return False


def _eval_regex(scope, cand):
    pat = str(cand.get("pattern") or "")
    if not pat:
        return ""
    text = norm_text(scope.get_text(" ", strip=True)) if hasattr(scope, "get_text") else str(scope)
    m = _regex_search(pat, text[:100000])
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
        m = _regex_search(pat, v[:10000])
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
        idx = 1
        for i, c in enumerate(sibs):
            if c is cur:
                idx = i + 1
                break
        parts.append(f"{cur.name}:nth-of-type({idx})")
        cur = parent
    return " > ".join(reversed(parts))


def _css_ident(token):
    s = str(token or "")
    if not s:
        return ""
    if re.match(r"^[A-Za-z_][A-Za-z0-9_-]*$", s):
        return s
    out = []
    for i, ch in enumerate(s):
        if re.match(r"[A-Za-z0-9_-]", ch) and not (i == 0 and ch.isdigit()):
            out.append(ch)
        else:
            out.append("\\" + ch)
    return "".join(out)


def _looks_generated_class(cls):
    s = str(cls or "").strip()
    if not s:
        return True
    if len(s) > 40:
        return True
    if re.search(r"\d{4,}", s):
        return True
    if re.match(r"^(css|sc|jsx|emotion|styled)-", s, re.I):
        return True
    if re.match(r"^[a-z0-9]{12,}$", s):
        return True
    return False


def _selector_matches(soup, sel, blocks):
    try:
        got = soup.select(sel)
    except Exception:  # noqa: BLE001 - 非法选择器
        return False
    return len(got) == len(blocks) and all(a is b for a, b in zip(got, blocks))


def auto_selector(soup, parent, tag, blocks):
    """把启发式发现的列表转成可复用 css 选择器（优先 id/class，最后退回 nth 路径）。"""
    cands = []
    pid = str(parent.get("id") or "").strip()
    if pid and not _looks_generated_class(pid):
        cands.append(f"#{_css_ident(pid)} > {tag}")
    classes = parent.get("class") or []
    if isinstance(classes, str):
        classes = [classes]
    for cls in classes:
        cls = str(cls).strip()
        if cls and not _looks_generated_class(cls):
            cands.append(f".{_css_ident(cls)} > {tag}")
    for attr in ("data-testid", "data-test"):
        val = str(parent.get(attr) or "").strip()
        if val and not re.search(r'["\\\\]', val):
            cands.append(f'{parent.name}[{attr}="{val}"] > {tag}')
    try:
        p = _css_path(parent)
    except Exception:  # noqa: BLE001 - 路径构造失败则只试语义选择器
        p = ""
    if p:
        cands.append(f"{p} > {tag}")
    seen = set()
    for sel in cands:
        if sel in seen:
            continue
        seen.add(sel)
        if _selector_matches(soup, sel, blocks):
            return sel
    return ""


def _is_boilerplate_parent(el, soup):
    names = ("nav", "header", "footer", "aside")
    bad_hint = ("nav", "navbar", "menu", "footer", "header", "sidebar", "breadcrumb", "toolbar", "login")
    cur = el
    depth = 0
    while cur is not None and getattr(cur, "name", None) and cur.name != "[document]" and depth < 6:
        if cur.name in names:
            return True
        classes = cur.get("class") or []
        if isinstance(classes, str):
            classes = [classes]
        attrs = " ".join([str(cur.get("id") or "")] + [str(c) for c in classes])
        tokens = _tokenize_attr(attrs)
        for tok in tokens:
            if any(tok == h or tok.startswith(h) or tok.endswith(h) for h in bad_hint):
                return True
        cur = cur.parent
        depth += 1
    return False


def auto_discover(soup):
    """找页面里重复的兄弟块（列表）。返回 (blocks, 描述, info)。"""
    best = None
    for parent in soup.find_all(True):
        if parent.name in ("html", "head", "body"):
            continue
        if _is_boilerplate_parent(parent, soup):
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


# ── JSON-LD 结构化数据兜底 ─────────────────────────────────────────────────

_JSONLD_SYNONYMS = {
    "title": ("title", "name", "headline"),
    "link": ("link", "url", "href"),
    "text": ("text", "description", "summary"),
    "price": ("price", "lowprice"),
    "author": ("author",),
    "date": ("date", "datepublished"),
    "image": ("image", "imageurl"),
}


def _jsonld_row(item):
    def _s(v):
        if isinstance(v, dict):
            return norm_text(v.get("name") or v.get("@id") or v.get("url") or "")
        if isinstance(v, list):
            return _s(v[0]) if v else ""
        return norm_text(v)

    title = _s(item.get("name") or item.get("headline") or item.get("title"))
    link = _s(item.get("url") or item.get("sameAs"))
    desc = _s(item.get("description") or item.get("summary"))
    price = ""
    offers = item.get("offers")
    if isinstance(offers, dict):
        price = _s(offers.get("price") or offers.get("lowPrice"))
    elif isinstance(offers, list) and offers:
        price = _s(offers[0].get("price") if isinstance(offers[0], dict) else offers[0])
    row = {"title": title, "link": link, "text": desc or title}
    if price:
        row["price"] = price
    for key, src in (("author", "author"), ("date", "datePublished"), ("image", "image")):
        val = _s(item.get(src))
        if val:
            row[key] = val
    for k, v in item.items():
        if not str(k).startswith("@") and isinstance(v, (str, int, float)):
            lk = str(k).lower()
            if lk not in row:
                row[lk] = norm_text(v)
    return row


def _walk_jsonld(obj, out):
    if isinstance(obj, list):
        for x in obj:
            _walk_jsonld(x, out)
        return
    if not isinstance(obj, dict):
        return
    typ = obj.get("@type")
    types = typ if isinstance(typ, list) else [typ]
    if any(str(t or "").lower() == "itemlist" for t in types):
        for el in obj.get("itemListElement") or []:
            item = el.get("item") if isinstance(el, dict) and isinstance(el.get("item"), dict) else el
            if isinstance(item, dict):
                row = _jsonld_row(item)
                if any(row.values()):
                    out.append(row)
        return
    if "@graph" in obj:
        _walk_jsonld(obj["@graph"], out)
    if "mainEntity" in obj:
        _walk_jsonld(obj["mainEntity"], out)


def extract_jsonld(soup):
    rows = []
    try:
        scripts = soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)})
    except Exception:  # noqa: BLE001
        scripts = []
    for tag in scripts:
        raw = tag.string or tag.get_text() or ""
        raw = str(raw).strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        _walk_jsonld(data, rows)
    return rows


def _extract_balanced_json(text, start):
    """从 text[start] 的 { 或 [ 起截取配对 JSON 并解析；失败返回 None。"""
    if start < 0 or start >= len(text) or text[start] not in "[{":
        return None
    open_ch = text[start]
    close_ch = "}" if open_ch == "{" else "]"
    depth = 0
    in_str = False
    esc = False
    limit = min(len(text), start + 2_000_000)
    for i in range(start, limit):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except ValueError:
                    return None
    return None


def _parse_script_json(raw, typ="", sid=""):
    t = str(typ or "").lower()
    if not t or "json" in t:
        try:
            return json.loads(raw)
        except ValueError:
            pass
    # JS 赋值形式：window.__INITIAL_STATE__ = {...};
    m = re.search(r"__[A-Za-z0-9_]+__\s*=\s*([\[{])", raw)
    if not m:
        return None
    return _extract_balanced_json(raw, m.start(1))


def _embedded_list_rows(obj, depth=0, budget=None):
    """在嵌入 JSON 中寻找最像列表的数组（≥3 条对象且含常见条目字段）。"""
    best = []
    if budget is None:
        budget = [4000]
    if depth > 8 or budget[0] <= 0:
        return best
    budget[0] -= 1
    if isinstance(obj, list):
        dicts = [x for x in obj if isinstance(x, dict)]
        if len(dicts) >= 3 and len(dicts) >= int(len(obj) * 0.6):
            rows = [_jsonld_row(x) for x in dicts[:500]]
            good = sum(1 for r in rows if r.get("title") or r.get("link") or r.get("text"))
            if good >= 3:
                return rows
        for x in obj[:200]:
            if isinstance(x, (dict, list)):
                cand = _embedded_list_rows(x, depth + 1, budget)
                if len(cand) > len(best):
                    best = cand
    elif isinstance(obj, dict):
        for v in list(obj.values())[:300]:
            if isinstance(v, (dict, list)):
                cand = _embedded_list_rows(v, depth + 1, budget)
                if len(cand) > len(best):
                    best = cand
    return best


def extract_embedded_json(soup):
    """兜底读取页面脚本里的嵌入 JSON（__NEXT_DATA__ / window.__INITIAL_STATE__ 等）。"""
    best = []
    try:
        scripts = soup.find_all("script")
    except Exception:  # noqa: BLE001
        scripts = []
    for tag in scripts[:200]:
        typ = str(tag.get("type") or "").lower()
        if "ld+json" in typ:
            continue
        sid = str(tag.get("id") or "")
        raw = tag.string or tag.get_text() or ""
        raw = str(raw).strip()
        if not raw or len(raw) > 2_000_000:
            continue
        data = _parse_script_json(raw, typ, sid)
        if data is None:
            continue
        rows = _embedded_list_rows(data)
        if len(rows) > len(best):
            best = rows
        if len(best) >= 100:
            break
    return best


def _map_structured_rows(rows, fields, base_url):
    items = []
    for r in rows:
        row = {}
        for fname in fields:
            val = _jsonld_field(r, fname)
            if val and str((fields[fname] or {}).get("type") or "").lower() == "url" and base_url:
                val = urljoin(base_url, val)
            row[fname] = val
        items.append(row)
    return items


def _jsonld_field(row, fname):
    name = str(fname or "").strip().lower()
    for cand in _JSONLD_SYNONYMS.get(name, (name,)):
        v = row.get(cand)
        if v not in (None, ""):
            return norm_text(v)
    for k, v in row.items():
        if str(k).lower() == name and v not in (None, ""):
            return norm_text(v)
    return ""


# ── 抗改版抽取 ──────────────────────────────────────────────────────────────

def extract_blocks(soup, recipe, base_url="", max_blocks=None):
    """按配方抽取列表。多候选回退 + 自愈事件上报。

    返回：
      {ok, count, items, used_list, used_fields, missing, events, row_count, field_counts}
      used_fields: {字段: 本轮多数行命中的候选序号}；-1 表示全空
      field_counts: {字段: {候选序号: 命中行数}}（供自愈护栏合并统计）
    max_blocks: 单页最多处理的条目块数（防超大页面拖垮抽取）；None=不限制
    """
    recipe = recipe if isinstance(recipe, dict) else {}
    events = []
    list_spec = recipe.get("list")
    if isinstance(list_spec, str):
        list_spec = {"selector": list_spec}
    elif not isinstance(list_spec, dict):
        list_spec = {}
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

    raw_fields = recipe.get("fields") if isinstance(recipe.get("fields"), dict) else {}
    fields = {}
    for fname, fspec in raw_fields.items():
        if isinstance(fspec, str):
            fields[fname] = {"type": "text", "candidates": [
                {"kind": "css", "selector": fspec, "attr": "text"}]}
        elif isinstance(fspec, dict):
            fields[fname] = fspec
        else:
            fields[fname] = {}
    if not fields:
        fields = default_fields()

    if not blocks:
        for source, extractor in (("jsonld", extract_jsonld),
                                  ("embedded_json", extract_embedded_json)):
            rows = extractor(soup)
            if not rows:
                continue
            items = _map_structured_rows(rows, fields, base_url)
            if any(any(v for v in it.values()) for it in items):
                return {
                    "ok": True, "count": len(items), "items": items,
                    "used_list": source, "used_fields": {f: -1 for f in fields},
                    "missing": {f: sum(1 for it in items if not it.get(f)) for f in fields},
                    "events": events + [{"type": source, "count": len(items)}],
                    "row_count": len(items), "field_counts": {},
                }
        return {
            "ok": True, "count": 0, "items": [], "used_list": used_list,
            "used_fields": {f: -1 for f in fields},
            "missing": {f: 0 for f in fields}, "events": events,
            "row_count": 0, "field_counts": {f: {} for f in fields},
        }

    total_blocks = len(blocks)
    if max_blocks is not None:
        try:
            cap = max(1, int(max_blocks))
        except (TypeError, ValueError):
            cap = None
        if cap is not None and total_blocks > cap:
            blocks = blocks[:cap]
            events.append({"type": "blocks_truncated", "total": total_blocks, "kept": cap})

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
        "row_count": len(items), "field_counts": counts,
    }


def merge_extract_results(results):
    """合并多页抽取统计，供跨页统一决策自愈（避免逐页摇摆）。"""
    res = [r for r in (results or []) if isinstance(r, dict)]
    if not res:
        return {"items": [], "count": 0, "row_count": 0, "used_list": "",
                "used_fields": {}, "missing": {}, "events": [], "field_counts": {}}
    row_count = 0
    field_counts = {}
    events = []
    all_miss_list = True
    list_heal = None
    for r in res:
        rows = int(r.get("row_count") or r.get("count") or 0)
        row_count += rows
        if r.get("used_list") == "selector":
            all_miss_list = False
        for fname, cnt in (r.get("field_counts") or {}).items():
            bucket = field_counts.setdefault(fname, {})
            for k, v in (cnt or {}).items():
                try:
                    ik = int(k)
                except (TypeError, ValueError):
                    ik = -1
                bucket[ik] = bucket.get(ik, 0) + int(v or 0)
        for ev in r.get("events") or []:
            if ev.get("type") == "list_heal" and ev.get("new") and list_heal is None:
                list_heal = ev
    if all_miss_list and list_heal is not None:
        events.append(list_heal)
    elif any(r.get("used_list") == "selector" and any(e.get("type") == "list_miss" for e in (r.get("events") or [])) for r in res):
        # 部分页命中、部分页 miss：保留 miss 记录但不自动改列表选择器
        for r in res:
            events.extend(e for e in (r.get("events") or []) if e.get("type") == "list_miss")
    return {
        "items": [], "count": row_count, "row_count": row_count,
        "used_list": "", "used_fields": {}, "missing": {},
        "events": events, "field_counts": field_counts,
    }


def learn_from_result(recipe, result):
    """把本轮成功命中的候选前移（配方自愈），带命中率护栏，返回变化说明列表。"""
    changes = []
    if not isinstance(recipe, dict) or not isinstance(result, dict):
        return changes
    for ev in result.get("events") or []:
        if ev.get("type") == "list_heal" and ev.get("new"):
            lst = recipe.get("list")
            if isinstance(lst, str):
                lst = {"selector": lst}
                recipe["list"] = lst
            elif not isinstance(lst, dict):
                lst = {}
                recipe["list"] = lst
            old = str(lst.get("selector") or "")
            if old != ev["new"]:
                lst["selector"] = ev["new"]
                changes.append(f"列表选择器改为 {ev['new']}（旧：{old or '空'}）")
    rows = int(result.get("row_count") or result.get("count") or 0)
    if rows < MIN_HEAL_ROWS:
        return changes
    fields = recipe.get("fields") if isinstance(recipe.get("fields"), dict) else {}
    counts_all = result.get("field_counts") if isinstance(result.get("field_counts"), dict) else None
    if counts_all is None:
        # 兼容仅提供 used_fields 的旧结构
        counts_all = {}
        for fname, idx in (result.get("used_fields") or {}).items():
            try:
                counts_all[fname] = {int(idx): rows}
            except (TypeError, ValueError):
                continue
    for fname, spec in fields.items():
        if not isinstance(spec, dict):
            continue
        cnt_raw = counts_all.get(fname)
        if not isinstance(cnt_raw, dict):
            continue
        cnt = {}
        for k, v in cnt_raw.items():
            try:
                cnt[int(k)] = int(v or 0)
            except (TypeError, ValueError):
                continue
        if not cnt:
            continue
        total = sum(v for k, v in cnt.items() if k >= 0)
        if total <= 0:
            continue
        hits0 = cnt.get(0, 0)
        promote_idx = None
        for idx in sorted(k for k in cnt if k > 0):
            hits = cnt[idx]
            if hits >= max(MIN_HEAL_ROWS, int(MIN_HEAL_RATE * total + 0.999)) and hits0 == 0:
                promote_idx = idx
                break
        if promote_idx is None:
            continue
        cands = spec.get("candidates") or []
        if promote_idx < len(cands):
            cands.insert(0, cands.pop(promote_idx))
            spec["candidates"] = cands
            changes.append(f"字段 {fname} 首选候选改为原第 {promote_idx} 个（原首选已失效）")
    return changes


_CANDIDATE_KINDS = ("css", "anchor", "semantic", "regex")


def validate_recipe(recipe):
    """校验并规范化配方。返回 (normalized_recipe, errors)。"""
    errors = []
    if not isinstance(recipe, dict):
        return {}, ["recipe 必须是对象"]
    r = dict(recipe)
    url = str(r.get("url") or "").strip()
    if not url:
        errors.append("缺少 url")
    else:
        try:
            u = urlparse(url.replace("{page}", "1"))
        except ValueError:
            u = None
        if not u or str(u.scheme or "").lower() not in _SAFE_SCHEMES or not u.hostname:
            errors.append("url 必须是 http/https 地址（可用 {page} 占位）")
        elif len(url) > 2000:
            errors.append("url 过长（≤2000）")
    r["url"] = url[:2000]
    name = str(r.get("name") or "").strip()
    r["name"] = (name or url)[:120]
    r["auth"] = str(r.get("auth") or "").strip()[:64]
    if r.get("pages") is not None:
        r["pages"] = str(r.get("pages"))[:200]
    lst = r.get("list")
    if isinstance(lst, str):
        lst = {"selector": lst}
    elif lst is None:
        lst = {"selector": ""}
    elif not isinstance(lst, dict):
        errors.append("list 必须是对象或字符串")
        lst = {"selector": ""}
    sel = str(lst.get("selector") or "").strip()
    if len(sel) > 1000:
        errors.append("list.selector 过长（≤1000）")
    r["list"] = {"selector": sel[:1000]}
    fields = r.get("fields")
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except ValueError:
            errors.append("fields 不是合法 JSON")
            fields = None
    if fields is None or fields == {}:
        fields = default_fields()
    if not isinstance(fields, dict):
        errors.append("fields 必须是对象")
        fields = default_fields()
    if len(fields) > 50:
        errors.append("fields 字段过多（≤50）")
        fields = dict(list(fields.items())[:50])
    norm_fields = {}
    for fname, fspec in fields.items():
        fname = str(fname or "").strip()
        if not fname:
            errors.append("存在空字段名")
            continue
        if isinstance(fspec, str):
            fspec = {"type": "text", "candidates": [
                {"kind": "css", "selector": fspec, "attr": "text"}]}
        if not isinstance(fspec, dict):
            errors.append(f"字段 {fname} 定义必须是对象")
            continue
        spec = dict(fspec)
        if "type" in spec and str(spec.get("type") or "").lower() not in ("text", "url"):
            errors.append(f"字段 {fname} 的 type 只支持 text/url")
        spec["type"] = str(spec.get("type") or "text").lower()
        cands = spec.get("candidates")
        if cands is None:
            spec["candidates"] = []
        elif not isinstance(cands, list):
            errors.append(f"字段 {fname} 的 candidates 必须是数组")
            spec["candidates"] = []
        else:
            if len(cands) > 20:
                errors.append(f"字段 {fname} 候选过多（≤20）")
            clean = []
            for ci, cand in enumerate(cands[:20]):
                if not isinstance(cand, dict):
                    errors.append(f"字段 {fname} 第 {ci + 1} 个候选必须是对象")
                    continue
                kind = str(cand.get("kind") or "css").lower()
                if kind not in _CANDIDATE_KINDS:
                    errors.append(f"字段 {fname} 第 {ci + 1} 个候选 kind 非法：{kind}")
                    continue
                c = dict(cand)
                c["kind"] = kind
                if kind == "regex":
                    pat = str(c.get("pattern") or "")
                    if not pat:
                        errors.append(f"字段 {fname} 的 regex 候选缺少 pattern")
                        continue
                    if len(pat) > 500:
                        errors.append(f"字段 {fname} 的 regex pattern 过长（≤500）")
                        continue
                if kind == "css":
                    sel_c = str(c.get("selector") or "").strip()
                    if not sel_c and not c.get("self"):
                        errors.append(f"字段 {fname} 的 css 候选缺少 selector 或 self=true")
                        continue
                    if len(sel_c) > 1000:
                        errors.append(f"字段 {fname} 的 css selector 过长（≤1000）")
                        continue
                if kind == "anchor" and not str(c.get("text") or "").strip():
                    errors.append(f"字段 {fname} 的 anchor 候选缺少 text")
                    continue
                if kind == "semantic":
                    kws = c.get("keywords")
                    if not isinstance(kws, list) or not [k for k in kws if str(k).strip()]:
                        errors.append(f"字段 {fname} 的 semantic 候选缺少 keywords")
                        continue
                clean.append(c)
            spec["candidates"] = clean
        norm_fields[fname[:64]] = spec
    r["fields"] = norm_fields
    return r, errors


def parse_pages(spec, default=(1,)):
    """'1-3,7' → [1,2,3,7]；过滤非法/非正页码并去重；空/非法 → default。"""
    s = str(spec or "").strip()
    if not s:
        return list(default)
    out = []
    seen = set()

    def add(p):
        if p >= 1 and p not in seen:
            seen.add(p)
            out.append(p)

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
            for p in range(a, min(b, a + 100) + 1):
                add(p)
        else:
            try:
                add(int(part))
            except ValueError:
                continue
    return out or list(default)


def dedup_key(row):
    if not isinstance(row, dict):
        return ""
    link = str(row.get("link") or row.get("url") or "").strip()
    if link:
        return "u:" + link
    title = str(row.get("title") or "").strip()
    if title:
        return "t:" + title
    txt = str(row.get("text") or "").strip()
    if txt:
        return "x:" + txt[:160]
    try:
        payload = json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)
    except Exception:  # noqa: BLE001
        payload = str(row)
    return "r:" + hashlib.sha1(payload.encode("utf-8", "replace")).hexdigest()[:20]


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
                "CREATE TABLE IF NOT EXISTS recipe_revisions ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id TEXT, data TEXT, "
                "reason TEXT, created_at REAL)")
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
                "recipe_id TEXT PRIMARY KEY, data TEXT, updated_at REAL, etag TEXT, last_modified TEXT)")
            cols = {str(r[1]) for r in self._conn.execute("PRAGMA table_info(snapshots)").fetchall()}
            if "etag" not in cols:
                self._conn.execute("ALTER TABLE snapshots ADD COLUMN etag TEXT")
            if "last_modified" not in cols:
                self._conn.execute("ALTER TABLE snapshots ADD COLUMN last_modified TEXT")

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
            rid = "r_" + time.strftime("%Y%m%d_%H%M%S", time.localtime()) + "_" + uuid.uuid4().hex[:8]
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
            self._conn.execute("DELETE FROM recipe_revisions WHERE recipe_id=?", (rid,))
            self._conn.execute("DELETE FROM snapshots WHERE recipe_id=?", (rid,))
        return cur.rowcount > 0

    def count_recipes(self):
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM recipes").fetchone()
        return int(row["n"] if row else 0)

    def push_revision(self, rid, recipe, reason=""):
        rid = str(rid or "").strip()
        if not rid or not isinstance(recipe, dict):
            return False
        data = json.dumps(recipe, ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO recipe_revisions (recipe_id, data, reason, created_at) VALUES (?,?,?,?)",
                (rid, data, str(reason or "")[:300], time.time()))
            self._conn.execute(
                "DELETE FROM recipe_revisions WHERE recipe_id=? AND id NOT IN ("
                "SELECT id FROM recipe_revisions WHERE recipe_id=? ORDER BY id DESC LIMIT ?)",
                (rid, rid, _REVISION_KEEP))
        return True

    def list_revisions(self, rid, limit=10):
        rid = str(rid or "").strip()
        try:
            limit = max(1, min(int(limit or 10), 50))
        except (TypeError, ValueError):
            limit = 10
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, recipe_id, reason, created_at FROM recipe_revisions "
                "WHERE recipe_id=? ORDER BY id DESC LIMIT ?", (rid, limit)).fetchall()
        return [dict(r) for r in rows]

    def get_revision(self, rev_id):
        try:
            rid = int(rev_id)
        except (TypeError, ValueError):
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT id, recipe_id, data, reason, created_at FROM recipe_revisions WHERE id=?",
                (rid,)).fetchone()
        if row is None:
            return None
        try:
            recipe = json.loads(row["data"])
        except (TypeError, ValueError):
            recipe = None
        return {"id": row["id"], "recipe_id": row["recipe_id"], "recipe": recipe,
                "reason": row["reason"], "created_at": row["created_at"]}

    def rollback_recipe(self, rid, rev_id=None):
        rid = str(rid or "").strip()
        if not rid:
            return None
        with self._lock:
            if rev_id is not None:
                try:
                    rid_int = int(rev_id)
                except (TypeError, ValueError):
                    return None
                row = self._conn.execute(
                    "SELECT data FROM recipe_revisions WHERE recipe_id=? AND id=?",
                    (rid, rid_int)).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT data FROM recipe_revisions WHERE recipe_id=? ORDER BY id DESC LIMIT 1",
                    (rid,)).fetchone()
        if row is None:
            return None
        try:
            recipe = json.loads(row["data"])
        except (TypeError, ValueError):
            return None
        if not isinstance(recipe, dict):
            return None
        recipe["id"] = rid
        return self.save_recipe(recipe)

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
                "SELECT data, updated_at, etag, last_modified FROM snapshots WHERE recipe_id=?",
                (rid,)).fetchone()
        if row is None:
            return None
        try:
            items = json.loads(row["data"])
        except (TypeError, ValueError):
            items = []
        return {
            "items": items if isinstance(items, list) else [],
            "updated_at": row["updated_at"],
            "etag": str(row["etag"] or ""),
            "last_modified": str(row["last_modified"] or ""),
        }

    def save_snapshot(self, recipe_id, items, etag="", last_modified=""):
        rid = str(recipe_id or "").strip()
        if not rid:
            return False
        data = json.dumps(items if isinstance(items, list) else [], ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO snapshots (recipe_id, data, updated_at, etag, last_modified) "
                "VALUES (?,?,?,?,?) "
                "ON CONFLICT(recipe_id) DO UPDATE SET data=excluded.data, "
                "updated_at=excluded.updated_at, etag=excluded.etag, "
                "last_modified=excluded.last_modified",
                (rid, data, time.time(), str(etag or ""), str(last_modified or "")))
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
