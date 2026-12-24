"""P1-1 / P1-4 / P2-2 / P2-4 / P2-5：目标路由、project_info 路由表、依赖文案门禁、报错示例。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import deepseek_client as dc  # noqa: F401  触发工具注册
import task_plan
from agent_tools import tool_system as ts

REPO = Path(__file__).resolve().parent.parent


class _FakePlanner:
    def __init__(self, payload):
        self.payload = payload

    def chat(self, messages, **kwargs):
        cb = kwargs.get("on_content")
        if cb:
            cb(json.dumps(self.payload, ensure_ascii=False))
        return True


def test_classify_target_distinguishes_plugin_main_docs():
    assert task_plan.classify_target(
        r"优化 data\workspace\plugins\wechat_pub\main.py 的版本恢复逻辑"
    ) == "plugin"
    assert task_plan.classify_target("修复 api_server.py 的任务计划路由 bug") == "main"
    assert task_plan.classify_target("写一份本周工作周报") == "docs"


def test_plugin_plan_never_routes_to_self_evolve(tmp_path, monkeypatch):
    monkeypatch.setattr(task_plan, "_WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(task_plan, "_PLAN_DIR", str(tmp_path / "plans"))
    goal = r"修复 data\workspace\plugins\wechat_pub\main.py：写补丁验证，最后重载"
    payload = {"strategy": "code", "steps": [
        {"title": "写补丁并用 self_evolve 验证", "step_type": "code"},
        {"title": "调用 plugin_manage reload 重载插件", "step_type": "code"},
    ]}
    plan = task_plan.create(_FakePlanner(payload), goal, "sess-plugin")
    titles = [s["title"] for s in plan.steps]
    assert all("self_evolve" not in t and "evolve" not in t for t in titles), titles
    assert any("plugin_manage" in t for t in titles)
    prompt = task_plan.render_prompt(plan)
    assert "self_evolve" not in prompt and "evolve" not in prompt
    assert "plugin_manage" in prompt and "reload" in prompt
    assert plan.steps[0]["step_type"] == "code"


def test_main_route_uses_self_evolve_and_docs_route_writes_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(task_plan, "_WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(task_plan, "_PLAN_DIR", str(tmp_path / "plans"))
    main_plan = task_plan.TaskPlan(
        plan_id="mainroute1", session_id="s1", goal="修复 api_server.py 的任务计划路由",
        steps=[{"title": "改代码", "step_type": "code"}],
    )
    assert "evolve" in task_plan.render_prompt(main_plan)
    assert 'evolve(action="apply")' in task_plan.render_prompt(main_plan)
    docs_plan = task_plan.TaskPlan(
        plan_id="docsroute1", session_id="s1", goal="写一份本周工作周报",
        steps=[{"title": "写周报", "step_type": "docs"}],
    )
    assert "write_file" in task_plan.render_prompt(docs_plan)


def test_project_info_contains_unified_routing_table_and_detects_plugins(tmp_path, monkeypatch):
    import permissions

    ws = tmp_path / "ws"
    (ws / "plugins" / "wechat_pub").mkdir(parents=True)
    monkeypatch.setattr(permissions, "WORKSPACE_DIR", str(ws))
    out = ts.project_info()
    assert "目标探测" in out and "wechat_pub" in out
    assert "路由表" in out
    for line in task_plan.ROUTING_TABLE_LINES:
        assert line in out
    assert "plugin_manage" in out and "evolve" in out


def test_readme_has_same_routing_table_as_project_info():
    text = (REPO / "README.md").read_text(encoding="utf-8")
    for line in task_plan.ROUTING_TABLE_LINES:
        assert line in text, f"README 路由表与 task_plan.ROUTING_TABLE_LINES 不一致：{line}"


def test_check_deps_doc_count_consistency_gate():
    spec = importlib.util.spec_from_file_location("check_deps_gate", REPO / "tools" / "check_deps.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    direct = mod.parse_requirements(mod.REQUIREMENTS)
    core = mod.parse_requirements(mod.REQUIREMENTS_CORE)
    assert mod.doc_count_errors(direct, core) == [], "requirements 注释数量应与清单实际条数一致"
    # 人为少一条 → 门禁必须报出不一致
    wrong = direct[:-1]
    errs = mod.doc_count_errors(wrong, core)
    assert errs and any("能力依赖" in e for e in errs), errs


def test_plugin_manage_parameter_error_has_copyable_example():
    out = ts.plugin_manage("install_from_path")
    assert out.startswith("错误：")
    assert "正确示例" in out and "plugin_manage(action=\"install_from_path\"" in out
    out2 = ts.plugin_manage("install_path")
    assert "正确示例" in out2 and "path=" in out2


def test_search_local_file_error_suggests_read_file_example(tmp_path, monkeypatch):
    import permissions

    monkeypatch.setattr(permissions, "WORKSPACE_DIR", str(tmp_path))
    f = tmp_path / "main.py"
    f.write_text("print(1)\n", encoding="utf-8")
    out = dc.search_local(str(f), "print")
    assert out.startswith("错误：")
    assert "read_file(path=\"" in out and "main.py" in out
    assert "正确示例：search_local(" in out


def test_pytest_addopts_sets_windows_safe_basetemp():
    import tomllib

    cfg = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    addopts = cfg["tool"]["pytest"]["ini_options"]["addopts"]
    assert "--basetemp=.pytest_tmp" in addopts
