"""作业历史 / 执行轨迹 API 领域逻辑（从 api_server._g_v1_jobs 迁出）。

纯函数式处理：输入原始路径（可含 query）与依赖函数，返回 (HTTP 状态码, JSON 响应体)。
api_server 只保留薄路由适配，行为与迁移前完全一致：
  GET /v1/jobs?limit&session_id&status
  GET /v1/jobs/running
  GET /v1/jobs/<id>
  GET /v1/jobs/<id>/trace
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse


def _safe_int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def build_job_trace(rec: dict) -> dict:
    """把作业记录裁剪成前端轨迹视图（阶段时间线 + 工具步骤 + 用量）。"""
    rec = rec if isinstance(rec, dict) else {}
    return {
        "id": rec.get("id", ""),
        "session_id": rec.get("session_id", ""),
        "status": rec.get("status", ""),
        "started_at": rec.get("started_at", ""),
        "ended_at": rec.get("ended_at", ""),
        "duration_s": rec.get("duration_s", 0),
        "model": rec.get("model", ""),
        "user_text": rec.get("user_text", ""),
        "stages": rec.get("stages") or [],
        "steps": rec.get("steps") or [],
        "step_count": rec.get("step_count", 0),
        "failed_count": rec.get("failed_count", 0),
        "usage": rec.get("usage") or {},
        "error": rec.get("error", ""),
    }


def handle_jobs_get(raw_path: str, *, running_snapshot=None, safe_int=None) -> tuple[int, dict]:
    """处理 /v1/jobs 系列 GET 端点；依赖通过参数注入，便于单测与逐步替换 IO 层。"""
    u = urlparse(str(raw_path or ""))
    path = (u.path or "").rstrip("/")
    try:
        import jobs as jobs_mod
    except Exception:
        return 200, {"jobs": [], "summary": {"count": 0, "failed": 0, "seconds": 0}}

    _int = safe_int or _safe_int
    if path in ("/v1/jobs", ""):
        qs = parse_qs(u.query or "")
        limit = _int((qs.get("limit") or ["50"])[0])
        sid = (qs.get("session_id") or [""])[0]
        status = (qs.get("status") or [""])[0]
        recs = jobs_mod.list_jobs(limit=limit, session_id=sid, status=status)
        return 200, {"jobs": recs, "summary": jobs_mod.summary(recs)}

    if path == "/v1/jobs/running":
        snap = running_snapshot() if callable(running_snapshot) else []
        return 200, {"jobs": snap or []}

    if path.startswith("/v1/jobs/") and path.endswith("/trace"):
        jid = path[len("/v1/jobs/"):-len("/trace")]
        rec = jobs_mod.get_job(jid)
        if not rec:
            return 404, {"error": "job not found"}
        return 200, build_job_trace(rec)

    jid = path[len("/v1/jobs/"):] if path.startswith("/v1/jobs/") else ""
    rec = jobs_mod.get_job(jid)
    if not rec:
        return 404, {"error": "job not found"}
    return 200, rec
