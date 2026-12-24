"""存储与检索层：SQLite 单文件（原文快照另存 gzip）+ FTS5(trigram) 索引。

表设计只服务一件事：让「已经抓过的」可增量、可去重、可回溯、可检索。
- documents：每 URL 一行（canonical_url 唯一），保存归一化正文 + 元数据 + 原文快照相对路径
- chunks / chunks_fts：正文分块与全文索引（trigram 分词，中文任意 ≥3 字子串可查）
- simhash_bands：SimHash-64 的 4 段 16bit 倒排，用于近重复粗筛
- runs：每源每轮的采集计数（健康表的数据来源）
- source_state：暂停/连续失败/最近运行
- templates：每个源最近一轮的字段非空率与抽验样本（模板漂移证据）
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timezone

from .config import DUP_HAMMING_THRESHOLD as DUP_HAMMING_DEFAULT

logger = logging.getLogger("web_crawl.store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id TEXT NOT NULL,
  url TEXT NOT NULL,
  canonical_url TEXT NOT NULL UNIQUE,
  external_id TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  content TEXT NOT NULL,
  author TEXT NOT NULL DEFAULT '',
  published_at INTEGER,
  lang TEXT NOT NULL DEFAULT '',
  fetched_at INTEGER NOT NULL,
  first_seen_at INTEGER NOT NULL,
  last_checked_at INTEGER NOT NULL,
  raw_hash TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  simhash INTEGER NOT NULL,
  snapshot TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_doc_source ON documents(source_id);
CREATE INDEX IF NOT EXISTS idx_doc_published ON documents(published_at);
CREATE INDEX IF NOT EXISTS idx_doc_external ON documents(source_id, external_id);

CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id INTEGER NOT NULL,
  idx INTEGER NOT NULL,
  text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunk_doc ON chunks(doc_id);

CREATE TABLE IF NOT EXISTS simhash_bands (
  doc_id INTEGER NOT NULL,
  band INTEGER NOT NULL,
  value INTEGER NOT NULL,
  PRIMARY KEY (doc_id, band)
);
CREATE INDEX IF NOT EXISTS idx_sh_band ON simhash_bands(band, value);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id TEXT NOT NULL,
  started_at INTEGER NOT NULL,
  finished_at INTEGER NOT NULL,
  duration_ms INTEGER NOT NULL,
  status TEXT NOT NULL,
  discovered INTEGER NOT NULL DEFAULT 0,
  fetched_ok INTEGER NOT NULL DEFAULT 0,
  fetch_failed INTEGER NOT NULL DEFAULT 0,
  new INTEGER NOT NULL DEFAULT 0,
  updated INTEGER NOT NULL DEFAULT 0,
  unchanged INTEGER NOT NULL DEFAULT 0,
  near_dup INTEGER NOT NULL DEFAULT 0,
  rejected INTEGER NOT NULL DEFAULT 0,
  parse_failed INTEGER NOT NULL DEFAULT 0,
  blocked INTEGER NOT NULL DEFAULT 0,
  avg_latency_ms INTEGER NOT NULL DEFAULT 0,
  notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_runs_source ON runs(source_id, id);

CREATE TABLE IF NOT EXISTS source_state (
  source_id TEXT PRIMARY KEY,
  paused_until INTEGER NOT NULL DEFAULT 0,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  last_run_at INTEGER NOT NULL DEFAULT 0,
  last_status TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS templates (
  source_id TEXT PRIMARY KEY,
  field_nonempty TEXT NOT NULL DEFAULT '{}',
  samples TEXT NOT NULL DEFAULT '[]',
  updated_at INTEGER NOT NULL DEFAULT 0,
  drift_flag INTEGER NOT NULL DEFAULT 0
);
"""

_RUN_INT_FIELDS = (
    "discovered", "fetched_ok", "fetch_failed", "new", "updated", "unchanged",
    "near_dup", "rejected", "parse_failed", "blocked", "avg_latency_ms",
)
_DOC_COLS = (
    "id", "source_id", "url", "canonical_url", "external_id", "title", "content", "author", "published_at",
    "lang", "fetched_at", "first_seen_at", "last_checked_at", "raw_hash", "content_hash",
    "simhash", "snapshot", "status",
)


