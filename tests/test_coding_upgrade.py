"""编码能力升级回归：编码策略/自动上下文/工具预激活/验证闭环/跨语言索引。"""
from __future__ import annotations

import types

import config_defaults as cd
import context_providers as cp
import code_intel
import deepseek_client as dc
from chat.loop import CodingGuard


def _chunk(tool_calls=None, content=None, finish=None):
    delta = types.SimpleNamespace(content=content, reasoning_content=None, tool_calls=tool_calls)
    choice = types.SimpleNamespace(delta=delta, finish_reason=finish)
    return types.SimpleNamespace(choices=[choice], usage=None)


def _tool_chunk(call_id, name, args="{}"):
    fn = types.SimpleNamespace(name=name, arguments=args)
    tc = types.SimpleNamespace(index=0, id=call_id, function=fn)
    return _chunk(tool_calls=[tc], finish="tool_calls")


def test_coding_guide_overrides_one_round_and_requires_verification():
    guide = cd.build_task_guide([{"role": "user", "content": "修复这个 bug"}])
    assert "[编码]" in guide
    assert "验证闭环" in guide
    assert "覆盖第9条" in guide
    assert "run_tests" in guide and "verify(action=\"project\")" in guide
    assert "仓库地图会自动注入" in guide
    # 非编码任务仍保持原效率约束，不注入编码规范
    plain = cd.build_task_guide([{"role": "user", "content": "你好"}])
    assert "[编码]" not in plain
    assert "一轮即够" in plain


def test_coding_round_budget_is_boosted_without_explicit_override():
    import api_server
    budget = api_server._Handler._round_budget
    coding_msgs = [{"role": "user", "content": "修复这个 bug"}]
    plain_msgs = [{"role": "user", "content": "你好"}]
    cfg = {"max_tool_rounds": 24, "coding_max_tool_rounds": 64}
    assert budget({}, cfg, coding_msgs) == 64
    assert budget({}, cfg, plain_msgs) == 24
    # 单次显式预算 / 用户显式改过全局预算时尊重用户
    assert budget({"max_tool_rounds": 12}, cfg, coding_msgs) == 12
    assert budget({}, {**cfg, "max_tool_rounds_explicit": True}, coding_msgs) == 24


def test_code_intel_indexes_python_and_js_and_invalidates(tmp_path):
    (tmp_path / "app.py").write_text("def foo():\n    return 1\n", encoding="utf-8")
    (tmp_path / "ui.ts").write_text(
        "import { x } from './x'\nexport function bar() { return x }\nconst y = bar()\n", encoding="utf-8")
    idx = code_intel.get_index(str(tmp_path), force=True)
    rels = {f["rel"] for f in idx["files"]}
    assert {"app.py", "ui.ts"} <= rels
    m = code_intel.build_repo_map(str(tmp_path))
    assert "app.py" in m and "ui.ts" in m and "foo" in m and "bar" in m
    defs, refs = code_intel.find_symbols(str(tmp_path), "bar")
    assert defs and defs[0]["file"] == "ui.ts"
    assert refs  # import 行/调用引用可定位

    (tmp_path / "app.py").write_text("def foo():\n    return 1\n\ndef baz():\n    return 2\n", encoding="utf-8")
    code_intel.invalidate(str(tmp_path / "app.py"))
    idx2 = code_intel.get_index(str(tmp_path))
    app = next(f for f in idx2["files"] if f["rel"] == "app.py")
    assert any(s["name"] == "baz" for s in app["symbols"])


