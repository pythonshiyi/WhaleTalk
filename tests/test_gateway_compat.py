"""第三方 / OpenCode Go 网关兼容回归。

背景：DeepSeek 官方专属参数（thinking extra_body、reasoning_effort、/beta、
FIM `prefix`、strict 工具 schema、/user/balance）在第三方 OpenAI 兼容网关
（OpenCode Go / OpenAI / Kimi / 智谱 / Ollama …）上并不存在，硬发可能被 400
拒绝。本测试锁定「仅官方端点下发官方专属能力」的契约。

覆盖：
  1. is_official_endpoint 判定（含 /beta、/v1 后缀与第三方域名）；
  2. DeepSeekClient.is_official 与端点一致；
  3. 非官方网关下 fim_complete 明确报错而非发起网络请求；
  4. 非官方网关下 check_balance 返回说明性错误而非请求 /user/balance。
"""
import types

import httpx
import openai
import pytest

import config_utils
import deepseek_client as dc

CUSTOM = "https://opencode.ai/zen/go/v1"


# ── 0. 网关地址规范化（用户误粘完整端点） ─────────────────────────
def test_normalize_base_url_strips_chat_completions():
    assert dc.normalize_base_url(CUSTOM + "/chat/completions") == CUSTOM
    assert dc.normalize_base_url(CUSTOM + "/chat/completions/") == CUSTOM
    assert dc.normalize_base_url("https://api.deepseek.com/chat/completions") == "https://api.deepseek.com"
    # 正常地址/版本段保持不变
    assert dc.normalize_base_url(CUSTOM) == CUSTOM
    assert dc.normalize_base_url("https://api.deepseek.com") == "https://api.deepseek.com"
    assert dc.normalize_base_url("https://api.deepseek.com/") == "https://api.deepseek.com"


def test_config_normalize_strips_full_endpoint():
    cfg = config_utils.normalize_config({"base_url": CUSTOM + "/chat/completions", "model": "deepseek-flash"})
    assert cfg["base_url"] == CUSTOM


def test_client_normalizes_base_url():
    c = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM + "/chat/completions", model="deepseek-flash")
    assert c.base_url == CUSTOM


# ── 0b. OpenCode 会话头（x-opencode-session） ─────────────────────
def test_is_opencode_endpoint():
    assert dc.is_opencode_endpoint(CUSTOM) is True
    assert dc.is_opencode_endpoint("https://opencode.ai/zen/v1") is True
    assert dc.is_opencode_endpoint("https://api.deepseek.com") is False
    assert dc.is_opencode_endpoint("https://api.openai.com/v1") is False


def test_gateway_headers_only_for_opencode():
    h = dc.gateway_default_headers(CUSTOM, "sess-123")
    assert h and h["x-opencode-session"] == "sess-123"
    assert "User-Agent" in h and "WhaleTalk" in h["User-Agent"]
    # 非 opencode 网关：无额外头（不污染其它供应商）
    assert dc.gateway_default_headers("https://api.deepseek.com", "s") is None


def test_gateway_headers_generate_when_no_session():
    h = dc.gateway_default_headers(CUSTOM, "")
    assert h and h["x-opencode-session"]


def test_client_attaches_opencode_default_headers():
    c = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-v4.1-flash", gateway_session="abc")
    assert c.gateway_headers and c.gateway_headers["x-opencode-session"] == "abc"
    # 官方端点不应带 opencode 头
    c2 = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    assert c2.gateway_headers is None


def test_gateway_request_kwargs_for_direct_client_calls():
    c = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-flash", gateway_session="sess-1")
    assert dc.gateway_request_kwargs(c)["extra_headers"]["x-opencode-session"] == "sess-1"
    c2 = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    assert dc.gateway_request_kwargs(c2) == {}


def test_image_understand_attaches_gateway_session_header(monkeypatch):
    """工具直调 client.client 时也必须带 x-opencode-session（缺了网关 400）。"""
    import os
    import permissions
    from PIL import Image
    import agent_tools.tool_media as tm

    img = os.path.join(str(permissions.WORKSPACE_DIR), "gw_vis.png")
    Image.new("RGB", (8, 8), (10, 20, 30)).save(img)
    client = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-flash",
                               gateway_session="sess-vis")
    seen = {}

    class _Comp:
        def create(self, **kw):
            seen.update(kw)
            msg = types.SimpleNamespace(content="一只鲸鱼")
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    client.client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=_Comp())
    )
    monkeypatch.setattr(tm, "get_active_client", lambda: client)
    out = tm.image_understand(img, question="描述")
    assert "一只鲸鱼" in out
    assert (seen.get("extra_headers") or {}).get("x-opencode-session") == "sess-vis"


