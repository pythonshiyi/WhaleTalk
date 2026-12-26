# -*- coding: utf-8 -*-
"""织网者取数层：URL 安全校验、robots/限速、引擎阶梯、Playwright 会话、fetch 与接口捕获。"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import threading
import time
from urllib.parse import unquote, urljoin, urlparse

from weaver_util import (
    _SAFE_SCHEMES, BLOCK_HINTS, UA, host_of, norm_text, normalize_proxy_url, page_title,
)
from weaver_extract import _find_json_candidates, infer_json_fields


MAX_REDIRECTS = 5


DEFAULT_MAX_RESPONSE_BYTES = 5_000_000


_TEXTUAL_CONTENT_TYPES = (
    "application/json", "application/xml", "application/xhtml+xml",
    "application/javascript", "application/x-javascript", "application/ld+json",
    "application/rss+xml", "application/atom+xml", "application/x-ndjson",
)


class UrlBlockedError(RuntimeError):
    """URL 被安全策略（SSRF / 协议 / robots）拦截。"""


_NUMERIC_LABEL_RE = re.compile(r"0x[0-9a-f]+|\d+", re.IGNORECASE)


_STRICT_LABEL_RE = re.compile(r"0|[1-9]\d{0,2}")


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


def is_textual_content_type(ctype):
    """只接受文本/HTML/JSON/XML 类响应；空 Content-Type 按文本处理。"""
    ct = str(ctype or "").lower().split(";")[0].strip()
    if not ct:
        return True
    if ct.startswith("text/"):
        return True
    if ct in _TEXTUAL_CONTENT_TYPES:
        return True
    return ct.endswith("+json") or ct.endswith("+xml")


def _charset_from_ctype(ctype):
    m = re.search(r"charset\s*=\s*['\"]?([\w.-]+)", str(ctype or ""), re.I)
    return m.group(1) if m else ""


def _decode_bytes(raw, ctype=""):
    if not raw:
        return ""
    encodings = []
    cs = _charset_from_ctype(ctype)
    if cs:
        encodings.append(cs)
    encodings.extend(["utf-8", "gb18030"])
    seen = set()
    for enc in encodings:
        e = str(enc or "").strip().lower()
        if not e or e in seen:
            continue
        seen.add(e)
        try:
            return raw.decode(e, errors="strict")
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _read_limited_bytes(iterable, max_bytes):
    """读取流式响应直到 max_bytes；返回 (bytes, truncated)。"""
    try:
        cap = max(1024, int(max_bytes or DEFAULT_MAX_RESPONSE_BYTES))
    except (TypeError, ValueError):
        cap = DEFAULT_MAX_RESPONSE_BYTES
    chunks = []
    total = 0
    truncated = False
    for chunk in iterable:
        if not chunk:
            continue
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8", errors="replace")
        total += len(chunk)
        if total > cap:
            keep = max(0, cap - (total - len(chunk)))
            if keep:
                chunks.append(chunk[:keep])
            truncated = True
            break
        chunks.append(chunk)
    return b"".join(chunks), truncated


def _finish_engine_response(resp, max_bytes):
    """把 HTTP 响应读成受限文本，返回 (text, hdrs, ctype, status, url)。"""
    hdrs = _resp_headers(resp)
    ctype = hdrs.get("content-type", "")
    status = int(getattr(resp, "status_code", 0) or 0)
    final = str(getattr(resp, "url", "") or "")
    if not is_textual_content_type(ctype):
        return "", hdrs, ctype, status, final
    truncated = False
    data = b""
    try:
        it = resp.iter_content(chunk_size=65536)
        data, truncated = _read_limited_bytes(it, max_bytes)
    except Exception:  # noqa: BLE001 - 流式读取失败时退回已加载内容
        try:
            raw = getattr(resp, "content", b"") or b""
        except Exception:  # noqa: BLE001
            raw = b""
        if isinstance(raw, str):
            raw = raw.encode("utf-8", errors="replace")
        truncated = len(raw) > int(max_bytes or DEFAULT_MAX_RESPONSE_BYTES)
        data = raw[: int(max_bytes or DEFAULT_MAX_RESPONSE_BYTES)]
    if truncated:
        hdrs["x-weaver-truncated"] = "1"
    return _decode_bytes(data, ctype), hdrs, ctype, status, final


def _norm_method(method):
    m = str(method or "GET").strip().upper()
    return m if m in ("GET", "POST") else "GET"


def _body_kwargs(method, body, content_type="json"):
    if _norm_method(method) == "GET" or body is None:
        return {}
    if str(content_type or "json").strip().lower() == "form":
        if isinstance(body, dict):
            return {"data": {
                str(k): (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v))
                for k, v in body.items()
            }}
        return {"data": body}
    return {"json": body}


def _fetch_curl_cffi(url, headers, cookies, timeout, max_bytes=DEFAULT_MAX_RESPONSE_BYTES,
                     method="GET", body=None, content_type="json", proxy=""):
    from curl_cffi import requests as creq
    m = _norm_method(method)
    kw = {"timeout": timeout, "impersonate": "chrome", "allow_redirects": False, "stream": True}
    if headers:
        kw["headers"] = headers
    if cookies:
        kw["cookies"] = cookies
    if proxy:
        kw["proxies"] = {"http": proxy, "https": proxy}
    kw.update(_body_kwargs(m, body, content_type))
    if m == "POST":
        r = creq.post(url, **kw)
    else:
        r = creq.get(url, **kw)
    try:
        text, hdrs, ctype, status, final = _finish_engine_response(r, max_bytes)
    finally:
        try:
            if hasattr(r, "close"):
                r.close()
        # silent-except: 关闭流式连接失败不影响结果
        except Exception:  # noqa: BLE001
            pass
    return status, text, final, ctype, hdrs


def _fetch_httpx(url, headers, cookies, timeout, max_bytes=DEFAULT_MAX_RESPONSE_BYTES,
                 method="GET", body=None, content_type="json", proxy=""):
    import httpx
    m = _norm_method(method)
    req_kw = _body_kwargs(m, body, content_type)
    with httpx.Client(follow_redirects=False, timeout=timeout,
                      headers=headers or None, cookies=cookies or None,
                      proxy=proxy or None) as client:
        with client.stream(m, url, **req_kw) as r:
            hdrs = _resp_headers(r)
            ctype = hdrs.get("content-type", "")
            status = int(r.status_code)
            final = str(r.url)
            if not is_textual_content_type(ctype):
                return status, "", final, ctype, hdrs
            data, truncated = _read_limited_bytes(r.iter_bytes(), max_bytes)
            if truncated:
                hdrs["x-weaver-truncated"] = "1"
            return status, _decode_bytes(data, ctype), final, ctype, hdrs


def _fetch_requests(url, headers, cookies, timeout, max_bytes=DEFAULT_MAX_RESPONSE_BYTES,
                    method="GET", body=None, content_type="json", proxy=""):
    import requests
    m = _norm_method(method)
    req_kw = _body_kwargs(m, body, content_type)
    if proxy:
        req_kw["proxies"] = {"http": proxy, "https": proxy}
    r = requests.request(m, url, headers=headers or {}, cookies=cookies or None,
                         timeout=timeout, allow_redirects=False, stream=True, **req_kw)
    try:
        text, hdrs, ctype, status, final = _finish_engine_response(r, max_bytes)
    finally:
        try:
            r.close()
        # silent-except: 关闭流式连接失败不影响结果
        except Exception:  # noqa: BLE001
            pass
    return status, text, final, ctype, hdrs


def _playwright_proxy(proxy):
    """把 http(s)://user:pass@host:port 转成 Playwright launch(proxy=...) 配置。"""
    p, err = normalize_proxy_url(proxy)
    if err or not p:
        return None
    u = urlparse(p)
    server = f"{u.scheme}://{u.hostname}" + (f":{u.port}" if u.port else "")
    cfg = {"server": server}
    if u.username:
        cfg["username"] = unquote(u.username)
    if u.password:
        cfg["password"] = unquote(u.password)
    return cfg


