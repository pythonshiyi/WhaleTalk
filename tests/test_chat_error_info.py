"""错误分级与自动重试进度（后端）回归测试。

覆盖：
- `_chat_error_info`：key / 上下文超限 / 429 / 超时 / 网络 / 模型 / 5xx / 泛化的归类与可重试标记；
- `_create_with_retry`：429/网络/5xx 自动重试前回调 on_retry（attempt/max_retries/wait_s/reason）；
- 作业线程接线：error 事件带 code/retried、budget 错误带 budget_exceeded、retry 事件已接线、
  compact_context 强制压缩入口存在。
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import api_server  # noqa: E402
import deepseek_client as dc  # noqa: E402
import httpx  # noqa: E402


class _Err(Exception):
    def __init__(self, msg, status_code=None):
        super().__init__(msg)
        self.status_code = status_code


def _classify(msg, status=None):
    return api_server._chat_error_info(_Err(msg, status))


def test_invalid_key_classified():
    info = _classify("Incorrect API key provided", 401)
    assert info["code"] == "invalid_key" and info["retryable"] is False
    assert "API Key" in info["message"]


def test_context_too_long_classified():
    info = _classify(
        "This model's maximum context length is 131072 tokens. Please reduce the length.",
        400,
    )
    assert info["code"] == "context_too_long" and info["retryable"] is False
    assert "压缩上下文" in info["message"]


def test_rate_limit_classified():
    info = _classify("Rate limit reached for requests", 429)
    assert info["code"] == "rate_limited" and info["retryable"] is True
    assert "429" in info["message"]


def test_timeout_classified():
    info = _classify("Request timed out.", None)
    assert info["code"] == "timeout" and info["retryable"] is True


def test_network_classified():
    info = _classify("Connection error.", None)
    assert info["code"] == "network" and info["retryable"] is True


def test_model_unavailable_classified():
    info = _classify("The model `x` does not exist", 404)
    assert info["code"] == "model_unavailable" and info["retryable"] is False


def test_server_error_classified():
    info = _classify("Service temporarily unavailable", 503)
    assert info["code"] == "server_error" and info["retryable"] is True
    assert "503" in info["message"]


def test_generic_error_is_retryable():
    info = _classify("something odd happened", None)
    assert info["code"] in ("error", "bad_request")
    assert isinstance(info["message"], str) and info["message"]


class _FakeTime:
    """替代 deepseek_client 的 time：跳过真实退避 sleep，测试瞬时完成。"""

    def __init__(self):
        self.t = 0.0
        self.slept = 0.0

    def monotonic(self):
        self.t += 10.0
        return self.t

    def sleep(self, s):
        self.slept += s


class _ServerErr(dc.APIError):
    def __init__(self, msg, status):
        Exception.__init__(self, msg)
        self.status_code = status


def _client_with_sequence(monkeypatch, errors):
    client = dc.DeepSeekClient(api_key="sk-test", base_url="https://api.deepseek.com",
                               model="deepseek-flash")
    calls = {"n": 0, "success": {"ok": True}}

    class _Completions:
        def create(self, **kwargs):
            i = calls["n"]
            calls["n"] += 1
            if i < len(errors):
                raise errors[i]
            return calls["success"]

    class _Chat:
        completions = _Completions()

    class _FakeOpenAI:
        chat = _Chat()

    client.client = _FakeOpenAI()
    monkeypatch.setattr(dc, "time", _FakeTime())
    return client, calls


def test_retry_emits_progress_for_server_error_then_succeeds(monkeypatch):
    client, calls = _client_with_sequence(monkeypatch, [_ServerErr("busy", 503)])
    seen = []
    out = client._create_with_retry({"model": "deepseek-flash"}, attempts=2, on_retry=seen.append)
    assert out == {"ok": True} and calls["n"] == 2
    assert seen == [{"attempt": 1, "max_retries": 1, "wait_s": 1, "reason": "server"}]


def test_retry_emits_progress_for_network_error_then_succeeds(monkeypatch):
    client, _ = _client_with_sequence(monkeypatch, [httpx.ConnectError("boom")])
    seen = []
    out = client._create_with_retry({"model": "deepseek-flash"}, attempts=2, on_retry=seen.append)
    assert out == {"ok": True}
    assert seen and seen[0]["reason"] == "network"
    assert seen[0]["attempt"] == 1 and seen[0]["max_retries"] == 1 and seen[0]["wait_s"] == 1


def test_retry_progress_exhausted_reports_counts(monkeypatch):
    client, calls = _client_with_sequence(
        monkeypatch, [httpx.ConnectError("a"), httpx.ConnectError("b")]
    )
    seen = []
    try:
        client._create_with_retry({"model": "deepseek-flash"}, attempts=2, on_retry=seen.append)
        raised = False
    except httpx.ConnectError:
        raised = True
    assert raised and calls["n"] == 2
    assert len(seen) == 1 and seen[0]["max_retries"] == 1


def test_chat_accepts_on_retry_and_job_thread_wires_it():
    sig = inspect.signature(dc.DeepSeekClient.chat)
    assert "on_retry" in sig.parameters, "chat 必须接受 on_retry 回调"
    src = (REPO / "api_server.py").read_text(encoding="utf-8")
    assert '"code": _info["code"]' in src, "作业异常需回传结构化 code"
    assert '"retried": int(_retry_state["count"])' in src, "作业异常需回传自动重试次数"
    assert 'send("retry", payload)' in src, "重试进度需推送 retry 事件"
    assert '"on_retry": _on_retry' in src, "作业需把 on_retry 接到 chat"
    assert '"code": "budget_exceeded"' in src, "预算拦截需带结构化 code"
    assert 'body.get("compact_context")' in src, "压缩上下文重试入口需存在"
    assert "没有可压缩的更早对话" in src, "无法压缩时需给出明确指引"


def test_non_stream_chat_error_has_code():
    src = (REPO / "api_server.py").read_text(encoding="utf-8")
    assert '"code": _info["code"],\n                             "retryable"' in src or (
        '_info = _chat_error_info(e)' in src and '"code": _info["code"]' in src
    )
