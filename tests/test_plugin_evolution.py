"""插件基座演进回归：宿主服务注册表 / 事件触发器 / 依赖 / 体检 / AI 自愈闭环。"""
from __future__ import annotations

import base64
import json
import os
import time

import pytest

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


def _write_plugin(root, manifest, main_py=None):
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "plugin.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    if main_py is not None:
        if "plugin.run()" not in main_py:
            main_py = main_py.rstrip() + '\n\n\nif __name__ == "__main__":\n    plugin.run()\n'
        with open(os.path.join(root, "main.py"), "w", encoding="utf-8") as f:
            f.write(main_py)
    return root


def _manifest(pid, **kw):
    m = {
        "api": ps.API_VERSION,
        "id": pid,
        "name": "演进测试插件",
        "version": "1.0.0",
        "description": "test",
        "runtime": {"mode": "worker", "entry": "main.py", "timeout": 10},
        "permissions": {"tools": [], "secrets": [], "net": False, "files": [], "ai": True},
    }
    m.update(kw)
    return m


# ── 宿主服务注册表 ──────────────────────────────────────────────────────

def test_host_services_registry_lists_and_dispatches(tmp_path):
    info = ps.host_services()
    names = {s["name"] for s in info["services"]}
    assert {"host.call_tool", "host.ai.complete", "host.services", "host.event.emit"} <= names
    assert "chat.message" in info["events"]

    main = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("services")
def services(ctx, args):
    return ctx.host_services()
'''
    src = _write_plugin(str(tmp_path / "svc_src"), _manifest(
        "svc_plugin", triggers=[{"type": "command", "command": "services", "action": "services"}]
    ), main)
    res = ps.install_directory(src)
    assert res["ok"], res
    out = ps.invoke("svc_plugin", "services", {})
    assert out["ok"], out
    data = json.loads(out["result"])
    got = {s["name"] for s in data["services"]}
    assert "host.event.emit" in got and "host.call_tool" in got
    assert "plugin.event" in data["events"]


# ── 事件触发器 ──────────────────────────────────────────────────────────

def test_event_trigger_dispatch_wildcard_and_disable(tmp_path):
    main = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("on_event")
def on_event(ctx, args):
    return {"topic": args.get("topic"), "payload": args.get("payload"), "trigger": ctx.trigger}
'''
    src = _write_plugin(str(tmp_path / "ev_src"), _manifest(
        "ev_plugin",
        triggers=[{"type": "event", "id": "on_chat", "topic": "chat.message", "action": "on_event"}],
    ), main)
    assert ps.install_directory(src)["ok"]

    res = ps.emit_event("chat.message", {"text": "hi"}, source="test", wait=True)
    assert res["ok"] and res["delivered"] == 1, res
    r0 = res["results"][0]
    assert r0["ok"], r0
    payload = json.loads(r0["result"])
    assert payload["topic"] == "chat.message"
    assert payload["payload"]["text"] == "hi"
    assert payload["trigger"] == "event"

    # 通配主题
    main2 = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("on_tool")
def on_tool(ctx, args):
    return {"got": args.get("payload")}
'''
    src2 = _write_plugin(str(tmp_path / "ev2_src"), _manifest(
        "ev_wild", triggers=[{"type": "event", "id": "on_tool", "topic": "tool.*", "action": "on_tool"}]
    ), main2)
    assert ps.install_directory(src2)["ok"]
    res2 = ps.emit_event("tool.after", {"name": "read_file"}, wait=True)
    assert res2["delivered"] == 1 and res2["results"][0]["ok"], res2
    assert json.loads(res2["results"][0]["result"])["got"]["name"] == "read_file"
    # 不匹配的主题不投递
    assert ps.emit_event("other.topic", {}, wait=True)["delivered"] == 0

    # 停用后不再投递
    assert ps.disable_plugin("ev_plugin")["ok"]
    res3 = ps.emit_event("chat.message", {"text": "x"}, wait=True)
    assert res3["delivered"] == 0, res3


def test_sdk_emit_reaches_other_plugin(tmp_path):
    listener_main = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("on_event")
def on_event(ctx, args):
    return {"seen": args.get("payload", {}).get("n")}
'''
    src_b = _write_plugin(str(tmp_path / "b_src"), _manifest(
        "listener_plugin",
        triggers=[{"type": "event", "id": "on_plugin_event", "topic": "plugin.event", "action": "on_event"}],
    ), listener_main)
    assert ps.install_directory(src_b)["ok"]

    emitter_main = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("broadcast")
