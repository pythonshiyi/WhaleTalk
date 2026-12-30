"""P2-4 单实例互斥回归：已有实例占用其它端口时不再空等约 80s。

锁定行为：
1. 已启动实例把端口写入共享 instance.json（原子写、损坏容错、退出清理）；
2. 新启动器先按「请求端口 → instance.json 端口 → 默认端口」定位已运行实例，
   找到就打开其界面并退出（即使它不在请求端口）；
3. 另一启动器持有单实例锁时只做有界等待（默认 10s），超时给出明确中文提示并退出，
   不再固定 40×2s 空等，也不会强行再起一个服务。
"""
import json
import os
import time

import pytest


@pytest.fixture
def isolated_instance(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("WHALETALK_INSTANCE_WAIT", raising=False)
    return tmp_path


def test_instance_info_roundtrip_and_clear(isolated_instance):
    import web_app
    info = web_app._write_instance_info(9123, pid=42)
    assert info["port"] == 9123 and info["pid"] == 42
    got = web_app._read_instance_info()
    assert got["port"] == 9123 and got["pid"] == 42
    assert got["base_dir"] == web_app.BASE_DIR
    # 端口不匹配时不清（避免误删别的实例记录）
    web_app._clear_instance_info(9999)
    assert web_app._read_instance_info() is not None
    web_app._clear_instance_info(9123)
    assert web_app._read_instance_info() is None


def test_instance_info_corrupt_or_invalid_returns_none(isolated_instance):
    import web_app
    path = web_app._instance_info_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("not-json")
    assert web_app._read_instance_info() is None
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"port": 99999, "pid": 1}, f)
    assert web_app._read_instance_info() is None


def test_candidate_ports_requested_then_recorded_then_default(isolated_instance, monkeypatch):
    import web_app
    monkeypatch.setattr(web_app, "_read_instance_info", lambda: {"port": 9123})
    assert web_app._candidate_instance_ports(9000) == [9000, 9123, web_app.API_PORT]
    assert web_app._candidate_instance_ports(9123) == [9123, web_app.API_PORT]
    assert web_app._candidate_instance_ports(None) == [9123, web_app.API_PORT]


def test_find_running_instance_on_other_port(isolated_instance, monkeypatch):
    import web_app
    checked = []

    def fake_probe(port, timeout=1.5):
        checked.append(port)
        return port == 9123

    monkeypatch.setattr(web_app, "_read_instance_info", lambda: {"port": 9123})
    monkeypatch.setattr(web_app, "_probe_existing", fake_probe)
    assert web_app._find_running_instance(9000) == 9123
    assert checked == [9000, 9123]


def test_serve_forever_opens_existing_instance_on_other_port_without_waiting(isolated_instance, monkeypatch):
    """核心回归：已有实例占着 9123，新进程请求 9000 → 立即打开 9123 界面退出，不等待。"""
    import api_server
    import web_app
    monkeypatch.setattr(api_server, "is_running", lambda: False)
    monkeypatch.setattr(web_app, "_probe_existing", lambda port, timeout=1.5: port == 9123)
    monkeypatch.setattr(web_app, "_read_instance_info", lambda: {"port": 9123})
    monkeypatch.setattr(web_app, "_open_browser", lambda p: opened.append(p))
    opened = []
    started = []

    def fake_start(p):
        started.append(p)
        return p, "", None

    monkeypatch.setattr(web_app, "_start_api", fake_start)
    monkeypatch.setattr(web_app, "_single_instance_held",
                        lambda: (_ for _ in ()).throw(AssertionError("不应进入单实例等待")))
    t0 = time.monotonic()
    rc = web_app._serve_forever(9000, open_browser=True, tray=False)
    assert rc == 0
    assert opened == [9123], "应打开实际运行实例的端口"
    assert started == [], "不得再次启动服务"
    assert time.monotonic() - t0 < 1.0, "定位已有实例不应等待"


def test_serve_forever_single_instance_held_times_out_with_clear_prompt(isolated_instance, monkeypatch, capsys):
    import api_server
    import web_app
    monkeypatch.setenv("WHALETALK_INSTANCE_WAIT", "0.05")
    monkeypatch.setattr(api_server, "is_running", lambda: False)
    monkeypatch.setattr(web_app, "_probe_existing", lambda port, timeout=1.5: False)
    monkeypatch.setattr(web_app, "_read_instance_info", lambda: None)
    monkeypatch.setattr(web_app, "_single_instance_held", lambda: True)
    started = []

    def fake_start(p):
        started.append(p)
        return p, "", None

    monkeypatch.setattr(web_app, "_start_api", fake_start)
    t0 = time.monotonic()
    rc = web_app._serve_forever(9000, open_browser=True, tray=False)
    elapsed = time.monotonic() - t0
    out = capsys.readouterr().out
    assert rc == 0
    assert started == [], "单实例锁被占用时不得强行再起服务"
    assert elapsed < 3.0, f"有界等待不应长时空等（实际 {elapsed:.2f}s）"
    assert "尚未就绪" in out and "本次退出" in out and "请稍候" in out


