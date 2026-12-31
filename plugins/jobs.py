"""宿主托管的插件后台任务账本（data/plugin_data/<id>/jobs.json）。

目标：插件 ``ctx.start_job`` 的进度/结果/取消请求由**宿主持久化**，worker 重载、
崩溃或宿主重启后仍可查询历史任务（running 的会被标记为 interrupted）；
不再随 worker 进程一起消失。

不负责重跑任务函数（插件代码只在 worker 进程里）：恢复/续跑由插件按需实现。
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

logger = logging.getLogger("whaletalk.plugins")

_LOCK = threading.RLock()
_MAX_JOBS = 200  # 每插件保留的最近任务条数（持久化账本，不是执行限制）
_MAX_OUTPUT = 40000
_TERMINAL = ("done", "error", "cancelled", "interrupted")


def _jobs_file(pid: str) -> str:
    import plugin_system as ps
    d = ps.plugin_data_dir(pid)
    return os.path.join(d, "jobs.json")


def _load(pid: str) -> List[Dict[str, Any]]:
    path = _jobs_file(pid)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return [j for j in data if isinstance(j, dict)] if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        logger.warning("读取插件任务账本失败 %s：%s", pid, e)
        return []


def _save(pid: str, jobs: List[Dict[str, Any]]) -> None:
    path = _jobs_file(pid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + f".tmp-{uuid.uuid4().hex[:6]}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(jobs[:_MAX_JOBS], f, ensure_ascii=False, default=str)
    os.replace(tmp, path)


def _public(job: Dict[str, Any]) -> Dict[str, Any]:
    """输出与 SDK PluginJob.snapshot() 对齐的结构（时间格式化为本地字符串）。"""
    data = copy.deepcopy(job)
    start = float(data.get("started_at") or 0.0)
    end = data.get("finished_at")
    end_f = float(end) if end else None
    data["elapsed_s"] = round(max(0.0, (end_f or time.time()) - start), 2) if start else 0.0
    if start:
        data["started_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(start))
    if end_f:
        data["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(end_f))
    else:
        data["finished_at"] = None
    data.setdefault("running", data.get("status") == "running")
    data["resumable"] = bool(data.get("resume_action")) and data.get("status") in (
        "interrupted", "error", "cancelled")
    return data


def create_job(pid: str, kind: str, meta: Optional[Dict[str, Any]] = None,
               resume_action: str = "") -> Dict[str, Any]:
    with _LOCK:
        jobs = _load(pid)
        now = time.time()
        job = {
            "id": "j" + uuid.uuid4().hex[:11],
            "plugin_id": pid,
            "kind": str(kind or "task"),
            "status": "running",
            "running": True,
            "phase": "queued",
            "message": "",
            "progress": None,
            "total": None,
            "steps": [],
            "output": "",
            "meta": dict(meta) if isinstance(meta, dict) else {},
            "resume_action": str(resume_action or "").strip(),
            "result": None,
            "error": "",
            "cancelled": False,
            "cancel_requested": False,
            "started_at": now,
            "finished_at": None,
        }
        jobs.insert(0, job)
        _save(pid, jobs)
        return _public(job)


def publish_job_event(pid: str, job: Optional[Dict[str, Any]], event: str = "") -> None:
    """把任务状态变化自动推送到插件界面（whale.on("job.progress"/"job.done")）。

    默认：运行中发 job.progress，终态发 job.done；失败不影响任务账本。
    """
    if not isinstance(job, dict) or not job:
        return
    try:
        from plugins import ui_events
        ev_name = str(event or ("job.progress" if job.get("running") else "job.done"))
        ui_events.publish(pid, ev_name, {
            "job": job, "job_id": job.get("id"), "kind": job.get("kind"),
            "status": job.get("status"), "phase": job.get("phase"),
            "progress": job.get("progress"), "total": job.get("total"),
            "message": job.get("message"), "error": job.get("error") or "",
            "resumable": bool(job.get("resumable")),
        })
    except Exception as e:  # noqa: BLE001 - 界面推送失败不影响任务账本
        logger.debug("推送任务界面事件失败 %s：%s", pid, e)


def _find(jobs: List[Dict[str, Any]], job_id: Optional[str] = None,
          kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if job_id:
        sid = str(job_id)
        for j in jobs:
            if str(j.get("id")) == sid:
                return j
        return None
    pool = [j for j in jobs if not kind or str(j.get("kind")) == str(kind)]
    if not pool:
        return None
    active = [j for j in pool if j.get("running")]
    return (active or pool)[0]


def update_job(pid: str, job_id: str, fields: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    if not isinstance(fields, dict):
        return None
    with _LOCK:
        jobs = _load(pid)
        job = _find(jobs, job_id=job_id)
        if job is None:
            return None
        for key in ("phase", "message", "progress", "total"):
            if key in fields:
                job[key] = fields[key]
        if "steps" in fields:
            steps = fields.get("steps")
            job["steps"] = [dict(x) if isinstance(x, dict) else str(x)
                            for x in (steps if isinstance(steps, list) else [])][:50]
        if "output" in fields:
            job["output"] = str(fields.get("output") or "")[-_MAX_OUTPUT:]
        _save(pid, jobs)
        return _public(job)


def finish_job(pid: str, job_id: str, *, status: str = "done", result: Any = None,
               error: str = "", cancelled: bool = False) -> Optional[Dict[str, Any]]:
    st = str(status or "").strip().lower()
    if st not in ("done", "error", "cancelled", "interrupted"):
        st = "cancelled" if cancelled else ("error" if error else "done")
    with _LOCK:
        jobs = _load(pid)
        job = _find(jobs, job_id=job_id)
        if job is None:
            return None
        job.update({
            "status": st,
            "running": False,
            "finished_at": time.time(),
            "result": result,
            "error": str(error or ""),
            "cancelled": bool(cancelled or st == "cancelled"),
        })
        _save(pid, jobs)
        return _public(job)


def mark_resumed(pid: str, job_id: str, resumed_by: str = "") -> Optional[Dict[str, Any]]:
    """宿主恢复任务成功发起后，把旧任务标为 resumed 并关联新任务 id。"""
    with _LOCK:
        jobs = _load(pid)
        job = _find(jobs, job_id=job_id)
        if job is None:
            return None
        job.update({
            "status": "resumed",
            "running": False,
            "cancelled": False,
            "finished_at": job.get("finished_at") or time.time(),
            "resumed_by": str(resumed_by or ""),
            "resumed_at": time.time(),
        })
        _save(pid, jobs)
        return _public(job)


def get_job(pid: str, job_id: Optional[str] = None, kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with _LOCK:
        job = _find(_load(pid), job_id=job_id, kind=kind)
        return _public(job) if job is not None else None


def list_jobs(pid: str, limit: int = 50) -> List[Dict[str, Any]]:
    try:
        n = max(1, int(limit or 50))
    except (TypeError, ValueError):
        n = 50
    with _LOCK:
        return [_public(j) for j in _load(pid)[:n]]


def cancel_job(pid: str, job_id: Optional[str] = None,
               kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """标记取消请求；运行中的任务等 worker 调 check_cancelled() 后收敛为 cancelled。"""
    with _LOCK:
        jobs = _load(pid)
        job = _find(jobs, job_id=job_id, kind=kind)
        if job is None:
            return None
        job["cancel_requested"] = True
        if not job.get("running") or job.get("status") != "running":
            # 已终止或孤儿任务：直接落为 cancelled
            job.update({"status": "cancelled", "running": False, "cancelled": True,
                        "finished_at": job.get("finished_at") or time.time()})
        _save(pid, jobs)
        return _public(job)


def is_cancel_requested(pid: str, job_id: str) -> bool:
    with _LOCK:
        job = _find(_load(pid), job_id=job_id)
        return bool(job and job.get("cancel_requested"))


def mark_interrupted(pid: str, reason: str = "插件进程退出") -> int:
    """把该插件仍在 running 的任务标记为 interrupted（worker 停止/崩溃/重载时调用）。"""
    with _LOCK:
        jobs = _load(pid)
        n = 0
        now = time.time()
        changed: List[Dict[str, Any]] = []
        for j in jobs:
            if j.get("running") or j.get("status") == "running":
                j.update({"status": "interrupted", "running": False, "finished_at": now,
                          "error": str(j.get("error") or reason)})
                n += 1
                changed.append(j)
        if n:
            _save(pid, jobs)
            for j in changed:
                publish_job_event(pid, _public(j), "job.done")
        return n


def mark_stale_interrupted(active_plugin_ids: Optional[set] = None, reason: str = "宿主重启，任务已中断") -> int:
    """启动时清理：把不属于当前存活 worker 的 running 任务标记为 interrupted。"""
    active = set(active_plugin_ids or ())
    try:
        import plugin_system as ps
        root = ps.plugins_root()
        if not os.path.isdir(root):
            return 0
        pids = [d for d in os.listdir(root)
                if os.path.isdir(os.path.join(root, d)) and not d.startswith(".")]
    except Exception as e:  # noqa: BLE001 - 启动清理失败不影响插件启动
        logger.warning("扫描插件任务账本失败：%s", e)
        return 0
    total = 0
    for pid in pids:
        if pid in active:
            continue
        total += mark_interrupted(pid, reason)
    return total