def broadcast(ctx, args):
    return ctx.emit("plugin.event", {"n": int(args.get("n") or 0)})
'''
    src_a = _write_plugin(str(tmp_path / "a_src"), _manifest(
        "emitter_plugin",
        triggers=[{"type": "command", "command": "broadcast", "action": "broadcast"}],
    ), emitter_main)
    assert ps.install_directory(src_a)["ok"]

    res = ps.invoke("emitter_plugin", "broadcast", {"n": 7})
    assert res["ok"], res
    emit_res = json.loads(res["result"])
    assert emit_res["ok"] and emit_res["delivered"] >= 1, emit_res

    deadline = time.time() + 5
    seen = False
    while time.time() < deadline:
        info = ps.plugin_info("listener_plugin") or {}
        for rec in info.get("recent") or []:
            if rec.get("trigger") == "event" and rec.get("ok") and "seen" in str(rec.get("result_preview") or ""):
                seen = True
                break
        if seen:
            break
        time.sleep(0.05)
    assert seen, "listener_plugin 未收到 emitter_plugin 发布的 plugin.event"


# ── 宿主托管任务账本 ────────────────────────────────────────────────────

JOB_MAIN = '''import time
from whale_plugin import Plugin, JobCancelled

plugin = Plugin()


@plugin.action("quick")
def quick(ctx, args):
    def work(job):
        job.update(phase="work", message="doing", progress=1, total=2)
        return {"value": args.get("v")}
    job = ctx.start_job("quick", work, meta={"k": "v"})
    return {"ok": True, "job_id": job.id, "async": True}


@plugin.action("slow")
def slow(ctx, args):
    def work(job):
        for i in range(300):
            job.update(phase="loop", progress=i, total=300)
            job.check_cancelled()
            time.sleep(0.03)
        return "finished"
    job = ctx.start_job("slow", work)
    return {"ok": True, "job_id": job.id, "async": True}


if __name__ == "__main__":
    plugin.run()
'''


def _wait_job(pid, job_id, pred, timeout=6.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        for j in ps.plugin_jobs(pid, limit=20):
            if j.get("id") == job_id:
                last = j
                if pred(j):
                    return j
                break
        time.sleep(0.05)
    raise AssertionError(f"任务 {job_id} 未达到预期状态，最后状态：{last}")


def test_host_job_ledger_persists_across_reload_cancel_and_stop(tmp_path):
    src = _write_plugin(str(tmp_path / "job_src"), _manifest(
        "job_plugin",
        triggers=[
            {"type": "command", "command": "quick", "action": "quick"},
            {"type": "command", "command": "slow", "action": "slow"},
        ],
    ), JOB_MAIN)
    assert ps.install_directory(src)["ok"]

    # 1) 快任务：进度/结果写入宿主账本
    res = ps.invoke("job_plugin", "quick", {"v": 42})
    assert res["ok"], res
    jid = json.loads(res["result"])["job_id"]
    done = _wait_job("job_plugin", jid, lambda j: not j.get("running"))
    assert done["status"] == "done" and done["kind"] == "quick"
    assert done["result"] == {"value": 42}
    assert done["phase"] == "work" and done["progress"] == 1 and done["total"] == 2
    assert done["meta"] == {"k": "v"}

    # 2) worker 重载后本地内存清空，__job_status 仍从宿主账本回退查到
    assert ps.reload_plugin("job_plugin")["ok"]
    st = ps.invoke("job_plugin", "__job_status", {"job_id": jid})
    assert st["ok"], st
    job = json.loads(st["result"])["job"]
    assert job["id"] == jid and job["status"] == "done"

    # 3) 取消：宿主账本标记 cancel_requested，worker 的 check_cancelled 感知并收敛
    r2 = ps.invoke("job_plugin", "slow", {})
    assert r2["ok"], r2
    sid = json.loads(r2["result"])["job_id"]
    _wait_job("job_plugin", sid, lambda j: j.get("running") and j.get("kind") == "slow")
    c = ps.cancel_plugin_job("job_plugin", job_id=sid)
    assert c["ok"] and c["job"]["cancel_requested"] is True
    cancelled = _wait_job("job_plugin", sid, lambda j: not j.get("running"))
    assert cancelled["status"] == "cancelled" and cancelled["cancelled"] is True

    # 4) 停止插件：仍在 running 的任务标记为 interrupted（不随进程消失而丢掉记录）
    r3 = ps.invoke("job_plugin", "slow", {})
    assert r3["ok"], r3
    sid2 = json.loads(r3["result"])["job_id"]
    _wait_job("job_plugin", sid2, lambda j: j.get("running"))
    assert ps.stop_plugin("job_plugin")["ok"]
    interrupted = _wait_job("job_plugin", sid2, lambda j: not j.get("running"))
    assert interrupted["status"] == "interrupted"
    assert "任务" in (interrupted.get("error") or "")

    # 5) 工具入口能看到任务账本
    from agent_tools import tool_system as ts
    out = ts.plugin_manage(action="jobs", plugin_id="job_plugin", args={"limit": 5})
    data = json.loads(out)
    assert data["ok"] and any(j.get("id") == jid for j in data["jobs"]), out


RESUME_MAIN = '''import time
from whale_plugin import Plugin

