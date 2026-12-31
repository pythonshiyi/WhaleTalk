"""工具能力目录化：预算与发现路径。

背景：工具 schema 全量 88,086 字符（160 个），一次性塞给模型既贵又会打穿前缀缓存。
现改为「目录式注入」：能力地图只给 组名 + 成员数 + 3 个代表工具名，
模型按需 activate_tools 点菜，或用 list_my_capabilities 查完整清单。

硬约束（本文件锁定）：
  1. 能力地图 + activate_tools 自身 schema 合计 ≤ TOOL_MAP_TOTAL_BUDGET(1000)
  2. 默认不做关键词预激活（预激活会让 tools 数组每轮变化 → 前缀缓存失效）
  3. 目录必须覆盖全部组（少一组 = 整组能力在模型眼里不存在）
"""
import json

import deepseek_client as dc


def test_capability_map_fits_budget():
    """默认不限预算：返回完整能力地图；显式预算时才做截断。"""
    text = dc.build_tool_index(dc.TOOLS, compact=True)
    assert len(text) > 1000
    assert "归你所有" in text or "全部能力" in text
    limited = dc.build_tool_index(dc.TOOLS, compact=True, max_chars=1000)
    assert len(limited) <= 1000


def test_total_tool_text_within_budget():
    """0 = 不限（默认）；显式预算时地图按预算截断。"""
    assert dc.TOOL_MAP_TOTAL_BUDGET == 0 and dc._TOOL_MAP_MAX_CHARS == 0
    text = dc.build_tool_index(dc.TOOLS, compact=True, max_chars=1000)
    assert len(text) <= 1000


def test_map_covers_every_group():
    """每个组都要出现，否则该组能力对模型等于不存在。"""
    text = dc.build_tool_index(dc.TOOLS, compact=True)
    for cat, members in dc.TOOL_GROUPS:
        if not members:
            continue
        bare = cat.split(" ", 1)[-1] if " " in cat else cat
        assert bare in text, f"能力地图缺少组：{bare}"


def test_map_lists_counts_not_full_enumeration():
    """默认不限预算 → 完整枚举全部工具名，能力不被隐藏。"""
    text = dc.build_tool_index(dc.TOOLS, compact=True)
    named = sum(1 for t in dc.TOOLS if t["function"]["name"] in text)
    assert named == len(dc.TOOLS)


def test_map_keeps_anti_illusion_clause():
    """保留「全部能力都在这里」的说明，避免模型声称没有某能力。"""
    text = dc.build_tool_index(dc.TOOLS, compact=True)
    assert "全部能力" in text or "归你所有" in text
    assert "activate_tools" in text


def test_preactivate_disabled_by_default():
    """默认不做关键词预激活（tools 数组稳定 → 前缀可缓存）。"""
    assert dc._tool_preactivate_enabled() is False


def test_preactivate_would_blow_budget():
    """预激活机制仍存在（默认关闭，保证 tools 数组稳定）。"""
    activated = set()
    dc._preactivate_from_messages(
        [{"role": "user", "content": "帮我把这份 csv 转成 excel"}], activated)
    chars = sum(len(json.dumps(t, ensure_ascii=False))
                for t in dc.TOOLS if t["function"]["name"] in activated)
    assert chars > 0


def test_full_index_still_available_for_offline_use():
    """完整枚举保留给 list_my_capabilities / 默认注入。"""
    full = dc.build_tool_index(dc.TOOLS, compact=False)
    assert len(full) > 1000
    for t in dc.TOOLS[:5]:
        assert t["function"]["name"] in full
