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


def test_official_endpoint_uses_native_by_default(monkeypatch):
    monkeypatch.setattr(dc, "native_search_mode", lambda: "auto")
    assert dc._use_native_search(_Client(True), True) is True
    assert dc._use_native_search(_Client(False), True) is False


def test_forced_modes(monkeypatch):
    monkeypatch.setattr(dc, "native_search_mode", lambda: "on")
    assert dc._use_native_search(_Client(False), True) is True
    monkeypatch.setattr(dc, "native_search_mode", lambda: "off")
    assert dc._use_native_search(_Client(True), True) is False


def test_no_search_requested_means_no_native(monkeypatch):
    monkeypatch.setattr(dc, "native_search_mode", lambda: "on")
    assert dc._use_native_search(_Client(True), False) is False


def test_config_default_is_auto():
    """默认 auto：只在官方端点启用，避免第三方网关首请求即 400。"""
    assert cd.DEFAULT_CONFIG.get("native_search") == "auto"


def test_both_paths_are_wired():
    """源码接线：纯对话与任务分支都要引用原生判定（防止只改一半）。"""
    src = open("deepseek_client.py", encoding="utf-8").read()
    assert src.count("_use_native_search(self, web_search)") >= 2
    assert "NATIVE_WEB_HINT" in src and "NATIVE_WEB_TOOLS" in src


def test_fallback_strips_native_tools():
    """400 回退时必须能把非 function 工具剥掉并补回抓取工具。"""
    src = open("deepseek_client.py", encoding="utf-8").read()
    assert "_has_native" in src
    assert "回退到抓取工具" in src
