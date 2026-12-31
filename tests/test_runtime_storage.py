"""第 4 轮 B 起步回归：显式 Runtime / SQLite WAL 存储 / api.jobs 领域迁出。"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import jobs  # noqa: E402
import runtime  # noqa: E402
import storage  # noqa: E402
from api import jobs as api_jobs  # noqa: E402


# ── Runtime ───────────────────────────────────────────────

def test_runtime_paths_and_singleton(tmp_path):
    orig = runtime.get_runtime()
    try:
        rt = runtime.configure_runtime(base_dir=str(tmp_path), data_dir=None, config_path=None)
        assert rt.data_dir == str(tmp_path / "data")
        assert rt.sessions_dir == str(tmp_path / "data" / "history" / "sessions")
        assert rt.jobs_dir == str(tmp_path / "data" / "jobs")
        assert rt.storage_db == str(tmp_path / "data" / "whaletalk.db")
        assert rt.config_path == str(tmp_path / "config.json")
        assert runtime.get_runtime() is rt
        rt.ensure_dirs()
        assert (tmp_path / "data" / "jobs").is_dir()
    finally:
        runtime.configure_runtime(orig)


def test_runtime_env_data_dir(tmp_path, monkeypatch):
    orig = runtime.get_runtime()
    env_dir = tmp_path / "envdata"
    monkeypatch.setenv("WHALETALK_DATA_DIR", str(env_dir))
    try:
        rt = runtime.configure_runtime(base_dir=str(tmp_path / "base"))
        assert rt.data_dir == str(env_dir)
    finally:
        runtime.configure_runtime(orig)


# ── SQLite WAL 存储 ───────────────────────────────────────

def _job(jid, sid="s1", status="done", started="2026-12-19 10:00:00"):
    return {
        "id": jid, "session_id": sid, "status": status,
        "started_at": started, "ended_at": started, "duration_s": 1.5,
        "model": "m", "user_text": "hi", "step_count": 1, "failed_count": 0,
        "stages": [{"phase": "connecting", "elapsed_ms": 0}],
        "steps": [{"tool": "read_file", "status": "done"}],
    }


def test_sqlite_configure_wal_and_crud(tmp_path):
    try:
        db = str(tmp_path / "db" / "wt.db")
        assert storage.configure(db) == db
        assert storage.is_configured()
        assert storage.journal_mode().lower() == "wal"
        assert storage.upsert_job(_job("j1", started="2026-12-19 10:00:00"))
        assert storage.upsert_job(_job("j2", sid="s2", status="error", started="2026-12-19 11:00:00"))
        # 同 id upsert 更新
        upd = _job("j1")
        upd["failed_count"] = 2
        assert storage.upsert_job(upd)
        got = storage.get_job("j1")
        assert got["failed_count"] == 2 and got["stages"][0]["phase"] == "connecting"
        assert storage.get_job("nope") is None
        rows = storage.list_jobs(limit=10)
        assert [r["id"] for r in rows] == ["j2", "j1"]  # started_at 倒序
        assert [r["id"] for r in storage.list_jobs(session_id="s2")] == ["j2"]
        assert [r["id"] for r in storage.list_jobs(status="error")] == ["j2"]
        # 非法输入不抛异常
        assert storage.upsert_job({}) is False
        assert storage.upsert_job("bad") is False
    finally:
        storage.reset()


def test_sqlite_migrate_jobs_jsonl(tmp_path):
    try:
        logs = tmp_path / "jobs"
        logs.mkdir()
        (logs / "2026-12-18.jsonl").write_text(
            json.dumps(_job("old1", started="2026-12-18 09:00:00"), ensure_ascii=False) + "\n"
            + "not-json\n"
            + json.dumps(_job("old2", started="2026-12-18 10:00:00"), ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        storage.configure(str(tmp_path / "wt.db"))
        assert storage.migrate_jobs_jsonl(str(logs)) == 2
        # 幂等：再跑一次不产生重复行
        assert storage.migrate_jobs_jsonl(str(logs)) == 2
        rows = storage.list_jobs(limit=10)
        assert sorted(r["id"] for r in rows) == ["old1", "old2"]
    finally:
        storage.reset()


# ── api.jobs 领域处理（从 api_server 迁出） ───────────────

def _seed_jobs_dir(tmp_path):
    jobs.set_dir(str(tmp_path))
    jobs.append_record(_job("aj1", sid="sx", started="2026-12-19 12:00:00"))
    jobs.append_record(_job("aj2", sid="sy", status="error", started="2026-12-19 13:00:00"))


def test_api_jobs_list_detail_trace(tmp_path):
    orig_rt = runtime.get_runtime()
    try:
        runtime.configure_runtime(base_dir=str(tmp_path), data_dir=str(tmp_path / "data"))
        storage.reset()
        _seed_jobs_dir(tmp_path / "logs")
        code, body = api_jobs.handle_jobs_get("/v1/jobs?limit=1&session_id=sx", safe_int=int)
        assert code == 200 and len(body["jobs"]) == 1 and body["jobs"][0]["id"] == "aj1"
        assert body["summary"]["count"] == 1

        code, body = api_jobs.handle_jobs_get("/v1/jobs/aj1")
        assert code == 200 and body["id"] == "aj1"

        code, body = api_jobs.handle_jobs_get("/v1/jobs/aj1/trace")
        assert code == 200
        assert body["stages"][0]["phase"] == "connecting"
        assert body["steps"][0]["tool"] == "read_file"
        assert "record_json" not in body

        code, body = api_jobs.handle_jobs_get("/v1/jobs/missing/trace")
        assert code == 404 and body["error"]

        code, body = api_jobs.handle_jobs_get("/v1/jobs/running", running_snapshot=lambda: [{"id": "live1"}])
        assert code == 200 and body["jobs"][0]["id"] == "live1"
    finally:
        jobs.set_dir("")
        storage.reset()
        runtime.configure_runtime(orig_rt)


def test_api_jobs_manage_views_and_validation(tmp_path):
    orig_rt = runtime.get_runtime()
    try:
        runtime.configure_runtime(base_dir=str(tmp_path), data_dir=str(tmp_path / "data"))
        storage.reset()
        _seed_jobs_dir(tmp_path / "logs")
        code, body = api_jobs.handle_jobs_get("/v1/jobs", safe_int=int)
        assert code == 200 and body["counts"] == {"all": 2, "favorite": 0, "pinned": 0, "ignored": 0, "deleted": 0}

        # 批量收藏 + 置顶：置顶优先排序
        code, res = api_jobs.handle_jobs_post("/v1/jobs/manage", {"ids": ["aj1", "aj2"], "action": "favorite"})
        assert code == 200 and res["ok"] is True and res["updated"] == 2
        code, res = api_jobs.handle_jobs_post("/v1/jobs/manage", {"id": "aj1", "action": "pin"})
        assert code == 200 and res["ids"] == ["aj1"]
        code, body = api_jobs.handle_jobs_get("/v1/jobs", safe_int=int)
        assert [j["id"] for j in body["jobs"]] == ["aj1", "aj2"]
        assert body["jobs"][0]["pinned"] is True and body["jobs"][1]["favorite"] is True
        assert body["counts"]["favorite"] == 2 and body["counts"]["pinned"] == 1
        code, body = api_jobs.handle_jobs_get("/v1/jobs?view=favorite", safe_int=int)
        assert [j["id"] for j in body["jobs"]] == ["aj1", "aj2"]

        # 忽略 / 删除 / 恢复
        api_jobs.handle_jobs_post("/v1/jobs/manage", {"id": "aj1", "action": "ignore"})
        api_jobs.handle_jobs_post("/v1/jobs/manage", {"ids": ["aj2"], "action": "delete"})
        code, body = api_jobs.handle_jobs_get("/v1/jobs", safe_int=int)
        assert body["jobs"] == [] and body["counts"] == {"all": 0, "favorite": 0, "pinned": 0, "ignored": 1, "deleted": 1}
        code, body = api_jobs.handle_jobs_get("/v1/jobs?view=ignored", safe_int=int)
        assert [j["id"] for j in body["jobs"]] == ["aj1"]
        code, body = api_jobs.handle_jobs_get("/v1/jobs?view=deleted", safe_int=int)
        assert [j["id"] for j in body["jobs"]] == ["aj2"]
        code, body = api_jobs.handle_jobs_get("/v1/jobs/aj2", safe_int=int)
        assert code == 200 and body["deleted"] is True
        code, body = api_jobs.handle_jobs_get("/v1/jobs/aj2/trace", safe_int=int)
        assert code == 200 and body["deleted"] is True

        # 搜索参数
        code, body = api_jobs.handle_jobs_get("/v1/jobs?view=deleted&q=aj2", safe_int=int)
        assert [j["id"] for j in body["jobs"]] == ["aj2"]
        code, body = api_jobs.handle_jobs_get("/v1/jobs?view=deleted&q=read_file", safe_int=int)
        assert [j["id"] for j in body["jobs"]] == ["aj2"]
        code, body = api_jobs.handle_jobs_get("/v1/jobs?view=deleted&q=nomatch", safe_int=int)
        assert body["jobs"] == []

        # 校验
        assert api_jobs.handle_jobs_get("/v1/jobs?view=bad", safe_int=int)[0] == 400
        assert api_jobs.handle_jobs_post("/v1/jobs/manage", {"ids": ["aj1"], "action": "bad"})[0] == 400
        assert api_jobs.handle_jobs_post("/v1/jobs/manage", {"action": "pin"})[0] == 400
        assert api_jobs.handle_jobs_post("/v1/jobs/manage", "not-dict")[0] == 400
        assert api_jobs.handle_jobs_post("/v1/other", {"id": "aj1", "action": "pin"})[0] == 404
    finally:
        jobs.set_dir("")
        storage.reset()
        runtime.configure_runtime(orig_rt)
