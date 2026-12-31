# -*- coding: utf-8 -*-
"""织网者动作层测试：假 ctx + 打桩 fetch（不联网、不依赖宿主协议循环）。"""
from __future__ import annotations

import json
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PLUGIN_DIR = os.path.dirname(_HERE)


def _find_host(start):
    cur = os.path.abspath(start)
    for _ in range(6):
        if os.path.isfile(os.path.join(cur, "whale_plugin.py")):
            return cur
        cur = os.path.dirname(cur)
    return os.path.abspath(os.path.join(start, "..", "..", ".."))


_HOST_DIR = _find_host(_PLUGIN_DIR)
for _p in (_PLUGIN_DIR, _HOST_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import main as M  # noqa: E402
import weaver_core as core  # noqa: E402

SAMPLE = """<html><head><title>列表</title></head><body>
<div class="list">
  <div class="item"><h3>甲</h3><a href="/1">看</a><span>价格</span><b>10</b></div>
  <div class="item"><h3>乙</h3><a href="/2">看</a><span>价格</span><b>20</b></div>
  <div class="item"><h3>丙</h3><a href="/3">看</a><span>价格</span><b>30</b></div>
</div></body></html>"""

EMPTY = "<html><head><title>空</title></head><body><div id=\"app\"></div></body></html>"


class FakeJob:
    def __init__(self):
        self.id = "fake-job"
        self.updates = []

    def update(self, **kw):
        self.updates.append(kw)

    def check_cancelled(self):
        return None


class FakeCtx:
    plugin_id = "weaver"

    def __init__(self, data_dir):
        self.data_dir = str(data_dir)
        self.config = {
            "engine": "auto", "timeout_s": 5, "default_auth": "", "polite_delay_ms": 0,
            "render_fallback": False, "render_wait_ms": 100, "llm_fallback": True,
            "monitor_max_pages": 5, "monitor_budget_s": 90, "max_pages": 50,
            "allow_private_hosts": False, "respect_robots": False, "max_items": 500,
        }
        self.last_job = None
        self.ai_reply = '{"items":[]}'
        self.notifications = []
        self.ui_events = []

    def cfg(self, k, default=None):
        return self.config.get(k, default)

    def log(self, *a, **k):
        return None

    def ai_complete(self, prompt, **kwargs):
        return self.ai_reply

    def notify(self, text, title=""):
        self.notifications.append((title, str(text)))
        return True

    def ui_emit(self, event, data=None):
        self.ui_events.append((str(event), dict(data or {})))
        return True

    def start_job(self, kind, fn, meta=None, resume_action=None):
        job = FakeJob()
        job.kind = kind
        job.meta = meta
        job.resume_action = resume_action
        job.result = fn(job)
        self.last_job = job
        return job


@pytest.fixture()
def ctx(tmp_path):
    return FakeCtx(tmp_path)


def _fetch_result(url, html=SAMPLE, engine="curl_cffi", status=200, blocked=False,
                  etag="", last_modified=""):
    ok = 200 <= status < 400 and not blocked
    return {"ok": ok, "status": status, "url": url, "request_url": url,
            "engine": engine, "elapsed_ms": 1, "bytes": len(html), "content_type": "text/html",
            "html": html, "blocked": blocked, "block_reason": "风控" if blocked else "",
            "error": "风控" if blocked else ("" if ok else f"HTTP {status}"),
            "etag": etag, "last_modified": last_modified}


@pytest.fixture()
def fake_fetch(monkeypatch):
    def _fetch(url, *, headers=None, cookies=None, timeout=20.0, engine="auto", retry=1,
               render_fallback=False, render_wait_ms=1800, **kw):
        return _fetch_result(url)

    monkeypatch.setattr(core, "fetch", _fetch)
    return _fetch


def test_overview_empty(ctx):
    r = M.action_overview(ctx, {})
    assert r["ok"] is True and r["tasks"]["recipes"] == 0 and r["profiles"] == []


def test_recipe_crud(ctx):
    r = M.action_recipe_save(ctx, {"name": "demo", "url": "http://x/", "fields": core.default_fields()})
    assert r["ok"] is True and r["id"]
    assert M.action_recipe_list(ctx, {})["recipes"][0]["name"] == "demo"
    assert M.action_recipe_get(ctx, {"id": r["id"]})["recipe"]["url"] == "http://x/"
    assert M.action_recipe_delete(ctx, {"id": r["id"]})["deleted"] is True
    assert M.action_recipe_save(ctx, {})["ok"] is False


def test_recipe_export_import(ctx):
    saved = M.action_recipe_save(ctx, {"name": "demo", "url": "http://x/",
                                      "fields": core.default_fields()})
    exp = M.action_recipe_export(ctx, {})
    assert exp["ok"] is True and len(exp["recipes"]) == 1 and exp["recipes"][0]["id"] == saved["id"]
    imp = M.action_recipe_import(ctx, {"recipes": exp["recipes"]})
    assert imp["ok"] is True and imp["count"] == 1 and imp["ids"][0] != saved["id"]
    assert len(M.action_recipe_list(ctx, {})["recipes"]) == 2


def test_recipe_validation(ctx):
    bad = M.action_recipe_save(ctx, {"name": "bad", "url": "file:///C:/x"})
    assert bad["ok"] is False and "http" in bad["error"]
    bad2 = M.action_recipe_save(ctx, {"name": "bad2", "url": "http://x/", "fields": {
        "t": {"candidates": [{"kind": "evil", "selector": "a"}]}}})
    assert bad2["ok"] is False and bad2.get("errors")
    good = M.action_recipe_save(ctx, {"name": "ok", "url": "http://x/", "list": "div.item",
                                      "fields": {"t": "h3"}})
    assert good["ok"] is True and good["recipe"]["list"]["selector"] == "div.item"
    imp = M.action_recipe_import(ctx, {"recipes": [
        {"url": "javascript:alert(1)"},
        {"url": "http://y/", "fields": {"t": "h3"}},
    ]})
    assert imp["ok"] is True and imp["count"] == 1 and imp["skipped"] == 1 and imp["errors"]


def test_auth_actions(ctx, fake_fetch):
    r = M.action_auth_save(ctx, {"name": "shop", "cookies": "sid=abc; x=1", "domains": "x",
                                 "headers": '{"Referer":"http://x"}'})
    assert r["ok"] is True and r["profile"]["cookies"] == 2 and r["profile"]["domains"] == ["x"]
    lst = M.action_auth_list(ctx, {})
    assert lst["profiles"][0]["name"] == "shop" and "abc" not in str(lst)
    v = M.action_auth_verify(ctx, {"name": "shop", "url": "http://x/"})
    assert v["ok"] is True and v["cookie_count"] == 2
    assert M.action_auth_delete(ctx, {"name": "shop"})["deleted"] is True
    assert M.action_auth_save(ctx, {"cookies": "a=1"})["ok"] is False


def test_auth_domain_binding(ctx, fake_fetch):
    M.action_auth_save(ctx, {"name": "shop", "cookies": "sid=abc", "domains": "allowed.com"})
    bad = M.capability_fetch(ctx, {"url": "http://evil.com/", "auth": "shop"})
    assert bad["ok"] is False and "未授权" in bad["error"]
    good = M.capability_fetch(ctx, {"url": "http://allowed.com/", "auth": "shop"})
    assert good["ok"] is True
    verify_bad = M.action_auth_verify(ctx, {"name": "shop", "url": "http://evil.com/"})
    assert verify_bad["ok"] is False
    M.action_auth_save(ctx, {"name": "unbound", "cookies": "sid=abc"})
    unbound = M.capability_fetch(ctx, {"url": "http://allowed.com/", "auth": "unbound"})
    assert unbound["ok"] is False and "未绑定域名" in unbound["error"]


def test_discover_and_extract(ctx, fake_fetch):
    d = M.action_discover(ctx, {"url": "http://x/"})
    assert d["ok"] is True and d["count"] == 3
    assert d["list"]["selector"] and d["preview"][0]["title"] == "甲"
    draft = d["recipe_draft"]
    draft["fields"]["price"] = {"type": "text", "candidates": [{"kind": "anchor", "text": "价格", "pick": "next"}]}
    saved = M.action_recipe_save(ctx, {"recipe": draft, "name": "demo"})
    e = M.action_extract(ctx, {"recipe_id": saved["id"]})
    assert e["ok"] is True and e["count"] == 3
    assert [it["price"] for it in e["items"]] == ["10", "20", "30"]


def test_extract_heals_recipe(ctx, fake_fetch):
    draft = {"name": "heal", "url": "http://x/", "list": {"selector": "div.nope"},
             "fields": {"title": {"type": "text", "candidates": [
                 {"kind": "css", "selector": ".gone", "attr": "text"},
                 {"kind": "css", "selector": "h3", "attr": "text"}]}}}
    saved = M.action_recipe_save(ctx, {"recipe": draft})
    e = M.action_extract(ctx, {"recipe_id": saved["id"]})
    assert e["ok"] is True and e["count"] == 3 and e["healed"]
    again = M.action_recipe_get(ctx, {"id": saved["id"]})["recipe"]
    assert again["fields"]["title"]["candidates"][0]["selector"] == "h3"
    assert again["list"]["selector"] != "div.nope"
    hist = M.action_recipe_history(ctx, {"id": saved["id"]})
    assert hist["ok"] is True and len(hist["revisions"]) == 1
    rev_id = hist["revisions"][0]["id"]
    rev = M.action_recipe_revision(ctx, {"id": saved["id"], "revision_id": rev_id})
    assert rev["ok"] is True and rev["revision"]["recipe"]["list"]["selector"] == "div.nope"
    d = M.action_recipe_diff(ctx, {"id": saved["id"], "revision_id": rev_id})
    assert d["ok"] is True and d["changed"] is True
    assert any(c.startswith("list:") for c in d["changes"])
    rb = M.action_recipe_rollback(ctx, {"id": saved["id"]})
    assert rb["ok"] is True and rb["recipe"]["list"]["selector"] == "div.nope"
    assert rb["recipe"]["fields"]["title"]["candidates"][0]["selector"] == ".gone"


def test_run_paginates_and_dedup(ctx, fake_fetch):
    draft = {"name": "run", "url": "http://x/?page={page}", "pages": "1-2",
             "fields": core.default_fields()}
    saved = M.action_recipe_save(ctx, {"recipe": draft})
    r = M.action_run(ctx, {"recipe_id": saved["id"], "pages": "1-2"})
    assert r["ok"] is True and r["job_id"] == "fake-job" and r.get("async") is True
    # FakeCtx.start_job 会同步执行 work，结果在 last_job.result 里
    res = ctx.last_job.result
    assert res["ok"] is True
    assert res["pages"] == 2
    assert res["count"] == 3          # 两页内容相同 → 去重后 3 条
    assert [it["title"] for it in res["items"]] == ["甲", "乙", "丙"]


def test_run_caps_pages(ctx, fake_fetch):
    ctx.config["max_pages"] = 2
    draft = {"name": "run", "url": "http://x/?page={page}", "fields": core.default_fields()}
    saved = M.action_recipe_save(ctx, {"recipe": draft})
    M.action_run(ctx, {"recipe_id": saved["id"], "pages": "1-5"})
    res = ctx.last_job.result
    assert res["pages"] == 2 and res["notes"]


def test_capabilities(ctx, fake_fetch):
    f = M.capability_fetch(ctx, {"url": "http://x/", "max_chars": 50})
    assert f["ok"] is True and f["title"] == "列表" and len(f["text"]) <= 50 and f["truncated"] is False
    r = M.capability_run(ctx, {"url": "http://x/"})
    assert r["ok"] is True and r["count"] == 3
    assert M.capability_login(ctx, {"op": "list"})["ok"] is True
    assert M.capability_login(ctx, {"op": "nope"})["ok"] is False


def test_capability_fetch_clamps_max_chars(ctx, monkeypatch):
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, SAMPLE))
    r = M.capability_fetch(ctx, {"url": "http://x/", "max_chars": -5})
    assert r["ok"] is True and len(r["text"]) <= 20000


