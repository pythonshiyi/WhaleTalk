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


def test_anchor_and_semantic_fallback():
    soup = core.make_soup(SAMPLE_HTML)
    blocks, desc, info = core.auto_discover(soup)
    assert len(blocks) == 3 and desc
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
    assert core.parse_pages("") == [1]
    assert core.parse_pages("abc") == [1]
    assert core.dedup_key({"link": "http://a/1", "title": "x"}) == "u:http://a/1"
    assert core.dedup_key({"title": "x"}) == "t:x"


def test_auth_store(tmp_path):
    st = core.AuthStore(str(tmp_path))
    p = st.save("demo", cookies={"sid": "abc"}, headers={"X-Test": "1"}, note="n")
    assert p["cookies"] == 1
    listed = st.list_profiles()
    assert listed[0]["name"] == "demo" and listed[0]["cookie_count"] == 1
    assert "abc" not in str(listed)          # 列表不回传 cookie 值
    assert st.get("demo")["cookies"]["sid"] == "abc"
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


def test_fetch_engine_ladder_fallback(monkeypatch):
    calls = []

    def bad(url, headers, cookies, timeout):
        calls.append("curl_cffi")
        raise RuntimeError("boom")

    def good(url, headers, cookies, timeout):
        calls.append("httpx")
        return 200, "<html><title>ok</title></html>", url, "text/html"

    monkeypatch.setitem(core._ENGINES, "curl_cffi", bad)
    monkeypatch.setitem(core._ENGINES, "httpx", good)
    res = core.fetch("http://example.com/", timeout=1)
    assert res["ok"] is True and res["engine"] == "httpx"
    assert calls == ["curl_cffi", "httpx"]
    assert core.page_title(res["html"]) == "ok"


def test_looks_like_spa_detection():
    shell = '<html><body><div id="app"></div><script src="app.js"></script></body></html>'
    full = "<html><body><div id='app'>" + "正文内容" * 80 + "</div><script></script></body></html>"
    assert core.looks_like_spa(shell) is True
    assert core.looks_like_spa(full) is False
    assert core.looks_like_spa("<html><body>plain</body></html>") is False


def test_fetch_auto_falls_back_to_playwright_for_spa(monkeypatch):
    shell = '<html><body><div id="app"></div><script src="app.js"></script></body></html>'
    calls = []

    def http_engine(url, headers, cookies, timeout):
        calls.append("http")
        return 200, shell, url, "text/html"

    def fake_pw(url, headers, cookies, timeout, wait_ms=1800):
        calls.append("pw")
        return 200, "<html><title>渲染后</title><body>完整正文 " + "内容" * 80 + "</body></html>", url, "text/html"

    monkeypatch.setitem(core._ENGINES, "curl_cffi", http_engine)
    monkeypatch.setattr(core, "_fetch_playwright", fake_pw)
    res = core.fetch("http://example.com/", timeout=1, render_fallback=True)
    assert res["engine"] == "playwright" and res["rendered_from"] == "curl_cffi"
    assert core.page_title(res["html"]) == "渲染后"
    assert calls == ["http", "pw"]


def test_playwright_engine_explicit(monkeypatch):
    def fake_pw(url, headers, cookies, timeout, wait_ms=1800):
        return 200, "<html><title>PW</title></html>", url, "text/html"

    monkeypatch.setattr(core, "_fetch_playwright", fake_pw)
    res = core.fetch("http://example.com/", engine="playwright", timeout=1)
    assert res["ok"] is True and res["engine"] == "playwright"
    assert core.page_title(res["html"]) == "PW"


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
        assert st.save_snapshot("r1", new) is True
        snap = st.get_snapshot("r1")
        assert snap and len(snap["items"]) == 2 and snap["updated_at"]
        assert st.stats()["snapshots"] == 1
    finally:
        st.close()
