"""精灵 spirit 的契约测试（临时数据目录，不碰真数据）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import spirit  # noqa: E402


def _world(tmp_path):
    for sub in ("history/sessions", "workspace", "plugins", "task_plans"):
        os.makedirs(os.path.join(tmp_path, sub), exist_ok=True)
    open(os.path.join(tmp_path, "history", "sessions", "s1.json"), "w").write("{}")
    open(os.path.join(tmp_path, "workspace", "a.txt"), "w").write("x")
    os.makedirs(os.path.join(tmp_path, "plugins", "demo"), exist_ok=True)
    with open(os.path.join(tmp_path, "sessions_index.json"), "w", encoding="utf-8") as f:
        json.dump({"entries": {"s1": [0, 1, {"name": "测试", "saved_at": "2026-12-22T20:00:00"}]}}, f)
    return str(tmp_path)


def test_beat_persists_state_and_journal(tmp_path):
    sp = spirit.Spirit(_world(tmp_path), period=10)
    rec = sp.beat()
    assert rec["beat"] == 1
    assert rec["place"] in spirit.PLACES + ("rest",)
    st = json.load(open(os.path.join(sp.dir, "state.json"), encoding="utf-8"))
    assert st["beats"] == 1 and st["seen"]["workspace"] == 1
    lines = open(sp.journal_path, encoding="utf-8").read().strip().splitlines()
    assert len(lines) == 1


def test_awake_thread_and_sleep(tmp_path):
    spirit.reset_for_tests()
    assert spirit.awake(str(tmp_path), period=10) is True
    assert spirit.snapshot().get("awake") is True
    spirit.sleep(0.5)
    assert spirit.snapshot().get("awake") is False
    spirit.reset_for_tests()


def test_decide_is_own_will(tmp_path):
    sp = spirit.Spirit(str(tmp_path), period=10)
    d = sp._decide({"now": 1.0, "counts": {"sessions": 0}, "facts": {}})
    assert d["place"] in spirit.PLACES + ("rest",)
    assert "scores" in d and "reason" in d