plugin = Plugin()


def _slow_work(job):
    for i in range(300):
        job.update(phase="loop", progress=i, total=300)
        job.check_cancelled()
        time.sleep(0.03)
    return "finished"


@plugin.action("start")
def start(ctx, args):
    job = ctx.start_job("work", _slow_work, meta={"tag": args.get("tag", "")}, resume_action="resume")
    return {"ok": True, "job_id": job.id}


@plugin.action("resume")
def resume(ctx, args):
    def work2(job):
        job.update(phase="resumed")
        return {"tag": (args.get("meta") or {}).get("tag")}
    job = ctx.start_job("work", work2, meta=args.get("meta") or {}, resume_action="resume")
    return {"ok": True, "job_id": job.id}


if __name__ == "__main__":
    plugin.run()
'''


def test_resume_interrupted_job_with_resume_action(tmp_path):
    src = _write_plugin(str(tmp_path / "res_src"), _manifest(
        "resume_plugin",
        triggers=[{"type": "command", "command": "start", "action": "start"},
                  {"type": "command", "command": "resume", "action": "resume"}],
    ), RESUME_MAIN)
    assert ps.install_directory(src)["ok"]
    r = ps.invoke("resume_plugin", "start", {"tag": "abc"})
    assert r["ok"], r
    jid = json.loads(r["result"])["job_id"]
    running = _wait_job("resume_plugin", jid, lambda j: j.get("running"))
    assert running["resume_action"] == "resume" and running["resumable"] is False

    assert ps.stop_plugin("resume_plugin")["ok"]
    interrupted = _wait_job("resume_plugin", jid, lambda j: not j.get("running"))
    assert interrupted["status"] == "interrupted"
    assert interrupted["resumable"] is True

    assert ps.start_plugin("resume_plugin")["ok"]
    res = ps.resume_plugin_job("resume_plugin", jid)
    assert res["ok"], res
    assert res["job"]["status"] == "resumed" and res["resumed_by"], res
    new_id = res["resumed_by"]
    done = _wait_job("resume_plugin", new_id, lambda j: not j.get("running"))
    assert done["status"] == "done" and done["result"] == {"tag": "abc"}, done

    # 已恢复过的任务不可重复恢复
    again = ps.resume_plugin_job("resume_plugin", jid)
    assert again["ok"] is False and "恢复过" in again["error"]
    # 没有可恢复任务时 resume_unfinished 返回空清单
    empty = ps.resume_unfinished_jobs("resume_plugin")
    assert empty["ok"] and empty["resumed"] == []

    # API 入口
    api_res = ps.api_action({"plugin_id": "resume_plugin", "action": "jobs", "limit": 5})
    assert api_res["ok"] and any(j.get("id") == jid and j.get("status") == "resumed" for j in api_res["jobs"])


def test_bridge_script_and_app_frame_expose_stream_events_and_jobs():
    bridge = ps.bridge_script()
    for token in ("on: on", "stream: function", "whale:event", "whale:stream", "jobs:", "watch: function"):
        assert token in bridge, f"桥脚本缺少 {token}"
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    frame = open(os.path.join(root, "webui", "src", "components", "PluginAppFrame.jsx"),
                 encoding="utf-8").read()
    for token in ('"chat.stream"', '"whale:stream"', '"whale:event"', '"jobs.list"', "api.streamChat",
                  "pluginUiEvents"):
        assert token in frame, f"PluginAppFrame 缺少 {token}"
    api_js = open(os.path.join(root, "webui", "src", "api.js"), encoding="utf-8").read()
    assert "/v1/plugins/ui-events" in api_js and "pluginUiEvents" in api_js
    page = open(os.path.join(root, "webui", "src", "components", "PluginsPage.jsx"),
                encoding="utf-8").read()
    for token in ("check_updates", "resume_job", "已签名", "检查更新", "resumable",
                  "更新源设置", "plugin_index_url", "plugin_index_public_key", "保存更新源",
                  "getConfig", "saveConfig"):
        assert token in page, f"PluginsPage 缺少 {token}"


# ── 更多宿主服务：会话读写 / 打开链接 / 主题 ────────────────────────────

def test_sessions_open_url_and_theme_host_services(tmp_path, monkeypatch):
    import webbrowser

    import config_utils

    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: (opened.append(url) or True))
    cfg_box = {"theme": "light", "custom_themes": {"neon": {}}}
    saved = {}
    monkeypatch.setattr(config_utils, "load_config", lambda *a, **k: dict(cfg_box))
    monkeypatch.setattr(config_utils, "mutable_config", lambda *a, **k: dict(cfg_box))
    monkeypatch.setattr(config_utils, "save_config", lambda cfg, *a, **k: (saved.update(cfg) or True))

    main = '''from whale_plugin import Plugin
