"""P1-4 失败兜底回归：统一进度窗包装 + 中文可操作指引 + 一键复制诊断。

验收场景：断网 / 死代理 / 磁盘满 → 用户看到可操作中文提示 + 可复制诊断报告，
而不是黑窗堆栈；诊断报告复用 bootstrap._collect_report() 并落盘
whaletalk-diagnose-<时间>.txt（同时尝试复制到剪贴板）。
"""
import os
import re

import deps
import install_ui


# ── 失败分类与中文指引 ────────────────────────────────────────────────
def test_classify_offline_log():
    log = (
        "ERROR: Could not find a version that satisfies the requirement openai\n"
        "Failed to establish a new connection: [Errno 11001] getaddrinfo failed\n"
        "Max retries exceeded with url"
    )
    kind = install_ui.classify_failure(log)
    assert kind == "offline"
    text = install_ui.format_guidance(kind)
    assert "网络" in text and "便携版" in text and "建议操作" in text


def test_classify_dead_proxy_log():
    log = "ProxyError: Cannot connect to proxy. WinError 10061: connection refused"
    assert install_ui.classify_failure(log) == "proxy_dead"
    text = install_ui.format_guidance("proxy_dead")
    assert "代理" in text and "关闭" in text


def test_classify_dead_proxy_from_probe_when_log_empty():
    assert install_ui.classify_failure("", proxy_dead=True) == "proxy_dead"


def test_classify_disk_full_log():
    log = "OSError: [Errno 28] No space left on device"
    assert install_ui.classify_failure(log) == "disk_full"
    text = install_ui.format_guidance("disk_full")
    assert "磁盘" in text and "清理" in text


def test_classify_permission_and_timeout_and_build_and_unknown():
    assert install_ui.classify_failure("Permission denied: 'C:/Program Files/x'") == "permission"
    assert install_ui.classify_failure("Read timed out. (read timeout=300)") == "timeout"
    assert install_ui.classify_failure("", stage="WebUI 前端") == "build"
    assert install_ui.classify_failure("something odd happened") == "unknown"
    assert install_ui.failure_guidance("no-such-kind")["kind"] == "unknown"
    assert "建议操作" in install_ui.format_guidance("unknown")


def test_guidance_always_has_steps_and_reason():
    for kind in ("disk_full", "proxy_dead", "offline", "timeout", "permission", "build", "unknown"):
        g = install_ui.failure_guidance(kind)
        assert g["title"] and g["reason"] and g["steps"], kind
        assert all(isinstance(s, str) and s.strip() for s in g["steps"])


# ── 诊断报告：复用 bootstrap doctor，落盘 + 剪贴板 ──────────────────────
def test_collect_report_uses_bootstrap_doctor(monkeypatch):
    import bootstrap
    monkeypatch.setattr(bootstrap, "_collect_report", lambda target: f"REPORT:{target}")
    assert install_ui.collect_report("C:/py.exe") == "REPORT:C:/py.exe"


def test_collect_report_degrades_on_exception(monkeypatch):
    import bootstrap

    def boom(target):
        raise RuntimeError("doctor broken")

    monkeypatch.setattr(bootstrap, "_collect_report", boom)
    text = install_ui.collect_report("C:/py.exe")
    assert "诊断报告（降级）" in text and "doctor broken" in text


def test_write_diagnostic_report_names_and_content(tmp_path):
    p1 = install_ui.write_diagnostic_report("report body 1", out_dir=str(tmp_path))
    p2 = install_ui.write_diagnostic_report("report body 2", out_dir=str(tmp_path))
    assert p1 and p2 and p1 != p2
    name = os.path.basename(p1)
    assert name.startswith("whaletalk-diagnose-") and name.endswith(".txt")
    assert re.search(r"\d{8}-\d{6}", name)
    with open(p1, encoding="utf-8") as f:
        assert "report body 1" in f.read()
    with open(p2, encoding="utf-8") as f:
        assert "report body 2" in f.read()


def test_copy_to_clipboard_prefers_window_root():
    class RootStub:
        def __init__(self):
            self.value = ""

        def clipboard_clear(self):
            self.value = ""

        def clipboard_append(self, text):
            self.value += text

        def update(self):
            pass

    root = RootStub()
    assert install_ui.copy_to_clipboard("诊断内容", root=root) is True
    assert root.value == "诊断内容"


