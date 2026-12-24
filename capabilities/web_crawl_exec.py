"""web_crawl 能力包执行体（python 执行体，与 capabilities/web_crawl.json 同目录）。

三个动作：
  crawl_now(source, force, limit)  → 跑一轮增量采集（单源 / 全部启用源）
  search(query, source, days, limit) → 在已采集索引里检索，返回带来源与时间的命中片段
  health(source)                   → 信源健康表 + 处置动作 + 模板抽验样本

返回约定：成功为结构化 Markdown；失败以「错误：」开头（与内置工具契约一致）。
本文件只做参数归一与展示，业务逻辑全在仓库根 web_crawl/ 包（可被其它任务直接 import 复用）。
"""
from __future__ import annotations

import logging
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:  # 能力包由 capability._load_py_module 按文件加载，项目根不在 sys.path 时补上
    sys.path.insert(0, _ROOT)

logger = logging.getLogger("web_crawl.exec")


def _truthy(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v or "").strip().lower() in ("1", "true", "yes", "y", "on", "是")


def _int_or(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _day(epoch) -> str:
    if not epoch:
        return "未知时间"
    return time.strftime("%Y-%m-%d", time.gmtime(int(epoch)))


def _fmt_pct(v) -> str:
    return "—" if v is None else f"{v:.0%}"


def crawl_now(source="", force=False, limit=0, **kwargs) -> str:
    """跑一轮增量采集：入口 → 模板抽取 → 质量门 → 去重 → 落库 + FTS 索引 → 健康评估。"""
    try:
        from web_crawl import crawl
        res = crawl.run_once(source_ids=str(source or ""), force=_truthy(force), limit=_int_or(limit, 0))
    except Exception as e:  # noqa: BLE001 能力出口必须显式失败
        logger.exception("web_crawl crawl_now 失败")
        return f"错误：采集执行失败：{e}"

    results = res.get("results") or []
    if not results:
        return f"错误：没有匹配的信源（source={source!r}）；可用 data/web_crawl/sources.json 配置信源"

    ran = [r for r in results if not r.get("skipped")]
    skipped = [r for r in results if r.get("skipped")]
    lines = [f"## 网页采集完成（执行 {len(ran)} 个源，跳过 {len(skipped)} 个）", ""]
    for r in results:
        if r.get("skipped"):
            lines.append(f"- **{r.get('name')}**（{r.get('source_id')}）：跳过 — {r.get('reason')}")
            continue
        c = r.get("counts") or {}
        lines.append(f"### {r.get('name')}（{r.get('source_id')}）")
        lines.append(
            f"- 状态 **{r.get('status')}** · 发现 {c.get('discovered', 0)} · 成功请求 {c.get('fetched_ok', 0)} · "
            f"失败 {c.get('fetch_failed', 0)} · 新增 {c.get('new', 0)} · 更新 {c.get('updated', 0)} · "
            f"未变 {c.get('unchanged', 0)} · 近重复 {c.get('near_dup', 0)} · 拒收 {c.get('rejected', 0)} · "
            f"解析失败 {c.get('parse_failed', 0)}"
        )
        lines.append(f"- 耗时 {r.get('duration_ms', 0)}ms · 平均请求延迟 {r.get('avg_latency_ms', 0)}ms · "
                     f"健康判定 {r.get('health_status') or '—'} · 动作：{r.get('action') or '—'}")
        if r.get("notes"):
            lines.append(f"- 备注：{r.get('notes')}")
        samples = r.get("samples") or []
        if samples:
            lines.append("- 本轮新增样本（用于模板抽验）：")
            for i, s in enumerate(samples[:5], 1):
                lines.append(f"  {i}. {s.get('title', '')[:60]} — {s.get('url', '')}（{_day(s.get('published_at'))}）")
    idx = res.get("indexed") or {}
    lines += ["", f"索引现状：{idx.get('documents', 0)} 篇文档 / {idx.get('chunks', 0)} 个分块 · 库：{res.get('db')}"]
    return "\n".join(lines)


def search(query="", source="", days=0, limit=8, **kwargs) -> str:
    """在已采集索引里检索（中文按子串/短语，英文按词；可按来源与最近 N 天过滤）。"""
    q = str(query or "").strip()
    if not q:
        return "错误：query 不能为空（要检索的关键词）"
    try:
        from web_crawl import crawl
        hits = crawl.search_index(q, source=str(source or ""), days=_int_or(days, 0), limit=_int_or(limit, 8) or 8)
    except Exception as e:  # noqa: BLE001
        logger.exception("web_crawl search 失败")
        return f"错误：检索失败：{e}"
    if not hits:
        return (f"未在已采集索引中检索到「{q}」"
                f"（来源={source or '全部'}，最近 {days or '不限'} 天）。"
                "可先调用 p_web_crawl 采集，或换关键词 / 放宽来源与时间过滤。")
    scope = f"来源={source}" if source else "来源=全部"
    span = f"最近 {days} 天" if days else "时间不限"
    lines = [f"## 检索：{q}（命中 {len(hits)} 条 · {scope} · {span}）", ""]
    for i, h in enumerate(hits, 1):
        who = f" · {h['author']}" if h.get("author") else ""
        lines.append(f"{i}. **{h['title']}** — {h['source_id']}{who} · {_day(h.get('published_at'))}")
        lines.append(f"   {h['url']}")
        if h.get("snippet"):
            lines.append(f"   > {h['snippet']}")
    return "\n".join(lines)


def health(source="", **kwargs) -> str:
    """信源健康表：成功率 / 封禁率 / 解析失败率（模板漂移）/ 新增率 / 延迟 / 新鲜度 + 处置动作。"""
    try:
        from web_crawl import health as health_mod
        from web_crawl.config import db_path
        from web_crawl.store import Store
        rows = health_mod.health_report(source=str(source or ""))
        st = Store(db_path())
        try:
            idx = st.counts()
            tpl = {r["source_id"]: st.get_template_stat(r["source_id"]) for r in rows}
        finally:
            st.close()
    except Exception as e:  # noqa: BLE001
        logger.exception("web_crawl health 失败")
        return f"错误：健康表生成失败：{e}"
    if not rows:
        return f"错误：没有匹配的信源（source={source!r}）"

    lines = ["## 信源健康表", "", "| 信源 | 轮次 | 成功率 | 封禁率 | 解析失败率 | 新增率 | 平均延迟 | 新鲜度 | 判定 | 处置动作 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        fresh = "—" if r.get("freshness_hours") is None else f"{r['freshness_hours']:.1f}h"
        lines.append(
            f"| {r['name']}（{r['source_id']}） | {r['runs']} | {_fmt_pct(r['success_rate'])} | "
            f"{_fmt_pct(r['blocked_rate'])} | {_fmt_pct(r['parse_fail_rate'])} | {_fmt_pct(r['new_rate'])} | "
            f"{r['avg_latency_ms']}ms | {fresh} | {r['status']} | {r['action']} |"
        )
    lines += ["", f"索引现状：{idx.get('documents', 0)} 篇文档 / {idx.get('chunks', 0)} 个分块"]
    warn = [r for r in rows if r.get("level") in ("warn", "bad") or r.get("template_drift")]
    if warn:
        lines += ["", "### 需处理项"]
        for r in warn:
            t = tpl.get(r["source_id"]) or {}
            ne = t.get("field_nonempty") or {}
            if ne:
                lines.append(f"- **{r['name']}** 最近一轮字段非空率：" +
                             "、".join(f"{k}={v:.0%}" for k, v in ne.items()))
            for s in (t.get("samples") or [])[:3]:
                lines.append(f"  - 抽验样本（{s.get('reason')}）：{s.get('url')}")
    return "\n".join(lines)