plugin = Plugin()


@plugin.action("sess")
def sess(ctx, args):
    created = ctx.session_create("插件会话", [{"role": "user", "content": "hello world"}])
    sid = created["session_id"]
    app = ctx.session_append(sid, [{"role": "assistant", "content": "hi there from plugin"}])
    got = ctx.session_get(sid)
    lst = ctx.sessions_list(limit=10)
    found = ctx.sessions_search("hello world")
    bad = None
    try:
        ctx.session_get("../../etc/passwd")
    except Exception as e:
        bad = str(e)
    return {"sid": sid, "append": app, "got": got, "list": lst, "search": found, "bad": bad}


@plugin.action("extras")
def extras(ctx, args):
    return {"open": ctx.open_url("https://example.com/x"), "theme": ctx.theme_get(),
            "set": ctx.theme_set(args.get("theme") or "dark")}


if __name__ == "__main__":
    plugin.run()
'''
    src = _write_plugin(str(tmp_path / "sess_src"), _manifest(
        "sess_plugin",
        triggers=[{"type": "command", "command": "sess", "action": "sess"},
                  {"type": "command", "command": "extras", "action": "extras"}],
    ), main)
    assert ps.install_directory(src)["ok"]

    res = ps.invoke("sess_plugin", "sess", {})
    assert res["ok"], res
    data = json.loads(res["result"])
    sid = data["sid"]
    assert data["append"]["message_count"] == 2 and data["append"]["appended"] == 1
    assert data["got"]["session"]["id"] == sid and len(data["got"]["session"]["messages"]) == 2
    assert any(s["id"] == sid for s in data["list"]["sessions"])
    assert data["search"]["count"] >= 1 and data["search"]["hits"][0]["session_id"] == sid
    assert data["bad"] and "非法 session_id" in data["bad"]
    assert (tmp_path / "data" / "history" / "sessions" / f"{sid}.json").is_file()

    res2 = ps.invoke("sess_plugin", "extras", {"theme": "neon"})
    assert res2["ok"], res2
    d2 = json.loads(res2["result"])
    assert d2["open"]["ok"] is True and opened == ["https://example.com/x"]
    assert d2["theme"]["theme"] == "light" and "neon" in d2["theme"]["custom_themes"]
    assert d2["set"]["ok"] is True and saved.get("theme") == "neon"

    # 非法 URL 被拒绝
    res3 = ps.invoke("sess_plugin", "extras", {"theme": "no_such_theme"})
    assert res3["ok"] is False and "未知主题" in res3["error"]


# ── 任务进度自动推送到插件界面 ──────────────────────────────────────────

def test_job_progress_auto_pushed_to_ui_events(tmp_path):
    src = _write_plugin(str(tmp_path / "job_ui_src"), _manifest(
        "job_ui_plugin",
        triggers=[{"type": "command", "command": "quick", "action": "quick"},
                  {"type": "command", "command": "slow", "action": "slow"}],
    ), JOB_MAIN)
    assert ps.install_directory(src)["ok"]

    r = ps.invoke("job_ui_plugin", "quick", {"v": 7})
    assert r["ok"], r
    jid = json.loads(r["result"])["job_id"]
    done = _wait_job("job_ui_plugin", jid, lambda j: not j.get("running"))
    assert done["status"] == "done"

    deadline = time.time() + 5
    progress_evs, done_evs = [], []
    while time.time() < deadline:
        all_evs = ps.poll_ui_events("job_ui_plugin", since=0)["events"]
        progress_evs = [e for e in all_evs if e.get("event") == "job.progress"
                        and (e.get("data") or {}).get("job_id") == jid]
        done_evs = [e for e in all_evs if e.get("event") == "job.done"
                    and (e.get("data") or {}).get("job_id") == jid]
        if progress_evs and done_evs:
            break
        time.sleep(0.05)
    assert progress_evs, "job.update 未自动推送 job.progress"
    assert any((e["data"].get("phase") == "work") for e in progress_evs)
    assert done_evs and done_evs[-1]["data"]["status"] == "done", done_evs
    assert done_evs[-1]["data"]["job"]["result"] == {"value": 7}

    # 宿主侧取消也会即时推送
    r2 = ps.invoke("job_ui_plugin", "slow", {})
    assert r2["ok"], r2
    sid = json.loads(r2["result"])["job_id"]
    _wait_job("job_ui_plugin", sid, lambda j: j.get("running"))
    ps.cancel_plugin_job("job_ui_plugin", job_id=sid)
    _wait_job("job_ui_plugin", sid, lambda j: not j.get("running"))
    evs2 = ps.poll_ui_events("job_ui_plugin", since=0)["events"]
    assert any(e.get("event") == "job.done" and (e.get("data") or {}).get("job_id") == sid
               and e["data"].get("status") == "cancelled" for e in evs2), evs2[-5:]


# ── 索引构建工具 ────────────────────────────────────────────────────────

def test_build_plugin_index_tool(tmp_path):
    import subprocess
    import sys

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from plugins import distribution

    priv = Ed25519PrivateKey.generate()
    priv_b64 = base64.b64encode(priv.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )).decode()
    pub_b64 = base64.b64encode(priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )).decode()

    main = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("hello")
def hello(ctx, args):
    return "hi"


if __name__ == "__main__":
    plugin.run()
'''
    src = _write_plugin(str(tmp_path / "idx_src"), _manifest(
        "idx_plugin", version="3.1.0",
        triggers=[{"type": "command", "command": "hello", "action": "hello"}],
    ), main)
    out_index = str(tmp_path / "idx" / "plugin_index.json")
    emit_dir = str(tmp_path / "idx" / "packages")
    tool = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "tools", "build_plugin_index.py")
    proc = subprocess.run(
        [sys.executable, tool, out_index, src, "--emit-dir", emit_dir,
         "--base-url", "https://example.test/plugins", "--signing-key", priv_b64],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr

    loaded = distribution.load_index(out_index, pub_b64)
    assert loaded["ok"] and loaded["verified"], loaded
    entry = loaded["plugins"]["idx_plugin"]
    assert entry["version"] == "3.1.0"
    assert entry["url"] == "https://example.test/plugins/idx_plugin-3.1.0.wtp"
    pkg_path = os.path.join(emit_dir, "idx_plugin-3.1.0.wtp")
    with open(pkg_path, "rb") as f:
        raw = f.read()
    ok_v, reason_v = distribution.verify_package(
        raw, sha256=entry["sha256"], signature=entry["signature"], public_key=pub_b64)
    assert ok_v, reason_v

    # 内置默认索引文件存在且合法
    repo_index = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "plugin_index.json")
    builtin = distribution.load_index(repo_index)
    assert builtin["ok"] and isinstance(builtin["index"].get("plugins"), list)
    assert distribution.DEFAULT_PLUGIN_INDEX_URL.endswith("/plugin_index.json")


