# -*- coding: utf-8 -*-
"""织网者核心单元测试（不依赖宿主与网络）。"""
from __future__ import annotations

import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PLUGIN_DIR = os.path.dirname(_HERE)
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

import weaver_core as core  # noqa: E402
import weaver_fetch as wf  # noqa: E402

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
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")
    calls = []

    def engine(url, headers, cookies, timeout, max_bytes=5000000):
        calls.append(url)
        if len(calls) == 1:
            return 429, "<html>too many requests</html>", url, "text/html", {"retry-after": "0"}
        return 200, "<html>ok</html>", url, "text/html", {}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", engine)
    res = core.fetch("http://example.com/", engine="curl_cffi", retry=1)
    assert res["ok"] is True and len(calls) == 2
    assert core._retry_delay_s(0, {"retry-after": "2"}) == 2.0
    assert core._retry_delay_s(1, {}) == 3.0


def test_json_api_extract_and_heal():
    payload = {"data": {"items": [
        {"name": "甲", "url": "/p/1", "offers": {"price": 9}},
        {"name": "乙", "url": "/p/2", "offers": {"price": 10}},
        {"name": "丙", "url": "/p/3", "offers": {"price": 11}},
    ]}}
    assert core.json_get_path(payload, "data.items[0].offers.price") == 9
    recipe = {
        "source": "json_api", "url": "http://example.com/api", "json": {"path": "data.items"},
        "fields": {
            "title": {"candidates": [{"kind": "json", "path": "name"}]},
            "link": {"type": "url", "candidates": [{"kind": "json", "path": "url"}]},
            "price": {"candidates": [{"kind": "json", "path": "nope"},
                                     {"kind": "json", "path": "offers.price"}]},
        },
    }
    r = core.extract_json_blocks(payload, recipe, base_url="http://example.com/page")
    assert r["count"] == 3 and r["items"][0]["link"] == "http://example.com/p/1"
    assert r["items"][1]["price"] == "10" and r["used_fields"]["price"] == 1
    changes = core.learn_from_result(recipe, r)
    assert changes and recipe["fields"]["price"]["candidates"][0]["path"] == "offers.price"


def test_json_extract_miss_and_bad_json():
    r = core.extract_json_blocks("not json", {"source": "json_api", "fields": {}})
    assert r["count"] == 0 and r["events"][0]["type"] == "json_parse_error"
    r2 = core.extract_json_blocks({"data": {}}, {
        "source": "json_api", "json": {"path": "data.items"}, "fields": {}})
    assert r2["count"] == 0 and r2["events"][0]["type"] == "json_miss"


def test_capture_json_candidates_and_infer_fields():
    payload = {"props": {"products": [
        {"name": "A", "url": "/a", "price": 1, "desc": "x", "extra": 5},
        {"name": "B", "url": "/b", "price": 2, "desc": "y", "extra": 6},
        {"name": "C", "url": "/c", "price": 3, "desc": "z", "extra": 7},
    ]}}
    cands = core._find_json_candidates(payload)
    assert cands and cands[0]["path"] == "props.products" and cands[0]["count"] == 3
    fields = core.infer_json_fields(cands[0]["rows"])
    assert fields["title"]["candidates"][0]["path"] == "name"
    assert fields["link"]["type"] == "url"
    assert fields["price"]["candidates"][0]["path"] == "price"
    draft = core.build_json_recipe_draft(
        "http://x/", "http://x/api", "props.products", cands[0]["rows"])
    assert draft["source"] == "json_api" and draft["json"]["path"] == "props.products"
    normalized, errs = core.validate_recipe({**draft, "name": "n"})
    assert errs == [] and normalized["source"] == "json_api"


def test_validate_json_api_recipe():
    _, errs = core.validate_recipe({"url": "http://x/", "source": "json_api",
                                    "fields": {"t": {"candidates": [{"kind": "css", "selector": "a"}]}}})
    assert errs
    r, errs = core.validate_recipe({"url": "http://x/", "source": "json_api",
                                    "json": "data.items", "fields": {"t": "name"}})
    assert errs == [] and r["fields"]["t"]["candidates"][0] == {"kind": "json", "path": "name"}
    _, errs = core.validate_recipe({"url": "http://x/", "source": "json_api",
                                    "fields": {"t": {"candidates": [{"kind": "json"}]}}})
    assert errs and any("path" in e for e in errs)


