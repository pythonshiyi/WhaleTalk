"""任务计划入口门槛：简单任务不再被拆成工程。

历史缺陷：任务模式对每条消息都调用规划器；规划器返回空时还会用本地启发式
兜底，而兜底会把一句话目标按分号/顺序词拆成多步。结果「列出前 5 个文件」
也会生成 5 步计划、读几十个文件。这里锁定：
- 只读/问答/短查询不建计划；
- 明确多步/长目标仍建计划；
- 配方/技能命中不被门槛误伤（它们需要按已验证步骤重放）。
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import task_plan  # noqa: E402


def test_simple_readonly_goals_do_not_need_plan():
    for goal in (
        "只读任务：列出 E:\\work 下前 5 个 .py 文件，并告诉我总数",
        "还记得任务吗？发了几条微博了？",
        "现在的发布微博是什么样的存在？",
        "你好",
    ):
        assert task_plan.needs_plan(goal) is False, goal


def test_multi_step_goals_still_need_plan():
    for goal in (
        "先读源码，然后重构模块并跑测试",
        "修复登录 bug，验证通过后提交",
        "研究一下微博自动发博的可行性并写报告",
        "做一个定时任务，每半小时自动发布一条微博",
        "Read the module, then refactor it and run tests",
    ):
        assert task_plan.needs_plan(goal) is True, goal


def test_simple_english_goals_do_not_need_plan():
    for goal in (
        "List the first 5 files and tell me the total",
        "What is the current date?",
        "Explain this function in one sentence",
    ):
        assert task_plan.needs_plan(goal) is False, goal


def test_prepare_skips_plan_for_simple_goal(tmp_path, monkeypatch):
    task_plan.configure(str(tmp_path / "plans"), str(tmp_path))
    called = []
    monkeypatch.setattr(task_plan, "create", lambda *a, **k: called.append(a) or None)
    assert task_plan.prepare(None, "sess-simple", "只读：列出根目录前 5 个文件") is None
    assert not called, "简单任务不应进入规划器"


def test_prepare_still_plans_multi_step_goal(tmp_path, monkeypatch):
    task_plan.configure(str(tmp_path / "plans"), str(tmp_path))
    called = []
    plan = task_plan.TaskPlan(plan_id="p123456789ab", session_id="sess-multi",
                              goal="先读源码，然后重构并跑测试",
                              steps=[{"id": 1, "title": "读源码"},
                                     {"id": 2, "title": "重构并跑测试"}])
    monkeypatch.setattr(task_plan, "create", lambda *a, **k: called.append(a) or plan)
    got = task_plan.prepare(None, "sess-multi", "先读源码，然后重构并跑测试")
    assert called and got is plan


def test_cookie_paste_never_becomes_task_plan(tmp_path, monkeypatch):
    """粘贴 Cookie/Header 片段不能被分号拆成多步计划（真实事故回归）。"""
    cookie = (
        "cookie：\n_xsrf=abc123; _zap=4697c6de-4f34; d_c0=UuOXPmE4|1793494013; "
        "__snaker__id=S1HqJ0eDdTEnSZ22; q_c1=cb68799d|1795878085000; locale=zh-cn; "
        "ff_supports_webp=1; __zse_ck=005_fRyEfAFdDKin52SE/g4v8ascAhqhQ"
    )
    assert task_plan.needs_plan(cookie) is False
    assert task_plan._heuristic_steps(cookie) == []
    task_plan.configure(str(tmp_path / "plans"), str(tmp_path))
    called = []
    monkeypatch.setattr(task_plan, "create", lambda *a, **k: called.append(a) or None)
    assert task_plan.prepare(None, "sess-cookie", cookie) is None
    assert not called, "Cookie 粘贴不应触发规划器"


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


def test_planner_single_valid_step_falls_back_to_no_plan(tmp_path, monkeypatch):
    class _Planner:
        def chat(self, messages, **kwargs):
            cb = kwargs.get("on_content")
            if cb:
                cb('{"strategy":"general","steps":[{"title":"修复登录 bug"}]}')
            return True

    monkeypatch.setattr(task_plan, "_WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(task_plan, "_PLAN_DIR", str(tmp_path / "plans"))
    plan = task_plan.create(_Planner(), "修复登录 bug", "sess-single")
    assert plan.steps == []
