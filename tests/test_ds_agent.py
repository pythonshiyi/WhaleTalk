"""ds_agent（1214 深度智能体内核）作为鲸语固定能力的回归测试。

分三层验证，全部可自动跑：
  A. 注册层：六层注册完整 + 固定能力身份（不是一次性脚本）；
  B. 内核层：并行 tool_calls 闭环、顺序回填、失败隔离、轮次上限（httpx.MockTransport，不联网不花钱）；
  C. 接线层：凭据解析（配置路径兜底）、http 客户端注入、错误转工具失败文案。

最后一条 test_live_smoke 是**联网冒烟**，默认跳过；设 WHALETALK_LIVE_SMOKE=1 才跑。
"""

import json
import os

import httpx
import pytest

import deepseek_client as dc
from dscope.agent import Agent
from dscope.builtin_tools import build_default_registry, safe_eval
from dscope.client import APIError, DeepSeekClient
from dscope.tools import ToolRegistry


# ---------------------------------------------------------------------------
# A. 注册层：固定能力身份
# ---------------------------------------------------------------------------

TOOL = "ds_agent"


def test_registered_in_all_six_layers():
    """固定能力 = 六层全部就位（缺任何一层，模型都找不到或调不到）。"""
    names = [t["function"]["name"] for t in dc.TOOLS]
    assert TOOL in names, "ds_agent 必须进 TOOLS（否则模型看不到这个工具）"
    assert callable(dc.TOOL_CALL_MAP.get(TOOL)), "ds_agent 必须可执行"
    assert dc._TOOL_ACTION_PHRASES.get(TOOL), "ds_agent 缺少动作短语"
    grouped = {m for _, ms in dc.TOOL_GROUPS for m in ms}
    assert TOOL in grouped, "ds_agent 未进入能力地图分组"
    pre = {t for _, ts in dc._PREACTIVATE_HINTS for t in ts}
    assert TOOL in pre, "ds_agent 未参与关键词预激活"


def test_reexported_on_deepseek_client():
    """dc.ds_agent 旧访问路径（与 dc.get_date 一致）。"""
    assert hasattr(dc, TOOL)
    assert dc.TOOL_CALL_MAP[TOOL] is dc.ds_agent


def test_registered_as_core_not_transient_capability():
    """必须是源码声明的 core 工具，而不是运行时可撤销的 capability。"""
    import toolkit

    d = toolkit._REGISTRY[TOOL]
    assert d.source == toolkit.SOURCE_CORE, "ds_agent 应为内置固定工具（source=core）"
    assert TOOL in dc._TOOL_ORDER, "core 工具必须进 _TOOL_ORDER（否则六层构建就报错）"


def test_schema_usable_by_model():
    schema = next(t for t in dc.TOOLS if t["function"]["name"] == TOOL)
    fn = schema["function"]
    assert fn["parameters"]["required"] == ["task"]
    assert "task" in fn["parameters"]["properties"]
    assert len(fn["description"]) > 40, "描述太短模型不会选它"


def test_distinct_from_subagent_run():
    """两个工具职责不同，不能因名字相似被模型混淆：描述里要点明区别。"""
    schema = next(t for t in dc.TOOLS if t["function"]["name"] == TOOL)
    assert "subagent_run" in schema["function"]["description"]
    assert TOOL in dc._TOOL_ACTION_PHRASES
    assert dc._TOOL_ACTION_PHRASES[TOOL] != dc._TOOL_ACTION_PHRASES.get("subagent_run")


# ---------------------------------------------------------------------------
# B. 内核层：并行 tool_calls 闭环（离线）
# ---------------------------------------------------------------------------

def make_client(handler, **kw):
    return DeepSeekClient(
        api_key="test-key",
        base_url="https://fake.local/v1",
        transport=httpx.MockTransport(handler),
        max_retries=1,
        **kw,
    )