def test_response_limits_and_content_type():
    assert core.is_textual_content_type("text/html; charset=utf-8") is True
    assert core.is_textual_content_type("application/json") is True
    assert core.is_textual_content_type("image/png") is False
    assert core.is_textual_content_type("application/pdf") is False
    assert core._decode_bytes("中文".encode("gb18030"), "text/html; charset=gb18030") == "中文"
    data, trunc = core._read_limited_bytes([b"abc", b"def"], 1024)
    assert data == b"abcdef" and trunc is False
    data, trunc = core._read_limited_bytes([b"a" * 600, b"b" * 600], 1024)
    assert len(data) == 1024 and trunc is True
    text, cut = core._cap_text_bytes("x" * 2000, 1024)
    assert cut is True and len(text) == 1024
    assert core.is_blocked(200, '{"captcha": false}') == (False, "")


def test_fetch_marks_truncated_and_rejects_binary(monkeypatch):
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")

    def trunc_engine(url, headers, cookies, timeout, max_bytes=5000000):
        return 200, "<html>cut</html>", url, "text/html", {
            "content-type": "text/html", "x-weaver-truncated": "1"}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", trunc_engine)
    res = core.fetch("http://example.com/", engine="curl_cffi")
    assert res["ok"] is True and res["truncated_response"] is True

    def bin_engine(url, headers, cookies, timeout, max_bytes=5000000):
        return 200, "", url, "image/png", {"content-type": "image/png"}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", bin_engine)
    res2 = core.fetch("http://example.com/a.png", engine="curl_cffi")
    assert res2["ok"] is False and "非文本内容类型" in res2["error"]


def test_pagination_helpers_and_ignore_diff():
    soup = core.make_soup('<html><body><a rel="next" href="/page/2">下一页</a></body></html>')
    assert core.suggest_pagination(soup) == {"mode": "next"}
    assert core.find_next_link(soup, {}, "http://x/list") == "http://x/page/2"
    soup2 = core.make_soup('<a class="n" href="/p2">下一页</a>')
    assert core.find_next_link(
        soup2, {"pagination": {"mode": "next", "selector": "a.n"}}, "http://x/") == "http://x/p2"
    assert core.pagination_mode({"pagination": "next"}) == "next"
    assert core.pagination_mode({}) == "page"
    old = [{"title": "A", "link": "http://x/1", "views": "10"}]
    new = [{"title": "A", "link": "http://x/1", "views": "99"}]
    assert core.diff_items(old, new)["changed_any"] is True
    assert core.diff_items(old, new, ignore_fields=["views"])["changed_any"] is False
    old2 = [{"title": "A", "link": "http://x/1", "text": "阅读 10 次"}]
    new2 = [{"title": "A", "link": "http://x/1", "text": "阅读 25 次"}]
    assert core.diff_items(old2, new2, ignore_patterns=[r"\d+\s*次"])["changed_any"] is False


def test_validate_pagination_and_ignore():
    r, errs = core.validate_recipe({"url": "http://x/", "pagination": "next",
                                    "ignore_fields": "views, likes",
                                    "tags": "电商, 价格",
                                    "ignore_patterns": r"\d+次"})
    assert errs == [] and r["pagination"]["mode"] == "next"
    assert r["ignore_fields"] == ["views", "likes"] and r["ignore_patterns"] == [r"\d+次"]
    assert r["tags"] == ["电商", "价格"]
    _, errs = core.validate_recipe({"url": "http://x/", "pagination": {"mode": "bogus"}})
    assert errs and any("pagination.mode" in e for e in errs)


def test_latest_result_and_datasets(tmp_path):
    st = core.RecipeStore(str(tmp_path))
    try:
        saved = st.save_recipe({"name": "ds", "url": "http://x/", "tags": ["t1"],
                                "fields": core.default_fields()})
        rid = saved["id"]
        r1 = st.add_run({"recipe_id": rid, "url": "http://x/", "ok": True, "count": 1})
        st.save_run_result(r1, rid, [{"a": 1}], keep=5)
        r2 = st.add_run({"recipe_id": rid, "url": "http://x/", "ok": True, "count": 2,
                         "engine": "curl_cffi"})
        st.save_run_result(r2, rid, [{"a": 2}, {"a": 3}], keep=5)
        latest = st.latest_run_result(rid)
        assert latest and latest["run_id"] == r2 and len(latest["items"]) == 2
        assert latest["engine"] == "curl_cffi"
        ds = st.list_datasets()
        assert ds and ds[0]["run_count"] == 2 and ds[0]["result_count"] == 2
        assert ds[0]["last_run"]["id"] == r2 and ds[0]["tags"] == ["t1"]
    finally:
        st.close()


