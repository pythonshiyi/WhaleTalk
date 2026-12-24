"""抓取安全收口回归（对应静态分析 F1/F2/F3/F8/F10/F12/F14）。

覆盖：
- F1  wechat_writer/sources.py 走主出口逐跳 SSRF 校验（302 → 云元数据被拦；RSS/Search/全文三处）
- F2  fetch_blocked curl 路径手工跟随重定向并逐跳校验；浏览器 route 守卫 + goto 落点校验
- F3  web_crawl 的 request.user_agent / request.timeout 真正透传到 _fetch_url_raw → _safe_stream
- F8  net_utils.decode_bytes：BOM / 多参数 charset 头 / <meta charset> / 兜底
- F10 robots.txt 缓存带 TTL（过期重抓；不可达短缓存）
- F12 fetch_blocked 目标证书校验默认开启、可显式关闭
- F14 入口解析失败（站点改版返回非 feed）计入模板漂移告警
"""
from __future__ import annotations

import contextlib
import copy
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

import deepseek_client as dc
import fetch_blocked
from net_utils import decode_bytes, sniff_charset
from web_crawl import fetcher
from web_crawl.config import DEFAULT_CONFIG, db_path
from web_crawl.store import Store

METADATA = "http://169.254.169.254/latest/meta-data/"


class _Server:
    def __init__(self):
        self.routes: dict[str, tuple[int, str, str]] = {}
        self.hits: list[str] = []

    def start(self):
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer.hits.append(self.path)
                item = outer.routes.get(self.path)
                if item is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                code, ctype, body = item
                data = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def srv():
    s = _Server().start()
    yield s
    s.stop()


@pytest.fixture
def env(tmp_path, monkeypatch):
    d = tmp_path / "wc"
    monkeypatch.setenv("WHALETALK_WEB_CRAWL_DIR", str(d))
    fetcher.reset_limiter_cache()
    return d


# ── F8：统一编码解码 ──────────────────────────────────────────────────────

def test_decode_bytes_bom_header_meta_and_fallback():
    assert decode_bytes(b"\xef\xbb\xbf" + "你好".encode()) == "你好"
    assert decode_bytes("hello".encode("utf-16")) == "hello"
    assert decode_bytes("中文".encode("gbk"), "text/html; charset=gbk; boundary=x") == "中文"
    page = b'<html><head><meta charset="gbk"><body>' + "中文内容".encode("gbk") + b"</body></html>"
    assert "中文内容" in decode_bytes(page, "text/html")
    assert decode_bytes("默认".encode()) == "默认"
    assert sniff_charset(b"", "application/json; charset=UTF-8; foo=bar") == "UTF-8"
    assert decode_bytes(b"") == ""


# ── F3：UA / timeout 真正透传 ─────────────────────────────────────────────

def test_fetch_url_raw_forwards_headers_and_timeout(monkeypatch):
    captured = {}

    class FakeResp:
        headers = {"content-type": "text/plain; charset=utf-8"}

        def raise_for_status(self):
            return None

        def iter_bytes(self, n):
            yield b"ok"

    @contextlib.contextmanager
    def fake_stream(method, url, **kwargs):
        captured.clear()
        captured.update({"method": method, "url": url, **kwargs})
        yield FakeResp()

    monkeypatch.setattr(dc, "_safe_stream", fake_stream)
    monkeypatch.setattr(dc, "_safe_url", lambda *a, **k: "")
    assert dc._fetch_url_raw("https://example.com/x", headers={"User-Agent": "MyUA/1.0"}, timeout=3) == "ok"
    assert captured["headers"]["User-Agent"] == "MyUA/1.0" and captured["timeout"] == 3.0
    dc._fetch_url_raw("https://example.com/x", timeout=999)
    assert captured["timeout"] == 120.0
    dc._fetch_url_raw("https://example.com/x", timeout="bad")
    assert captured["timeout"] == dc.FETCH_URL_TIMEOUT
    dc._fetch_url_raw("https://example.com/x")           # 不传时保持旧调用形态（无 headers/timeout 键）
    assert "headers" not in captured and captured["timeout"] == dc.FETCH_URL_TIMEOUT


