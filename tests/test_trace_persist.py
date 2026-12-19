"""阶段轨迹持久化 / 作业 trace 字段回归（v3.35）。"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import api_server  # noqa: E402
import jobs  # noqa: E402


def _stage_ev(seq, phase, elapsed_ms, text=""):
    return (seq, "stage", {"phase": phase, "elapsed_ms": elapsed_ms, "text": text})


def test_save_session_persists_stages(tmp_path, monkeypatch):
    monkeypatch.setattr(api_server, "SESSIONS_DIR", str(tmp_path))
    monkeypatch.setattr(api_server, "_index_session_locked", lambda *a, **k: None)
    monkeypatch.setattr(api_server, "_save_session_index", lambda *a, **k: None)
    monkeypatch.setattr(api_server, "_index_session_file", lambda *a, **k: None)

    class H:
        _safe_sid = api_server._Handler._safe_sid

    h = H()
    stages = [
        {"phase": "connecting", "elapsed_ms": 0, "text": "连接模型网关"},
        {"phase": "planning", "elapsed_ms": 400, "text": "拆解任务"},
        {"phase": "thinking", "elapsed_ms": 1800},
        {"phase": "", "elapsed_ms": 1900},          # 空阶段丢弃
        {"phase": "writing", "elapsed_ms": -5},     # 负值归零
        "bad",                                       # 非 dict 丢弃
    ]
    sid, err = api_server._Handler._save_session(h, {
        "id": "stg1",
        "name": "阶段持久化",
        "messages": [
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "回答", "stages": stages},
        ],
    })
    assert err is None and sid == "stg1"
    loaded = api_server._Handler._load_session_messages(h, "stg1")
    saved = loaded["messages"][1]["stages"]
    assert [s["phase"] for s in saved] == ["connecting", "planning", "thinking", "writing"]
    assert [s["elapsed_ms"] for s in saved] == [0, 400, 1800, 0]
    assert saved[0]["text"] == "连接模型网关"


def test_jobs_fold_stages_and_record():
    events = [
        _stage_ev(0, "connecting", 0, "连接"),
        _stage_ev(1, "planning", 300, "规划"),
        _stage_ev(2, "tool", 2000, ""),
        (3, "reasoning", {"text": "x"}),   # 非 stage 忽略
    ]
    rows = jobs.fold_stages(events)
    assert [r["phase"] for r in rows] == ["connecting", "planning", "tool"]
    assert rows[1]["elapsed_ms"] == 300 and rows[1]["text"] == "规划"
    assert "text" not in rows[2]

    class _FakeJob:
        id = "tj1"
        sid = "s1"
        status = "done"
        created = 100.0
        finished = 103.0

    _FakeJob.events = events
    rec = jobs.build_record(_FakeJob(), user_text="hi", model="m")
    assert [s["phase"] for s in rec["stages"]] == ["connecting", "planning", "tool"]
    assert rec["stages"][2]["elapsed_ms"] == 2000
