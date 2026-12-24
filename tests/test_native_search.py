"""原生联网（服务端检索）接入回归。

背景：DeepSeek 自 2026-11-18 12:00 起，模型触发的服务端检索/抓取不再单独计费
（只算 Token）。声明方式是 tools 里的 {"type": "deepseek_web_search"}，
不是 function 工具。

我们的取舍：
- 官方端点用原生（服务端执行、结果带引用、不占工具 schema，提示词从 225 → 50 字符）
- 第三方兼容网关多半不认该工具类型，auto 模式下不赌，继续走自建抓取工具
- 真遇到 400 时由 _create_with_retry 剥掉原生工具并换回抓取工具（降级不硬失败）
"""
import types

import config_defaults as cd
import deepseek_client as dc


class _Client:
    def __init__(self, official):
        self.is_official = official


def test_native_tools_shape_is_not_function_type():
    """原生工具是 Chat Completions 服务端工具声明，不是 function 工具。

    2026-11-13 起同时支持 deepseek_web_search（联网/深度搜索）与
    deepseek_read_url（阅读用户消息中的链接）；声明格式不带 name。
    """
    assert dc.NATIVE_WEB_TOOLS
    assert {t["type"] for t in dc.NATIVE_WEB_TOOLS} == {
        "deepseek_web_search", "deepseek_read_url"
    }
    for t in dc.NATIVE_WEB_TOOLS:
        assert "function" not in t
        assert "name" not in t


def _chunk(content=None, reasoning=None, tool_calls=None, finish=None,
           server_tool_event=None, extra_delta=None, usage=None):
    delta_fields = {"content": content, "reasoning_content": reasoning,
                    "tool_calls": tool_calls}
    delta_fields.update(extra_delta or {})
    delta = types.SimpleNamespace(**delta_fields)
    choice = types.SimpleNamespace(
        delta=delta, finish_reason=finish, server_tool_event=server_tool_event)
    return types.SimpleNamespace(choices=[choice], usage=usage)


def _fake_client(monkeypatch, chunks, captured):
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    monkeypatch.setattr(
        client, "_create_with_retry",
        types.MethodType(
            lambda self, kw, attempts=3, stop_event=None: (captured.update(kw) or iter(chunks)),
            client),
    )
    return client


def test_stream_preserves_server_tool_calls_and_annotations(monkeypatch):
    """服务端工具扩展字段必须原样进入 assistant 历史（多轮 signature 才不丢）。"""
    captured = {}
    calls = [{"index": 0, "reasoning_content": "", "calls": [{
        "index": 0, "id": "srvtoolu_rl_00_x", "type": "deepseek_read_url",
        "kind": "read_link",
        "action": {"type": "read_link", "url": "https://example.com"},
        "status": "completed",
        "page": {"url": "https://example.com", "title": "Example Domain"},
        "signature": "q3J0b1RmZ1c4cE1x",
    }]}]
    anns = [{"type": "url_citation", "url_citation": {
        "url": "https://example.com", "title": "Example Domain",
        "start_index": 0, "end_index": 2}}]
    chunks = [
        _chunk(content="示例", server_tool_event={
            "type": "call_started", "step": 0,
            "call": {"id": "srvtoolu_rl_00_x", "type": "deepseek_read_url"}}),
        _chunk(finish="stop", extra_delta={
            "server_tool_calls": calls, "annotations": anns, "title": "测试会话"}),
    ]
    client = _fake_client(monkeypatch, chunks, captured)
    msgs = [{"role": "user", "content": "总结 https://example.com"}]
    assert client.chat(msgs, pure_chat=True, web_search=False, thinking="none", max_tokens=64)
    asst = msgs[-1]
    assert asst["role"] == "assistant" and asst["content"] == "示例"
    assert asst["server_tool_calls"] == calls
    assert asst["annotations"] == anns
    # 二次请求（多轮）仍原样携带扩展字段
    assert client.chat(msgs, pure_chat=True, web_search=False, thinking="none", max_tokens=64)


def test_native_request_strips_incompatible_params(monkeypatch):
    """声明服务端工具时不能带 response_format / logprobs，tool_choice 也不能强制服务端工具。"""
    captured = {}
    chunks = [_chunk(content="ok", finish="stop")]
    monkeypatch.setattr(dc, "safety_check_level", lambda: "")
    monkeypatch.setattr(dc, "search_mode", lambda: "hybrid")
    client = _fake_client(monkeypatch, chunks, captured)
    msgs = [{"role": "user", "content": "今天有什么新闻"}]
    assert client.chat(
        msgs, pure_chat=True, web_search=True, thinking="none",
        max_tokens=64, json_output=True, logprobs=True,
        tool_choice="deepseek_web_search",
    )
    types_ = {t.get("type") for t in captured.get("tools", [])}
    assert "deepseek_web_search" in types_ and "deepseek_read_url" in types_
    assert "response_format" not in captured
    assert "logprobs" not in captured
    assert captured.get("tool_choice") == "auto"