def test_web_crawl_request_uses_configured_ua_and_timeout(monkeypatch):
    calls = []

    def fake_raw(url, headers=None, timeout=None):
        calls.append({"url": url, "headers": headers, "timeout": timeout})
        if url.endswith("/robots.txt"):
            return "User-agent: *\nAllow: /\n"
        return "<html><body>正文</body></html>"

    monkeypatch.setattr(dc, "_fetch_url_raw", fake_raw)
    cfg = {**DEFAULT_CONFIG["request"], "rps": 0, "max_retries": 0,
           "user_agent": "WhaleCrawlTest/2.0", "timeout": 7}
    res = fetcher.fetch_text("https://example.com/a", cfg)
    assert res["ok"] and len(calls) == 2                     # robots.txt + 正文
    assert all(c["headers"] == {"User-Agent": "WhaleCrawlTest/2.0"} for c in calls)
    assert all(c["timeout"] == 7.0 for c in calls)


def test_fetch_text_does_not_retry_client_errors(monkeypatch):
    calls = []

    def fake_raw(url, headers=None, timeout=None):
        calls.append(url)
        return "错误：HTTP Error 404: Not Found"

    monkeypatch.setattr(dc, "_fetch_url_raw", fake_raw)
    cfg = {**DEFAULT_CONFIG["request"], "rps": 0, "max_retries": 2, "respect_robots": False}
    res = fetcher.fetch_text("https://example.com/missing", cfg)
    assert res["ok"] is False and res["attempts"] == 1 and len(calls) == 1


# ── F10：robots 缓存 TTL ──────────────────────────────────────────────────

def test_robots_cache_ttl_refetches_and_short_caches_unreachable(monkeypatch):
    calls = []

    def fake_raw(url, request_cfg=None):
        calls.append(url)
        return "User-agent: *\nAllow: /\n"

    monkeypatch.setattr(fetcher, "_raw_fetch", fake_raw)
    cfg = {**DEFAULT_CONFIG["request"], "rps": 0}
    url = "https://robots-ttl.example.com/a"
    assert fetcher.robots_allowed(url, cfg) == (True, "")
    assert len(calls) == 1
    assert fetcher.robots_allowed(url + "/b", cfg) == (True, "")
    assert len(calls) == 1                                   # TTL 内命中缓存，不再抓 robots
    key = "https://robots-ttl.example.com"
    rp, _expires = fetcher._ROBOTS_CACHE[key]
    fetcher._ROBOTS_CACHE[key] = (rp, time.time() - 1)        # 模拟过期
    assert fetcher.robots_allowed(url, cfg) == (True, "")
    assert len(calls) == 2                                   # 过期后重新抓取

    fetcher._ROBOTS_CACHE.clear()
    monkeypatch.setattr(fetcher, "_raw_fetch", lambda u, c=None: "错误：timed out")
    fetcher.robots_allowed("https://robots-down.example.com/a", cfg)
    _rp, exp_down = fetcher._ROBOTS_CACHE["https://robots-down.example.com"]
    assert 0 < exp_down - time.time() <= cfg["robots_unreachable_ttl_minutes"] * 60 + 1

    fetcher._ROBOTS_CACHE.clear()
    monkeypatch.setattr(fetcher, "_raw_fetch", lambda u, c=None: "错误：HTTP Error 404: Not Found")
    fetcher.robots_allowed("https://robots-404.example.com/a", cfg)
    _rp, exp_404 = fetcher._ROBOTS_CACHE["https://robots-404.example.com"]
    assert exp_404 - time.time() > cfg["robots_unreachable_ttl_minutes"] * 60   # 404 属正常响应：长 TTL


# ── F14：入口解析失败计入模板漂移 ─────────────────────────────────────────

def test_health_entry_parse_failure_triggers_template_drift(env, srv):
    from web_crawl import crawl
    from web_crawl.health import health_report
    srv.routes["/robots.txt"] = (200, "text/plain", "User-agent: *\nAllow: /\n")
    srv.routes["/feed.xml"] = (200, "text/html", "<html><body>站点改版，RSS 地址不再返回 feed</body></html>")
    src = {"id": "t_drift", "name": "改版源", "kind": "rss", "url": f"{srv.base}/feed.xml",
           "enabled": True, "min_interval_minutes": 60, "recrawl_minutes": 1440,
           "max_items_per_run": 5, "min_content_chars": 80, "detail": False,
           "extract": {"content": [], "title": [], "use_jsonld": False}}
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["request"] = {**DEFAULT_CONFIG["request"], "rps": 2000, "max_retries": 0,
                      "backoff_base": 0, "blocked_backoff_base": 0, "respect_robots": True}
    cfg["health"] = {**DEFAULT_CONFIG["health"], "min_runs_for_action": 3, "parse_fail_rate_alert": 0.3}
    cfg["sources"] = [src]
    t0 = 1_800_000_000
    with Store(db_path()) as st:
        for i in range(3):
            r = crawl.run_once(cfg=cfg, now=t0 + i * 3600, force=True, store=st)
            assert r["results"][0]["status"] == "parse_failed"
        row = health_report(cfg=cfg, now=t0 + 3 * 3600, store=st)[0]
        assert row["parse_fail_rate"] == 1.0 and row["status"] == "template_drift"
        assert "模板" in row["action"]


