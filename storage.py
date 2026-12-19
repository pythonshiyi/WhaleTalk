"""SQLite（WAL）存储层：第 4 轮 B 起步 —— 先承接作业记录（jobs）并保留 JSONL 兼容。

设计：
- 与现有 JSONL 并存（双写）：jobs.append_record 成功后尽力 upsert 到 SQLite；
  读取仍以 JSONL 为主，JSONL 找不到时回落 SQLite（便于后续纯 SQLite 读路径切换）；
- 不抛出到业务主链路：所有函数失败只返回 False/None/[]；
- 连接按操作创建（sqlite3 本身线程安全模型简单），配置时设置 WAL + NORMAL 同步；
- 迁移：migrate_jobs_jsonl(dir) 幂等导入历史 *.jsonl。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

_LOCK = threading.RLock()
_DB_PATH = ""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL DEFAULT '',
    ended_at TEXT NOT NULL DEFAULT '',
    duration_s REAL NOT NULL DEFAULT 0,
    model TEXT NOT NULL DEFAULT '',
    user_text TEXT NOT NULL DEFAULT '',
    step_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    record_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_session ON jobs(session_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_started ON jobs(started_at DESC);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""


def configure(db_path: str) -> str:
    """配置 SQLite 数据库路径并初始化表结构（WAL 模式）。"""
    global _DB_PATH
    path = os.path.abspath(str(db_path or ""))
    if not path:
        return ""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _LOCK:
        conn = sqlite3.connect(path, timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.executescript(_SCHEMA)
            conn.commit()
        finally:
            conn.close()
        _DB_PATH = path
    return path


def reset() -> None:
    """测试用：清除当前配置。"""
    global _DB_PATH
    with _LOCK:
        _DB_PATH = ""


def is_configured() -> bool:
    return bool(_DB_PATH)


def db_path() -> str:
    return _DB_PATH


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def journal_mode() -> str:
    if not _DB_PATH:
        return ""
    try:
        conn = _connect()
        try:
            row = conn.execute("PRAGMA journal_mode").fetchone()
            return str(row[0] if row else "")
        finally:
            conn.close()
    except Exception:
        return ""


def upsert_job(rec: dict) -> bool:
    """写入/更新一条作业记录；失败返回 False（不影响主流程）。"""
    if not _DB_PATH or not isinstance(rec, dict) or not rec.get("id"):
        return False
    try:
        jid = str(rec.get("id"))
        record_json = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
        with _LOCK:
            conn = _connect()
            try:
                conn.execute(
                    """INSERT INTO jobs
                       (id, session_id, status, started_at, ended_at, duration_s, model,
                        user_text, step_count, failed_count, record_json, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET
                         session_id=excluded.session_id, status=excluded.status,
                         started_at=excluded.started_at, ended_at=excluded.ended_at,
                         duration_s=excluded.duration_s, model=excluded.model,
                         user_text=excluded.user_text, step_count=excluded.step_count,
                         failed_count=excluded.failed_count, record_json=excluded.record_json,
                         updated_at=excluded.updated_at""",
                    (
                        jid, str(rec.get("session_id") or ""), str(rec.get("status") or ""),
                        str(rec.get("started_at") or ""), str(rec.get("ended_at") or ""),
                        float(rec.get("duration_s") or 0), str(rec.get("model") or ""),
                        str(rec.get("user_text") or ""), int(rec.get("step_count") or 0),
                        int(rec.get("failed_count") or 0), record_json, time.time(),
                    ),
                )
                conn.commit()
                return True
            finally:
                conn.close()
    except Exception:
        return False


def get_job(job_id: str):
    if not _DB_PATH:
        return None
    want = str(job_id or "").strip()
    if not want:
        return None
    try:
        conn = _connect()
        try:
            row = conn.execute("SELECT record_json FROM jobs WHERE id=?", (want,)).fetchone()
            if not row:
                return None
            data = json.loads(row["record_json"])
            return data if isinstance(data, dict) else None
        finally:
            conn.close()
    except Exception:
        return None


def list_jobs(limit: int = 50, session_id: str = "", status: str = "") -> list:
    if not _DB_PATH:
        return []
    try:
        lim = max(1, min(int(limit or 50), 500))
        sql = "SELECT record_json FROM jobs"
        where, params = [], []
        if str(session_id or "").strip():
            where.append("session_id=?")
            params.append(str(session_id).strip())
        if str(status or "").strip():
            where.append("status=?")
            params.append(str(status).strip())
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY started_at DESC, updated_at DESC LIMIT ?"
        params.append(lim)
        conn = _connect()
        try:
            rows = conn.execute(sql, params).fetchall()
            out = []
            for r in rows:
                try:
                    d = json.loads(r["record_json"])
                    if isinstance(d, dict):
                        out.append(d)
                except Exception:
                    continue
            return out
        finally:
            conn.close()
    except Exception:
        return []


def record_job_if_configured(rec: dict) -> bool:
    if not _DB_PATH:
        return False
    return upsert_job(rec)


def migrate_jobs_jsonl(directory: str) -> int:
    """把历史 jobs/*.jsonl 幂等导入 SQLite；返回成功写入条数。"""
    if not _DB_PATH or not directory or not os.path.isdir(directory):
        return 0
    count = 0
    try:
        names = [n for n in os.listdir(directory) if n.endswith(".jsonl")]
    except Exception:
        return 0
    for name in sorted(names):
        path = os.path.join(directory, name)
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(rec, dict) and rec.get("id") and upsert_job(rec):
                        count += 1
        except Exception:
            continue
    try:
        with _LOCK:
            conn = _connect()
            try:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES('jobs_migrated_at', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(time.time()),),
                )
                conn.commit()
            finally:
                conn.close()
    except Exception:  # silent-except: meta 写入失败不影响迁移结果
        pass
    return count
