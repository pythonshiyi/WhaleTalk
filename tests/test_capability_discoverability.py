"""能力包可发现性回归：AI 在「实现/新增/扩展功能」时应能选到 create_capability。

覆盖五层修复：
1. 任务纪律常驻规则第 8 条显式给出选路（新增可复用工具能力 → 优先能力包）；
2. 紧凑能力地图与降级后的精简能力提示都展示 create_capability；
3. 工具描述/动作短语/语义检索覆盖「实现功能/新增功能/扩展功能/开发功能」等口语；
4. 旧插件关键词不再映射到空列表，而是指向 create_capability；
5. 任务模式上下文 Provider 即使没有任何已装能力包也给出引导；
6. create_capability 对漏填的 parameters/groups 做安全的归一化。
"""
import json

import pytest

import capability
import config_defaults as cd
import context_providers as cp
import deepseek_client as dc
import agent_tools.tool_system as ts


@pytest.fixture(autouse=True)
def _clean_capabilities():
    capability.reset_for_tests()
    yield
    capability.reset_for_tests()


def _tools_for(keyword):
    for kws, tools in dc._PREACTIVATE_HINTS:
        if keyword in kws:
            return set(tools)
    raise AssertionError("_PREACTIVATE_HINTS 中找不到关键词 %r" % keyword)


def test_task_guide_routes_new_tool_capability_to_capability_pack():
    core = cd.TASK_QUALITY_CORE
    assert "create_capability" in core
    assert "能力包" in core
    assert "新增可复用工具/接口/命令能力" in core
    assert "create_plugin" in core and "插件中心" in core
    # 原有「改主程序」选路口径不得被改坏（仍保留自动证明优先）
    assert '能被编译/测试证明的 → evolve(action="apply")' in core
    assert "tier=auto" in core
    assert 'evolve(action="propose")' in core


def test_compact_tool_map_shows_create_capability_within_budget():
    text = dc.build_tool_index(dc.TOOLS)
    assert "create_capability" in text
    assert "create_plugin" in text
    assert "能力包" in text
    # 显式配置预算时仍在预算内并保留扩展入口
    limited = dc.build_tool_index(dc.TOOLS, compact=True, max_chars=1000)
    assert "create_capability" in limited and "create_plugin" in limited
    assert len(limited) <= 1000


def test_smart_hint_keeps_capability_pack_guidance_after_map_drops():
    hint = dc.build_smart_hint({"read_file"}, dc.TOOLS)
    assert "create_capability" in hint
    assert "create_plugin" in hint
    assert "能力包" in hint
    assert len(hint) <= 1200


def test_natural_language_discovery_finds_create_capability():
    names = [t["function"]["name"] for t in dc.TOOLS]
    for q in (
        "实现功能", "实现一个功能", "新增功能", "扩展功能", "开发功能",
        "加个功能", "加个能力", "做个工具", "做一个工具", "能力包",
        "自定义工具",
    ):
        hits = dc._discover_tools(q, names)
        assert "create_capability" in hits, f"自然语言 {q!r} 应能找到 create_capability，实际：{hits}"
    for q in (
        "创建插件", "写个插件", "创建一个插件", "加个插件", "写个技能", "做一个插件",
        "做个小游戏", "做一个网站", "许愿", "自动化工具", "爬虫工具",
    ):
        hits = dc._discover_tools(q, names)
        assert "create_plugin" in hits, f"自然语言 {q!r} 应能找到 create_plugin，实际：{hits}"


def test_preactivate_keywords_cover_new_and_legacy_wording():
    for kw in ("实现功能", "新增功能", "扩展功能", "创建能力", "能力包"):
        assert "create_capability" in _tools_for(kw), f"预激活关键词 {kw!r} 未覆盖 create_capability"
    for kw in ("创建插件", "加个插件", "写个技能", "做一个插件", "许愿", "做个小游戏", "做一个网站"):
        assert "create_plugin" in _tools_for(kw), f"预激活关键词 {kw!r} 未覆盖 create_plugin"
    for kw in ("管理插件", "重载插件", "卸载插件", "更新插件"):
        assert "plugin_manage" in _tools_for(kw), f"预激活关键词 {kw!r} 未覆盖 plugin_manage"
    # 旧插件空映射必须清理：不允许存在工具集合为空的 hint 条目
    empty = [kws for kws, tools in dc._PREACTIVATE_HINTS if not tools]
    assert not empty, f"存在空预激活映射：{empty}"


