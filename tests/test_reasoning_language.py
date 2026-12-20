"""思考过程语言漂移护栏回归：提示词约束 + reasoning 尾部检测 + 下一轮临时提醒。"""
from __future__ import annotations

import types

import config_defaults as cd
import config_utils as cu
import deepseek_client as dc
from chat.loop import REASONING_LANGUAGE_NOTICE, reasoning_language_drift


def _chunk(tool_calls=None, content=None, reasoning=None, finish=None):
    delta = types.SimpleNamespace(
        content=content, reasoning_content=reasoning, tool_calls=tool_calls
    )
    choice = types.SimpleNamespace(delta=delta, finish_reason=finish)
    return types.SimpleNamespace(choices=[choice], usage=None)


def _tool_chunk(call_id, name="get_date", args="{}", reasoning=None):
    fn = types.SimpleNamespace(name=name, arguments=args)
    tc = types.SimpleNamespace(index=0, id=call_id, function=fn)
    return _chunk(tool_calls=[tc], reasoning=reasoning, finish="tool_calls")


def test_drift_detector_ignores_chinese_and_short_text():
    assert reasoning_language_drift("") is False
    assert reasoning_language_drift(None) is False
    assert reasoning_language_drift("Let me check.") is False, "短句不触发"
    zh = "我需要先读取插件系统文档，确认 manifest 字段和 SDK 调用约定，然后再决定怎么实现。"
    assert reasoning_language_drift(zh * 3) is False


def test_drift_detector_flags_english_tail_or_whole():
    mixed = "用户想要一个 AI 日报插件，我需要先确认插件系统的约定。" + (
        "Let me inspect plugin_system.py and whale_plugin.py to understand the manifest schema "
        "and how the backend bridge is invoked from the frontend UI. "
    ) * 2
    assert reasoning_language_drift(mixed) is True, "中文开头 + 英文长尾应判定漂移"
    pure = "Now I have enough about SDK. Let me check the bridge JS and plugin_system invoke timeout. " * 6
    assert reasoning_language_drift(pure) is True


def test_drift_detector_ignores_english_code_block_after_chinese():
    text = (
        "这个函数需要先判断参数是否为空，然后再返回结果。我准备按下面的写法修改，"
        "并检查所有调用点是否都传入了正确的参数。"
        * 3
        + "\n```python\ndef handle_request(payload, options=None):\n"
        "    if not payload:\n        return {'ok': False, 'error': 'empty payload'}\n"
        "    return {'ok': True, 'data': payload}\n```\n"
        "改完后再跑一次测试即可。"
    )
    assert reasoning_language_drift(text) is False


def test_prompts_require_chinese_thinking():
    assert "用中文思考和回答" in cd.DEFAULT_SYSTEM_PROMPT
    assert "用中文思考和回答" in cd.DIALOG_SYSTEM_PROMPT
    assert len(cd.DIALOG_SYSTEM_PROMPT) <= 600


def test_previous_default_prompt_upgrades_but_custom_preserved():
    out = cu._upgrade_legacy_system_prompt(cu._PREV_DEFAULT_PROMPT_V3320)
    assert out == cd.DEFAULT_SYSTEM_PROMPT
    custom = cu._PREV_DEFAULT_PROMPT_V3320 + "\n- 我的自定义规则"
    assert cu._upgrade_legacy_system_prompt(custom) == custom


def test_drift_notice_injected_next_round_only_and_not_persisted(monkeypatch):
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    english = (
        "Now I have enough about SDK. Let me check the bridge JS and plugin_system invoke timeout. "
    ) * 4
    chinese = "已经确认接口了，接下来取当前日期并整理结论，用中文把结果告诉用户。"
    script = [
        [_tool_chunk("c1", reasoning=english)],
        [_tool_chunk("c2", reasoning=chinese)],
        [_chunk(content="完成，今天是 2026-12-20。", finish="stop")],
    ]
    calls = {"n": 0}
    recorded = []

    def fake_create(kw, attempts=3, stop_event=None):
        idx = calls["n"]
        calls["n"] += 1
        recorded.append(kw)
        return iter(script[min(idx, len(script) - 1)])

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    msgs = [{"role": "user", "content": "查一下日期"}]
    ok = client.chat(
        msgs, tools_enabled=True, enabled_tools=["get_date"], smart_tools=False,
        max_tool_rounds=8, thinking="high", max_tokens=64,
    )
    assert ok is True and calls["n"] == 3
    # 第一轮请求无提醒；第二轮（上一轮英文漂移）带 [语言] 临时提醒
    assert not any("[语言]" in str(m.get("content") or "") for m in recorded[0]["messages"])
    lang_sys = [m["content"] for m in recorded[1]["messages"]
                if m.get("role") == "system" and "[语言]" in str(m.get("content") or "")]
    assert lang_sys == [REASONING_LANGUAGE_NOTICE]
    # 第二轮已恢复中文 → 第三轮不再提醒
    assert not any("[语言]" in str(m.get("content") or "") for m in recorded[2]["messages"])
    # 提醒只是临时请求注入，不写回会话历史
    assert not any("[语言]" in str(m.get("content") or "") for m in msgs)
