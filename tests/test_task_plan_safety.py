"""任务计划/配方的安全与质量门槛。

背景：用户可能把整段 Cookie 粘进对话；旧实现会把 goal 原样写进
task_plans/*.json 与 recipes.json，并在下次作为「已验证配方」注入。
同时，简单问答也会被沉淀成 4-5 步配方，导致后续同类请求复用过度拆步。
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import task_plan  # noqa: E402


def _done_plan(goal, steps):
    plan = task_plan.TaskPlan(
        plan_id="p123456789ab", session_id="sess-safe", goal=goal,
        steps=[{"id": i + 1, "title": t, "status": "done"} for i, t in enumerate(steps)],
    )
    return plan


def test_plan_goal_and_step_are_redacted():
    raw = "XSRF-TOKEN=abc123; SUB=def456; ALF=02_789"
    plan = _done_plan(raw, [f"使用 {raw} 发请求", "核验结果"])
    assert "abc123" not in plan.goal and "def456" not in plan.goal
    assert "***" in plan.goal
    assert all("abc123" not in s["title"] for s in plan.steps)
    assert plan._secret_redacted is True


def test_recipe_skips_secret_goal(tmp_path):
    task_plan.configure(str(tmp_path / "plans"), str(tmp_path))
    plan = _done_plan("XSRF-TOKEN=abc123; SUB=def456，先发一条微博再核验",
                      ["发微博", "核验"])
    recipe, msg = task_plan.save_recipe(plan)
    assert recipe is None and "敏感" in msg


def test_recipe_skips_simple_question(tmp_path):
    task_plan.configure(str(tmp_path / "plans"), str(tmp_path))
    plan = _done_plan("现在的发布微博是什么样的存在？", ["查代码", "回答"])
    recipe, msg = task_plan.save_recipe(plan)
    assert recipe is None and "简单" in msg


def test_recipe_still_saves_real_multi_step_task(tmp_path):
    task_plan.configure(str(tmp_path / "plans"), str(tmp_path))
    plan = _done_plan("先读源码，然后重构模块并跑测试", ["读源码", "重构并跑测试"])
    recipe, msg = task_plan.save_recipe(plan)
    assert recipe is not None, msg
    rows = json.load(open(tmp_path / "plans" / "recipes" / "recipes.json", encoding="utf-8"))
    assert any(r.get("source_plan_id") == plan.plan_id for r in rows)