def test_checkpoint_and_snapshot_pages(tmp_path):
    st = core.RecipeStore(str(tmp_path))
    try:
        st.save_checkpoint("k1", {"items": [{"a": 1}], "pages_done": [1], "cursor": "c2"},
                           recipe_id="r1")
        ck = st.get_checkpoint("k1")
        assert ck["items"] == [{"a": 1}] and ck["cursor"] == "c2"
        assert st.delete_checkpoint("k1") is True and st.get_checkpoint("k1") is None
        pages = {
            "1": {"items": [{"t": "a"}], "etag": "e1", "last_modified": "l1", "next_url": ""},
            "2": {"items": [{"t": "b"}], "etag": "e2", "last_modified": "",
                  "next_url": "http://x/3"},
        }
        st.save_snapshot("r1", [{"t": "a"}, {"t": "b"}], etag="e1", pages=pages)
        snap = st.get_snapshot("r1")
        assert len(snap["items"]) == 2 and snap["pages"]["2"]["etag"] == "e2"
        assert snap["pages"]["2"]["next_url"] == "http://x/3"
    finally:
        st.close()


def test_field_transforms_and_quality():
    soup = core.make_soup(SAMPLE_HTML)
    recipe = {"list": {"selector": ".list > div.item"}, "fields": {
        "price": {"candidates": [{"kind": "css", "selector": "b"}],
                  "transform": [{"op": "number", "decimals": 2}, {"op": "prefix", "value": "¥"}]},
        "label": {"candidates": [{"kind": "css", "selector": ".lab"}],
                  "transform": [{"op": "lower"},
                                {"op": "replace", "pattern": "价格", "repl": "PRICE"}]},
        "missing": {"candidates": [{"kind": "css", "selector": ".none"}],
                    "transform": [{"op": "default", "value": "N/A"}]},
    }}
    r = core.extract_blocks(soup, recipe)
    assert r["items"][0]["price"] == "¥99.50"
    assert r["items"][0]["label"] == "PRICE"
    assert all(it["missing"] == "N/A" for it in r["items"])
    items = [{"title": "A", "link": "http://x/1"}, {"title": "A", "link": "nope"},
             {"title": "A", "link": "bad"}]
    q = core.compute_quality(items, {"title": {"type": "text"}, "link": {"type": "url"}})
    assert q["rows"] == 3 and 0.0 <= q["score"] <= 1.0
    assert any("title" in s and "相同" in s for s in q["suspicious"])
    assert any("link" in s and "URL" in s for s in q["suspicious"])


def test_table_draft_and_validate_transforms():
    html = """<table id="t"><thead><tr><th>名称</th><th>价格</th><th>链接</th></tr></thead>
    <tbody>
      <tr><td>A</td><td>1</td><td><a href="/a">看</a></td></tr>
      <tr><td>B</td><td>2</td><td><a href="/b">看</a></td></tr>
    </tbody></table>"""
    soup = core.make_soup(html)
    d = core.extract_table_draft(soup)
    assert d and d["selector"] == "#t > tbody > tr" and d["count"] == 2
    assert "名称" in d["fields"] and d["fields"]["链接"]["type"] == "url"
    r = core.extract_blocks(soup, {"list": {"selector": d["selector"]}, "fields": d["fields"]},
                            base_url="http://x/")
    assert r["items"][0]["名称"] == "A"
    assert r["items"][1]["链接"] == "http://x/b"
    _, errs = core.validate_recipe({"url": "http://x/", "fields": {
        "p": {"candidates": [{"kind": "css", "selector": "b"}],
              "transforms": [{"op": "number", "decimals": 2}, {"op": "bad"}]}}})
    assert errs and any("op" in e for e in errs)
    r2, errs2 = core.validate_recipe({"url": "http://x/", "fields": {
        "p": {"candidates": [{"kind": "css", "selector": "b"}],
              "transform": [{"op": "number"}]}}})
    assert errs2 == [] and r2["fields"]["p"]["transform"][0]["op"] == "number"


