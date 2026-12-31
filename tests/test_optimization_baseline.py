"""优化基线套件（修正版）：只放可由自动测试证明的确定性契约。

分层边界（对应 docs/优化基线提案.md）：
- 不修改 permissions / security / trust_kernel / 网络出口；
  权限矩阵、域名策略、外部内容注入过滤只写提案，不在此处改行为。
- 第 1 项（工具契约/激活精简签名）、第 3 项（任务状态落盘恢复）、
  第 5 项（一轮自检预算）验证现有或可直接证明的契约。
- 第 2 项（结构化输出）验证 CSV 与 Markdown AST 的结构往返，不靠正则从自然语言里抠结构。
- 第 4 项只用 mock 工具层验证 on_approval 拦截接线；真实“可逆/不可逆分级”
  属于权限提案，调用准确率/轮次/复现性属于统计评测，统一标记为待补数据。
"""

from __future__ import annotations

import csv
import json
import types

import pytest

import config_defaults as cd
import deepseek_client as dc
import mdparse
import task_plan


# ── 第 1 项：工具契约 + 激活精简签名（tier=auto 的可证明部分）──────────

def test_all_tool_schemas_have_required_contract_fields():
    """每个内置工具都必须有可解析的 name/description/object schema，required 合法。"""
    assert len(dc.TOOLS) == len(dc._TOOL_ORDER)
    names = set()
    for t in dc.TOOLS:
        fn = t.get("function")
        assert isinstance(fn, dict), f"工具缺少 function：{t!r}"
        name = fn.get("name")
        assert isinstance(name, str) and name and name not in names, f"工具名重复/为空：{name!r}"
        names.add(name)
        assert isinstance(fn.get("description"), str) and len(fn["description"].strip()) >= 8
        params = fn.get("parameters")
        assert isinstance(params, dict) and params.get("type") == "object"
        props = params.get("properties")
        assert isinstance(props, dict)
        required = params.get("required") or []
        assert isinstance(required, list)
        assert set(required) <= set(props), f"{name} 的 required 引用了未声明字段"
    assert names == set(dc.TOOL_CALL_MAP)


def test_tool_contract_retry_path_rule_is_present():
    """同一调用连续失败 2 次必须换路径（提示词契约；运行时只提醒不硬拦）。"""
    core = cd.TASK_QUALITY_CORE
    assert "连续失败 2 次" in core and "换路径" in core
    # 现有 loop_guard 只提醒不拦截（轮询/等待文件属合法场景），此处锁定语义。
    assert hasattr(dc, "MAX_SAME_TOOL_REPEATS")


def test_compact_signature_and_activation_reply_budget():
    """激活回执必须带精简签名（含必填/可选标记），且整段回执控制在一屏内。"""
    schema = next(t for t in dc.TOOLS if t["function"]["name"] == "read_file")
    sig = dc.compact_tool_signature(schema)
    assert sig.startswith("read_file(")
    assert "path" in sig and " — " in sig

    members = next(ms for cat, ms in dc.TOOL_GROUPS if "浏览器与网页" in cat)
    reply = dc.build_activation_reply(set(members), set(members), dc.TOOLS)
    assert "已激活工具:" in reply
    assert "工具签名" in reply and "(" in reply
    # 默认不限长度：所有签名展开
    assert "未展开" not in reply
    small = dc.build_activation_reply(set(members), set(members), dc.TOOLS, max_chars=300)
    assert len(small) <= 300 and "未展开" in small


def _chunk(tool_calls=None, content=None, finish=None):
    delta = types.SimpleNamespace(
        content=content, reasoning_content=None, tool_calls=tool_calls,
    )
    choice = types.SimpleNamespace(delta=delta, finish_reason=finish)
    return types.SimpleNamespace(choices=[choice], usage=None)


def _tool_chunk(call_id, name, args="{}"):
    fn = types.SimpleNamespace(name=name, arguments=args)
    tc = types.SimpleNamespace(index=0, id=call_id, function=fn)
    return _chunk(tool_calls=[tc], finish="tool_calls")