def test_session_header_present():
    """实测坑：缺 x-opencode-session 网关直接 400 MissingSessionID。"""
    seen = {}

    def handler(request: httpx.Request):
        seen.update(request.headers)
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        })

    c = make_client(handler)
    c.chat([{"role": "user", "content": "hi"}])
    assert seen.get("x-opencode-session")
    assert seen.get("authorization") == "Bearer test-key"


def test_4xx_not_retried():
    calls = {"n": 0}

    def handler(request: httpx.Request):
        calls["n"] += 1
        return httpx.Response(400, json={"error": "MissingSessionID"})

    c = make_client(handler)
    with pytest.raises(APIError) as ei:
        c.chat([{"role": "user", "content": "hi"}])
    assert ei.value.status_code == 400
    assert calls["n"] == 1, "4xx 重试注定失败，只能拖时间"


def test_parallel_tool_calls_executed_and_ordered():
    """1214 会在一次响应返回多个 tool_call：必须并发跑、按序回填。"""
    rounds = {"n": 0}
    captured = {}

    def handler(request: httpx.Request):
        rounds["n"] += 1
        body = json.loads(request.content)
        if rounds["n"] == 1:
            return httpx.Response(200, json={
                "choices": [{
                    "message": {
                        "role": "assistant", "content": "同时算两个", "reasoning_content": "并行",
                        "tool_calls": [
                            {"id": "call_a", "type": "function",
                             "function": {"name": "calculator", "arguments": json.dumps({"expression": "1+1"})}},
                            {"id": "call_b", "type": "function",
                             "function": {"name": "calculator", "arguments": json.dumps({"expression": "2*3"})}},
                        ],
                    },
                    "finish_reason": "tool_calls",
                }],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            })
        captured["msgs"] = body["messages"]
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "答案是 2 和 6"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 8,
                      "completion_tokens_details": {"reasoning_tokens": 3}},
        })

    agent = Agent(client=make_client(handler), registry=build_default_registry(), max_rounds=4)
    res = agent.run("算一下 1+1 和 2*3")

    assert res.answer == "答案是 2 和 6"
    assert res.rounds == 2
    assert res.stopped_reason == "finished"
    assert len(res.steps[0].tool_results) == 2
    assert all(r["ok"] for r in res.steps[0].tool_results)
    assert "2" in res.steps[0].tool_results[0]["output"]
    assert "6" in res.steps[0].tool_results[1]["output"]

    msgs = captured["msgs"]
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["call_a", "call_b"], "回填顺序必须与调用顺序一致"
    asst_idx = next(i for i, m in enumerate(msgs) if m.get("tool_calls"))
    assert asst_idx < msgs.index(tool_msgs[0]), "assistant(tool_calls) 必须先于 tool 消息"

    assert res.usage["reasoning_tokens"] == 3
    assert res.usage["calls"] == 2


def test_unknown_tool_returns_error_to_model():
    rounds = {"n": 0}

    def handler(request: httpx.Request):
        rounds["n"] += 1
        if rounds["n"] == 1:
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "nope", "arguments": "{}"}}]},
                    "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            })
        body = json.loads(request.content)
        tm = [m for m in body["messages"] if m["role"] == "tool"][0]
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": f"错误: {tm['content'][:20]}"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        })

    res = Agent(client=make_client(handler), registry=build_default_registry()).run("x")
    assert "ERROR" in res.answer
    assert res.steps[0].tool_results[0]["ok"] is False


def test_max_rounds_forces_final_answer():
    def handler(request: httpx.Request):
        body = json.loads(request.content)
        if body.get("tools") is None:  # 收尾请求不带 tools
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": "收尾"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c", "type": "function", "function": {"name": "now", "arguments": "{}"}}]},
                "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    res = Agent(client=make_client(handler), registry=build_default_registry(), max_rounds=2).run("x")
    assert res.stopped_reason == "max_rounds"
    assert res.answer == "收尾"


def test_safe_eval_blocks_code():
    assert safe_eval("(3+4)*2") == 14
    assert safe_eval("sqrt(9)") == 3.0
    with pytest.raises(ValueError):
        safe_eval("__import__('os').system('echo hi')")
    with pytest.raises(SyntaxError):
        safe_eval("1+;")


