"""鲸语插件系统回归：manifest / 打包 / 安装升级 / 隔离运行 / 触发 / 工具贡献 / 热插拔。"""
from __future__ import annotations

import base64
import io
import json
import os
import zipfile
from datetime import datetime

import pytest

import deepseek_client as dc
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


def _write_plugin(root, manifest, main_py=None, extra=None):
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "plugin.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    if main_py is not None:
        with open(os.path.join(root, "main.py"), "w", encoding="utf-8") as f:
            f.write(main_py)
    for rel, content in (extra or {}).items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    return root


def _manifest(pid="demo_plugin", **kw):
    m = {
        "api": ps.API_VERSION,
        "id": pid,
        "name": "演示插件",
        "version": "1.0.0",
        "description": "测试插件",
        "runtime": {"mode": "worker", "entry": "main.py", "timeout": 10},
        "triggers": [
            {"type": "command", "command": "hello", "action": "hello"},
            {"type": "webhook", "id": "hook", "path": "hook", "action": "on_hook"},
        ],
        "permissions": {"tools": [], "secrets": [], "net": False, "files": []},
        "config_schema": {
            "type": "object",
            "properties": {
                "greeting": {"type": "string", "default": "hi"},
                "loud": {"type": "boolean", "default": False},
            },
        },
    }
    m.update(kw)
    return m


DEMO_MAIN = '''from whale_plugin import Plugin

plugin = Plugin()


@plugin.action("hello")
def hello(ctx, args):
    msg = str(ctx.cfg("greeting", "hi"))
    if ctx.cfg("loud", False):
        msg = msg.upper()
    text = str(args.get("text") or "")
    ctx.log("hello " + text)
    return {"message": msg, "text": text, "trigger": ctx.trigger}


@plugin.action("on_hook")
def on_hook(ctx, args):
    return {"received": args.get("payload")}


@plugin.action("boom")
def boom(ctx, args):
    raise RuntimeError("boom!")


@plugin.on_start
def _start(ctx):
    ctx.log("started")


if __name__ == "__main__":
    plugin.run()
'''


# ── manifest 校验 ─────────────────────────────────────────────────────────

def test_validate_manifest_accepts_good_and_rejects_bad():
    ok, errs = ps.validate_manifest(_manifest())
    assert ok and errs == []

    bad_api = _manifest(api="whaletalk.plugin/2")
    assert not ps.validate_manifest(bad_api)[0]

    bad_id = _manifest(id="Bad Id!")
    assert not ps.validate_manifest(bad_id)[0]

    no_entry = _manifest(runtime={"mode": "worker", "entry": ""})
    assert not ps.validate_manifest(no_entry)[0]

    triggers_without_runtime = _manifest(runtime={"mode": "none"})
    ok, errs = ps.validate_manifest(triggers_without_runtime)
    assert not ok and any("none" in e for e in errs)

    bad_cron = _manifest(triggers=[{"type": "schedule", "id": "daily", "cron": "bad"}])
    assert not ps.validate_manifest(bad_cron)[0]

    dup_cmd = _manifest(triggers=[
        {"type": "command", "command": "hello", "action": "a"},
        {"type": "command", "command": "hello", "action": "b"},
    ])
    assert not ps.validate_manifest(dup_cmd)[0]

    bad_webhook = _manifest(triggers=[{"type": "webhook", "id": "../evil", "path": "../evil"}])
    assert not ps.validate_manifest(bad_webhook)[0]

    bad_cfg = _manifest(config_schema={"type": "array"})
    assert not ps.validate_manifest(bad_cfg)[0]


def test_validate_rejects_missing_entry_file(tmp_path):
    root = _write_plugin(tmp_path / "src", _manifest(), main_py=None)
    ok, errs, _ = ps.validate_plugin_dir(str(root))
    assert not ok and any("入口文件不存在" in e for e in errs)


def test_validate_ui_manifest_rules(tmp_path):
    assert not ps.validate_manifest(_manifest(ui={"title": "x"}))[0]
    assert not ps.validate_manifest(_manifest(ui={"url": "ftp://x"}))[0]
    assert not ps.validate_manifest(_manifest(ui={"entry": "../evil.html"}))[0]
    ok, errs = ps.validate_manifest(_manifest(ui={"title": "日报", "entry": "ui/index.html"}))
    assert ok, errs
    m = _manifest(ui={"title": "日报", "entry": "ui/missing.html"})
    root = _write_plugin(tmp_path / "src_missing_ui", m, DEMO_MAIN)
    ok2, errs2, _ = ps.validate_plugin_dir(str(root))
    assert not ok2 and any("UI 入口文件不存在" in e for e in errs2)