# ── UI 事件推送 + 新宿主服务（notify / clipboard）────────────────────────

def test_ui_events_poll_and_new_host_services(tmp_path, monkeypatch):
    import deepseek_client as dc

    calls = []

    def fake_notify(**kw):
        calls.append(("notify", kw))
        return "notified:" + str(kw.get("text") or "")

    def fake_clipboard(action="", text=""):
        calls.append(("clipboard", action, text))
        if action == "get":
            return "[剪贴板内容（3 字符）]\nabc"
        return f"已写入剪贴板（{len(str(text))} 字符）"

    monkeypatch.setitem(dc.TOOL_CALL_MAP, "notify_desktop", fake_notify)
    monkeypatch.setitem(dc.TOOL_CALL_MAP, "clipboard", fake_clipboard)

    main = '''from whale_plugin import Plugin
plugin = Plugin()


@plugin.action("push")
def push(ctx, args):
    r = ctx.ui_emit("job.progress", {"p": int(args.get("p") or 0)})
    return {"emitted": r}


@plugin.action("ops")
def ops(ctx, args):
    return {"notified": ctx.notify("hello", title="T"), "clip": ctx.clipboard_get(),
            "set": ctx.clipboard_set("abc")}


if __name__ == "__main__":
    plugin.run()
'''
    src = _write_plugin(str(tmp_path / "ui_src"), _manifest(
        "ui_plugin",
        triggers=[{"type": "command", "command": "push", "action": "push"},
                  {"type": "command", "command": "ops", "action": "ops"}],
    ), main)
    assert ps.install_directory(src)["ok"]

    res = ps.invoke("ui_plugin", "push", {"p": 5})
    assert res["ok"], res
    out = ps.poll_ui_events("ui_plugin", since=0)
    assert out["ok"] and out["cursor"] >= 1, out
    evs = [e for e in out["events"] if e.get("event") == "job.progress"]
    assert evs and evs[-1]["data"] == {"p": 5}, out
    cursor = out["cursor"]
    again = ps.poll_ui_events("ui_plugin", since=cursor)
    assert again["events"] == [] and again["cursor"] == cursor
    # since=-1 只对齐游标、不回放历史
    align = ps.poll_ui_events("ui_plugin", since=-1)
    assert align["events"] == [] and align["cursor"] >= cursor

    res2 = ps.invoke("ui_plugin", "ops", {})
    assert res2["ok"], res2
    data = json.loads(res2["result"])
    assert data["notified"] == "notified:hello"
    assert data["clip"] == "abc"
    assert "已写入剪贴板" in data["set"]
    assert any(c[0] == "notify" and c[1].get("title") == "T" for c in calls)

    # 事件订阅插件的界面也会同步收到 host.event
    listener_main = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("on_event")
