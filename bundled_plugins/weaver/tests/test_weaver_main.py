# -*- coding: utf-8 -*-
"""织网者动作层测试：假 ctx + 打桩 fetch（不联网、不依赖宿主协议循环）。"""
from __future__ import annotations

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

    def cfg(self, k, default=None):
        return self.config.get(k, default)

    def log(self, *a, **k):
        return None

    def ai_complete(self, prompt, **kwargs):
        return self.ai_reply

    def start_job(self, kind, fn, meta=None):
        job = FakeJob()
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


def test_llm_fallback_when_deterministic_empty(ctx, monkeypatch):
    html = "<html><head><title>单页</title></head><body><p>只有一段普通文字</p></body></html>"
    monkeypatch.setattr(core, "fetch", lambda url, **kw: _fetch_result(url, html))
    ctx.ai_reply = '{"items":[{"title":"兜底标题","link":"http://x/1","text":"兜底正文"}]}'
    draft = {"name": "llm", "url": "http://x/", "fields": core.default_fields()}
    saved = M.action_recipe_save(ctx, {"recipe": draft})
    r = M.action_extract(ctx, {"recipe_id": saved["id"]})
    assert r["ok"] is True and r["count"] == 1 and r["llm_used"] is True
    assert r["items"][0]["title"] == "兜底标题"