def test_capability_run_uses_first_page(ctx, monkeypatch):
    seen = []

    def fetch(url, **kw):
        seen.append(url)
        return _fetch_result(url, SAMPLE)

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "p", "url": "http://x/list?page={page}", "fields": core.default_fields()}})
    r = M.capability_run(ctx, {"recipe_id": saved["id"], "pages": "2-3"})
    assert r["ok"] is True and r["page"] == 2
    assert seen and seen[0] == "http://x/list?page=2"


def test_blocked_result_is_failure(ctx, monkeypatch):
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, "<html>请完成验证</html>", status=200, blocked=True))
    r = M.capability_fetch(ctx, {"url": "http://x/"})
    assert r["ok"] is False and r["blocked"] is True and r["block_reason"]
    e = M.action_extract(ctx, {"url": "http://x/"})
    assert e["ok"] is False and e["blocked"] is True


def test_monitor_snapshot_diff(ctx, monkeypatch):
    draft = {"name": "mon", "url": "http://x/", "fields": core.default_fields()}
    saved = M.action_recipe_save(ctx, {"recipe": draft})
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, SAMPLE))
    first = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert first["ok"] is True and first["first_run"] is True
    assert first["counts"]["added"] == 3 and first["changed"] is True

    new_html = (SAMPLE.replace(">甲<", ">甲改<")
                .replace(">丙<", ">丁<").replace('href="/3"', 'href="/4"')
                .replace("<b>30</b>", "<b>40</b>"))
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, new_html))
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["ok"] is True and second["first_run"] is False and second["changed"] is True
    assert second["counts"]["added"] == 1 and second["counts"]["removed"] == 1
    assert second["counts"]["changed"] == 1


