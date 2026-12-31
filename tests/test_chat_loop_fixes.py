"""对话主循环修复回归测试。

覆盖：
1. 请求级 FULL_AUTO 作用域：线程隔离、退出恢复，不依赖进程全局翻转。
2. `_request_full_auto` 纯函数语义（task 恒 True；其余按配置；不修改全局）。
3. 工具线程继承请求级 FULL_AUTO（工作线程不继承线程本地状态，需显式重新进入）。
4. 停止后已提交的并行工具必须全部等完并如实记录真实结果（不能丢结果留副作用）。
"""
import os
import sys
import threading
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


# ── 1. 请求级 FULL_AUTO 作用域 ──────────────────────────────────────

def test_full_auto_scope_is_thread_local_and_restores():
    import permissions

    old_auto = permissions.FULL_AUTO
    seen = {}
    try:
        permissions.FULL_AUTO = False
        with permissions.full_auto_scope(True):
            assert permissions.is_full_auto() is True
            # 另一个线程不受当前线程作用域影响，仍看到进程级默认 False
            t = threading.Thread(target=lambda: seen.setdefault("other", permissions.is_full_auto()))
            t.start()
            t.join(5)
            assert seen["other"] is False
        # 退出作用域恢复原值
        assert permissions.is_full_auto() is False

        permissions.FULL_AUTO = True
        with permissions.full_auto_scope(False):
            assert permissions.is_full_auto() is False
        assert permissions.is_full_auto() is True
    finally:
        permissions.FULL_AUTO = old_auto


def test_request_full_auto_is_pure_and_mode_aware():
    import api_server
    import permissions

    old_auto = permissions.FULL_AUTO
    try:
        permissions.FULL_AUTO = False
        cfg = {"full_auto": False}
        assert api_server._request_full_auto({"mode": "task"}, cfg) is True
        assert api_server._request_full_auto({"mode": "dialog"}, cfg) is False
        assert api_server._request_full_auto({}, {"full_auto": True}) is True
        # 纯函数：不得改写进程级状态
        assert permissions.FULL_AUTO is False
    finally:
        permissions.FULL_AUTO = old_auto


# ── 2. 工具工作线程继承请求级 FULL_AUTO ─────────────────────────────

def test_tool_worker_inherits_request_full_auto(monkeypatch):
    import deepseek_client as dc
    import permissions
    from chat.tools import run_tool_batch

    old_auto = permissions.FULL_AUTO
    try:
        permissions.FULL_AUTO = False

        def probe_tool(**_kwargs):
            return "full_auto=" + str(permissions.is_full_auto())

        monkeypatch.setitem(dc.TOOL_CALL_MAP, "probe_full_auto", probe_tool)
        tc = {"id": "c1", "name": "probe_full_auto", "args": "{}"}
        with permissions.full_auto_scope(True):
            res = run_tool_batch([tc], client=object())
        assert res["c1"][2] == "full_auto=True"
    finally:
        permissions.FULL_AUTO = old_auto


# ── 3. 停止后已提交的并行工具收完真实结果 ───────────────────────────

def test_stop_waits_for_submitted_parallel_tools(monkeypatch):
    import deepseek_client as dc
    from chat.tools import run_tool_batch

    started = threading.Event()
    release = threading.Event()
    calls = []

    def slow_tool(**_kwargs):
        started.set()
        release.wait(5)
        calls.append("done")
        return "slow-real-result"

    monkeypatch.setitem(dc.TOOL_CALL_MAP, "slow_test_tool", slow_tool)
    tc = {"id": "c1", "name": "slow_test_tool", "args": "{}"}
    stop = threading.Event()
    box = {}

    def run():
        box["res"] = run_tool_batch([tc], client=object(), stop_event=stop)

    t = threading.Thread(target=run)
    t.start()
    try:
        assert started.wait(3), "工具未启动"
        stop.set()
        time.sleep(0.2)
        # 停止后作业线程必须仍在等这个已提交的工具，不能提前返回丢结果
        assert t.is_alive()
        release.set()
        t.join(5)
    finally:
        release.set()
        t.join(5)

    assert not t.is_alive()
    res = box["res"]
    assert res["c1"][0] == "slow_test_tool"
    assert res["c1"][2] == "slow-real-result"
    assert calls == ["done"]
