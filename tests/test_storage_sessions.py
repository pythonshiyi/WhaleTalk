"""P2-1：会话 SQLite 镜像 + FTS 检索 + 与会话落盘/删除钩子的联动。"""
import json

import pytest

import storage


@pytest.fixture
def db(tmp_path):
    old = storage.db_path()
    storage.reset()
    p = tmp_path / "whaletalk.db"
    storage.configure(str(p))
    yield p
    storage.reset()
    if old:
        storage.configure(old)


def _rec(sid="s1", name="歌词讨论", texts=("想写一首关于离别的歌", "副歌要有记忆点")):
    msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": t, "time": "12:00"}
            for i, t in enumerate(texts)]
    return {"id": sid, "name": name, "saved_at": "2026-12-20T12:00:00", "messages": msgs, "model": "deepseek-flash"}


def test_upsert_get_delete_roundtrip(db):
    rec = _rec()
    assert storage.record_session_if_configured(rec) is True
    got = storage.get_session("s1")
    assert got["name"] == "歌词讨论" and got["model"] == "deepseek-flash"
    assert [m["content"] for m in got["messages"]] == ["想写一首关于离别的歌", "副歌要有记忆点"]
    assert storage.sessions_count() == 1
    # 覆盖写（同 id 不重复、FTS 行重建）
    rec2 = _rec(texts=("新的主题：晚风",))
    rec2["name"] = "改名后"
    assert storage.upsert_session(rec2) is True
    assert storage.sessions_count() == 1
    assert storage.get_session("s1")["name"] == "改名后"
    assert storage.search_sessions("晚风")  # 新内容可检索
    assert not storage.search_sessions("离别")  # 旧 FTS 行已删除
    assert storage.delete_session("s1") is True
    assert storage.get_session("s1") is None
    assert storage.sessions_count() == 0


def test_fts_search_chinese_substring_and_short_query(db):
    storage.upsert_session(_rec("s1", "歌词讨论", ("想写一首关于离别的歌", "副歌要有记忆点，适合传唱")))
    storage.upsert_session(_rec("s2", "工作周报", ("本周完成了评测基线整理",)))
    # >=3 字符：FTS trigram 命中中文子串
    hits = storage.search_sessions("离别")
    assert hits and hits[0]["session_id"] == "s1" and hits[0]["session_name"] == "歌词讨论"
    assert "离别" in hits[0]["snippet"]
    # 2 字符短查询：LIKE 回退仍能命中（检索范围是消息正文，不含会话名）
    hits2 = storage.search_sessions("本周")
    assert any(h["session_id"] == "s2" for h in hits2)
    # 无命中返回空列表（而不是 None）
    assert storage.search_sessions("不存在的关键词xyz") == []


def test_migrate_sessions_dir_idempotent(tmp_path, db):
    sdir = tmp_path / "sessions"
    sdir.mkdir()
    (sdir / "s1.json").write_text(json.dumps(_rec("s1"), ensure_ascii=False), encoding="utf-8")
    (sdir / "s2.json").write_text(json.dumps(_rec("s2", "第二会话", ("迁移也能检索",)), ensure_ascii=False), encoding="utf-8")
    (sdir / "bad.json").write_text("{not json", encoding="utf-8")
    (sdir / "sessions_index.json").write_text("{}", encoding="utf-8")
    assert storage.migrate_sessions_dir(str(sdir)) == 2
    assert storage.sessions_count() == 2
    assert storage.migrate_sessions_dir(str(sdir)) == 2  # 幂等：同 id upsert
    assert storage.sessions_count() == 2
    assert storage.search_sessions("迁移也能")[0]["session_id"] == "s2"


def test_unconfigured_returns_safe_defaults():
    old = storage.db_path()
    storage.reset()
    try:
        assert storage.search_sessions("x") is None
        assert storage.get_session("x") is None
        assert storage.upsert_session({"id": "x"}) is False
        assert storage.sessions_count() == 0
    finally:
        if old:
            storage.configure(old)


def test_global_search_uses_fts_when_mirror_present(tmp_path, monkeypatch, db):
    """api/context._global_search 在镜像存在时走 FTS 并返回既有结果结构。"""
    import api_server
    sdir = tmp_path / "sessions"
    sdir.mkdir()
    monkeypatch.setattr(api_server, "SESSIONS_DIR", str(sdir))
    storage.upsert_session(_rec("s1", "歌词讨论", ("想写一首关于离别的歌",)))
    res = api_server._global_search("离别")
    assert res["results"] and res["results"][0]["session_id"] == "s1"
    assert set(res["results"][0]) >= {"session_id", "session_name", "index", "role", "snippet", "kind"}