# ── 1. 端点判定 ───────────────────────────────────────────────────
def test_is_official_endpoint_true_cases():
    for u in (
        "https://api.deepseek.com",
        "https://api.deepseek.com/",
        "https://api.deepseek.com/beta",
        "https://api.deepseek.com/v1",
        "http://api.deepseek.com",
        "  https://api.deepseek.com/beta/  ",
    ):
        assert dc.is_official_endpoint(u) is True, u


def test_is_official_endpoint_false_cases():
    for u in (
        CUSTOM,
        "https://api.openai.com/v1",
        "https://api.moonshot.cn/v1",
        "http://localhost:11434/v1",
        "https://api.deepseek.com.evil.example/v1",
        "",
        None,
    ):
        assert dc.is_official_endpoint(u) is False, u


# ── 2. 客户端标记 ─────────────────────────────────────────────────
def test_client_is_official_flag():
    assert dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL).is_official is True
    assert dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM).is_official is False
    # 带 /beta 官方端点仍视为官方
    assert dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL + "/beta").is_official is True


# ── 3. FIM 仅官方可用（非官方不发请求） ───────────────────────────
def test_fim_rejected_on_custom_gateway():
    client = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-flash")
    with pytest.raises(RuntimeError):
        client.fim_complete("def add(a, b):\n    ")


# ── 4. 余额查询仅官方（非官方不发请求） ───────────────────────────
def test_check_balance_guarded_on_custom_gateway():
    r = dc.check_balance("sk-test", base_url=CUSTOM)
    assert isinstance(r, dict) and "error" in r


# ── 5. HTML 错误页 → 友好提示（不再把整页 HTML 抛给用户） ─────────
def test_friendly_error_detects_html_gateway_page():
    import api_server

    msg = api_server._friendly_error(RuntimeError("<!DOCTYPE html><html lang='en'>404 Not Found"))
    assert "网关" in msg and "/chat/completions" in msg
    # 双拼路径也能识别
    msg2 = api_server._friendly_error(RuntimeError("Error 404 ... /chat/completions/chat/completions"))
    assert "网关" in msg2


# ── 6. 流式迭代阶段的上游断开（httpx 协议错误）→ 重试 / 友好收尾 ─────
def _chunk(content=None, finish=None):
    delta = types.SimpleNamespace(content=content, reasoning_content=None, tool_calls=None)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(delta=delta, finish_reason=finish)], usage=None)


def test_friendly_error_maps_incomplete_chunked_read():
    import api_server

    msg = api_server._friendly_error(RuntimeError(
        "peer closed connection without sending complete message body (incomplete chunked read)"))
    assert "上游连接中断" in msg


def test_chat_retries_httpx_protocol_error_when_no_content_yet():
    """流式迭代里 httpx.RemoteProtocolError（openai 不会包装）在尚无增量时须整体重试。"""
    client = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-flash")
    calls = {"n": 0}

    class _BoomStream:
        def __iter__(self):
            raise httpx.RemoteProtocolError(
                "peer closed connection without sending complete message body (incomplete chunked read)")

        def close(self):
            pass

    def fake_create(kwargs, attempts=3, stop_event=None):
        calls["n"] += 1
        return _BoomStream() if calls["n"] == 1 else iter([_chunk(content="ok", finish="stop")])

    client._create_with_retry = fake_create
    got = []
    ok = client.chat([{"role": "user", "content": "hi"}], pure_chat=True,
                     thinking="none", on_content=got.append)
    assert ok is True and "".join(got) == "ok" and calls["n"] == 2


