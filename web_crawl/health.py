"""可观测层：每源健康表 + 明确处置动作（不是只出报表）。

判定只看最近 window_runs 轮；不足 min_runs_for_action 轮只「观察」。动作是封闭集合：
- 自动暂停（成功率过低）→ 写 source_state.paused_until，下一轮自动跳过；
- 模板漂移告警（解析失败率过高）→ 附抽验样本，等人改模板或改信源；
- 封禁/限流告警 → 调大 min_interval_minutes 或停用；
- 低产出建议停用（新增率长期过低）→ 「只保留 ROI 为正的源」的落地方式。
"""
from __future__ import annotations

import time

from .config import load_config, resolve_sources


def _rate(num, den):
    return (float(num) / float(den)) if den else None


def evaluate_health(store, src: dict, cfg: dict, now: int | None = None) -> dict:
    now = int(now if now is not None else time.time())
    h = cfg.get("health") or {}
    window = int(h.get("window_runs", 10) or 10)
    min_runs = int(h.get("min_runs_for_action", 3) or 3)
    sid = src["id"]
    state = store.get_state(sid)
    runs = store.recent_runs(sid, window)

    sum_fields = ("discovered", "fetched_ok", "fetch_failed", "new", "updated", "unchanged",
                  "near_dup", "rejected", "parse_failed", "blocked", "avg_latency_ms")
    totals = {f: sum(int(r.get(f) or 0) for r in runs) for f in sum_fields}
    attempts = totals["fetched_ok"] + totals["fetch_failed"]
    yield_pool = totals["new"] + totals["updated"] + totals["unchanged"] + totals["near_dup"]

    success_rate = _rate(totals["fetched_ok"], attempts)
    blocked_rate = _rate(totals["blocked"], attempts)
    parse_fail_rate = _rate(totals["parse_failed"], totals["fetched_ok"])
    new_rate = _rate(totals["new"], yield_pool)
    avg_latency = int(totals["avg_latency_ms"] / len(runs)) if runs else 0
    latest = store.latest_published(sid)
    freshness_hours = round(max(0.0, (now - latest) / 3600.0), 1) if latest else None

    out = {
        "source_id": sid,
        "name": src.get("name") or sid,
        "enabled": bool(src.get("enabled", True)),
        "runs": len(runs),
        "attempts": attempts,
        "success_rate": success_rate,
        "blocked_rate": blocked_rate,
        "parse_fail_rate": parse_fail_rate,
        "new_rate": new_rate,
        "avg_latency_ms": avg_latency,
        "freshness_hours": freshness_hours,
        "last_run_at": int(state.get("last_run_at") or 0),
        "paused_until": int(state.get("paused_until") or 0),
        "status": "idle",
        "level": "idle",
        "action": "尚未运行",
        "auto_pause": False,
        "template_drift": False,
    }
    if not src.get("enabled", True):
        out.update(status="disabled", level="idle", action="已停用（配置 enabled=false）")
        return out
    if now < out["paused_until"]:
        out.update(status="paused", level="warn",
                   action=f"自动暂停中，至 {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(out['paused_until']))}")
        return out
    if len(runs) < min_runs:
        out.update(status="observing", level="ok",
                   action=f"观察中（{len(runs)}/{min_runs} 轮，暂不处置）")
        return out

    min_success = float(h.get("min_success_rate", 0.5))
    if success_rate is not None and success_rate < min_success:
        out.update(status="unhealthy", level="bad", auto_pause=True,
                   action=f"自动暂停 {int(h.get('pause_minutes', 180))} 分钟：成功率 {success_rate:.0%} 低于阈值 {min_success:.0%}")
        return out
    if blocked_rate is not None and blocked_rate > float(h.get("blocked_rate_alert", 0.3)):
        out.update(status="blocked", level="warn",
                   action=f"疑似限流/封禁（{blocked_rate:.0%}）：调大 min_interval_minutes 或停用该源")
        return out
    if parse_fail_rate is not None and parse_fail_rate > float(h.get("parse_fail_rate_alert", 0.3)):
        out.update(status="template_drift", level="warn", template_drift=True,
                   action=f"模板漂移告警（解析失败率 {parse_fail_rate:.0%}）：重跑模板抽验或改用结构化入口")
        return out
    low_yield_runs = int(h.get("low_yield_min_runs", 5))
    if len(runs) >= low_yield_runs and new_rate is not None and new_rate < float(h.get("low_yield_new_rate", 0.02)):
        out.update(status="low_yield", level="warn",
                   action=f"低产出建议停用：最近 {len(runs)} 轮新增率 {new_rate:.1%}")
        return out
    out.update(status="healthy", level="ok", action="保持")
    return out


def health_report(cfg: dict | None = None, source: str = "", now: int | None = None, store=None) -> list[dict]:
    """所有（或指定）信源的健康行；不触发任何写操作（暂停状态由抓取结束时的评估落库）。"""
    from .store import Store

    cfg = cfg or load_config()
    now = int(now if now is not None else time.time())
    own = store is None
    st = store or Store(_db_path())
    try:
        return [evaluate_health(st, src, cfg, now) for src in resolve_sources(cfg, source)]
    finally:
        if own:
            st.close()


def _db_path() -> str:
    from .config import db_path
    return db_path()