def test_static_ui_files_and_bridge_script(tmp_path):
    root = tmp_path / "ui_src"
    sc = ps.scaffold_plugin(str(root), plugin_id="ui_plugin", name="界面插件")
    assert sc["ok"]
    assert (root / "ui" / "index.html").is_file()
    res = ps.install_from_payload({"path": str(root)})
    assert res["ok"], res
    ui = res["plugin"]["ui"]
    assert ui["kind"] == "static" and ui["url"].endswith("/ui/index.html")
    assert ui["title"] == "界面插件"

    status, data, ctype = ps.read_ui_file("ui_plugin", "")
    assert status == 200 and "text/html" in ctype
    html = data.decode("utf-8")
    assert "/plugin-ui/_whale_bridge.js" in html
    assert "window.whale" in ps.bridge_script() and "chat.ask" in ps.bridge_script()
    # 默认页面路径也被接受
    status2, data2, _ = ps.read_ui_file("ui_plugin", "ui/index.html")
    assert status2 == 200 and data2 == data
    # 路径穿越/隐藏文件/不存在
    assert ps.read_ui_file("ui_plugin", "../plugin.json")[0] in (403, 404)
    assert ps.read_ui_file("ui_plugin", ".secret")[0] in (403, 404)
    assert ps.read_ui_file("ui_plugin", "nope.html")[0] == 404

    # 外部 URL 模式
    m = _manifest(pid="url_ui_plugin", ui={"title": "外部页", "url": "http://127.0.0.1:9000/app"})
    root2 = _write_plugin(tmp_path / "url_ui_src", m, DEMO_MAIN)
    res2 = ps.install_from_payload({"path": str(root2)})
    assert res2["ok"], res2
    ui2 = ps.plugin_info("url_ui_plugin")["ui"]
    assert ui2["kind"] == "url" and ui2["url"] == "http://127.0.0.1:9000/app"
    assert ps.read_ui_file("url_ui_plugin", "")[0] == 404


# ── 开发 / 打包 / 安装 / 分享 / 卸载全链路 ─────────────────────────────────

def test_scaffold_pack_install_invoke_export_uninstall(tmp_path):
    root = tmp_path / "demo_src"
    sc = ps.scaffold_plugin(str(root), plugin_id="demo_scaffold", name="脚手架插件")
    assert sc["ok"], sc
    assert os.path.isfile(root / "plugin.json") and os.path.isfile(root / "main.py")
    assert os.path.isfile(root / "ui" / "index.html")

    raw = ps.pack_directory(str(root))
    assert raw[:2] == b"PK"
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        assert "plugin.json" in zf.namelist() and "main.py" in zf.namelist()

    res = ps.install_archive(raw)
    assert res["ok"], res
    pid = "demo_scaffold"
    assert res["plugin"]["status"] == "running"
    assert res["plugin"]["id"] == pid
    assert any(t["type"] == "command" for t in res["plugin"]["triggers"])
    cap_name = sc["capability"]
    assert cap_name in [t["function"]["name"] for t in dc.TOOLS]

    out = ps.invoke(pid, "hello", {"text": "鲸语"})
    assert out["ok"], out
    assert "鲸语" in out["result"]
    assert ps.invoke(pid, None, {"text": "first"}).get("ok")  # 未指定 action → 取第一个触发器

    # 贡献成对话工具：exec.type=plugin → 独立插件进程执行
    tool_res = dc.TOOL_CALL_MAP[cap_name]()
    assert "你好，鲸语" in str(tool_res)

    info = ps.plugin_info(pid)
    assert info["status"] == "running"
    assert any("hello" in line or "started" in line for line in info["logs"])
    assert info["recent"], "调用记录应可追踪"

    exported = ps.export_plugin(pid)
    assert exported["ok"] and exported["filename"].endswith(".wtp")
    assert base64.b64decode(exported["package_base64"])[:2] == b"PK"

    removed = ps.uninstall_plugin(pid)
    assert removed["ok"]
    assert not os.path.isdir(ps.plugin_dir(pid))
    assert not os.path.isdir(ps.plugin_data_dir(pid))
    assert cap_name not in [t["function"]["name"] for t in dc.TOOLS]


