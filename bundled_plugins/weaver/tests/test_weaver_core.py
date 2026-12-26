# -*- coding: utf-8 -*-
"""织网者核心单元测试（不依赖宿主与网络）。"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_PLUGIN_DIR = os.path.dirname(_HERE)
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

import weaver_core as core  # noqa: E402

SAMPLE_HTML = """<html><head><title>测试页</title></head><body>
<div class="list">
  <div class="item"><h3 class="t">商品甲</h3><a href="/p/1">看详情</a><span class="lab">价格</span><b>99.5</b></div>
  <div class="item"><h3 class="t">商品乙</h3><a href="/p/2">看详情</a><span class="lab">价格</span><b>88.0</b></div>
  <div class="item"><h3 class="t">商品丙</h3><a href="/p/3">看详情</a><span class="lab">价格</span><b>77.0</b></div>
</div></body></html>"""


def test_cookie_normalize():
    assert core.normalize_cookies("a=1; b=2") == {"a": "1", "b": "2"}
    assert core.normalize_cookies('[{"name":"sid","value":"x"}]') == {"sid": "x"}
    assert core.normalize_cookies({"k": "v"}) == {"k": "v"}
    assert core.normalize_cookies("") == {}


def test_is_blocked():
    assert core.is_blocked(403, "")[0] is True
    assert core.is_blocked(429, "")[0] is True
    assert core.is_blocked(401, "")[1].find("登录") >= 0
    assert core.is_blocked(200, "<html>请完成验证</html>")[0] is True
    assert core.is_blocked(200, "<html>hello</html>")[0] is False
    # 正常长文里出现 captcha 关键词不应误判（脚本/正文里的普通提及）
    long_article = "<html><head><title>如何理解验证码</title></head><body>" + "正文" * 3000 + "<script>var captcha=1</script></body></html>"
    assert core.is_blocked(200, long_article)[0] is False


def test_anchor_and_semantic_fallback():
    soup = core.make_soup(SAMPLE_HTML)
    blocks, desc, info = core.auto_discover(soup)
    assert len(blocks) == 3 and desc
    assert "nth-of-type" not in info["selector"]  # 优先 class/id 语义选择器
    recipe = {
        "list": {"selector": info["selector"]},
        "fields": {
            "title": {"type": "text", "candidates": [
                {"kind": "css", "selector": ".not-exist-class", "attr": "text"},
                {"kind": "semantic", "keywords": ["t"], "attr": "text"},
            ]},
            "price": {"type": "text", "candidates": [{"kind": "anchor", "text": "价格", "pick": "next"}]},
            "link": {"type": "url", "candidates": [{"kind": "css", "selector": "a[href]", "attr": "href"}]},
        },
    }
    r = core.extract_blocks(soup, recipe, base_url="http://example.com/x")
    assert r["count"] == 3
    assert [it["price"] for it in r["items"]] == ["99.5", "88.0", "77.0"]
    assert r["items"][0]["title"] == "商品甲"
    assert r["items"][0]["link"] == "http://example.com/p/1"
    assert r["used_fields"]["title"] == 1


def test_semantic_prefers_token_match_and_first_order():
    html = """<div class="box">
      <div class="item"><span class="subtitle">副标题</span><span class="item-title">真正标题</span></div>
    </div>"""
    soup = core.make_soup(html)
    block = soup.select_one(".item")
    v = core.eval_candidate(block, {"kind": "semantic", "keywords": ["title"], "attr": "text"})
    assert v == "真正标题"
    html2 = '<div class="item"><span class="title">A</span><div class="title">B</div></div>'
    block2 = core.make_soup(html2).select_one(".item")
    v2 = core.eval_candidate(block2, {"kind": "semantic", "keywords": ["title"], "attr": "text"})
    assert v2 == "A"


def test_learn_from_result_moves_preferred_candidate():
    soup = core.make_soup(SAMPLE_HTML)
    recipe = {"list": {"selector": "div.item"}, "fields": {
        "title": {"candidates": [
            {"kind": "css", "selector": ".gone", "attr": "text"},
            {"kind": "semantic", "keywords": ["t"], "attr": "text"},
        ]}}}
    r = core.extract_blocks(soup, recipe)
    assert r["used_fields"]["title"] == 1
    changes = core.learn_from_result(recipe, r)
    assert changes and recipe["fields"]["title"]["candidates"][0]["kind"] == "semantic"


def test_learn_guard_blocks_mixed_and_small_samples():
    recipe = {"fields": {"title": {"candidates": [
        {"kind": "css", "selector": ".a"}, {"kind": "css", "selector": ".b"}]}}}
    mixed = {"row_count": 4, "field_counts": {"title": {0: 2, 1: 2}}, "events": []}
    assert core.learn_from_result(recipe, mixed) == []
    small = {"row_count": 2, "field_counts": {"title": {0: 0, 1: 2}}, "events": []}
    changes = core.learn_from_result(recipe, small)
    assert changes == [] and recipe["fields"]["title"]["candidates"][0]["selector"] == ".a"


def test_merge_extract_results_no_pingpong():
    r1 = {"used_list": "selector", "row_count": 3, "field_counts": {"title": {0: 3}}, "events": []}
    r2 = {"used_list": "selector", "row_count": 3, "field_counts": {"title": {1: 3}},
          "events": [{"type": "list_heal", "old": "x", "new": "y"}]}
    merged = core.merge_extract_results([r1, r2])
    assert merged["row_count"] == 6
    assert merged["field_counts"]["title"] == {0: 3, 1: 3}
    assert not any(e.get("type") == "list_heal" for e in merged["events"])
    assert core.learn_from_result({"list": {"selector": "x"}, "fields": {}}, merged) == []


def test_list_selector_heal():
    soup = core.make_soup(SAMPLE_HTML)
    recipe = {"list": {"selector": "div.nope"}, "fields": core.default_fields()}
    r = core.extract_blocks(soup, recipe, base_url="http://example.com/x")
    assert r["count"] == 3
    assert any(e["type"] == "list_heal" for e in r["events"])
    core.learn_from_result(recipe, r)
    assert recipe["list"]["selector"].endswith("> div")


def test_parse_pages_and_dedup():
    assert core.parse_pages("1-3,7") == [1, 2, 3, 7]
    assert core.parse_pages("0,-1,1-3,2") == [1, 2, 3]
    assert core.parse_pages("") == [1]
    assert core.parse_pages("abc") == [1]
    assert core.dedup_key({"link": "http://a/1", "title": "x"}) == "u:http://a/1"
    assert core.dedup_key({"title": "x"}) == "t:x"
    k1 = core.dedup_key({"price": "1"})
    k2 = core.dedup_key({"price": "2"})
    assert k1 and k2 and k1 != k2


def test_regex_safety():
    assert core._regex_safe(r"(?:价格|¥)\s*([0-9.]+)") is True
    assert core._regex_safe(r"(a+)+$") is False
    assert core._regex_search(r"(a+)+$", "a" * 40 + "!") is None
    m = core._regex_search(r"(\d+)", "价格 99 元")
    assert m and m.group(1) == "99"


def test_jsonld_fallback():
    html = """<html><head><script type="application/ld+json">
    {"@context":"https://schema.org","@type":"ItemList","itemListElement":[
      {"@type":"ListItem","position":1,"name":"甲","url":"/p/1","offers":{"@type":"Offer","price":"9"}},
      {"@type":"ListItem","position":2,"name":"乙","url":"/p/2"}
    ]}</script></head><body><div id="app"></div></body></html>"""
    soup = core.make_soup(html)
    r = core.extract_blocks(soup, {"fields": core.default_fields()}, base_url="http://example.com/")
    assert r["used_list"] == "jsonld" and r["count"] == 2
    assert r["items"][0]["title"] == "甲"
    assert r["items"][0]["link"] == "http://example.com/p/1"


def test_embedded_json_fallback():
    html = """<html><head><script id="__NEXT_DATA__" type="application/json">
    {"props":{"pageProps":{"products":[
      {"name":"甲","url":"/a","price":1},
      {"name":"乙","url":"/b","price":2},
      {"name":"丙","url":"/c","price":3}
    ]}}}</script></head><body><div id="app"></div></body></html>"""
    r = core.extract_blocks(core.make_soup(html), {"fields": core.default_fields()},
                            base_url="http://example.com/")
    assert r["used_list"] == "embedded_json" and r["count"] == 3
    assert r["items"][1]["title"] == "乙" and r["items"][1]["link"] == "http://example.com/b"


def test_embedded_json_js_assignment():
    html = """<html><body><div id="root"></div><script>
    window.__INITIAL_STATE__ = {"list":[{"title":"A","link":"/a"},{"title":"B","link":"/b"},{"title":"C","link":"/c"}]};(function(){var x=1;})();
    </script></body></html>"""
    r = core.extract_blocks(core.make_soup(html), {"fields": core.default_fields()},
                            base_url="http://example.com/")
    assert r["used_list"] == "embedded_json" and r["count"] == 3
    assert r["items"][0]["title"] == "A"


def test_extract_blocks_max_blocks():
    r = core.extract_blocks(core.make_soup(SAMPLE_HTML), {"fields": core.default_fields()},
                            max_blocks=2)
    assert r["count"] == 2
    assert any(e.get("type") == "blocks_truncated" for e in r["events"])


def test_validate_recipe():
    _, errs = core.validate_recipe({"url": "file:///etc/passwd"})
    assert errs and "http" in errs[0]
    _, errs = core.validate_recipe({"url": "http://x/", "fields": {
        "t": {"candidates": [{"kind": "evil", "selector": "a"}]}}})
    assert errs and any("kind" in e for e in errs)
    r, errs = core.validate_recipe({"url": "http://x/?page={page}", "list": "div.item",
                                    "fields": {"t": "h3"}})
    assert errs == [] and r["list"]["selector"] == "div.item"
    assert r["fields"]["t"]["candidates"][0]["selector"] == "h3"
    r, errs = core.validate_recipe({"url": "http://x/"})
    assert errs == [] and "title" in r["fields"]


def test_retry_after_and_retry(monkeypatch):
    monkeypatch.setattr(core, "check_url", lambda url, allow_private=False: "")
    calls = []

    def engine(url, headers, cookies, timeout):
        calls.append(url)
        if len(calls) == 1:
            return 429, "<html>too many requests</html>", url, "text/html", {"retry-after": "0"}
        return 200, "<html>ok</html>", url, "text/html", {}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", engine)
    res = core.fetch("http://example.com/", engine="curl_cffi", retry=1)
    assert res["ok"] is True and len(calls) == 2
    assert core._retry_delay_s(0, {"retry-after": "2"}) == 2.0
    assert core._retry_delay_s(1, {}) == 3.0


def test_url_guard_blocks_ssrf(monkeypatch):
    called = []

    def fake_engine(url, headers, cookies, timeout):
        called.append(url)
        return 200, "<html>ok</html>", url, "text/html", {}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", fake_engine)
    res = core.fetch("http://127.0.0.1:8745/v1/token")
    assert res["ok"] is False and "SSRF" in res["error"]
    assert core.fetch("http://169.254.169.254/latest/meta-data")["ok"] is False
    assert core.fetch("file:///C:/Windows/win.ini")["ok"] is False
    assert core.fetch("http://2130706433/")["ok"] is False
    assert called == []
    # 显式允许内网时回环放行，但元数据地址仍拦截
    ok_res = core.fetch("http://127.0.0.1:8000/", allow_private=True, engine="curl_cffi")
    assert ok_res["ok"] is True and called == ["http://127.0.0.1:8000/"]
    assert core.fetch("http://169.254.169.254/", allow_private=True)["ok"] is False


def test_redirect_targets_are_validated_and_cookies_dropped(monkeypatch):
    monkeypatch.setattr(core, "check_url", lambda url, allow_private=False: "")
    calls = []

    def engine(url, headers, cookies, timeout):
        calls.append((url, dict(cookies or {})))
        if len(calls) == 1:
            return 302, "", url, "text/html", {"location": "https://other.example/next"}
        return 200, "<html>ok</html>", url, "text/html", {}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", engine)
    res = core.fetch("http://a.example/start", cookies={"sid": "x"}, engine="curl_cffi")
    assert res["ok"] is True
    assert len(calls) == 2 and calls[0][1] == {"sid": "x"}
    assert calls[1][1] == {}  # 跨主机重定向丢弃 cookie
    assert res["url"] == "https://other.example/next"


def test_redirect_to_private_blocked(monkeypatch):
    calls = []

    def engine(url, headers, cookies, timeout):
        calls.append(url)
        return 302, "", url, "text/html", {"location": "http://127.0.0.1:8745/x"}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", engine)
    res = core.fetch("http://example.com/start", engine="curl_cffi")
    assert res["ok"] is False and "SSRF" in res["error"]
    assert len(calls) == 1


def test_auth_store(tmp_path):
    st = core.AuthStore(str(tmp_path))
    p = st.save("demo", cookies={"sid": "abc"}, headers={"X-Test": "1"}, note="n",
                domains="Example.com, *.shop.example.com")
    assert p["cookies"] == 1 and p["domains"] == ["example.com", "*.shop.example.com"]
    listed = st.list_profiles()
    assert listed[0]["name"] == "demo" and listed[0]["cookie_count"] == 1
    assert "abc" not in str(listed)          # 列表不回传 cookie 值
    assert st.get("demo")["cookies"]["sid"] == "abc"
    assert core.host_matches_domains("example.com", p["domains"]) is True
    assert core.host_matches_domains("www.example.com", p["domains"]) is True
    assert core.host_matches_domains("sub.shop.example.com", p["domains"]) is True
    assert core.host_matches_domains("evil.example.org", p["domains"]) is False
    # 更新 headers 不传 domains 时保留原绑定
    st.save("demo", cookies={"sid": "abc"}, headers={"X-Test": "2"})
    assert st.get("demo")["domains"] == ["example.com", "*.shop.example.com"]
    assert st.delete("demo") is True
    assert st.list_profiles() == []
    assert st.get("demo") is None


def test_recipe_store(tmp_path):
    st = core.RecipeStore(str(tmp_path))
    try:
        saved = st.save_recipe({"name": "demo", "url": "http://x/", "fields": core.default_fields()})
        rid = saved["id"]
        assert st.count_recipes() == 1
        assert st.get_recipe(rid)["name"] == "demo"
        st.add_run({"recipe_id": rid, "ok": True, "count": 3})
        st.add_healing(rid, ["字段 title 首选候选前移"])
        assert st.list_runs(5)[0]["count"] == 3
        assert "title" in st.list_healing(5)[0]["detail"]
        assert st.stats()["healing_events"] == 1
        assert st.delete_recipe(rid) is True
        assert st.count_recipes() == 0
    finally:
        st.close()


def test_recipe_revisions_and_rollback(tmp_path):
    st = core.RecipeStore(str(tmp_path))
    try:
        old = {"name": "r", "url": "http://x/", "list": {"selector": ".old"},
               "fields": core.default_fields()}
        saved = st.save_recipe(old)
        rid = saved["id"]
        st.push_revision(rid, saved, reason="自愈：列表选择器改为 .new")
        new = dict(saved)
        new["list"] = {"selector": ".new"}
        st.save_recipe(new)
        revs = st.list_revisions(rid)
        assert len(revs) == 1 and "自愈" in revs[0]["reason"]
        restored = st.rollback_recipe(rid)
        assert restored and restored["list"]["selector"] == ".old"
        assert st.get_recipe(rid)["list"]["selector"] == ".old"
    finally:
        st.close()


def test_fetch_engine_ladder_fallback(monkeypatch):
    monkeypatch.setattr(core, "check_url", lambda url, allow_private=False: "")
    calls = []

    def bad(url, headers, cookies, timeout):
        calls.append("curl_cffi")
        raise RuntimeError("boom")

    def good(url, headers, cookies, timeout):
        calls.append("httpx")
        return 200, "<html><title>ok</title></html>", url, "text/html", {}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", bad)
    monkeypatch.setitem(core._ENGINES, "httpx", good)
    res = core.fetch("http://example.com/", timeout=1)
    assert res["ok"] is True and res["engine"] == "httpx"
    assert calls == ["curl_cffi", "httpx"]
    assert core.page_title(res["html"]) == "ok"


def test_blocked_engine_falls_through(monkeypatch):
    monkeypatch.setattr(core, "check_url", lambda url, allow_private=False: "")
    calls = []

    def blocked(url, headers, cookies, timeout):
        calls.append("curl_cffi")
        return 403, "<html>forbidden</html>", url, "text/html", {}

    def good(url, headers, cookies, timeout):
        calls.append("httpx")
        return 200, "<html>ok</html>", url, "text/html", {}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", blocked)
    monkeypatch.setitem(core._ENGINES, "httpx", good)
    monkeypatch.setitem(core._ENGINES, "requests", good)
    res = core.fetch("http://example.com/", timeout=1, engine="auto")
    assert res["ok"] is True and res["engine"] == "httpx"
    assert calls == ["curl_cffi", "httpx"]


def test_looks_like_spa_detection():
    shell = '<html><body><div id="app"></div><script src="app.js"></script></body></html>'
    full = "<html><body><div id='app'>" + "正文内容" * 80 + "</div><script></script></body></html>"
    assert core.looks_like_spa(shell) is True
    assert core.looks_like_spa(full) is False
    assert core.looks_like_spa("<html><body>plain</body></html>") is False


def test_fetch_auto_falls_back_to_playwright_for_spa(monkeypatch):
    monkeypatch.setattr(core, "check_url", lambda url, allow_private=False: "")
    shell = '<html><body><div id="app"></div><script src="app.js"></script></body></html>'
    calls = []

    def http_engine(url, headers, cookies, timeout):
        calls.append("http")
        return 200, shell, url, "text/html", {}

    def fake_pw(url, headers, cookies, timeout, wait_ms=1800, session=None, guard=None):
        calls.append("pw")
        return 200, "<html><title>渲染后</title><body>完整正文 " + "内容" * 80 + "</body></html>", url, "text/html"

    monkeypatch.setitem(core._ENGINES, "curl_cffi", http_engine)
    monkeypatch.setattr(core, "_fetch_playwright", fake_pw)
    res = core.fetch("http://example.com/", timeout=1, render_fallback=True)
    assert res["engine"] == "playwright" and res["rendered_from"] == "curl_cffi"
    assert core.page_title(res["html"]) == "渲染后"
    assert calls == ["http", "pw"]


def test_playwright_engine_explicit(monkeypatch):
    monkeypatch.setattr(core, "check_url", lambda url, allow_private=False: "")

    def fake_pw(url, headers, cookies, timeout, wait_ms=1800, session=None, guard=None):
        return 200, "<html><title>PW</title></html>", url, "text/html"

    monkeypatch.setattr(core, "_fetch_playwright", fake_pw)
    res = core.fetch("http://example.com/", engine="playwright", timeout=1)
    assert res["ok"] is True and res["engine"] == "playwright"
    assert core.page_title(res["html"]) == "PW"


def test_fetch_304_keeps_etag_headers(monkeypatch):
    monkeypatch.setattr(core, "check_url", lambda url, allow_private=False: "")

    def engine(url, headers, cookies, timeout):
        assert headers.get("If-None-Match") == "abc"
        return 304, "", url, "", {"etag": "abc"}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", engine)
    res = core.fetch("http://example.com/", headers={"If-None-Match": "abc"}, engine="curl_cffi")
    assert res["ok"] is True and res["status"] == 304 and res["etag"] == "abc"


def test_extract_main_text_strips_boilerplate():
    html = """<html><body><nav>导航菜单</nav><article><h1>标题</h1><p>这是正文内容。</p></article>
    <footer>页脚版权</footer></body></html>"""
    text = core.extract_main_text(html)
    assert "这是正文内容" in text and "导航菜单" not in text and "页脚" not in text


def test_diff_items_and_snapshot(tmp_path):
    old = [{"title": "A", "link": "http://x/1", "price": "1"},
           {"title": "B", "link": "http://x/2", "price": "2"}]
    new = [{"title": "A", "link": "http://x/1", "price": "9"},
           {"title": "C", "link": "http://x/3", "price": "3"}]
    d = core.diff_items(old, new)
    assert d["changed_any"] is True
    assert [x["title"] for x in d["added"]] == ["C"]
    assert [x["title"] for x in d["removed"]] == ["B"]
    assert d["counts"]["changed"] == 1 and d["changed"][0]["key"] == "u:http://x/1"
    st = core.RecipeStore(str(tmp_path))
    try:
        assert st.get_snapshot("r1") is None
        assert st.save_snapshot("r1", new, etag="e1", last_modified="lm") is True
        snap = st.get_snapshot("r1")
        assert snap and len(snap["items"]) == 2 and snap["updated_at"]
        assert snap["etag"] == "e1" and snap["last_modified"] == "lm"
        assert st.stats()["snapshots"] == 1
    finally:
        st.close()