def test_monitor_empty_does_not_overwrite_snapshot(ctx, monkeypatch):
    draft = {"name": "mon", "url": "http://x/", "fields": core.default_fields()}
    saved = M.action_recipe_save(ctx, {"recipe": draft})
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, EMPTY))
    r = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert r["ok"] is False and r["degraded"] is True and r["warnings"]
    st = M._store(ctx)
    assert st.get_snapshot(saved["id"]) is None

    st.save_snapshot(saved["id"], [{"title": "A", "link": "http://x/1"},
                                   {"title": "B", "link": "http://x/2"}])
    r2 = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert r2["ok"] is False and r2["degraded"] is True
    assert r2["removed"] == [] and r2["changed"] is False
    snap = st.get_snapshot(saved["id"])
    assert snap and len(snap["items"]) == 2  # 基线未被空结果覆盖


def test_monitor_conditional_304(ctx, monkeypatch):
    draft = {"name": "mon", "url": "http://x/", "fields": core.default_fields()}
    saved = M.action_recipe_save(ctx, {"recipe": draft})
    seen_headers = []

    def fetch(url, *, headers=None, **kw):
        seen_headers.append(dict(headers or {}))
        if len(seen_headers) == 1:
            return _fetch_result(url, SAMPLE, etag="e1", last_modified="lm1")
        return _fetch_result(url, "", status=304, etag="e1", last_modified="lm1")

    monkeypatch.setattr(core, "fetch", fetch)
    first = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert first["ok"] is True and first["count"] == 3
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["ok"] is True and second["not_modified"] is True and second["changed"] is False
    assert seen_headers[1].get("If-None-Match") == "e1"
    assert seen_headers[1].get("If-Modified-Since") == "lm1"


def test_discover_json_and_extract(ctx, monkeypatch):
    payload = {"data": {"items": [
        {"name": "甲", "url": "/a", "price": 1},
        {"name": "乙", "url": "/b", "price": 2},
        {"name": "丙", "url": "/c", "price": 3},
    ]}}
    rows = payload["data"]["items"]
    cand = {"url": "http://x/api/list", "method": "GET", "status": 200,
            "path": "data.items", "count": 3, "score": 50, "rows": rows,
            "fields": core.infer_json_fields(rows)}
    monkeypatch.setattr(core, "capture_json_responses", lambda url, **kw: [cand])
    d = M.action_discover_json(ctx, {"url": "http://x/"})
    assert d["ok"] is True and d["recipe_draft"]["source"] == "json_api"
    assert d["count_items"] == 3 and d["preview"][0]["title"] == "甲"
    draft = dict(d["recipe_draft"])
    draft["name"] = "api"
    saved = M.action_recipe_save(ctx, {"recipe": draft})
    assert saved["ok"] is True
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, json.dumps(payload)))
    r = M.action_extract(ctx, {"recipe_id": saved["id"]})
    assert r["ok"] is True and r["count"] == 3 and r["items"][1]["title"] == "乙"
    cap = M.capability_run(ctx, {"recipe_id": saved["id"]})
    assert cap["ok"] is True and cap["count"] == 3


def test_json_parse_error_warning(ctx, monkeypatch):
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "api", "url": "http://x/api", "source": "json_api",
        "json": {"path": "data"}, "fields": {"t": "name"}}})
    assert saved["ok"] is True
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, "not-json"))
    r = M.action_extract(ctx, {"recipe_id": saved["id"]})
    assert r["ok"] is True and r["count"] == 0 and "不是合法 JSON" in r.get("warning", "")


def _list_html(rows, next_href="", extra=""):
    items = "".join(
        '<div class="item"><h3>%s</h3><a href="%s">看</a><span class="desc">详情描述内容</span>%s</div>'
        % (t, link, extra) for t, link in rows)
    nxt = ('<a rel="next" href="%s">下一页</a>' % next_href) if next_href else ""
    return '<html><body><div class="list">%s</div>%s</body></html>' % (items, nxt)


def test_run_next_pagination(ctx, monkeypatch):
    pages = {
        "http://x/p1": _list_html([("甲", "/p1/1"), ("乙", "/p1/2"), ("丙", "/p1/3")],
                                  next_href="/p2"),
        "http://x/p2": _list_html([("丁", "/p2/1"), ("戊", "/p2/2"), ("己", "/p2/3")]),
    }
    seen = []

    def fetch(url, **kw):
        seen.append(url)
        return _fetch_result(url, pages.get(url, EMPTY))

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "next", "url": "http://x/p1", "pagination": {"mode": "next"},
        "fields": core.default_fields()}})
    M.action_run(ctx, {"recipe_id": saved["id"]})
    res = ctx.last_job.result
    assert res["ok"] is True and res["count"] == 6 and res["pages"] == 2 and res["mode"] == "next"
    assert seen == ["http://x/p1", "http://x/p2"]


