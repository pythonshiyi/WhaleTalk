"""任务计划决策权回归：是否列计划由规划模型判断，代码只做结构校验。

历史缺陷：
1. 代码用关键词/长度/分号硬判定是否需要计划，Cookie/Header 粘贴被拆成多步计划；
2. 规划器返回空时又用本地启发式兜底，简单任务也会被套上计划。
现在：
- prepare 对非空目标一律交给规划模型判断；
- 模型返回空 steps / 规划失败 → 不建计划，按普通任务执行；
- 代码只过滤 key=value/Cookie 片段等伪步骤，并解析用户显式写出的步骤。
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import task_plan  # noqa: E402


class _Planner:
    def __init__(self, payload=None, exc=None):
        self.payload = payload
        self.exc = exc
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        cb = kwargs.get("on_content")
        if cb and self.payload is not None:
            cb(self.payload)
        return True


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(task_plan, "_WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(task_plan, "_PLAN_DIR", str(tmp_path / "plans"))
    monkeypatch.setattr(task_plan, "_ACTIVE", {})
    monkeypatch.setattr(task_plan, "_QUEUE", [])


def test_prepare_asks_planner_for_simple_goal_and_respects_empty_steps(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    planner = _Planner('{"strategy":"general","steps":[]}')
    assert task_plan.prepare(planner, "sess-simple", "只读：列出根目录前 5 个文件") is None
    assert planner.calls == 1, "简单任务也应由规划模型判断，而不是代码硬拦截"


def test_prepare_uses_planner_steps_for_multi_step_goal(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    payload = (
        '{"strategy":"code","steps":['
        '{"title":"阅读源码并定位问题"},'
        '{"title":"重构模块并运行测试"}]}'
    )
    planner = _Planner(payload)
    plan = task_plan.prepare(planner, "sess-multi", "先读源码，然后重构并跑测试")
    assert plan is not None and len(plan.steps) == 2
    assert planner.calls == 1


def test_explicit_user_steps_skip_planner(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    planner = _Planner(exc=AssertionError("显式步骤不应调用规划器"))
    goal = "第一步：阅读源码定位问题；第二步：重构模块并运行测试"
    plan = task_plan.create(planner, goal, "sess-explicit")
    assert planner.calls == 0
    assert len(plan.steps) == 2


def test_cookie_paste_planner_returns_empty_no_plan(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    cookie = (
        "cookie：\n_xsrf=abc123; _zap=4697c6de-4f34; d_c0=UuOXPmE4|1793494013; "
        "__snaker__id=S1HqJ0eDdTEnSZ22; q_c1=cb68799d|1795878085000; locale=zh-cn; "
        "ff_supports_webp=1; __zse_ck=005_fRyEfAFdDKin52SE/g4v8ascAhqhQ"
    )
    planner = _Planner('{"strategy":"general","steps":[]}')
    assert task_plan.prepare(planner, "sess-cookie", cookie) is None
    assert planner.calls == 1


def test_planner_cookie_fragments_are_filtered():
    payload = (
        '{"strategy":"general","steps":['
        '{"title":"_xsrf=04L4oVIDrV3Mrl9PKSYBm7OGQR5ng6Vf"},'
        '{"title":"locale=zh-cn"},'
        '{"title":"修复登录态校验 bug"},'
        '{"title":"运行相关测试并验证通过"}]}'
    )
    steps, _ = task_plan._parse_steps(payload, "修复登录 bug")
    titles = [s["title"] for s in steps]
    assert titles == ["修复登录态校验 bug", "运行相关测试并验证通过"]


def test_planner_failure_falls_back_to_no_plan(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    planner = _Planner(exc=RuntimeError("gateway down"))
    plan = task_plan.create(planner, "先读源码，然后重构并跑测试", "sess-fail")
    assert plan.steps == [], "规划失败时不应启用本地硬拆兜底"
    assert task_plan.prepare(planner, "sess-fail2", "先读源码，然后重构并跑测试") is None


def test_planner_single_valid_step_falls_back_to_no_plan(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    planner = _Planner('{"strategy":"general","steps":[{"title":"修复登录 bug"}]}')
    plan = task_plan.create(planner, "修复登录 bug", "sess-single")
    assert plan.steps == []


def test_planner_prompt_mentions_data_paste_and_model_decision():
    prompt = task_plan.PLANNER_PROMPT
    assert "Cookie" in prompt and "steps\":[]" in prompt
    assert "不要把这些片段拆成步骤" in prompt


def test_task_plan_enabled_defaults_off_and_env_overrides(monkeypatch):
    monkeypatch.delenv("WHALETALK_TASK_PLAN", raising=False)
    assert task_plan.enabled({}) is False
    assert task_plan.enabled({"task_plan_enabled": True}) is True
    monkeypatch.setenv("WHALETALK_TASK_PLAN", "1")
    assert task_plan.enabled({}) is True
    monkeypatch.setenv("WHALETALK_TASK_PLAN", "0")
    assert task_plan.enabled({"task_plan_enabled": True}) is False


def test_verification_only_step_is_research_not_code():
    payload = (
        '{"strategy":"code","steps":['
        '{"title":"修复 buggy.py 中的 add 函数","step_type":"code"},'
        '{"title":"运行 python test_buggy.py 确认全部用例通过并核验无回退","step_type":"code"}]}'
    )
    steps, _ = task_plan._parse_steps(payload, "修复 bug")
    assert steps[0]["step_type"] == "code"
    assert steps[1]["step_type"] == "research"
    assert task_plan.infer_step_type("运行 python test_buggy.py 验证通过") == "research"
