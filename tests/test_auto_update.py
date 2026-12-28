"""P2-3 应用内自动更新回归：Ed25519 验签 → SHA-256 校验 → 备份 → 安装/回滚。

验收：
- 验签失败 / 哈希不符时拒绝下载/安装并提示；
- 安装前备份，安装失败自动回滚旧版本（复用 backup.py）；
- 安装版走 Setup 静默安装、便携版覆盖程序文件且保留用户数据、源码目录明确拒绝。
"""
import base64
import hashlib
import os
import time
import zipfile

import updater
import update_verify


def _keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    sk = Ed25519PrivateKey.generate()
    pub = base64.b64encode(sk.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    return sk, pub


def _signed(payload, sk):
    body = update_verify.canonical_bytes(payload)
    return {**payload, "signature": base64.b64encode(sk.sign(body)).decode()}


class _FakeResp:
    def __init__(self, data):
        self._data = data
        self._pos = 0
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        if n is None or n < 0:
            chunk = self._data[self._pos:]
            self._pos = len(self._data)
            return chunk
        chunk = self._data[self._pos:self._pos + n]
        self._pos += len(chunk)
        return chunk


def _opener(data):
    calls = []

    def _open(req, timeout=None):
        calls.append((req, timeout))
        if callable(data):
            return _FakeResp(data(req, timeout))
        return _FakeResp(data)

    _open.calls = calls
    return _open


def _make_zip(path, files):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


# ── 清单 / 资源选择 / 验签 ────────────────────────────────────────────
def test_manifest_signature_accept_reject_and_optional_key():
    sk, pub = _keypair()
    manifest = _signed({"tag_name": "v9.9.9", "assets": []}, sk)
    assert updater.verify_manifest_signature(manifest, pub) == (True, "")
    tampered = dict(manifest)
    tampered["tag_name"] = "v1.0.0"
    ok, why = updater.verify_manifest_signature(tampered, pub)
    assert ok is False and "校验失败" in why
    assert updater.verify_manifest_signature({"tag_name": "v9.9.9"}, "") == (True, "")


def test_select_asset_github_release_with_digest():
    sha_setup = "a" * 64
    sha_zip = "b" * 64
    manifest = {
        "tag_name": "v3.36.0",
        "assets": [
            {"name": "WhaleTalk-v3.36.0-win64-portable.zip", "browser_download_url": "https://x/p.zip", "digest": f"sha256:{sha_zip}", "size": 10},
            {"name": "WhaleTalk-Setup-3.36.0.exe", "browser_download_url": "https://x/s.exe", "digest": f"sha256:{sha_setup}", "size": 20},
        ],
    }
    setup = updater.select_asset(manifest, "setup")
    portable = updater.select_asset(manifest, "portable")
    assert setup["name"].endswith(".exe") and setup["sha256"] == sha_setup and setup["kind"] == "setup"
    assert portable["sha256"] == sha_zip and portable["kind"] == "portable"
    assert updater.select_asset(manifest, "source") is None
    assert updater.manifest_version(manifest) == "3.36.0"


def test_normalize_assets_top_level_and_missing_sha():
    sha = "c" * 64
    legacy = {"version": "3.40.0", "url": "https://x/WhaleTalk-Setup-3.40.0.exe", "sha256": sha}
    a = updater.select_asset(legacy, "setup")
    assert a and a["sha256"] == sha and a["kind"] == "setup"
    no_sha = {"assets": [{"name": "WhaleTalk-Setup-3.40.0.exe", "url": "https://x/s.exe"}]}
    assert updater.select_asset(no_sha, "setup")["sha256"] == ""


def test_preflight_modes(tmp_path, monkeypatch):
    installed = tmp_path / "installed"
    installed.mkdir()
    (installed / ".installed").write_text("1", encoding="utf-8")
    assert updater.preflight(str(installed))["supported"] is True
    portable = tmp_path / "portable"
    (portable / "portable" / "python").mkdir(parents=True)
    (portable / "portable" / "python" / "python.exe").write_bytes(b"")
    r = updater.preflight(str(portable))
    assert r["supported"] is True and r["mode"] == "portable"
    src = tmp_path / "src"
    src.mkdir()
    monkeypatch.setattr(updater.sys, "frozen", False, raising=False)
    r2 = updater.preflight(str(src))
    assert r2["supported"] is False and r2["mode"] == "source" and "源码" in r2["reason"]


def test_is_newer_and_parse_version():
    assert updater.is_newer("3.10.0", "3.9.9") is True
    assert updater.is_newer("3.9.9", "3.10.0") is False
    assert updater.is_newer("v3.9.9", "3.9.9") is False
    assert updater.is_newer("bad", "3.9.9") is False


# ── 下载 + SHA-256 ────────────────────────────────────────────────────
def test_download_asset_ok_and_progress(tmp_path):
    data = b"hello update binary" * 1000
    sha = hashlib.sha256(data).hexdigest()
    progress = []
    res = updater.download_asset("https://example.invalid/setup.exe", str(tmp_path), sha,
                                 filename="setup.exe", opener=_opener(data),
                                 on_progress=lambda d, t: progress.append((d, t)), chunk_size=1024)
    assert res["ok"] is True and res["bytes"] == len(data)
    assert os.path.isfile(res["path"]) and res["sha256"] == sha
    assert progress and progress[-1] == (len(data), len(data))
    assert not (tmp_path / "setup.exe.part").exists()


def test_download_asset_rejects_hash_mismatch_and_cleans_part(tmp_path):
    data = b"tampered bytes"
    res = updater.download_asset("https://example.invalid/setup.exe", str(tmp_path), "0" * 64,
                                 filename="setup.exe", opener=_opener(data))
    assert res["ok"] is False and "sha256 校验失败" in res["error"]
    assert list(tmp_path.iterdir()) == [], "哈希不符必须删除半成品，不得留下可安装文件"


def test_download_asset_requires_valid_sha_and_http_url(tmp_path):
    opener = _opener(b"x")
    r1 = updater.download_asset("https://example.invalid/a.exe", str(tmp_path), "", opener=opener)
    assert r1["ok"] is False and "sha256" in r1["error"]
    r2 = updater.download_asset("file:///C:/evil.exe", str(tmp_path), "a" * 64, opener=opener)
    assert r2["ok"] is False and "http" in r2["error"]
    assert opener.calls == []


def test_download_asset_network_error_is_readable(tmp_path):
    def boom(req, timeout=None):
        raise OSError("network unreachable")

    res = updater.download_asset("https://example.invalid/a.exe", str(tmp_path), "a" * 64, opener=boom)
    assert res["ok"] is False and "下载更新包失败" in res["error"] and "network unreachable" in res["error"]


def test_verify_file_sha256(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"abc")
    good = hashlib.sha256(b"abc").hexdigest()
    assert updater.verify_file_sha256(str(p), good) == (True, "")
    ok, why = updater.verify_file_sha256(str(p), "f" * 64)
    assert ok is False and "不匹配" in why
    ok2, why2 = updater.verify_file_sha256(str(p), "")
    assert ok2 is False and "未提供" in why2


# ── 安装 / 回滚 ───────────────────────────────────────────────────────
def _installed_base(tmp_path):
    base = tmp_path / "app"
    base.mkdir()
    (base / ".installed").write_text("installed=1\n", encoding="utf-8")
    return base


def test_apply_update_setup_runs_silent_installer_with_backup(tmp_path):
    base = _installed_base(tmp_path)
    pkg = tmp_path / "WhaleTalk-Setup-9.9.9.exe"
    pkg.write_bytes(b"MZ")
    backup_file = tmp_path / "WhaleTalk_v1_backup.zip"
    backup_file.write_bytes(b"zip")
    calls = {}

    class _Proc:
        returncode = 0

    def fake_run(args, timeout=None):
        calls["args"] = list(args)
        calls["timeout"] = timeout
        return _Proc()

    res = updater.apply_update(str(pkg), "setup", base_dir=str(base), backup_path=str(backup_file),
                               run=fake_run, restore_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应回滚")))
    assert res["ok"] is True and res["installed"] is True and res["requires_restart"] is True
    assert res["backup"] == backup_file.name
    assert calls["args"][0] == str(pkg) and "/VERYSILENT" in calls["args"] and "/NORESTART" in calls["args"]


def test_apply_update_setup_failure_rolls_back(tmp_path):
    base = _installed_base(tmp_path)
    pkg = tmp_path / "WhaleTalk-Setup-9.9.9.exe"
    pkg.write_bytes(b"MZ")
    restored = {}

    def fake_restore(name, scope="data", base_dir=None):
        restored.update(name=name, scope=scope, base_dir=base_dir)
        return {"ok": True}

    class _Proc:
        returncode = 1

    res = updater.apply_update(str(pkg), "setup", base_dir=str(base),
                               backup_path=str(tmp_path / "bak.zip"),
                               run=lambda args, timeout=None: _Proc(), restore_fn=fake_restore)
    assert res["ok"] is False and res["installed"] is False
    assert res["rolled_back"] is True and res["rollback_error"] == ""
    assert restored == {"name": "bak.zip", "scope": "all", "base_dir": str(base)}
    assert "退出码 1" in res["error"]


def test_apply_update_backup_failure_aborts_before_install(tmp_path):
    base = _installed_base(tmp_path)
    pkg = tmp_path / "WhaleTalk-Setup-1.exe"
    pkg.write_bytes(b"MZ")
    called = []

    def boom():
        raise OSError("disk full")

    res = updater.apply_update(str(pkg), "setup", base_dir=str(base), backup_fn=boom,
                               run=lambda *a, **k: called.append(1))
    assert res["ok"] is False and "备份失败" in res["error"] and res["rolled_back"] is False
    assert called == [], "备份失败必须中止更新，不得运行安装程序"


def _portable_base(tmp_path):
    base = tmp_path / "portable_app"
    (base / "portable" / "python").mkdir(parents=True)
    (base / "portable" / "python" / "python.exe").write_bytes(b"")
    (base / "web_app.py").write_text("OLD", encoding="utf-8")
    (base / "data").mkdir()
    (base / "data" / "user.txt").write_text("keep-me", encoding="utf-8")
    (base / "config.json").write_text('{"api_key":"secret"}', encoding="utf-8")
    return base


def test_apply_update_portable_replaces_program_but_keeps_user_data(tmp_path):
    base = _portable_base(tmp_path)
    pkg = _make_zip(tmp_path / "WhaleTalk-v9.9.9-win64-portable.zip", {
        "web_app.py": "NEW",
        "webui/dist/index.html": "<html>new</html>",
        "data/user.txt": "SHOULD-NOT-OVERWRITE",
        "config.json": "{}",
        "启动鲸语.cmd": "@echo off\n",
    })
    res = updater.apply_update(str(pkg), "portable", base_dir=str(base),
                               backup_path=str(tmp_path / "bak.zip"),
                               restore_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应回滚")))
    assert res["ok"] is True and res["kind"] == "portable"
    assert (base / "web_app.py").read_text(encoding="utf-8") == "NEW"
    assert (base / "webui" / "dist" / "index.html").read_text(encoding="utf-8") == "<html>new</html>"
    assert (base / "data" / "user.txt").read_text(encoding="utf-8") == "keep-me", "用户数据目录必须保留"
    assert (base / "config.json").read_text(encoding="utf-8") == '{"api_key":"secret"}', "用户配置必须保留"


def test_apply_update_portable_invalid_zip_rolls_back(tmp_path):
    base = _portable_base(tmp_path)
    pkg = _make_zip(tmp_path / "bad.zip", {"readme.txt": "missing web_app"})
    restored = []

    def fake_restore(name, scope="data", base_dir=None):
        restored.append((name, scope))
        return {"ok": True}

    res = updater.apply_update(str(pkg), "portable", base_dir=str(base),
                               backup_path=str(tmp_path / "bak.zip"), restore_fn=fake_restore)
    assert res["ok"] is False and "web_app.py" in res["error"]
    assert res["rolled_back"] is True and restored == [("bak.zip", "all")]
    assert (base / "web_app.py").read_text(encoding="utf-8") == "OLD"


def test_apply_update_kind_mismatch_and_source_rejected(tmp_path):
    base = _installed_base(tmp_path)
    pkg = tmp_path / "x.zip"
    pkg.write_bytes(b"")
    r = updater.apply_update(str(pkg), "portable", base_dir=str(base), backup_path=str(tmp_path / "b.zip"))
    assert r["ok"] is False and "不匹配" in r["error"]
    src = tmp_path / "src"
    src.mkdir()
    r2 = updater.apply_update(str(pkg), "portable", base_dir=str(src), backup_path=str(tmp_path / "b.zip"))
    assert r2["ok"] is False and "源码" in r2["error"]


# ── 端到端流水线 ──────────────────────────────────────────────────────
def _setup_manifest(tmp_path, payload=b"setup-binary"):
    sha = hashlib.sha256(payload).hexdigest()
    sk, pub = _keypair()
    manifest = _signed({
        "tag_name": "v9.9.9",
        "assets": [{"name": "WhaleTalk-Setup-9.9.9.exe", "browser_download_url": "https://x/s.exe",
                    "digest": f"sha256:{sha}", "size": len(payload)}],
    }, sk)
    return manifest, pub, payload


def test_auto_update_rejects_tampered_manifest_before_download(tmp_path):
    manifest, pub, payload = _setup_manifest(tmp_path)
    manifest["tag_name"] = "v9.9.8"
    opener = _opener(payload)
    res = updater.auto_update(manifest, public_key=pub, base_dir=str(_installed_base(tmp_path)),
                              dest_dir=str(tmp_path / "dl"), opener=opener)
    assert res["ok"] is False and res["stage"] == "verify_manifest"
    assert "校验失败" in res["error"] and opener.calls == [], "验签失败不得发起下载"


def test_auto_update_rejects_hash_mismatch(tmp_path):
    manifest, pub, _payload = _setup_manifest(tmp_path)
    base = _installed_base(tmp_path)
    called = []
    res = updater.auto_update(manifest, public_key=pub, base_dir=str(base),
                              dest_dir=str(tmp_path / "dl"), opener=_opener(b"evil"),
                              run=lambda *a, **k: called.append(1),
                              backup_fn=lambda: called.append("backup"))
    assert res["ok"] is False and res["stage"] == "download" and "sha256 校验失败" in res["error"]
    assert called == [], "哈希不符不得备份或安装"
    assert list((tmp_path / "dl").iterdir()) == []


def test_auto_update_rejects_missing_sha256(tmp_path):
    sk, pub = _keypair()
    manifest = _signed({"tag_name": "v9.9.9", "assets": [
        {"name": "WhaleTalk-Setup-9.9.9.exe", "browser_download_url": "https://x/s.exe"}]}, sk)
    base = _installed_base(tmp_path)
    opener = _opener(b"x")
    res = updater.auto_update(manifest, public_key=pub, base_dir=str(base),
                              dest_dir=str(tmp_path / "dl"), opener=opener)
    assert res["ok"] is False and "sha256" in res["error"] and opener.calls == []


def test_auto_update_success_end_to_end(tmp_path):
    manifest, pub, payload = _setup_manifest(tmp_path)
    base = _installed_base(tmp_path)
    stages = []
    progress = []
    backup_path = tmp_path / "WhaleTalk_v3.35.0_bak.zip"
    backup_path.write_bytes(b"zip")
    ran = []

    class _Proc:
        returncode = 0

    res = updater.auto_update(
        manifest, public_key=pub, base_dir=str(base), dest_dir=str(tmp_path / "dl"),
        opener=_opener(payload), on_stage=stages.append,
        on_progress=lambda d, t: progress.append((d, t)),
        backup_fn=lambda: str(backup_path),
        run=lambda args, timeout=None: ran.append(list(args)) or _Proc(),
    )
    assert res["ok"] is True and res["installed"] is True and res["stage"] == "install"
    assert stages == ["verify_manifest", "downloading", "backup"]
    assert progress and progress[-1] == (len(payload), len(payload))
    assert ran and ran[0][0].endswith("WhaleTalk-Setup-9.9.9.exe")
    assert os.path.isfile(res["downloaded"]) and res["backup"] == backup_path.name


def test_auto_update_install_failure_rolls_back(tmp_path):
    manifest, pub, payload = _setup_manifest(tmp_path)
    base = _installed_base(tmp_path)
    restored = []

    def fake_restore(name, scope="data", base_dir=None):
        restored.append((name, scope, base_dir))
        return {"ok": True}

    class _Proc:
        returncode = 2

    res = updater.auto_update(
        manifest, public_key=pub, base_dir=str(base), dest_dir=str(tmp_path / "dl"),
        opener=_opener(payload), backup_fn=lambda: str(tmp_path / "bak.zip"),
        run=lambda args, timeout=None: _Proc(), restore_fn=fake_restore,
    )
    assert res["ok"] is False and res["rolled_back"] is True and res["stage"] == "rollback"
    assert restored == [("bak.zip", "all", str(base))]


def test_cleanup_downloads(tmp_path, monkeypatch):
    folder = updater.update_dir(str(tmp_path))
    os.makedirs(folder, exist_ok=True)
    old = os.path.join(folder, "old.exe")
    new = os.path.join(folder, "new.exe")
    for p in (old, new):
        with open(p, "wb") as f:
            f.write(b"x")
    past = time.time() - 48 * 3600
    os.utime(old, (past, past))
    assert updater.cleanup_downloads(str(tmp_path)) == 1
    assert not os.path.exists(old) and os.path.exists(new)


# ── API 接线 ──────────────────────────────────────────────────────────
def test_update_capability_marks_supported_and_reasons(tmp_path, monkeypatch):
    import api_server
    _installed_base(tmp_path)
    monkeypatch.setattr(updater, "preflight",
                        lambda base_dir=None: {"mode": "setup", "supported": True, "reason": ""})
    sha = "d" * 64
    manifest = {"assets": [{"name": "WhaleTalk-Setup-1.exe", "url": "https://x/s.exe", "digest": f"sha256:{sha}"}]}
    cap = api_server._update_capability(manifest)
    assert cap["supported"] is True and cap["mode"] == "setup" and cap["asset"]["has_sha256"] is True
    no_sha = {"assets": [{"name": "WhaleTalk-Setup-1.exe", "url": "https://x/s.exe"}]}
    cap2 = api_server._update_capability(no_sha)
    assert cap2["supported"] is False and "sha256" in cap2["reason"]
    monkeypatch.setattr(updater, "preflight", lambda base_dir=None: {"mode": "source", "supported": False, "reason": "源码目录不支持"})
    cap3 = api_server._update_capability(manifest)
    assert cap3["supported"] is False and "源码" in cap3["reason"]


def test_update_install_start_rejects_bad_signature_without_thread(tmp_path, monkeypatch):
    import api_server
    sk, pub = _keypair()
    manifest = _signed({"tag_name": "v9.9.9", "assets": []}, sk)
    manifest["tag_name"] = "v1.0.0"
    monkeypatch.setattr(api_server, "_fetch_update_manifest", lambda: (manifest, {"update_public_key": pub}))
    started = []
    monkeypatch.setattr(api_server.threading, "Thread",
                        lambda *a, **k: started.append(1) or (_ for _ in ()).throw(AssertionError("不应启动线程")))
    res = api_server._update_install_start()
    assert res["ok"] is False and "校验失败" in res["error"]
    assert started == []
    st = api_server._update_status()
    assert st["state"] == "error" and st["stage"] == "verify_manifest"
    api_server._update_job_set(state="idle", error="", stage="", result=None)


def test_update_install_start_preflight_unsupported(monkeypatch):
    import api_server
    monkeypatch.setattr(api_server, "_fetch_update_manifest", lambda: ({"tag_name": "v9.9.9"}, {"update_public_key": ""}))
    monkeypatch.setattr(updater, "preflight", lambda base_dir=None: {"mode": "source", "supported": False, "reason": "源码目录不支持自动覆盖安装"})
    res = api_server._update_install_start()
    assert res["ok"] is False and "源码" in res["error"]
    api_server._update_job_set(state="idle", error="", stage="", result=None)


def test_update_install_start_runs_worker_and_records_result(tmp_path, monkeypatch):
    import api_server
    _installed_base(tmp_path)
    monkeypatch.setattr(api_server, "_fetch_update_manifest", lambda: ({"tag_name": "v9.9.9"}, {"update_public_key": ""}))
    monkeypatch.setattr(updater, "preflight", lambda base_dir=None: {"mode": "setup", "supported": True, "reason": ""})
    stages = []

    def fake_auto(manifest, public_key="", on_progress=None, on_stage=None, **kwargs):
        if on_stage:
            on_stage("downloading")
        stages.append("downloading")
        if on_progress:
            on_progress(5, 10)
        return {"ok": True, "installed": True, "requires_restart": True,
                "message": "更新已安装；请重启鲸语", "backup": "bak.zip"}

    monkeypatch.setattr(updater, "auto_update", fake_auto)
    api_server._update_job_set(state="idle", error="", stage="", result=None)
    res = api_server._update_install_start()
    assert res["ok"] is True and res["started"] is True
    deadline = time.time() + 2
    while time.time() < deadline and api_server._update_status()["state"] == "running":
        time.sleep(0.01)
    st = api_server._update_status()
    assert st["state"] == "done" and st["result"]["ok"] is True
    assert st["progress"] == {"done": 5, "total": 10}
    assert stages == ["downloading"]
    api_server._update_job_set(state="idle", error="", stage="", result=None, progress={"done": 0, "total": 0})


def test_update_install_start_rejects_concurrent_job(monkeypatch):
    import api_server
    api_server._update_job_set(state="running")
    try:
        res = api_server._update_install_start()
        assert res["ok"] is False and "正在进行" in res["error"]
    finally:
        api_server._update_job_set(state="idle", error="", stage="", result=None,
                                   progress={"done": 0, "total": 0})