def test_quality_baseline_store(tmp_path):
    st = core.RecipeStore(str(tmp_path))
    try:
        assert st.get_quality("r1") is None
        assert st.save_quality("r1", {"rows": 3, "score": 0.9}) is True
        q = st.get_quality("r1")
        assert q and q["score"] == 0.9 and q["updated_at"]
    finally:
        st.close()


def test_auth_store_encrypted_and_audit(tmp_path):
    st = core.AuthStore(str(tmp_path), encrypt=True)
    st.save("shop", cookies={"sid": "secretcookie"}, domains="example.com")
    st.add_audit("shop", "use", "example.com", "test")
    raw = open(os.path.join(str(tmp_path), "auth.json"), encoding="utf-8").read()
    if core.auth_crypto_available():
        assert "secretcookie" not in raw and '"encrypted": true' in raw
    st2 = core.AuthStore(str(tmp_path), encrypt=True)
    assert st2.get("shop")["cookies"]["sid"] == "secretcookie"
    audit = st2.list_audit(5)
    assert audit and audit[0]["action"] == "use" and audit[0]["host"] == "example.com"
    # 损坏密文时解密失败：读取为空且拒绝覆盖写入
    with open(os.path.join(str(tmp_path), "auth.json"), "w", encoding="utf-8") as f:
        f.write('{"v":2,"encrypted":true,"blob":"dpapi:bad"}')
    st3 = core.AuthStore(str(tmp_path), encrypt=True)
    assert st3.get("shop") is None
    with pytest.raises(ValueError):
        st3.save("x", cookies={"a": "b"})


def test_run_result_persistence(tmp_path):
    st = core.RecipeStore(str(tmp_path))
    try:
        r1 = st.add_run({"recipe_id": "r1", "url": "http://x/", "ok": True, "count": 2})
        r2 = st.add_run({"recipe_id": "r1", "url": "http://x/", "ok": True, "count": 1})
        assert r1 and r2 > r1
        st.save_run_result(r1, "r1", [{"a": 1}, {"a": 2}], keep=5)
        st.save_run_result(r2, "r1", [{"b": 1}], keep=5)
        assert len(st.get_run_result(r1)["items"]) == 2
        runs = st.list_runs(10, recipe_id="r1")
        assert runs[0]["id"] == r2 and runs[0]["has_result"] == 1
        # 保留条数收紧后旧结果被清理
        st.save_run_result(r2, "r1", [{"b": 2}], keep=1)
        assert st.get_run_result(r1) is None
        assert st.get_run_result(r2)["items"] == [{"b": 2}]
        assert st.get_run_result(999999) is None
    finally:
        st.close()


def test_describe_recipe_changes():
    old = {"list": {"selector": ".old"}, "fields": {
        "title": {"candidates": [{"kind": "css", "selector": "h3"}]}, "x": {}}}
    new = {"list": {"selector": ".new"}, "fields": {
        "title": {"candidates": [{"kind": "css", "selector": "h2"}]}, "y": {}}}
    changes = core.describe_recipe_changes(old, new)
    assert any(c.startswith("list:") for c in changes)
    assert any("候选" in c for c in changes)
    assert any("移除字段 x" in c for c in changes)
    assert any("新增字段 y" in c for c in changes)


def test_fetch_post_body_and_redirect(monkeypatch):
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")
    calls = []

    def engine(url, headers, cookies, timeout, max_bytes=5000000,
               method="GET", body=None, content_type="json"):
        calls.append((method, body, content_type))
        return 200, '{"ok":true}', url, "application/json", {"content-type": "application/json"}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", engine)
    res = core.fetch("http://example.com/api", engine="curl_cffi",
                     method="POST", body={"page": 2}, content_type="json")
    assert res["ok"] is True and calls == [("POST", {"page": 2}, "json")]

    calls.clear()

    def redir(url, headers, cookies, timeout, max_bytes=5000000,
              method="GET", body=None, content_type="json"):
        calls.append((method, body))
        if len(calls) == 1:
            return 303, "", url, "text/html", {"location": "/next"}
        return 200, "ok", url, "text/html", {}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", redir)
    res2 = core.fetch("http://example.com/api", engine="curl_cffi",
                      method="POST", body={"a": 1})
    assert res2["ok"] is True
    assert calls[0] == ("POST", {"a": 1}) and calls[1] == ("GET", None)
    _, errs = core.validate_recipe({"url": "http://x/", "request": {"method": "PUT"}})
    assert errs and any("request.method" in e for e in errs)
    r, errs2 = core.validate_recipe({"url": "http://x/", "request": {
        "method": "POST", "body": {"page": "{page}"}}})
    assert errs2 == [] and r["request"]["method"] == "POST"
    assert r["request"]["body"] == {"page": "{page}"}
    _, errs3 = core.validate_recipe({"url": "http://x/", "request": {
        "headers": {"Cookie": "a=1"}}})
    assert errs3 and any("Cookie" in e or "cookie" in e for e in errs3)
    _, errs4 = core.validate_recipe({"url": "http://x/", "request": {
        "headers": {"X-Test": "a\nb"}}})
    assert errs4
    r2, errs5 = core.validate_recipe({"url": "http://x/", "request": {
        "headers": {"X-Api": "1"}}})
    assert errs5 == [] and r2["request"]["headers"] == {"X-Api": "1"}


