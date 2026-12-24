"""直接改代码优先于 run_python 补丁脚本（能力发现 + 提示词回归）。

背景（用户实测）：鲸语改代码时经常用 run_python 写一个 Python 脚本去改文件，
而不是直接调用 edit_file/write_file。原因不是缺少工具，而是 smart_tools 点菜时
「改代码/修改代码」这类自然语言描述匹配不到 edit_file（描述里没有“代码”），
模型只激活到「编程与执行」组的 run_python，于是拿它当补丁器用。

锁定：
1. 用「改代码 / 修改代码 / 编辑代码 / 写代码 / 编辑文件」点菜都能召回 edit_file；
2. edit_file / write_file 的工具描述明确“局部修改首选 / 勿用 run_python 写补丁脚本”；
3. 每轮精简能力提示（build_smart_hint）明确提醒改代码用 read_file + edit_file。
"""
import config_defaults
import deepseek_client as dc


def _names():
    return {t["function"]["name"] for t in dc.TOOLS}


def test_code_edit_queries_discover_edit_file():
    names = _names()
    for q in ("改代码", "修改代码", "编辑代码", "写代码", "编辑文件", "改文件"):
        found = dc._discover_tools(q, names, limit=8)
        assert "edit_file" in found, f"「{q}」应召回 edit_file，实际 {found}"


def test_code_edit_activation_includes_edit_file():
    names = _names()
    for q in ("改代码", "修改代码", "编辑代码"):
        act = set()
        dc._expand_activation([q], names, act)
        assert "edit_file" in act, f"activate_tools([{q!r}]) 应激活 edit_file，实际 {sorted(act)}"


def test_tool_descriptions_steer_away_from_patch_scripts():
    by_name = {t["function"]["name"]: t["function"] for t in dc.TOOLS}
    edit_desc = by_name["edit_file"]["description"]
    write_desc = by_name["write_file"]["description"]
    assert "代码" in edit_desc and "局部修改首选" in edit_desc
    assert "局部修改用 edit_file" in write_desc
    assert "补丁脚本" not in edit_desc and "补丁脚本" not in write_desc


def test_smart_hint_reminds_direct_edit():
    hint = dc.build_smart_hint({"read_file"}, dc.TOOLS)
    assert "edit_file" in hint
    assert "write_file" in hint
    assert "read_file" in hint and "edit_file" in hint
    assert "不要用 run_python" not in hint and "_patch_*.py" not in hint


def test_task_guide_prefers_direct_file_tools():
    guide = config_defaults.TASK_QUALITY_CORE
    assert "read_file" in guide and "edit_file" in guide
    assert "_patch_*.py" not in guide
