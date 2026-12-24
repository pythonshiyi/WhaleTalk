"""采集编排：入口（RSS / JSON API / HTML 列表）→ 详情页模板 → 质量门 → 去重 → 落库 + 索引 → 记健康。

单轮 `run_once` 是一个源的完整闭环：
  查暂停/间隔 → 抓入口 → 列条目 → 逐条（重抓周期跳过 / 详情抓取 / 字段抽取 / 质量门 /
  URL 归一化 → 正文 hash 增量 → SimHash 近重复 → 分块入库 + 快照落盘）→ 记 runs →
  健康评估（必要时写 paused_until）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import time

from .config import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    db_path,
    load_config,
    resolve_sources,
    snapshot_dir,
)
from .extract import (
    canonical_url,
    chunk_text,
    clean_text,
    detect_lang,
    extract_jsonld_article,
    extract_links,
    extract_texts,
    parse_epoch,
    parse_feed,
    quality_gate,
    simhash,
)
from .fetcher import fetch_text
from .health import evaluate_health
from .store import Store, iso_utc, save_snapshot

logger = logging.getLogger("web_crawl.crawl")

# 正文硬下限（与 quality_gate 内部的 40 字双重兜底）
MIN_CONTENT_CHARS_FLOOR = 40


# ── 入口解析 ──────────────────────────────────────────────────────────────

def _dig(obj, path):
    if not path:
        return obj
    cur = obj
    for part in str(path).split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return cur


def _as_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _apply_fields(src: dict, obj: dict, ident=None) -> dict:
    """按 fields 映射把一条 JSON 对象翻译成统一 raw item 结构。"""
    fields = src.get("fields") or {}
    vals = {name: _as_str(_dig(obj, path)) for name, path in fields.items()}
    url = vals.get("url", "")
    if not url and src.get("url_template"):
        tmpl = str(src["url_template"])
        try:
            url = tmpl.format(id=ident if ident is not None else vals.get("id", ""))
        except (KeyError, IndexError, ValueError):
            logger.warning("url_template 占位符不合法：%s", tmpl)
    return {
        "title": vals.get("title", ""),
        "url": url,
        "published": vals.get("published", ""),
        "author": vals.get("author", ""),
        "content_html": vals.get("content", ""),
        "_raw": obj,
        "_id": ident,
    }


def _entry_items(src: dict, text: str) -> tuple[list[dict], str]:
    """解析入口文本 → raw items 列表。返回 (items, error)。"""
    kind = str(src.get("kind") or "rss").lower()
    if kind == "rss":
        items, err = parse_feed(text)
        if err:
            return [], err
        out = []
        for it in items:
            rec = dict(it)
            rec["_raw_payload"] = it.get("raw") or it.get("content_html") or ""
            out.append(rec)
        return out, ""
    if kind == "json_api":
        try:
            data = json.loads(text)
        except (ValueError, TypeError) as e:
            return [], f"JSON 解析失败：{e}"
        raw_items = _dig(data, src.get("items_path") or "")
        if not isinstance(raw_items, list):
            return [], "items_path 未指向数组"
        out = []
        for it in raw_items:
            if isinstance(it, dict):
                ident = it.get(src.get("id_field") or "id") if src.get("id_field") else it.get("id")
                rec = _apply_fields(src, it, ident)
            else:
                ident = it
                rec = {"title": "", "url": "", "published": "", "author": "", "content_html": "",
                       "_raw": {}, "_id": ident}
            if src.get("detail_url") and ident is not None:
                try:
                    rec["_detail_url"] = str(src["detail_url"]).format(id=ident)
                except (KeyError, IndexError, ValueError):
                    logger.warning("detail_url 占位符不合法：%s", src.get("detail_url"))
            out.append(rec)
        return out, ""
    if kind == "html":
        links = extract_links(text, [src.get("list_item") or "a"])
        out, seen = [], set()
        for lk in links:
            href = canonical_url(lk.get("href", ""), base=src.get("url") or "")
            if not href or href in seen:
                continue
            seen.add(href)
            out.append({"title": lk.get("text", ""), "url": href, "published": "", "author": "",
                        "content_html": "", "_raw": {}})
        return out, ""
    return [], f"不支持的入口类型 kind={kind}"


def _extract_detail(src: dict, page_text: str) -> dict:
    """详情页抽取：JSON-LD 优先，模板选择器兜底（中文全角标点/多段选择器按顺序取首个非空）。"""
    ex = src.get("extract") or {}
    fields = {}
    if ex.get("use_jsonld", True):
        jl = extract_jsonld_article(page_text)
        fields.update({k: v for k, v in jl.items() if v})
    content_sel = ex.get("content") or []
    if isinstance(content_sel, str):
        content_sel = [content_sel]
    remove_sel = ex.get("remove") or []
    if isinstance(remove_sel, str):
        remove_sel = [remove_sel]
    if content_sel and not fields.get("content"):
        texts = extract_texts(page_text, content_sel, remove_sel)
        if texts:
            fields["content"] = texts[0]
    title_sel = ex.get("title") or []
    if isinstance(title_sel, str):
        title_sel = [title_sel]
    if title_sel:
        ts = extract_texts(page_text, title_sel, remove_sel)
        if ts and not fields.get("title"):
            fields["title"] = ts[0]
    return fields


# ── 单条处理 ──────────────────────────────────────────────────────────────

def _process_item(store: Store, src: dict, item: dict, request_cfg: dict, now: int,
                  counters: dict, snap_root: str, samples: list, force: bool):
    raw = dict(item)
    kind = str(src.get("kind") or "rss").lower()
    min_chars = max(MIN_CONTENT_CHARS_FLOOR, int(src.get("min_content_chars", 80) or 80))
    feed_content = clean_text(raw.get("content_html") or "")

    need_detail = False
    detail_url = raw.get("_detail_url") or ""
    if kind in ("rss", "html"):
        # HTML 列表只有链接必须抓详情；RSS 默认用 feed 自带内容，detail=true 才逐篇抓详情，
        # detail_if_short=true 时仅在 feed 内容短于质量门下限时补抓详情（模板漂移会被暴露而非掩盖）
        need_detail = kind == "html" or bool(src.get("detail")) or (
            bool(src.get("detail_if_short")) and len(feed_content) < min_chars
        )
        if need_detail and raw.get("url"):
            detail_url = canonical_url(raw["url"], base=src.get("url") or "") or detail_url
    else:
        need_detail = bool(detail_url)

    # 已有文档 → 重抓周期内直接算未变（不抓详情页）。先按条目标识（API 列表只有 id），再按 URL。
    existing = None
    ident = raw.get("_id")
    if ident is not None and str(ident) != "":
        existing = store.get_doc_by_external(src["id"], str(ident))
    if existing is None and raw.get("url"):
        canon_probe = canonical_url(raw["url"], base=src.get("url") or "")
        if canon_probe:
            existing = store.get_doc_by_url(canon_probe)
    if existing is not None:
        recrawl_sec = float(src.get("recrawl_minutes", 1440) or 0) * 60
        if not force and recrawl_sec > 0 and int(existing["last_checked_at"]) + recrawl_sec > now:
            counters["unchanged"] += 1
            return

    if need_detail and detail_url:
        fres = fetch_text(detail_url, request_cfg)
        if not fres["ok"]:
            counters["fetch_failed"] += 1
            if fres["blocked"]:
                counters["blocked"] += 1
            return
        counters["fetched_ok"] += 1
        counters["_latencies"].append(fres["latency_ms"])
        if kind == "json_api":
            try:
                detail_obj = json.loads(fres["text"])
            except (ValueError, TypeError):
                counters["parse_failed"] += 1
                counters["rejected"] += 1
                return
            merged = dict(raw.get("_raw") or {})
            if isinstance(detail_obj, dict):
                merged.update(detail_obj)
            raw = _apply_fields(src, merged, raw.get("_id"))
            raw["_raw_payload"] = fres["text"]
        else:
            fields = _extract_detail(src, fres["text"])
            raw["_raw_payload"] = fres["text"]
            d_title = str(fields.get("title") or "").strip()
            # 列表页锚文本常是「阅读全文」这类噪声，详情页的结构化标题更可信；
            # RSS 标题本身就是编辑写的标题，只在缺失时才用详情页标题补
            if d_title and (kind == "html" or not raw.get("title")):
                raw["title"] = d_title
            if fields.get("content") and (kind == "html" or len(fields["content"]) > len(feed_content)):
                raw["content_html"] = fields["content"]
            if not raw.get("published"):
                raw["published"] = fields.get("published", "")
            if not raw.get("author"):
                raw["author"] = fields.get("author", "")

    title = clean_text(raw.get("title") or "").replace("\n", " ").strip()
    content = clean_text(raw.get("content_html") or "")
    author = clean_text(raw.get("author") or "").replace("\n", " ").strip()[:120]
    published = parse_epoch(raw.get("published"), src.get("published_unit", "auto"))

    tpl = counters["_tpl"]
    tpl["total"] += 1
    tpl["title"] += 1 if title else 0
    tpl["content"] += 1 if len(content) >= min_chars else 0
    tpl["published"] += 1 if published else 0
    tpl["author"] += 1 if author else 0

    ok, reason = quality_gate(title, content, min_chars)
    if not ok:
        counters["rejected"] += 1
        if reason in ("empty_title", "empty_content"):
            counters["parse_failed"] += 1
        if len(counters["_drift_samples"]) < 5:
            counters["_drift_samples"].append({"url": raw.get("url") or "", "reason": reason})
        return
    canon = canonical_url(raw.get("url") or "", base=src.get("url") or "")
    if not canon:
        counters["rejected"] += 1
        return

    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    doc = store.get_doc_by_url(canon)
    if doc is not None and doc["content_hash"] == content_hash:
        counters["unchanged"] += 1
        store.touch_doc(int(doc["id"]), now)
        return

    sh = simhash(content)
    dup_id = store.find_near_dup(sh, exclude_id=int(doc["id"]) if doc else 0)
    if dup_id:
        counters["near_dup"] += 1
        return

    raw_payload = str(raw.get("_raw_payload") or raw.get("content_html") or content)
    raw_hash = hashlib.sha256(raw_payload.encode("utf-8", errors="replace")).hexdigest()
    snap = save_snapshot(snap_root, src["id"], raw_hash, raw_payload)
    rec = {
        "source_id": src["id"],
        "url": raw.get("url") or canon,
        "canonical_url": canon,
        "external_id": "" if raw.get("_id") is None else str(raw.get("_id")),
        "title": title,
        "content": content,
        "author": author,
        "published_at": published,
        "lang": detect_lang(content),
        "fetched_at": now,
        "last_checked_at": now,
        "raw_hash": raw_hash,
        "content_hash": content_hash,
        "simhash": sh,
        "snapshot": snap,
        "status": "active",
    }
    chunks = chunk_text(content, CHUNK_SIZE, CHUNK_OVERLAP)
    if doc is not None:
        rec["first_seen_at"] = int(doc["first_seen_at"])
        store.update_doc(int(doc["id"]), rec, chunks)
        counters["updated"] += 1
    else:
        rec["first_seen_at"] = now
        store.insert_doc(rec, chunks)
        counters["new"] += 1
        samples.append({
            "title": title, "url": raw.get("url") or canon, "source_id": src["id"],
            "published_at": published, "lang": rec["lang"],
        })


# ── 单源一轮 ──────────────────────────────────────────────────────────────

def _new_counters() -> dict:
    return {
        "discovered": 0, "fetched_ok": 0, "fetch_failed": 0,
        "new": 0, "updated": 0, "unchanged": 0, "near_dup": 0,
        "rejected": 0, "parse_failed": 0, "blocked": 0,
        "_latencies": [],
        "_tpl": {"total": 0, "title": 0, "content": 0, "published": 0, "author": 0},
        "_drift_samples": [],
    }


def _skipped(src: dict, reason: str) -> dict:
    return {"source_id": src.get("id"), "name": src.get("name") or src.get("id"),
            "skipped": True, "reason": reason, "status": "skipped", "samples": []}


def _crawl_source(store: Store, src: dict, cfg: dict, force: bool, limit: int, now: int) -> dict:
    sid = str(src.get("id") or "")
    name = src.get("name") or sid
    if not sid:
        return _skipped(src, "信源缺少 id")
    if not src.get("enabled", True):
        return _skipped(src, "已停用（配置 enabled=false）")
    state = store.get_state(sid)
    if not force and int(state.get("paused_until") or 0) > now:
        return _skipped(src, f"自动暂停中，至 {iso_utc(state['paused_until'])}")
    interval_sec = float(src.get("min_interval_minutes", 60) or 0) * 60
    if not force and interval_sec > 0 and int(state.get("last_run_at") or 0) > 0 \
            and now - int(state["last_run_at"]) < interval_sec:
        return _skipped(src, f"未到重抓间隔（{int(src.get('min_interval_minutes', 60))} 分钟，增量跳过）")

    request_cfg = dict(cfg.get("request") or {})
    t0 = time.monotonic()
    counters = _new_counters()
    samples: list = []
    notes = ""
    status = "ok"
    requested_url = str(src.get("url") or "")
    items: list = []
    entry_ok = False

    try:
        fres = fetch_text(requested_url, request_cfg)
        if not fres["ok"]:
            counters["fetch_failed"] += 1
            counters["blocked"] += 1 if fres["blocked"] else 0
            notes = f"入口抓取失败：{fres['error']}"
            status = "fetch_failed"
            entry_ok = False
        else:
            entry_ok = True
            counters["fetched_ok"] += 1
            counters["_latencies"].append(fres["latency_ms"])
            items, err = _entry_items(src, fres["text"])
            if err:
                counters["parse_failed"] += 1
                notes = f"入口解析失败：{err}"
                status = "parse_failed"
                entry_ok = False
    except Exception as e:  # noqa: BLE001 单源异常不拖垮整轮，落失败记录
        logger.exception("web_crawl 源 %s 入口阶段异常", sid)
        counters["fetch_failed"] += 1
        notes = f"入口阶段异常：{e}"
        status = "fetch_failed"
        entry_ok = False

    if entry_ok:
        counters["discovered"] = len(items)
        max_items = int(src.get("max_items_per_run", 20) or 20)
        if limit and int(limit) > 0:
            max_items = min(max_items, int(limit))
        snap_root = snapshot_dir()
        for item in items[:max_items]:
            try:
                _process_item(store, src, item, request_cfg, now, counters, snap_root, samples, force)
            except Exception:  # noqa: BLE001 单条异常记日志并计入拒收，不拖垮整轮
                logger.exception("web_crawl 源 %s 处理条目异常：%r", sid, item.get("url"))
                counters["rejected"] += 1
        if counters["discovered"] == 0:
            status = "empty"
        elif counters["fetch_failed"] or counters["parse_failed"] or counters["rejected"]:
            status = "partial"
        elif status == "ok":
            status = "ok"

    duration_ms = int((time.monotonic() - t0) * 1000)
    lat = counters.pop("_latencies")
    tpl = counters.pop("_tpl")
    drift_samples = counters.pop("_drift_samples")
    avg_lat = int(sum(lat) / len(lat)) if lat else 0

    # 模板自检：本轮字段非空率 + 抽验样本（漂移证据）
    total = tpl["total"]
    rates = {k: round(tpl[k] / total, 3) for k in ("title", "content", "published", "author")} if total else {}
    alert = float((cfg.get("health") or {}).get("parse_fail_rate_alert", 0.3))
    drift = bool(total and any(rates.get(k, 1.0) < 1.0 - alert for k in ("title", "content")))
    store.save_template_stat(sid, rates, drift_samples, now, drift)

    run = {
        "source_id": sid, "started_at": now, "finished_at": now, "duration_ms": duration_ms,
        "status": status, "notes": notes, **{k: int(counters[k]) for k in counters},
        "avg_latency_ms": avg_lat,
    }
    store.record_run(run)

    prev_fails = int(state.get("consecutive_failures") or 0)
    fails = prev_fails + 1 if status in ("fetch_failed", "parse_failed") else 0
    store.upsert_state(sid, last_run_at=now, last_status=status, consecutive_failures=fails, note=notes[:500])

    health = evaluate_health(store, src, cfg, now)
    if health.get("auto_pause"):
        pause_sec = int((cfg.get("health") or {}).get("pause_minutes", 180) or 180) * 60
        store.upsert_state(sid, paused_until=now + pause_sec, note=str(health.get("action") or "")[:500])

    return {
        "source_id": sid, "name": name, "skipped": False, "reason": "",
        "status": status, "counts": {k: run[k] for k in (
            "discovered", "fetched_ok", "fetch_failed", "new", "updated", "unchanged",
            "near_dup", "rejected", "parse_failed", "blocked")},
        "duration_ms": duration_ms, "avg_latency_ms": avg_lat,
        "action": health.get("action") or "", "health_status": health.get("status") or "",
        "template_rates": rates, "notes": notes, "samples": samples,
    }


def run_once(source_ids: str = "", force: bool = False, limit: int = 0,
             cfg: dict | None = None, now: int | None = None,
             store: Store | None = None) -> dict:
    """跑一轮采集（单源或全部启用源）。返回结构化摘要；单源失败不影响其它源。"""
    cfg = cfg or load_config()
    now = int(now if now is not None else time.time())
    own = store is None
    st = store or Store(db_path())
    try:
        results = [_crawl_source(st, src, cfg, bool(force), int(limit or 0), now)
                   for src in resolve_sources(cfg, source_ids or "")]
        return {"ok": True, "ran_at": now, "db": st.path, "results": results,
                "indexed": st.counts()}
    finally:
        if own:
            st.close()


# ── 检索 ──────────────────────────────────────────────────────────────────

def search_index(query: str, source: str = "", days: int = 0, limit: int = 8,
                 cfg: dict | None = None, now: int | None = None,
                 store: Store | None = None) -> list[dict]:
    """在已采集索引里检索。source 可写 id 或名称；days>0 只查最近 N 天发布的内容。"""
    cfg = cfg or load_config()
    now = int(now if now is not None else time.time())
    sid = ""
    sel = str(source or "").strip()
    if sel:
        matched = resolve_sources(cfg, sel)
        sid = str(matched[0]["id"]) if matched else sel
    try:
        since = now - int(days) * 86400 if days and int(days) > 0 else None
    except (TypeError, ValueError):
        since = None
    own = store is None
    st = store or Store(db_path())
    try:
        return st.search(query, source=sid, since_epoch=since, limit=limit)
    finally:
        if own:
            st.close()
