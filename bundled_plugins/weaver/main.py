# -*- coding: utf-8 -*-
"""织网者（weaver）插件入口：通用采集 × 登录态管理 × 抗改版抽取。

动作：
  overview / probe / discover / extract / run
  recipe_list / recipe_get / recipe_save / recipe_delete
  auth_list / auth_save / auth_delete / auth_verify
能力包（contributes.capabilities，供鲸语对话/主程序调用）：
  p_weaver_fetch（单页抓取）/ p_weaver_run（按配方采集）/ p_weaver_login（登录态管理）
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import weaver_core as core  # noqa: E402
from whale_plugin import Plugin  # noqa: E402

plugin = Plugin()

_STORES = {}


def _store(ctx):
    st = _STORES.get(ctx.data_dir)
    if st is None:
        st = core.RecipeStore(ctx.data_dir)
        _STORES[ctx.data_dir] = st
    return st


def _auth(ctx):
    return core.AuthStore(ctx.data_dir)


def _profile(ctx, name):
    """取登录态档案；name 为空时用配置里的 default_auth。"""
    nm = str(name or "").strip() or str(ctx.cfg("default_auth", "") or "").strip()
    if not nm:
        return {"cookies": {}, "headers": {}}
    prof = _auth(ctx).get(nm)
    return prof or {"cookies": {}, "headers": {}}


def _timeout(ctx):
    try:
        return float(ctx.cfg("timeout_s", 20) or 20)
    except (TypeError, ValueError):
        return 20.0


def _engine(ctx, args):
    return str((args or {}).get("engine") or ctx.cfg("engine", "auto") or "auto")


def _fetch_args(ctx, args):
    url = str((args or {}).get("url") or "").strip()
    prof = _profile(ctx, (args or {}).get("auth"))
    return url, prof, _timeout(ctx), _engine(ctx, args)


def _fetch_page(ctx, url, prof, timeout, engine, args=None):
    """统一取数入口：按配置启用 Playwright 渲染回退（可选依赖，失败自动保留 HTTP 结果）。"""
    a = args or {}
    rf = a.get("render_fallback")
    if rf is None:
        rf = ctx.cfg("render_fallback", True)
    wait = a.get("render_wait_ms") or ctx.cfg("render_wait_ms", 1800)
    return core.fetch(
        url, headers=prof.get("headers"), cookies=prof.get("cookies"),
        timeout=timeout, engine=engine, render_fallback=bool(rf), render_wait_ms=wait,
    )


def _llm_extract(ctx, url, html, fields):
    """确定性抽取为 0 时，可选调用宿主当前模型兜底抽取（需 permissions.ai=true）。"""
    fn = getattr(ctx, "ai_complete", None)
    if not callable(fn) or not bool(ctx.cfg("llm_fallback", True)):
        return []
    text = core.norm_text(core.make_soup(html).get_text(" ", strip=True))[:14000]
    if not text:
        return []
    field_names = [str(k) for k in (fields or {}).keys()] or ["title", "text", "link"]
    prompt = (
        "你是网页结构化抽取器。根据下面的页面文本抽取列表条目，只输出 JSON："
        "{\"items\":[{字段名:字符串}]}。不要编造文本中没有的信息；字段名使用："
        + ", ".join(field_names) + "。\nURL: " + str(url) + "\n页面文本：\n" + text
    )
    try:
        raw = fn(prompt, max_tokens=3000, temperature=0.0)
    except Exception:  # noqa: BLE001 - LLM 兜底失败不影响确定性结果
        return []
    raw = str(raw or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
    try:
        data = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return []
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    out = []
    for it in items[:200]:
        if isinstance(it, dict):
            row = {str(k): core.norm_text(v) for k, v in it.items() if k in field_names}
            if any(row.values()):
                out.append(row)
    return out


def _maybe_llm_extract(ctx, url, html, recipe, out):
    """确定性抽取 0 条时按需启用 LLM 兜底（可选；无 ai_complete 或关闭则跳过）。"""
    if out.get("count", 0) > 0:
        return out
    items = _llm_extract(ctx, url, html, recipe.get("fields") or core.default_fields())
    if items:
        out["items"] = items
        out["count"] = len(items)
        out["llm_used"] = True
        out["events"] = list(out.get("events") or []) + [{"type": "llm_fallback", "count": len(items)}]
        out["missing"] = {}
    return out


def _draft_recipe(url, auth_name, selector, fields):
    return {
        "id": "", "name": "", "url": url, "auth": auth_name or "",
        "list": {"selector": selector or ""},
        "fields": fields if isinstance(fields, dict) and fields else core.default_fields(),
    }


# ── 概览 ───────────────────────────────────────────────────────────────────

@plugin.action("overview")
def action_overview(ctx, args):
    """织网者总览：配方数、登录态档案、最近运行与自愈记录。"""
    st = _store(ctx)
    return {
        "ok": True,
        "tasks": st.stats(),
        "profiles": _auth(ctx).list_profiles(),
        "recent_runs": st.list_runs(8),
        "recent_healing": st.list_healing(8),
        "config": {"engine": ctx.cfg("engine", "auto"), "default_auth": ctx.cfg("default_auth", "")},
        "ts": time.time(),
    }


# ── 探测 / 发现 / 抽取 ─────────────────────────────────────────────────────

@plugin.action("probe")
def action_probe(ctx, args):
    """探测一个 URL：状态码、引擎、标题、字节数、是否疑似风控/需登录。"""
    url, prof, timeout, engine = _fetch_args(ctx, args)
    if not url:
        return {"ok": False, "error": "缺少 url"}
    res = _fetch_page(ctx, url, prof, timeout, engine, args)
    return {
        "ok": bool(res.get("ok")),
        "status": res.get("status"), "url": res.get("url"), "engine": res.get("engine"),
        "elapsed_ms": res.get("elapsed_ms"), "bytes": res.get("bytes"),
        "blocked": res.get("blocked"), "block_reason": res.get("block_reason"),
        "title": core.page_title(res.get("html") or ""),
        "error": res.get("error") or "",
        "cookie_sent": len(prof.get("cookies") or {}),
    }


@plugin.action("discover")
def action_discover(ctx, args):
    """探测并启发式识别列表结构：返回列表选择器、字段草稿、前 5 条预览与可直接保存的 recipe_draft。"""
    url, prof, timeout, engine = _fetch_args(ctx, args)
    if not url:
        return {"ok": False, "error": "缺少 url"}
    res = _fetch_page(ctx, url, prof, timeout, engine, args)
    if not res.get("ok"):
        out = {"ok": False, "error": res.get("error") or f"HTTP {res.get('status')}",
               "status": res.get("status"), "blocked": res.get("blocked"),
               "block_reason": res.get("block_reason")}
        if res.get("blocked"):
            out["hint"] = "疑似风控或需要登录：换登录态 / 降低频率再试，或检查 cookie 是否失效"
        return out
    soup = core.make_soup(res.get("html") or "")
    blocks, desc, info = core.auto_discover(soup)
    sel = str(info.get("selector") or "")
    draft = _draft_recipe(str(args.get("url") or ""), args.get("auth"), sel, core.default_fields())
    pre = core.extract_blocks(soup, draft, base_url=res.get("url") or url) if blocks else {"count": 0, "items": []}
    return {
        "ok": True,
        "url": res.get("url"), "status": res.get("status"), "engine": res.get("engine"),
        "title": core.page_title(res.get("html") or ""),
        "list": {"selector": sel, "desc": desc, "count": len(blocks)},
        "fields": draft["fields"],
        "count": pre["count"],
        "preview": pre["items"][:5],
        "recipe_draft": draft,
    }


@plugin.action("extract")
def action_extract(ctx, args):
    """按配方（recipe_id 或 recipe 对象）抽取一次；无配方时用通用字段草稿。返回 items 与自愈变化。"""
    args = args or {}
    st = _store(ctx)
    rid = str(args.get("recipe_id") or "").strip()
    recipe = None
    if rid:
        recipe = st.get_recipe(rid)
        if recipe is None:
            return {"ok": False, "error": f"配方不存在：{rid}"}
    if isinstance(args.get("recipe"), dict):
        recipe = dict(args["recipe"])
        rid = str(recipe.get("id") or rid or "")
    url = str(args.get("url") or (recipe or {}).get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "缺少 url"}
    if recipe is None:
        recipe = _draft_recipe(url, args.get("auth"), "", core.default_fields())
    prof = _profile(ctx, args.get("auth") or recipe.get("auth"))
    res = _fetch_page(ctx, url, prof, _timeout(ctx), _engine(ctx, args), args)
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or f"HTTP {res.get('status')}",
                "status": res.get("status"), "blocked": res.get("blocked"),
                "block_reason": res.get("block_reason")}
    soup = core.make_soup(res.get("html") or "")
    out = core.extract_blocks(soup, recipe, base_url=res.get("url") or url)
    out = _maybe_llm_extract(ctx, res.get("url") or url, res.get("html") or "", recipe, out)
    changes = core.learn_from_result(recipe, out)
    if changes and rid:
        st.save_recipe(recipe)
        st.add_healing(rid, changes)
    st.add_run({"recipe_id": rid, "url": url, "ok": out.get("count", 0) > 0,
                "count": out.get("count", 0), "engine": res.get("engine"), "healed": bool(changes)})
    out.update({
        "ok": True, "url": res.get("url"), "status": res.get("status"),
        "engine": res.get("engine"), "elapsed_ms": res.get("elapsed_ms"),
        "recipe_id": rid, "healed": changes,
    })
    return out


@plugin.action("run")
def action_run(ctx, args):
    """后台任务：按配方分页采集（url 支持 {page}），抽取 → 去重 → 自愈持久化。返回 job_id。"""
    args = args or {}
    st = _store(ctx)
    rid = str(args.get("recipe_id") or "").strip()
    recipe = st.get_recipe(rid) if rid else None
    if recipe is None and isinstance(args.get("recipe"), dict):
        recipe = dict(args["recipe"])
        rid = str(recipe.get("id") or "")
    if recipe is None:
        return {"ok": False, "error": "缺少 recipe_id 或 recipe"}
    recipe["id"] = rid
    prof = _profile(ctx, args.get("auth") or recipe.get("auth"))
    engine = _engine(ctx, args)
    timeout = _timeout(ctx)
    delay = max(0.0, float(ctx.cfg("polite_delay_ms", 400) or 0) / 1000.0)
    limit = int(ctx.cfg("max_items", 500) or 500)

    def work(job):
        t0 = time.time()
        pages = core.parse_pages(args.get("pages") or recipe.get("pages") or "1")
        items, seen, errs, healed_all = [], set(), [], []
        for i, pg in enumerate(pages):
            job.check_cancelled()
            job.update(phase="fetching", message=f"第 {pg} 页", progress=i, total=len(pages))
            tpl = str(recipe.get("url") or "")
            page_url = tpl.replace("{page}", str(pg)) if "{page}" in tpl else tpl
            if pg != 1 and "{page}" not in tpl:
                break
            res = _fetch_page(ctx, page_url, prof, timeout, engine, args)
            if not res.get("ok"):
                errs.append(f"第 {pg} 页：{res.get('error') or res.get('block_reason')}")
                continue
            soup = core.make_soup(res.get("html") or "")
            rr = core.extract_blocks(soup, recipe, base_url=res.get("url") or page_url)
            rr = _maybe_llm_extract(ctx, res.get("url") or page_url, res.get("html") or "", recipe, rr)
            changes = core.learn_from_result(recipe, rr)
            if changes:
                healed_all.extend(f"第 {pg} 页：{c}" for c in changes)
            for row in rr.get("items") or []:
                k = core.dedup_key(row)
                if k and k in seen:
                    continue
                if k:
                    seen.add(k)
                items.append(row)
            if delay:
                time.sleep(delay)
        ok = bool(items) or not errs
        if healed_all:
            st.save_recipe(recipe)
            st.add_healing(recipe.get("id") or "", healed_all)
        st.add_run({"recipe_id": recipe.get("id") or "", "url": str(recipe.get("url") or ""),
                    "ok": ok, "count": len(items), "engine": engine, "healed": bool(healed_all),
                    "duration_ms": int((time.time() - t0) * 1000),
                    "error": "; ".join(errs)[:400]})
        return {"ok": ok, "recipe_id": recipe.get("id") or "", "count": len(items),
                "items": items[:limit], "errors": errs[:20], "healed": healed_all,
                "pages": len(pages), "duration_ms": int((time.time() - t0) * 1000)}

    job = ctx.start_job("run", work, meta={"recipe_id": recipe.get("id") or ""})
    return {"ok": True, "job_id": job.id, "async": True}


# ── 配方管理 ────────────────────────────────────────────────────────────────

@plugin.action("monitor")
def action_monitor(ctx, args):
    """对比上次快照：按配方（或临时 url/fields）抓取当前结果并返回新增/删除/变更。"""
    args = args or {}
    st = _store(ctx)
    rid = str(args.get("recipe_id") or "").strip()
    recipe = st.get_recipe(rid) if rid else None
    if recipe is None and isinstance(args.get("recipe"), dict):
        recipe = dict(args["recipe"])
        rid = str(recipe.get("id") or rid)
    url = str(args.get("url") or (recipe or {}).get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "缺少 recipe_id 或 url"}
    if recipe is None:
        recipe = _draft_recipe(url, args.get("auth"), "", args.get("fields") or core.default_fields())
    if isinstance(args.get("fields"), dict) and args.get("fields"):
        recipe = dict(recipe)
        recipe["fields"] = args["fields"]
    prof = _profile(ctx, args.get("auth") or recipe.get("auth"))
    engine = _engine(ctx, args)
    timeout = _timeout(ctx)
    pages = core.parse_pages(args.get("pages") or recipe.get("pages") or "1")
    try:
        page_cap = max(1, min(int(ctx.cfg("monitor_max_pages", 5) or 5), 20))
    except (TypeError, ValueError):
        page_cap = 5
    pages = pages[:page_cap]
    items, seen, errs, healed = [], set(), [], []
    for pg in pages:
        tpl = str(recipe.get("url") or url)
        page_url = tpl.replace("{page}", str(pg)) if "{page}" in tpl else tpl
        if pg != 1 and "{page}" not in tpl:
            break
        res = _fetch_page(ctx, page_url, prof, timeout, engine, args)
        if not res.get("ok"):
            errs.append(f"第 {pg} 页：{res.get('error') or res.get('block_reason')}")
            continue
        soup = core.make_soup(res.get("html") or "")
        out = core.extract_blocks(soup, recipe, base_url=res.get("url") or page_url)
        out = _maybe_llm_extract(ctx, res.get("url") or page_url, res.get("html") or "", recipe, out)
        ch = core.learn_from_result(recipe, out)
        if ch:
            healed.extend(ch)
        for row in out.get("items") or []:
            k = core.dedup_key(row)
            if k and k in seen:
                continue
            if k:
                seen.add(k)
            items.append(row)
    key = rid or ("url:" + url)
    old = st.get_snapshot(key)
    diff = core.diff_items(old["items"] if old else [], items)
    save_flag = args.get("save", True) is not False
    if save_flag and (old is None or diff["changed_any"]):
        st.save_snapshot(key, items)
    if healed and rid:
        st.save_recipe(recipe)
        st.add_healing(rid, healed)
    st.add_run({"recipe_id": rid, "url": url, "ok": bool(items) or not errs,
                "count": len(items), "engine": engine, "healed": bool(healed),
                "error": "; ".join(errs)[:400]})
    return {
        "ok": True, "recipe_id": rid, "key": key, "url": url,
        "first_run": old is None, "changed": bool(diff["changed_any"]),
        "count": len(items), "counts": diff["counts"],
        "added": diff["added"], "removed": diff["removed"],
        "changed_items": diff["changed"], "items": items[: int(args.get("limit") or 100)],
        "errors": errs[:20], "healed": healed, "engine": engine,
        "snapshot_at": (st.get_snapshot(key) or {}).get("updated_at") if save_flag else None,
    }


@plugin.action("recipe_list")
def action_recipe_list(ctx, args):
    """列出已保存的采集配方。"""
    return {"ok": True, "recipes": _store(ctx).list_recipes()}


@plugin.action("recipe_get")
def action_recipe_get(ctx, args):
    """读取单个配方全文（含字段候选）。"""
    rid = str((args or {}).get("id") or (args or {}).get("recipe_id") or "").strip()
    recipe = _store(ctx).get_recipe(rid)
    return {"ok": True, "recipe": recipe} if recipe else {"ok": False, "error": "配方不存在"}


@plugin.action("recipe_save")
def action_recipe_save(ctx, args):
    """保存/更新配方：name + url + list + fields（+ auth / pages / id）。"""
    args = args or {}
    recipe = args.get("recipe") if isinstance(args.get("recipe"), dict) else None
    recipe = dict(recipe) if recipe else {}
    for key in ("name", "url", "list", "fields", "auth", "pages", "id"):
        if key in args and args.get(key) not in (None, ""):
            recipe[key] = args[key]
    if not str(recipe.get("url") or "").strip():
        return {"ok": False, "error": "缺少 url"}
    if not str(recipe.get("name") or "").strip():
        recipe["name"] = str(recipe.get("url"))[:60]
    fields = recipe.get("fields")
    if isinstance(fields, str):
        try:
            recipe["fields"] = json.loads(fields)
        except ValueError:
            return {"ok": False, "error": "fields 不是合法 JSON"}
    saved = _store(ctx).save_recipe(recipe)
    return {"ok": True, "id": saved["id"], "recipe": saved}


@plugin.action("recipe_delete")
def action_recipe_delete(ctx, args):
    """删除配方。"""
    rid = str((args or {}).get("id") or (args or {}).get("recipe_id") or "").strip()
    return {"ok": True, "deleted": _store(ctx).delete_recipe(rid), "id": rid}


# ── 登录态管理 ──────────────────────────────────────────────────────────────

@plugin.action("auth_list")
def action_auth_list(ctx, args):
    """列出登录态档案（只有元信息，不回传 cookie 值）。"""
    return {"ok": True, "profiles": _auth(ctx).list_profiles()}


@plugin.action("auth_save")
def action_auth_save(ctx, args):
    """保存登录态：name + cookies（Cookie 头字符串 / [{name,value}] / dict / JSON）+ headers + note。"""
    args = args or {}
    name = str(args.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "缺少 name"}
    cookies = core.normalize_cookies(
        args.get("cookies") if args.get("cookies") is not None else
        (args.get("cookie_header") or args.get("cookie") or ""))
    headers = args.get("headers") or {}
    if isinstance(headers, str):
        headers = headers.strip()
        try:
            headers = json.loads(headers) if headers else {}
        except ValueError:
            return {"ok": False, "error": "headers 不是合法 JSON"}
    if isinstance(headers, dict):
        headers = {str(k): str(v) for k, v in headers.items() if str(k or "").strip()}
    try:
        p = _auth(ctx).save(name, cookies=cookies, headers=headers, note=str(args.get("note") or ""))
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "profile": p}


@plugin.action("auth_delete")
def action_auth_delete(ctx, args):
    """删除登录态档案。"""
    name = str((args or {}).get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "缺少 name"}
    return {"ok": True, "deleted": _auth(ctx).delete(name), "name": name}


@plugin.action("auth_verify")
def action_auth_verify(ctx, args):
    """用某登录态访问一个 URL，验证会话是否仍有效（200 且未命中风控）。"""
    args = args or {}
    name = str(args.get("name") or "").strip()
    url = str(args.get("url") or "").strip()
    if not name:
        return {"ok": False, "error": "缺少 name"}
    if not url:
        return {"ok": False, "error": "缺少 url"}
    prof = _auth(ctx).get(name)
    if prof is None:
        return {"ok": False, "error": f"档案不存在：{name}"}
    res = _fetch_page(ctx, url, prof, _timeout(ctx), _engine(ctx, args), args)
    valid = bool(res.get("ok")) and not res.get("blocked")
    return {
        "ok": valid, "name": name, "status": res.get("status"), "url": res.get("url"),
        "title": core.page_title(res.get("html") or ""),
        "blocked": res.get("blocked"), "block_reason": res.get("block_reason"),
        "cookie_count": len(prof.get("cookies") or {}),
        "error": "" if valid else (res.get("block_reason") or res.get("error") or "会话可能已失效"),
    }


# ── 能力包入口（主程序 / 鲸语对话调用）──────────────────────────────────────

@plugin.action("capability_fetch")
def capability_fetch(ctx, args):
    """抓取一个页面并返回可读文本（可带登录态）。"""
    args = args or {}
    url, prof, timeout, engine = _fetch_args(ctx, args)
    if not url:
        return {"ok": False, "error": "缺少 url"}
    res = _fetch_page(ctx, url, prof, timeout, engine, args)
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or f"HTTP {res.get('status')}",
                "status": res.get("status"), "blocked": res.get("blocked"),
                "block_reason": res.get("block_reason")}
    soup = core.make_soup(res.get("html") or "")
    max_chars = int(args.get("max_chars") or 6000)
    text = core.norm_text(soup.get_text(" ", strip=True))[:max_chars]
    return {"ok": True, "url": res.get("url"), "status": res.get("status"),
            "engine": res.get("engine"), "title": core.page_title(res.get("html") or ""),
            "text": text, "truncated": len(text) >= max_chars}


@plugin.action("capability_run")
def capability_run(ctx, args):
    """按配方（或 URL + 字段）采集一次并返回结构化条目。"""
    args = args or {}
    st = _store(ctx)
    rid = str(args.get("recipe_id") or "").strip()
    recipe = st.get_recipe(rid) if rid else None
    if recipe is None and isinstance(args.get("recipe"), dict):
        recipe = dict(args["recipe"])
    url = str(args.get("url") or (recipe or {}).get("url") or "").strip()
    if not url and recipe is None:
        return {"ok": False, "error": "需要 recipe_id 或 url"}
    if recipe is None:
        recipe = _draft_recipe(url, args.get("auth"), "", core.default_fields())
    if "{page}" in str(recipe.get("url") or url) and not args.get("pages"):
        recipe["url"] = url.replace("{page}", "1") if "{page}" in url else url
    prof = _profile(ctx, args.get("auth") or recipe.get("auth"))
    res = _fetch_page(ctx, str(recipe.get("url") or url), prof, _timeout(ctx), _engine(ctx, args), args)
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or f"HTTP {res.get('status')}",
                "status": res.get("status"), "blocked": res.get("blocked"),
                "block_reason": res.get("block_reason")}
    soup = core.make_soup(res.get("html") or "")
    out = core.extract_blocks(soup, recipe, base_url=res.get("url") or url)
    out = _maybe_llm_extract(ctx, res.get("url") or url, res.get("html") or "", recipe, out)
    changes = core.learn_from_result(recipe, out)
    if changes and rid:
        st.save_recipe(recipe)
        st.add_healing(rid, changes)
    limit = int(args.get("limit") or 100)
    return {"ok": True, "count": out.get("count", 0), "items": (out.get("items") or [])[:limit],
            "missing": out.get("missing"), "healed": changes,
            "recipe_id": rid, "url": res.get("url"),
            "engine": res.get("engine"), "llm_used": bool(out.get("llm_used"))}


@plugin.action("capability_login")
def capability_login(ctx, args):
    """管理登录态档案：op=list / save / delete / verify。"""
    args = args or {}
    op = str(args.get("op") or "list").lower()
    if op == "list":
        return {"ok": True, "profiles": _auth(ctx).list_profiles()}
    if op == "save":
        return action_auth_save(ctx, args)
    if op == "delete":
        return action_auth_delete(ctx, args)
    if op == "verify":
        return action_auth_verify(ctx, args)
    return {"ok": False, "error": f"不支持的 op：{op}"}


if __name__ == "__main__":
    plugin.run()
