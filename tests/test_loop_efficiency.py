"""任务执行效率护栏回归：默认轮数预算、碎片探索提醒、预算耗尽收尾提示。"""
from __future__ import annotations

import time
import types

import deepseek_client as dc
import config_defaults as cd
import jobs
from chat.loop import ProgressGuard, compact_tool_history


def _chunk(tool_calls=None, content=None, finish=None):
    delta = types.SimpleNamespace(content=content, reasoning_content=None, tool_calls=tool_calls)
    choice = types.SimpleNamespace(delta=delta, finish_reason=finish)
    return types.SimpleNamespace(choices=[choice], usage=None)


def _tool_chunk(call_id, name="get_date", args="{}"):
    fn = types.SimpleNamespace(name=name, arguments=args)
    tc = types.SimpleNamespace(index=0, id=call_id, function=fn)
    return _chunk(tool_calls=[tc], finish="tool_calls")


def test_default_tool_round_budget_is_finite():
    assert cd.DEFAULT_CONFIG["max_tool_rounds"] == 24
    assert dc.MAX_TOOL_ROUNDS == 24


def test_legacy_unlimited_config_migrates_but_explicit_zero_preserved():
    import config_utils as cu

    legacy = dict(cd.DEFAULT_CONFIG)
    legacy["max_tool_rounds"] = 0
    legacy.pop("max_tool_rounds_explicit", None)
    out = cu.normalize_config(dict(legacy))
    assert out["max_tool_rounds"] == 24
    assert out["max_tool_rounds_explicit"] is False

    explicit = dict(legacy)
    explicit["max_tool_rounds_explicit"] = True
    out2 = cu.normalize_config(dict(explicit))
    assert out2["max_tool_rounds"] == 0
    assert out2["max_tool_rounds_explicit"] is True


def test_task_guide_contains_efficiency_rules():
    core = cd.TASK_QUALITY_CORE
    assert "read_file" in core and "edit_file" in core
    assert "read_file" in core and "edit_file" in core
    assert "_patch_*.py" not in core and "不要用 run_python" not in core
    assert "连续 5 轮没有实际产物落地" in core
    assert "create_plugin" in core and "plugin_manage" in core


def test_progress_guard_reminds_and_resets():
    g = ProgressGuard(threshold=5)
    calls = [{"name": "run_python"}, {"name": "read_file"}]
    assert [bool(g.check(calls)) for _ in range(6)] == [False, False, False, False, True, False]
    assert g.streak == 6
    # 出现产物类工具（edit_file/write_file/plugin_manage 等）立即清零
    assert g.check([{"name": "edit_file"}]) == ""
    assert g.streak == 0
    # 混合轮次中提到产物类工具也算有进展
    for _ in range(4):
        g.check(calls)
    assert g.check([{"name": "read_file"}, {"name": "write_file"}]) == ""
    assert g.streak == 0


def test_progress_notice_is_appended_to_tool_results(monkeypatch):
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    script = [[_tool_chunk(f"c{i}")] for i in range(5)] + [[_chunk(content="完成", finish="stop")]]
    calls = {"n": 0}
    recorded = []

    def fake_create(kw, attempts=3, stop_event=None):
        idx = calls["n"]
        calls["n"] += 1
        recorded.append(kw)
        return iter(script[min(idx, len(script) - 1)])

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    msgs = [{"role": "user", "content": "查五次日期"}]
    ok = client.chat(
        msgs, tools_enabled=True, enabled_tools=["get_date"], smart_tools=False,
        max_tool_rounds=8, thinking="none", max_tokens=64,
    )
    assert ok is True
    tool_msgs = [m for m in msgs if m.get("role") == "tool"]
    assert len(tool_msgs) == 5
    assert "[效率提醒]" not in tool_msgs[3]["content"]
    assert "[效率提醒]" in tool_msgs[4]["content"]
    assert "read_file" in tool_msgs[4]["content"] and "edit_file" in tool_msgs[4]["content"]
    # 预算 8 轮，前 6 轮（剩 >2）不应出现收尾提示
    assert not any("轮次预算" in str(m.get("content") or "") for m in recorded[0]["messages"])