class PlaywrightSession:
    """可复用的浏览器会话：首次 fetch 时才启动浏览器，多页采集复用同一浏览器。"""

    def __init__(self, proxy=""):
        self._pw = None
        self._browser = None
        self._proxy = str(proxy or "").strip()
        self._lock = threading.Lock()

    def _ensure(self):
        with self._lock:
            if self._browser is not None:
                return
            from playwright.sync_api import sync_playwright
            pw = sync_playwright().start()
            try:
                launch_kwargs = {"headless": True}
                px = _playwright_proxy(self._proxy)
                if px:
                    launch_kwargs["proxy"] = px
                self._browser = pw.chromium.launch(**launch_kwargs)
            except Exception:
                pw.stop()
                raise
            self._pw = pw

    def fetch(self, url, headers, cookies, timeout, wait_ms, guard, wait_selector="",
              actions=None):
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
            for act in (actions or [])[:20]:
                if not isinstance(act, dict):
                    continue
                atype = str(act.get("type") or "").strip().lower()
                sel = str(act.get("selector") or "").strip()
                val = act.get("value")
                try:
                    if atype == "wait_selector" and sel:
                        page.wait_for_selector(
                            sel, timeout=max(500, min(int(act.get("timeout_ms") or 4000), 15000)))
                    elif atype == "wait_ms":
                        try:
                            ms = max(0, min(int(act.get("ms") or 0), 15000))
                        except (TypeError, ValueError):
                            ms = 0
                        page.wait_for_timeout(ms)
                    elif atype == "click" and sel:
                        page.locator(sel).first.click(
                            timeout=max(500, min(int(act.get("timeout_ms") or 4000), 15000)))
                    elif atype == "fill" and sel:
                        page.locator(sel).first.fill(
                            str(val if val is not None else ""),
                            timeout=max(500, min(int(act.get("timeout_ms") or 4000), 15000)))
                    elif atype == "select" and sel:
                        page.locator(sel).first.select_option(
                            str(val if val is not None else ""),
                            timeout=max(500, min(int(act.get("timeout_ms") or 4000), 15000)))
                    elif atype == "scroll":
                        try:
                            times = max(1, min(int(act.get("times") or 1), 10))
                        except (TypeError, ValueError):
                            times = 1
                        try:
                            pause = max(0, min(int(act.get("ms") or 400), 3000))
                        except (TypeError, ValueError):
                            pause = 400
                        for _ in range(times):
                            page.evaluate(
                                "window.scrollTo(0, document.body ? document.body.scrollHeight : 0)")
                            page.wait_for_timeout(pause)
                # silent-except: 单个交互动作失败不阻断后续采集
                except Exception:  # noqa: BLE001
                    continue
            wait_ms_eff = wait_ms
            if wait_selector:
                try:
                    stimeout = max(500, min(8000, int(float(timeout or 20.0) * 1000),
                                            int(wait_ms) + 3000))
                    page.wait_for_selector(wait_selector, timeout=stimeout)
                    wait_ms_eff = min(wait_ms, 250)
                # silent-except: 等待选择器超时/非法时退回固定等待
                except Exception:  # noqa: BLE001
                    pass
            try:
                page.wait_for_load_state("networkidle", timeout=min(4000, wait_ms_eff + 1500))
            # silent-except: 有长连接/轮询时 networkidle 可能永不触发，继续固定等待即可
            except Exception:  # noqa: BLE001 - 有长连接时 networkidle 可能永不触发
                pass
            page.wait_for_timeout(wait_ms_eff)
            html = page.content() or ""
            status = int(resp.status)
            final_url = page.url or url
            guard(final_url)
            return status, html, final_url, "text/html"
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001 - 关闭上下文失败不影响结果  # silent-except: 清理失败不影响已取得的结果
                pass

    def capture_json(self, url, headers, cookies, timeout, wait_ms, guard, *, scroll=True,
                     max_responses=20, max_bytes=2_000_000):
        """打开页面并捕获 XHR/fetch JSON 响应，返回按列表相似度排序的候选。"""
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

        captured = []

        def _on_response(resp):
            try:
                rurl = str(resp.url or "")
                if not rurl.startswith(("http://", "https://")):
                    return
                hdrs = {str(k).lower(): str(v) for k, v in (resp.headers or {}).items()}
                ctype = str(hdrs.get("content-type") or "").lower()
                if "json" not in ctype and not rurl.lower().split("?")[0].endswith(".json"):
                    return
                clen = str(hdrs.get("content-length") or "")
                if clen.isdigit() and int(clen) > max_bytes:
                    return
                captured.append(resp)
            # silent-except: 单个响应元信息解析失败不影响其它响应捕获
            except Exception:  # noqa: BLE001
                pass

        try:
            ctx.route("**/*", _route)
            if cookies:
                ctx.add_cookies([{"name": str(k), "value": str(v), "url": url}
                                 for k, v in cookies.items()])
            page = ctx.new_page()
            page.on("response", _on_response)
            try:
                page.goto(url, wait_until="domcontentloaded",
                          timeout=max(1000, int(float(timeout or 20.0) * 1000)))
            except Exception as e:  # noqa: BLE001 - 路由拦截会导致导航失败
                if blocked["reason"]:
                    raise UrlBlockedError(blocked["reason"]) from e
                raise
            if blocked["reason"]:
                raise UrlBlockedError(blocked["reason"])
            try:
                page.wait_for_load_state("networkidle", timeout=min(4000, wait_ms + 1500))
            # silent-except: 长连接/轮询时 networkidle 可能永不触发，继续固定等待即可
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(wait_ms)
            if scroll:
                for _ in range(2):
                    try:
                        page.evaluate(
                            "window.scrollTo(0, document.body ? document.body.scrollHeight : 0)")
                        page.wait_for_timeout(700)
                    except Exception:  # noqa: BLE001 - 滚动失败不阻断捕获
                        break
                try:
                    page.wait_for_load_state("networkidle", timeout=1500)
                except Exception:  # noqa: BLE001  # silent-except: 长连接页面 networkidle 可能超时，继续捕获
                    pass
            if blocked["reason"]:
                raise UrlBlockedError(blocked["reason"])
            candidates = []
            seen_keys = set()
            parsed_count = 0
            for resp in list(captured):
                if parsed_count >= max_responses or len(candidates) >= max_responses * 3:
                    break
                try:
                    rurl = str(resp.url or "")
                    key = (rurl, int(resp.status or 0))
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    text = resp.text()
                    if not text or len(text) > max_bytes:
                        continue
                    payload = json.loads(text)
                # silent-except: 非 JSON/响应体已失效的接口跳过
                except Exception:  # noqa: BLE001
                    continue
                parsed_count += 1
                try:
                    req = resp.request
                    method = str(getattr(req, "method", "GET") or "GET")
                    status = int(resp.status or 0)
                    ctype = str((resp.headers or {}).get("content-type") or "")
                except Exception:  # noqa: BLE001
                    method, status, ctype = "GET", 0, ""
                for cand in _find_json_candidates(payload):
                    item = dict(cand)
                    item["url"] = rurl
                    item["method"] = method
                    item["status"] = status
                    item["content_type"] = ctype
                    candidates.append(item)
            candidates.sort(key=lambda c: c.get("score", 0), reverse=True)
            return candidates[:max_responses]
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001 - 关闭上下文失败不影响结果  # silent-except: 清理失败不影响已取得的结果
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


