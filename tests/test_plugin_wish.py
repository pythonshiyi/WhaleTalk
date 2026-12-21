"""AI 许愿式插件生成：create_plugin / plugin_manage 工具回归。"""
from __future__ import annotations

import json
import os

import pytest

import deepseek_client as dc
import plugin_system as ps
import agent_tools.tool_system as ts


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    old_dir = ps._DATA_DIR
    ps.configure(data_dir=str(tmp_path / "data"))
    ps.reset_for_tests()
    monkeypatch.setattr(dc, "WORKING_DIR", str(tmp_path / "workspace"), raising=False)
    yield
    ps.reset_for_tests()
    ps._DATA_DIR = old_dir


DEMO_MAIN = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("daily")
def daily(ctx, args):
    return {"ok": True, "msg": "日报已生成", "topic": ctx.cfg("topic", "AI")}

if __name__ == "__main__":
    plugin.run()
'''

DEMO_UI = '''<!doctype html><html><body><h1>AI 日报</h1>
<script src="/plugin-ui/_whale_bridge.js"></script>
<button onclick="whale.plugin.invoke('daily', {})">生成日报</button>
</body></html>'''


def _wish_plugin():
    return ts.create_plugin(
        name="AI 日报",
        id="ai_daily",
        description="自动生成 AI 日报的示例插件",
        files={
            "ui/index.html": DEMO_UI,
            "ui/app.js": "console.log('ai daily');",
            "main.py": DEMO_MAIN,
        },
        triggers=[{"type": "command", "command": "daily", "action": "daily"}],
        capabilities=[{
            "name": "p_ai_daily_generate",
            "description": "调用 AI 日报插件生成今日日报（用户在对话里要求生成 AI 日报时使用）",
            "parameters": {"type": "object", "properties": {}},
            "exec": {"type": "plugin", "action": "daily"},
            "perms": {},
            "groups": ["🔧 系统与基础"],
            "phrases": "生成 AI 日报",
        }],
        config_schema={
            "type": "object",
            "properties": {"topic": {"type": "string", "default": "AI"}},
        },
        permissions={"tools": ["get_date"], "secrets": [], "net": False, "files": [], "ai": True},
    )


def test_tools_registered_in_registry():
    assert dc.TOOL_CALL_MAP["create_plugin"] is ts.create_plugin
    assert dc.TOOL_CALL_MAP["plugin_manage"] is ts.plugin_manage
    desc = next(t["function"]["description"] for t in dc.TOOLS if t["function"]["name"] == "create_plugin")
    assert "插件" in desc and "界面" in desc
    assert "小游戏" in desc and "自动化" in desc


def test_create_plugin_wish_generates_ui_backend_and_tool():
    out = _wish_plugin()
    assert out.startswith("✅"), out
    assert "插件中心" in out
    info = ps.plugin_info("ai_daily")
    assert info["status"] == "running"
    assert info["ui"]["kind"] == "static"
    assert info["ui"]["url"] == "/plugin-ui/ai_daily/ui/index.html"
    assert info["capabilities"] == ["p_ai_daily_generate"]
    assert info["contributed_tools"] == ["p_ai_daily_generate"]
    assert info["config"]["topic"] == "AI"
    # 源码目录可继续编辑
    src_dir = os.path.join(dc.WORKING_DIR, "plugins", "ai_daily")
    assert os.path.isfile(os.path.join(src_dir, "plugin.json"))
    assert os.path.isfile(os.path.join(src_dir, "main.py"))
    assert os.path.isfile(os.path.join(src_dir, "ui", "index.html"))

    res = ps.invoke("ai_daily", "daily", {})
    assert res["ok"] and "日报已生成" in res["result"]
    tool_res = dc.TOOL_CALL_MAP["p_ai_daily_generate"]()
    assert "日报已生成" in str(tool_res)
    status, data, ctype = ps.read_ui_file("ai_daily", "ui/index.html")
    assert status == 200 and "text/html" in ctype and b"AI" in data
    assert b"_whale_bridge.js" in data


def test_create_plugin_scaffold_when_no_files():
    out = ts.create_plugin("默认示例", id="wish_default")
    assert out.startswith("✅"), out
    assert "示例" in out
    info = ps.plugin_info("wish_default")
    assert info["ui"]["kind"] == "static"
    assert ps.invoke("wish_default", "hello", {"text": "x"})["ok"]


def test_create_plugin_external_url_and_overwrite():
    out = ts.create_plugin(
        name="外部网站",
        id="web_app_x",
        files={"index.html": "<h1>v1</h1>"},
        ui={"title": "网站", "url": "http://127.0.0.1:9999/app"},
    )
    assert out.startswith("✅"), out
    info = ps.plugin_info("web_app_x")
    assert info["ui"]["kind"] == "url" and info["ui"]["url"] == "http://127.0.0.1:9999/app"
    assert ps.read_ui_file("web_app_x", "")[0] == 404

    out2 = ts.create_plugin(
        name="外部网站",
        id="web_app_x",
        files={"index.html": "<h1>v2</h1>"},
        manifest={
            "api": ps.API_VERSION, "id": "web_app_x", "name": "外部网站",
            "version": "1.2.0",
            "runtime": {"mode": "none"},
            "ui": {"title": "网站", "entry": "index.html"},
        },
    )
    assert out2.startswith("✅"), out2
    info2 = ps.plugin_info("web_app_x")
    assert info2["version"] == "1.2.0" and info2["ui"]["kind"] == "static"
    status, data, _ = ps.read_ui_file("web_app_x", "index.html")
    assert status == 200 and b"v2" in data


def test_create_plugin_rejects_bad_paths_and_partial_manifest():
    bad_path = ts.create_plugin("坏路径", id="bad_path", files={"../evil.txt": "x"})
    assert bad_path.startswith("错误")
    assert not os.path.exists(os.path.join(ps.plugins_root(), "evil.txt"))

    bad_id = ts.create_plugin(
        "坏ID", files={"ui/index.html": "<h1>x</h1>"},
        manifest={"api": ps.API_VERSION, "id": "Bad ID!", "name": "坏ID", "version": "1.0.0",
                  "runtime": {"mode": "none"}, "ui": {"entry": "ui/index.html"}},
    )
    assert bad_id.startswith("错误")
    assert not os.path.isdir(ps.plugin_dir("bad_id"))

    no_main = ts.create_plugin(
        "无后端", id="no_main",
        files={"ui/index.html": "<h1>x</h1>"},
        triggers=[{"type": "command", "command": "go", "action": "go"}],
    )
    assert no_main.startswith("错误") and "main.py" in no_main
    assert not os.path.isdir(ps.plugin_dir("no_main"))

    bad_manifest = ts.create_plugin(
        "坏manifest", files={"main.py": DEMO_MAIN},
        manifest={"api": "bad", "id": "bad_manifest", "name": "x", "version": "1.0.0",
                  "runtime": {"mode": "worker", "entry": "main.py"}},
    )
    assert bad_manifest.startswith("错误") and "api" in bad_manifest
    assert not os.path.isdir(ps.plugin_dir("bad_manifest"))


def test_plugin_manage_actions_roundtrip():
    assert _wish_plugin().startswith("✅")
    listed = ts.plugin_manage("list")
    assert "ai_daily" in listed and "有界面" in listed
    info = json.loads(ts.plugin_manage("info", plugin_id="ai_daily"))
    assert info["id"] == "ai_daily" and "logs" not in info
    inv = json.loads(ts.plugin_manage("invoke", plugin_id="ai_daily", call_action="daily", args={}))
    assert inv["ok"] and "日报已生成" in inv["result"]
    cfg = json.loads(ts.plugin_manage("config", plugin_id="ai_daily"))
    assert cfg["config"]["topic"] == "AI"
    saved = ts.plugin_manage("config", plugin_id="ai_daily", config={"topic": "大模型"})
    assert "大模型" in saved
    res = ps.invoke("ai_daily", "daily", {})
    assert "大模型" in res["result"]

    disabled = ts.plugin_manage("disable", plugin_id="ai_daily")
    assert "已停用" in disabled or "disabled" in disabled
    assert ps.plugin_info("ai_daily")["enabled"] is False
    assert ts.plugin_manage("enable", plugin_id="ai_daily").startswith("✅")
    assert ts.plugin_manage("reload", plugin_id="ai_daily").startswith("✅")
    assert ts.plugin_manage("stop", plugin_id="ai_daily").startswith("✅")
    assert ts.plugin_manage("start", plugin_id="ai_daily").startswith("✅")

    exp = json.loads(ts.plugin_manage("export", plugin_id="ai_daily"))
    assert exp["ok"] and os.path.isfile(exp["path"]) and exp["path"].endswith(".wtp")
    no_confirm = ts.plugin_manage("uninstall", plugin_id="ai_daily")
    assert no_confirm.startswith("错误") and "confirm" in no_confirm
    assert os.path.isdir(ps.plugin_dir("ai_daily")), "未确认不得卸载"
    un = json.loads(ts.plugin_manage("uninstall", plugin_id="ai_daily", confirm=True))
    assert un["ok"] and not os.path.isdir(ps.plugin_dir("ai_daily"))
    assert os.path.isdir(ps.plugin_data_dir("ai_daily")), "默认 keep_data=true 应保留私有数据"
    src_dir = os.path.join(dc.WORKING_DIR, "plugins", "ai_daily")
    reinstalled = ts.plugin_manage("install_path", path=src_dir)
    assert reinstalled.startswith("✅")
    assert "源码目录" in reinstalled
    assert ps.plugin_info("ai_daily")["status"] == "running"

    # 源码目录是单一事实源：改源码 → reload 自动同步并生效
    main_py = os.path.join(src_dir, "main.py")
    with open(main_py, encoding="utf-8") as f:
        src = f.read()
    with open(main_py, "w", encoding="utf-8", newline="\n") as f:
        f.write(src.replace("日报已生成", "日报已同步更新"))
    reloaded = ts.plugin_manage("reload", plugin_id="ai_daily")
    assert reloaded.startswith("✅") and "已从源码目录同步并热重载" in reloaded
    res = ps.invoke("ai_daily", "daily", {})
    assert "日报已同步更新" in res["result"]

    assert ts.plugin_manage("info", plugin_id="no_such_plugin").startswith("错误")
    assert ts.plugin_manage("bogus", plugin_id="ai_daily").startswith("错误")
    assert ts.plugin_manage("invoke").startswith("错误")