def test_compact_tool_history_trims_old_results_only():
    msgs = [{"role": "system", "content": "sys"}]
    for i in range(12):
        msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": ("行内容" * 1500) + f"#{i}"})
    original_last = msgs[-1]["content"]
    original_first_tool = msgs[1 + 1]["content"]
    out = compact_tool_history(msgs, soft_chars=30000, keep_recent_tools=4, max_old_chars=800)
    assert out is not msgs
    # 最近 4 条工具结果保持原文
    assert out[-1]["content"] == original_last
    assert out[-3]["content"] == msgs[-3]["content"]
    # 更早的长结果被压成首尾摘要并带提示
    old = out[2]["content"]
    assert len(old) < 1200 and "旧工具结果已压缩" in old
    assert "#0" in old
    # 原列表不被修改（work 历史保留原文）
    assert msgs[2]["content"] == original_first_tool
    # 未超过软阈值时原样返回（同一对象）
    small = [{"role": "user", "content": "hi"}]
    assert compact_tool_history(small, soft_chars=30000) is small


def test_time_budget_soft_notice_injected(monkeypatch):
    # 预算 50ms；首轮请求前还没到期（不注入），首轮模型响应人为耗时 80ms 后到期 →
    # 第二轮请求带一次 [时间预算] 收尾提示（用真实 sleep 避免极小阈值受时钟粒度影响）
    monkeypatch.setattr(dc, "TASK_TIME_BUDGET", 0.05)
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    script = [[_tool_chunk("c0")], [_chunk(content="收尾完成", finish="stop")]]
    calls = {"n": 0}
    recorded = []

    def fake_create(kw, attempts=3, stop_event=None):
        idx = calls["n"]
        calls["n"] += 1
        recorded.append(kw)
        if idx == 0:
            time.sleep(0.08)
        return iter(script[min(idx, len(script) - 1)])

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    msgs = [{"role": "user", "content": "查个日期"}]
    ok = client.chat(
        msgs, tools_enabled=True, enabled_tools=["get_date"], smart_tools=False,
        max_tool_rounds=5, thinking="none", max_tokens=64,
    )
    assert ok is True
    # 极小时预算在首轮模型返回后即到期；后续请求应带 [时间预算] 收尾提示
    assert any("[时间预算]" in str(m.get("content") or "") for m in recorded[-1]["messages"])
    assert sum(1 for m in recorded[-1]["messages"] if "[时间预算]" in str(m.get("content") or "")) == 1


def test_job_record_has_model_wait_and_tool_time():
    class _J:
        id = "j-x"
        sid = "s-x"
        status = "done"
        created = 1000.0
        finished = 1012.5
        events = [
            (0, "tool_start", {"name": "read_file", "args": {}, "id": "c1"}),
            (1, "tool_duration", {"name": "read_file", "duration": "1.5", "id": "c1"}),
            (2, "tool", {"name": "read_file", "args": {}, "result": "好", "id": "c1"}),
            (3, "usage", {"prompt": 100, "completion": 20}),
            (4, "usage", {"prompt": 120, "completion": 30}),
        ]

    rec = jobs.build_record(_J(), user_text="测试", model="m")
    assert rec["duration_s"] == 12.5
    assert rec["tool_seconds"] == 1.5
    assert rec["model_wait_seconds"] == 11.0
    assert rec["model_rounds"] == 2


def test_budget_wrapup_notice_injected_near_limit(monkeypatch):
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    script = [[_tool_chunk(f"c{i}")] for i in range(8)]
    calls = {"n": 0}
    recorded = []

    def fake_create(kw, attempts=3, stop_event=None):
        idx = calls["n"]
        calls["n"] += 1
        recorded.append(kw)
        return iter(script[min(idx, len(script) - 1)])

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    msgs = [{"role": "user", "content": "一直查日期"}]
    notices = []
    ok = client.chat(
        msgs, tools_enabled=True, enabled_tools=["get_date"], smart_tools=False,
        max_tool_rounds=8, thinking="none", max_tokens=64,
        on_truncated=lambda t: notices.append(t),
    )
    assert ok is True
    assert calls["n"] == 8
    # 第 7、8 轮（剩 2、1 轮）请求中应带 [轮次预算] 收尾提示
    assert not any("轮次预算" in str(m.get("content") or "") for m in recorded[5]["messages"])
    for kw in recorded[6:8]:
        assert any("[轮次预算]" in str(m.get("content") or "") for m in kw["messages"])
    assert any("工具调用轮数已达上限" in t for t in notices)
