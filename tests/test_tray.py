"""托盘（任务栏图标）纯函数回归：状态摘要 / tooltip / token 格式化。

不依赖 pystray/Pillow —— TrayController 才用到它们，纯函数可独立测试。
"""
import pytest

import tray


def test_fmt_tokens():
    assert tray.fmt_tokens(0) == "0"
    assert tray.fmt_tokens(999) == "999"
    assert tray.fmt_tokens(3400) == "3.4k"
    assert tray.fmt_tokens(1_200_000) == "1.2M"
    assert tray.fmt_tokens(None) == "0"
    assert tray.fmt_tokens("bad") == "0"


def test_status_lines_empty():
    assert tray.status_lines(None) == []
    assert tray.status_lines({}) == []  # 空快照不产出状态行


def test_status_lines_content():
    st = {
        "full_auto": True, "model": "deepseek-flash",
        "monthly_cost": 12.5, "monthly_budget": 100,
        "usage_total": {"prompt": 1_200_000, "completion": 3400},
        "peak_hour": True,
        "trust": {"state": "unconfirmed", "pending": 1, "alerts": 0},
        "degrade": {"critical": 2},
    }
    d = dict(tray.status_lines(st))
    assert d["模式"] == "任务模式"
    assert d["模型"] == "deepseek-flash"
    assert d["本月"].startswith("¥12.50")
    assert d["累计"] == "↑1.2M ↓3.4k"
    assert d["时段"] == "高峰"
    assert "待确认 1" in d["内核"]
    assert d["降级"] == "2"


def test_status_lines_dialog_no_budget():
    d = dict(tray.status_lines({"full_auto": False, "model": "m", "monthly_cost": 0}))
    assert d["模式"] == "对话模式"
    assert d["本月"] == "¥0.00"
    assert "内核" not in d and "降级" not in d


def test_tooltip_text():
    t = tray.tooltip_text({"model": "deepseek-flash"}, 8745)
    assert "运行中" in t and "127.0.0.1:8745" in t and "deepseek-flash" in t
    assert "运行中" in tray.tooltip_text(None, None)


def test_trust_unconfirmed():
    assert tray.trust_unconfirmed({"trust": {"state": "unconfirmed"}}) is True
    assert tray.trust_unconfirmed({"trust": {"state": "ok"}}) is False
    assert tray.trust_unconfirmed(None) is False


def test_menu_signature_stable_and_sensitive():
    """菜单指纹：同内容稳定，任一可见字段变化即变——用于「仅变化时重建菜单」的门控。"""
    st = {"full_auto": False, "model": "m", "monthly_cost": 1.0}
    toggles = (False, True, True, False)
    base = tray.menu_signature(8745, "3.11.3", st, toggles)
    assert base == tray.menu_signature(8745, "3.11.3", dict(st), tuple(toggles))  # 同内容稳定
    assert base != tray.menu_signature(8745, "3.11.3", {"full_auto": False, "model": "m2"}, toggles)  # 模型变化
    assert base != tray.menu_signature(8745, "3.11.3", st, (True, True, True, False))  # 勾选态变化
    assert base != tray.menu_signature(9999, "3.11.3", st, toggles)  # 端口变化
    assert base != tray.menu_signature(8745, "9.9.9", st, toggles)  # 版本变化
    assert base != tray.menu_signature(8745, "3.11.3", {}, toggles)  # 空快照（状态行变化）


def test_notify_without_icon_is_safe():
    # 无托盘（未 run）时不得抛异常
    assert tray.notify("t", "m") is False


def test_icon_state_priority_and_running_jobs():
    assert tray.icon_state(None) == "ok"
    assert tray.icon_state({}) == "ok"
    assert tray.icon_state({"running_jobs": 2}) == "busy"
    assert tray.icon_state({"job_running": True}) == "busy"
    assert tray.icon_state({"trust": {"state": "unconfirmed"}}) == "attention"
    assert tray.icon_state({"degrade": {"critical": 1}}) == "attention"
    # attention 优先于 busy；作业计数兼容 running_jobs / job_running
    st = {"running_jobs": 3, "degrade": {"critical": 1}}
    assert tray.icon_state(st) == "attention"
    assert tray.running_jobs({"running_jobs": 3}) == 3
    assert tray.running_jobs({"job_running": True}) == 1
    assert tray.running_jobs(None) == 0
    assert tray.running_jobs({"running_jobs": "bad"}) == 0


