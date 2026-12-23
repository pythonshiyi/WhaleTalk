"""P1-2 / P1-3：插件热重载配置迁移、actions 清单、重载差异与未知 action 提示。"""
from __future__ import annotations

import json
import os

import pytest

import deepseek_client as dc  # noqa: F401  副作用导入：触发工具注册
import plugin_system as ps


@pytest.fixture(autouse=True)
def _isolate(tmp_path):
    old_dir = ps._DATA_DIR
    old_rt = dict(ps._RUNTIMES)
    old_contrib = dict(ps._CONTRIB)
    ps.configure(data_dir=str(tmp_path / "data"))
    ps.reset_for_tests()
    yield
    ps.reset_for_tests()
    ps._DATA_DIR = old_dir
    ps._RUNTIMES.clear()
    ps._RUNTIMES.update(old_rt)
    ps._CONTRIB.clear()
    ps._CONTRIB.update(old_contrib)


def _manifest(pid, **kw):
    m = {
        "api": ps.API_VERSION,
        "id": pid,
        "name": "升级测试插件",
        "version": "1.0.0",
        "description": "插件升级特性测试",
        "runtime": {"mode": "worker", "entry": "main.py", "timeout": 10},
        "triggers": [{"type": "command", "command": "settings", "action": "get_settings"}],
        "permissions": {"tools": [], "secrets": [], "net": False, "files": []},
        "config_version": 1,
        "config_schema": {
            "type": "object",
            "properties": {
                "chars_max": {"type": "integer", "default": 6000, "minimum": 1000, "maximum": 8000},
                "greeting": {"type": "string", "default": "hi"},
            },
        },
    }
    m.update(kw)
    return m


MAIN_V1 = '''from whale_plugin import Plugin

plugin = Plugin()


@plugin.action("hello")
def hello(ctx, args):
    """打个招呼。"""
    return {"message": "v1"}


@plugin.action("get_settings")
def get_settings(ctx, args):
    return {"chars_max": ctx.cfg("chars_max"), "greeting": ctx.cfg("greeting")}


@plugin.action("ping")
def ping(ctx, args):
    return {"pong": True}


if __name__ == "__main__":
    plugin.run()
'''

MAIN_V2 = MAIN_V1.replace('return {"message": "v1"}', 'return {"message": "v2"}').replace(
    '@plugin.action("ping")\ndef ping(ctx, args):\n    return {"pong": True}\n',
    '@plugin.action("pong")\ndef pong(ctx, args):\n    return {"pong": 2}\n',
)

_HOOK_CODE = '''

@plugin.on_config_migrate
def _migrate(ctx, old, schema):
    new = dict(old)
    new["greeting"] = str(old.get("greeting") or "").upper()
    return new
'''
MAIN_HOOK = MAIN_V1.replace('if __name__ == "__main__":', _HOOK_CODE + '\n\nif __name__ == "__main__":')


def _write_plugin(root, manifest, main_py):
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "plugin.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    with open(os.path.join(root, "main.py"), "w", encoding="utf-8") as f:
        f.write(main_py)
    return root


def test_plugin_info_lists_registered_actions_and_invoke_reports_available(tmp_path):
    src = _write_plugin(tmp_path / "act_src", _manifest("act_plugin"), MAIN_V1)
    assert ps.install_from_payload({"path": str(src)})["ok"]

    info = ps.plugin_info("act_plugin")
    assert info and info["status"] == "running"
    actions = info["actions"]
    names = [a["name"] for a in actions]
    assert {"hello", "get_settings", "ping", "__job_status"} <= set(names)
    hello = next(a for a in actions if a["name"] == "hello")
    assert "打个招呼" in hello["description"]
    assert hello["params"] == []

    bad = ps.invoke("act_plugin", "no_such_action", {})
    assert bad["ok"] is False
    assert "可用 action" in bad["error"] and "hello" in bad["error"]
    assert "hello" in bad["available_actions"]


def test_reload_reports_action_diff(tmp_path):
    src = _write_plugin(tmp_path / "diff_src", _manifest("diff_plugin"), MAIN_V1)
    assert ps.install_from_payload({"path": str(src)})["ok"]
    assert "ping" in [a["name"] for a in ps.plugin_info("diff_plugin")["actions"]]

    with open(src / "main.py", "w", encoding="utf-8") as f:
        f.write(MAIN_V2)
    res = ps.reload_plugin("diff_plugin")
    assert res["ok"], res
    assert "pong" in res["added_actions"]
    assert "ping" in res["removed_actions"]
    names = [a["name"] for a in res["plugin"]["actions"]]
    assert "pong" in names and "ping" not in names


def test_reload_migrates_out_of_range_config_and_logs(tmp_path):
    manifest = _manifest("cfg_plugin")
    root = _write_plugin(tmp_path / "cfg_src", manifest, MAIN_HOOK)
    assert ps.install_from_payload({"path": str(root)})["ok"]
    # 模拟旧版本保存的越界旧值：chars_max=20000，schema 上限已改为 8000
    cfg_path = os.path.join(ps.plugin_data_dir("cfg_plugin"), "config.json")
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump({"chars_max": 20000, "greeting": "hi"}, f)

    res = ps.reload_plugin("cfg_plugin")
    assert res["ok"], res
    mig = res.get("config_migration") or []
    assert any(c.get("key") == "chars_max" and c.get("to") == 8000 for c in mig), mig
    # on_config_migrate 钩子也生效（greeting 被改为大写）
    assert any(c.get("key") == "greeting" and c.get("to") == "HI" for c in mig), mig
    assert ps.get_config("cfg_plugin")["chars_max"] == 8000
    assert ps.get_config("cfg_plugin")["greeting"] == "HI"
    info = ps.plugin_info("cfg_plugin")
    assert info["config"]["chars_max"] == 8000
    assert info["config_migration"] and info["config_migration"][0]["key"] == "chars_max"
    assert info["config_version"] == 1

    out = ps.invoke("cfg_plugin", "get_settings", {})
    assert out["ok"], out
    settings = json.loads(out["result"])
    assert settings == {"chars_max": 8000, "greeting": "HI"}
