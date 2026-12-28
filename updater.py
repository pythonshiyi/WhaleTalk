"""updater.py —— 应用内自动更新：验签 → 下载 → SHA-256 校验 → 备份 → 安装/回滚（P2-3）。

安全契约（fail-closed）：
1. 配置了 `update_public_key` 时，发布清单必须带合法 Ed25519 签名（复用 `update_verify.verify_release`），
   验签失败直接拒绝，绝不下载；
2. 自动安装必须携带 64 位十六进制 `sha256`（来自清单字段或 GitHub asset `digest`）；
   下载完成后再校验一次，哈希不符立即删除半成品并拒绝安装；
3. 安装前先用 `backup.make_backup()` 备份旧版本；安装/替换失败自动调用
   `backup.restore_backup(..., scope="all")` 回滚，并如实返回回滚结果；
4. 只在发行包形态启用：安装版（`.installed` → Setup exe 静默安装）、便携版
   （`portable/python/python.exe` → 新便携 zip 覆盖程序文件，保留用户数据）；
   源码目录/冻结 exe 明确拒绝自动覆盖（提示 git pull 或手动下载）。

本模块只依赖标准库 + 项目内 backup / update_verify。
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPDATE_DIRNAME = "updates"

# 覆盖安装便携包时保留的顶层运行数据（绝不能用发行包覆盖用户数据/虚拟环境/备份）
PROTECTED_TOP = {
    ".venv", "venv", "data", "config.json", "backups", ".git", "workspace",
    "logs", "webui/node_modules",
}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CHUNK = 256 * 1024


def _abspath(base_dir=None):
    return os.path.abspath(base_dir or BASE_DIR)


def _data_dir(base_dir=None):
    try:
        import runtime
        return runtime.get_runtime().data_dir
    except Exception:  # noqa: BLE001 - 独立/测试运行回退程序目录 data/
        return os.path.join(_abspath(base_dir), "data")


def update_dir(base_dir=None):
    """更新包暂存目录：<数据目录>/updates。"""
    return os.path.join(_data_dir(base_dir), UPDATE_DIRNAME)


def detect_mode(base_dir=None):
    """当前运行形态：setup（安装版）/ portable（便携版）/ source（源码）/ frozen（冻结 exe）。"""
    base = _abspath(base_dir)
    if os.path.isfile(os.path.join(base, ".installed")):
        return "setup"
    if os.path.isfile(os.path.join(base, "portable", "python", "python.exe")):
        return "portable"
    if getattr(sys, "frozen", False):
        return "frozen"
    return "source"


def preflight(base_dir=None):
    """自动更新可用性检查，返回 {mode, supported, reason}。"""
    mode = detect_mode(base_dir)
    if mode == "setup":
        return {"mode": mode, "supported": True, "reason": ""}
    if mode == "portable":
        return {"mode": mode, "supported": True, "reason": ""}
    if mode == "frozen":
        return {"mode": mode, "supported": False,
                "reason": "当前为冻结 exe，不支持自动覆盖安装；请下载安装包手动更新"}
    return {"mode": mode, "supported": False,
            "reason": "源码目录运行不支持自动覆盖安装；请使用 git pull 或下载安装包/便携版手动更新"}


# ── 清单解析 ──────────────────────────────────────────────────────────
def manifest_version(manifest):
    if not isinstance(manifest, dict):
        return ""
    return str(manifest.get("tag_name") or manifest.get("version") or "").lstrip("vV")


def parse_version(v):
    try:
        parts = [int(x) for x in re.findall(r"\d+", str(v or ""))]
        return tuple(parts) if parts else ()
    except Exception:  # noqa: BLE001
        return ()


def is_newer(latest, current):
    a, b = parse_version(latest), parse_version(current)
    return bool(a and b and a > b)


def infer_kind(name):
    low = str(name or "").lower()
    if low.endswith(".exe"):
        return "setup"
    if low.endswith(".zip") and ("portable" in low or "便携" in low or "whaletalk" in low):
        return "portable"
    if low.endswith(".zip"):
        return "portable"
    return ""


def asset_sha256(asset):
    """从字段 sha256 / digest（sha256:<hex>）提取 64 位十六进制哈希；没有返回空串。"""
    if not isinstance(asset, dict):
        return ""
    for key in ("sha256", "digest"):
        raw = str(asset.get(key) or "").strip().lower()
        if raw.startswith("sha256:"):
            raw = raw[len("sha256:"):]
        if _SHA256_RE.match(raw):
            return raw
    return ""


def normalize_assets(manifest):
    """把 GitHub Release / 自定义清单统一为 [{name,url,sha256,kind,size}]。"""
    if not isinstance(manifest, dict):
        return []
    out = []
    raw_assets = manifest.get("assets")
    items = []
    if isinstance(raw_assets, list):
        items = [a for a in raw_assets if isinstance(a, dict)]
    elif isinstance(raw_assets, dict):
        for key, val in raw_assets.items():
            if isinstance(val, dict):
                item = dict(val)
                item.setdefault("name", key)
                items.append(item)
    if not items:
        url = str(manifest.get("browser_download_url") or manifest.get("url")
                  or manifest.get("download_url") or "").strip()
        if url:
            items = [manifest]
    for a in items:
        url = str(a.get("browser_download_url") or a.get("url")
                  or a.get("download_url") or "").strip()
        if not url:
            continue
        name = str(a.get("name") or os.path.basename(urllib.parse.urlparse(url).path) or "update.bin")
        kind = str(a.get("kind") or "").strip().lower() or infer_kind(name) or infer_kind(url)
        out.append({
            "name": name,
            "url": url,
            "sha256": asset_sha256(a),
            "kind": kind,
            "size": int(a.get("size") or 0) if str(a.get("size") or "0").isdigit() else 0,
        })
    return out


def select_asset(manifest, mode):
    """按运行形态选择更新包：setup → Setup exe；portable → 便携 zip。"""
    wanted = {"setup": "setup", "portable": "portable"}.get(str(mode or ""))
    if not wanted:
        return None
    for a in normalize_assets(manifest):
        if a.get("kind") == wanted:
            return a
    return None


# ── 签名 / 哈希校验 ───────────────────────────────────────────────────
def verify_manifest_signature(manifest, public_key=""):
    """Ed25519 清单验签（未配置公钥时直接通过并返回 (True, "")，由调用方标注 verified=False）。"""
    import update_verify
    return update_verify.verify_release(manifest, str(public_key or "").strip())


def verify_file_sha256(path, expected):
    """流式校验文件 SHA-256；expected 为空/非法/不匹配均 fail-closed。"""
    exp = str(expected or "").strip().lower()
    if exp.startswith("sha256:"):
        exp = exp[len("sha256:"):]
    if not _SHA256_RE.match(exp):
        return False, "清单未提供有效的 sha256，拒绝安装"
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(_CHUNK)
                if not chunk:
                    break
                h.update(chunk)
    except OSError as e:
        return False, f"读取更新包失败：{e}"
    got = h.hexdigest()
    if hmac.compare_digest(got, exp):
        return True, ""
    return False, f"sha256 不匹配（期望 {exp[:12]}…，实际 {got[:12]}…）"


# ── 下载（落盘 .part → 校验哈希 → 原子改名）────────────────────────────
def _safe_filename(name):
    fn = os.path.basename(str(name or "").replace("\\", "/")).strip()
    if not fn or fn in (".", "..") or ":" in fn:
        return "update.bin"
    return fn


def download_asset(url, dest_dir, expected_sha256="", filename=None, on_progress=None,
                   timeout=60, opener=None, chunk_size=_CHUNK):
    """下载更新包到 dest_dir 并校验 SHA-256。返回 {ok, path, sha256, bytes} 或 {ok:False, error}。"""
    url = str(url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return {"ok": False, "error": "下载地址必须是 http(s) 链接"}
    exp = str(expected_sha256 or "").strip().lower()
    if exp.startswith("sha256:"):
        exp = exp[len("sha256:"):]
    if not _SHA256_RE.match(exp):
        return {"ok": False, "error": "清单未提供有效的 sha256，拒绝下载安装"}
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": f"创建更新目录失败：{e}"}
    final = os.path.join(dest_dir, _safe_filename(filename))
    part = final + ".part"
    open_fn = opener or urllib.request.urlopen
    h = hashlib.sha256()
    done = 0
    total = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "whaletalk-updater"})
        with open_fn(req, timeout=timeout) as resp:
            headers = getattr(resp, "headers", None) or {}
            with contextlib.suppress(Exception):
                total = int(headers.get("Content-Length") or 0)
            with open(part, "wb") as f:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if on_progress:
                        try:
                            on_progress(done, total)
                        except Exception:  # silent-except: 进度回调失败不影响下载
                            pass
        got = h.hexdigest()
        if not hmac.compare_digest(got, exp):
            with contextlib.suppress(OSError):
                os.remove(part)
            return {"ok": False, "error": f"sha256 校验失败（期望 {exp[:12]}…，实际 {got[:12]}…），已拒绝安装"}
        os.replace(part, final)
        return {"ok": True, "path": final, "sha256": got, "bytes": done}
    except Exception as e:  # noqa: BLE001 - 下载/网络异常转为可读错误
        with contextlib.suppress(OSError):
            if os.path.exists(part):
                os.remove(part)
        return {"ok": False, "error": f"下载更新包失败：{type(e).__name__}: {e}"}


# ── 安装与回滚 ────────────────────────────────────────────────────────
def _safe_member(name):
    rel = str(name or "").replace("\\", "/").lstrip("/")
    if not rel or rel.endswith("/"):
        return ""
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." or ":" in p for p in parts):
        return ""
    return "/".join(parts)


def _extract_zip(zip_path, dest):
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad:
            raise ValueError(f"压缩包损坏：{bad}")
        dest_abs = os.path.abspath(dest)
        for info in zf.infolist():
            rel = _safe_member(info.filename)
            if not rel:
                continue
            target = os.path.abspath(os.path.join(dest_abs, rel))
            if os.path.commonpath([dest_abs, target]) != dest_abs:
                continue
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, _CHUNK)


def _install_setup(package_path, base_dir, run=None):
    runner = run or subprocess.run
    args = [str(package_path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    try:
        proc = runner(args, timeout=900)
        rc = getattr(proc, "returncode", proc)
    except Exception as e:  # noqa: BLE001
        return False, f"安装程序启动失败：{type(e).__name__}: {e}"
    if int(rc) != 0:
        return False, f"安装程序退出码 {rc}"
    return True, ""


def _install_portable(package_path, base_dir):
    base = _abspath(base_dir)
    stage = tempfile.mkdtemp(prefix=".wt_update_")
    try:
        _extract_zip(package_path, stage)
        if not os.path.isfile(os.path.join(stage, "web_app.py")):
            return False, "更新包缺少 web_app.py，拒绝安装"
        for name in os.listdir(stage):
            if name in PROTECTED_TOP:
                continue
            src = os.path.join(stage, name)
            dst = os.path.join(base, name)
            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
                shutil.copy2(src, dst)
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, f"便携包解压/替换失败：{type(e).__name__}: {e}"
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def apply_update(package_path, kind, base_dir=None, backup_path=None, run=None,
                 backup_fn=None, restore_fn=None):
    """备份旧版本后安装更新包；失败自动回滚。返回结构化结果（永不抛异常）。"""
    base = _abspath(base_dir)
    if not package_path or not os.path.isfile(str(package_path)):
        return {"ok": False, "error": "更新包不存在", "rolled_back": False, "requires_restart": False}
    pre = preflight(base)
    if not pre["supported"]:
        return {"ok": False, "error": pre["reason"], "rolled_back": False, "requires_restart": False}
    if str(kind or "") != pre["mode"]:
        return {"ok": False,
                "error": f"更新包类型（{kind}）与当前安装形态（{pre['mode']}）不匹配，拒绝安装",
                "rolled_back": False, "requires_restart": False}
    if backup_path is None:
        try:
            import backup
            backup_path = (backup_fn or backup.make_backup)()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "rolled_back": False, "requires_restart": False,
                    "error": f"更新前备份失败，已中止更新：{type(e).__name__}: {e}"}
    if not backup_path:
        return {"ok": False, "error": "更新前备份失败（未生成备份文件），已中止更新",
                "rolled_back": False, "requires_restart": False}
    backup_name = os.path.basename(str(backup_path))
    if kind == "setup":
        ok, err = _install_setup(package_path, base, run=run)
    else:
        ok, err = _install_portable(package_path, base)
    if ok:
        return {"ok": True, "installed": True, "requires_restart": True, "kind": kind,
                "backup": backup_name,
                "message": f"更新已安装；请重启鲸语以使用新版本（旧版备份：{backup_name}）"}
    # 失败回滚：复用 backup.restore_backup(scope="all")
    rolled = False
    rb_err = ""
    try:
        import backup
        res = (restore_fn or backup.restore_backup)(backup_name, scope="all", base_dir=base)
        rolled = bool(isinstance(res, dict) and res.get("ok"))
        if not rolled:
            rb_err = str(res.get("error") if isinstance(res, dict) else res)
    except Exception as e:  # noqa: BLE001
        rb_err = f"{type(e).__name__}: {e}"
    return {"ok": False, "installed": False, "error": err, "backup": backup_name,
            "rolled_back": rolled, "rollback_error": rb_err, "requires_restart": False}


def auto_update(manifest, public_key="", base_dir=None, dest_dir=None, on_progress=None,
                on_stage=None, opener=None, run=None, backup_fn=None, restore_fn=None):
    """完整自动更新流水线：验签 → 选包 → 下载校验 → 备份 → 安装（失败回滚）。

    on_stage(stage) / on_progress(done, total) 供 API/前端展示进度；返回结构化结果。
    """
    def _stage(name):
        if on_stage:
            with contextlib.suppress(Exception):
                on_stage(name)

    _stage("verify_manifest")
    ok, why = verify_manifest_signature(manifest, public_key)
    if not ok:
        return {"ok": False, "stage": "verify_manifest", "error": f"更新清单校验失败：{why}"}
    pre = preflight(base_dir)
    if not pre["supported"]:
        return {"ok": False, "stage": "preflight", "error": pre["reason"], "mode": pre["mode"]}
    asset = select_asset(manifest, pre["mode"])
    if not asset:
        return {"ok": False, "stage": "select_asset",
                "error": "发布清单中没有适用于当前安装形态的更新包", "mode": pre["mode"]}
    if not asset.get("sha256"):
        return {"ok": False, "stage": "select_asset",
                "error": "清单未提供更新包 sha256，无法校验完整性，已拒绝安装", "asset": asset}
    dest = dest_dir or update_dir(base_dir)
    _stage("downloading")
    dl = download_asset(asset["url"], dest, asset["sha256"], filename=asset.get("name"),
                        on_progress=on_progress, opener=opener)
    if not dl.get("ok"):
        return {"ok": False, "stage": "download", "error": dl.get("error"), "asset": asset}
    _stage("backup")
    res = apply_update(dl["path"], asset["kind"], base_dir=base_dir, run=run,
                       backup_fn=backup_fn, restore_fn=restore_fn)
    res["stage"] = "install" if res.get("ok") else ("rollback" if res.get("rolled_back") else "install")
    res["asset"] = asset
    res["sha256"] = dl.get("sha256")
    res["downloaded"] = dl.get("path")
    return res


def cleanup_downloads(base_dir=None, keep_hours=24):
    """清理 updates 目录下过期的 .part/.exe/.zip 残留（失败忽略）。"""
    folder = update_dir(base_dir)
    if not os.path.isdir(folder):
        return 0
    cutoff = time.time() - max(1, keep_hours) * 3600
    removed = 0
    for fn in os.listdir(folder):
        p = os.path.join(folder, fn)
        try:
            if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                os.remove(p)
                removed += 1
        except OSError:
            continue
    return removed
