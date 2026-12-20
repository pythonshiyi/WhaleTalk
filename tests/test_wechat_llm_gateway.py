"""公众号写作 LLM 封装的网关兼容回归：thinking 仅官方端点 / OpenCode 专属头 / 端点规范化。"""
from __future__ import annotations

import httpx

import wechat_writer.llm as wl


class _Resp:
    def __init__(self, status=200, content="ok"):
        self.status_code = status
        self._content = content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def _cfg(base_url, thinking="high"):
    return {
        "api_key": "sk-test",
        "base_url": base_url,
        "model": "deepseek-v4.1-flash",
        "max_tokens": 4096,
        "thinking": thinking,
    }


def test_opencode_gateway_omits_thinking_and_adds_session_headers(monkeypatch):
    calls = []

    def fake_post(url, json=None, timeout=None, headers=None):
        calls.append({"url": url, "json": json, "timeout": timeout, "headers": headers})
        return _Resp(200, "完成")

    monkeypatch.setattr(wl, "load_api_config", lambda config_path=None: _cfg("https://opencode.ai/zen/go/v1"))
    monkeypatch.setattr(httpx, "post", fake_post)
    out = wl.chat([{"role": "user", "content": "hi"}], config_path="x")
    assert out == "完成"
    assert len(calls) == 1
    c = calls[0]
    assert c["url"] == "https://opencode.ai/zen/go/v1/chat/completions"
    assert "thinking" not in c["json"], "第三方网关不得收到官方专属 thinking 参数"
    h = c["headers"]
    assert h["Authorization"] == "Bearer sk-test"
    assert h["x-opencode-session"], "OpenCode 网关必须带会话头（缺失会 400）"
    assert h["x-opencode-client"] == "whaletalk"
    assert h["User-Agent"].startswith("WhaleTalk/")


def test_gateway_base_url_with_full_endpoint_is_normalized(monkeypatch):
    calls = []

    def fake_post(url, json=None, timeout=None, headers=None):
        calls.append(url)
        return _Resp(200, "ok")

    monkeypatch.setattr(
        wl, "load_api_config",
        lambda config_path=None: _cfg("https://opencode.ai/zen/go/v1/chat/completions"),
    )
    monkeypatch.setattr(httpx, "post", fake_post)
    wl.chat([{"role": "user", "content": "hi"}], config_path="x")
    assert calls == ["https://opencode.ai/zen/go/v1/chat/completions"], "不得拼出双重 /chat/completions"


def test_official_endpoint_sends_thinking_according_to_mode(monkeypatch):
    calls = []

    def fake_post(url, json=None, timeout=None, headers=None):
        calls.append({"url": url, "json": json, "headers": headers})
        return _Resp(200, "ok")

    monkeypatch.setattr(httpx, "post", fake_post)
    for mode, expect in (("none", "disabled"), ("high", "enabled")):
        calls.clear()
        monkeypatch.setattr(
            wl, "load_api_config",
            lambda config_path=None, m=mode: _cfg("https://api.deepseek.com/v1", thinking=m),
        )
        assert wl.chat([{"role": "user", "content": "hi"}], config_path="x") == "ok"
        c = calls[0]
        assert c["url"] == "https://api.deepseek.com/v1/chat/completions"
        assert c["json"]["thinking"] == {"type": expect}
        assert "x-opencode-session" not in c["headers"], "其它网关不应被注入 OpenCode 专属头"


def test_official_endpoint_400_thinking_fallback_keeps_headers(monkeypatch):
    calls = []

    def fake_post(url, json=None, timeout=None, headers=None):
        calls.append({"url": url, "json": dict(json or {}), "headers": dict(headers or {})})
        if len(calls) == 1:
            return _Resp(400)
        return _Resp(200, "fallback-ok")

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(wl, "load_api_config", lambda config_path=None: _cfg("https://api.deepseek.com"))
    assert wl.chat([{"role": "user", "content": "hi"}], config_path="x") == "fallback-ok"
    assert len(calls) == 2
    assert calls[0]["json"]["thinking"] == {"type": "enabled"}
    assert "thinking" not in calls[1]["json"], "旧端点 400 后应去掉 thinking 重试一次"
    assert calls[0]["headers"]["Authorization"] == calls[1]["headers"]["Authorization"] == "Bearer sk-test"
    assert calls[0]["url"] == calls[1]["url"] == "https://api.deepseek.com/chat/completions"
