# -*- coding: utf-8 -*-
"""织网者 SQLite 存储：RecipeStore（配方/历史/质量基线/运行/结果/自愈/断点/快照）。"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid


_REVISION_KEEP = 10
SCHEMA_VERSION = 4


class RecipeStore:
    def __init__(self, data_dir):
        os.makedirs(str(data_dir or "."), exist_ok=True)
        self.path = os.path.join(str(data_dir or "."), "weaver.sqlite3")
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS recipes ("
                "id TEXT PRIMARY KEY, name TEXT, url TEXT, auth TEXT, data TEXT, "
                "created_at REAL, updated_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS recipe_revisions ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id TEXT, data TEXT, "
                "reason TEXT, created_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS runs ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id TEXT, url TEXT, ok INTEGER, "
                "count INTEGER, engine TEXT, healed INTEGER, duration_ms INTEGER, error TEXT, "
                "created_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS run_results ("
                "run_id INTEGER PRIMARY KEY, recipe_id TEXT, data TEXT, created_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS healing ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id TEXT, detail TEXT, created_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS snapshots ("
                "recipe_id TEXT PRIMARY KEY, data TEXT, updated_at REAL, etag TEXT, last_modified TEXT)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS run_checkpoints ("
                "key TEXT PRIMARY KEY, recipe_id TEXT, data TEXT, updated_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS state_store ("
                "ns TEXT, key TEXT, data TEXT, updated_at REAL, PRIMARY KEY (ns, key))")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS recipe_quality ("
                "recipe_id TEXT PRIMARY KEY, data TEXT, updated_at REAL)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS quality_history ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id TEXT, data TEXT, "
                "score REAL, rows INTEGER, created_at REAL)")
            cols = {str(r[1]) for r in self._conn.execute("PRAGMA table_info(snapshots)").fetchall()}
            if "etag" not in cols:
                self._conn.execute("ALTER TABLE snapshots ADD COLUMN etag TEXT")
            if "last_modified" not in cols:
                self._conn.execute("ALTER TABLE snapshots ADD COLUMN last_modified TEXT")
            try:
                cur_ver = int(self._conn.execute("PRAGMA user_version").fetchone()[0] or 0)
            except (TypeError, ValueError):
                cur_ver = 0
            if cur_ver < SCHEMA_VERSION:
                self._conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")

    def close(self):
        with self._lock:
            try:
                self._conn.close()
            # silent-except: 关闭 sqlite 连接失败不影响进程退出
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _recipe_id(recipe):
        rid = str(recipe.get("id") or "").strip()
        if not rid:
            rid = "r_" + time.strftime("%Y%m%d_%H%M%S", time.localtime()) + "_" + uuid.uuid4().hex[:8]
        return rid[:64]

    def save_recipe(self, recipe):
        if not isinstance(recipe, dict):
            raise ValueError("recipe 必须是对象")
        recipe = dict(recipe)
        recipe["id"] = self._recipe_id(recipe)
        now = time.time()
        recipe.setdefault("created_at", now)
        recipe["updated_at"] = now
        data = json.dumps(recipe, ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO recipes (id, name, url, auth, data, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "name=excluded.name, url=excluded.url, auth=excluded.auth, data=excluded.data, "
                "updated_at=excluded.updated_at",
                (recipe["id"], str(recipe.get("name") or ""), str(recipe.get("url") or ""),
                 str(recipe.get("auth") or ""), data, float(recipe["created_at"]), now))
        return recipe

    def get_recipe(self, rid):
        rid = str(rid or "").strip()
        with self._lock:
            row = self._conn.execute("SELECT data FROM recipes WHERE id=?", (rid,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["data"])
        except (TypeError, ValueError):
            return None

    def list_recipes(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, url, auth, updated_at, data FROM recipes "
                "ORDER BY updated_at DESC").fetchall()
        out = []
        for r in rows:
            tags = []
            try:
                data = json.loads(r["data"] or "{}")
                raw_tags = data.get("tags") if isinstance(data, dict) else None
                if isinstance(raw_tags, list):
                    tags = [str(t) for t in raw_tags if str(t).strip()][:10]
            except (TypeError, ValueError):
                tags = []
            out.append({"id": r["id"], "name": r["name"], "url": r["url"], "auth": r["auth"],
                        "tags": tags, "updated_at": r["updated_at"]})
        return out

    def delete_recipe(self, rid):
        rid = str(rid or "").strip()
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM recipes WHERE id=?", (rid,))
            self._conn.execute("DELETE FROM recipe_revisions WHERE recipe_id=?", (rid,))
            self._conn.execute("DELETE FROM snapshots WHERE recipe_id=?", (rid,))
            self._conn.execute("DELETE FROM run_checkpoints WHERE recipe_id=?", (rid,))
            self._conn.execute("DELETE FROM recipe_quality WHERE recipe_id=?", (rid,))
            self._conn.execute("DELETE FROM quality_history WHERE recipe_id=?", (rid,))
            self._conn.execute("DELETE FROM run_results WHERE recipe_id=?", (rid,))
        return cur.rowcount > 0

    def count_recipes(self):
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM recipes").fetchone()
        return int(row["n"] if row else 0)

    def push_revision(self, rid, recipe, reason=""):
        rid = str(rid or "").strip()
        if not rid or not isinstance(recipe, dict):
            return False
        data = json.dumps(recipe, ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO recipe_revisions (recipe_id, data, reason, created_at) VALUES (?,?,?,?)",
                (rid, data, str(reason or "")[:300], time.time()))
            self._conn.execute(
                "DELETE FROM recipe_revisions WHERE recipe_id=? AND id NOT IN ("
                "SELECT id FROM recipe_revisions WHERE recipe_id=? ORDER BY id DESC LIMIT ?)",
                (rid, rid, _REVISION_KEEP))
        return True

    def list_revisions(self, rid, limit=10):
        rid = str(rid or "").strip()
        try:
            limit = max(1, min(int(limit or 10), 50))
        except (TypeError, ValueError):
            limit = 10
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, recipe_id, reason, created_at FROM recipe_revisions "
                "WHERE recipe_id=? ORDER BY id DESC LIMIT ?", (rid, limit)).fetchall()
        return [dict(r) for r in rows]

    def get_revision(self, rev_id):
        try:
            rid = int(rev_id)
        except (TypeError, ValueError):
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT id, recipe_id, data, reason, created_at FROM recipe_revisions WHERE id=?",
                (rid,)).fetchone()
        if row is None:
            return None
        try:
            recipe = json.loads(row["data"])
        except (TypeError, ValueError):
            recipe = None
        return {"id": row["id"], "recipe_id": row["recipe_id"], "recipe": recipe,
                "reason": row["reason"], "created_at": row["created_at"]}

    def rollback_recipe(self, rid, rev_id=None):
        rid = str(rid or "").strip()
        if not rid:
            return None
        with self._lock:
            if rev_id is not None:
                try:
                    rid_int = int(rev_id)
                except (TypeError, ValueError):
                    return None
                row = self._conn.execute(
                    "SELECT data FROM recipe_revisions WHERE recipe_id=? AND id=?",
                    (rid, rid_int)).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT data FROM recipe_revisions WHERE recipe_id=? ORDER BY id DESC LIMIT 1",
                    (rid,)).fetchone()
        if row is None:
            return None
        try:
            recipe = json.loads(row["data"])
        except (TypeError, ValueError):
            return None
        if not isinstance(recipe, dict):
            return None
        recipe["id"] = rid
        return self.save_recipe(recipe)

    def add_run(self, record):
        rec = record if isinstance(record, dict) else {}
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO runs (recipe_id, url, ok, count, engine, healed, duration_ms, error, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (str(rec.get("recipe_id") or ""), str(rec.get("url") or ""),
                 1 if rec.get("ok") else 0, int(rec.get("count") or 0),
                 str(rec.get("engine") or ""), 1 if rec.get("healed") else 0,
                 int(rec.get("duration_ms") or 0), str(rec.get("error") or "")[:500], time.time()))
            return int(cur.lastrowid or 0)

    def list_runs(self, limit=20, recipe_id=""):
        try:
            limit = max(1, min(int(limit or 20), 200))
        except (TypeError, ValueError):
            limit = 20
        rid = str(recipe_id or "").strip()
        with self._lock:
            if rid:
                rows = self._conn.execute(
                    "SELECT r.id, r.recipe_id, r.url, r.ok, r.count, r.engine, r.healed, "
                    "r.duration_ms, r.error, r.created_at, "
                    "(SELECT 1 FROM run_results rr WHERE rr.run_id=r.id) AS has_result "
                    "FROM runs r WHERE r.recipe_id=? ORDER BY r.id DESC LIMIT ?",
                    (rid, limit)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT r.id, r.recipe_id, r.url, r.ok, r.count, r.engine, r.healed, "
                    "r.duration_ms, r.error, r.created_at, "
                    "(SELECT 1 FROM run_results rr WHERE rr.run_id=r.id) AS has_result "
                    "FROM runs r ORDER BY r.id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def save_run_result(self, run_id, recipe_id, items, keep=50):
        try:
            run_id = int(run_id)
            keep = max(1, min(int(keep or 50), 500))
        except (TypeError, ValueError):
            return False
        items_list = items if isinstance(items, list) else []
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO run_results (run_id, recipe_id, data, created_at) VALUES (?,?,?,?) "
                "ON CONFLICT(run_id) DO UPDATE SET recipe_id=excluded.recipe_id, "
                "data=excluded.data, created_at=excluded.created_at",
                (run_id, str(recipe_id or ""), json.dumps(items_list, ensure_ascii=False, default=str),
                 time.time()))
            self._conn.execute(
                "DELETE FROM run_results WHERE run_id NOT IN ("
                "SELECT id FROM runs ORDER BY id DESC LIMIT ?)", (keep,))
            self._conn.execute(
                "DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT ?)",
                (keep * 2,))
        return True

    def get_run_result(self, run_id):
        try:
            run_id = int(run_id)
        except (TypeError, ValueError):
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT run_id, recipe_id, data, created_at FROM run_results WHERE run_id=?",
                (run_id,)).fetchone()
        if row is None:
            return None
        try:
            items = json.loads(row["data"])
        except (TypeError, ValueError):
            items = []
        return {"run_id": row["run_id"], "recipe_id": row["recipe_id"],
                "items": items if isinstance(items, list) else [],
                "created_at": row["created_at"]}

    def delete_run(self, run_id):
        try:
            run_id = int(run_id)
        except (TypeError, ValueError):
            return False
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM run_results WHERE run_id=?", (run_id,))
            cur = self._conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
        return cur.rowcount > 0

    def latest_run_result(self, recipe_id):
        """返回某配方最近一次仍有持久化结果的 run 结果与元信息。"""
        rid = str(recipe_id or "").strip()
        if not rid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT rr.run_id, rr.recipe_id, rr.data, rr.created_at, "
                "r.ok, r.count, r.engine, r.url, r.created_at AS run_created_at "
                "FROM run_results rr JOIN runs r ON r.id = rr.run_id "
                "WHERE rr.recipe_id=? ORDER BY rr.run_id DESC LIMIT 1", (rid,)).fetchone()
        if row is None:
            return None
        try:
            items = json.loads(row["data"])
        except (TypeError, ValueError):
            items = []
        return {
            "run_id": row["run_id"], "recipe_id": row["recipe_id"],
            "items": items if isinstance(items, list) else [],
            "created_at": row["created_at"], "run_created_at": row["run_created_at"],
            "ok": bool(row["ok"]), "count": int(row["count"] or 0),
            "engine": str(row["engine"] or ""), "url": str(row["url"] or ""),
        }

    def list_datasets(self):
        """数据集元信息：每个配方的运行次数、最近运行与结果保留情况。"""
        out = []
        for rec in self.list_recipes():
            rid = str(rec.get("id") or "")
            with self._lock:
                agg = self._conn.execute(
                    "SELECT COUNT(*) AS n, SUM(CASE WHEN ok=1 THEN 1 ELSE 0 END) AS ok_n, "
                    "MAX(id) AS last_id FROM runs WHERE recipe_id=?", (rid,)).fetchone()
                last = self._conn.execute(
                    "SELECT id, url, ok, count, engine, duration_ms, error, created_at, "
                    "(SELECT 1 FROM run_results rr WHERE rr.run_id=runs.id) AS has_result "
                    "FROM runs WHERE recipe_id=? ORDER BY id DESC LIMIT 1", (rid,)).fetchone()
                res_cnt = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM run_results WHERE recipe_id=?", (rid,)).fetchone()
            last_row = None
            if last is not None:
                last_row = dict(last)
                last_row["ok"] = bool(last_row.get("ok"))
                last_row["has_result"] = bool(last_row.get("has_result"))
            rec2 = dict(rec)
            rec2.update({
                "run_count": int(agg["n"] if agg else 0),
                "ok_count": int(agg["ok_n"] if agg and agg["ok_n"] is not None else 0),
                "result_count": int(res_cnt["n"] if res_cnt else 0),
                "last_run": last_row,
            })
            out.append(rec2)
        return out

    def add_healing(self, recipe_id, changes):
        items = [str(c) for c in (changes or []) if str(c).strip()]
        if not items:
            return
        now = time.time()
        with self._lock, self._conn:
            for c in items[:20]:
                self._conn.execute("INSERT INTO healing (recipe_id, detail, created_at) VALUES (?,?,?)",
                                   (str(recipe_id or ""), c[:300], now))

    def list_healing(self, limit=20):
        try:
            limit = max(1, min(int(limit or 20), 200))
        except (TypeError, ValueError):
            limit = 20
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, recipe_id, detail, created_at FROM healing ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_snapshot(self, recipe_id):
        rid = str(recipe_id or "").strip()
        if not rid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT data, updated_at, etag, last_modified FROM snapshots WHERE recipe_id=?",
                (rid,)).fetchone()
        if row is None:
            return None
        try:
            raw = json.loads(row["data"])
        except (TypeError, ValueError):
            raw = []
        pages = {}
        if isinstance(raw, list):
            items = raw
        elif isinstance(raw, dict):
            items = raw.get("items") if isinstance(raw.get("items"), list) else []
            raw_pages = raw.get("pages") if isinstance(raw.get("pages"), dict) else {}
            for k, v in raw_pages.items():
                if not isinstance(v, dict):
                    continue
                pages[str(k)] = {
                    "items": v.get("items") if isinstance(v.get("items"), list) else [],
                    "etag": str(v.get("etag") or ""),
                    "last_modified": str(v.get("last_modified") or ""),
                    "next_url": str(v.get("next_url") or ""),
                    "url": str(v.get("url") or ""),
                }
        else:
            items = []
        return {
            "items": items,
            "updated_at": row["updated_at"],
            "etag": str(row["etag"] or ""),
            "last_modified": str(row["last_modified"] or ""),
            "pages": pages,
        }

    def save_snapshot(self, recipe_id, items, etag="", last_modified="", pages=None):
        rid = str(recipe_id or "").strip()
        if not rid:
            return False
        items_list = items if isinstance(items, list) else []
        if isinstance(pages, dict) and pages:
            page_data = {}
            for k, v in pages.items():
                if not isinstance(v, dict):
                    continue
                page_data[str(k)] = {
                    "items": v.get("items") if isinstance(v.get("items"), list) else [],
                    "etag": str(v.get("etag") or ""),
                    "last_modified": str(v.get("last_modified") or ""),
                    "next_url": str(v.get("next_url") or ""),
                    "url": str(v.get("url") or ""),
                }
            data = json.dumps({"items": items_list, "pages": page_data}, ensure_ascii=False)
        else:
            data = json.dumps(items_list, ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO snapshots (recipe_id, data, updated_at, etag, last_modified) "
                "VALUES (?,?,?,?,?) "
                "ON CONFLICT(recipe_id) DO UPDATE SET data=excluded.data, "
                "updated_at=excluded.updated_at, etag=excluded.etag, "
                "last_modified=excluded.last_modified",
                (rid, data, time.time(), str(etag or ""), str(last_modified or "")))
        return True

    def get_checkpoint(self, key):
        key = str(key or "").strip()
        if not key:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT recipe_id, data, updated_at FROM run_checkpoints WHERE key=?",
                (key,)).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["data"])
        except (TypeError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        data.setdefault("recipe_id", row["recipe_id"] or "")
        data["updated_at"] = row["updated_at"]
        return data

    def save_checkpoint(self, key, data, recipe_id=""):
        key = str(key or "").strip()
        if not key or not isinstance(data, dict):
            return False
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO run_checkpoints (key, recipe_id, data, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET recipe_id=excluded.recipe_id, "
                "data=excluded.data, updated_at=excluded.updated_at",
                (key, str(recipe_id or data.get("recipe_id") or ""),
                 json.dumps(data, ensure_ascii=False, default=str), time.time()))
        return True

    def delete_checkpoint(self, key):
        key = str(key or "").strip()
        if not key:
            return False
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM run_checkpoints WHERE key=?", (key,))
        return cur.rowcount > 0

    def get_quality(self, recipe_id):
        rid = str(recipe_id or "").strip()
        if not rid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT data, updated_at FROM recipe_quality WHERE recipe_id=?", (rid,)).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["data"])
        except (TypeError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        data["updated_at"] = row["updated_at"]
        return data

    def get_state(self, ns, key):
        ns = str(ns or "").strip()
        key = str(key or "").strip()
        if not ns or not key:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT data, updated_at FROM state_store WHERE ns=? AND key=?",
                (ns, key)).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["data"])
        except (TypeError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        data["updated_at"] = row["updated_at"]
        return data

    def set_state(self, ns, key, data):
        ns = str(ns or "").strip()
        key = str(key or "").strip()
        if not ns or not key or not isinstance(data, dict):
            return False
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO state_store (ns, key, data, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(ns, key) DO UPDATE SET data=excluded.data, "
                "updated_at=excluded.updated_at",
                (ns, key, json.dumps(data, ensure_ascii=False, default=str), time.time()))
        return True

    def save_quality(self, recipe_id, quality):
        rid = str(recipe_id or "").strip()
        if not rid or not isinstance(quality, dict):
            return False
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO recipe_quality (recipe_id, data, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(recipe_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                (rid, json.dumps(quality, ensure_ascii=False, default=str), time.time()))
        return True

    def add_quality_history(self, recipe_id, quality, keep=50):
        rid = str(recipe_id or "").strip()
        if not rid or not isinstance(quality, dict):
            return False
        try:
            keep = max(1, min(int(keep or 50), 200))
            score = float(quality.get("score") or 0.0)
            rows = int(quality.get("rows") or 0)
        except (TypeError, ValueError):
            return False
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO quality_history (recipe_id, data, score, rows, created_at) "
                "VALUES (?,?,?,?,?)",
                (rid, json.dumps(quality, ensure_ascii=False, default=str), score, rows,
                 time.time()))
            self._conn.execute(
                "DELETE FROM quality_history WHERE recipe_id=? AND id NOT IN ("
                "SELECT id FROM quality_history WHERE recipe_id=? ORDER BY id DESC LIMIT ?)",
                (rid, rid, keep))
        return True

    def list_quality_history(self, recipe_id, limit=20):
        rid = str(recipe_id or "").strip()
        try:
            limit = max(1, min(int(limit or 20), 100))
        except (TypeError, ValueError):
            limit = 20
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, data, score, rows, created_at FROM quality_history "
                "WHERE recipe_id=? ORDER BY id DESC LIMIT ?", (rid, limit)).fetchall()
        out = []
        for r in rows:
            try:
                q = json.loads(r["data"])
            except (TypeError, ValueError):
                q = {}
            out.append({"id": r["id"], "score": r["score"], "rows": r["rows"],
                        "created_at": r["created_at"], "quality": q if isinstance(q, dict) else {}})
        return out

    def stats(self):
        healed = 0
        snapshots = 0
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM healing").fetchone()
            healed = int(row["n"] if row else 0)
            row2 = self._conn.execute("SELECT COUNT(*) AS n FROM snapshots").fetchone()
            snapshots = int(row2["n"] if row2 else 0)
        return {"recipes": self.count_recipes(), "healing_events": healed,
                "snapshots": snapshots, "schema_version": SCHEMA_VERSION}
