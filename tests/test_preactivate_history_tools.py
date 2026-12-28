# -*- coding: utf-8 -*-
"""回归：会话历史里用过的工具必须从 smart_tools 首轮就带 schema。

事故（2026-12-28）：模型上一轮用 write_file 写完文件，下一轮首轮只给 activate_tools，
模型按习惯直接尝试调用 write_file（未加载），网关只返回 reasoning_content、
finish_reason=stop，既无正文也无 tool_calls，用户看到的是「只思考、不回复」。
"""
import types

import deepseek_client as dc
from chat.request import preactivate_history_tools


def test_preactivate_history_tools_picks_used_and_available_only():
    msgs = [
        {"role": "user", "content": "写一首歌"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": "{}"}},
            {"id": "c2", "type": "function", "function": {"name": "not_exists", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
        {"role": "assistant", "content": "完成"},
    ]
    activated = {"activate_tools"}
    out = preactivate_history_tools(msgs, activated, {"write_file", "read_file"})
    assert out is activated
    assert {"activate_tools", "write_file"} <= activated
    assert "not_exists" not in activated and "read_file" not in activated


def test_chat_first_round_includes_history_tool_schema():
    """真实走一遍 chat 请求装配：历史用过 write_file → 首轮 tools 就包含 write_file。"""
    def _chunk(content=None, finish=None):
        delta = types.SimpleNamespace(content=content, reasoning_content=None, tool_calls=None)
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(delta=delta, finish_reason=finish)], usage=None)

    def stream():
        yield _chunk(content="好的")
        yield _chunk(finish="stop")

    calls = []
    client = dc.DeepSeekClient(api_key="sk-test", base_url="https://api.deepseek.com")

    def fake_create(self, kw, attempts=3, stop_event=None, on_retry=None):
        calls.append(kw)
        return stream()

    client._create_with_retry = types.MethodType(fake_create, client)
    messages = [
        {"role": "user", "content": "写一首歌"},
        {"role": "assistant", "content": None, "reasoning_content": "要写文件", "tool_calls": [{
            "id": "c1", "type": "function",
            "function": {"name": "write_file", "arguments": "{}"},
        }]},
        {"role": "tool", "tool_call_id": "c1", "content": "已写入"},
        {"role": "user", "content": "再写一首"},
    ]
    out = []
    ok = client.chat(
        messages, tools_enabled=True, smart_tools=True, pure_chat=False,
        thinking="low", max_tokens=1024, on_content=out.append,
    )
    assert ok is True and "".join(out) == "好的"
    assert len(calls) == 1
    names = [t["function"]["name"] for t in calls[0].get("tools") or [] if t.get("function")]
    assert "activate_tools" in names
    assert "write_file" in names, "历史用过的 write_file 必须首轮就带 schema，否则模型只思考不输出"