def test_fetch_proxy_and_wait_selector(monkeypatch):
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")
    captured = {}

    def fake_pw(url, headers, cookies, timeout, **kw):
        captured.update(kw)
        return 200, "<html>ok</html>", url, "text/html"

    monkeypatch.setattr(wf, "_fetch_playwright", fake_pw)
    res = core.fetch("http://example.com/", engine="playwright",
                     wait_selector="#app", proxy="http://127.0.0.1:7890")
    assert res["ok"] is True
    assert captured.get("wait_selector") == "#app"
    assert captured.get("proxy") == "http://127.0.0.1:7890"

    seen = {}

    def engine(url, headers, cookies, timeout, max_bytes=5000000,
               method="GET", body=None, content_type="json", proxy=""):
        seen["proxy"] = proxy
        return 200, "ok", url, "text/html", {}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", engine)
    r = core.fetch("http://example.com/", engine="curl_cffi", proxy="http://127.0.0.1:7890")
    assert r["ok"] is True and seen["proxy"] == "http://127.0.0.1:7890"
    bad = core.fetch("http://example.com/", engine="curl_cffi",
                     proxy="socks5://127.0.0.1:1080")
    assert bad["ok"] is False and "代理" in bad["error"]
    assert core.normalize_proxy_url("http://user:pass@127.0.0.1:7890")[0]


def test_field_validation_and_quality():
    html = """<div class="list">
      <div class="item"><h3>A</h3><span class="price">99.5</span><span class="date">2026-01-02</span></div>
      <div class="item"><h3>B</h3><span class="price">bad</span><span class="date">not-date</span></div>
      <div class="item"><h3>C</h3><span class="price">120</span><span class="date">2026/03/04</span></div>
    </div>"""
    soup = core.make_soup(html)
    recipe = {"list": {"selector": ".list > div.item"}, "fields": {
        "title": {"candidates": [{"kind": "css", "selector": "h3"}],
                  "validate": {"required": True}},
        "price": {"candidates": [{"kind": "css", "selector": ".price"}],
                  "validate": {"type": "number", "min": 1, "max": 1000}},
        "date": {"candidates": [{"kind": "css", "selector": ".date"}],
                 "validate": {"type": "date", "on_fail": "clear"}},
        "code": {"candidates": [{"kind": "css", "selector": ".missing"}],
                 "validate": {"required": True, "type": "enum", "enum": ["x"],
                              "on_fail": "clear"}},
    }}
    r = core.extract_blocks(soup, recipe)
    assert r["validation"]["price"]["invalid"] == 1
    assert r["validation"]["price"]["samples"] == ["bad"]
    assert r["validation"]["date"]["invalid"] == 1
    assert r["items"][1]["date"] == ""  # on_fail=clear
    assert r["validation"]["code"]["invalid"] == 3
    assert any("price" in s and "校验" in s for s in r["quality"]["suspicious"])
    assert core.validate_field_value("abc", {"validate": {"type": "regex", "pattern": r"\d+"}})[0] is False
    assert core.validate_field_value("123", {"validate": {"type": "regex", "pattern": r"\d+"}})[0] is True
    _, errs = core.validate_recipe({"url": "http://x/", "fields": {
        "p": {"candidates": [{"kind": "css", "selector": "b"}],
              "validate": {"type": "enum", "enum": []}}}})
    assert errs and any("enum" in e for e in errs)
    rv, errs2 = core.validate_recipe({"url": "http://x/", "fields": {
        "p": {"candidates": [{"kind": "css", "selector": "b"}],
              "validate": {"type": "number", "min": 0, "max": 10, "on_fail": "clear"}}}})
    assert errs2 == [] and rv["fields"]["p"]["validate"]["type"] == "number"