def test_tool_exception_isolated():
    reg = ToolRegistry()

    def boom(x: int) -> int:
        raise RuntimeError("炸了")

    reg.register("boom", "会抛异常的工具", {"type": "object", "properties": {"x": {"type": "integer"}}}, boom)
    results = reg.execute_parallel([
        {"id": "1", "function": {"name": "boom", "arguments": "{\"x\":1}"}},
        {"id": "2", "function": {"name": "boom", "arguments": "不是json"}},
    ])
    assert results[0].ok is False and "RuntimeError" in results[0].error
    assert results[1].ok is False and "JSON" in results[1].error


# ---------------------------------------------------------------------------
# C. 接线层：鲸语配置与错误契约
# ---------------------------------------------------------------------------

def test_config_path_fallback_when_unset(monkeypatch):
    """未经 api_server 引导时 DEFAULT_CONFIG_PATH 为 None，必须自己兵底到项目根。"""
    from agent_tools import tp_tool_dscope as mod

    monkeypatch.delenv("WHALETALK_CONFIG", raising=False)
    path = mod._config_path()
    assert path and os.path.basename(path) == "config.json"
    assert os.path.isdir(os.path.dirname(path))


def test_config_path_honors_env(monkeypatch):
    from agent_tools import tp_tool_dscope as mod

    monkeypatch.setenv("WHALETALK_CONFIG", r"D:\tmp\custom.json")
    assert mod._config_path() == r"D:\tmp\custom.json"


def test_resolve_credentials_prefers_explicit_args(monkeypatch):
    from agent_tools import tp_tool_dscope as mod

    monkeypatch.setattr(mod, "_current_config", lambda: {"api_key": "fromcfg", "base_url": "https://cfg", "model": "cfg-model"})
    assert mod._resolve_credentials("argkey", "https://arg", "arg-model") == ("argkey", "https://arg", "arg-model")


def test_resolve_credentials_falls_back_to_config(monkeypatch):
    from agent_tools import tp_tool_dscope as mod

    monkeypatch.setattr(mod, "_current_config", lambda: {"api_key": "sk-cfg", "base_url": "https://cfg", "model": "m1"})
    assert mod._resolve_credentials() == ("sk-cfg", "https://cfg", "m1")


def test_missing_key_returns_contract_failure(monkeypatch):
    """无 key 时必须返回以「错误：」开头的字符串，而不是抛异常。"""
    from agent_tools import tp_tool_dscope as mod

    monkeypatch.setattr(mod, "_current_config", lambda: {})
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    out = dc.ds_agent("随便干点啥")
    assert isinstance(out, str) and out.startswith("错误：")
    assert "API Key" in out


def test_blank_task_rejected():
    out = dc.ds_agent("   ")
    assert out.startswith("错误：") and "task" in out


def test_bad_max_rounds_rejected(monkeypatch):
    from agent_tools import tp_tool_dscope as mod

    monkeypatch.setattr(mod, "_current_config", lambda: {"api_key": "k"})
    assert dc.ds_agent("x", max_rounds="abc").startswith("错误：")


def test_http_getter_injected_into_client():
    """http 客户端可注入，鲸语的代理/出口策略才能接管真实请求。"""
    used = {"n": 0}

    class FakeInner:
        def post(self, url, headers=None, json=None):
            used["n"] += 1
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            })

        def close(self):
            pass

    closed = {"n": 0}

    class OwnedFake(FakeInner):
        def close(self):
            closed["n"] += 1

    c = DeepSeekClient(api_key="k", base_url="https://fake.local/v1", get_client=lambda: OwnedFake())
    try:
        assert c.chat([{"role": "user", "content": "hi"}]).content == "ok"
    finally:
        c.close()
    assert used["n"] == 1, "应使用注入的客户端，而不是自建 httpx"
    assert closed["n"] == 0, "注入的共享客户端不能被子客户端 close 掉"