def test_serve_forever_single_instance_held_reports_recorded_other_port(isolated_instance, monkeypatch, capsys):
    import api_server
    import web_app
    monkeypatch.setenv("WHALETALK_INSTANCE_WAIT", "0.05")
    monkeypatch.setattr(api_server, "is_running", lambda: False)
    monkeypatch.setattr(web_app, "_probe_existing", lambda port, timeout=1.5: False)
    monkeypatch.setattr(web_app, "_read_instance_info", lambda: {"port": 9123})
    monkeypatch.setattr(web_app, "_single_instance_held", lambda: True)
    monkeypatch.setattr(web_app, "_start_api", lambda p: (p, "", None))
    rc = web_app._serve_forever(9000, open_browser=False, tray=False)
    out = capsys.readouterr().out
    assert rc == 0 and "9123" in out and "本次退出" in out


def test_wait_for_other_instance_returns_when_ready(isolated_instance, monkeypatch):
    import web_app
    calls = []

    def fake_probe(port, timeout=1.5):
        calls.append(port)
        return len(calls) >= 3

    monkeypatch.setattr(web_app, "_probe_existing", fake_probe)
    monkeypatch.setattr(web_app, "_read_instance_info", lambda: None)
    monkeypatch.setattr(web_app.time, "sleep", lambda s: None)
    assert web_app._wait_for_other_instance(9000, timeout=1.0) == 9000
    assert len(calls) == 3


def test_serve_forever_normal_start_writes_and_clears_instance_info(isolated_instance, monkeypatch):
    import api_server
    import web_app
    monkeypatch.setattr(api_server, "is_running", lambda: False)
    monkeypatch.setattr(web_app, "_find_running_instance", lambda p: None)
    monkeypatch.setattr(web_app, "_single_instance_held", lambda: False)
    monkeypatch.setattr(web_app, "_start_api", lambda p: (p, "tok", None))
    monkeypatch.setattr(api_server, "stop_server", lambda: None)
    written = []
    cleared = []
    monkeypatch.setattr(web_app, "_write_instance_info",
                        lambda p: written.append(p) or {"port": p})
    monkeypatch.setattr(web_app, "_clear_instance_info",
                        lambda p=None: cleared.append(p))

    def fake_sleep(_secs):
        raise KeyboardInterrupt

    monkeypatch.setattr(web_app.time, "sleep", fake_sleep)
    rc = web_app._serve_forever(9124, open_browser=False, tray=False)
    assert rc == 0
    assert written == [9124], "启动成功后应写入实例端口"
    assert cleared == [9124], "退出时应清理当前实例信息"


def test_serve_forever_multi_instance_skips_global_instance(isolated_instance, monkeypatch):
    """评测/隔离实例（ALLOW_MULTI_INSTANCE=1）不接管也不改写全局实例信息。"""
    import api_server
    import web_app
    monkeypatch.setenv("WHALETALK_ALLOW_MULTI_INSTANCE", "1")
    monkeypatch.setattr(api_server, "is_running", lambda: False)
    monkeypatch.setattr(api_server, "stop_server", lambda: None)
    monkeypatch.setattr(web_app, "_find_running_instance",
                        lambda p: (_ for _ in ()).throw(AssertionError("不应探测全局实例")))
    monkeypatch.setattr(web_app, "_single_instance_held",
                        lambda: (_ for _ in ()).throw(AssertionError("不应等待单实例锁")))
    monkeypatch.setattr(web_app, "_start_api", lambda p: (p, "tok", None))
    written = []
    cleared = []
    monkeypatch.setattr(web_app, "_write_instance_info",
                        lambda p: written.append(p) or {"port": p})
    monkeypatch.setattr(web_app, "_clear_instance_info",
                        lambda p=None: cleared.append(p))

    def fake_sleep(_secs):
        raise KeyboardInterrupt

    monkeypatch.setattr(web_app.time, "sleep", fake_sleep)
    rc = web_app._serve_forever(9125, open_browser=False, tray=False)
    assert rc == 0
    assert written == [] and cleared == []


def test_instance_wait_timeout_env_override(isolated_instance, monkeypatch):
    import web_app
    monkeypatch.setenv("WHALETALK_INSTANCE_WAIT", "2.5")
    assert web_app._instance_wait_timeout() == 2.5
    monkeypatch.setenv("WHALETALK_INSTANCE_WAIT", "bad")
    assert web_app._instance_wait_timeout() == 10.0
    monkeypatch.delenv("WHALETALK_INSTANCE_WAIT", raising=False)
    assert web_app._instance_wait_timeout() == 10.0
