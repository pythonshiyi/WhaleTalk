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
    """目录本身不超预算（单看地图）。"""
    text = dc.build_tool_index(dc.TOOLS, compact=True)
    assert len(text) <= dc._TOOL_MAP_MAX_CHARS


def test_total_tool_text_within_budget():
    """地图 + activate_tools schema 合计 ≤ 1000 字符（用户可接受上限）。"""
    act = len(json.dumps(dc.ACTIVATE_TOOL, ensure_ascii=False))
    text = dc.build_tool_index(dc.TOOLS, compact=True, max_chars=dc._tool_map_budget())
    assert act + len(text) <= dc.TOOL_MAP_TOTAL_BUDGET, f"合计 {act + len(text)} 字符"


def test_map_covers_every_group():
    """每个组都要出现，否则该组能力对模型等于不存在。"""
    text = dc.build_tool_index(dc.TOOLS, compact=True)
    for cat, members in dc.TOOL_GROUPS:
        if not members:
            continue
        bare = cat.split(" ", 1)[-1] if " " in cat else cat
        assert bare in text, f"能力地图缺少组：{bare}"


def test_map_lists_counts_not_full_enumeration():
    """不枚举全部 160 个工具名（那是旧行为，4361 字符）。"""
    text = dc.build_tool_index(dc.TOOLS, compact=True)
    named = sum(1 for t in dc.TOOLS if t["function"]["name"] in text)
    assert named < len(dc.TOOLS) // 2, f"地图里出现了 {named} 个工具名，应只列代表"


def test_map_keeps_anti_illusion_clause():
    """必须保留「未列出也归你所有」——否则模型会说「我没有这个能力」。"""
    text = dc.build_tool_index(dc.TOOLS, compact=True)
    assert "归你所有" in text or "不要" in text
    assert "activate_tools" in text


def test_preactivate_disabled_by_default():
    """默认不做关键词预激活（tools 数组稳定 → 前缀可缓存）。"""
    assert dc._tool_preactivate_enabled() is False


def test_preactivate_would_blow_budget():
    """说明为什么要关：一次关键词预激活就可能塞进数千字符的 schema。"""
    activated = set()
    dc._preactivate_from_messages(
        [{"role": "user", "content": "帮我把这份 csv 转成 excel"}], activated)
    chars = sum(len(json.dumps(t, ensure_ascii=False))
                for t in dc.TOOLS if t["function"]["name"] in activated)
    assert chars > 0
    assert chars > dc.TOOL_MAP_TOTAL_BUDGET, "预激活开销应显著大于预算，故默认关闭"


def test_full_index_still_available_for_offline_use():
    """完整枚举保留给 list_my_capabilities（按需付成本）。"""
    full = dc.build_tool_index(dc.TOOLS, compact=False)
    assert len(full) > dc._TOOL_MAP_MAX_CHARS
    for t in dc.TOOLS[:5]:
        assert t["function"]["name"] in full
