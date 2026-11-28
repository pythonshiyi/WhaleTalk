"""原生联网（服务端检索）接入回归。

背景：DeepSeek 自 2026-11-18 12:00 起，模型触发的服务端检索/抓取不再单独计费
（只算 Token）。声明方式是 tools 里的 {"type": "deepseek_web_search"}，
不是 function 工具。

我们的取舍：
- 官方端点用原生（服务端执行、结果带引用、不占工具 schema，提示词从 225 → 50 字符）
- 第三方兼容网关多半不认该工具类型，auto 模式下不赌，继续走自建抓取工具
- 真遇到 400 时由 _create_with_retry 剥掉原生工具并换回抓取工具（降级不硬失败）
"""
import config_defaults as cd
import deepseek_client as dc


class _Client:
    def __init__(self, official):
        self.is_official = official


def test_native_tools_shape_is_not_function_type():
    """原生工具必须是 {type: deepseek_web_search}，不是 function 工具。"""
    assert dc.NATIVE_WEB_TOOLS
    for t in dc.NATIVE_WEB_TOOLS:
        assert t["type"] == "deepseek_web_search"
        assert "function" not in t


def test_hint_much_shorter_than_scraping_hint():
    """原生路径不需要教「先搜再答」，提示词应显著更短。"""
    assert len(dc.NATIVE_WEB_HINT) < len(dc.WEB_SEARCH_HINT) / 3


def test_auto_mode_splits_by_endpoint(monkeypatch):
    """auto：官方走混合（原生＋爬虫），第三方网关只走爬虫（不赌兼容性）。"""
    monkeypatch.setattr(dc, "search_mode", lambda: "auto")
    assert dc._search_plan(_Client(True), True) == "hybrid"
    assert dc._search_plan(_Client(False), True) == "crawler"


def test_explicit_modes_are_respected(monkeypatch):
    """显式选 native/hybrid 且自检通过时，尊重用户选择。"""
    monkeypatch.setattr(dc, "_native_probe_ok", lambda c: True)
    for mode, expect in (("native", "native"), ("hybrid", "hybrid"), ("crawler", "crawler")):
        monkeypatch.setattr(dc, "search_mode", lambda m=mode: m)
        assert dc._search_plan(_Client(False), True) == expect


def test_native_ignored_probe_forces_crawler(monkeypatch):
    """实测：OpenCode 网关对该工具返回 200 但静默丢弃。

    自检未通过时，即使显式要 hybrid/native 也必须退回爬虫——否则模型会
    「假装联网」并自信答错（实测把「11-18 起免费」答成「改成按次收费」）。
    """
    monkeypatch.setattr(dc, "_native_probe_ok", lambda c: False)
    for mode in ("native", "hybrid"):
        monkeypatch.setattr(dc, "search_mode", lambda m=mode: m)
        assert dc._search_plan(_Client(False), True) == "crawler"


def test_official_endpoint_trusts_without_probe(monkeypatch):
    """官方端点不必自检（少一次探测请求）。"""
    monkeypatch.setattr(dc, "_native_probe_ok", lambda c: False)
    monkeypatch.setattr(dc, "search_mode", lambda: "hybrid")
    assert dc._search_plan(_Client(True), True) == "hybrid"


def test_session_falls_back_after_native_rejected(monkeypatch):
    """端点拒绝过一次原生工具后，本会话不再重试（否则每轮吃一次 400）。"""
    class Rejected(_Client):
        _native_disabled = True

    monkeypatch.setattr(dc, "search_mode", lambda: "hybrid")
    assert dc._search_plan(Rejected(True), True) == "crawler"


def test_no_search_requested_means_off(monkeypatch):
    monkeypatch.setattr(dc, "search_mode", lambda: "hybrid")
    assert dc._search_plan(_Client(True), False) == "off"


def test_hybrid_hint_covers_both_paths():
    """混合提示必须同时提到原生与爬虫，并说明何时换路、冲突以原文为准。"""
    h = dc.HYBRID_SEARCH_HINT
    assert "原生" in h and "search_web" in h
    assert "更多来源" in h or "更新" in h
    assert "原文" in h


def test_crawler_tools_do_not_require_activation():
    """联网工具必须开箱可用：混合/爬虫模式下不能要求先 activate_tools。"""
    src = open("deepseek_client.py", encoding="utf-8").read()
    assert src.count("_extra_crawl_allowed") >= 2
    assert "联网工具必须「开箱可用」" in src


def test_config_default_is_auto():
    """默认 auto：官方混合、网关爬虫；避免第三方网关首请求即 400。"""
    assert cd.DEFAULT_CONFIG.get("search_mode") == "auto"


def test_both_paths_are_wired():
    """源码接线：纯对话与任务分支都要用同一个策略判定（防止只改一半）。"""
    src = open("deepseek_client.py", encoding="utf-8").read()
    assert src.count("_plan = _search_plan(self, web_search)") == 1
    assert src.count("_extra_native") >= 2      # 至少两处装配点
    assert "NATIVE_WEB_HINT" in src and "NATIVE_WEB_TOOLS" in src


def test_fallback_strips_native_tools():
    """400 回退时必须能把非 function 工具剥掉并补回抓取工具。"""
    src = open("deepseek_client.py", encoding="utf-8").read()
    assert "_has_native" in src
    assert "回退到抓取工具" in src