def _fetch_playwright(url, headers, cookies, timeout, wait_ms=1800, session=None, guard=None,
                      wait_selector="", proxy="", actions=None):
    """可选 L3 浏览器渲染：curl/httpx 拿不到 SPA 正文时再启用。

    Playwright 为可选依赖；未安装时抛 RuntimeError，由上层记录并保留 HTTP 结果。
    actions 仅支持白名单交互步骤（click/wait_selector/wait_ms/scroll/fill/select）。
    """
    wait_ms = max(0, min(int(wait_ms or 1800), 15000))
    guard_fn = guard or (lambda u: _ensure_url_allowed(u))
    if session is not None:
        return session.fetch(url, headers, cookies, timeout, wait_ms, guard_fn,
                             wait_selector=wait_selector, actions=actions)
    sess = PlaywrightSession(proxy=proxy)
    try:
        return sess.fetch(url, headers, cookies, timeout, wait_ms, guard_fn,
                          wait_selector=wait_selector, actions=actions)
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
    # JSON 响应不做风控关键词匹配（可能是合法接口数据里含关键词）
    stripped = raw.lstrip()
    if stripped.startswith(("{", "[")):
        return False, ""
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
        "truncated_response": False,
    }


def _fetch_error(url, error, t0):
    return {
        "ok": False, "status": 0, "url": url, "request_url": url, "engine": "",
        "elapsed_ms": int((time.time() - t0) * 1000), "bytes": 0, "content_type": "",
        "html": "", "blocked": False, "block_reason": "", "error": str(error or "取数失败"),
        "etag": "", "last_modified": "", "truncated_response": False,
    }


