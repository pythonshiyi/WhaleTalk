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
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    saved_at TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    messages_json TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_saved ON sessions(saved_at DESC);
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
            # FTS5 trigram（支持中文子串检索）：旧 SQLite 无此分词器时降级为无 FTS（基础镜像仍工作）
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5("
                    "session_id UNINDEXED, seq UNINDEXED, role UNINDEXED, content, "
                    "tokenize='trigram')"
                )
            except sqlite3.Error:  # silent-except: 旧 SQLite 无 FTS5 trigram 时降级为无 FTS，基础会话镜像仍可用
                pass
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


# ── 会话 / 消息镜像 + FTS（P2-1：JSON 仍是主存储，SQLite 双写 + 全文检索加速）──────

def _message_text(content) -> str:
    """从消息 content（str / 多模态块列表）提取可检索文本。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, str):
                parts.append(b)
            elif isinstance(b, dict) and b.get("type") in ("text", "input_text") and b.get("text"):
                parts.append(str(b["text"]))
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


def _snippet(text: str, q: str, width: int = 60) -> str:
    flat = " ".join(str(text or "").split())
    low = flat.lower()
    idx = low.find(q.lower())
    if idx < 0:
        return flat[:width]
    start = max(0, idx - 20)
    end = min(len(flat), idx + len(q) + width - 20)
    return flat[start:end]


def upsert_session(rec: dict) -> bool:
    """写入/更新一条会话镜像（meta + messages）并重建该会话的 FTS 行；失败返回 False。"""
    if not _DB_PATH or not isinstance(rec, dict):
        return False
    sid = str(rec.get("id") or "").strip()
    if not sid:
        return False
    try:
        msgs = rec.get("messages") if isinstance(rec.get("messages"), list) else []
        meta = {k: v for k, v in rec.items() if k != "messages"}
        meta_json = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
        messages_json = json.dumps(msgs, ensure_ascii=False, separators=(",", ":"))
        with _LOCK:
            conn = _connect()
            try:
                conn.execute(
                    """INSERT INTO sessions(id, name, saved_at, meta_json, messages_json, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET
                         name=excluded.name, saved_at=excluded.saved_at,
                         meta_json=excluded.meta_json, messages_json=excluded.messages_json,
                         updated_at=excluded.updated_at""",
                    (sid, str(rec.get("name") or ""), str(rec.get("saved_at") or ""),
                     meta_json, messages_json, time.time()),
                )
                try:
                    conn.execute("DELETE FROM messages_fts WHERE session_id=?", (sid,))
                    rows = []
                    for i, m in enumerate(msgs):
                        if not isinstance(m, dict):
                            continue
                        text = _message_text(m.get("content"))
                        if text:
                            rows.append((sid, i, str(m.get("role") or ""), text))
                    if rows:
                        conn.executemany(
                            "INSERT INTO messages_fts(session_id, seq, role, content) VALUES (?, ?, ?, ?)",
                            rows,
                        )
                except sqlite3.Error:
                    pass  # FTS 表不可用（旧 SQLite）：仅保留会话镜像
                conn.commit()
                return True
            finally:
                conn.close()
    except Exception:
        return False


def record_session_if_configured(rec: dict) -> bool:
    if not _DB_PATH:
        return False
    return upsert_session(rec)


def get_session(session_id: str):
    """按 id 读取会话镜像（meta + messages）；不存在/未配置返回 None。"""
    if not _DB_PATH:
        return None
    sid = str(session_id or "").strip()
    if not sid:
        return None
    try:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT meta_json, messages_json FROM sessions WHERE id=?", (sid,)
            ).fetchone()
            if not row:
                return None
            data = json.loads(row["meta_json"])
            if not isinstance(data, dict):
                data = {}
            msgs = json.loads(row["messages_json"])
            data["messages"] = msgs if isinstance(msgs, list) else []
            return data
        finally:
            conn.close()
    except Exception:
        return None


def delete_session(session_id: str) -> bool:
    if not _DB_PATH:
        return False
    sid = str(session_id or "").strip()
    if not sid:
        return False
    try:
        with _LOCK:
            conn = _connect()
            try:
                conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
                try:
                    conn.execute("DELETE FROM messages_fts WHERE session_id=?", (sid,))
                except sqlite3.Error:  # silent-except: 无 FTS 表的降级库里会话镜像已删，FTS 清理可忽略
                    pass
                conn.commit()
                return True
            finally:
                conn.close()
    except Exception:
        return False


def sessions_count() -> int:
    if not _DB_PATH:
        return 0
    try:
        conn = _connect()
        try:
            row = conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()
            return int(row["n"] if row else 0)
        finally:
            conn.close()
    except Exception:
        return 0


def search_sessions(query: str, limit: int = 30):
    """全文检索消息镜像：FTS5 trigram 短语匹配（>=3 字符），短词/无 FTS 回退 LIKE。

    未配置 DB 或查询出错返回 None（调用方回退到 JSON 扫描）；正常返回命中列表（可为空）。
    """
    if not _DB_PATH:
        return None
    q = str(query or "").strip()
    if not q:
        return []
    lim = max(1, min(int(limit or 30), 300))
    try:
        conn = _connect()
        try:
            hits = []
            if len(q) >= 3:
                try:
                    phrase = '"' + q.replace('"', '""') + '"'
                    rows = conn.execute(
                        """SELECT f.session_id AS sid, f.seq AS seq, f.role AS role,
                                  f.content AS content, s.name AS name, s.saved_at AS saved_at
                           FROM messages_fts f JOIN sessions s ON s.id = f.session_id
                           WHERE messages_fts MATCH ?
                           ORDER BY s.saved_at DESC, f.seq ASC LIMIT ?""",
                        (phrase, lim),
                    ).fetchall()
                    for r in rows:
                        hits.append({
                            "session_id": r["sid"], "session_name": r["name"] or "未命名会话",
                            "index": int(r["seq"] or 0), "role": r["role"] or "",
                            "snippet": _snippet(r["content"], q), "time": "", "kind": "message",
                        })
                except sqlite3.Error:
                    hits = []
            if not hits:
                # LIKE 回退：短查询（trigram 需 >=3 字符）或 FTS 不可用 / FTS 未命中
                like = "%" + q.replace("%", "").replace("_", "") + "%"
                rows = conn.execute(
                    "SELECT id, name, saved_at, messages_json FROM sessions "
                    "WHERE messages_json LIKE ? ORDER BY saved_at DESC LIMIT 80",
                    (like,),
                ).fetchall()
                for r in rows:
                    try:
                        msgs = json.loads(r["messages_json"])
                    except Exception:
                        continue
                    for i, m in enumerate(msgs if isinstance(msgs, list) else []):
                        if not isinstance(m, dict):
                            continue
                        text = _message_text(m.get("content"))
                        if q.lower() in text.lower():
                            hits.append({
                                "session_id": r["id"], "session_name": r["name"] or "未命名会话",
                                "index": i, "role": str(m.get("role") or ""),
                                "snippet": _snippet(text, q),
                                "time": str(m.get("time") or ""), "kind": "message",
                            })
                            if len(hits) >= lim:
                                break
                    if len(hits) >= lim:
                        break
            return hits[:lim]
        finally:
            conn.close()
    except Exception:
        return None


def migrate_sessions_dir(directory: str) -> int:
    """把历史 sessions/*.json 幂等导入 SQLite（含 FTS）；返回成功写入条数。"""
    if not _DB_PATH or not directory or not os.path.isdir(directory):
        return 0
    count = 0
    try:
        names = [n for n in os.listdir(directory) if n.endswith(".json") and n != "sessions_index.json"]
    except Exception:
        return 0
    for name in sorted(names):
        path = os.path.join(directory, name)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        if not data.get("id"):
            data["id"] = name[:-5]
        if upsert_session(data):
            count += 1
    try:
        with _LOCK:
            conn = _connect()
            try:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES('sessions_migrated_at', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(time.time()),),
                )
                conn.commit()
            finally:
                conn.close()
    except Exception:  # silent-except: meta 写入失败不影响迁移结果
        pass
    return count