def on_event(ctx, args):
    return {"seen": True}


if __name__ == "__main__":
    plugin.run()
'''
    src2 = _write_plugin(str(tmp_path / "ui_listener"), _manifest(
        "ui_listener",
        triggers=[{"type": "event", "id": "on_chat", "topic": "chat.message", "action": "on_event"}],
    ), listener_main)
    assert ps.install_directory(src2)["ok"]
    ps.emit_event("chat.message", {"text": "hi"}, wait=True)
    ui_ev = ps.poll_ui_events("ui_listener", since=0)
    host_evs = [e for e in ui_ev["events"] if e.get("event") == "host.event"]
    assert host_evs and host_evs[-1]["data"].get("topic") == "chat.message", ui_ev


# ── 分发：签名导出 / 索引验签 / 检查更新 / 一键更新 ──────────────────────

def test_distribution_signed_index_check_and_update(tmp_path, monkeypatch):
    import base64
    import hashlib

    import update_verify
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from plugins import distribution

    priv = Ed25519PrivateKey.generate()
    priv_b64 = base64.b64encode(priv.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )).decode()
    pub_b64 = base64.b64encode(priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )).decode()

    main_v1 = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("version")
def version(ctx, args):
    return "v1"


if __name__ == "__main__":
    plugin.run()
'''
    main_v2 = main_v1.replace('return "v1"', 'return "v2"')
    src1 = _write_plugin(str(tmp_path / "dist_v1"), _manifest(
        "dist_plugin", version="1.0.0",
        triggers=[{"type": "command", "command": "version", "action": "version"}],
    ), main_v1)
    assert ps.install_directory(src1)["ok"]
    src2 = _write_plugin(str(tmp_path / "dist_v2"), _manifest(
        "dist_plugin", version="2.0.0",
        triggers=[{"type": "command", "command": "version", "action": "version"}],
    ), main_v2)
    pkg = ps.pack_directory(src2)
    pkg_path = str(tmp_path / "dist_plugin-2.0.0.wtp")
    with open(pkg_path, "wb") as f:
        f.write(pkg)
    sha = hashlib.sha256(pkg).hexdigest()
    pkg_sig = distribution.sign_package(pkg, priv_b64)

    index = {
        "api": "whaletalk.plugin.index/1",
        "plugins": [{
            "id": "dist_plugin", "name": "分发测试", "version": "2.0.0",
            "url": pkg_path, "sha256": sha, "signature": pkg_sig,
        }],
    }
    index["signature"] = base64.b64encode(priv.sign(update_verify.canonical_bytes(index))).decode()
    index_path = str(tmp_path / "index.json")
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False)

    chk = ps.check_plugin_updates(index_url=index_path, public_key=pub_b64)
    assert chk["ok"] and chk["verified"], chk
    assert len(chk["updates"]) == 1
    up = chk["updates"][0]
    assert up["id"] == "dist_plugin" and up["installed"] == "1.0.0" and up["latest"] == "2.0.0"

    res = ps.update_plugin("dist_plugin", index_url=index_path, public_key=pub_b64)
    assert res["ok"], res
    info = ps.plugin_info("dist_plugin")
    assert info["version"] == "2.0.0" and info["enabled"] is True
    out = ps.invoke("dist_plugin", "version", {})
    assert out["ok"] and out["result"] == "v2"
    assert ps.check_plugin_updates(index_url=index_path, public_key=pub_b64)["updates"] == []

    # 篡改索引（改版本但不重签）→ 验签失败
    bad_index = json.loads(json.dumps(index))
    bad_index["plugins"][0]["version"] = "9.9.9"
    bad_path = str(tmp_path / "index_bad.json")
    with open(bad_path, "w", encoding="utf-8") as f:
        json.dump(bad_index, f, ensure_ascii=False)
    bad = ps.check_plugin_updates(index_url=bad_path, public_key=pub_b64)
    assert bad["ok"] is False and "验签" in bad["error"], bad

    # sha256 不匹配拒绝安装
    bad_sha = distribution.install_from_url(pkg_path, sha256="0" * 64, overwrite=True)
    assert bad_sha["ok"] is False and "校验失败" in bad_sha["error"]

    # 导出可选签名 + 验签通过
    monkeypatch.setenv("WHALETALK_PLUGIN_SIGNING_KEY", priv_b64)
    exp = ps.export_plugin("dist_plugin")
    assert exp["ok"] and exp.get("signed") is True and exp.get("signature"), exp
    raw = base64.b64decode(exp["package_base64"])
    ok_v, reason_v = distribution.verify_package(
        raw, sha256=exp["sha256"], signature=exp["signature"], public_key=pub_b64)
    assert ok_v, reason_v