def test_run_cursor_pagination_json(ctx, monkeypatch):
    payloads = {
        "http://x/api?cursor=": {"items": [{"name": "甲"}, {"name": "乙"}],
                                 "next": "c2", "has_more": True},
        "http://x/api?cursor=c2": {"items": [{"name": "丙"}], "next": "", "has_more": False},
    }
    seen = []

    def fetch(url, **kw):
        seen.append(url)
        return _fetch_result(url, json.dumps(payloads[url]))

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "cursor", "url": "http://x/api?cursor={cursor}", "source": "json_api",
        "json": {"path": "items"}, "fields": {"title": "name"},
        "pagination": {"mode": "cursor", "cursor_path": "next", "has_more_path": "has_more"}}})
    assert saved["ok"] is True
    M.action_run(ctx, {"recipe_id": saved["id"]})
    res = ctx.last_job.result
    assert res["ok"] is True and res["count"] == 3 and res["pages"] == 2 and res["mode"] == "cursor"
    assert seen == ["http://x/api?cursor=", "http://x/api?cursor=c2"]


def test_run_concurrency_and_resume(ctx, monkeypatch):
    ctx.config["run_concurrency"] = 2
    htmls = {
        "http://x/list?page=1": _list_html([("甲", "/1/1"), ("乙", "/1/2"), ("丙", "/1/3")]),
        "http://x/list?page=2": _list_html([("丁", "/2/1"), ("戊", "/2/2"), ("己", "/2/3")]),
    }
    calls = []
    fail_p2 = {"flag": True}

    def fetch(url, **kw):
        calls.append(url)
        if "page=2" in url and fail_p2["flag"]:
            return _fetch_result(url, "", status=500)
        return _fetch_result(url, htmls[url])

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "r", "url": "http://x/list?page={page}", "pages": "1-2",
        "fields": core.default_fields()}})
    M.action_run(ctx, {"recipe_id": saved["id"], "pages": "1-2"})
    res1 = ctx.last_job.result
    assert res1["count"] == 3 and res1["errors"] and res1["checkpoint_saved"] is True

    fail_p2["flag"] = False
    calls.clear()
    M.action_run(ctx, {"recipe_id": saved["id"], "pages": "1-2", "resume": True})
    res2 = ctx.last_job.result
    assert res2["resumed"] is True and res2["count"] == 6 and res2["pages"] == 2
    assert calls == ["http://x/list?page=2"]


def test_monitor_multipage_conditional(ctx, monkeypatch):
    calls = []
    stale = {"on": False}

    def fetch(url, *, headers=None, **kw):
        page = 1 if "page=1" in url else 2
        calls.append((page, dict(headers or {})))
        if stale["on"]:
            return _fetch_result(url, "", status=304, etag="e%d" % page,
                                 last_modified="lm%d" % page)
        html = _list_html([("P%d-%d" % (page, i), "/%d/%d" % (page, i)) for i in range(1, 4)])
        return _fetch_result(url, html, etag="e%d" % page, last_modified="lm%d" % page)

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "mp", "url": "http://x/?page={page}", "pages": "1-2",
        "fields": core.default_fields()}})
    first = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert first["ok"] is True and first["first_run"] is True and first["count"] == 6
    stale["on"] = True
    calls.clear()
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["ok"] is True and second["not_modified"] is True
    assert second["changed"] is False and second["count"] == 6
    assert [c[0] for c in calls] == [1, 2]
    assert calls[0][1].get("If-None-Match") == "e1"
    assert calls[1][1].get("If-None-Match") == "e2"


def test_monitor_ignore_fields(ctx, monkeypatch):
    def html(views):
        return ('<html><body><div class="list">' + "".join(
            '<div class="item"><h3>T%d</h3><a href="/%d">看</a><span class="views">%s</span></div>'
            % (i, i, views) for i in range(1, 4)) + "</div></body></html>")

    fields = {
        "title": {"candidates": [{"kind": "css", "selector": "h3"}]},
        "link": {"type": "url", "candidates": [{"kind": "css", "selector": "a", "attr": "href"}]},
        "views": {"candidates": [{"kind": "css", "selector": ".views"}]},
    }
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "ign", "url": "http://x/", "fields": fields, "ignore_fields": ["views"]}})
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, html("10")))
    first = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert first["ok"] is True and first["count"] == 3
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, html("99")))
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["ok"] is True and second["changed"] is False
    assert second["counts"]["changed"] == 0


def test_discover_suggests_next_pagination(ctx, monkeypatch):
    html = _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")], next_href="/p2")
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, html))
    d = M.action_discover(ctx, {"url": "http://x/p1"})
    assert d["ok"] is True and d["pagination"] == {"mode": "next"}
    assert d["recipe_draft"]["pagination"] == {"mode": "next"}


def test_discover_table_and_verify_pages(ctx, monkeypatch):
    table_html = """<html><body><table id="t">
    <thead><tr><th>名称</th><th>价格</th><th>链接</th></tr></thead>
    <tbody>
      <tr><td>A</td><td>1</td><td><a href="/a">看</a></td></tr>
      <tr><td>B</td><td>2</td><td><a href="/b">看</a></td></tr>
      <tr><td>C</td><td>3</td><td><a href="/c">看</a></td></tr>
    </tbody></table></body></html>"""
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, table_html))
    d = M.action_discover(ctx, {"url": "http://x/"})
    assert d["ok"] is True and d["table"] is True
    assert d["list"]["selector"] == "#t > tbody > tr" and d["count"] == 3
    assert "名称" in d["fields"] and d["preview"][0]["名称"] == "A"

    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, table_html))
    d2 = M.action_discover(ctx, {"url": "http://x/list?page={page}", "verify_pages": True})
    assert d2["cross_page"]["checked"] is True and d2["cross_page"]["ok"] is True


def test_discover_verify_next_and_llm_suggest(ctx, monkeypatch):
    page1 = _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")], next_href="/p2")
    page2 = _list_html([("丁", "/4"), ("戊", "/5"), ("己", "/6")])
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        return _fetch_result(url, page2 if url.endswith("/p2") else page1)

    monkeypatch.setattr(core, "fetch", fetch)
    d = M.action_discover(ctx, {"url": "http://x/p1", "verify_pages": True})
    assert d["ok"] is True and d["cross_page"]["checked"] is True
    assert d["cross_page"]["ok"] is True and calls == ["http://x/p1", "http://x/p2"]

    ctx.ai_reply = json.dumps({"fields": {"title": {"candidates": [
        {"kind": "css", "selector": ".nope", "attr": "text"},
        {"kind": "css", "selector": "h3", "attr": "text"},
    ]}}})
    d2 = M.action_discover(ctx, {"url": "http://x/p1", "llm_suggest": True})
    assert d2["ok"] is True and d2.get("llm_suggest")
    assert d2["llm_suggest"]["title"]["accepted"] == 1
    assert d2["llm_suggest"]["title"]["rejected"] == 1
    sels = [c.get("selector") for c in d2["fields"]["title"]["candidates"]]
    assert "h3" in sels and ".nope" not in sels