class Store:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self.fts = self._init_fts()
        self.conn.commit()

    def _init_fts(self) -> str:
        """FTS5 可用则建索引表；trigram 优先（中文子串检索），退化 unicode61，再退化 LIKE。"""
        for tok in ("trigram", "unicode61"):
            try:
                self.conn.execute(
                    f"CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, tokenize='{tok}')"
                )
                return tok
            except sqlite3.OperationalError:
                continue
        logger.warning("SQLite 不支持 FTS5，检索退化为 LIKE 扫描：%s", self.path)
        return ""

    def close(self):
        try:
            self.conn.close()
        except sqlite3.Error:
            logger.exception("关闭 web_crawl 索引库失败")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    # ── 文档 ────────────────────────────────────────────────────────────

    def get_doc_by_url(self, canonical: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM documents WHERE canonical_url = ?", (canonical,)).fetchone()
        return dict(row) if row else None

    def get_doc_by_external(self, source_id: str, external_id: str) -> dict | None:
        """按 (源, 条目标识) 找已有文档：列表只给 id 不给 URL 的 API 源靠它提前命中重抓周期。"""
        ext = str(external_id or "")
        if not ext:
            return None
        row = self.conn.execute(
            "SELECT * FROM documents WHERE source_id = ? AND external_id = ? AND external_id != '' LIMIT 1",
            (source_id, ext),
        ).fetchone()
        return dict(row) if row else None

    def get_doc(self, doc_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return dict(row) if row else None

    def _insert_chunks(self, doc_id: int, chunks: list[str]):
        for idx, text in enumerate(chunks):
            cur = self.conn.execute("INSERT INTO chunks(doc_id, idx, text) VALUES (?,?,?)", (doc_id, idx, text))
            if self.fts:
                self.conn.execute("INSERT INTO chunks_fts(rowid, text) VALUES (?,?)", (cur.lastrowid, text))

    def _delete_chunks(self, doc_id: int):
        if self.fts:
            self.conn.execute("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE doc_id = ?)", (doc_id,))
        self.conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))

    def _insert_bands(self, doc_id: int, sh: int):
        u = int(sh) & ((1 << 64) - 1)
        for band in range(4):
            value = (u >> (16 * band)) & 0xFFFF
            self.conn.execute(
                "INSERT OR REPLACE INTO simhash_bands(doc_id, band, value) VALUES (?,?,?)",
                (doc_id, band, value),
            )

    def insert_doc(self, rec: dict, chunks: list[str]) -> int:
        cols = [c for c in _DOC_COLS if c != "id"]
        with self.conn:
            cur = self.conn.execute(
                f"INSERT INTO documents({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                tuple(rec.get(c) for c in cols),
            )
            doc_id = int(cur.lastrowid)
            self._insert_chunks(doc_id, chunks)
            self._insert_bands(doc_id, rec["simhash"])
        return doc_id

    def update_doc(self, doc_id: int, rec: dict, chunks: list[str]):
        cols = ["source_id", "url", "external_id", "title", "content", "author", "published_at", "lang",
                "fetched_at", "last_checked_at", "raw_hash", "content_hash", "simhash", "snapshot", "status"]
        with self.conn:
            self.conn.execute(
                f"UPDATE documents SET {', '.join(c + '=?' for c in cols)} WHERE id = ?",
                tuple(rec.get(c) for c in cols) + (doc_id,),
            )
            self._delete_chunks(doc_id)
            self.conn.execute("DELETE FROM simhash_bands WHERE doc_id = ?", (doc_id,))
            self._insert_chunks(doc_id, chunks)
            self._insert_bands(doc_id, rec["simhash"])

    def touch_doc(self, doc_id: int, now: int):
        with self.conn:
            self.conn.execute("UPDATE documents SET last_checked_at = ? WHERE id = ?", (now, doc_id))

    # ── 近重复粗筛 ──────────────────────────────────────────────────────

    def find_near_dup(self, sh: int, exclude_id: int = 0, threshold: int = DUP_HAMMING_DEFAULT) -> int | None:
        """16bit 分段倒排取候选 → 精确海明距离判定。命中返回已有文档 id。"""
        u = int(sh) & ((1 << 64) - 1)
        mask = (1 << 64) - 1
        seen = set()
        for band in range(4):
            value = (u >> (16 * band)) & 0xFFFF
            rows = self.conn.execute(
                "SELECT d.id, d.simhash FROM simhash_bands b JOIN documents d ON d.id = b.doc_id "
                "WHERE b.band = ? AND b.value = ? AND d.status = 'active' AND d.id != ? LIMIT 60",
                (band, value, exclude_id),
            ).fetchall()
            for row in rows:
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                if ((int(row["simhash"]) & mask) ^ u).bit_count() <= threshold:
                    return int(row["id"])
        return None

    # ── 运行记录 / 状态 / 模板自检 ─────────────────────────────────────

    def record_run(self, run: dict) -> int:
        cols = ["source_id", "started_at", "finished_at", "duration_ms", "status",
                *_RUN_INT_FIELDS, "notes"]
        with self.conn:
            cur = self.conn.execute(
                f"INSERT INTO runs({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                tuple(run.get(c) if c != "notes" else str(run.get(c) or "")[:2000] for c in cols),
            )
        return int(cur.lastrowid)

    def recent_runs(self, source_id: str, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM runs WHERE source_id = ? ORDER BY id DESC LIMIT ?", (source_id, max(1, int(limit)))
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def get_state(self, source_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM source_state WHERE source_id = ?", (source_id,)).fetchone()
        if row:
            return dict(row)
        return {"source_id": source_id, "paused_until": 0, "consecutive_failures": 0,
                "last_run_at": 0, "last_status": "", "note": ""}

    def upsert_state(self, source_id: str, **fields):
        cur = self.get_state(source_id)
        cur.update({k: v for k, v in fields.items() if k in cur and k != "source_id"})
        cols = ["source_id", "paused_until", "consecutive_failures", "last_run_at", "last_status", "note"]
        with self.conn:
            self.conn.execute(
                f"INSERT INTO source_state({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) "
                "ON CONFLICT(source_id) DO UPDATE SET " + ", ".join(f"{c}=excluded.{c}" for c in cols[1:]),
                tuple(cur.get(c) for c in cols),
            )

    def save_template_stat(self, source_id: str, field_nonempty: dict, samples: list, now: int, drift: bool):
        with self.conn:
            self.conn.execute(
                "INSERT INTO templates(source_id, field_nonempty, samples, updated_at, drift_flag) VALUES (?,?,?,?,?) "
                "ON CONFLICT(source_id) DO UPDATE SET field_nonempty=excluded.field_nonempty, "
                "samples=excluded.samples, updated_at=excluded.updated_at, drift_flag=excluded.drift_flag",
                (source_id, json.dumps(field_nonempty, ensure_ascii=False), json.dumps(samples, ensure_ascii=False),
                 now, 1 if drift else 0),
            )

    def get_template_stat(self, source_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM templates WHERE source_id = ?", (source_id,)).fetchone()
        if not row:
            return {"source_id": source_id, "field_nonempty": {}, "samples": [], "updated_at": 0, "drift_flag": 0}
        d = dict(row)
        try:
            d["field_nonempty"] = json.loads(d["field_nonempty"] or "{}")
        except ValueError:
            d["field_nonempty"] = {}
        try:
            d["samples"] = json.loads(d["samples"] or "[]")
        except ValueError:
            d["samples"] = []
        return d

    def latest_published(self, source_id: str) -> int | None:
        row = self.conn.execute(
            "SELECT MAX(published_at) AS p FROM documents WHERE source_id = ? AND status = 'active'", (source_id,)
        ).fetchone()
        return int(row["p"]) if row and row["p"] else None

    def counts(self) -> dict:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM documents WHERE status = 'active'").fetchone()
        c_row = self.conn.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()
        return {"documents": int(row["n"]) if row else 0, "chunks": int(c_row["n"]) if c_row else 0}

    # ── 检索 ────────────────────────────────────────────────────────────

    def search(self, query: str, source: str = "", since_epoch: int | None = None,
               until_epoch: int | None = None, limit: int = 8) -> list[dict]:
        q = str(query or "").strip()
        if not q:
            return []
        terms = [t for t in re.split(r"\s+", q) if t]
        try:
            lim = max(1, min(50, int(limit)))
        except (TypeError, ValueError):
            lim = 8
        where = ["d.status = 'active'"]
        params: list = []
        if source:
            where.append("d.source_id = ?")
            params.append(source)
        if since_epoch:
            where.append("d.published_at IS NOT NULL AND d.published_at >= ?")
            params.append(int(since_epoch))
        if until_epoch:
            where.append("d.published_at IS NOT NULL AND d.published_at <= ?")
            params.append(int(until_epoch))
        base_where = " AND ".join(where)

        rows: list[sqlite3.Row] = []
        used_fts = bool(self.fts) and all(len(t) >= 3 for t in terms)
        if used_fts:
            expr = " AND ".join('"' + t.replace('"', '""') + '"' for t in terms)
            try:
                rows = self.conn.execute(
                    "SELECT c.doc_id, c.idx, c.text, d.source_id, d.title, d.url, d.author, d.published_at, "
                    "d.lang, -bm25(chunks_fts) AS score "
                    "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN documents d ON d.id = c.doc_id "
                    f"WHERE chunks_fts MATCH ? AND {base_where} ORDER BY bm25(chunks_fts) ASC LIMIT ?",
                    [expr, *params, lim * 3],
                ).fetchall()
            except sqlite3.OperationalError:
                logger.exception("FTS 查询失败，回退 LIKE：%r", q)
                rows = []
        if not rows:
            like_parts = []
            like_params: list = []
            for t in terms:
                esc = t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                like_parts.append("c.text LIKE ? ESCAPE '\\'")
                like_params.append(f"%{esc}%")
            rows = self.conn.execute(
                "SELECT c.doc_id, c.idx, c.text, d.source_id, d.title, d.url, d.author, d.published_at, "
                "d.lang, 0.0 AS score "
                "FROM chunks c JOIN documents d ON d.id = c.doc_id "
                f"WHERE {' AND '.join(like_parts)} AND {base_where} LIMIT ?",
                [*like_params, *params, lim * 10],
            ).fetchall()

        results, seen = [], set()
        for row in rows:
            doc_id = int(row["doc_id"])
            if doc_id in seen:
                continue
            seen.add(doc_id)
            results.append({
                "doc_id": doc_id,
                "source_id": row["source_id"],
                "title": row["title"],
                "url": row["url"],
                "author": row["author"] or "",
                "published_at": row["published_at"],
                "lang": row["lang"] or "",
                "chunk_idx": int(row["idx"]),
                "score": round(float(row["score"]), 4),
                "snippet": make_snippet(row["text"], terms),
            })
            if len(results) >= lim:
                break
        return results


def make_snippet(text: str, terms: list[str], width: int = 90) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return ""
    pos = -1
    for t in terms:
        pos = s.lower().find(t.lower())
        if pos >= 0:
            break
    if pos < 0:
        return s[: width * 2] + ("…" if len(s) > width * 2 else "")
    start = max(0, pos - width // 2)
    end = min(len(s), pos + len(terms[0]) + width)
    return ("…" if start > 0 else "") + s[start:end] + ("…" if end < len(s) else "")


def utc_now() -> int:
    return int(time.time())


def iso_utc(epoch) -> str:
    if not epoch:
        return "未知"
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# ── 原文快照 ─────────────────────────────────────────────────────────────

def save_snapshot(snap_root: str, source_id: str, raw_hash: str, payload: str) -> str:
    """按内容哈希存 gzip 原文；同哈希已存在则复用。返回相对 snap_root 的路径。"""
    safe_sid = re.sub(r"[^0-9A-Za-z_.-]", "_", source_id or "src")
    rel = os.path.join(safe_sid, raw_hash[:2], raw_hash + ".raw.gz")
    full = os.path.join(snap_root, rel)
    if os.path.exists(full):
        return rel.replace("\\", "/")
    try:
        os.makedirs(os.path.dirname(full), exist_ok=True)
        tmp = full + ".tmp"
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            f.write(payload or "")
        os.replace(tmp, full)
    except OSError:
        logger.exception("原文快照写入失败：%s", full)
        return ""
    return rel.replace("\\", "/")