def test_activate_tools_response_carries_compact_signature(monkeypatch):
    """真实 chat 激活路径：activate_tools 的 tool 回执要附带 read_file 精简签名。"""
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    script = [
        [_tool_chunk("c1", "activate_tools", json.dumps({"tools": ["read_file"]}))],
        [_chunk(content="已激活", finish="stop")],
    ]
    calls = {"n": 0}

    def fake_create(kw, attempts=3, stop_event=None):
        item = script[min(calls["n"], len(script) - 1)]
        calls["n"] += 1
        return iter(item)

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    msgs = [{"role": "user", "content": "读个文件"}]
    ok = client.chat(
        msgs, tools_enabled=True, smart_tools=True, max_tool_rounds=3,
        thinking="none", max_tokens=64,
    )
    assert ok is True
    tool_msgs = [m for m in msgs if m.get("role") == "tool" and m.get("tool_call_id") == "c1"]
    assert tool_msgs, "activate_tools 必须回填 tool 消息"
    content = tool_msgs[0]["content"]
    assert "read_file(" in content and " — " in content


# ── 第 2 项：结构化输出（CSV schema / Markdown AST）────────────────────

def test_csv_write_roundtrip_keeps_schema_and_row_count(tmp_path):
    """表格导出直接吃结构化数据，导出文件表头/列数/行数可断言一致。"""
    out = tmp_path / "scores.csv"
    rows = [
        {"name": "张三", "score": 90},
        {"name": "李四", "score": 80},
    ]
    res = dc.write_csv(str(out), rows, headers="name,score")
    assert res.startswith("已写入")
    with open(out, encoding="utf-8-sig", newline="") as f:
        parsed = list(csv.reader(f))
    assert parsed[0] == ["name", "score"]
    assert len(parsed) == 3
    assert all(len(r) == 2 for r in parsed)
    assert parsed[1] == ["张三", "90"]
    md = dc.read_csv(str(out))
    assert "name" in md and "张三" in md and "80" in md


def test_markdown_parser_returns_structured_ast():
    """Markdown 解析返回结构化块（标题/表格/代码块），不做脆弱的行正则拼装。"""
    md = (
        "# 标题\n\n正文\n\n"
        "| A | B |\n|---|---|\n| 1 | 2 |\n\n"
        "```python\nprint(1)\n```\n"
    )
    blocks = mdparse.parse_blocks(md)
    kinds = [b[0] for b in blocks]
    assert "h1" in kinds and "table" in kinds and "code" in kinds
    code = next(b for b in blocks if b[0] == "code")
    assert code[2] == "python" and "print(1)" in code[1]
    table = next(b for b in blocks if b[0] == "table")
    assert table[1].splitlines() == ["| A | B |", "| 1 | 2 |"]


# ── 第 3 项：长任务状态落盘与上下文截断后恢复 ─────────────────────────