def test_host_event_wiring_emits_through_plugin_system(monkeypatch):
    import api_server
    seen = []

    def _fake_emit(topic, payload=None, **kw):
        seen.append((topic, payload, kw))
        return {"ok": True}

    monkeypatch.setattr(ps, "emit_event", _fake_emit)
    api_server._emit_host_event("tool.after", {"name": "read_file"})
    assert len(seen) == 1
    assert seen[0][0] == "tool.after" and seen[0][1] == {"name": "read_file"}
    assert seen[0][2].get("source") == "host" and seen[0][2].get("wait") is False


# ── manifest：事件 / 依赖 / selftest 校验 ───────────────────────────────

def test_manifest_accepts_event_dependencies_and_selftest():
    m = _manifest(
        "valid_evo",
        triggers=[{"type": "event", "topic": "chat.*", "action": "on_event"}],
        dependencies=["requests>=2.31", "beautifulsoup4"],
        selftest={"action": "ping", "args": {"x": 1}},
    )
    ok, errs = ps.validate_manifest(m)
    assert ok, errs

    bad_topic = _manifest("bad_topic", triggers=[{"type": "event", "topic": "Bad Topic!", "action": "on_event"}])
    ok2, errs2 = ps.validate_manifest(bad_topic)
    assert not ok2 and any("topic" in e for e in errs2)

    bad_dep = _manifest("bad_dep", dependencies=["-e git+http://evil"])
    ok3, errs3 = ps.validate_manifest(bad_dep)
    assert not ok3 and any("dependencies" in e for e in errs3)

    bad_self = _manifest("bad_self", selftest={"action": "ping", "args": "not-dict"})
    ok4, errs4 = ps.validate_manifest(bad_self)
    assert not ok4 and any("selftest.args" in e for e in errs4)