def test_alert_rules():
    diff = {
        "added": [{"title": "降价手机", "price": "100"}],
        "removed": [],
        "changed": [{"key": "k", "old": {"price": "100", "views": "1"},
                     "new": {"price": "80", "views": "2"}}],
        "counts": {"added": 1, "removed": 0, "changed": 1, "unchanged": 0},
        "changed_any": True,
    }
    rules, errs = core.normalize_alert_rules({
        "min_added": 1, "min_changed": 1,
        "contains": {"field": "title", "pattern": "降价"},
        "numeric_change": {"field": "price", "min_pct": 10},
    })
    assert errs == [] and rules["min_added"] == 1
    a = core.evaluate_alert(diff, rules)
    assert a["trigger"] is True and len(a["reasons"]) >= 3
    a2 = core.evaluate_alert(diff, {"min_added": 2})
    assert a2["trigger"] is False and a2["failed"]
    assert core.evaluate_alert(diff, {"fields": ["price"]})["trigger"] is True
    a4 = core.evaluate_alert({
        "added": [], "removed": [],
        "changed": [{"key": "x", "old": {"views": "1"}, "new": {"views": "2"}}],
        "changed_any": True}, {"fields": ["price"]})
    assert a4["trigger"] is False
    _, e2 = core.normalize_alert_rules({"min_added": "x", "contains": {"pattern": ""}})
    assert len(e2) >= 2
    rv, errs2 = core.validate_recipe({"url": "http://x/", "alert": {
        "min_added": 1, "fields": ["price"]}})
    assert errs2 == [] and rv["alert"]["min_added"] == 1


def test_actions_dsl_validate_and_pass(monkeypatch):
    r, errs = core.validate_recipe({"url": "http://x/", "actions": [
        {"type": "click", "selector": "button.more"},
        {"type": "wait_selector", "selector": ".item", "timeout_ms": 2000},
        {"type": "wait_ms", "ms": 300},
        {"type": "scroll", "times": 2},
        {"type": "fill", "selector": "input", "value": "手机"},
        {"type": "select", "selector": "select", "value": "1"},
    ]})
    assert errs == [] and len(r["actions"]) == 6
    assert r["actions"][1]["timeout_ms"] == 2000 and r["actions"][3]["times"] == 2
    _, errs2 = core.validate_recipe({"url": "http://x/", "actions": [
        {"type": "eval", "code": "alert(1)"}, {"type": "click"}]})
    assert len(errs2) >= 2
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")
    captured = {}

    def fake_pw(url, headers, cookies, timeout, **kw):
        captured.update(kw)
        return 200, "<html>ok</html>", url, "text/html"

    monkeypatch.setattr(wf, "_fetch_playwright", fake_pw)
    res = core.fetch("http://example.com/", engine="playwright", actions=r["actions"])
    assert res["ok"] is True and captured.get("actions") == r["actions"]


def test_cookie_netscape_and_expiries(tmp_path):
    ns = ("# Netscape HTTP Cookie File\n"
          ".example.com\tTRUE\t/\tFALSE\t1800000000\tsid\tabc\n"
          "#HttpOnly_.example.com\tTRUE\t/\tTRUE\t1900000000\ttok\txyz\n")
    assert core.normalize_cookies(ns) == {"sid": "abc", "tok": "xyz"}
    exp = core.cookie_expiries(ns)
    assert exp["sid"] == 1800000000.0 and exp["tok"] == 1900000000.0
    arr = [{"name": "sid", "value": "abc", "expirationDate": 1800000000},
           {"name": "tok", "value": "x", "expirationDate": 1900000000000}]
    assert core.normalize_cookies(arr) == {"sid": "abc", "tok": "x"}
    ex2 = core.cookie_expiries(arr)
    assert ex2["sid"] == 1800000000.0 and ex2["tok"] == 1900000000.0
    st = core.AuthStore(str(tmp_path))
    st.save("demo", cookies={"sid": "abc"}, domains="example.com",
            cookie_expiry={"sid": 1000000000})
    p = st.list_profiles()[0]
    assert p["expires_at"] == 1000000000.0 and p["expired_cookies"] == 1


