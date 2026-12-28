# -*- coding: utf-8 -*-
"""只输出 reasoning_content、没有正文与工具调用时，不得当作正常完成。"""
import deepseek_client as dc
from chat.loop import precheck_response


def _held(reasoning=""):
    return {"reasoning": reasoning, "content": "", "tool_calls": [], "refusal": ""}


def test_reasoning_only_is_retried_then_fails(monkeypatch):
    monkeypatch.setattr(dc, "MAX_EMPTY_RETRIES", 2)
    notices = []
    called = []

    def on_truncated(msg):
        called.append(msg)
        notices.append(msg)

    verdict, n = precheck_response(
        _held("我要写文件然后回答用户"), "stop", content="", reasoning="我要写文件然后回答用户",
        tool_calls=[], empty_retries=0, on_refusal=None, on_truncated=on_truncated,
    )
    assert verdict == "retry_empty" and n == 1 and not notices

    verdict2, n2 = precheck_response(
        _held("仍然只思考"), "stop", content="", reasoning="仍然只思考",
        tool_calls=[], empty_retries=1, on_refusal=None, on_truncated=on_truncated,
    )
    assert verdict2 == "retry_empty" and n2 == 2

    verdict3, n3 = precheck_response(
        _held("第三次只思考"), "stop", content="", reasoning="第三次只思考",
        tool_calls=[], empty_retries=2, on_refusal=None, on_truncated=on_truncated,
    )
    assert verdict3 == "stop_empty" and n3 == 2
    assert called and "思考过程" in called[-1]


def test_normal_content_still_ok(monkeypatch):
    monkeypatch.setattr(dc, "MAX_EMPTY_RETRIES", 2)
    verdict, n = precheck_response(
        _held("思考"), "stop", content="最终回复正文", reasoning="思考",
        tool_calls=[], empty_retries=0, on_refusal=None, on_truncated=None,
    )
    assert verdict == "ok" and n == 0


def test_tool_call_only_still_ok(monkeypatch):
    monkeypatch.setattr(dc, "MAX_EMPTY_RETRIES", 2)
    verdict, n = precheck_response(
        _held(""), "tool_calls", content="", reasoning="",
        tool_calls=[{"id": "1", "name": "get_date", "args": "{}"}], empty_retries=0,
        on_refusal=None, on_truncated=None,
    )
    assert verdict == "ok" and n == 0