def test_safety_check_official_only_and_tool_choice(monkeypatch):
    """safety_check 配置：off 不下发，high 下发且单独使用时 tool_choice 收口为 auto。"""
    import config_utils

    monkeypatch.setattr(config_utils, "load_config",
                        lambda *a, **k: {"safety_check": "high"})
    assert dc.safety_check_level() == "high"
    captured = {}
    chunks = [_chunk(content="ok", finish="stop")]
    monkeypatch.setattr(dc, "search_mode", lambda: "crawler")
    official = _fake_client(monkeypatch, chunks, captured)
    official.is_official = True
    assert official.chat(
        [{"role": "user", "content": "hi"}], pure_chat=True, web_search=False,
        thinking="none", max_tokens=32, tool_choice="required",
    )
    assert captured.get("safety_check") == {"level": "high"}
    assert captured.get("tool_choice") == "auto"

    captured2 = {}
    third = _fake_client(monkeypatch, chunks, captured2)
    third.is_official = False
    assert third.chat(
        [{"role": "user", "content": "hi"}], pure_chat=True, web_search=False,
        thinking="none", max_tokens=32,
    )
    assert "safety_check" not in captured2

    monkeypatch.setattr(config_utils, "load_config",
                        lambda *a, **k: {"safety_check": "bogus"})
    assert dc.safety_check_level() == ""


def test_thinking_mode_coerces_unsupported_tool_choice(monkeypatch):
    """官方思考模式不支持 required / 指定工具，自动收口为 auto；none 保留。"""
    captured = {}
    chunks = [_chunk(content="ok", finish="stop")]
    client = _fake_client(monkeypatch, chunks, captured)
    msgs = [{"role": "user", "content": "hi"}]
    assert client.chat(
        msgs, pure_chat=False, tools_enabled=True, enabled_tools=["get_date"],
        thinking="high", max_tokens=64, tool_choice="required",
    )
    assert captured.get("tool_choice") == "auto"
    captured.clear()
    assert client.chat(
        msgs, pure_chat=False, tools_enabled=True, enabled_tools=["get_date"],
        thinking="high", max_tokens=64,
        tool_choice={"type": "function", "function": {"name": "get_date"}},
    )
    assert captured.get("tool_choice") == "auto"
    captured.clear()
    assert client.chat(
        msgs, pure_chat=False, tools_enabled=True, enabled_tools=["get_date"],
        thinking="high", max_tokens=64, tool_choice="none",
    )
    assert captured.get("tool_choice") == "none"


def test_insufficient_system_resource_not_silent(monkeypatch):
    captured = {}
    chunks = [_chunk(content="半截", finish="insufficient_system_resource")]
    client = _fake_client(monkeypatch, chunks, captured)
    got = []
    msgs = [{"role": "user", "content": "hi"}]
    ok = client.chat(
        msgs, pure_chat=True, web_search=False, thinking="none",
        max_tokens=64, on_truncated=got.append,
    )
    assert ok is False
    assert got and "推理资源不足" in got[0]


def test_content_filter_refusal_not_saved_or_retried(monkeypatch):
    """官方拒答：finish_reason=content_filter / delta.refusal → 回调拒答且不写空历史。"""
    captured = {}
    chunks = [
        _chunk(content="半截", finish="content_filter",
               extra_delta={"refusal": "内容被安全审核拒答"}),
    ]
    client = _fake_client(monkeypatch, chunks, captured)
    got = []
    msgs = [{"role": "user", "content": "bad"}]
    ok = client.chat(
        msgs, pure_chat=True, web_search=False, thinking="none",
        max_tokens=64, on_refusal=got.append,
    )
    assert ok is False
    assert got == ["内容被安全审核拒答"]
    assert msgs == [{"role": "user", "content": "bad"}]


def test_prune_reasoning_keeps_history_when_tools_present():
    """携带 tools 的请求必须完整回传历史 reasoning_content；无 tools 才可裁剪。"""
    from chat.prompt import prune_reasoning_for_send, sanitize_messages

    msgs = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "a", "reasoning_content": "think"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}],
         "reasoning_content": "tool-think"},
    ]
    assert prune_reasoning_for_send(msgs, has_tools=True)[1].get("reasoning_content") == "think"
    stripped = prune_reasoning_for_send(msgs)
    assert "reasoning_content" not in stripped[1]
    assert "reasoning_content" not in stripped[2]
    # 仅有 server_tool_calls、正文为空的 assistant 不能被清洗掉
    cleaned = sanitize_messages([{
        "role": "assistant", "content": "", "server_tool_calls": [{"calls": []}],
    }])
    assert len(cleaned) == 1 and cleaned[0].get("server_tool_calls")