def test_diagnostics_and_quality_history(tmp_path):
    soup = core.make_soup(SAMPLE_HTML)
    recipe = {"list": {"selector": ".list > div.item"}, "fields": {
        "title": {"candidates": [{"kind": "css", "selector": ".gone", "attr": "text"},
                                 {"kind": "css", "selector": "h3", "attr": "text"}]},
        "price": {"candidates": [{"kind": "anchor", "text": "价格", "pick": "next"}]}}}
    r = core.extract_blocks(soup, recipe)
    diag = r["diagnostics"]
    assert diag["title"]["1"]["hits"] == 3 and diag["title"]["1"]["hit_rate"] == 1.0
    assert "商品甲" in diag["title"]["1"]["samples"]
    st = core.RecipeStore(str(tmp_path))
    try:
        st.add_quality_history("r1", {"rows": 3, "score": 0.9}, keep=2)
        st.add_quality_history("r1", {"rows": 3, "score": 0.8}, keep=2)
        st.add_quality_history("r1", {"rows": 3, "score": 0.7}, keep=2)
        hist = st.list_quality_history("r1", 10)
        assert len(hist) == 2 and hist[0]["score"] == 0.7 and hist[1]["score"] == 0.8
        st.save_quality("r1", {"rows": 3, "score": 0.9})
        assert st.get_quality("r1")["score"] == 0.9
    finally:
        st.close()


def test_url_guard_blocks_ssrf(monkeypatch):
    called = []

    def fake_engine(url, headers, cookies, timeout, max_bytes=5000000):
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
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")
    calls = []

    def engine(url, headers, cookies, timeout, max_bytes=5000000):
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

    def engine(url, headers, cookies, timeout, max_bytes=5000000):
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
        assert st.stats()["schema_version"] >= 4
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
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")
    calls = []

    def bad(url, headers, cookies, timeout, max_bytes=5000000):
        calls.append("curl_cffi")
        raise RuntimeError("boom")

    def good(url, headers, cookies, timeout, max_bytes=5000000):
        calls.append("httpx")
        return 200, "<html><title>ok</title></html>", url, "text/html", {}

    monkeypatch.setitem(core._ENGINES, "curl_cffi", bad)
    monkeypatch.setitem(core._ENGINES, "httpx", good)
    res = core.fetch("http://example.com/", timeout=1)
    assert res["ok"] is True and res["engine"] == "httpx"
    assert calls == ["curl_cffi", "httpx"]
    assert core.page_title(res["html"]) == "ok"


def test_blocked_engine_falls_through(monkeypatch):
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")
    calls = []

    def blocked(url, headers, cookies, timeout, max_bytes=5000000):
        calls.append("curl_cffi")
        return 403, "<html>forbidden</html>", url, "text/html", {}

    def good(url, headers, cookies, timeout, max_bytes=5000000):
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
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")
    shell = '<html><body><div id="app"></div><script src="app.js"></script></body></html>'
    calls = []

    def http_engine(url, headers, cookies, timeout, max_bytes=5000000):
        calls.append("http")
        return 200, shell, url, "text/html", {}

    def fake_pw(url, headers, cookies, timeout, wait_ms=1800, session=None, guard=None):
        calls.append("pw")
        return 200, "<html><title>渲染后</title><body>完整正文 " + "内容" * 80 + "</body></html>", url, "text/html"

    monkeypatch.setitem(core._ENGINES, "curl_cffi", http_engine)
    monkeypatch.setattr(wf, "_fetch_playwright", fake_pw)
    res = core.fetch("http://example.com/", timeout=1, render_fallback=True)
    assert res["engine"] == "playwright" and res["rendered_from"] == "curl_cffi"
    assert core.page_title(res["html"]) == "渲染后"
    assert calls == ["http", "pw"]


def test_playwright_engine_explicit(monkeypatch):
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")

    def fake_pw(url, headers, cookies, timeout, wait_ms=1800, session=None, guard=None):
        return 200, "<html><title>PW</title></html>", url, "text/html"

    monkeypatch.setattr(wf, "_fetch_playwright", fake_pw)
    res = core.fetch("http://example.com/", engine="playwright", timeout=1)
    assert res["ok"] is True and res["engine"] == "playwright"
    assert core.page_title(res["html"]) == "PW"


def test_fetch_304_keeps_etag_headers(monkeypatch):
    monkeypatch.setattr(wf, "check_url", lambda url, allow_private=False: "")

    def engine(url, headers, cookies, timeout, max_bytes=5000000):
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