def test_state_label_and_status_lines_extended():
    assert tray.state_label({}) == "运行中"
    assert tray.state_label({"running_jobs": 2}) == "处理中"
    assert tray.state_label({"trust": {"state": "unconfirmed"}}) == "需要确认"
    d = dict(tray.status_lines({
        "full_auto": False, "model": "m", "monthly_cost": 0,
        "running_jobs": 2, "privacy": True, "cautious_mode": True,
    }))
    assert d["任务"] == "处理中 2 个"
    assert d["隐私"] == "已开启"
    assert d["权限"] == "谨慎模式"


def test_tooltip_shows_busy_and_attention():
    busy = tray.tooltip_text({"model": "m", "running_jobs": 2}, 8745, "3.35")
    assert "运行中" in busy and "处理中 2 个任务" in busy and "127.0.0.1:8745" in busy
    att = tray.tooltip_text({"model": "m", "trust": {"state": "unconfirmed", "pending": 2},
                             "degrade": {"critical": 1}}, 8745)
    assert "待确认 2 项" in att and "降级 1 项" in att


def test_menu_signature_sensitive_to_icon_state():
    toggles = (False, True, True, False)
    base = tray.menu_signature(8745, "3.35", {"model": "m"}, toggles)
    busy = tray.menu_signature(8745, "3.35", {"model": "m", "running_jobs": 1}, toggles)
    assert base != busy


def test_tray_icon_image_states_and_badge():
    pytest.importorskip("PIL.Image")
    ImageChops = pytest.importorskip("PIL.ImageChops")
    ok = tray.tray_icon_image("ok", 64)
    busy = tray.tray_icon_image("busy", 64)
    att = tray.tray_icon_image("attention", 64)
    assert ok is not None and busy is not None and att is not None
    assert ok.size == (64, 64) and ok.mode == "RGBA"
    # 状态不同 → 图标像素不同（角标生效）；未知状态回退 ok
    assert ImageChops.difference(ok.convert("RGB"), busy.convert("RGB")).getbbox() is not None
    assert ImageChops.difference(ok.convert("RGB"), att.convert("RGB")).getbbox() is not None
    fallback = tray.tray_icon_image("bogus", 64)
    assert fallback is not None and fallback.size == (64, 64)


def test_find_app_browser_respects_tab_override(monkeypatch):
    import web_app
    monkeypatch.setenv("WHALETALK_BROWSER_MODE", "tab")
    assert web_app._find_app_browser() == ""


def test_brand_icon_assets_are_complete():
    from pathlib import Path
    Image = pytest.importorskip("PIL.Image")
    root = Path(tray.BASE_DIR)
    ico = Image.open(root / "app.ico")
    sizes = set(ico.ico.sizes())
    assert {(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)} <= sizes
    for rel in (
        "assets/brand/whale-logo.svg",
        "assets/brand/whale-logo-small.svg",
        "assets/brand/whale-logo-maskable.svg",
        "assets/brand/app-icon-256.png",
        "webui/public/favicon.svg",
        "webui/public/favicon.ico",
        "webui/public/favicon-16.png",
        "webui/public/favicon-32.png",
        "webui/public/apple-touch-icon.png",
        "webui/public/icons/icon-192.png",
        "webui/public/icons/icon-512.png",
        "webui/public/icons/icon-maskable-192.png",
        "webui/public/icons/icon-maskable-512.png",
    ):
        assert (root / rel).is_file(), rel
    # favicon.svg 与简化母版保持一致；PWA 图标尺寸正确
    assert (root / "webui/public/favicon.svg").read_bytes() == (root / "assets/brand/whale-logo-small.svg").read_bytes()
    assert Image.open(root / "webui/public/icons/icon-192.png").size == (192, 192)
    assert Image.open(root / "webui/public/icons/icon-512.png").size == (512, 512)
    assert Image.open(root / "webui/public/icons/icon-maskable-512.png").size == (512, 512)
    assert Image.open(root / "webui/public/apple-touch-icon.png").size == (180, 180)