def test_create_capability_description_and_schema_are_self_explanatory():
    schema = next(t["function"] for t in dc.TOOLS if t["function"]["name"] == "create_capability")
    assert "实现功能" in schema["description"]
    assert "能力包" in schema["description"]
    item = schema["parameters"]["properties"]["capabilities"]["items"]
    assert "parameters" in item["required"]
    assert "groups" in item["required"]
    for key in ("parameters", "exec", "perms", "groups", "io", "budget"):
        assert key in item["properties"], f"schema 缺少 {key} 说明"


def test_context_provider_guides_even_without_loaded_packs(monkeypatch):
    monkeypatch.setattr(capability, "list_plugins", lambda: [])
    out = cp._provide_capabilities(cp.Context())
    assert out and "create_capability" in out and "create_plugin" in out
    assert "能力包" in out
    assert "未装载额外能力包" in out


def test_context_provider_lists_loaded_packs_plus_guidance(monkeypatch):
    packs = [{"plugin_id": "demo-pack", "tools": ["p_demo_a", "p_demo_b"]}]
    monkeypatch.setattr(capability, "list_plugins", lambda: packs)
    out = cp._provide_capabilities(cp.Context())
    assert "create_capability" in out and "create_plugin" in out
    assert "demo-pack" in out and "p_demo_a" in out


def test_create_capability_normalizes_optional_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(capability, "user_dir", lambda: str(tmp_path))
    out = ts.create_capability("格式容错测试", capabilities=[{
        "name": "p_test_norm",
        "description": "复用内置 get_date 的测试能力",
        "exec": {"type": "builtin_ref", "tool": "get_date"},
        "perms": {"tools": ["get_date"]},
        "groups": "🔧 系统与基础",   # 字符串应归一成数组
        # parameters 故意省略 → 应补空 object schema
    }])
    assert out.startswith("✅"), out
    path = tmp_path / (capability.slugify("格式容错测试") + ".json")
    assert path.is_file()
    manifest = json.loads(path.read_text(encoding="utf-8"))
    cap = manifest["capabilities"][0]
    assert cap["parameters"] == {"type": "object", "properties": {}}
    assert cap["groups"] == ["🔧 系统与基础"]
    assert "p_test_norm" in [t["function"]["name"] for t in dc.TOOLS]
    assert any(p["plugin_id"] for p in capability.list_plugins())


def test_create_capability_missing_groups_falls_back_to_visible_group(tmp_path, monkeypatch):
    monkeypatch.setattr(capability, "user_dir", lambda: str(tmp_path))
    out = ts.create_capability("缺省分组测试", capabilities=[{
        "name": "p_test_default_group",
        "description": "缺 groups 时归入扩展能力组，保证能力地图可见",
        "parameters": {"type": "object", "properties": {}},
        "exec": {"type": "builtin_ref", "tool": "get_date"},
        "perms": {"tools": ["get_date"]},
    }])
    assert out.startswith("✅"), out
    manifest = json.loads((tmp_path / (capability.slugify("缺省分组测试") + ".json")).read_text(encoding="utf-8"))
    assert manifest["capabilities"][0]["groups"] == [capability.LEGACY_GROUP]
    assert any(cat == capability.LEGACY_GROUP for cat, _ in dc.TOOL_GROUPS)


def test_create_capability_still_rejects_missing_permission(tmp_path, monkeypatch):
    monkeypatch.setattr(capability, "user_dir", lambda: str(tmp_path))
    out = ts.create_capability("缺权限测试", capabilities=[{
        "name": "p_test_no_perm",
        "description": "builtin_ref 未声明 perms.tools 时应拒绝装载",
        "parameters": {"type": "object", "properties": {}},
        "exec": {"type": "builtin_ref", "tool": "get_date"},
        "perms": {},
        "groups": ["🔧 系统与基础"],
    }])
    assert out.startswith("错误")
    assert "perms.tools" in out
    assert not (tmp_path / (capability.slugify("缺权限测试") + ".json")).exists()