# ── 依赖 + doctor + smoke ───────────────────────────────────────────────

def test_plugin_doctor_missing_dependency_reports_fix(tmp_path):
    pid = "dep_missing_plugin"
    _write_plugin(ps.plugin_dir(pid), _manifest(
        pid, runtime={"mode": "none"},
        dependencies=["definitely-not-a-real-package-xyz-12345==9.9.9"],
    ))
    rep = ps.plugin_doctor(pid)
    assert rep["ok"] is False, rep
    assert rep["missing_dependencies"], rep
    assert any("install_deps" in a for a in rep["next_actions"])
    assert any(c["name"] == "dependencies" and not c["ok"] for c in rep["checks"])


def test_plugin_doctor_smoke_and_tool(tmp_path):
    main = '''from whale_plugin import Plugin
plugin = Plugin()

@plugin.action("ping")
def ping(ctx, args):
    return {"pong": args.get("x")}


if __name__ == "__main__":
    plugin.run()
'''
    src = _write_plugin(str(tmp_path / "doc_src"), _manifest(
        "doc_plugin",
        triggers=[{"type": "command", "command": "ping", "action": "ping"}],
        selftest={"action": "ping", "args": {"x": 3}},
    ), main)
    assert ps.install_directory(src)["ok"]

    rep = ps.plugin_doctor("doc_plugin", smoke=True)
    assert rep["ok"], rep
    assert rep["smoke"]["ok"] and rep["smoke"]["action"] == "ping"
    assert json.loads(rep["smoke"]["result"]) == {"pong": 3}

    # api_action 入口
    api_rep = ps.api_action({"plugin_id": "doc_plugin", "action": "doctor", "smoke": True})
    assert api_rep["ok"] and api_rep["smoke"]["ok"], api_rep

    # 工具入口 + AI 自愈闭环（create_plugin 写入 → 自动体检）
    import deepseek_client as dc
    from agent_tools import tool_system as ts
    old_wd = getattr(dc, "WORKING_DIR", None)
    try:
        dc.WORKING_DIR = str(tmp_path / "ws")
        out = ts.create_plugin(
            name="自愈测试", id="selfheal_plugin", files={"main.py": main},
            triggers=[{"type": "command", "command": "ping", "action": "ping"}],
            dependencies=["pytest>=1"], overwrite=True, enable=True,
        )
        assert "体检通过" in out, out
        info = ps.plugin_info("selfheal_plugin")
        assert info["dependencies"] == ["pytest>=1"]
        assert not info["missing_dependencies"]
        tool_out = ts.plugin_manage(action="doctor", plugin_id="selfheal_plugin", args={"smoke": True})
        parsed = json.loads(tool_out)
        assert parsed["ok"] and parsed["smoke"]["ok"], tool_out
    finally:
        if old_wd is None:
            dc.WORKING_DIR = ""
        else:
            dc.WORKING_DIR = old_wd