def test_install_payload_formats_and_upgrade_preserves_data(tmp_path):
    manifest = _manifest(pid="fmt_plugin")
    res = ps.install_from_payload({"manifest": manifest, "files": {"main.py": DEMO_MAIN}})
    assert res["ok"], res
    assert ps.set_config("fmt_plugin", {"greeting": "你好"}).get("ok")
    out = ps.invoke("fmt_plugin", "hello", {})
    assert out["ok"] and "你好" in out["result"]

    # 升级（overwrite=true）：版本提升、私有配置保留
    m2 = dict(manifest)
    m2["version"] = "1.1.0"
    res2 = ps.install_from_payload({
        "manifest": m2, "files": {"main.py": DEMO_MAIN.replace('ctx.cfg("greeting", "hi")', 'ctx.cfg("greeting", "hi") + " v2"')},
        "overwrite": True,
    })
    assert res2["ok"], res2
    assert ps.plugin_info("fmt_plugin")["version"] == "1.1.0"
    assert ps.get_config("fmt_plugin")["greeting"] == "你好"
    out2 = ps.invoke("fmt_plugin", "hello", {})
    assert out2["ok"] and "你好 v2" in out2["result"]

    # 同 id 不覆盖则拒绝
    dup = ps.install_from_payload({"manifest": m2, "files": {"main.py": DEMO_MAIN}})
    assert not dup["ok"] and "已安装" in dup["error"]

    # 目录安装路径
    src = _write_plugin(tmp_path / "dir_src", _manifest(pid="dir_plugin"), DEMO_MAIN)
    res3 = ps.install_from_payload({"path": str(src)})
    assert res3["ok"], res3

    # 路径 .wtp 安装
    wtp = tmp_path / "dir_plugin.wtp"
    wtp.write_bytes(ps.pack_directory(str(src)))
    res4 = ps.install_from_payload({"path": str(wtp), "overwrite": True})
    assert res4["ok"], res4


def test_archive_safety_rejects_traversal_and_bad_manifest(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "x")
        zf.writestr("plugin.json", json.dumps(_manifest()))
    res = ps.install_archive(buf.getvalue())
    assert not res["ok"] and "非法路径" in res["error"]
    assert not os.path.exists(os.path.join(ps.plugins_root(), "evil.txt"))

    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zf:
        zf.writestr("plugin.json", json.dumps(_manifest(api="bad/api")))
        zf.writestr("main.py", DEMO_MAIN)
    res2 = ps.install_archive(buf2.getvalue())
    assert not res2["ok"] and "api 必须为" in res2["error"]

    res3 = ps.install_archive(b"not a zip")
    assert not res3["ok"]


# ── 触发 / 配置 / 生命周期 ────────────────────────────────────────────────

def test_webhook_and_command_resolution_and_config_restart(tmp_path):
    root = _write_plugin(tmp_path / "hook_src", _manifest(pid="hook_plugin"), DEMO_MAIN)
    assert ps.install_from_payload({"path": str(root)})["ok"]

    # 用命令名调用也能解析到 action
    out = ps.invoke("hook_plugin", "hello", {"text": "cmd"})
    assert out["ok"] and out["action"] == "hello" and "cmd" in out["result"]

    wh = ps.handle_webhook("hook_plugin", "hook", {"ping": 1})
    assert wh["ok"] and "ping" in wh["result"]
    wh2 = ps.handle_webhook("hook_plugin", "hook", {"ping": 2})
    assert wh2["ok"]
    missing = ps.handle_webhook("hook_plugin", "nope", {})
    assert not missing["ok"] and "未找到" in missing["error"]

    # 配置类型校验 + 保存后自动重启生效
    bad = ps.set_config("hook_plugin", {"loud": "not-bool"})
    assert not bad["ok"]
    unknown = ps.set_config("hook_plugin", {"no_such_key": 1})
    assert not unknown["ok"]
    old_pid = ps.plugin_info("hook_plugin")["runtime"]["pid"]
    saved = ps.set_config("hook_plugin", {"loud": True, "greeting": "hello"})
    assert saved["ok"]
    info = ps.plugin_info("hook_plugin")
    assert info["runtime"]["pid"] != old_pid
    out2 = ps.invoke("hook_plugin", "hello", {})
    assert out2["ok"] and "HELLO" in out2["result"]