def test_make_diagnostic_bundle_writes_and_copies(tmp_path, monkeypatch):
    monkeypatch.setattr(install_ui, "collect_report", lambda target=None: "完整诊断文本")
    copied = []
    monkeypatch.setattr(install_ui, "copy_to_clipboard",
                        lambda text, root=None: copied.append((text, root)) or True)

    class RootStub:
        pass

    root = RootStub()
    out_dir = tmp_path / "diag"
    bundle = install_ui.make_diagnostic_bundle(out_dir=str(out_dir), root=root)
    assert bundle["copied"] is True
    assert os.path.isfile(bundle["path"])
    assert copied == [("完整诊断文本", root)]
    with open(bundle["path"], encoding="utf-8") as f:
        assert "完整诊断文本" in f.read()


def test_report_failure_console_prints_guidance_and_path(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(install_ui, "collect_report", lambda target=None: "console report")
    monkeypatch.setattr(install_ui, "copy_to_clipboard", lambda text, root=None: True)
    guide = install_ui.report_failure_console(
        "OSError: [Errno 28] No space left on device", out_dir=str(tmp_path))
    assert guide["kind"] == "disk_full"
    out = capsys.readouterr().out
    assert "磁盘空间不足" in out and "whaletalk-diagnose-" in out and "已复制到剪贴板" in out


# ── 统一进度窗 / web_app 入口薄封装 ────────────────────────────────────
def test_setup_progress_window_delegates_to_install_ui(monkeypatch):
    import web_app
    captured = {}

    def fake_run(title, subtitle, run_steps, **kwargs):
        captured.update(title=title, subtitle=subtitle, run_steps=run_steps, **kwargs)
        return True

    monkeypatch.setattr(install_ui, "run_progress_window", fake_run)
    fn = lambda *a, **k: True  # noqa: E731
    assert web_app._setup_progress_window("T", "S", fn, progress_fn="pf") is True
    assert captured["title"] == "T" and captured["subtitle"] == "S"
    assert captured["run_steps"] is fn and captured["progress_fn"] == "pf"
    assert captured["base_dir"] == web_app.BASE_DIR


def test_hard_deps_window_uses_unified_progress_window(monkeypatch):
    import web_app
    captured = {}
    monkeypatch.setattr(web_app, "_setup_progress_window",
                        lambda title, subtitle, run_steps, **kw: captured.update(
                            title=title, subtitle=subtitle, run_steps=run_steps, **kw) or True)
    # 失败路径：install_many 返回失败 → run_steps 返回 False 并把阶段切到失败文案
    def fake_many(miss, on_line=None, **k):
        if on_line:
            on_line("WinError 10061 connection refused")
        return False, ["openai"]

    monkeypatch.setattr(deps, "install_many", fake_many)
    assert web_app._hard_deps_window([("openai", "openai", "OpenAI")]) is True
    assert captured["progress_fn"] is deps.install_state
    stages = []
    ok = captured["run_steps"](stages.append, lambda s: None, None)
    assert ok is False
    assert "失败" in stages[-1]

    monkeypatch.setattr(deps, "install_many", lambda miss, on_line=None, **k: (True, []))
    stages.clear()
    ok = captured["run_steps"](stages.append, lambda s: None, None)
    assert ok is True and "就绪" in stages[-1]


def test_console_install_many_reports_failure_with_guidance(monkeypatch):
    import web_app

    def fake_many(miss, on_line=None, **k):
        if on_line:
            on_line("ERROR: Could not find a version (getaddrinfo failed)")
        return False, ["openai"]

    monkeypatch.setattr(deps, "install_many", fake_many)
    called = {}
    monkeypatch.setattr(install_ui, "report_failure_console",
                        lambda log_text=None, stage="", **k: called.update(
                            log_text=log_text, stage=stage, **k) or {"kind": "offline"})
    assert web_app._console_install_many([("openai", "openai")]) is False
    assert called["stage"] == "Python 核心组件"
    assert "getaddrinfo failed" in called["log_text"]
    assert called["base_dir"] == web_app.BASE_DIR


def test_install_log_failure_tail_is_shared(tmp_path, monkeypatch):
    """失败页读取的日志就是 P1-3 统一 install.log（同一路径）。"""
    monkeypatch.setenv("WHALETALK_INSTALL_LOG", str(tmp_path / "install.log"))
    install_ui.deps.append_install_log("line-1")
    install_ui.deps.append_install_log("No space left on device")
    tail = install_ui._tail_text(install_ui.deps.install_log_path())
    assert "No space left on device" in tail
    assert install_ui.classify_failure(tail) == "disk_full"


def test_diagnose_combines_log_and_proxy_probe(monkeypatch):
    monkeypatch.setattr(install_ui, "_proxy_dead_now", lambda: False)
    g = install_ui.diagnose("timeout waiting for server")
    assert g["kind"] == "timeout"
    monkeypatch.setattr(install_ui, "_proxy_dead_now", lambda: True)
    g2 = install_ui.diagnose("")
    assert g2["kind"] == "proxy_dead"
