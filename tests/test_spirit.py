"""精灵 spirit 契约测试（临时数据目录）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import spirit  # noqa: E402


def _world(tmp):
    for sub in ("history/sessions", "workspace", "plugins", "task_plans"):
        os.makedirs(os.path.join(tmp, sub), exist_ok=True)
    open(os.path.join(tmp, "history", "sessions", "s1.json"), "w").write("{}")
    open(os.path.join(tmp, "workspace", "a.txt"), "w").write("x")
    os.makedirs(os.path.join(tmp, "plugins", "demo"), exist_ok=True)
    with open(os.path.join(tmp, "sessions_index.json"), "w", encoding="utf-8") as f:
        json.dump({"entries": {"s1": [0, 1, {"name": "测试", "saved_at": "2026-12-22T20:00:00"}]}}, f)
    return str(tmp)


def test_beats_traits_and_rest(tmp_path):
    sp = spirit.Spirit(_world(tmp_path), period=10)
    tr = sp.state["traits"]
    assert set(tr) == set(spirit.TRAIT_KEYS) and all(0.3 <= v <= 0.7 for v in tr.values())
    rec = sp.beat()
    assert rec["beat"] == 1 and rec["place"] in spirit.PLACES + ("rest",)
    st = json.load(open(sp.state_path, encoding="utf-8"))
    assert st["beats"] == 1 and "本子" in sp._rest_note()
    assert spirit.Spirit(str(tmp_path), period=10).state["traits"] == tr
    assert len(open(sp.journal_path, encoding="utf-8").read().splitlines()) == 1


def test_night_and_compact(tmp_path):
    sp = spirit.Spirit(_world(tmp_path), period=10)
    assert spirit.night_factor(12, 0.5) == 1.0 and spirit.night_factor(2, 0.5) == 5.5
    os.makedirs(os.path.dirname(sp.journal_path), exist_ok=True)
    with open(sp.journal_path, "w", encoding="utf-8") as f:
        for i in range(700):
            f.write(json.dumps({"ts": i, "beat": i, "place": "workspace", "saw": "x"}) + "\n")
    sp._compact_journal()
    lines = open(sp.journal_path, encoding="utf-8").read().strip().splitlines()
    assert len(lines) == spirit.JOURNAL_KEEP + 1 and '"past"' in lines[0]


def test_awake_sleep(tmp_path):
    assert spirit.awake(str(tmp_path), period=10) is True
    assert spirit.snapshot().get("awake") is True
    spirit.sleep(0.5)
    assert spirit.snapshot().get("awake") is False
    spirit.reset_for_tests()