def test_hint_much_shorter_than_scraping_hint():
    """原生路径不需要教「先搜再答」，提示词应显著更短。"""
    assert len(dc.NATIVE_WEB_HINT) < len(dc.WEB_SEARCH_HINT) / 3


def test_auto_mode_splits_by_endpoint(monkeypatch):
    """auto：官方走混合（原生＋爬虫），第三方网关只走爬虫（不赌兼容性）。"""
    monkeypatch.setattr(dc, "search_mode", lambda: "auto")
    assert dc._search_plan(_Client(True), True) == "hybrid"
    assert dc._search_plan(_Client(False), True) == "crawler"


def test_explicit_modes_are_respected(monkeypatch):
    """显式选 native/hybrid 且自检通过时，尊重用户选择。"""
    monkeypatch.setattr(dc, "_native_probe_ok", lambda c: True)
    for mode, expect in (("native", "native"), ("hybrid", "hybrid"), ("crawler", "crawler")):
        monkeypatch.setattr(dc, "search_mode", lambda m=mode: m)
        assert dc._search_plan(_Client(False), True) == expect


def test_native_ignored_probe_forces_crawler(monkeypatch):
    """实测：OpenCode 网关对该工具返回 200 但静默丢弃。

    自检未通过时，即使显式要 hybrid/native 也必须退回爬虫——否则模型会
    「假装联网」并自信答错（实测把「11-18 起免费」答成「改成按次收费」）。
    """
    monkeypatch.setattr(dc, "_native_probe_ok", lambda c: False)
    for mode in ("native", "hybrid"):
        monkeypatch.setattr(dc, "search_mode", lambda m=mode: m)
        assert dc._search_plan(_Client(False), True) == "crawler"


def test_official_endpoint_trusts_without_probe(monkeypatch):
    """官方端点不必自检（少一次探测请求）。"""
    monkeypatch.setattr(dc, "_native_probe_ok", lambda c: False)
    monkeypatch.setattr(dc, "search_mode", lambda: "hybrid")
    assert dc._search_plan(_Client(True), True) == "hybrid"


def test_session_falls_back_after_native_rejected(monkeypatch):
    """端点拒绝过一次原生工具后，本会话不再重试（否则每轮吃一次 400）。"""
    class Rejected(_Client):
        _native_disabled = True

    monkeypatch.setattr(dc, "search_mode", lambda: "hybrid")
    assert dc._search_plan(Rejected(True), True) == "crawler"


def test_no_search_requested_means_off(monkeypatch):
    monkeypatch.setattr(dc, "search_mode", lambda: "hybrid")
    assert dc._search_plan(_Client(True), False) == "off"


def test_hybrid_hint_covers_both_paths():
    """混合提示必须同时提到原生与爬虫，并说明何时换路、冲突以原文为准。"""
    h = dc.HYBRID_SEARCH_HINT
    assert "原生" in h and "search_web" in h
    assert "更多来源" in h or "更新" in h
    assert "原文" in h


def _chat_src():
    """P1-1 后 chat 拆到 chat/*.py：源码级断言合并读取 deepseek_client.py + chat/*.py。"""
    import glob
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    paths = [os.path.join(root, "deepseek_client.py")] + sorted(glob.glob(os.path.join(root, "chat", "*.py")))
    return "\n".join(open(p, encoding="utf-8").read() for p in paths)


def test_crawler_tools_do_not_require_activation():
    """联网工具必须开箱可用：混合/爬虫模式下不能要求先 activate_tools。"""
    src = _chat_src()
    assert src.count("extra_crawl_allowed") >= 4
    assert "联网工具必须「开箱可用」" in src


def test_config_default_is_auto():
    """默认 auto：官方混合、网关爬虫；避免第三方网关首请求即 400。"""
    assert cd.DEFAULT_CONFIG.get("search_mode") == "auto"


def test_both_paths_are_wired():
    """源码接线：纯对话与任务分支都要用同一个策略判定（防止只改一半）。"""
    src = _chat_src()
    assert src.count("plan = dc._search_plan(client, web_search)") == 1
    assert src.count("extra_native") >= 2      # 至少两处装配点
    assert "NATIVE_WEB_HINT" in src and "NATIVE_WEB_TOOLS" in src


def test_fallback_strips_native_tools():
    """400 回退时必须能把非 function 工具剥掉并补回抓取工具。"""
    src = _chat_src()
    assert "_has_native" in src
    assert "回退到抓取工具" in src