def test_schedule_tick_fires_once_per_minute(tmp_path, monkeypatch):
    manifest = _manifest(pid="cron_plugin", triggers=[
        {"type": "schedule", "id": "every_min", "cron": "* * * * *", "action": "hello"},
    ])
    root = _write_plugin(tmp_path / "cron_src", manifest, DEMO_MAIN)
    assert ps.install_from_payload({"path": str(root)})["ok"]
    now = datetime(2026, 12, 20, 9, 30, 5)
    fired = ps.tick(now=now, run_async=False)
    assert any(x["plugin_id"] == "cron_plugin" and x["action"] == "hello" for x in fired)
    recent = ps.plugin_info("cron_plugin")["recent"]
    assert recent and recent[0]["trigger"] == "schedule" and recent[0]["action"] == "hello"
    n = len(recent)
    assert ps.tick(now=now, run_async=False) == [], "同一分钟同一触发器不得重复触发"
    assert len(ps.plugin_info("cron_plugin")["recent"]) == n
    assert ps.tick(now=datetime(2026, 12, 20, 9, 31, 0), run_async=False)
    assert ps.tick(now=datetime(2026, 12, 20, 9, 31, 1), run_async=False) == []


def test_disable_enable_reload_and_oneshot_mode(tmp_path):
    root = _write_plugin(tmp_path / "src", _manifest(pid="life_plugin"), DEMO_MAIN)
    assert ps.install_from_payload({"path": str(root)})["ok"]
    cap_name = "p_life_plugin_hello"
    # 未在 manifest 声明 capabilities，这里只验证进程与启停
    assert ps.plugin_info("life_plugin")["status"] == "running"
    dis = ps.disable_plugin("life_plugin")
    assert dis["ok"] and ps.plugin_info("life_plugin")["status"] == "disabled"
    assert ps.invoke("life_plugin", "hello", {})["ok"] is False
    en = ps.enable_plugin("life_plugin")
    assert en["ok"] and ps.plugin_info("life_plugin")["status"] == "running"
    stop = ps.stop_plugin("life_plugin")
    assert stop["ok"] and ps.plugin_info("life_plugin")["status"] == "stopped"
    assert ps.start_plugin("life_plugin")["ok"]
    rel = ps.reload_plugin("life_plugin")
    assert rel["ok"] and ps.plugin_info("life_plugin")["status"] == "running"
    assert cap_name not in [t["function"]["name"] for t in dc.TOOLS]

    # oneshot：每次调用一次性子进程，不保留常驻进程
    m = _manifest(pid="oneshot_plugin", runtime={"mode": "oneshot", "entry": "main.py", "timeout": 10})
    m["triggers"] = [{"type": "command", "command": "hello", "action": "hello"}]
    root2 = _write_plugin(tmp_path / "oneshot_src", m, DEMO_MAIN)
    assert ps.install_from_payload({"path": str(root2)})["ok"]
    info = ps.plugin_info("oneshot_plugin")
    assert info["status"] == "ready" and info["runtime"]["mode"] == "oneshot"
    o1 = ps.invoke("oneshot_plugin", "hello", {"text": "one"})
    o2 = ps.invoke("oneshot_plugin", "hello", {"text": "two"})
    assert o1["ok"] and o2["ok"] and "one" in o1["result"] and "two" in o2["result"]


def test_worker_exception_does_not_kill_process(tmp_path):
    root = _write_plugin(tmp_path / "boom_src", _manifest(pid="boom_plugin"), DEMO_MAIN)
    assert ps.install_from_payload({"path": str(root)})["ok"]
    pid0 = ps.plugin_info("boom_plugin")["runtime"]["pid"]
    bad = ps.invoke("boom_plugin", "boom", {})
    assert not bad["ok"] and "boom!" in bad["error"]
    good = ps.invoke("boom_plugin", "hello", {"text": "ok"})
    assert good["ok"]
    assert ps.plugin_info("boom_plugin")["runtime"]["pid"] == pid0, "单次动作异常不应导致进程重启"


def test_tool_contribution_and_host_tool_permission(tmp_path):
    main_py = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("use_date")