def test_quality_guard_and_auto_rollback(ctx, monkeypatch):
    good = _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")],
                      extra='<span class="price">10</span>')
    bad = _list_html([("同一个", "/x"), ("同一个", "/x"), ("同一个", "/x")])
    recipe = {"name": "q", "url": "http://x/?page={page}", "pages": "1-2",
              "fields": {
                  "title": {"candidates": [{"kind": "css", "selector": "h3.foo", "attr": "text"},
                                           {"kind": "css", "selector": "h3", "attr": "text"}]},
                  "link": {"type": "url", "candidates": [
                      {"kind": "css", "selector": "a", "attr": "href"}]},
                  "price": {"candidates": [{"kind": "css", "selector": ".price", "attr": "text"}]},
              }}
    good = good.replace("<h3>", '<h3 class="foo">')
    good = good.replace('href="/1"', 'href="http://x/1"').replace(
        'href="/2"', 'href="http://x/2"').replace('href="/3"', 'href="http://x/3"')
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, good))
    saved = M.action_recipe_save(ctx, {"recipe": recipe})
    r1 = M.action_extract(ctx, {"recipe_id": saved["id"]})
    assert r1["ok"] is True and r1["quality"]["score"] > 0.7

    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, bad))
    r2 = M.action_extract(ctx, {"recipe_id": saved["id"]})
    assert r2["ok"] is True and r2["healed"] and r2["rollback_suggested"] is True
    got = M.action_recipe_get(ctx, {"id": saved["id"]})["recipe"]
    assert got["fields"]["title"]["candidates"][0]["selector"] == "h3"

    ctx.config["auto_rollback"] = True
    saved2 = M.action_recipe_save(ctx, {"recipe": dict(recipe, name="q2")})
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, good))
    assert M.action_extract(ctx, {"recipe_id": saved2["id"]})["ok"] is True
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, bad))
    r3 = M.action_extract(ctx, {"recipe_id": saved2["id"]})
    assert r3["ok"] is True and r3["rolled_back"] is True and r3["healed"] == []
    got2 = M.action_recipe_get(ctx, {"id": saved2["id"]})["recipe"]
    assert got2["fields"]["title"]["candidates"][0]["selector"] == "h3.foo"


def test_auth_audit_and_overview(ctx, fake_fetch):
    r = M.action_auth_save(ctx, {"name": "shop", "cookies": "sid=secret", "domains": "x"})
    assert r["ok"] is True
    assert M.capability_fetch(ctx, {"url": "http://x/", "auth": "shop"})["ok"] is True
    assert M.capability_fetch(ctx, {"url": "http://evil.com/", "auth": "shop"})["ok"] is False
    audit = M.action_auth_audit(ctx, {"limit": 10})
    assert audit["ok"] is True
    actions = [a["action"] for a in audit["audit"]]
    assert "save" in actions and "use" in actions and "deny" in actions
    assert any(a["action"] == "deny" and a["host"] == "evil.com" for a in audit["audit"])
    ov = M.action_overview(ctx, {})
    assert "recent_auth_audit" in ov and "auth_encrypted" in ov


def test_run_history_and_result(ctx, monkeypatch):
    html = _list_html([("甲", "/1/1"), ("乙", "/1/2"), ("丙", "/1/3")])
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, html))
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "hist", "url": "http://x/", "fields": core.default_fields()}})
    M.action_run(ctx, {"recipe_id": saved["id"]})
    res = ctx.last_job.result
    assert res["run_id"]
    hist = M.action_run_history(ctx, {"recipe_id": saved["id"]})
    assert hist["ok"] is True and hist["runs"]
    assert hist["runs"][0]["id"] == res["run_id"] and hist["runs"][0]["has_result"] == 1
    rr = M.action_run_result(ctx, {"run_id": res["run_id"]})
    assert rr["ok"] is True and rr["count"] == 3 and rr["items"][0]["title"] == "甲"
    assert M.action_run_result(ctx, {"run_id": 999999})["ok"] is False
    d = M.action_run_delete(ctx, {"run_id": res["run_id"]})
    assert d["ok"] is True and d["deleted"] is True
    assert M.action_run_history(ctx, {"recipe_id": saved["id"]})["runs"] == []
    assert M.action_run_result(ctx, {"run_id": res["run_id"]})["ok"] is False


def test_proxy_and_wait_selector_config(ctx, monkeypatch):
    ctx.config["proxy_url"] = "http://127.0.0.1:7890"
    ctx.config["render_wait_selector"] = "#app"
    seen = []

    def fetch(url, **kw):
        seen.append(dict(kw))
        return _fetch_result(url, SAMPLE)

    monkeypatch.setattr(core, "fetch", fetch)
    assert M.capability_fetch(ctx, {"url": "http://x/"})["ok"] is True
    assert seen[-1].get("proxy") == "http://127.0.0.1:7890"
    assert seen[-1].get("wait_selector") == "#app"
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "w", "url": "http://x/", "render_wait_selector": "#list",
        "fields": core.default_fields()}})
    assert saved["ok"] is True
    assert M.action_extract(ctx, {"recipe_id": saved["id"]})["ok"] is True
    assert seen[-1].get("proxy") == "http://127.0.0.1:7890"
    assert seen[-1].get("wait_selector") == "#list"


def test_json_api_post_pagination_body(ctx, monkeypatch):
    seen = []

    def fetch(url, **kw):
        seen.append((url, kw.get("method"), kw.get("body")))
        page = int((kw.get("body") or {}).get("page", 1))
        payload = {"items": [{"name": "P%d" % page}]}
        return _fetch_result(url, json.dumps(payload))

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "post", "url": "http://x/api", "source": "json_api",
        "json": {"path": "items"}, "pages": "1-2",
        "request": {"method": "POST", "content_type": "json",
                    "body": {"page": "{page}", "size": 10}},
        "fields": {"title": "name"}}})
    assert saved["ok"] is True
    M.action_run(ctx, {"recipe_id": saved["id"], "pages": "1-2"})
    res = ctx.last_job.result
    assert res["ok"] is True and res["count"] == 2
    assert [(m, b) for _u, m, b in seen] == [
        ("POST", {"page": 1, "size": 10}), ("POST", {"page": 2, "size": 10})]
    assert all(u == "http://x/api" for u, _m, _b in seen)


