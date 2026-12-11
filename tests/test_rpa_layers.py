"""RPA 增强层回归：DPI/窗口坐标系、控件查找、UIA 查找映射、视觉差分、状态机。

测试原则：不依赖真实鼠标键盘；需要屏幕/窗口的路径用 monkeypatch 注入假对象，
保证 CI 与无桌面会话也能稳定运行。
"""
import sys
import types

import pytest
from PIL import Image

import deepseek_client as dc
from agent_tools import rpa_core as core


# ── L0/L3 纯函数 ──────────────────────────────────────────────────
def test_format_rect_and_parse_area():
    assert core.format_rect((1, 2, 3, 4)) == "(1,2)-(3,4)"
    assert core.format_rect(None) == "?"
    assert core.parse_area("10,20,110,220") == (10, 20, 110, 220)
    assert core.parse_area("bad") is None
    assert core.parse_area("10,20,5,220") is None  # right <= left


def test_image_diff_detects_region_change():
    base = Image.new("RGB", (100, 80), "white")
    after = base.copy()
    for x in range(10, 40):
        for y in range(20, 50):
            after.putpixel((x, y), (0, 0, 0))
    diff = core.image_diff(base, after)
    assert diff["ratio"] > 0.05
    assert diff["changed"] is True
    assert diff["bbox"] == (10, 20, 39, 49)


def test_image_diff_static_is_zero():
    img = Image.new("RGB", (60, 40), "white")
    diff = core.image_diff(img, img.copy())
    assert diff["ratio"] == 0.0
    assert diff["changed"] is False


def test_wait_change_polls_until_change(monkeypatch):
    base = Image.new("RGB", (50, 50), "white")
    changed = base.copy()
    for x in range(50):
        changed.putpixel((x, 0), (255, 0, 0))
    frames = iter([base.copy(), base.copy(), changed])
    monkeypatch.setattr(core, "capture_image", lambda bbox=None: (next(frames), None))
    monkeypatch.setattr(core.time, "sleep", lambda _s: None)
    diff, err = core.wait_change(base, threshold=0.001, timeout=2, interval=0.01)
    assert err is None and diff["ratio"] > 0


# ── L1 控件 ───────────────────────────────────────────────────────
def test_resolve_control_by_text_and_class(monkeypatch):
    monkeypatch.setattr(core, "list_controls", lambda *a, **k: ({
        "window": {"hwnd": 1, "title": "demo"},
        "controls": [
            {"hwnd": 11, "class": "Edit", "text": "用户名"},
            {"hwnd": 12, "class": "Button", "text": "登录"},
            {"hwnd": 13, "class": "Button", "text": "取消"},
        ],
    }, None))
    hwnd, info, err = core.resolve_control(window="demo", text="登录", class_name="Button")
    assert err is None and hwnd == 12 and info["class"] == "Button"
    hwnd, info, err = core.resolve_control(window="demo", text="", class_name="Button", index=2)
    assert err is None and hwnd == 13


def test_set_control_text_reports_mismatch(monkeypatch):
    monkeypatch.setattr(core, "_send_text", lambda *a, **k: (True, 1))
    monkeypatch.setattr(core, "get_control_text", lambda *a, **k: "实际值")
    ok, err, readback = core.set_control_text(123, "期望值")
    assert ok is False and readback == "实际值" and "WM_SETTEXT" in err


def test_rpa_control_toggle_uses_checked_state(monkeypatch):
    monkeypatch.setattr(core, "resolve_control", lambda **k: (
        10, {"class": "Button", "text": "同意", "checked": 0, "enabled": True}, None))
    monkeypatch.setattr(core, "set_control_checked", lambda hwnd, want: (True, ""))
    monkeypatch.setattr(core, "_control_checked", lambda hwnd: 1)
    out = dc.rpa_control("toggle", hwnd=10)
    assert "checked 0→1" in out


# ── L2 UIA 查找映射 ────────────────────────────────────────────────
class _Rect:
    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom


class _FakeCtl:
    def __init__(self, name, ctype="ButtonControl", children=()):
        self.Name = name
        self.ControlTypeName = ctype
        self.AutomationId = name + "_id"
        self.ClassName = "Fake"
        self.BoundingRectangle = _Rect(0, 0, 10, 10)
        self.IsEnabled = True
        self.IsOffscreen = False
        self._children = list(children)

    def GetChildren(self):
        return self._children


def test_uia_find_returns_matching_object_not_wrong_index():
    """回归：按名称过滤后的第 N 个匹配，不能错拿全树第 N 个对象。"""
    c1 = _FakeCtl("保存")
    c2 = _FakeCtl("取消")
    c3 = _FakeCtl("保存副本")
    root = _FakeCtl("窗口", "WindowControl", [c1, c2, c3])
    ctrl, matches, err = core.uia_find(root, name="保存", index=2)
    assert err is None and ctrl is c3 and len(matches) == 2
    nodes = core.uia_walk(root, max_depth=2, max_items=10)
    assert [n["name"] for n in nodes] == ["窗口", "保存", "取消", "保存副本"]


def test_rpa_uia_missing_dependency_returns_install_hint(monkeypatch):
    monkeypatch.setattr(core, "_UIA_STATE", {
        "loaded": True, "module": None,
        "error": "UIA 语义层不可用：请安装 uiautomation（pip install uiautomation）",
    })
    out = dc.rpa_uia("tree")
    assert out.startswith("错误") and "uiautomation" in out


