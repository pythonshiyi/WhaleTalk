"""首次启动 API Key 连通测试端点（POST /v1/config/test_llm）的回归测试。

不联网：用假 OpenAI 客户端验证「验证通过才保存」「错误归类可操作」「不泄露 Key」。
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import api_server  # noqa: E402
import config_utils  # noqa: E402


class _H(api_server._Handler):
    """绕过 __init__ 的轻量 handler：只喂 body、抓响应。"""

    def __init__(self, body):
        self._body = body
        self._resp = None

    def _read_body(self, *a, **k):
        return self._body

    def _json(self, code, payload):
        self._resp = (code, payload)


class _ApiErr(Exception):
    def __init__(self, msg, status_code=None):
        super().__init__(msg)
        self.status_code = status_code


class _FakeCompletions:
    def __init__(self, owner):
        self.owner = owner

    def create(self, **kwargs):
        self.owner.calls.append(kwargs)
        if self.owner.exc is not None:
            raise self.owner.exc
        return {"ok": True}


class _FakeOpenAI:
    instances: list["_FakeOpenAI"] = []
    exc = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []
        self.exc = type(self).exc
        self.chat = type("_Chat", (), {"completions": _FakeCompletions(self)})()
        type(self).instances.append(self)


def _setup(monkeypatch, cfg=None):
    """装配假配置/假保存/假客户端；返回 (handler 调用结果, 上下文 dict)。"""
    ctx = {
        "cfg": dict(cfg if cfg is not None else {}),
        "saved": [],
        "save_ok": True,
        "reset_calls": 0,
        "invalidated": [],
    }
    _FakeOpenAI.instances = []
    _FakeOpenAI.exc = None
    monkeypatch.setattr(config_utils, "mutable_config", lambda *a, **k: dict(ctx["cfg"]))

    def _save(c, *a, **k):
        ctx["saved"].append(dict(c))
        return ctx["save_ok"]

    monkeypatch.setattr(config_utils, "save_config", _save)
    monkeypatch.setattr(api_server, "_sync_gateway_key", lambda *a, **k: False)
    monkeypatch.setattr(api_server, "_reset_llm_client_cache",
                        lambda: ctx.__setitem__("reset_calls", ctx["reset_calls"] + 1))
    monkeypatch.setattr(api_server, "_cached_invalidate",
                        lambda *keys: ctx["invalidated"].append(keys))
    import openai
    monkeypatch.setattr(openai, "OpenAI", _FakeOpenAI)

    def _call(body):
        h = _H(body)
        h._p_v1_config_test_llm()
        return h._resp

    return _call, ctx


def test_missing_key_returns_missing_key(monkeypatch):
    call, ctx = _setup(monkeypatch, {"api_key": "", "model": "deepseek-flash"})
    code, payload = call({})
    assert code == 200 and payload["ok"] is False
    assert payload["code"] == "missing_key"
    assert _FakeOpenAI.instances == [] and ctx["saved"] == []


def test_valid_key_pings_and_saves(monkeypatch):
    call, ctx = _setup(monkeypatch, {
        "api_key": "", "model": "deepseek-flash", "base_url": "https://api.deepseek.com",
    })
    code, payload = call({"api_key": "  sk-test-123  "})
    assert code == 200 and payload["ok"] is True, payload
    assert payload["saved"] is True
    assert payload["model"] == "deepseek-flash"
    assert isinstance(payload["latency_ms"], int) and payload["latency_ms"] >= 0
    # 保存的是 strip 后的 Key，且走的是统一 save_config（DPAPI 加密）
    assert ctx["saved"] and ctx["saved"][-1]["api_key"] == "sk-test-123"
    assert ctx["reset_calls"] == 1
    assert ctx["invalidated"] == [("status",)]
    inst = _FakeOpenAI.instances[-1]
    assert inst.kwargs["api_key"] == "sk-test-123"
    assert inst.kwargs["base_url"] == "https://api.deepseek.com"
    assert inst.kwargs["max_retries"] == 0
    assert inst.kwargs["timeout"] == 20.0
    req = inst.calls[-1]
    assert req["model"] == "deepseek-flash"
    assert req["max_tokens"] == 1
    assert req["stream"] is False
    assert req["messages"][0]["role"] == "user"


def test_stored_key_used_without_saving(monkeypatch):
    call, ctx = _setup(monkeypatch, {
        "api_key": "sk-stored", "model": "deepseek-flash", "timeout": 8,
    })
    code, payload = call({})
    assert code == 200 and payload["ok"] is True
    assert payload["saved"] is False
    assert _FakeOpenAI.instances[-1].kwargs["api_key"] == "sk-stored"
    assert _FakeOpenAI.instances[-1].kwargs["timeout"] == 8.0
    assert ctx["saved"] == [] and ctx["reset_calls"] == 0


def test_invalid_key_not_saved(monkeypatch):
    call, ctx = _setup(monkeypatch, {"api_key": "sk-old", "model": "deepseek-flash"})
    _FakeOpenAI.exc = _ApiErr("Incorrect API key provided: sk-new***", 401)
    code, payload = call({"api_key": "sk-new"})
    assert code == 200 and payload["ok"] is False
    assert payload["code"] == "invalid_key"
    assert "API Key 无效" in payload["error"]
    # 验证失败不得覆盖原有可用 Key
    assert ctx["saved"] == [] and ctx["reset_calls"] == 0
    # 错误文案不回显 Key
    assert "sk-new" not in payload["error"]


def test_network_error_classified_unreachable(monkeypatch):
    call, _ = _setup(monkeypatch, {"api_key": "sk-test", "model": "deepseek-flash"})
    _FakeOpenAI.exc = _ApiErr("Connection error.", None)
    code, payload = call({})
    assert code == 200 and payload["ok"] is False
    assert payload["code"] == "unreachable"
    assert "无法连接模型网关" in payload["error"]


def test_rate_limit_classified(monkeypatch):
    call, _ = _setup(monkeypatch, {"api_key": "sk-test", "model": "deepseek-flash"})
    _FakeOpenAI.exc = _ApiErr("Rate limit exceeded", 429)
    _, payload = call({})
    assert payload["ok"] is False and payload["code"] == "rate_limited"


def test_model_not_found_classified(monkeypatch):
    call, _ = _setup(monkeypatch, {"api_key": "sk-test", "model": "no-such-model"})
    _FakeOpenAI.exc = _ApiErr("The model `no-such-model` does not exist", 404)
    _, payload = call({})
    assert payload["ok"] is False and payload["code"] == "bad_model"


def test_save_failure_reported(monkeypatch):
    call, ctx = _setup(monkeypatch, {"api_key": "", "model": "deepseek-flash"})
    ctx["save_ok"] = False
    code, payload = call({"api_key": "sk-test"})
    assert code == 200 and payload["ok"] is False
    assert payload["code"] == "save_failed" and payload["saved"] is False
    assert ctx["reset_calls"] == 0


def test_invalid_body_returns_400(monkeypatch):
    call, _ = _setup(monkeypatch, {"api_key": "sk-test"})
    assert call(None)[0] == 400


def test_overlong_key_rejected_before_network(monkeypatch):
    call, ctx = _setup(monkeypatch, {"api_key": "", "model": "deepseek-flash"})
    code, payload = call({"api_key": "x" * 600})
    assert code == 200 and payload["ok"] is False and payload["code"] == "invalid_key"
    assert _FakeOpenAI.instances == [] and ctx["saved"] == []


# ── 首启向导：第三方网关 / 本地 Ollama（UX 优化）──────────────────────

def test_third_party_gateway_pings_and_saves_base_and_model(monkeypatch):
    call, ctx = _setup(monkeypatch, {"api_key": "sk-old", "model": "deepseek-flash",
                                     "base_url": "https://api.deepseek.com"})
    code, payload = call({"api_key": "sk-new", "base_url": "https://opencode.ai/zen/go/v1/",
                          "model": "kimi-k3"})
    assert code == 200 and payload["ok"] is True and payload["saved"] is True
    assert payload["base_url"] == "https://opencode.ai/zen/go/v1"
    assert payload["model"] == "kimi-k3"
    saved = ctx["saved"][-1]
    assert saved["api_key"] == "sk-new"
    assert saved["base_url"] == "https://opencode.ai/zen/go/v1"
    assert saved["model"] == "kimi-k3"
    inst = _FakeOpenAI.instances[-1]
    assert inst.kwargs["base_url"] == "https://opencode.ai/zen/go/v1"
    assert inst.kwargs["api_key"] == "sk-new"


def test_local_ollama_without_key_uses_placeholder(monkeypatch):
    call, ctx = _setup(monkeypatch, {"api_key": "", "model": "deepseek-flash",
                                     "base_url": "https://api.deepseek.com"})
    code, payload = call({"base_url": "http://localhost:11434/v1", "model": "qwen2.5"})
    assert code == 200 and payload["ok"] is True and payload["saved"] is True
    assert _FakeOpenAI.instances[-1].kwargs["api_key"] == "ollama"
    saved = ctx["saved"][-1]
    assert saved["api_key"] == "ollama"
    assert saved["base_url"] == "http://localhost:11434/v1"
    assert saved["model"] == "qwen2.5"


def test_invalid_base_url_rejected_before_network(monkeypatch):
    call, ctx = _setup(monkeypatch, {"api_key": "sk-old", "model": "deepseek-flash"})
    code, payload = call({"api_key": "sk-x", "base_url": "ftp://evil.example"})
    assert code == 200 and payload["ok"] is False and payload["code"] == "invalid_base_url"
    assert _FakeOpenAI.instances == [] and ctx["saved"] == []