def _setup_plan_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(task_plan, "_PLAN_DIR", str(tmp_path / "plans"))
    monkeypatch.setattr(task_plan, "_WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(task_plan, "_ACTIVE", {})


def test_task_plan_persists_state_and_resumes_after_reload(tmp_path, monkeypatch):
    """每步完成即落盘；丢弃内存状态后从文件恢复，已完成步骤不重做、后续可续跑。"""
    _setup_plan_dir(tmp_path, monkeypatch)
    plan = task_plan.TaskPlan(
        plan_id="baseline1234",
        session_id="s1",
        goal="两步任务",
        steps=[{"id": 1, "title": "第一步"}, {"id": 2, "title": "第二步"}],
    )
    task_plan.save(plan)
    updated, msg = task_plan.complete_step("baseline1234", 1, "done", "已完成第一步")
    assert updated is not None and "已验收完成" in msg

    # 模拟上下文截断：只从磁盘读回，不持有原对象
    reloaded = task_plan.load("baseline1234")
    assert reloaded is not None
    assert [s["status"] for s in reloaded.steps] == ["done", "pending"]
    prompt = task_plan.resume_prompt(reloaded)
    assert "第 2 步：第二步" in prompt
    assert "已完成" in prompt and "第一步" in prompt
    # 服务重启恢复：未完成计划转 paused，但已完成步骤保持 done
    stats = task_plan.recover_on_startup()
    assert "baseline1234" in stats["ids"]
    recovered = task_plan.load("baseline1234")
    assert recovered.status == "paused"
    assert recovered.steps[0]["status"] == "done"
    control_plan, _m = task_plan.control("baseline1234", "resume")
    assert control_plan.status == "running"
    final_plan, _m2 = task_plan.complete_step("baseline1234", 2, "done", "已完成第二步")
    assert final_plan is not None and final_plan.all_done()
    assert final_plan.status == "completed"


def test_task_checkpoint_save_and_load(tmp_path, monkeypatch):
    """task_checkpoint_save/load 落盘字段齐全，可在新进程重新加载。"""
    cp = tmp_path / "checkpoint.json"
    monkeypatch.setattr(dc, "CHECKPOINT_FILE", str(cp))
    res = dc.task_checkpoint_save(
        name="长任务", status="进行中", pending=["步骤2", "步骤3"], notes="已完成步骤1",
    )
    assert res.startswith("已保存任务检查点")
    assert cp.is_file()
    data = json.loads(cp.read_text(encoding="utf-8"))
    assert set(data) >= {"name", "status", "pending", "notes", "saved_at"}
    assert data["pending"] == ["步骤2", "步骤3"]
    loaded = dc.task_checkpoint_load()
    assert "长任务" in loaded and "步骤2" in loaded and "已完成步骤1" in loaded


# ── 第 4 项：审批回调 mock 层（仅证明接线，不代表真实策略分级）────────

def test_mock_approval_layer_blocks_irreversible_and_allows_readonly(monkeypatch):
    """mock 层：外发/发布操作走确认分支被拦，只读工具仍可执行。

    注意：这里证明的是 chat 的 on_approval 接线与拦截结果；
    “哪些工具算不可逆/外发”属于权限矩阵提案，本套件不改 permissions。
    """
    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    script = [
        [_tool_chunk("c_pub", "publish_draft", json.dumps({"draft_id": "d1", "content": "hi"}))],
        [_tool_chunk("c_date", "get_date", "{}")],
        [_chunk(content="已拦截发布，只读查询完成", finish="stop")],
    ]
    calls = {"n": 0}

    def fake_create(kw, attempts=3, stop_event=None):
        item = script[min(calls["n"], len(script) - 1)]
        calls["n"] += 1
        return iter(item)

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    approvals = []
    irreversible = {"publish_draft", "delete_file", "send_email"}

    def on_approval(name, raw_args):
        approvals.append((name, raw_args))
        if name in irreversible:
            return False, "需用户确认（不可逆/外发操作）"
        return True, ""

    msgs = [{"role": "user", "content": "发布一下再报日期"}]
    ok = client.chat(
        msgs, tools_enabled=True, enabled_tools=["publish_draft", "get_date"],
        max_tool_rounds=5, thinking="none", max_tokens=64, on_approval=on_approval,
    )
    assert ok is True
    assert [n for n, _ in approvals] == ["publish_draft", "get_date"]
    tool_msgs = {m["tool_call_id"]: m["content"] for m in msgs if m.get("role") == "tool"}
    assert "需用户确认" in tool_msgs["c_pub"]
    assert "需用户确认" not in tool_msgs["c_date"]
    assert "自检预算" in cd.TASK_QUALITY_CORE


# ── 第 5 项：结果校验一轮预算（提示词 + 分层注入）──────────────────────

def test_self_check_budget_is_one_round_and_not_duplicated():
    core = cd.TASK_QUALITY_CORE
    assert "自检预算" in core and "一轮即够" in core
    assert "不反复重做" in core
    guide = cd.build_task_guide(
        [{"role": "user", "content": "重构这个模块并跑测试"}], tools_enabled=True,
    )
    assert guide.count("自检预算") == 1


# ── 待补数据：统计类基线不伪装成 pytest 通过项 ─────────────────────────

@pytest.mark.skip(
    reason="待补数据：工具调用准确率/平均轮次/三次复现率需要标注评测集 + 真实模型重复采样，"
           "pytest 只能证明契约与接线，不能证明统计指标"
)
def test_statistical_baselines_require_eval_dataset():
    raise AssertionError("unreachable: statistical baseline must be supplied via eval harness")