def test_rpa_uia_tree_and_invoke_with_fake_module(monkeypatch):
    invoked = []

    class _Invoke:
        def Invoke(self):
            invoked.append(True)

    class _Button(_FakeCtl):
        def GetInvokePattern(self):
            return _Invoke()

    button = _Button("保存")
    root = _FakeCtl("窗口", "WindowControl", [button])
    monkeypatch.setattr(core, "_UIA_STATE", {
        "loaded": True, "module": object(), "error": "",
    })
    monkeypatch.setattr(core, "uia_from_handle", lambda hwnd: (root, None))
    tree = dc.rpa_uia("tree", hwnd=1)
    assert "ButtonControl" in tree and "保存" in tree
    out = dc.rpa_uia("invoke", hwnd=1, name="保存")
    assert "UIA invoke 成功" in out and invoked == [True]


def test_rpa_uia_select_with_fake_module(monkeypatch):
    selected = []

    class _Selection:
        def Select(self):
            selected.append(True)

    class _Item(_FakeCtl):
        def GetSelectionItemPattern(self):
            return _Selection()

    item = _Item("列表项", "ListItemControl")
    root = _FakeCtl("窗口", "WindowControl", [item])
    monkeypatch.setattr(core, "_UIA_STATE", {
        "loaded": True, "module": object(), "error": "",
    })
    monkeypatch.setattr(core, "uia_from_handle", lambda hwnd: (root, None))
    out = dc.rpa_uia("select", hwnd=1, name="列表项", control_type="ListItem")
    assert "UIA select 成功" in out and selected == [True]


# ── 原有原语的窗口相对坐标 ─────────────────────────────────────────
def _fake_pyautogui():
    mod = types.SimpleNamespace()
    mod.FAILSAFE = True
    mod.calls = []

    def click(x, y, button="left", clicks=1):
        mod.calls.append(("click", x, y, button, clicks))

    def moveTo(x, y, duration=0.2):
        mod.calls.append(("move", x, y, duration))

    def size():
        return (2560, 1440)

    mod.click = click
    mod.moveTo = moveTo
    mod.size = size
    mod.pixel = lambda x, y: (255, 255, 255)
    return mod


def test_rpa_click_window_relative_coordinates(monkeypatch):
    fake = _fake_pyautogui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(core, "resolve_window", lambda w: (
        777, {"client": (100, 200, 900, 800, 800, 600)}, None))
    out = dc.rpa_click(10, 20, window="demo")
    assert "窗口 hwnd=777" in out
    assert fake.calls and fake.calls[0][1:3] == (110, 220)


def test_rpa_move_window_relative_coordinates(monkeypatch):
    fake = _fake_pyautogui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(core, "resolve_window", lambda w: (
        777, {"client": (50, 60, 900, 800, 850, 740)}, None))
    out = dc.rpa_move(5, 8, window="demo")
    assert "窗口 hwnd=777" in out
    assert fake.calls and fake.calls[0][1:3] == (55, 68)


def test_rpa_screen_size_includes_dpi(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyautogui", _fake_pyautogui())
    out = dc.rpa_screen_size()
    assert "2560 x 1440" in out and "DPI" in out


# ── L3/L4 工具入口 ────────────────────────────────────────────────
def test_rpa_verify_capture_then_diff(monkeypatch, tmp_path):
    base = Image.new("RGB", (80, 60), "white")
    after = base.copy()
    for x in range(80):
        after.putpixel((x, 0), (0, 0, 0))

    saved = tmp_path / "base.png"
    monkeypatch.setattr(core, "screenshot_region", lambda **k: (base, (0, 0, 80, 60), None))

    def _save(img, prefix=""):
        img.save(str(saved), "PNG")
        return str(saved), ""

    monkeypatch.setattr(core, "save_image", _save)
    cap = dc.rpa_verify("capture")
    assert "已保存基线截图" in cap

    monkeypatch.setattr(core, "screenshot_region", lambda **k: (after, (0, 0, 80, 60), None))
    out = dc.rpa_verify("diff", path_before=str(saved), threshold=0.01)
    assert "验证通过" in out and "变化" in out


def test_rpa_flow_runs_pure_sleep_step():
    out = dc.rpa_flow([{"action": "sleep", "seconds": 0.01}])
    assert "完成 1/1" in out


def test_rpa_flow_fails_fast_when_assert_fails(monkeypatch):
    monkeypatch.setattr(core, "wait_window", lambda *a, **k: (None, "未找到窗口"))
    out = dc.rpa_flow([{"action": "assert_window", "text": "绝不存在的窗口"}], retries=0)
    assert out.startswith("错误") and "第 1 步失败" in out


def test_rpa_flow_expect_text_reads_back_control(monkeypatch):
    monkeypatch.setattr(core, "resolve_control", lambda **k: (123, {"class": "Edit"}, None))
    monkeypatch.setattr(core, "get_control_text", lambda *a, **k: "已保存：鲸语")
    out = dc.rpa_flow([{
        "action": "sleep", "seconds": 0.01, "hwnd": 123, "expect_text": "鲸语",
    }])
    assert "完成 1/1" in out and "控件回读命中" in out

    monkeypatch.setattr(core, "get_control_text", lambda *a, **k: "别的值")
    out2 = dc.rpa_flow([{
        "action": "sleep", "seconds": 0.01, "hwnd": 123, "expect_text": "鲸语",
    }], retries=0)
    assert out2.startswith("错误") and ("expect_text" in out2 or "回读不含" in out2)