def test_http_getter_receives_per_request_timeout():
    """注入的共享客户端（如联网工具用的 10s httpx.Client）不得吞掉构造时的 timeout。"""
    seen = {}

    class TimeoutFake:
        def post(self, url, headers=None, json=None, timeout=None):
            seen["timeout"] = timeout
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            })

        def close(self):
            pass

    c = DeepSeekClient(api_key="k", base_url="https://fake.local/v1", timeout=300.0,
                       get_client=lambda: TimeoutFake())
    try:
        assert c.chat([{"role": "user", "content": "hi"}]).content == "ok"
    finally:
        c.close()
    assert seen["timeout"] == 300.0


def test_assistant_message_keeps_reasoning_content():
    """官方规则：携带 tools 的请求历史必须回传 reasoning_content（缺失 400）。"""
    from dscope.client import ChatResult

    r = ChatResult(content="答案", reasoning="先算再答", tool_calls=[
        {"id": "c1", "type": "function", "function": {"name": "now", "arguments": "{}"}}])
    msg = r.assistant_message()
    assert msg.get("reasoning_content") == "先算再答"
    assert msg["tool_calls"] == r.tool_calls


def test_ds_agent_tool_path_runs_with_runtime_import(monkeypatch):
    """ds_agent 工具函数体里的 dscope 导入路径必须可用（根包 dscope，不是 agent_tools 子包）。"""
    from agent_tools import tp_tool_dscope as mod
    import dscope.client as dsc_client

    class _FakeClient:
        def __init__(self, **kw):
            self.usage = dsc_client.Usage()

        def chat(self, messages, tools=None, **kw):
            self.usage.add({"prompt_tokens": 1, "completion_tokens": 1})
            return dsc_client.ChatResult(content="已完成", finish_reason="stop")

        def close(self):
            pass

    monkeypatch.setattr(dsc_client, "DeepSeekClient", _FakeClient)
    monkeypatch.setattr(mod, "_resolve_credentials", lambda *a, **k: ("k", "https://x", "m"))
    monkeypatch.setattr(mod, "_make_http_getter", lambda _dc: None)
    monkeypatch.setattr(dc, "WORKING_DIR", "", raising=False)
    out = dc.ds_agent("算一下 1+1", max_rounds=2)
    assert "已完成" in out and not out.startswith("错误：")


def test_summarize_is_compact_and_informative():
    """回填给主模型的文本必须短、且含并行/失败/费用证据。"""
    from dscope.agent import RunResult, Step
    from agent_tools.tp_tool_dscope import _summarize

    res = RunResult(
        answer="结论在此",
        steps=[
            Step(index=0, tool_calls=[{}, {}], tool_results=[
                {"call_id": "1", "name": "calculator", "ok": True, "output": "x" * 500, "error": "", "elapsed_sec": 0.1},
                {"call_id": "2", "name": "now", "ok": False, "output": "", "error": "超时", "elapsed_sec": 0.0},
            ]),
            Step(index=1, content="结论在此"),
        ],
        usage={"calls": 2, "completion_tokens": 100, "reasoning_tokens": 40, "elapsed_sec": 3.2, "cost": 0.0001},
        rounds=2,
        stopped_reason="finished",
    )
    text = _summarize(res, max_output_chars=80)
    assert "1 轮并行" in text
    assert "失败 1" in text
    assert "结论在此" in text
    assert "x" * 200 not in text, "工具原始输出必须截断"
    assert text.count("结论在此") == 1, "结论只出现一次"


# ---------------------------------------------------------------------------
# 联网冒烟（默认跳过）
# ---------------------------------------------------------------------------

@pytest.mark.skipif(os.environ.get("WHALETALK_LIVE_SMOKE") != "1",
                    reason="需联网与真实可用的 API Key，设 WHALETALK_LIVE_SMOKE=1 开启")
def test_live_smoke_parallel_tools():
    out = dc.ds_agent("同时算 (7+8)*3 和 sqrt(49)", max_rounds=3)
    assert not out.startswith("错误："), out
    assert "45" in out and "7.0" in out
    assert "失败 0" in out
