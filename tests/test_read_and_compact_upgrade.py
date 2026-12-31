"""P0-1 / P2-1 / P2-3：read_file 分页上限、压缩结果短 id 回读、效率提醒不误伤只读核对。"""
from __future__ import annotations

import json
import re

import pytest

import deepseek_client as dc
from chat.loop import ProgressGuard, compact_tool_history


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    import permissions

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(permissions, "WORKSPACE_DIR", str(ws))
    return ws


def test_read_file_large_file_is_bounded_and_paginated(workspace, monkeypatch):
    target = workspace / "big_source.py"
    lines = [f"L{i:04d} " + ("x" * 80) for i in range(1, 2001)]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 默认不限长度：一次读取完整内容
    out = dc.read_file(str(target))
    assert "L0001" in out and "L2000" in out and "已截断" not in out

    # 显式配置上限时仍支持分页与续读
    monkeypatch.setattr(dc, "READ_FILE_MAX_BYTES", 100 * 1024)
    monkeypatch.setattr("agent_tools.tool_files.READ_FILE_MAX_BYTES", 100 * 1024)
    out = dc.read_file(str(target))
    assert "已截断" in out and "start_line=" in out
    assert "L0001" in out and "L2000" not in out


def test_code_limits_raised_for_long_context():
    # 0 = 不限（默认）
    assert dc.READ_FILE_MAX_BYTES == 0 or dc.READ_FILE_MAX_BYTES >= 100 * 1024
    assert dc._RESULT_INTO_CONTEXT_MAX == 0 or dc._RESULT_INTO_CONTEXT_MAX >= 100000
    assert dc.TOOL_HISTORY_SOFT_CHARS == 0 or dc.TOOL_HISTORY_SOFT_CHARS >= 250000
    import api_server
    assert api_server.MAX_MSG_CHARS == 0 or api_server.MAX_MSG_CHARS >= 500000


def test_read_file_small_file_is_not_truncated(workspace):
    p = workspace / "small.txt"
    p.write_text("hello\nworld\n", encoding="utf-8")
    out = dc.read_file(str(p))
    assert "hello" in out and "world" in out
    assert "已截断" not in out


def test_compact_history_hint_has_short_id_and_line_range(workspace):
    msgs = [{"role": "system", "content": "sys"}]
    for i in range(8):
        content = f"START{i}\n" + "\n".join(f"line-{i}-{j:03d}" for j in range(120)) + f"\nEND{i}"
        msgs.append({
            "role": "assistant", "content": "",
            "tool_calls": [{"id": f"c{i}", "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"}}],
        })
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": content})

    out = compact_tool_history(msgs, soft_chars=5000, keep_recent_tools=2, max_old_chars=400)
    old = out[2]["content"]
    assert "旧工具结果已压缩" in old and "全文已存盘" in old
    assert "read_file(path=\"compact:" in old and "start_line=" in old and "共" in old
    m = re.search(r"compact:([A-Za-z0-9_-]+)", old)
    assert m, old[:300]
    short_id = m.group(1)
    # 短 id 可直接分段回读全文，无需拼长绝对路径
    got = dc.read_file(f"compact:{short_id}", start_line=1, max_lines=5000)
    assert "START0" in got and "END0" in got
    assert "line-0-119" in got


def test_progress_guard_does_not_misfire_on_distinct_research_reads():
    g = ProgressGuard(threshold=5)
    for i in range(10):
        calls = [{"name": "read_file",
                  "args": json.dumps({"path": "main.py", "start_line": i * 100 + 1, "max_lines": 100})}]
        assert g.check(calls) == "", f"读到新行窗口的第 {i + 1} 轮不应触发效率提醒"
    assert g.streak == 0 and g.nudges == 0


def test_progress_guard_still_reminds_on_repeated_identical_reads():
    g = ProgressGuard(threshold=5)
    calls = [{"name": "read_file", "args": json.dumps({"path": "a.py", "start_line": 1, "max_lines": 100})}]
    notices = [g.check(calls) for _ in range(6)]
    assert any("[效率提醒]" in n for n in notices)
    # 运行测试属于实际进展，清零
    assert g.check([{"name": "run_tests", "args": "{}"}]) == ""
    assert g.streak == 0


def test_progress_guard_respects_research_step_type():
    g = ProgressGuard(threshold=2)
    calls = [{"name": "read_file"}]
    for _ in range(5):
        assert g.check(calls, step_type="research") == ""