def test_chat_reports_truncation_on_protocol_error_after_content():
    """已有增量送达 UI 后再断线：不重试（避免重复），按「网络中断」明确收尾。"""
    client = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-flash")
    calls = {"n": 0}

    class _PartialThenBoom:
        def __iter__(self):
            yield _chunk(content="部分")
            raise httpx.RemoteProtocolError(
                "peer closed connection without sending complete message body (incomplete chunked read)")

        def close(self):
            pass

    def fake_create(kwargs, attempts=3, stop_event=None):
        calls["n"] += 1
        return _PartialThenBoom()

    client._create_with_retry = fake_create
    trunc = []
    ok = client.chat([{"role": "user", "content": "hi"}], pure_chat=True, thinking="none",
                     on_content=lambda _t: None, on_truncated=trunc.append)
    assert ok is False and calls["n"] == 1
    assert trunc and "网络中断" in trunc[-1]


# ── 7. 思考档在 OpenCode 网关真正生效 ─────────────────────────────
def _capture_chat_kwargs(client, content="hi", **chat_kwargs):
    """跑一次纯文本 chat，返回实际下发给网关的 kwargs。"""
    seen = {}

    def fake_create(kwargs, attempts=3, stop_event=None):
        seen.update(kwargs)
        return iter([_chunk(content="ok", finish="stop")])

    client._create_with_retry = fake_create
    got = []
    ok = client.chat(
        [{"role": "user", "content": content}],
        pure_chat=True,
        on_content=got.append,
        **chat_kwargs,
    )
    assert ok is True and "".join(got) == "ok"
    return seen


def test_opencode_none_really_disables_thinking():
    client = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-v4.1-flash")
    kw = _capture_chat_kwargs(client, thinking="none")
    assert kw["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in kw
    # 关闭思考后才需要采样参数
    assert "temperature" in kw and "top_p" in kw


def test_opencode_forwards_reasoning_effort_when_enabled():
    client = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-v4.1-flash")
    kw = _capture_chat_kwargs(client, thinking="high")
    assert kw["extra_body"] == {"thinking": {"type": "enabled"}}
    assert kw["reasoning_effort"] == "high"
    # 思考模式下温度/top_p 不生效，不再下发
    assert "temperature" not in kw and "top_p" not in kw


def test_opencode_auto_routes_greeting_to_disabled():
    client = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-v4.1-flash")
    kw = _capture_chat_kwargs(client, content="你好", thinking="auto")
    assert kw["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in kw


def test_opencode_auto_routes_task_to_effort():
    client = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-v4.1-flash")
    kw = _capture_chat_kwargs(client, content="帮我重构这个函数并跑测试", thinking="auto")
    assert kw["extra_body"] == {"thinking": {"type": "enabled"}}
    assert kw["reasoning_effort"] in ("high", "max")


def test_other_custom_gateway_keeps_conservative_degrade():
    """非 OpenCode 的第三方网关：开启思考时不硬发官方专属字段。"""
    client = dc.DeepSeekClient(api_key="sk-test", base_url="https://api.openai.com/v1",
                               model="gpt-4o")
    kw = _capture_chat_kwargs(client, thinking="high")
    assert "extra_body" not in kw
    assert "reasoning_effort" not in kw
    assert "temperature" in kw


def test_retry_strips_rejected_reasoning_effort():
    """网关 400 拒绝 reasoning_effort 时降级重试，而不是让整轮对话硬失败。"""
    client = dc.DeepSeekClient(api_key="sk-test", base_url=CUSTOM, model="deepseek-v4.1-flash")
    req = httpx.Request("POST", CUSTOM + "/chat/completions")
    bad = openai.BadRequestError(
        "unknown parameter: reasoning_effort",
        response=httpx.Response(400, request=req),
        body=None,
    )
    calls = []

    class _Completions:
        def create(self, **kwargs):
            calls.append(dict(kwargs))
            if len(calls) == 1:
                raise bad
            return iter([_chunk(content="ok", finish="stop")])

    class _Chat:
        completions = _Completions()

    class _Client:
        chat = _Chat()

    client.client = _Client()
    ok = client.chat([{"role": "user", "content": "hi"}], pure_chat=True,
                     thinking="high", on_content=lambda _t: None)
    assert ok is True
    assert "reasoning_effort" in calls[0]
    assert "reasoning_effort" not in calls[1]
    # 思考开关仍保留（网关只拒绝了 effort）
    assert calls[1]["extra_body"] == {"thinking": {"type": "enabled"}}