def _cap_text_bytes(text, max_bytes):
    raw = str(text or "")
    try:
        cap = max(1024, int(max_bytes or DEFAULT_MAX_RESPONSE_BYTES))
    except (TypeError, ValueError):
        cap = DEFAULT_MAX_RESPONSE_BYTES
    encoded = raw.encode("utf-8", errors="ignore")
    if len(encoded) <= cap:
        return raw, False
    return encoded[:cap].decode("utf-8", errors="ignore"), True


def _retry_delay_s(attempt, headers, cap=30.0):
    """解析 Retry-After（秒），没有则指数退避式递增；上限 cap。"""
    ra = str((headers or {}).get("retry-after") or "").strip()
    if ra:
        try:
            return max(0.0, min(float(ra), cap))
        except ValueError:  # silent-except: Retry-After 非数字时退回指数退避
            pass
    return min(1.5 * (int(attempt) + 1), cap)


def fetch(url, *, headers=None, cookies=None, timeout=20.0, engine="auto", retry=1,
          render_fallback=False, render_wait_ms=1800, allow_private=False,
          min_interval_ms=0, respect_robots=False, pw_session=None,
          max_response_bytes=DEFAULT_MAX_RESPONSE_BYTES,
          method="GET", body=None, content_type="json",
          wait_selector="", proxy="", actions=None):
    """按阶梯取数：curl_cffi（TLS 指纹）→ httpx → requests；可选 Playwright 渲染。

    - engine="playwright"：直接走浏览器渲染（适合纯 JS/SPA）。
    - auto + render_fallback=True：HTTP 返回空壳/风控时自动尝试 Playwright，仍失败则保留原结果。
    - 默认只允许 http/https 且拦截回环/内网/链路本地/保留地址（含重定向与子资源）。
    - timeout 为整次 fetch 的总预算（含重定向/重试/渲染兜底）。
    - method 支持 GET/POST 与 body（JSON/form）；303 或跨主机重定向自动降级为不带 body 的 GET。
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
    method = _norm_method(method)
    if method != "POST":
        body = None
    content_type = "form" if str(content_type or "").strip().lower() == "form" else "json"
    raw_proxy = str(proxy or "").strip()
    if raw_proxy:
        proxy, proxy_err = normalize_proxy_url(raw_proxy)
        if proxy_err:
            return _fetch_error(url, "代理配置无效：" + proxy_err, t0)
    else:
        proxy = ""
    wait_selector = str(wait_selector or "").strip()[:200]
    actions = [a for a in (actions or [])[:20] if isinstance(a, dict)] if isinstance(actions, list) else []

    def remaining():
        return deadline - time.time()

    def guard(u):
        _ensure_url_allowed(u, allow_private=allow_private)

    def pw_extra_kwargs():
        kw = {"session": pw_session, "guard": guard}
        if wait_selector:
            kw["wait_selector"] = wait_selector
        if proxy:
            kw["proxy"] = proxy
        if actions:
            kw["actions"] = actions
        return kw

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
        if method != "GET" or body is not None:
            last_err = "playwright 引擎不支持 POST 请求体，降级 HTTP 引擎"
            engine = "auto"
        else:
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
                    url, hdrs, ck, req_to, wait_ms=wait_eff, **pw_extra_kwargs())
                text, cut = _cap_text_bytes(text, max_response_bytes)
                res = _fetch_result("playwright", status, text, final, ctype, url, t0)
                res["truncated_response"] = cut
                return res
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
            cur_method = method
            cur_body = body
            cur_ct = content_type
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
                    req_kwargs = {}
                    if cur_method != "GET" or cur_body is not None:
                        req_kwargs.update(method=cur_method, body=cur_body,
                                          content_type=cur_ct)
                    if proxy:
                        req_kwargs["proxy"] = proxy
                    if req_kwargs:
                        status, text, final, ctype, resp_hdrs = fn(
                            cur, cur_hdrs, cur_ck, req_to, max_response_bytes, **req_kwargs)
                    else:
                        status, text, final, ctype, resp_hdrs = fn(
                            cur, cur_hdrs, cur_ck, req_to, max_response_bytes)
                    final = final or cur
                    loc = str((resp_hdrs or {}).get("location") or "")
                    if status in (301, 302, 303, 307, 308) and loc:
                        hop += 1
                        if hop > MAX_REDIRECTS:
                            raise RuntimeError("重定向次数过多")
                        nxt = urljoin(cur, loc)
                        guard(nxt)
                        if int(status) == 303 or (int(status) in (301, 302) and cur_method != "GET"):
                            cur_method = "GET"
                            cur_body = None
                        if host_of(nxt) != host_of(url):
                            cur_ck = None
                            cur_hdrs = {k: v for k, v in cur_hdrs.items()
                                        if str(k).lower() not in ("cookie", "authorization")}
                            cur_method = "GET"
                            cur_body = None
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
            if ctype and not is_textual_content_type(ctype):
                unsupported = _fetch_result(name, status, "", final, ctype, url, t0,
                                            headers=resp_hdrs)
                unsupported.update({"ok": False, "error": f"非文本内容类型：{ctype}"})
                return unsupported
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
            result["truncated_response"] = bool((resp_hdrs or {}).pop("x-weaver-truncated", ""))
            break
        if result is not None or timed_out:
            break
    if result is None and blocked_result is not None:
        result = blocked_result
    if result is None:
        result = _fetch_error(url, last_err or ("请求超时" if timed_out else "取数失败"), t0)
    need_render = bool(render_fallback) and remaining() > 0.5 and method == "GET" and body is None and (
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
                url, hdrs, ck, req_to, wait_ms=wait_eff, **pw_extra_kwargs())
            text, cut = _cap_text_bytes(text, max_response_bytes)
            rendered = _fetch_result("playwright", status, text, final, ctype, url, t0)
            rendered["truncated_response"] = cut
            rendered["rendered_from"] = result.get("engine") or ""
            if rendered.get("ok") and not rendered.get("blocked"):
                return rendered
        except UrlBlockedError as e:
            return _fetch_error(url, str(e), t0)
        except Exception as e:  # noqa: BLE001 - 可选依赖/渲染失败不影响 HTTP 结果
            result["render_error"] = f"{type(e).__name__}: {e}"
    return result


def capture_json_responses(url, *, headers=None, cookies=None, timeout=20.0, wait_ms=1800,
                           allow_private=False, min_interval_ms=0, scroll=True,
                           max_responses=20, max_bytes=2_000_000, session=None, proxy=""):
    """用浏览器打开页面并捕获 XHR/fetch JSON 接口，推断列表路径与字段草稿。"""
    guard = lambda u: _ensure_url_allowed(u, allow_private=allow_private)  # noqa: E731
    guard(url)
    if min_interval_ms:
        _throttle_host(url, min_interval_ms)
    own = session is None
    sess = session or PlaywrightSession(proxy=proxy)
    try:
        candidates = sess.capture_json(
            url, headers or {}, cookies or {}, timeout, wait_ms, guard, scroll=scroll,
            max_responses=max_responses, max_bytes=max_bytes)
    finally:
        if own:
            sess.close()
    for cand in candidates:
        cand["fields"] = infer_json_fields(cand.get("rows") or [])
    return candidates