def test_code_context_provider_injects_for_coding_only(tmp_path):
    (tmp_path / "main.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    deps = {
        "task_quality_guide": "x", "task_guide_builder": cd.build_task_guide,
        "tools_on": True, "default_prompt": "D", "dialog_prompt": "D",
        "data_dir": str(tmp_path), "active_dir": str(tmp_path),
        "trust_notice": lambda: "", "degrade_notice": lambda: "", "egress_notice": lambda: "",
    }
    out = cp.assemble(cp.Context(
        messages=[{"role": "user", "content": "修复 main.py 的 bug"}],
        cfg={}, deps=deps,
    ))
    injected = [i["name"] for i in out["receipt"]["injected"]]
    assert "context.code_context" in injected
    assert "[编码上下文·自动注入]" in out["text"]
    assert "main.py" in out["text"]

    plain = cp.assemble(cp.Context(
        messages=[{"role": "user", "content": "你好"}], cfg={}, deps=deps,
    ))
    assert "context.code_context" not in [i["name"] for i in plain["receipt"]["injected"]]


def test_smart_tools_auto_activates_coding_tools(monkeypatch):
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    script = [[_chunk(content="完成", finish="stop")]]
    recorded = []

    def fake_create(kw, attempts=3, stop_event=None):
        recorded.append(kw)
        return iter(script[0])

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    msgs = [{"role": "user", "content": "修复这个 bug"}]
    ok = client.chat(
        msgs, tools_enabled=True, smart_tools=True, max_tool_rounds=2,
        thinking="none", max_tokens=64,
    )
    assert ok is True
    names = {t["function"]["name"] for t in recorded[0]["tools"] if t.get("function")}
    assert {"read_file", "edit_file", "run_tests", "verify", "project_map"} <= names


def test_coding_guard_nudges_after_edit_and_clears_after_verify():
    g = CodingGuard(enabled=True)
    edit_calls = [{"id": "c1", "name": "edit_file", "args": "{}"}]
    edit_res = {"c1": ("edit_file", {"path": "a.py"}, "已替换 1 处，写入 a.py", 0.1)}
    notice = g.observe(edit_calls, edit_res)
    assert "编码验证闭环" in notice and "a.py" in notice and g.dirty

    # 验证失败：保留 dirty 并提示未通过
    fail_calls = [{"id": "c2", "name": "run_tests", "args": "{}"}]
    fail_res = {"c2": ("run_tests", {"path": "tests"}, "错误：测试未通过（退出码 1）\nFAILED", 0.1)}
    notice2 = g.observe(fail_calls, fail_res)
    assert "未通过" in notice2 and g.dirty

    # 验证通过：清空 dirty，不再提醒
    ok_calls = [{"id": "c3", "name": "run_tests", "args": "{}"}]
    ok_res = {"c3": ("run_tests", {"path": "tests"}, "退出码 0\n1 passed", 0.1)}
    assert g.observe(ok_calls, ok_res) == ""
    assert not g.dirty


def test_coding_guard_notice_injected_in_chat_loop(monkeypatch):
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    script = [
        [_tool_chunk("c1", "edit_file", '{"path":"a.py","new":"x"}')],
        [_chunk(content="改好了", finish="stop")],
    ]
    calls = {"n": 0}
    recorded = []

    def fake_create(kw, attempts=3, stop_event=None):
        recorded.append(kw)
        item = script[min(calls["n"], len(script) - 1)]
        calls["n"] += 1
        return iter(item)

    def fake_edit(path, old="", new=""):
        return f"已替换 1 处，写入 {path}"

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    monkeypatch.setitem(dc.TOOL_CALL_MAP, "edit_file", fake_edit)
    msgs = [{"role": "user", "content": "修复这个 bug"}]
    ok = client.chat(
        msgs, tools_enabled=True, smart_tools=False, max_tool_rounds=4,
        thinking="none", max_tokens=64,
    )
    assert ok is True
    assert calls["n"] == 2
    second_msgs = recorded[1]["messages"]
    assert any("[编码验证闭环]" in str(m.get("content") or "") for m in second_msgs)


def test_project_map_and_find_symbol_support_js(tmp_path):
    (tmp_path / "ui.ts").write_text(
        "export function renderPanel() {\n  return helper()\n}\n", encoding="utf-8")
    m = dc.project_map(str(tmp_path))
    assert "ui.ts" in m and "renderPanel" in m
    found = dc.find_symbol("renderPanel", str(tmp_path))
    assert "ui.ts" in found and "renderPanel" in found
