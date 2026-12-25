"""任务规划过程可视化（stage 事件 / 搭建动画数据）回归。"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import task_plan  # noqa: E402


class _FakePlanClient:
    def chat(self, messages, **kwargs):
        cb = kwargs.get("on_content")
        if cb:
            for chunk in (
                '{"strategy":"general","steps":[',
                '{"title":"备份配置"},',
                '{"title":"重启服务","depends_on":[1]}]}',
            ):
                cb(chunk)
        return True


def test_planning_emits_progress_stages(tmp_path, monkeypatch):
    task_plan.configure(str(tmp_path / "plans"), str(tmp_path))
    seen = []
    goal = "先读取源码，再重跑构建并跑测试"
    plan = task_plan.prepare(
        _FakePlanClient(), "sess-stage", goal,
        on_stage=lambda phase, text, detail="", **kw: seen.append((phase, text, detail, kw)),
    )
    assert plan is not None and len(plan.steps) >= 2
    phases = [p for p, _, _, _ in seen]
    assert "planning" in phases, "规划阶段应推送 stage(planning)"
    assert "planned" in phases, "规划完成应推送 stage(planned)"
    assert any(kw.get("chars", 0) > 0 for _, _, _, kw in seen), "规划流式进度应携带已起草字数"
    planned = [kw for ph, _, _, kw in seen if ph == "planned"]
    assert planned and planned[-1].get("steps") == len(plan.steps)


def test_simple_goal_model_decides_no_plan(tmp_path, monkeypatch):
    class _NoPlanClient:
        def chat(self, messages, **kwargs):
            cb = kwargs.get("on_content")
            if cb:
                cb('{"strategy":"general","steps":[]}')
            return True

    task_plan.configure(str(tmp_path / "plans"), str(tmp_path))
    seen = []
    monkeypatch.setattr(task_plan, "find_incomplete", lambda sid: None)
    out = task_plan.prepare(
        _NoPlanClient(), "sess-simple-stage", "只列出当前目录前 5 个文件",
        on_stage=lambda *a, **k: seen.append(a),
    )
    assert out is None
    phases = [a[0] for a in seen]
    assert "planning" in phases, "应由模型判断是否需要计划"
    assert "planned" not in phases, "模型返回空 steps 时不应伪造计划完成"