def use_date(ctx, args):
    return ctx.call_tool("get_date")

@plugin.action("nope")
def nope(ctx, args):
    return "ok"

if __name__ == "__main__":
    plugin.run()
'''
    m = _manifest(
        pid="perm_plugin",
        permissions={"tools": ["get_date"], "secrets": [], "net": False, "files": []},
        contributes={"capabilities": [{
            "name": "p_perm_plugin_date",
            "description": "通过插件获取今天日期（测试宿主工具调用权限）",
            "parameters": {"type": "object", "properties": {}},
            "exec": {"type": "plugin", "action": "use_date"},
            "perms": {},
            "groups": ["🔧 系统与基础"],
            "phrases": "插件日期",
        }]},
    )
    root = _write_plugin(tmp_path / "perm_src", m, main_py)
    res = ps.install_from_payload({"path": str(root)})
    assert res["ok"], res
    out = ps.invoke("perm_plugin", "use_date", {})
    assert out["ok"] and len(str(out["result"])) >= 6

    # 工具贡献可经能力主干调用
    tool_res = dc.TOOL_CALL_MAP["p_perm_plugin_date"]()
    assert not str(tool_res).startswith("错误")


def test_host_tool_permission_denied_without_declaration(tmp_path):
    main_py = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("use_date")
def use_date(ctx, args):
    return ctx.call_tool("get_date")

if __name__ == "__main__":
    plugin.run()
'''
    m = _manifest(pid="deny_plugin", permissions={"tools": []})
    root = _write_plugin(tmp_path / "deny_src", m, main_py)
    assert ps.install_from_payload({"path": str(root)})["ok"]
    out = ps.invoke("deny_plugin", "use_date", {})
    assert not out["ok"] and "未声明 tools 权限" in out["error"]


def test_plugin_api_routes_registered():
    import api_server
    assert api_server._match_get_route("/v1/plugins") == "_g_v1_plugins"
    assert api_server._match_get_route("/v1/plugins/export?plugin_id=x") == "_g_v1_plugins_export"
    assert api_server._match_post_route("/v1/plugins/install") == "_p_v1_plugins_install"
    assert api_server._match_post_route("/v1/plugins/action") == "_p_v1_plugins_action"
    assert api_server._match_post_route("/v1/plugins/webhook/demo/hook") == "_p_v1_plugins_webhook"


def test_api_action_error_paths(tmp_path):
    assert ps.api_action({}).get("ok") is False
    assert ps.api_action({"plugin_id": "no_such", "action": "reload"}).get("ok") is False
    root = _write_plugin(tmp_path / "api_src", _manifest(pid="api_plugin"), DEMO_MAIN)
    assert ps.install_from_payload({"path": str(root)})["ok"]
    assert ps.api_action({"plugin_id": "api_plugin", "action": "info"})["ok"]
    assert ps.api_action({"plugin_id": "api_plugin", "action": "unknown"})["ok"] is False
    assert ps.api_action({"plugin_id": "api_plugin", "action": "uninstall", "confirm": False})["ok"] is False
    inv = ps.api_action({"plugin_id": "api_plugin", "action": "invoke", "call_action": "hello",
                         "args": {"text": "api"}})
    assert inv["ok"] and "api" in inv["result"]
    exp = ps.api_action({"plugin_id": "api_plugin", "action": "export"})
    assert exp["ok"] and exp["package_base64"]
    assert ps.api_action({"plugin_id": "api_plugin", "action": "uninstall", "confirm": True})["ok"]
    assert ps.api_action({"plugin_id": "api_plugin", "action": "info"}).get("ok") is False


def test_cli_scaffold_validate_pack(tmp_path, capsys):
    target = tmp_path / "cli_demo"
    code = ps.cli(["--data-dir", str(tmp_path / "data"), "scaffold", str(target), "--id", "cli_demo"])
    assert code == 0
    out = capsys.readouterr().out
    assert '"ok": true' in out
    out_file = tmp_path / "cli_demo.wtp"
    code2 = ps.cli(["--data-dir", str(tmp_path / "data"), "pack", str(target), "-o", str(out_file)])
    assert code2 == 0 and out_file.is_file()
    code3 = ps.cli(["--data-dir", str(tmp_path / "data"), "validate", str(out_file)])
    assert code3 == 0