def test_monitor_next_conditional(ctx, monkeypatch):
    p1 = _list_html([("甲", "/1/1"), ("乙", "/1/2"), ("丙", "/1/3")], next_href="/p2")
    p2 = _list_html([("丁", "/2/1"), ("戊", "/2/2"), ("己", "/2/3")])
    stale = {"on": False}
    calls = []

    def fetch(url, *, headers=None, **kw):
        page = 1 if url.endswith("/p1") else 2
        calls.append((page, dict(headers or {})))
        if stale["on"]:
            return _fetch_result(url, "", status=304, etag="e%d" % page)
        return _fetch_result(url, p1 if page == 1 else p2, etag="e%d" % page)

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "nx", "url": "http://x/p1", "pagination": {"mode": "next"},
        "fields": core.default_fields()}})
    first = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert first["ok"] is True and first["first_run"] is True and first["count"] == 6
    stale["on"] = True
    calls.clear()
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["ok"] is True and second["not_modified"] is True
    assert second["changed"] is False and second["count"] == 6
    assert [c[0] for c in calls] == [1, 2]
    assert calls[0][1].get("If-None-Match") == "e1"
    assert calls[1][1].get("If-None-Match") == "e2"


def test_monitor_cursor_conditional(ctx, monkeypatch):
    payloads = {
        "http://x/api?cursor=": {"items": [{"name": "甲"}, {"name": "乙"}],
                                 "next": "c2", "has_more": True},
        "http://x/api?cursor=c2": {"items": [{"name": "丙"}], "has_more": False},
    }
    etags = {"http://x/api?cursor=": "e1", "http://x/api?cursor=c2": "e2"}
    stale = {"on": False}
    calls = []

    def fetch(url, *, headers=None, **kw):
        calls.append((url, dict(headers or {})))
        if stale["on"] and (headers or {}).get("If-None-Match") == etags.get(url):
            return _fetch_result(url, "", status=304, etag=etags[url])
        return _fetch_result(url, json.dumps(payloads[url]), etag=etags[url])

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "cur", "url": "http://x/api?cursor={cursor}", "source": "json_api",
        "json": {"path": "items"}, "fields": {"title": "name"},
        "pagination": {"mode": "cursor", "cursor_path": "next", "has_more_path": "has_more"}}})
    first = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert first["ok"] is True and first["first_run"] is True and first["count"] == 3
    stale["on"] = True
    calls.clear()
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["ok"] is True and second["not_modified"] is True
    assert second["count"] == 3 and second["changed"] is False
    assert [u for u, _h in calls] == ["http://x/api?cursor=", "http://x/api?cursor=c2"]
    assert calls[0][1].get("If-None-Match") == "e1"
    assert calls[1][1].get("If-None-Match") == "e2"


def test_request_headers_merge(ctx, monkeypatch):
    seen = []

    def fetch(url, **kw):
        seen.append(dict(kw.get("headers") or {}))
        return _fetch_result(url, json.dumps({"items": [{"name": "A"}]}))

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "hdr", "url": "http://x/api", "source": "json_api",
        "json": {"path": "items"}, "fields": {"title": "name"},
        "request": {"headers": {"X-Test": "1", "X-Page": "{page}"}}}})
    M.action_extract(ctx, {"recipe_id": saved["id"]})
    assert seen and seen[0].get("X-Test") == "1" and seen[0].get("X-Page") == "1"


def test_render_on_empty_retry(ctx, monkeypatch):
    ctx.config["render_fallback"] = True
    calls = []

    def fetch(url, **kw):
        calls.append(kw.get("engine"))
        if kw.get("engine") == "playwright":
            return _fetch_result(url, SAMPLE, engine="playwright")
        return _fetch_result(url, EMPTY)

    monkeypatch.setattr(core, "fetch", fetch)
    r = M.action_extract(ctx, {"url": "http://x/"})
    assert r["ok"] is True and r["count"] == 3 and r["rendered_on_empty"] is True
    assert r["engine"] == "playwright" and calls == ["auto", "playwright"]
    calls.clear()
    ctx.config["render_on_empty"] = False
    r2 = M.action_extract(ctx, {"url": "http://x/"})
    assert r2["count"] == 0 and calls == ["auto"]

    ctx.config["render_on_empty"] = True
    calls.clear()
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "ro", "url": "http://x/", "fields": core.default_fields()}})
    m = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert m["ok"] is True and m["count"] == 3 and "playwright" in calls


def test_monitor_webhook_notify(ctx, monkeypatch):
    ctx.config["notify_url"] = "http://hook.example/notify"
    state = {"html": _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")])}
    hooks = []

    def fetch(url, **kw):
        if url.startswith("http://hook.example"):
            hooks.append(dict(kw))
            return _fetch_result(url, '{"ok":true}')
        return _fetch_result(url, state["html"])

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "hook", "url": "http://x/", "fields": core.default_fields()}})
    first = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert first["ok"] is True and first["first_run"] is True
    assert first.get("notified") is None and hooks == []
    state["html"] = _list_html([("甲", "/1"), ("乙", "/2"), ("丁", "/4")])
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["changed"] is True and second["notified"]["ok"] is True
    assert len(hooks) == 1 and hooks[0].get("method") == "POST"
    body = hooks[0].get("body") or {}
    assert body.get("event") == "monitor.changed" and body.get("recipe_id") == saved["id"]
    assert body["counts"]["added"] == 1 and body["counts"]["removed"] == 1