# ── F1：wechat_writer 抓取走主出口（逐跳 SSRF 校验）──────────────────────

def test_wechat_sources_fetch_text_blocks_metadata_redirect(srv):
    from http.server import BaseHTTPRequestHandler as _BH, ThreadingHTTPServer as _Srv

    from wechat_writer import sources as src
    srv.routes["/page"] = (200, "text/html", "<html><body><p>正文内容示例</p></body></html>")

    # 302 目标指向云元数据地址（公网/配置链接被投毒时的典型 SSRF 路径）
    class H(_BH):
        def do_GET(self):  # noqa: N802
            if self.path == "/r":
                self.send_response(302)
                self.send_header("Location", METADATA)
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, *a):
            return

    httpd = _Srv(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        t0 = time.monotonic()
        assert src._fetch_text(base + "/r", timeout=5) == ""
        assert time.monotonic() - t0 < 3                     # 在重定向处即被拦，不会去连 169.254
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert "正文内容示例" in src._fetch_text(srv.base + "/page", timeout=5)


def test_wechat_sources_collect_rss_and_search_redirect_guard(srv, monkeypatch):
    from wechat_writer import sources as src
    srv.routes["/robots.txt"] = (200, "text/plain", "User-agent: *\nAllow: /\n")
    srv.routes["/feed.xml"] = (200, "application/atom+xml", (
        "<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom'>"
        "<entry><title>安全出口测试</title><link href='https://example.com/a'/>"
        "<summary>摘要</summary></entry></feed>"))
    items = src.collect_rss([srv.base + "/feed.xml"], since_hours=24, limit_per=5)
    assert len(items) == 1 and items[0].title == "安全出口测试" and items[0].url == "https://example.com/a"

    # 302 → 元数据：collect_rss 抓 feed 也走逐跳校验，直接失败跳过
    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(302)
            self.send_header("Location", METADATA)
            self.end_headers()

        def log_message(self, *a):
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        bad = f"http://127.0.0.1:{httpd.server_address[1]}/feed"
        assert src.collect_rss([bad], since_hours=24, limit_per=5) == []
    finally:
        httpd.shutdown()
        httpd.server_close()

    # collect_search 的 httpx 路径：手工跟随 + 逐跳校验
    class FakeResp:
        def __init__(self, status, headers=None, text=""):
            self.status_code, self.headers, self.text = status, headers or {}, text

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    class FakeClient:
        def __init__(self, responses):
            self.responses, self.urls = list(responses), []

        def get(self, url, headers=None):
            self.urls.append(url)
            return self.responses.pop(0)

    with pytest.raises(ValueError, match="SSRF"):
        src._safe_httpx_get(FakeClient([FakeResp(302, {"location": METADATA})]), "https://www.bing.com/search?q=x")
    ok_client = FakeClient([FakeResp(302, {"location": "https://www.bing.com/ok"}), FakeResp(200, text="ok")])
    resp = src._safe_httpx_get(ok_client, "https://www.bing.com/search?q=x")
    assert resp.text == "ok" and ok_client.urls == ["https://www.bing.com/search?q=x", "https://www.bing.com/ok"]
    with pytest.raises(ValueError):
        src._safe_httpx_get(FakeClient([FakeResp(302, {"location": "https://www.bing.com/again"})] * 4),
                            "https://www.bing.com/search?q=x", max_redirects=2)


# ── F2/F12：fetch_blocked 重定向逐跳校验 + 证书校验开关 ──────────────────

class _FakeCurlResp:
    def __init__(self, status, headers=None, content=b""):
        self.status_code, self.headers, self.content = status, headers or {}, content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeCurl:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return self.responses.pop(0)


def _node():
    return {"server": "proxy.example.com", "port": 8080, "username": "u", "password": "p", "name": "n"}


def test_fetch_blocked_curl_blocks_redirect_to_metadata(monkeypatch):
    fake = _FakeCurl([_FakeCurlResp(302, {"location": METADATA})])
    monkeypatch.setattr(fetch_blocked, "_cr", fake)
    monkeypatch.delenv("WHALETALK_FETCH_BLOCKED_VERIFY_TLS", raising=False)
    with pytest.raises(RuntimeError, match="SSRF"):
        fetch_blocked._fetch_via_proxy_curl("https://example.com/start", _node(), timeout=5)
    assert len(fake.calls) == 1                              # 第二跳在发出前就被拦
    assert fake.calls[0]["allow_redirects"] is False and fake.calls[0]["verify"] is True


def test_fetch_blocked_curl_follows_safe_redirect_and_decodes(monkeypatch):
    fake = _FakeCurl([
        _FakeCurlResp(302, {"location": "https://example.com/final"}),
        _FakeCurlResp(200, {"content-type": "text/html; charset=gbk; boundary=x"}, "中文正文".encode("gbk")),
    ])
    monkeypatch.setattr(fetch_blocked, "_cr", fake)
    monkeypatch.setenv("WHALETALK_FETCH_BLOCKED_VERIFY_TLS", "0")
    out = fetch_blocked._fetch_via_proxy_curl("https://example.com/start", _node(), timeout=5)
    assert out == "中文正文"
    assert [c["url"] for c in fake.calls] == ["https://example.com/start", "https://example.com/final"]
    assert all(c["allow_redirects"] is False for c in fake.calls)
    assert all(c["verify"] is False for c in fake.calls)     # 显式关闭时生效
    assert fetch_blocked._verify_target_tls() is False
    monkeypatch.delenv("WHALETALK_FETCH_BLOCKED_VERIFY_TLS", raising=False)
    assert fetch_blocked._verify_target_tls() is True


# ── F2：浏览器层 SSRF 守卫 ────────────────────────────────────────────────

def test_browser_url_guard_and_route_abort():
    assert dc._browser_url_blocked("http://169.254.169.254/latest/meta-data/")
    assert dc._browser_url_blocked("http://10.0.0.5/admin")
    assert dc._browser_url_blocked("file:///C:/Windows/win.ini")
    assert dc._browser_url_blocked("https://example.com/a") == ""
    assert dc._browser_url_blocked("about:blank") == ""

    class Route:
        def __init__(self, url):
            self.request = SimpleNamespace(url=url)
            self.aborted = self.continued = False

        def abort(self, reason=""):
            self.aborted = reason

        def continue_(self):
            self.continued = True

    bad = Route("http://169.254.169.254/latest/meta-data/")
    dc._browser_route_guard(bad)
    assert bad.aborted and not bad.continued
    good = Route("https://example.com/app.js")
    dc._browser_route_guard(good)
    assert good.continued and not good.aborted


def test_browser_install_guard_once_and_goto_landing_check(monkeypatch):
    class Ctx:
        def __init__(self):
            self.routes = []

        def route(self, pattern, handler):
            self.routes.append((pattern, handler))

    ctx = Ctx()
    dc._BROWSER_GUARDED.discard(id(ctx))
    assert dc._browser_install_guard(ctx) is True
    assert dc._browser_install_guard(ctx) is True and len(ctx.routes) == 1
    dc._BROWSER_GUARDED.discard(id(ctx))

    class Page:
        def __init__(self, land_on):
            self.url, self.land_on, self.gotos = "about:blank", land_on, []

        def goto(self, u, **kw):
            self.gotos.append(u)
            self.url = "about:blank" if u == "about:blank" else self.land_on

    p = Page("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(ValueError, match="SSRF"):
        dc._browser_goto(p, "https://example.com/redir")
    assert p.gotos == ["https://example.com/redir", "about:blank"] and p.url == "about:blank"

    ok = Page("https://example.com/final")
    assert dc._browser_goto(ok, "https://example.com/") is True
    assert ok.url == "https://example.com/final"
    assert dc._browser_goto(ok, "https://example.com/final") is False      # 已在目标页不重复导航
