"""P1-3 安装编排收口回归：deps.py 作为唯一实现，bootstrap / web_app / api_server 只做薄封装。

锁定契约：
1. 依赖清单单一来源（deps.AUTO_INSTALL_DEPS 与 requirements.txt 一致；web_app.HARD_DEPS == CORE_DEPS）；
2. 统一安装引擎（pip/uv、镜像轮换重试、离线 wheel、超时、日志落盘）；
3. 安装后校验与换源自愈；
4. 解释器/venv/uv 探测与 requirements 解析只有一套实现；
5. 安装日志统一写 <运行时数据目录>/install.log。
"""
import os
import re
import sys

import pytest

import bootstrap
import deps


# ── 1. 依赖清单单一来源 ────────────────────────────────────────────────
def _canonical(name):
    return re.sub(r"[-_.]+", "-", str(name)).lower()


def _requirements_pkg_names():
    names = set()
    with open(os.path.join(bootstrap.BASE_DIR, "requirements.txt"), encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("-"):
                continue
            m = re.match(r"^([A-Za-z0-9_.\-]+)", line)
            if m:
                names.add(_canonical(m.group(1)))
    return names


def test_auto_install_manifest_matches_requirements_txt():
    """新增/修改依赖只需同步 deps.AUTO_INSTALL_DEPS + requirements.txt，两者不得漂移。"""
    req_names = _requirements_pkg_names()
    dep_names = {_canonical(pkg) for _imp, pkg, _label in deps.AUTO_INSTALL_DEPS}
    assert dep_names <= req_names, f"deps.py 有但 requirements.txt 缺：{sorted(dep_names - req_names)}"
    assert len(req_names) == len(deps.AUTO_INSTALL_DEPS), (
        f"requirements.txt {len(req_names)} 项 vs deps.AUTO_INSTALL_DEPS {len(deps.AUTO_INSTALL_DEPS)} 项"
    )


def test_core_and_capability_partition():
    assert [d[0] for d in deps.CORE_DEPS] == list(deps.CORE_IMPORT_NAMES)
    assert len(deps.CORE_DEPS) + len(deps.CAPABILITY_DEPS) == len(deps.AUTO_INSTALL_DEPS)


def test_web_app_hard_deps_uses_deps_core_deps():
    import web_app
    assert list(web_app.HARD_DEPS) == list(deps.CORE_DEPS)


# ── 2. 统一安装引擎 ───────────────────────────────────────────────────
@pytest.fixture
def isolated_log(tmp_path, monkeypatch):
    path = tmp_path / "install.log"
    monkeypatch.setenv("WHALETALK_INSTALL_LOG", str(path))
    monkeypatch.setattr(deps, "guard_pip_proxy", lambda *a, **k: None)
    return path


def test_install_spec_pip_builds_command_and_rotates_mirrors(isolated_log, monkeypatch):
    seen = []
    calls = {"n": 0}

    def fake_run(cmd, on_line=None, timeout=None):
        seen.append(list(cmd))
        calls["n"] += 1
        if calls["n"] == 1:
            on_line("ERROR: could not find a version")
            return 1
        return 0

    monkeypatch.setattr(deps, "run_verbose", fake_run)
    lines = []
    ok = deps.install_spec(
        "openai>=1.75.0,<4", on_line=lines.append, python="C:/wt/.venv/python.exe",
        installer="pip", mirrors=["https://mirror-a/simple", "https://mirror-b/simple"],
        retries=1, timeout=12,
    )
    assert ok is True
    assert len(seen) == 2
    assert seen[0][:5] == ["C:/wt/.venv/python.exe", "-m", "pip", "install", "openai>=1.75.0,<4"]
    assert "https://mirror-a/simple" in seen[0]
    assert "https://mirror-b/simple" in seen[1], "失败后应按 mirrors 轮换换源"
    assert any("重试" in s for s in lines)
    assert "openai>=1.75.0,<4" in isolated_log.read_text(encoding="utf-8")


def test_install_spec_uv_offline_command(isolated_log, monkeypatch):
    seen = []

    def fake_run(cmd, on_line=None, timeout=None):
        seen.append(list(cmd))
        return 0

    monkeypatch.setattr(deps, "run_verbose", fake_run)
    ok = deps.install_spec(
        "PyMuPDF", python="C:/py.exe", installer="uv", uv_cmd=["C:/uv.exe"],
        offline=True, wheel_dir="C:/wheels",
    )
    assert ok is True
    cmd = seen[0]
    assert cmd[:6] == ["C:/uv.exe", "pip", "install", "--python", "C:/py.exe", "--no-index"]
    assert "--find-links" in cmd and "C:/wheels" in cmd and cmd[-1] == "PyMuPDF"


def test_install_spec_pip_offline_uses_wheel_dir(isolated_log, monkeypatch):
    seen = []
    monkeypatch.setattr(deps, "run_verbose",
                        lambda cmd, on_line=None, timeout=None: seen.append(list(cmd)) or 0)
    assert deps.install_spec("openai", installer="pip", offline=True, wheel_dir="C:/wheels")
    assert "--no-index" in seen[0] and "--find-links" in seen[0]
    assert "-i" not in seen[0]


def test_install_spec_empty_package_returns_false(isolated_log):
    assert deps.install_spec("   ", installer="pip") is False


def test_install_spec_uv_missing_falls_back_to_pip(isolated_log, monkeypatch):
    seen = []
    monkeypatch.setattr(deps, "find_uv_cmd", lambda *a, **k: None)
    monkeypatch.setattr(deps, "run_verbose",
                        lambda cmd, on_line=None, timeout=None: seen.append(list(cmd)) or 0)
    assert deps.install_spec("six", python="C:/py.exe", installer="uv")
    assert seen[0][:4] == ["C:/py.exe", "-m", "pip", "install"]


def test_install_requirements_parses_specs_and_uses_uv(isolated_log, monkeypatch, tmp_path):
    req = tmp_path / "req.txt"
    req.write_text("# c\nopenai>=1.75,<4  # inline\nsix\n-r other.txt\n", encoding="utf-8")
    seen = []

    def fake_run(cmd, on_line=None, timeout=None):
        seen.append(list(cmd))
        return 0

    monkeypatch.setattr(deps, "run_verbose", fake_run)
    ok = deps.install_requirements(
        "C:/py.exe", [str(req)], installer="uv", uv_cmd=["C:/uv.exe"],
        base_dir=str(tmp_path), wheel_dir=str(tmp_path / "wheels"),
    )
    assert ok is True
    specs = [cmd[-1] for cmd in seen]
    assert specs == ["openai>=1.75,<4", "six"]
    assert all(cmd[:3] == ["C:/uv.exe", "pip", "install"] for cmd in seen)


def test_install_requirements_offline_missing_wheel_dir_fails(isolated_log, monkeypatch, tmp_path):
    req = tmp_path / "req.txt"
    req.write_text("six\n", encoding="utf-8")
    called = []
    monkeypatch.setattr(deps, "run_verbose", lambda *a, **k: called.append(1) or 0)
    ok = deps.install_requirements(
        sys.executable, [str(req)], installer="pip", offline=True,
        wheel_dir=str(tmp_path / "no-wheels"), base_dir=str(tmp_path),
    )
    assert ok is False and called == []


def test_install_requirements_empty_returns_true(isolated_log, tmp_path):
    req = tmp_path / "empty.txt"
    req.write_text("# nothing\n", encoding="utf-8")
    assert deps.install_requirements(sys.executable, [str(req)], base_dir=str(tmp_path)) is True


def test_install_many_isolates_failures_and_updates_state(isolated_log, monkeypatch):
    calls = []

    def fake_install_spec(spec, **kwargs):
        calls.append(spec)
        if spec == "bad":
            raise RuntimeError("boom")
        return spec != "fails"

    monkeypatch.setattr(deps, "install_spec", fake_install_spec)
    lines = []
    ok, failed = deps.install_many(
        [("bad", "坏包"), ("fails", "失败包"), ("good", "好包")], on_line=lines.append,
    )
    assert ok is False
    assert failed == ["坏包", "失败包"], "单包异常/失败不得中断后续包"
    assert calls == ["bad", "fails", "good"]
    st = deps.install_state()
    assert st["running"] is False and st["done"] == 3 and st["total"] == 3
    assert any("安装异常" in s for s in lines)


def test_install_optional_runs_post_cmd(isolated_log, monkeypatch):
    seen = []
    monkeypatch.setattr(deps, "install_spec",
                        lambda spec, **k: seen.append(("spec", spec)) or True)
    monkeypatch.setattr(deps, "run_verbose",
                        lambda cmd, on_line=None, timeout=None: seen.append(("cmd", list(cmd))) or 0)
    dep = deps.find_dep("playwright")
    assert deps.install_optional(dep, python="C:/py.exe") is True
    assert seen[0] == ("spec", "playwright")
    assert seen[1] == ("cmd", ["C:/py.exe", "-m", "playwright", "install", "chromium"])


def test_find_dep_heavy_and_auto():
    assert deps.find_dep("faster_whisper")["import"] == "faster_whisper"
    assert deps.find_dep("本地语音转写")["import"] == "faster_whisper"
    auto = deps.find_dep("openai")
    assert auto["pip"] == "openai" and auto["post_cmd"] is None
    assert deps.find_dep("不存在的依赖") is None


# ── 3. 安装后校验 / 换源自愈 ──────────────────────────────────────────
def test_selfheal_retries_official_mirror_and_rechecks(isolated_log, monkeypatch):
    seq = iter([["openai"], []])
    used = []
    monkeypatch.setattr(deps, "pip_install_from",
                        lambda name, mirror=None, on_line=None, python=None: used.append((name, mirror)) or True)
    still = deps.selfheal(sys.executable, probe=lambda py: next(seq))
    assert still == []
    assert used == [("openai", deps.OFFICIAL_PYPI)]


def test_selfheal_offline_returns_missing_without_network(isolated_log, monkeypatch):
    called = []
    monkeypatch.setattr(deps, "pip_install_from",
                        lambda *a, **k: called.append(1) or True)
    assert deps.selfheal(sys.executable, offline=True, probe=lambda py: ["httpx"]) == ["httpx"]
    assert called == []


def test_selfheal_probe_failure_not_reported(isolated_log):
    assert deps.selfheal(sys.executable, probe=lambda py: None) == []


def test_selfheal_keeps_failed_items_when_recheck_fails(isolated_log, monkeypatch):
    monkeypatch.setattr(deps, "pip_install_from", lambda *a, **k: False)
    seq = iter([["openai"], None])
    assert deps.selfheal(sys.executable, probe=lambda py: next(seq)) == ["openai"]


# ── 4. 解释器 / venv / 探测 / 解析 ────────────────────────────────────
def test_probe_missing_real_interpreter():
    entries = [("sys", "sys", "stdlib"), ("definitely_missing_module_xyz_123", "nope-pkg", "nope")]
    assert deps.probe_missing(sys.executable, entries=entries) == ["nope-pkg"]


def test_missing_packages_custom_finder():
    entries = [("a", "pkg-a", "A"), ("b", "pkg-b", "B"), ("c", "pkg-c", "C")]
    out = deps.missing_packages(entries, finder=lambda imp: imp != "b")
    assert out == [("pkg-b", "B")]


def test_parse_requirements_continuation_and_options(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text("openai>=1.75  # c\n-r other.txt\nnumpy>=1.24 \\\n ; python_version > '3.6'\n",
                   encoding="utf-8")
    specs = deps.parse_requirements(str(req))
    assert "openai>=1.75" in specs
    assert any(s.startswith("numpy>=1.24") for s in specs)
    assert all(not s.startswith("-") for s in specs)
    assert deps.parse_requirements(str(tmp_path / "missing.txt")) == []


def test_offline_flags_and_installer_decision():
    env, flags = deps.offline_flags(True, "C:/wheels")
    assert env["PIP_NO_INDEX"] == "1" and env["UV_FIND_LINKS"] == "C:/wheels"
    assert flags == ["--no-index", "--find-links", "C:/wheels"]
    assert deps.offline_flags(False, "x") == ({}, [])
    assert deps.resolve_installer("pip", True) == "pip"
    assert deps.resolve_installer("uv", False) == "pip"
    assert deps.resolve_installer("auto", True) == "uv"
    assert deps.resolve_installer("auto", False) == "pip"


def test_ensure_venv_reuses_existing(tmp_path, monkeypatch):
    py = deps.venv_python(str(tmp_path / ".venv"))
    os.makedirs(os.path.dirname(py), exist_ok=True)
    with open(py, "w", encoding="utf-8") as f:
        f.write("")
    called = []
    monkeypatch.setattr(deps.subprocess, "call", lambda *a, **k: called.append(1) or 0)
    path, created, err = deps.ensure_venv(str(tmp_path / ".venv"))
    assert path == py and created is False and err is None and called == []


def test_uv_candidates_and_find_uv_cmd(tmp_path, monkeypatch):
    exe = tmp_path / "uv.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv("WHALETALK_UV", str(exe))
    cands = deps.uv_candidates(str(tmp_path))
    assert cands[0] == str(exe)
    assert os.path.join(str(tmp_path), "portable", "uv.exe") in cands
    assert deps.find_uv_cmd(candidates=cands) == [str(exe)]
    monkeypatch.setattr(deps.subprocess, "run",
                        lambda *a, **k: type("R", (), {"returncode": 1, "stdout": ""})())
    assert deps.find_uv_cmd(candidates=[str(tmp_path / "missing.exe")],
                           python=sys.executable) is None


# ── 5. 日志统一落盘 ───────────────────────────────────────────────────
def test_install_log_path_follows_runtime_data_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("WHALETALK_INSTALL_LOG", raising=False)
    monkeypatch.setenv("WHALETALK_DATA_DIR", str(tmp_path / "data"))
    assert deps.install_log_path(str(tmp_path)) == os.path.join(str(tmp_path / "data"), "install.log")


def test_install_log_path_installed_mode_uses_localappdata(tmp_path, monkeypatch):
    monkeypatch.delenv("WHALETALK_INSTALL_LOG", raising=False)
    monkeypatch.delenv("WHALETALK_DATA_DIR", raising=False)
    base = tmp_path / "app"
    base.mkdir()
    (base / ".installed").write_text("1", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    expected = os.path.join(str(tmp_path / "local"), "WhaleTalk", "data", "install.log")
    assert deps.install_log_path(str(base)) == expected


def test_install_log_path_portable_mode_uses_base_data(tmp_path, monkeypatch):
    monkeypatch.delenv("WHALETALK_INSTALL_LOG", raising=False)
    monkeypatch.delenv("WHALETALK_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    base = tmp_path / "portable"
    base.mkdir()
    assert deps.install_log_path(str(base)) == os.path.join(str(base), "data", "install.log")


def test_append_install_log_writes_file(tmp_path, monkeypatch):
    monkeypatch.delenv("WHALETALK_INSTALL_LOG", raising=False)
    monkeypatch.setenv("WHALETALK_DATA_DIR", str(tmp_path / "data"))
    path = deps.append_install_log("hello", base_dir=str(tmp_path))
    deps.append_install_log("world", base_dir=str(tmp_path))
    assert path == os.path.join(str(tmp_path / "data"), "install.log")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    assert "hello" in text and "world" in text


# ── 6. 三处入口只做薄封装，行为跟随 deps ───────────────────────────────
def test_bootstrap_wrappers_delegate_to_deps(monkeypatch, tmp_path):
    monkeypatch.setattr(deps, "probe_missing", lambda python, **k: ["sentinel"])
    assert bootstrap._missing_in("py") == ["sentinel"]

    monkeypatch.setattr(deps, "selfheal", lambda python, **k: ["healed"])
    assert bootstrap._selfheal_deps("py", None) == ["healed"]

    captured = {}

    def fake_install_requirements(python, req_files, **kwargs):
        captured.update(python=python, req_files=req_files, **kwargs)
        return True

    monkeypatch.setattr(deps, "install_requirements", fake_install_requirements)
    monkeypatch.setattr(bootstrap, "_uv_cmd", lambda: None)
    assert bootstrap._install("py", ["requirements.txt"], None) is True
    assert captured["python"] == "py" and captured["req_files"] == ["requirements.txt"]
    assert captured["base_dir"] == bootstrap.BASE_DIR and captured["uv_cmd"] is None


def test_web_app_helpers_delegate_to_deps(monkeypatch):
    import web_app
    monkeypatch.setattr(deps, "missing_packages", lambda: [("pkg", "Pkg")])
    assert web_app._missing_auto_deps() == [("pkg", "Pkg")]
    monkeypatch.setattr(deps, "is_importable", lambda name: name == "ok")
    assert web_app._importable("ok") is True
    assert web_app._importable("no") is False


def test_api_server_find_install_dep_delegates_to_deps():
    import api_server
    assert api_server._find_install_dep("faster_whisper") == deps.find_dep("faster_whisper")
    assert api_server._find_install_dep("openai") == deps.find_dep("openai")
    assert api_server._find_install_dep("不存在") is None
