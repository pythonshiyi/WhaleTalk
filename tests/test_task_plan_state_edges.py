"""P0-2 / P1-5：task_plan 状态机异常边与证据校验负向用例（修改前红、修改后绿）。"""
from __future__ import annotations

import task_plan
import deepseek_client  # noqa: F401,E402  # 先初始化工具注册表，独立运行本文件也能导入 tool_task
from agent_tools import tool_task


def _setup(tmp_path, monkeypatch, steps=None):
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    plans = tmp_path / "plans"
    plans.mkdir(exist_ok=True)
    monkeypatch.setattr(task_plan, "_PLAN_DIR", str(plans))
    monkeypatch.setattr(task_plan, "_WORKSPACE_DIR", str(ws))
    monkeypatch.setattr(task_plan, "_QUEUE", [])
    monkeypatch.setattr(task_plan, "_ACTIVE", {})
    plan = task_plan.TaskPlan(
        plan_id="edge1234abcd",
        session_id="sess-edge",
        goal="修复模块代码并核对方案",
        steps=steps or [
            {"title": "修复模块代码", "step_type": "code"},
            {"title": "调研核对方案", "step_type": "research"},
        ],
    )
    task_plan.save(plan)
    return ws, plan


def test_code_step_rejects_zero_only_verification(tmp_path, monkeypatch):
    """只有 0/空默认值的 verification 不算可核验规则，code 步骤仍应拒收。"""
    _setup(tmp_path, monkeypatch)
    plan, msg = task_plan.complete_step(
        "edge1234abcd", 1, "done", "改完了",
        {"min_len": 0, "json_keys": [], "expect_tables": 0},
    )
    assert plan.steps[0]["status"] == "pending"
    assert "拒收" in msg and "可核验产物" in msg


def test_code_step_without_verification_is_rejected(tmp_path, monkeypatch):
    ws, _ = _setup(tmp_path, monkeypatch)
    plan, msg = task_plan.complete_step("edge1234abcd", 1, "done", "已改完代码")
    assert plan.steps[0]["status"] == "pending", "无产物验证的 code 步骤不得被标 done"
    assert plan.steps[0]["attempts"] == 0, "拒收不应累计失败次数"
    assert "拒收" in msg and "可核验产物" in msg

    out = tool_task.task_step_done(plan_id="edge1234abcd", step=1, status="done", evidence="改完了")
    assert out.startswith("错误：") and "可核验产物" in out


def test_artifact_step_requires_verification_but_research_allows_text(tmp_path, monkeypatch):
    ws, _ = _setup(tmp_path, monkeypatch, steps=[
        {"title": "生成报告文件", "step_type": "artifact"},
        {"title": "核对方案", "step_type": "research"},
    ])
    plan, msg = task_plan.complete_step("edge1234abcd", 1, "done", "报告已生成")
    assert plan.steps[0]["status"] == "pending" and "拒收" in msg

    plan, msg = task_plan.complete_step("edge1234abcd", 2, "done", "已读完并核对结论")
    assert plan.steps[1]["status"] == "done"
    assert "done" not in msg or "已验收完成" in msg

    artifact = ws / "report.md"
    artifact.write_text("# 报告\n结论通过\n", encoding="utf-8")
    plan, msg = task_plan.complete_step(
        "edge1234abcd", 1, "done", "报告已生成",
        {"path": str(artifact), "expect_contains": ["结论通过"]},
    )
    assert plan.steps[0]["status"] == "done"
    assert "验收" in msg and "包含" in msg


def test_done_step_cannot_be_marked_failed_and_progress_not_regress(tmp_path, monkeypatch):
    ws, _ = _setup(tmp_path, monkeypatch)
    artifact = ws / "module.py"
    artifact.write_text("x = 1\n", encoding="utf-8")
    plan, msg = task_plan.complete_step(
        "edge1234abcd", 1, "done", "已修改模块", {"path": str(artifact), "min_size": 3}
    )
    assert plan.steps[0]["status"] == "done" and plan.done_count() == 1

    plan, msg = task_plan.complete_step("edge1234abcd", 1, "failed", "反悔了")
    assert plan.steps[0]["status"] == "done", "已完成步骤不能被直接改标失败"
    assert "已验收完成" in msg and "control(retry" in msg
    assert not plan.steps[0]["last_error"]

    # 唯一合法重开路径：control(retry) → retrying，并写审计轨迹，进度分子不倒退
    plan, msg = task_plan.control("edge1234abcd", "retry", 1, reason="验收后发现遗漏需要重做")
    assert plan.steps[0]["status"] == "retrying"
    assert plan.status == "running"
    assert plan.done_count() == 1, "重开时进度不应回退"
    assert plan.all_done() is False
    assert plan.audit and plan.audit[-1]["action"] == "reopen_done_step"
    assert plan.audit[-1]["step"] == 1
    assert plan.audit[-1]["reason"] == "验收后发现遗漏需要重做"
    assert plan.audit[-1]["who"] and plan.audit[-1]["done_at"]

    # 重开后重新验收通过，审计保留
    plan, msg = task_plan.complete_step(
        "edge1234abcd", 1, "done", "重做后通过", {"path": str(artifact), "min_size": 3}
    )
    assert plan.steps[0]["status"] == "done"
    assert plan.done_count() == 1 and plan.audit


def test_failed_step_retry_keeps_pending_and_blocks_after_max_attempts(tmp_path, monkeypatch):
    ws, _ = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(task_plan, "MAX_STEP_ATTEMPTS", 3)
    for _ in range(task_plan.MAX_STEP_ATTEMPTS):
        plan, _msg = task_plan.complete_step("edge1234abcd", 1, "failed", "工具不可用")
    assert plan.steps[0]["status"] == "blocked"
    assert plan.steps[0]["attempts"] == task_plan.MAX_STEP_ATTEMPTS
    plan, _msg = task_plan.control("edge1234abcd", "retry", 1)
    assert plan.steps[0]["status"] == "pending" and plan.steps[0]["attempts"] == 0


def test_step_evidence_negative_cases(tmp_path, monkeypatch):
    ws, _ = _setup(tmp_path, monkeypatch, steps=[
        {"title": "修复代码", "step_type": "code"},
        {"title": "修复代码二", "step_type": "code"},
        {"title": "修复代码三", "step_type": "code"},
    ])
    ok, res, text = task_plan.verify_evidence("", str(ws / "x.py"), {})
    assert ok is False and "缺少 evidence" in text

    plan, msg = task_plan.complete_step("edge1234abcd", 1, "done", "已修复", verify_path=str(ws / "missing.py"))
    assert plan.steps[0]["status"] == "failed"
    assert "路径存在：否" in msg and "验收失败" in msg

    plan, msg = task_plan.complete_step("edge1234abcd", 2, "done", "已修复", verification="{not-json")
    assert plan.steps[1]["status"] == "failed"
    assert "verification 解析失败" in msg

    plan, msg = task_plan.complete_step("edge1234abcd", 3, "done", "已修复", verification={"expect_tables": 2},
                                        verify_path=str(ws / "missing2.md"))
    assert plan.steps[2]["status"] == "failed"

    empty = task_plan.verify_evidence("有证据", "", "not-a-json")
    assert empty[0] is False and "解析失败" in empty[2]
