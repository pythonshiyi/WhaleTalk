"""工具链改进提案回归：edit_file 契约/并发/锚点、计划覆盖校验、批量验收、结构化验收、md→docx。"""

from __future__ import annotations

import json
import threading

import pytest

import deepseek_client as dc  # noqa: F401  副作用导入：先载入 deepseek_client 触发工具注册，否则 import agent_tools 会循环导入报错
import task_plan


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    import permissions

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(permissions, "WORKSPACE_DIR", str(ws))
    monkeypatch.setenv("WHALETALK_AUTO_LINT", "0")
    return ws


def test_edit_file_replacements_native_and_tolerant(workspace):
    from agent_tools import tool_files as tf

    p = str(workspace / "a.txt")
    tf.write_file(p, "alpha\nbeta\ngamma\n")
    r = tf.edit_file(p, new="", replacements=[{"old": "alpha", "new": "A"}, {"old": "gamma", "new": "G"}])
    assert r.startswith("已替换 2 处") and "改动位置" in r
    assert "A" in open(p, encoding="utf-8").read()

    r2 = tf.edit_file(p, new="", replacements="[{'old': 'beta', 'new': 'B'},]")
    assert r2.startswith("已替换 1 处"), r2

    bad = tf.edit_file(p, new="", replacements="{bad json")
    assert bad.startswith("错误：") and "实际收到前 80 字符" in bad


def test_edit_file_anchor_insert_modes(workspace):
    from agent_tools import tool_files as tf

    p = str(workspace / "b.md")
    tf.write_file(p, "# T\n\n## A\ntext\n")
    r = tf.edit_file(p, new="APPEND\n", insert_append=True)
    assert r.startswith("已插入 1 处") and open(p, encoding="utf-8").read().endswith("APPEND\n")
    tf.edit_file(p, new="MID\n", insert_before="## A")
    content = open(p, encoding="utf-8").read()
    assert content.index("MID") < content.index("## A")
    tf.edit_file(p, new="AFTER\n", insert_after="## A\n")
    content = open(p, encoding="utf-8").read()
    assert content.index("## A") < content.index("AFTER") < content.index("text")
    r_missing = tf.edit_file(p, new="X", insert_before="NOPE")
    assert r_missing.startswith("错误：锚点未找到")


def test_edit_file_concurrent_same_path_serialized(workspace):
    from agent_tools import tool_files as tf

    p = str(workspace / "c.txt")
    lines = [f"LINE{i}_OLD" for i in range(12)]
    tf.write_file(p, "\n".join(lines) + "\n")
    errors = []

    def _work(i):
        out = tf.edit_file(p, old=f"LINE{i}_OLD", new=f"LINE{i}_NEW")
        if not out.startswith("已替换"):
            errors.append(out)

    threads = [threading.Thread(target=_work, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    final = open(p, encoding="utf-8").read()
    for i in range(12):
        assert f"LINE{i}_NEW" in final


def test_dev_plan_requirement_coverage_and_quote_hint(workspace):
    from agent_tools import tool_code as tc

    proj = str(workspace / "proj")
    goal = (
        "1. 支持 8Mbps 录像\n2. 支持移动侦测\n3. 支持云台控制\n"
        "4. 支持 180 天保存\n5. 提供报价\n"
    )
    out = tc.dev_plan("init", title="方案", goal=goal, steps=["实现录像与移动侦测"], path=proj)
    assert "覆盖校验：目标含 5 条编号需求" in out
    assert "未映射" in out
    assert "报价" in out and "数量/型号/单价/价格".split("/")[0] in out
    saved = json.load(open(f"{proj}/.whaletalk_plan.json", encoding="utf-8"))
    assert saved["requirement_coverage"]["total"] == 5
    assert saved["requirement_coverage"]["uncovered"]


def test_task_step_done_batch(workspace, tmp_path, monkeypatch):
    from agent_tools import tool_task

    plans = tmp_path / "plans"
    plans.mkdir()
    monkeypatch.setattr(task_plan, "_PLAN_DIR", str(plans))
    monkeypatch.setattr(task_plan, "_WORKSPACE_DIR", str(workspace))
    plan = task_plan.TaskPlan(
        plan_id="batch1234",
        session_id="s-batch",
        goal="批量步骤",
        steps=[{"title": "A"}, {"title": "B"}, {"title": "C"}],
    )
    task_plan.save(plan)
    doc = workspace / "batch.md"
    doc.write_text("# A\n\n# B\n", encoding="utf-8")
    out = tool_task.task_step_done(
        plan_id="batch1234",
        step_ids=[1, 2],
        evidence="同一文档已追加 A、B 章节",
        verification={"path": str(doc), "expect_contains": ["A"]},
    )
    assert "已批量验收 2 步" in out
    loaded = task_plan.load("batch1234")
    assert loaded.steps[0]["status"] == "done" and loaded.steps[1]["status"] == "done"
    assert loaded.steps[2]["status"] == "pending"


def test_verify_evidence_headings_and_tables(workspace, tmp_path, monkeypatch):
    ws = workspace
    monkeypatch.setattr(task_plan, "_WORKSPACE_DIR", str(ws))
    md = ws / "doc.md"
    md.write_text(
        "# 一、总览\n\n正文\n\n# 二、应答\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n# 三、报价\n",
        encoding="utf-8",
    )
    ok, res, text = task_plan.verify_evidence(
        "已核对", str(md), {"expect_headings": ["一、总览", "二、应答", "三、报价"], "expect_tables": 1}
    )
    assert ok is True, text
    ok2, _r2, text2 = task_plan.verify_evidence(
        "已核对", str(md), {"expect_headings": ["一、总览", "三、报价", "二、应答"]}
    )
    assert ok2 is False and "顺序不符" in text2
    ok3, _r3, text3 = task_plan.verify_evidence("已核对", str(md), {"expect_tables": 2})
    assert ok3 is False and "表格数" in text3


def test_verify_evidence_docx_auto_structure(workspace):
    from agent_tools import tool_docs as td

    p = str(workspace / "d.docx")
    md = "# 标题\n\n## 小节\n\n正文\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
    r = td.docx_build(p, md)
    assert "docx_check" in r
    ok, res, text = task_plan.verify_evidence(
        "docx 已生成", p, {"expect_contains": ["小节"], "expect_tables": 1}
    )
    assert ok is True, text
    assert res.get("docx", {}).get("tables") == 1
    ok2, _r, text2 = task_plan.verify_evidence("x", p, {"expect_headings": ["标题", "小节"]})
    assert ok2 is True and "标题顺序" in text2


def test_md_to_docx_source_export(workspace):
    from agent_tools import tool_docs as td

    src = workspace / "src.md"
    src.write_text("# 报价\n\n- 条目一\n\n| 名称 | 价格 |\n|---|---|\n| A | 待定 |\n", encoding="utf-8")
    out_docx = str(workspace / "out.docx")
    r = td.docx_build(out_docx, source=str(src))
    assert "已生成 Word 文档" in r and "表格 1" in r
    r2 = td.create_doc(str(workspace / "out2.docx"), source=str(src))
    assert r2.startswith("已创建文档") and "docx_check" in r2