def test_run_diff_between_runs(ctx, monkeypatch):
    state = {"html": _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")])}

    def fetch(url, **kw):
        return _fetch_result(url, state["html"])

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "diff", "url": "http://x/", "fields": core.default_fields()}})
    M.action_run(ctx, {"recipe_id": saved["id"]})
    run1 = ctx.last_job.result["run_id"]
    state["html"] = _list_html([("甲", "/1"), ("丙", "/3"), ("丁", "/4")])
    M.action_run(ctx, {"recipe_id": saved["id"]})
    run2 = ctx.last_job.result["run_id"]
    d = M.action_run_diff(ctx, {"run_id_a": run1, "run_id_b": run2})
    assert d["ok"] is True and d["counts"]["added"] == 1 and d["counts"]["removed"] == 1
    assert M.action_run_diff(ctx, {"run_id_a": run1, "run_id_b": 999999})["ok"] is False


def test_recipe_tags_and_search(ctx):
    a = M.action_recipe_save(ctx, {"recipe": {
        "name": "Shop", "url": "http://a/", "tags": "电商, 价格",
        "fields": core.default_fields()}})
    b = M.action_recipe_save(ctx, {"recipe": {
        "name": "News", "url": "http://b/", "tags": ["资讯"],
        "fields": core.default_fields()}})
    assert a["ok"] and a["recipe"]["tags"] == ["电商", "价格"]
    assert b["ok"] and b["recipe"]["tags"] == ["资讯"]
    allr = M.action_recipe_list(ctx, {})["recipes"]
    assert any(r["tags"] == ["电商", "价格"] for r in allr)
    tag = M.action_recipe_list(ctx, {"tag": "电商"})
    assert len(tag["recipes"]) == 1 and tag["recipes"][0]["name"] == "Shop"
    q = M.action_recipe_list(ctx, {"query": "b/"})
    assert len(q["recipes"]) == 1 and q["recipes"][0]["name"] == "News"


def test_query_results_capability(ctx, monkeypatch):
    html = _list_html([("苹果 手机", "/1/1"), ("香蕉 水果", "/1/2"), ("苹果 平板", "/1/3")])
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, html))
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "商品", "url": "http://x/", "tags": ["电商"],
        "fields": core.default_fields()}})
    M.action_run(ctx, {"recipe_id": saved["id"]})
    run_id = ctx.last_job.result["run_id"]
    q = M.capability_query(ctx, {"recipe_id": saved["id"], "contains": {"title": "苹果"}})
    assert q["ok"] is True and q["total"] == 2 and q["count"] == 2
    assert all("苹果" in it["title"] for it in q["items"])
    assert q["recipe_name"] == "商品" and q["tags"] == ["电商"] and q["run_id"] == run_id
    q2 = M.action_query_results(ctx, {
        "recipe_name": "商品", "fields": ["title"], "sort": "title", "order": "asc",
        "limit": 2, "offset": 1})
    assert q2["ok"] is True and q2["total"] == 3 and q2["count"] == 2
    assert q2["columns"] == ["title"]
    assert all(set(it.keys()) == {"title"} for it in q2["items"])
    q3 = M.action_query_results(ctx, {"recipe_id": saved["id"],
                                      "where": {"title": "香蕉 水果"}})
    assert q3["ok"] is True and q3["count"] == 1 and q3["items"][0]["link"] == "http://x/1/2"
    assert M.action_query_results(ctx, {"recipe_id": "nope"})["ok"] is False
    ds = M.action_dataset_list(ctx, {})
    assert ds["ok"] is True and ds["datasets"][0]["run_count"] == 1
    assert ds["datasets"][0]["last_run"]["id"] == run_id


def test_monitor_llm_summary(ctx, monkeypatch):
    ctx.config["llm_diff_summary"] = True
    ctx.config["notify_url"] = "http://hook.example/notify"
    state = {"html": _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")])}
    hooks = []

    def fetch(url, **kw):
        if url.startswith("http://hook.example"):
            hooks.append(dict(kw))
            return _fetch_result(url, '{"ok":true}')
        return _fetch_result(url, state["html"])

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "sum", "url": "http://x/", "fields": core.default_fields()}})
    M.action_monitor(ctx, {"recipe_id": saved["id"]})
    state["html"] = _list_html([("甲", "/1"), ("乙", "/2"), ("丁", "/4")])
    ctx.ai_reply = "新增丁，删除丙。"
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["changed"] is True and second["summary"] == "新增丁，删除丙。"
    assert hooks and hooks[0].get("body", {}).get("summary") == "新增丁，删除丙。"


def test_monitor_alert_rules_and_cooldown(ctx, monkeypatch):
    ctx.config["notify_url"] = "http://hook.example/notify"
    ctx.config["notify_cooldown_s"] = 300
    state = {"html": _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")])}
    hooks = []

    def fetch(url, **kw):
        if url.startswith("http://hook.example"):
            hooks.append(dict(kw))
            return _fetch_result(url, '{"ok":true}')
        return _fetch_result(url, state["html"])

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "alert", "url": "http://x/", "fields": core.default_fields(),
        "alert": {"min_added": 2}}})
    M.action_monitor(ctx, {"recipe_id": saved["id"]})
    state["html"] = _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3"), ("丁", "/4")])
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["changed"] is True and second["alert"]["trigger"] is False
    assert second["notified"].get("skipped") is True and hooks == []
    state["html"] = _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3"), ("丁", "/4"),
                                ("戊", "/5")])
    third = M.action_monitor(ctx, {"recipe_id": saved["id"], "alert": {"min_added": 1}})
    assert third["alert"]["trigger"] is True and third["notified"]["ok"] is True
    assert len(hooks) == 1
    state["html"] = _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3"), ("丁", "/4"),
                                ("戊", "/5"), ("己", "/6")])
    fourth = M.action_monitor(ctx, {"recipe_id": saved["id"], "alert": {"min_added": 1}})
    assert fourth["notified"].get("skipped") is True and "冷却" in fourth["notified"]["reason"]
    assert len(hooks) == 1


def test_monitor_auto_pause_and_resume(ctx, monkeypatch):
    ctx.config["monitor_fail_pause_after"] = 1
    state = {"fail": True}
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        return _fetch_result(url, EMPTY if state["fail"] else SAMPLE)

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "pause", "url": "http://x/", "fields": core.default_fields()}})
    first = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert first["ok"] is False and first["paused"] is True and first["fail_streak"] == 1
    assert len(calls) == 1
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["paused"] is True and second["ok"] is False and len(calls) == 1
    state["fail"] = False
    third = M.action_monitor(ctx, {"recipe_id": saved["id"], "resume_monitor": True})
    assert third["ok"] is True and third["paused"] is False and third["count"] == 3
    assert len(calls) == 2


