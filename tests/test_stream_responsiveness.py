"""流式响应性能/可见性回归：
- 同一 (api_key, base_url, timeout) 的底层 OpenAI 客户端复用（避免每轮重建 httpx/SSL 池）
- OpenCode 网关会话头按请求附加（客户端可共享，不再写死在 default_headers）
- 作业事件文件句柄复用 + finish 落盘关闭，断点回放仍可读
"""
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import api_server  # noqa: E402
import deepseek_client as dc  # noqa: E402


def test_openai_client_reused_per_endpoint(monkeypatch):
    made = []

    class _FakeOpenAI:
        def __init__(self, **kw):
            made.append(kw)
            self.kw = kw

    monkeypatch.setattr(dc, "OpenAI", _FakeOpenAI)
    monkeypatch.setattr(dc, "_llm_http_client", lambda: object())
    tag = uuid.uuid4().hex
    a = dc._openai_for("k-" + tag, "https://example.invalid/v1", 5.0)
    b = dc._openai_for("k-" + tag, "https://example.invalid/v1/", 5.0)
    c = dc._openai_for("k2-" + tag, "https://example.invalid/v1", 5.0)
    assert a is b
    assert a is not c
    assert len(made) == 2


def test_gateway_headers_sent_per_request():
    cl = dc.DeepSeekClient(
        "k", base_url="https://opencode.ai/zen/go/v1", model="m", gateway_session="sess-xyz"
    )
    seen = {}

    class _Comp:
        def create(self, **kw):
            seen.update(kw)
            return "ok"

    class _Chat:
        completions = _Comp()

    class _Fake:
        chat = _Chat()

    cl.client = _Fake()
    assert cl._create_with_retry({"model": "m"}, attempts=1) == "ok"
    extra = seen.get("extra_headers") or {}
    assert extra.get("x-opencode-session") == "sess-xyz"
    assert "User-Agent" in extra


def test_chat_job_events_persist_and_close(tmp_path, monkeypatch):
    monkeypatch.setattr(api_server, "DATA_DIR", str(tmp_path))
    job = api_server._ChatJob("st-persist-test", "sid", "gw")
    job.emit("content", {"text": "a"})
    job.emit("reasoning", {"text": "b"})
    job.finish("done")
    assert job._evfile is None, "finish 后应关闭事件文件句柄"
    events, status = api_server._load_stream_events("st-persist-test", 0)
    assert status == "done"
    assert [(s, e) for s, e, _ in events] == [(0, "content"), (1, "reasoning")]
