"""字数/预算/截断元信息（P0-1 / P0-2 / P2-1 / P2-2）回归。"""
from __future__ import annotations

import json
import os
import types

import pytest

import deepseek_client as dc
import plugin_system as ps


def _chunk(content=None, finish=None, usage=None):
    delta = types.SimpleNamespace(content=content, reasoning_content=None, tool_calls=None)
    choice = types.SimpleNamespace(delta=delta, finish_reason=finish)
    return types.SimpleNamespace(choices=[choice], usage=usage)


def test_output_budget_and_config_are_clamped_to_max_output_tokens():
    import config_utils as cu

    assert cu.MAX_OUTPUT_TOKENS == 384 * 1024
    cfg = cu.normalize_config({"max_tokens": 500000, "max_context_tokens": 800000})
    assert cfg["max_tokens"] == 384 * 1024
    assert cfg["max_context_tokens"] == 800000  # 上下文上限不受输出上限影响

    class _CU:
        @staticmethod
        def load_config():
            return {"max_tokens": 500000}

    import sys

    old = sys.modules.get("config_utils")
    sys.modules["config_utils"] = _CU  # type: ignore[assignment]
    try:
        assert dc.get_output_budget() == 384 * 1024
    finally:
        if old is not None:
            sys.modules["config_utils"] = old
        else:
            sys.modules.pop("config_utils", None)


def test_chat_result_out_reports_finish_reason_usage_and_truncation(monkeypatch):
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    usage = types.SimpleNamespace(
        prompt_tokens=11, completion_tokens=22,
        prompt_cache_hit_tokens=3, prompt_cache_miss_tokens=8,
    )
    script = [[_chunk(content="半截"), _chunk(finish="length", usage=usage)]]

    def fake_create(kw, attempts=3, stop_event=None):
        return iter(script[0])

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    out = {}
    ok = client.chat(
        [{"role": "user", "content": "写长文"}], tools_enabled=False,
        thinking="none", max_tokens=64, result_out=out,
    )
    assert ok is True
    assert out["ok"] is True
    assert out["finish_reason"] == "length"
    assert out["truncated"] is True
    assert out["timed_out"] is False
    assert out["usage"]["prompt"] == 11
    assert out["usage"]["completion"] == 22


def test_chat_result_out_marks_stop(monkeypatch):
    import threading

    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    stop = threading.Event()
    stop.set()
    out = {}
    ok = client.chat(
        [{"role": "user", "content": "hi"}], pure_chat=True, thinking="none",
        stop_event=stop, result_out=out,
    )
    assert ok is False
    assert out["ok"] is False
    assert out["finish_reason"] == "aborted"
    assert out["timed_out"] is False


@pytest.fixture()
def _isolate_plugins(tmp_path):
    old_dir = ps._DATA_DIR
    old_rt = dict(ps._RUNTIMES)
    old_contrib = dict(ps._CONTRIB)
    ps.configure(data_dir=str(tmp_path / "data"))
    ps.reset_for_tests()
    yield
    ps.reset_for_tests()
    ps._DATA_DIR = old_dir
    ps._RUNTIMES.clear()
    ps._RUNTIMES.update(old_rt)
    ps._CONTRIB.clear()
    ps._CONTRIB.update(old_contrib)


def _write_plugin(root, manifest, main_py):
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "plugin.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    with open(os.path.join(root, "main.py"), "w", encoding="utf-8") as f:
        f.write(main_py)
    return root


def test_plugin_ai_meta_budget_and_usage_logging(tmp_path, monkeypatch, _isolate_plugins):
    manifest = {
        "api": ps.API_VERSION, "id": "meta_plugin", "name": "元信息插件",
        "version": "1.0.0", "description": "meta", "runtime": {"mode": "worker", "entry": "main.py", "timeout": 10},
        "triggers": [{"type": "command", "command": "ask", "action": "ask_meta"}],
        "permissions": {"tools": [], "secrets": [], "net": False, "files": []},
    }
    main_py = '''from whale_plugin import Plugin
plugin = Plugin()


@plugin.action("ask_meta")
def ask_meta(ctx, args):
    return ctx.ai_complete("请写长文", return_meta=True)


@plugin.action("ask_text")
def ask_text(ctx, args):
    return ctx.ai_complete("请写短文")


@plugin.action("budget")
def budget(ctx, args):
    return {"budget": ctx.ai_budget(8000, json_output=True)}


if __name__ == "__main__":
    plugin.run()
'''
    seen = {"calls": []}

    class FakeClient:
        def chat(self, messages, **kw):
            seen["calls"].append(kw)
            cb = kw.get("on_content")
            if cb:
                cb("半截回答")
            ro = kw.get("result_out")
            if isinstance(ro, dict):
                ro.update({
                    "ok": True, "finish_reason": "length",
                    "usage": {"prompt": 12, "completion": 34, "cache_hit": 0, "cache_miss": 12},
                    "truncated": True, "timed_out": False,
                })
            return True

    monkeypatch.setattr(dc, "get_active_client", lambda: FakeClient())
    monkeypatch.setattr(dc, "get_output_budget", lambda: 393200)
    root = _write_plugin(tmp_path / "meta_src", manifest, main_py)
    assert ps.install_from_payload({"path": str(root)})["ok"]

    out = ps.invoke("meta_plugin", "ask_meta", {})
    assert out["ok"], out
    meta = json.loads(out["result"])
    assert meta["ok"] is True and meta["text"] == "半截回答"
    assert meta["finish_reason"] == "length" and meta["truncated"] is True
    assert meta["timed_out"] is False
    assert meta["usage"]["completion"] == 34
    assert meta["usage"]["prompt"] == 12
    assert seen["calls"][0]["max_tokens"] == 393200, "不传 max_tokens 时也必须受统一上限约束"

    # 默认行为兼容：return_meta 未开仍返回纯文本
    out2 = ps.invoke("meta_plugin", "ask_text", {})
    assert out2["ok"] and out2["result"] == "半截回答"

    # P2-1：宿主预算估算辅助
    out3 = ps.invoke("meta_plugin", "budget", {})
    assert out3["ok"]
    budget_val = json.loads(out3["result"])["budget"]
    assert 8000 < budget_val <= 384 * 1024

    # P2-2：调用留痕（不含正文）
    info = ps.plugin_info("meta_plugin")
    ai_logs = [line for line in info["logs"] if "finish_reason=" in line]
    assert ai_logs and "finish_reason=length" in ai_logs[-1]
    assert "completion" in ai_logs[-1]