def test_auth_expired_audit(ctx, monkeypatch):
    M.action_auth_save(ctx, {"name": "shop", "cookies": "sid=1", "domains": "x"})
    monkeypatch.setattr(core, "fetch",
                        lambda url, **kw: _fetch_result(url, "", status=401, blocked=True))
    r = M.capability_fetch(ctx, {"url": "http://x/", "auth": "shop"})
    assert r["ok"] is False
    audit = M.action_auth_audit(ctx, {"limit": 10})["audit"]
    assert any(a["action"] == "expired" and a["host"] == "x" for a in audit)


def test_actions_passed_and_cookie_netscape(ctx, monkeypatch):
    seen = []

    def fetch(url, **kw):
        seen.append(dict(kw))
        return _fetch_result(url, SAMPLE)

    monkeypatch.setattr(core, "fetch", fetch)
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "act", "url": "http://x/", "fields": core.default_fields(),
        "actions": [{"type": "click", "selector": "button.more"},
                    {"type": "fill", "selector": "input", "value": "{page}"}]}})
    assert saved["ok"] is True
    M.action_extract(ctx, {"recipe_id": saved["id"]})
    acts = seen[-1].get("actions")
    assert acts and acts[0]["type"] == "click" and acts[1]["value"] == "1"
    ns = ".example.com\tTRUE\t/\tFALSE\t1000000000\tsid\tabc\n"
    r = M.action_auth_save(ctx, {"name": "ns", "cookies": ns, "domains": "example.com"})
    assert r["ok"] is True and r["profile"]["cookies"] == 1
    profiles = M.action_auth_list(ctx, {})["profiles"]
    p = [x for x in profiles if x["name"] == "ns"][0]
    assert p["expires_at"] == 1000000000.0 and p["expired_cookies"] == 1


def test_fixtures_and_quality_history(ctx, monkeypatch):
    html = _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")])
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, html))
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "fx", "url": "http://x/", "fields": core.default_fields()}})
    M.action_extract(ctx, {"recipe_id": saved["id"]})
    qh = M.action_quality_history(ctx, {"recipe_id": saved["id"]})
    assert qh["ok"] is True and qh["history"] and qh["history"][0]["rows"] == 3
    fs = M.action_fixture_save(ctx, {"recipe_id": saved["id"], "name": "demo"})
    assert fs["ok"] is True and fs["fixture_id"] == "demo.html"
    fl = M.action_fixture_list(ctx, {})
    assert fl["ok"] is True and any(f["fixture_id"] == "demo.html" for f in fl["fixtures"])
    ft = M.action_fixture_test(ctx, {"fixture_id": "demo.html", "recipe_id": saved["id"]})
    assert ft["ok"] is True and ft["count"] == 3 and ft["items"][0]["title"] == "甲"
    assert ft["diagnostics"] and ft["quality"]["rows"] == 3
    fd = M.action_fixture_delete(ctx, {"fixture_id": "demo.html"})
    assert fd["ok"] is True and fd["deleted"] is True


def test_health_resume_action_and_manifest_ui_adaptation(ctx, monkeypatch):
    html = _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")])
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, html))
    h = M.action_health(ctx, {})
    assert h["ok"] is True and h["plugin"] == "weaver"
    assert h["version"] == M.PLUGIN_VERSION and "resume_action" in h["features"]

    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "resume_demo", "url": "http://x/", "fields": core.default_fields()}})
    run = M.action_run(ctx, {"recipe_id": saved["id"], "pages": "1"})
    assert run["ok"] is True
    first_job = ctx.last_job
    assert first_job.resume_action == "resume"
    assert first_job.meta["recipe_id"] == saved["id"]
    assert first_job.meta["args"]["pages"] == "1"

    resumed = M.action_resume(ctx, {"job_id": "old_job", "meta": first_job.meta})
    assert resumed["ok"] is True and resumed["resumed_from"] == "old_job"
    assert ctx.last_job is not first_job
    assert ctx.last_job.result["ok"] is True and ctx.last_job.result["count"] == 3

    plugin_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    man = json.load(open(os.path.join(plugin_dir, "plugin.json"), encoding="utf-8"))
    assert man["version"] == M.PLUGIN_VERSION
    assert man["selftest"]["action"] == "health"
    assert "notify_desktop" in man["config_schema"]["properties"]
    ui = open(os.path.join(plugin_dir, "ui", "app.js"), encoding="utf-8").read()
    for token in ("whale.on", "job.progress", "job.done", "monitor.changed"):
        assert token in ui, token


def test_monitor_desktop_notify_and_ui_event(ctx, monkeypatch):
    state = {"html": _list_html([("甲", "/1"), ("乙", "/2"), ("丙", "/3")])}
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, state["html"]))
    saved = M.action_recipe_save(ctx, {"recipe": {
        "name": "desk", "url": "http://x/", "fields": core.default_fields()}})
    first = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert first["ok"] is True and first["first_run"] is True
    assert first.get("notified") is None and ctx.notifications == [] and ctx.ui_events == []

    state["html"] = _list_html([("甲", "/1"), ("乙", "/2"), ("丁", "/4")])
    second = M.action_monitor(ctx, {"recipe_id": saved["id"]})
    assert second["changed"] is True
    assert second["notified"]["ok"] is True and second["notified"].get("desktop") is True
    assert ctx.notifications and ctx.notifications[-1][0] == "织网者 · 监控有变化"
    assert "desk" in ctx.notifications[-1][1]
    assert any(ev == "monitor.changed" and d.get("recipe_id") == saved["id"]
               for ev, d in ctx.ui_events)


def test_llm_fallback_when_deterministic_empty(ctx, monkeypatch):
    html = "<html><head><title>单页</title></head><body><p>只有一段普通文字</p></body></html>"
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, html))
    ctx.ai_reply = '{"items":[{"title":"兜底标题","link":"http://x/1","text":"兜底正文"}]}'
    draft = {"name": "llm", "url": "http://x/", "fields": core.default_fields()}
    saved = M.action_recipe_save(ctx, {"recipe": draft})
    r = M.action_extract(ctx, {"recipe_id": saved["id"]})
    assert r["ok"] is True and r["count"] == 1 and r["llm_used"] is True
    assert r["items"][0]["title"] == "兜底标题"
