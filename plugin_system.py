"""WhaleTalk 插件系统（whaletalk.plugin/1）—— 独立能力的开发、安装、插拔、分享与调用。

## 定位

- 能力包（capability.py）：面向模型的「工具声明」，对话中由模型按需调用。
- 插件（本模块）：以鲸语为中心的**独立扩展包**，可拥有自己的进程、触发方式、
  配置、私有数据与可选工具贡献。插件可以完全独立运行（定时 / Webhook / 手动调用），
  也可以把动作通过 ``exec.type=plugin`` 暴露成对话工具。

插件不依赖模型是否在对话里想起它：宿主负责生命周期、触发、隔离与治理。

## 结构

    data/plugins/<id>/            安装目录（plugin.json + 代码/资源，卸载时删除）
    data/plugin_data/<id>/        私有数据目录（config.json + 插件状态；卸载默认删除）
    data/plugins_state.json       启停状态（enabled）

分享包为 ``.wtp``（zip，根目录含 plugin.json）。安装/升级/卸载均通过本模块，
Web API（/v1/plugins*）与 CLI（``python plugin_system.py ...``）复用同一套函数。

## 运行时

- ``runtime.mode = worker``：常驻子进程，经 stdin/stdout JSON-RPC 与宿主通信；
- ``runtime.mode = oneshot``：每次调用启动一次子进程，返回后退出；
- ``runtime.mode = none``：无进程，仅声明工具/配置（可贡献 capabilities）。
- 插件崩溃/超时不会拖垮鲸语；超时会终止子进程树。注意：进程隔离保证**稳定性**，
  不是 OS 级安全沙箱——插件代码仍以当前用户权限运行。宿主的 ``call_tool`` /
  ``secret`` 等托管服务按 manifest 权限声明校验，敏感能力必须显式申请。
"""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from collections import deque
from datetime import datetime
from urllib.parse import unquote

from config_defaults import MAX_OUTPUT_TOKENS as _MAX_AI_OUTPUT_TOKENS

logger = logging.getLogger("whaletalk.plugins")

API_VERSION = "whaletalk.plugin/1"
RPC_PROTOCOL = "whaletalk.plugin.rpc/1"
PACKAGE_EXT = ".wtp"

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
_ACTION_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
_COMMAND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_RUNTIME_MODES = ("worker", "oneshot", "none")
_TRIGGER_TYPES = ("command", "schedule", "webhook")

def _env_int(name, default):
    try:
        return int(os.environ.get("WHALETALK_" + name, str(default)) or 0)
    except Exception:
        return default

_MAX_PACKAGE_FILES = _env_int("PLUGIN_MAX_PACKAGE_FILES", 0)      # 0 = 不限
_MAX_PACKAGE_BYTES = _env_int("PLUGIN_MAX_PACKAGE_BYTES", 0)      # 0 = 不限
_MAX_RESULT_CHARS = _env_int("PLUGIN_MAX_RESULT_CHARS", 0)        # 0 = 不限
_MAX_LOG_LINES = 300
_MAX_RECENT = 20
_DEFAULT_TIMEOUT = 30.0
_MAX_AI_MESSAGES = _env_int("PLUGIN_MAX_AI_MESSAGES", 0)          # 0 = 不限
_MAX_AI_PROMPT_CHARS = _env_int("PLUGIN_MAX_AI_PROMPT_CHARS", 0)  # 0 = 不限
_MAX_AI_TIMEOUT = float(_env_int("PLUGIN_MAX_AI_TIMEOUT", 0))     # 0 = 不限

_DATA_DIR = None
_BUNDLED_DIR = ""
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_LOCK = threading.RLock()
_RUNTIMES = {}        # plugin_id -> PluginProcess（worker 常驻进程）
_CONTRIB = {}         # plugin_id -> [registered tool names]
_RECENT = {}          # plugin_id -> deque[invocation records]
_LAST_FIRE = {}       # (plugin_id, trigger_id, minute_key) -> True
_SCHED_STOP = threading.Event()
_SCHED_THREAD = None


# ── 路径与状态 ────────────────────────────────────────────────────────────

def configure(*, data_dir=None, bundled_plugins_dir=None):
    """注入数据目录与自带插件目录（api_server 启动时调用；CLI 可省略自动解析）。"""
    global _DATA_DIR, _BUNDLED_DIR
    _DATA_DIR = os.path.abspath(str(data_dir)) if data_dir else None
    if bundled_plugins_dir is not None:
        _BUNDLED_DIR = os.path.abspath(str(bundled_plugins_dir)) if bundled_plugins_dir else ""
    return _DATA_DIR


def data_dir():
    if _DATA_DIR:
        return _DATA_DIR
    try:
        import runtime
        return runtime.get_runtime().data_dir
    except Exception:  # noqa: BLE001 - 独立脚本直接回落环境默认
        base = _BASE_DIR
        env = os.environ.get("WHALETALK_DATA_DIR", "").strip()
        if env:
            return os.path.abspath(env)
        return os.path.join(base, "data")


def bundled_plugins_root():
    """仓库内置插件源目录（随产品分发；启动时同步到 data/plugins 并可热更新）。"""
    if _BUNDLED_DIR:
        return _BUNDLED_DIR
    env = os.environ.get("WHALETALK_BUNDLED_PLUGINS", "").strip()
    if env:
        return os.path.abspath(env)
    return os.path.join(_BASE_DIR, "bundled_plugins")


def plugins_root():
    return os.path.join(data_dir(), "plugins")


def plugin_dir(plugin_id):
    return os.path.join(plugins_root(), _safe_id(plugin_id))


def plugin_data_dir(plugin_id):
    return os.path.join(data_dir(), "plugin_data", _safe_id(plugin_id))


def _is_bundled_origin(origin):
    if not str(origin or "").strip():
        return False
    try:
        root = os.path.abspath(bundled_plugins_root())
        p = os.path.abspath(str(origin))
        return os.path.commonpath([root, p]) == root
    except (OSError, ValueError):
        return False


def _dir_fingerprint(path):
    """目录内容指纹（忽略缓存/锁文件），用于判断自带插件是否需要同步。"""
    root = os.path.abspath(str(path or ""))
    if not os.path.isdir(root):
        return ""
    h = hashlib.sha256()
    for cur, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in ("__pycache__", ".git", "node_modules"))
        for name in sorted(files):
            if name.endswith((".pyc", ".pyo", ".lock")) or name.startswith("."):
                continue
            full = os.path.join(cur, name)
            rel = os.path.relpath(full, root).replace("\\", "/")
            try:
                with open(full, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(hashlib.sha256(data).hexdigest().encode("ascii"))
    return h.hexdigest()


def _state_path():
    return os.path.join(data_dir(), "plugins_state.json")


def _safe_id(plugin_id):
    pid = str(plugin_id or "").strip()
    if not _ID_RE.match(pid):
        raise ValueError("非法插件 id")
    return pid


def _load_state():
    try:
        with open(_state_path(), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):  # silent-except: 状态文件缺失/损坏按空状态处理
        pass
    return {}


def _save_state(state):
    try:
        import persistence
        os.makedirs(data_dir(), exist_ok=True)
        persistence.atomic_json_write(_state_path(), state, compact=True)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("保存插件状态失败：%s", e)
        return False


def _is_enabled(plugin_id):
    st = _load_state().get(plugin_id)
    if isinstance(st, dict):
        return bool(st.get("enabled", True))
    return True


def _set_enabled(plugin_id, enabled):
    state = _load_state()
    entry = state.get(plugin_id) if isinstance(state.get(plugin_id), dict) else {}
    entry = dict(entry)
    entry["enabled"] = bool(enabled)
    if enabled:
        entry["enabled_at"] = datetime.now().isoformat(timespec="seconds")
    state[plugin_id] = entry
    _save_state(state)


# ── manifest 校验 ─────────────────────────────────────────────────────────

def _safe_rel_path(path):
    """校验相对路径：只能是插件目录内的 POSIX 相对路径。"""
    raw = str(path or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return ""
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return ""
    return "/".join(parts)


def runtime_spec(manifest):
    rt = manifest.get("runtime") if isinstance(manifest.get("runtime"), dict) else {}
    entry = rt.get("entry") or manifest.get("entry") or ""
    mode = str(rt.get("mode") or ("worker" if entry else "none")).strip().lower()
    try:
        timeout = float(rt.get("timeout") or _DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = _DEFAULT_TIMEOUT
    return {
        "mode": mode,
        "entry": _safe_rel_path(entry),
        "timeout": max(1.0, min(timeout, 3600.0)),
    }


def manifest_triggers(manifest):
    """规范化触发器列表：每项至少含 type/id/action (+ command/cron/path)。"""
    out = []
    raw = manifest.get("triggers")
    if not isinstance(raw, list):
        return out
    for i, t in enumerate(raw):
        if not isinstance(t, dict):
            continue
        typ = str(t.get("type") or "").strip().lower()
        item = dict(t)
        item["type"] = typ
        if typ == "command":
            cmd = str(t.get("command") or t.get("id") or "").strip().lower()
            item["command"] = cmd
            item["id"] = str(t.get("id") or cmd).strip()
            item["action"] = str(t.get("action") or cmd).strip()
        elif typ in ("schedule", "webhook"):
            tid = str(t.get("id") or t.get("action") or f"{typ}_{i}").strip()
            item["id"] = tid
            item["action"] = str(t.get("action") or tid).strip()
            if typ == "webhook":
                item["path"] = str(t.get("path") or tid).strip().strip("/")
        out.append(item)
    return out


def manifest_permissions(manifest):
    p = manifest.get("permissions") if isinstance(manifest.get("permissions"), dict) else {}
    return {
        "tools": [str(x) for x in (p.get("tools") or []) if str(x).strip()],
        "secrets": [str(x) for x in (p.get("secrets") or []) if str(x).strip()],
        "net": bool(p.get("net")),
        "files": [str(x) for x in (p.get("files") or []) if str(x).strip()],
        # 插件 UI / 后端调用鲸语对话与 AI：默认允许，显式 false 才拒绝
        "ai": bool(p.get("ai", True)),
    }


def ui_spec(manifest):
    """解析插件界面声明。返回 {title,icon,entry,url,kind,keep_alive,status_bar} 或 None。

    - ``ui.entry``：插件包内静态页面（如 ``ui/index.html``），由宿主 /plugin-ui/<id>/... 提供；
    - ``ui.url``：任意外部/本地网页程序地址（http/https），iframe 直接打开。
    """
    ui = manifest.get("ui") if isinstance(manifest, dict) else None
    if not isinstance(ui, dict):
        return None
    pid = str(manifest.get("id") or "")
    entry = _safe_rel_path(ui.get("entry") or "")
    url = str(ui.get("url") or "").strip()
    if entry:
        kind = "static"
        resolved = f"/plugin-ui/{pid}/{entry}"
    elif url:
        kind = "url"
        resolved = url
    else:
        return None
    return {
        "title": str(ui.get("title") or manifest.get("name") or pid),
        "icon": str(ui.get("icon") or "puzzle"),
        "entry": entry,
        "url": resolved,
        "kind": kind,
        "keep_alive": bool(ui.get("keep_alive", True)),
        "status_bar": bool(ui.get("status_bar", True)),
    }


def _capabilities_of(manifest):
    contrib = manifest.get("contributes") if isinstance(manifest.get("contributes"), dict) else {}
    caps = contrib.get("capabilities")
    return [c for c in caps if isinstance(c, dict)] if isinstance(caps, list) else []


def validate_manifest(manifest):
    """校验插件 manifest，返回 (ok, errors:list[str])。"""
    errs = []
    if not isinstance(manifest, dict):
        return False, ["manifest 必须是 JSON 对象"]
    if str(manifest.get("api") or "") != API_VERSION:
        errs.append(f"api 必须为 {API_VERSION}")
    pid = str(manifest.get("id") or "").strip()
    if not _ID_RE.match(pid):
        errs.append("id 必填，且只能是小写字母/数字/下划线/短横（2-48 位，字母开头）")
    if not str(manifest.get("name") or "").strip():
        errs.append("name 必填")
    if not str(manifest.get("version") or "").strip():
        errs.append("version 必填（如 1.0.0）")

    rt = manifest.get("runtime")
    if rt is not None and not isinstance(rt, dict):
        errs.append("runtime 必须是对象")
    spec = runtime_spec(manifest if isinstance(manifest, dict) else {})
    if spec["mode"] not in _RUNTIME_MODES:
        errs.append(f"runtime.mode 必须是 {'/'.join(_RUNTIME_MODES)}")
    raw_entry = ""
    if isinstance(rt, dict):
        raw_entry = str(rt.get("entry") or manifest.get("entry") or "")
    else:
        raw_entry = str(manifest.get("entry") or "")
    if spec["mode"] in ("worker", "oneshot"):
        if not spec["entry"]:
            errs.append("runtime.mode 为 worker/oneshot 时必须提供合法的 entry（如 main.py）")
        elif raw_entry and _safe_rel_path(raw_entry) != raw_entry.replace("\\", "/"):
            errs.append(f"entry 必须是插件目录内的相对路径：{raw_entry}")

    # 触发器
    raw_triggers = manifest.get("triggers")
    if raw_triggers is not None and not isinstance(raw_triggers, list):
        errs.append("triggers 必须是数组")
    triggers = manifest_triggers(manifest)
    seen_commands, seen_ids = set(), set()
    for i, t in enumerate(triggers):
        tag = f"triggers[{i}]"
        typ = t.get("type")
        if typ not in _TRIGGER_TYPES:
            errs.append(f"{tag}.type 必须是 {'/'.join(_TRIGGER_TYPES)}")
            continue
        if not _ACTION_RE.match(str(t.get("action") or "")):
            errs.append(f"{tag}.action 缺失或非法（字母/数字/下划线/点/短横）")
        if typ == "command":
            cmd = str(t.get("command") or "")
            if not _COMMAND_RE.match(cmd):
                errs.append(f"{tag}.command 必须是小写字母/数字/下划线/短横")
            elif cmd in seen_commands:
                errs.append(f"{tag}.command 重复：{cmd}")
            seen_commands.add(cmd)
        else:
            tid = str(t.get("id") or "")
            if not _COMMAND_RE.match(tid):
                errs.append(f"{tag}.id 必须是小写字母/数字/下划线/短横")
            elif (typ, tid) in seen_ids:
                errs.append(f"{tag}.id 重复：{tid}")
            seen_ids.add((typ, tid))
        if typ == "schedule":
            cron = str(t.get("cron") or "").strip()
            fields = cron.split()
            if len(fields) != 5:
                errs.append(f"{tag}.cron 必须是 5 字段 cron 表达式")
            else:
                try:
                    import shared
                    for pos, field_part in enumerate(fields):
                        if not shared.cron_field_ok(field_part, pos):
                            errs.append(f"{tag}.cron 第 {pos + 1} 段非法：{field_part}")
                except Exception:  # silent-except: shared 校验依赖不可用时退回仅结构校验
                    pass
        if typ == "webhook":
            path = _safe_rel_path(t.get("path") or t.get("id") or "")
            if not path:
                errs.append(f"{tag}.path 非法")
    if triggers and spec["mode"] == "none":
        errs.append("声明了 triggers 时 runtime.mode 不能是 none（需要可执行入口）")

    # 可选界面声明
    ui = manifest.get("ui")
    if ui is not None:
        if not isinstance(ui, dict):
            errs.append("ui 必须是对象")
        else:
            entry_u = str(ui.get("entry") or "").strip()
            url_u = str(ui.get("url") or "").strip()
            if not entry_u and not url_u:
                errs.append("ui 必须至少提供 entry（包内静态页面）或 url（网页地址）之一")
            if entry_u and (not _safe_rel_path(entry_u) or _safe_rel_path(entry_u) != entry_u.replace("\\", "/")):
                errs.append(f"ui.entry 必须是插件目录内的相对路径：{entry_u}")
            if url_u and not re.match(r"^https?://", url_u):
                errs.append("ui.url 必须为 http(s) 地址")
            if "title" in ui and not isinstance(ui.get("title"), str):
                errs.append("ui.title 必须是字符串")
            if "icon" in ui and not isinstance(ui.get("icon"), str):
                errs.append("ui.icon 必须是字符串")

    # 配置 schema / 配置版本
    cv = manifest.get("config_version")
    if cv is not None:
        if isinstance(cv, bool) or not isinstance(cv, int) or cv < 0:
            errs.append("config_version 必须是非负整数")
    cs = manifest.get("config_schema")
    if cs is not None:
        if not isinstance(cs, dict):
            errs.append("config_schema 必须是 JSON Schema 对象")
        elif cs.get("type") not in (None, "object"):
            errs.append("config_schema.type 必须是 object")
        elif not isinstance(cs.get("properties") or {}, dict):
            errs.append("config_schema.properties 必须是对象")

    # 权限
    perms = manifest.get("permissions")
    if perms is not None and not isinstance(perms, dict):
        errs.append("permissions 必须是对象")
    elif isinstance(perms, dict):
        for key in ("tools", "secrets", "files"):
            if key in perms and not isinstance(perms[key], list):
                errs.append(f"permissions.{key} 必须是数组")
        if "net" in perms and not isinstance(perms["net"], bool):
            errs.append("permissions.net 必须是布尔值")
        if "ai" in perms and not isinstance(perms["ai"], bool):
            errs.append("permissions.ai 必须是布尔值")

    # 可选工具贡献：归一后交给 capability 同一套规则校验
    contrib = manifest.get("contributes")
    if contrib is not None and not isinstance(contrib, dict):
        errs.append("contributes 必须是对象")
    caps = _capabilities_of(manifest)
    if caps:
        prepared = _prepare_capabilities(pid, manifest)
        try:
            import capability
            ok_cap, cap_errs = capability.validate_manifest({
                "api": capability.API_VERSION,
                "meta": {"name": str(manifest.get("name") or pid)},
                "capabilities": prepared,
            })
            if not ok_cap:
                errs.extend(f"contributes.capabilities: {e}" for e in cap_errs)
        except Exception as e:  # noqa: BLE001
            errs.append(f"contributes.capabilities 校验失败：{e}")
    return (not errs), errs


def _prepare_capabilities(plugin_id, manifest):
    out = []
    for cap in _capabilities_of(manifest):
        c = copy.deepcopy(cap)
        ex = c.get("exec")
        if not isinstance(ex, dict):
            ex = {"type": "plugin"}
        ex = dict(ex)
        if str(ex.get("type") or "plugin") == "plugin":
            ex["type"] = "plugin"
            ex.setdefault("plugin", plugin_id)
            if not ex.get("action"):
                ex["action"] = str(c.get("name") or "").strip()
        c["exec"] = ex
        out.append(c)
    return out


# ── 打包 / 安装 / 卸载 / 导出 ─────────────────────────────────────────────

_SKIP_DIRS = {"__pycache__", ".git", ".svn", ".hg", ".idea", ".vscode", ".pytest_cache"}
_SKIP_FILES = {".DS_Store", "Thumbs.db"}


def _iter_plugin_files(root):
    root_abs = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root_abs):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and d != "data")
        for fn in sorted(filenames):
            if fn in _SKIP_FILES or fn.endswith((".pyc", ".pyo")):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root_abs).replace("\\", "/")
            yield rel, full


def pack_directory(src_dir):
    """把插件目录打成可分享的 .wtp（zip）字节串；校验 manifest 与入口文件。"""
    src = os.path.abspath(str(src_dir or ""))
    manifest_path = os.path.join(src, "plugin.json")
    if not os.path.isdir(src) or not os.path.isfile(manifest_path):
        raise ValueError("目录里缺少 plugin.json")
    try:
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f"plugin.json 解析失败：{e}") from e
    ok, errs = validate_manifest(manifest)
    if not ok:
        raise ValueError("manifest 校验失败：" + "；".join(errs))
    spec = runtime_spec(manifest)
    if spec["mode"] in ("worker", "oneshot"):
        entry = os.path.join(src, *spec["entry"].split("/"))
        if not os.path.isfile(entry):
            raise ValueError(f"入口文件不存在：{spec['entry']}")
    files = list(_iter_plugin_files(src))
    if "plugin.json" not in {rel for rel, _ in files}:
        raise ValueError("打包文件缺少 plugin.json")
    if _MAX_PACKAGE_FILES > 0 and len(files) > _MAX_PACKAGE_FILES:
        raise ValueError(f"插件文件数超过上限 {_MAX_PACKAGE_FILES}")
    buf = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, full in files:
            try:
                with open(full, "rb") as f:
                    data = f.read()
            except OSError as e:
                raise ValueError(f"读取文件失败 {rel}：{e}") from e
            total += len(data)
            if _MAX_PACKAGE_BYTES > 0 and total > _MAX_PACKAGE_BYTES:
                raise ValueError(f"插件包超过大小上限 {_MAX_PACKAGE_BYTES // (1024 * 1024)}MB")
            info = zipfile.ZipInfo(rel, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
    return buf.getvalue()


def _extract_archive(archive_bytes, dest):
    """安全解压 .wtp：拒绝路径穿越/绝对路径/超限/加密项。返回 (ok, error)。"""
    try:
        zf = zipfile.ZipFile(io.BytesIO(archive_bytes))
    except (zipfile.BadZipFile, OSError) as e:
        return False, f"不是有效的 .wtp 包（zip 解析失败）：{e}"
    with zf:
        infos = zf.infolist()
        if _MAX_PACKAGE_FILES > 0 and len(infos) > _MAX_PACKAGE_FILES:
            return False, f"插件包文件数超过上限 {_MAX_PACKAGE_FILES}"
        total = 0
        names = set()
        for info in infos:
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                return False, "不支持加密 zip 条目"
            rel = str(info.filename or "").replace("\\", "/")
            if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
                return False, f"非法绝对路径：{info.filename}"
            parts = [p for p in rel.split("/") if p not in ("", ".")]
            if not parts or any(p == ".." for p in parts):
                return False, f"非法路径（越界）：{info.filename}"
            rel = "/".join(parts)
            if rel in names:
                return False, f"插件包含重复条目：{rel}"
            names.add(rel)
            total += int(info.file_size or 0)
            if _MAX_PACKAGE_BYTES > 0 and total > _MAX_PACKAGE_BYTES:
                return False, f"插件包解压后超过大小上限 {_MAX_PACKAGE_BYTES // (1024 * 1024)}MB"
        os.makedirs(dest, exist_ok=True)
        for info in infos:
            if info.is_dir():
                continue
            rel = "/".join(p for p in info.filename.replace("\\", "/").split("/") if p not in ("", "."))
            target = os.path.join(dest, *rel.split("/"))
            root_abs = os.path.abspath(dest)
            target_abs = os.path.abspath(target)
            if target_abs != root_abs and not target_abs.startswith(root_abs + os.sep):
                return False, f"非法路径（越界）：{info.filename}"
            os.makedirs(os.path.dirname(target_abs), exist_ok=True)
            with zf.open(info, "r") as src, open(target_abs, "wb") as dst:
                shutil.copyfileobj(src, dst)
    return True, ""


def _read_manifest(plugin_path):
    p = os.path.join(plugin_path, "plugin.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def validate_plugin_dir(path):
    """校验插件目录（manifest + 入口文件存在）。返回 (ok, errors, manifest)。"""
    p = os.path.abspath(str(path or ""))
    try:
        manifest = _read_manifest(p)
    except (OSError, ValueError) as e:
        return False, [f"读取 plugin.json 失败：{e}"], {}
    ok, errs = validate_manifest(manifest)
    if ok:
        spec = runtime_spec(manifest)
        if spec["mode"] in ("worker", "oneshot"):
            entry = os.path.join(p, *spec["entry"].split("/"))
            if not os.path.isfile(entry):
                errs.append(f"入口文件不存在：{spec['entry']}")
                ok = False
        ui = manifest.get("ui") if isinstance(manifest.get("ui"), dict) else {}
        ui_entry = _safe_rel_path(ui.get("entry") or "")
        if ui_entry and not os.path.isfile(os.path.join(p, *ui_entry.split("/"))):
            errs.append(f"UI 入口文件不存在：{ui_entry}")
            ok = False
    return ok, errs, manifest


def install_archive(archive_bytes, *, overwrite=False, enable=True, source="archive", origin=""):
    """安装/升级 .wtp 包。返回 {ok, plugin?, errors?}。"""
    tmp_root = plugins_root()
    os.makedirs(tmp_root, exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix=".tmp-", dir=tmp_root)
    backup_dir = ""
    try:
        ok, err = _extract_archive(archive_bytes, tmp_dir)
        if not ok:
            return {"ok": False, "error": err, "errors": [err]}
        ok, errs, manifest = validate_plugin_dir(tmp_dir)
        if not ok:
            return {"ok": False, "error": "；".join(errs), "errors": errs}
        pid = str(manifest.get("id") or "").strip()
        with _LOCK:
            final_dir = plugin_dir(pid)
            exists = os.path.isdir(final_dir)
            if exists and not overwrite:
                return {"ok": False, "error": f"插件 {pid} 已安装（如需升级请传 overwrite=true）",
                        "errors": [f"插件 {pid} 已安装"]}
            old_entry = None
            old_manifest = None
            if exists:
                state0 = _load_state()
                old_entry = dict(state0.get(pid)) if isinstance(state0.get(pid), dict) else {}
                try:
                    old_manifest = _read_manifest(final_dir)
                except (OSError, ValueError):
                    old_manifest = None
                _deactivate_locked(pid, keep_state=True)
                backup_dir = f"{final_dir}.old-{uuid.uuid4().hex[:6]}"
                os.replace(final_dir, backup_dir)
            # 将解压目录移动到正式位置（先清理空 tmp 再 rename）
            os.replace(tmp_dir, final_dir)
            tmp_dir = ""
            state = _load_state()
            entry = dict(state.get(pid) if isinstance(state.get(pid), dict) else {})
            origin_abs = os.path.abspath(str(origin))[:500] if origin else ""
            is_bundled = str(source or "") == "bundled" or _is_bundled_origin(origin_abs)
            entry.update({
                "enabled": bool(enable),
                "installed_at": entry.get("installed_at") or datetime.now().isoformat(timespec="seconds"),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "source": str(source or "archive")[:120],
                # 源码目录（目录安装/许愿生成时记录）：reload 时自动从它同步，形成单一事实源
                "origin": origin_abs,
                "bundled": bool(is_bundled),
            })
            state[pid] = entry
            _save_state(state)
            activation = {"ok": True, "errors": []}
            if enable:
                activation = _activate_locked(pid, manifest, final_dir)
            if not activation.get("ok"):
                # 回滚：新装移除或恢复旧版本
                _deactivate_locked(pid, keep_state=True)
                shutil.rmtree(final_dir, ignore_errors=True)
                if backup_dir and os.path.isdir(backup_dir):
                    os.replace(backup_dir, final_dir)
                    backup_dir = ""
                    state2 = _load_state()
                    if old_entry is not None:
                        state2[pid] = old_entry
                    else:
                        state2.pop(pid, None)
                    _save_state(state2)
                    if old_entry is not None and old_manifest is not None and old_entry.get("enabled", True):
                        try:
                            rb = _activate_locked(pid, old_manifest, final_dir)
                            if not rb.get("ok"):
                                logger.warning("插件升级失败后旧版本重新启用失败 %s：%s", pid,
                                               "；".join(rb.get("errors") or ["未知错误"]))
                        except Exception:  # noqa: BLE001
                            logger.exception("插件升级失败后重新启用旧版本异常 %s", pid)
                else:
                    state2 = _load_state()
                    state2.pop(pid, None)
                    _save_state(state2)
                errs = activation.get("errors") or [activation.get("error") or "启用失败"]
                return {"ok": False, "error": "；".join(errs), "errors": errs}
            if backup_dir:
                shutil.rmtree(backup_dir, ignore_errors=True)
                backup_dir = ""
            return {"ok": True, "plugin": plugin_info(pid), "warnings": activation.get("warnings") or []}
    except Exception as e:  # noqa: BLE001
        logger.exception("安装插件失败")
        return {"ok": False, "error": str(e), "errors": [str(e)]}
    finally:
        if tmp_dir and os.path.isdir(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)
        if backup_dir and os.path.isdir(backup_dir):
            # 回滚以外的情况（例如后续异常）保留旧版本目录，避免丢插件
            logger.warning("插件安装残留旧版本目录：%s", backup_dir)


def install_directory(src_dir, *, overwrite=False, enable=True, source="directory", origin=None):
    try:
        data = pack_directory(src_dir)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "errors": [str(e)]}
    return install_archive(data, overwrite=overwrite, enable=enable, source=source,
                           origin=os.path.abspath(src_dir) if origin is None else origin)


def _pack_manifest_and_files(manifest, files):
    """从 {"manifest": {...}, "files": {"main.py": "..."}} 内存构造 .wtp。"""
    if not isinstance(files, dict):
        files = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        entries = {"plugin.json": json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")}
        for rel, content in files.items():
            safe = _safe_rel_path(rel)
            if not safe:
                raise ValueError(f"非法文件路径：{rel}")
            if safe == "plugin.json":
                continue
            entries[safe] = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        if _MAX_PACKAGE_FILES > 0 and len(entries) > _MAX_PACKAGE_FILES:
            raise ValueError(f"插件文件数超过上限 {_MAX_PACKAGE_FILES}")
        total = 0
        for rel in sorted(entries):
            data = entries[rel]
            total += len(data)
            if _MAX_PACKAGE_BYTES > 0 and total > _MAX_PACKAGE_BYTES:
                raise ValueError(f"插件包超过大小上限 {_MAX_PACKAGE_BYTES // (1024 * 1024)}MB")
            info = zipfile.ZipInfo(rel, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
    return buf.getvalue()


def install_from_payload(body):
    """API 安装入口：支持 path / package_base64 / manifest+files。"""
    if not isinstance(body, dict):
        return {"ok": False, "error": "请求体必须是 JSON 对象"}
    overwrite = bool(body.get("overwrite") or body.get("upgrade"))
    enable = body.get("enable", True)
    enable = bool(enable) if not isinstance(enable, str) else enable.lower() not in ("0", "false", "no", "off")
    try:
        if body.get("package_base64"):
            raw = base64.b64decode(str(body.get("package_base64")), validate=False)
            return install_archive(raw, overwrite=overwrite, enable=enable, source="upload")
        if body.get("path"):
            path = os.path.abspath(os.path.expanduser(str(body.get("path"))))
            if os.path.isdir(path):
                return install_directory(path, overwrite=overwrite, enable=enable, source="directory")
            if os.path.isfile(path):
                if _MAX_PACKAGE_BYTES > 0 and os.path.getsize(path) > _MAX_PACKAGE_BYTES:
                    return {"ok": False, "error": f"插件包超过大小上限 {_MAX_PACKAGE_BYTES // (1024 * 1024)}MB"}
                with open(path, "rb") as f:
                    raw = f.read()
                return install_archive(raw, overwrite=overwrite, enable=enable, source="path")
            return {"ok": False, "error": f"路径不存在：{path}"}
        if isinstance(body.get("manifest"), dict):
            raw = _pack_manifest_and_files(body["manifest"], body.get("files") or {})
            return install_archive(raw, overwrite=overwrite, enable=enable, source="inline")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "errors": [str(e)]}
    return {"ok": False, "error": "需要 path、package_base64 或 manifest+files 之一"}


def export_plugin(plugin_id):
    pid = _safe_id(plugin_id)
    p = plugin_dir(pid)
    if not os.path.isdir(p):
        return {"ok": False, "error": f"插件不存在：{pid}"}
    try:
        raw = pack_directory(p)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    manifest = _read_manifest(p)
    filename = f"{pid}-{str(manifest.get('version') or '0.0.0')}{PACKAGE_EXT}"
    filename = re.sub(r"[^A-Za-z0-9_.-]", "_", filename)
    return {
        "ok": True,
        "plugin_id": pid,
        "filename": filename,
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "package_base64": base64.b64encode(raw).decode("ascii"),
    }


# ── 运行时进程与 JSON-RPC ─────────────────────────────────────────────────

def _normalize_ai_messages(messages):
    """校验插件提交给 host.ai.complete 的消息列表，防止无限上下文/非文本注入。"""
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages 必须是非空数组")
    if _MAX_AI_MESSAGES > 0 and len(messages) > _MAX_AI_MESSAGES:
        raise ValueError(f"messages 最多 {_MAX_AI_MESSAGES} 条")
    clean = []
    total = 0
    for item in messages:
        if not isinstance(item, dict):
            raise ValueError("messages 每一项必须是对象")
        role = str(item.get("role") or "user").strip().lower()
        if role not in ("system", "user", "assistant"):
            raise ValueError(f"不支持的 role：{role}（仅 system/user/assistant）")
        content = item.get("content")
        if not isinstance(content, str):
            raise ValueError("messages.content 必须是字符串")
        total += len(content)
        if _MAX_AI_PROMPT_CHARS > 0 and total > _MAX_AI_PROMPT_CHARS:
            raise ValueError(f"messages 合计超过 {_MAX_AI_PROMPT_CHARS} 字符上限")
        clean.append({"role": role, "content": content})
    if not any(m["content"].strip() for m in clean):
        raise ValueError("messages 内容不能全为空")
    return clean


def _ai_elapsed_ms(t0):
    try:
        return round((time.time() - float(t0)) * 1000.0, 1)
    except (TypeError, ValueError):
        return 0.0


def _ensure_host_config_path():
    """确保 config_utils 能找到宿主 config.json。

    宿主由 api_server 启动时通常会设置 ``DEFAULT_CONFIG_PATH``；但插件系统也可能被
    CLI / 测试 / 独立脚本导入，或从非 Web 入口调用。没有路径时 ``load_config`` 会回退到
    默认配置（空 API Key），插件 AI 就会被误判为“模型不可用”。这里只在路径未设置时
    按运行环境和 runtime 约定探测，不覆盖显式配置。
    """
    try:
        import config_utils
        if getattr(config_utils, "DEFAULT_CONFIG_PATH", None):
            return config_utils.DEFAULT_CONFIG_PATH
    except Exception:  # noqa: BLE001 - 配置模块不可用时由调用方报错
        return None
    candidates = []
    env_cfg = os.environ.get("WHALETALK_CONFIG", "").strip()
    if env_cfg:
        candidates.append(env_cfg)
    candidates.extend([
        os.path.join(_BASE_DIR, "config.json"),
        os.path.join(os.getcwd(), "config.json"),
    ])
    try:
        import runtime
        rt = runtime.get_runtime()
        candidates.append(getattr(rt, "config_path", ""))
    except Exception:  # noqa: BLE001 - runtime 不可用时继续用候选路径
        pass
    try:
        d = data_dir()
        candidates.append(os.path.join(os.path.dirname(d), "config.json"))
    except Exception:  # noqa: BLE001 - data_dir 不可用时忽略
        pass
    seen = set()
    for raw in candidates:
        if not raw:
            continue
        path = os.path.abspath(str(raw))
        if path in seen:
            continue
        seen.add(path)
        if os.path.isfile(path):
            try:
                import config_utils
                config_utils.DEFAULT_CONFIG_PATH = path
                return path
            except Exception:  # noqa: BLE001 - 设置失败则继续探测
                return None
    return None


def _resolve_ai_client():
    """解析宿主当前模型客户端：会话客户端 → 按配置自动重建 → 明确报错。"""
    import deepseek_client as dc
    _ensure_host_config_path()
    try:
        client = dc.get_active_client()
    except Exception:  # noqa: BLE001 - 兜底走显式配置重建
        client = None
    if client is not None:
        return client
    try:
        import config_utils
        cfg = config_utils.load_config()
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"读取宿主模型配置失败：{type(e).__name__}: {e}") from None
    key = str(cfg.get("api_key") or "").strip()
    if not key:
        raise RuntimeError("未配置可用的模型 API Key（请在「设置 → 模型与网关」中配置后重试）")
    base_url = str(cfg.get("base_url") or dc.DEFAULT_BASE_URL)
    model = str(cfg.get("model") or dc.DEFAULT_MODEL)
    try:
        timeout = float(cfg.get("timeout") or 0.0)
    except (TypeError, ValueError):
        timeout = 0.0
    try:
        return dc.DeepSeekClient(key, base_url=base_url, model=model, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"创建模型客户端失败：{type(e).__name__}: {e}") from None


def _host_tools_payload(params=None):
    """暴露宿主工具清单（可供插件发现与调用）。"""
    params = params if isinstance(params, dict) else {}
    with_schema = bool(params.get("with_schema"))
    query = str(params.get("query") or "").strip().lower()
    try:
        import deepseek_client as dc
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"宿主工具模块不可用：{e}", "tools": [], "count": 0}
    schemas = {}
    for item in (getattr(dc, "TOOLS", None) or []):
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else item
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        schemas[name] = {
            "description": str(fn.get("description") or ""),
            "parameters": fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {},
        }
    for name in (getattr(dc, "TOOL_CALL_MAP", None) or {}):
        key = str(name or "").strip()
        if key and key not in schemas:
            schemas[key] = {"description": "", "parameters": {}}
    tools = []
    for name in sorted(schemas):
        meta = schemas[name]
        desc = meta["description"]
        if query and query not in name.lower() and query not in desc.lower():
            continue
        entry = {"name": name, "description": desc[:500]}
        if with_schema:
            entry["parameters"] = meta.get("parameters") or {}
        tools.append(entry)
    return {"ok": True, "count": len(tools), "total": len(schemas), "tools": tools}


def _host_capabilities_payload(params=None):
    """暴露宿主能力总览：内置工具 + 能力包（含插件贡献的能力）。"""
    tools_res = _host_tools_payload(params)
    capabilities = []
    try:
        import capability
        for pack in (capability.list_plugins() or []):
            if not isinstance(pack, dict):
                continue
            capabilities.append({
                "plugin_id": str(pack.get("plugin_id") or ""),
                "name": str(pack.get("name") or pack.get("plugin_id") or ""),
                "bundled": bool(pack.get("bundled")),
                "tools": [str(x) for x in (pack.get("tools") or [])][:200],
            })
    except Exception:  # noqa: BLE001 - 能力包模块不可用时仍返回工具清单
        capabilities = []
    return {
        "ok": bool(tools_res.get("ok", True)),
        "tools": tools_res.get("tools") or [],
        "tool_count": tools_res.get("count", 0),
        "tool_total": tools_res.get("total", 0),
        "capabilities": capabilities,
        "capability_count": len(capabilities),
    }


def _host_info_payload():
    """插件可读取的宿主摘要（模型/主题/工作区；不含任何密钥）。"""
    info = {"ok": True, "data_dir": data_dir(), "base_dir": _BASE_DIR}
    try:
        import runtime
        rt = runtime.get_runtime()
        info["workspace_dir"] = str(getattr(rt, "workspace_dir", "") or "")
    except Exception:  # noqa: BLE001
        pass
    try:
        _ensure_host_config_path()
        import config_utils
        cfg = config_utils.load_config()
        info["model"] = str(cfg.get("model") or "")
        info["base_url"] = str(cfg.get("base_url") or "")
        info["thinking"] = str(cfg.get("thinking") or "")
        info["theme"] = str(cfg.get("theme") or "")
        info["max_tokens"] = cfg.get("max_tokens")
        info["has_api_key"] = bool(str(cfg.get("api_key") or "").strip())
        info["active_dir"] = str(cfg.get("active_dir") or "")
    except Exception as e:  # noqa: BLE001
        info["config_error"] = f"{type(e).__name__}: {e}"
    try:
        import deepseek_client as dc
        info["tool_count"] = len(getattr(dc, "TOOLS", None) or [])
    except Exception:  # noqa: BLE001
        info["tool_count"] = 0
    return info


_SENSITIVE_CFG_PARTS = (
    "api_key", "secret", "token", "password", "passwd", "cookie",
    "credential", "private_key", "authorization",
)


def _sanitize_host_config(value):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            kl = str(k).lower()
            if any(part in kl for part in _SENSITIVE_CFG_PARTS):
                continue
            out[k] = _sanitize_host_config(v)
        return out
    if isinstance(value, list):
        return [_sanitize_host_config(v) for v in value]
    return value


def _host_config_payload():
    _ensure_host_config_path()
    try:
        import config_utils
        cfg = config_utils.load_config()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"读取宿主配置失败：{type(e).__name__}: {e}", "config": {}}
    return {"ok": True, "config": _sanitize_host_config(cfg if isinstance(cfg, dict) else {})}


def _plugin_ai_budget(params):
    """宿主预算估算（P2-1）：按目标字符数估算建议 max_tokens（中文字符 + JSON 转义 + 余量）。

    插件不再各自猜系数；结果限制在 [1024, _MAX_AI_OUTPUT_TOKENS]。
    """
    params = params if isinstance(params, dict) else {}
    try:
        target_chars = max(0, int(params.get("target_chars") or params.get("chars") or 0))
    except (TypeError, ValueError):
        target_chars = 0
    json_output = bool(params.get("json_output", True))
    # 中文约 0.6-1 token/字；JSON 转义与字段包装另计；再留 20% 余量
    est = int(target_chars * 1.25) + (800 if json_output else 200)
    if target_chars <= 0:
        est = _MAX_AI_OUTPUT_TOKENS
    return max(1024, min(_MAX_AI_OUTPUT_TOKENS, est))


def _plugin_ai_complete(manifest, params, log_fn=None, stream_fn=None):
    """插件 worker 调用宿主当前模型的唯一官方入口（host.ai.complete）。

    为什么放宿主：插件如果自行 import deepseek_client / 读 config.json，会绕过
    permissions.ai、secrets 权限与统一客户端超时，且随宿主内部重构立即失效。

    P0-2：options.return_meta=True 时返回 {ok,text,finish_reason,usage,truncated,
    timed_out,elapsed_ms}，插件可判断是否被 max_tokens 截断；默认仍只返回纯文本。
    """
    perms = manifest_permissions(manifest)
    if not perms.get("ai", True):
        raise PermissionError("插件未开启 AI 权限（permissions.ai=false）")
    messages = _normalize_ai_messages(params.get("messages"))
    opts = params.get("options") if isinstance(params.get("options"), dict) else {}
    return_meta = bool(opts.get("return_meta"))
    try:
        timeout = float(opts.get("timeout") or 90.0)
    except (TypeError, ValueError):
        timeout = 90.0
    timeout = max(5.0, timeout)
    if _MAX_AI_TIMEOUT > 0:
        timeout = min(timeout, _MAX_AI_TIMEOUT)

    import deepseek_client as dc
    client = _resolve_ai_client()
    raw_thinking = opts.get("thinking")
    if raw_thinking in (None, ""):
        thinking_mode = "none"
    else:
        thinking_mode = str(raw_thinking).strip().lower()
        valid_modes = getattr(dc, "THINKING_MODES", None) or {}
        if valid_modes and thinking_mode not in valid_modes:
            raise ValueError(f"thinking 参数非法：{thinking_mode}（可选：{'/'.join(valid_modes)}）")
    raw_max = opts.get("max_tokens")
    if raw_max in (None, ""):
        max_tokens = min(int(dc.get_output_budget()), _MAX_AI_OUTPUT_TOKENS)
    else:
        try:
            max_tokens = int(raw_max)
        except (TypeError, ValueError):
            raise ValueError("max_tokens 必须是正整数") from None
        if not 1 <= max_tokens <= _MAX_AI_OUTPUT_TOKENS:
            raise ValueError(f"max_tokens 需在 1-{_MAX_AI_OUTPUT_TOKENS} 之间")
    raw_temp = opts.get("temperature")
    if raw_temp in (None, ""):
        temperature = None
    else:
        try:
            temperature = float(raw_temp)
        except (TypeError, ValueError):
            raise ValueError("temperature 必须是数字") from None
        if not 0.0 <= temperature <= 2.0:
            raise ValueError("temperature 需在 0-2 之间")

    parts = []
    err = {}
    stop_ev = threading.Event()
    res_box = {}
    usage_seen = {}
    started = time.time()

    def _on_usage(u):
        if isinstance(u, dict):
            for k, v in u.items():
                try:
                    usage_seen[k] = int(usage_seen.get(k, 0) or 0) + int(v or 0)
                except (TypeError, ValueError):
                    continue

    stream_enabled = bool(opts.get("stream")) and callable(stream_fn)

    def _on_content(t):
        s = str(t or "")
        if not s:
            return
        parts.append(s)
        if stream_enabled:
            try:
                stream_fn(s)
            except Exception:  # noqa: BLE001 - 流式通知失败不影响最终结果
                pass

    def _run():
        try:
            client.chat(
                messages, thinking=thinking_mode, max_tokens=max_tokens, temperature=temperature,
                tools_enabled=False, stop_event=stop_ev,
                on_content=_on_content,
                on_usage=_on_usage,
                result_out=res_box,
            )
        except Exception as e:  # noqa: BLE001 - 交回宿主调用线程统一转成错误响应
            err["e"] = e

    th = threading.Thread(target=_run, name="plugin-ai-complete", daemon=True)
    th.start()
    th.join(timeout)
    timed_out = th.is_alive()
    if timed_out:
        stop_ev.set()

    def _meta(ok, text, error=""):
        finish_reason = str(res_box.get("finish_reason") or ("timeout" if timed_out else "stop"))
        truncated = bool(res_box.get("truncated")) or finish_reason == "length" or timed_out
        usage = dict(res_box.get("usage") or {}) or dict(usage_seen)
        return {
            "ok": bool(ok), "text": str(text or ""),
            "finish_reason": finish_reason,
            "usage": usage,
            "truncated": bool(truncated),
            "timed_out": bool(timed_out),
            "elapsed_ms": _ai_elapsed_ms(started),
            "error": str(error or "")[:300],
        }

    def _log_meta(meta):
        line = (
            f"[ai] finish_reason={meta.get('finish_reason')} truncated={bool(meta.get('truncated'))} "
            f"timed_out={bool(meta.get('timed_out'))} usage={json.dumps(meta.get('usage') or {}, ensure_ascii=False)} "
            f"max_tokens={max_tokens} elapsed_ms={meta.get('elapsed_ms')}"
        )
        try:
            if callable(log_fn):
                log_fn(line, source="ai")
            else:
                logger.info("插件 AI 调用：%s", line)
        except Exception:  # silent-except: 留痕失败不影响插件调用结果
            pass

    text = "".join(parts).strip()
    if timed_out:
        meta = _meta(False, text, "timeout")
        _log_meta(meta)
        if return_meta:
            return meta
        raise TimeoutError(f"模型调用超时（>{int(timeout)} 秒）")
    if err.get("e") is not None:
        meta = _meta(False, text, f"模型调用失败：{err['e']}")
        _log_meta(meta)
        if return_meta:
            return meta
        raise RuntimeError(f"模型调用失败：{err['e']}")
    if not text:
        meta = _meta(False, "", "模型返回了空内容")
        _log_meta(meta)
        if return_meta:
            return meta
        raise RuntimeError("模型返回了空内容")
    meta = _meta(True, text)
    _log_meta(meta)
    return meta if return_meta else text


def _backup_plugin_data(plugin_id):
    """卸载删除私有数据前自动备份到 data/backups/plugin_data/。"""
    src = plugin_data_dir(plugin_id)
    if not os.path.isdir(src):
        return ""
    dest_root = os.path.join(data_dir(), "backups", "plugin_data")
    os.makedirs(dest_root, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(dest_root, f"{_safe_id(plugin_id)}-{stamp}-{uuid.uuid4().hex[:4]}")
    shutil.copytree(src, dest)
    return dest


class PluginProcess:
    """单个插件子进程：握手、调用、日志、超时/终止、宿主托管服务。"""

    def __init__(self, plugin_id, manifest, plugin_path, data_path):
        self.plugin_id = plugin_id
        self.manifest = manifest
        self.plugin_path = plugin_path
        self.data_path = data_path
        self.proc = None
        self.logs = deque(maxlen=_MAX_LOG_LINES)
        self.last_error = ""
        self.started_at = ""
        self._write_lock = threading.Lock()
        self._lock = threading.RLock()
        self._pending = {}
        self._seq = 0
        self._alive = False
        self._closing = False
        self._ready = threading.Event()
        self._ready_ok = False
        self.ready_info = {}
        self._stdout_thread = None
        self._stderr_thread = None

    def alive(self):
        proc = self.proc
        return bool(self._alive and proc is not None and proc.poll() is None)

    def _log_line(self, text, *, source="stderr"):
        line = str(text or "").rstrip("\r\n")
        if not line:
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        self.logs.append(f"[{stamp}][{source}] {line[:2000]}")

    def _send(self, obj):
        with self._write_lock:
            proc = self.proc
            if proc is None or proc.poll() is not None or proc.stdin is None:
                raise RuntimeError("插件进程未运行")
            proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            proc.stdin.flush()

    def _ensure_config_file(self):
        cfg = get_config(self.plugin_id)
        path = os.path.join(self.data_path, "config.json")
        try:
            os.makedirs(self.data_path, exist_ok=True)
            if not os.path.isfile(path):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
        except OSError as e:
            self._log_line(f"写入配置失败：{e}", source="host")
        return path

    def start(self, timeout=None):
        """启动并等待 ready 握手。返回 (ok, error)。"""
        spec = runtime_spec(self.manifest)
        timeout = float(timeout or spec.get("timeout") or _DEFAULT_TIMEOUT)
        with self._lock:
            if self.alive():
                return True, ""
            entry = os.path.join(self.plugin_path, *spec["entry"].split("/"))
            if not os.path.isfile(entry):
                return False, f"入口文件不存在：{spec['entry']}"
            os.makedirs(self.data_path, exist_ok=True)
            cfg_path = self._ensure_config_file()
            env = os.environ.copy()
            py_path = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = _BASE_DIR + (os.pathsep + py_path if py_path else "")
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUNBUFFERED"] = "1"
            env["WHALETALK_PLUGIN_ID"] = self.plugin_id
            env["WHALETALK_PLUGIN_DIR"] = self.plugin_path
            env["WHALETALK_PLUGIN_DATA_DIR"] = self.data_path
            env["WHALETALK_PLUGIN_CONFIG"] = cfg_path
            env["WHALETALK_PLUGIN_PROTOCOL"] = RPC_PROTOCOL
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--plugin-worker", entry]
            else:
                cmd = [sys.executable, "-u", entry]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                self.proc = subprocess.Popen(
                    cmd, cwd=self.plugin_path, env=env,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=creationflags,
                )
            except OSError as e:
                self.last_error = f"启动插件进程失败：{e}"
                return False, self.last_error
            self._alive = True
            self._closing = False
            self.last_error = ""
            self.started_at = datetime.now().isoformat(timespec="seconds")
            self._ready.clear()
            self._ready_ok = False
            self.ready_info = {}
            with self._lock:
                self._pending.clear()
            self._stdout_thread = threading.Thread(
                target=self._read_stdout, name=f"plugin-out-{self.plugin_id}", daemon=True)
            self._stderr_thread = threading.Thread(
                target=self._read_stderr, name=f"plugin-err-{self.plugin_id}", daemon=True)
            self._stdout_thread.start()
            self._stderr_thread.start()
        self._ready.wait(timeout)
        if not self._ready_ok or not self.alive():
            self.last_error = self.last_error or (
                "插件进程提前退出（检查入口是否调用 plugin.run()、依赖是否齐全）")
            self.stop()
            return False, self.last_error
        return True, ""

    def _read_stdout(self):
        proc = self.proc
        try:
            for raw in iter(proc.stdout.readline, ""):
                line = str(raw or "").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    self._log_line(f"[非协议输出] {line}", source="protocol")
                    continue
                if isinstance(msg, dict):
                    self._handle_message(msg)
        except Exception as e:  # noqa: BLE001
            self._log_line(f"读取插件输出失败：{e}", source="host")
        finally:
            self._on_exit()

    def _read_stderr(self):
        proc = self.proc
        try:
            for raw in iter(proc.stderr.readline, ""):
                self._log_line(raw, source="stderr")
        except Exception as e:  # noqa: BLE001
            self._log_line(f"读取插件错误输出失败：{e}", source="host")

    def _handle_message(self, msg):
        method = str(msg.get("method") or "")
        if method == "ready":
            self.ready_info = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            self._ready_ok = True
            self._ready.set()
            return
        if method == "log":
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            self._log_line(str(params.get("message") or ""), source=str(params.get("level") or "log"))
            return
        if "id" in msg and method:
            # 插件反向调用宿主托管服务
            threading.Thread(
                target=self._handle_host_request, args=(msg,),
                name=f"plugin-hostcall-{self.plugin_id}", daemon=True).start()
            return
        if "id" in msg:
            with self._lock:
                entry = self._pending.pop(str(msg.get("id")), None)
            if entry is not None:
                event, box = entry
                box["resp"] = msg
                event.set()
            return
        self._log_line(f"[未知消息] {str(msg)[:200]}", source="protocol")

    def _handle_host_request(self, msg):
        rid = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        try:
            if method in ("host.call_tool", "host.tool.call"):
                name = str(params.get("name") or "").strip()
                args = params.get("args") if isinstance(params.get("args"), dict) else {}
                allowed = manifest_permissions(self.manifest)["tools"]
                if "*" not in allowed and "all" not in allowed and name not in allowed:
                    raise PermissionError(
                        f"未声明 tools 权限：{name}"
                        f"（在 permissions.tools 中加入 \"{name}\" 或 \"*\"）"
                    )
                import deepseek_client as dc
                fn = (dc.TOOL_CALL_MAP or {}).get(name)
                if not callable(fn):
                    raise RuntimeError(f"工具不存在或不可调用：{name}")
                result = fn(**args)
                self._send({"jsonrpc": "2.0", "id": rid, "ok": True,
                            "result": result if isinstance(result, str) else json.dumps(
                                result, ensure_ascii=False, default=str)})
            elif method in ("host.tools.list", "host.capabilities.list"):
                result = (_host_tools_payload(params) if method == "host.tools.list"
                          else _host_capabilities_payload(params))
                self._send({"jsonrpc": "2.0", "id": rid, "ok": True, "result": result})
            elif method == "host.info":
                self._send({"jsonrpc": "2.0", "id": rid, "ok": True, "result": _host_info_payload()})
            elif method == "host.config.get":
                self._send({"jsonrpc": "2.0", "id": rid, "ok": True, "result": _host_config_payload()})
            elif method == "host.plugin.invoke":
                target = str(params.get("plugin_id") or "").strip()
                act = params.get("action")
                call_args = params.get("args") if isinstance(params.get("args"), dict) else {}
                if not target:
                    raise ValueError("host.plugin.invoke 缺少 plugin_id")
                res = invoke(target, act, call_args, trigger="plugin")
                if not res.get("ok"):
                    raise RuntimeError(str(res.get("error") or f"调用插件 {target} 失败"))
                self._send({"jsonrpc": "2.0", "id": rid, "ok": True, "result": {
                    "ok": True, "plugin_id": target, "action": res.get("action"),
                    "result": res.get("result", ""), "duration_ms": res.get("duration_ms", 0),
                }})
            elif method == "host.secret":
                name = str(params.get("name") or "").strip()
                allowed = manifest_permissions(self.manifest)["secrets"]
                if name not in allowed:
                    raise PermissionError(f"未声明 secrets 权限：{name}")
                import deepseek_client as dc
                secrets_map = dc._load_secrets()
                if not isinstance(secrets_map, dict) or name not in secrets_map:
                    raise KeyError(f"密钥不存在：{name}")
                self._send({"jsonrpc": "2.0", "id": rid, "ok": True,
                            "result": str(secrets_map.get(name) or "")})
            elif method == "host.ai.complete":
                def _stream(text, _rid=rid):
                    try:
                        self._send({"jsonrpc": "2.0", "method": "host.stream", "id": _rid,
                                    "params": {"text": str(text or "")}})
                    except Exception:  # noqa: BLE001 - worker 已退出时忽略流式通知
                        pass

                result = _plugin_ai_complete(self.manifest, params, log_fn=self._log_line, stream_fn=_stream)
                self._send({"jsonrpc": "2.0", "id": rid, "ok": True, "result": result})
            elif method == "host.ai.budget":
                result = _plugin_ai_budget(params)
                self._send({"jsonrpc": "2.0", "id": rid, "ok": True, "result": result})
            else:
                raise ValueError(f"未知宿主方法：{method}")
        except Exception as e:  # noqa: BLE001
            try:
                self._send({"jsonrpc": "2.0", "id": rid, "ok": False, "error": str(e)})
            except Exception:  # noqa: BLE001 - 回写失败说明进程已退出
                self._log_line(f"回写宿主响应失败：{e}", source="host")

    def _resolve_pending(self, error):
        with self._lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for event, box in pending:
            box["resp"] = {"ok": False, "error": error}
            event.set()

    def _on_exit(self):
        proc = self.proc
        closing = self._closing
        with self._lock:
            self._alive = False
            self._ready.set()  # 提前退出时必须唤醒正在等待 ready 的 start()
        if not closing:
            code = proc.poll() if proc is not None else None
            tail = self.logs[-1] if self.logs else ""
            err = f"插件进程已退出（code={code}）"
            if tail:
                err += f"：{tail}"
            self.last_error = err
            self._resolve_pending(err)
        else:
            self._resolve_pending("插件已停止")

    def call(self, action, args=None, *, trigger="api", timeout=None):
        """调用插件动作，返回 {ok, result?, error?}。"""
        timeout = float(timeout or runtime_spec(self.manifest).get("timeout") or _DEFAULT_TIMEOUT)
        if not self.alive():
            return {"ok": False, "error": self.last_error or "插件进程未运行"}
        with self._lock:
            self._seq += 1
            rid = f"h-{self._seq}"
            event = threading.Event()
            box = {}
            self._pending[rid] = (event, box)
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": "call",
                        "params": {"action": str(action), "args": args if isinstance(args, dict) else {},
                                   "trigger": str(trigger or "api")}})
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self._pending.pop(rid, None)
            return {"ok": False, "error": f"发送调用失败：{e}"}
        if not event.wait(timeout):
            with self._lock:
                self._pending.pop(rid, None)
            err = f"调用超时（>{timeout:.0f}s）"
            self.last_error = err
            return {"ok": False, "error": err, "timeout": True}
        resp = box.get("resp") or {"ok": False, "error": "插件未返回结果"}
        if not isinstance(resp, dict):
            return {"ok": False, "error": "插件返回格式非法"}
        if not resp.get("ok", False):
            return {"ok": False, "error": str(resp.get("error") or "插件执行失败")}
        result = resp.get("result")
        if result is not None and not isinstance(result, str):
            try:
                result = json.dumps(result, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                result = str(result)
        if _MAX_RESULT_CHARS > 0 and isinstance(result, str) and len(result) > _MAX_RESULT_CHARS:
            result = result[:_MAX_RESULT_CHARS] + f"\n…（已截断，原长 {len(result)} 字符）"
        return {"ok": True, "result": result if result is not None else ""}

    def stop(self, timeout=3.0):
        with self._lock:
            proc = self.proc
            if proc is None:
                self._alive = False
                return
            self._closing = True
            if proc.poll() is None:
                try:
                    self._send({"jsonrpc": "2.0", "id": "shutdown", "method": "shutdown", "params": {}})
                except Exception:  # silent-except: 进程可能已退出，继续执行后续清理
                    pass
        try:
            proc.wait(timeout=min(2.0, timeout))
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:  # noqa: BLE001 - 强制终止兜底
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:  # silent-except: 已无法回收时交给系统回收
                    pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:  # silent-except: 关闭管道失败不影响状态复位
                pass
        with self._lock:
            if self.proc is proc:
                self.proc = None
                self._alive = False
        self._resolve_pending("插件已停止")


# ── 配置 / 权限贡献 ───────────────────────────────────────────────────────

def _config_defaults(manifest):
    schema = manifest.get("config_schema") if isinstance(manifest.get("config_schema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    out = {}
    for key, meta in props.items():
        if isinstance(meta, dict) and "default" in meta:
            out[str(key)] = copy.deepcopy(meta.get("default"))
    return out


def get_config(plugin_id):
    pid = _safe_id(plugin_id)
    path = plugin_dir(pid)
    if not os.path.isdir(path):
        return {}
    manifest = _read_manifest(path)
    cfg = _config_defaults(manifest)
    cfg_path = os.path.join(plugin_data_dir(pid), "config.json")
    try:
        with open(cfg_path, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            cfg.update(saved)
    except (OSError, ValueError):  # silent-except: 配置文件缺失/损坏时使用 schema 默认值
        pass
    return cfg


def _config_version(manifest):
    try:
        return max(0, int((manifest or {}).get("config_version") or 0))
    except (TypeError, ValueError, AttributeError):
        return 0


def _schema_props(manifest):
    schema = manifest.get("config_schema") if isinstance((manifest or {}).get("config_schema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    return props if isinstance(props, dict) else {}


def _clamp_config_value(value, meta):
    """按 schema 的 minimum/maximum 钳值。返回 (新值, 是否改动, 原因)。"""
    if not isinstance(meta, dict):
        return value, False, ""
    typ = str(meta.get("type") or meta.get("type", "")).lower()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value, False, ""
    if typ not in ("integer", "number", ""):
        return value, False, ""
    lo = meta.get("minimum", meta.get("min"))
    hi = meta.get("maximum", meta.get("max"))
    new_val, changed, reason = value, False, ""
    if lo is not None:
        try:
            lo_v = float(lo)
            if float(value) < lo_v:
                new_val = int(lo_v) if typ == "integer" or isinstance(lo, int) else lo_v
                changed, reason = True, f"低于下限 {lo}：{value} → {new_val}"
        # silent-except: schema 的 minimum 不是数字时忽略该边界，不阻断其他迁移
        except (TypeError, ValueError):
            pass
    if hi is not None:
        try:
            hi_v = float(hi)
            if float(new_val) > hi_v:
                new_val = int(hi_v) if typ == "integer" or isinstance(hi, int) else hi_v
                changed, reason = True, f"超过上限 {hi}：{value} → {new_val}"
        # silent-except: schema 的 maximum 不是数字时忽略该边界，不阻断其他迁移
        except (TypeError, ValueError):
            pass
    return new_val, changed, reason


def _read_saved_config(plugin_id):
    cfg_path = os.path.join(plugin_data_dir(plugin_id), "config.json")
    try:
        with open(cfg_path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):  # silent-except: 配置缺失/损坏时按无旧值处理
        return None


def _write_saved_config(plugin_id, cfg):
    cfg_path = os.path.join(plugin_data_dir(plugin_id), "config.json")
    try:
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        import persistence
        return bool(persistence.atomic_json_write(cfg_path, cfg, compact=True))
    except Exception as e:  # noqa: BLE001
        logger.warning("写入插件迁移配置失败 %s：%s", plugin_id, e)
        return False


def _migrate_config_locked(plugin_id, manifest, *, source="reload"):
    """按新 manifest 的 config_schema 迁移已保存配置（越界 clamp），写回并记 migration_log。

    返回 {"changes": [...], "config": {...}, "version": int}。
    调用方需持有 _LOCK。
    """
    version = _config_version(manifest)
    props = _schema_props(manifest)
    saved = _read_saved_config(plugin_id)
    changes = []
    migrated = dict(saved) if isinstance(saved, dict) else {}
    if isinstance(saved, dict):
        for key, val in list(saved.items()):
            meta = props.get(key)
            if not isinstance(meta, dict):
                continue
            new_val, changed, reason = _clamp_config_value(val, meta)
            if changed:
                migrated[key] = new_val
                changes.append({
                    "key": key, "from": val, "to": new_val, "reason": reason,
                    "config_version": version, "source": source,
                    "at": datetime.now().isoformat(timespec="seconds"),
                })
        if changes:
            _write_saved_config(plugin_id, migrated)
    state = _load_state()
    entry = dict(state.get(plugin_id) or {}) if isinstance(state.get(plugin_id), dict) else {}
    old_version = entry.get("config_version")
    need_state = bool(changes) or old_version != version
    if need_state:
        if changes:
            log = list(entry.get("migration_log") or [])
            log.extend(changes)
            entry["migration_log"] = log[-50:]
        entry["config_version"] = version
        state[plugin_id] = entry
        _save_state(state)
    return {"changes": changes, "config": get_config(plugin_id), "version": version}


def _known_actions(plugin_id, proc=None):
    """插件已注册动作清单（优先运行中进程的 ready 上报，其次 state 中的上次上报）。"""
    proc = proc if proc is not None else _RUNTIMES.get(plugin_id)
    proc_alive = bool(proc is not None and getattr(proc, "alive", lambda: False)())
    if proc_alive and isinstance(getattr(proc, "ready_info", None), dict):
        acts = proc.ready_info.get("actions")
        if isinstance(acts, list) and acts:
            return [str(a) for a in acts if str(a or "").strip()]
    try:
        entry = _load_state().get(plugin_id)
        if isinstance(entry, dict) and isinstance(entry.get("last_actions"), list):
            return [str(a) for a in entry["last_actions"] if str(a or "").strip()]
    # silent-except: 状态读取失败不影响插件信息展示，返回空 action 清单
    except Exception:
        pass
    return []


def _actions_info(plugin_id, proc=None):
    """返回 [{name, description, params}] 动作清单（供 plugin_info / 报错提示使用）。"""
    proc = proc if proc is not None else _RUNTIMES.get(plugin_id)
    names = _known_actions(plugin_id, proc)
    meta = {}
    proc_alive = bool(proc is not None and getattr(proc, "alive", lambda: False)())
    if proc_alive and isinstance(getattr(proc, "ready_info", None), dict):
        raw = proc.ready_info.get("action_meta")
        if isinstance(raw, dict):
            meta = raw
    if not meta:
        try:
            entry = _load_state().get(plugin_id)
            if isinstance(entry, dict) and isinstance(entry.get("last_action_meta"), dict):
                meta = entry["last_action_meta"]
        except Exception:  # noqa: BLE001
            meta = {}
    out = []
    for name in names:
        m = meta.get(name) if isinstance(meta, dict) else None
        m = m if isinstance(m, dict) else {}
        out.append({
            "name": name,
            "description": str(m.get("description") or "")[:200],
            "params": list(m.get("params") or [])[:20] if isinstance(m.get("params"), list) else [],
        })
    return out


def _check_config_value(value, schema):
    typ = str((schema or {}).get("type") or "").lower()
    if typ == "boolean":
        return isinstance(value, bool)
    if typ == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if typ == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if typ == "string":
        return isinstance(value, str)
    if typ == "array":
        return isinstance(value, list)
    if typ == "object":
        return isinstance(value, dict)
    return True


def set_config(plugin_id, values):
    pid = _safe_id(plugin_id)
    p = plugin_dir(pid)
    if not os.path.isdir(p):
        return {"ok": False, "error": f"插件不存在：{pid}"}
    manifest = _read_manifest(p)
    schema = manifest.get("config_schema") if isinstance(manifest.get("config_schema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    if not isinstance(values, dict):
        return {"ok": False, "error": "config 必须是对象"}
    current = get_config(pid)
    next_cfg = dict(current)
    for key, value in values.items():
        if props and key not in props:
            return {"ok": False, "error": f"未知配置项：{key}"}
        if key in props and not _check_config_value(value, props[key]):
            return {"ok": False, "error": f"配置项 {key} 类型不符"}
        next_cfg[key] = value
    cfg_path = os.path.join(plugin_data_dir(pid), "config.json")
    try:
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        import persistence
        if not persistence.atomic_json_write(cfg_path, next_cfg, compact=True):
            return {"ok": False, "error": "配置写入失败"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"配置写入失败：{e}"}
    # 运行中插件重启以应用新配置（能力包/无进程插件无需）
    if _is_enabled(pid) and runtime_spec(manifest)["mode"] in ("worker", "oneshot"):
        with _LOCK:
            _stop_runtime_locked(pid)
            if runtime_spec(manifest)["mode"] == "worker":
                _start_worker_locked(pid, manifest, p)
    return {"ok": True, "config": get_config(pid), "plugin": plugin_info(pid)}


def _activate_locked(plugin_id, manifest, path):
    """启用插件：注册工具贡献 + 启动进程（worker）。调用方需持有 _LOCK。"""
    errors, warnings = [], []
    caps = _prepare_capabilities(plugin_id, manifest)
    if caps:
        try:
            import capability
            res = capability.register_manifest({
                "api": capability.API_VERSION,
                "meta": {
                    "name": str(manifest.get("name") or plugin_id),
                    "version": str(manifest.get("version") or "0.0.0"),
                    "author": str(manifest.get("author") or ""),
                    "description": str(manifest.get("description") or ""),
                    "source_plugin": plugin_id,
                },
                "capabilities": caps,
            }, base_dir=path, plugin_id=f"plugin:{plugin_id}")
            if res.get("ok"):
                _CONTRIB[plugin_id] = list(res.get("tools") or [])
            else:
                errors.extend(res.get("errors") or ["能力工具注册失败"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"能力工具注册异常：{e}")
    if errors:
        return {"ok": False, "errors": errors}
    spec = runtime_spec(manifest)
    if spec["mode"] == "worker":
        ok, err = _start_worker_locked(plugin_id, manifest, path)
        if not ok:
            errors.append(err)
            _stop_runtime_locked(plugin_id)
            if plugin_id in _CONTRIB:
                try:
                    import capability
                    capability.unregister_plugin(f"plugin:{plugin_id}", reason="plugin_start_failed", force=True)
                except Exception as e:  # noqa: BLE001
                    logger.warning("插件启动失败后注销工具贡献失败 %s：%s", plugin_id, e)
                _CONTRIB.pop(plugin_id, None)
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def _record_worker_capabilities_locked(plugin_id, proc):
    """worker ready 上报后把 actions/action_meta 落到 state，停止后 plugin_info 仍可展示。"""
    try:
        info = getattr(proc, "ready_info", None)
        if not isinstance(info, dict):
            return
        acts = [str(a) for a in (info.get("actions") or []) if str(a or "").strip()]
        meta = info.get("action_meta") if isinstance(info.get("action_meta"), dict) else {}
        state = _load_state()
        entry = dict(state.get(plugin_id) or {}) if isinstance(state.get(plugin_id), dict) else {}
        entry["last_actions"] = acts
        entry["last_action_meta"] = meta
        state[plugin_id] = entry
        _save_state(state)
    except Exception as e:  # noqa: BLE001 - 能力上报失败不影响启动
        logger.debug("记录插件动作清单失败 %s：%s", plugin_id, e)


def _start_worker_locked(plugin_id, manifest, path):
    existing = _RUNTIMES.get(plugin_id)
    if existing is not None and existing.alive():
        return True, ""
    proc = existing or PluginProcess(plugin_id, manifest, path, plugin_data_dir(plugin_id))
    _RUNTIMES[plugin_id] = proc
    ok, err = proc.start()
    if not ok:
        return False, err
    _record_worker_capabilities_locked(plugin_id, proc)
    return True, ""


def _stop_runtime_locked(plugin_id):
    proc = _RUNTIMES.get(plugin_id)
    if proc is not None:
        proc.stop()


def _deactivate_locked(plugin_id, *, keep_state=False):
    """停用插件：停进程、注销工具贡献。keep_state 用于安装升级/卸载前清理。"""
    _stop_runtime_locked(plugin_id)
    if plugin_id in _CONTRIB:
        try:
            import capability
            capability.unregister_plugin(f"plugin:{plugin_id}", reason="plugin_disabled", force=True)
        except Exception as e:  # noqa: BLE001
            logger.warning("注销插件工具贡献失败 %s：%s", plugin_id, e)
        _CONTRIB.pop(plugin_id, None)
    if not keep_state:
        _RUNTIMES.pop(plugin_id, None)


def _load_manifest_for(plugin_id):
    pid = _safe_id(plugin_id)
    p = plugin_dir(pid)
    if not os.path.isdir(p):
        raise FileNotFoundError(f"插件不存在：{pid}")
    manifest = _read_manifest(p)
    ok, errs = validate_manifest(manifest)
    if not ok:
        raise ValueError("插件 manifest 无效：" + "；".join(errs))
    return pid, manifest, p


# ── 调用 / 触发 / 生命周期 ────────────────────────────────────────────────

def _resolve_action(manifest, action):
    act = str(action or "").strip()
    triggers = manifest_triggers(manifest)
    if act:
        for t in triggers:
            if t.get("command") == act.lower() and t.get("type") == "command":
                return str(t.get("action") or act)
            if t.get("id") == act and t.get("type") in ("schedule", "webhook"):
                return str(t.get("action") or act)
        return act
    for t in triggers:
        if t.get("action"):
            return str(t.get("action"))
    if _capabilities_of(manifest):
        cap = _capabilities_of(manifest)[0]
        ex = cap.get("exec") if isinstance(cap.get("exec"), dict) else {}
        return str(ex.get("action") or cap.get("name") or "")
    return ""


def _record_recent(plugin_id, record):
    dq = _RECENT.setdefault(plugin_id, deque(maxlen=_MAX_RECENT))
    dq.appendleft(record)


def invoke(plugin_id, action=None, args=None, *, trigger="api", timeout=None):
    """调用插件动作（同步）。返回 {ok, plugin_id, action, result?, error?, duration_ms}。"""
    t0 = time.time()
    action_in = action
    try:
        pid = _safe_id(plugin_id)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    with _LOCK:
        try:
            pid, manifest, p = _load_manifest_for(pid)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "plugin_id": pid, "error": str(e)}
        if not _is_enabled(pid):
            return {"ok": False, "plugin_id": pid, "error": "插件已停用"}
        spec = runtime_spec(manifest)
        if spec["mode"] == "none":
            return {"ok": False, "plugin_id": pid, "error": "该插件没有可执行运行时（仅声明/工具贡献）"}
        act = _resolve_action(manifest, action_in)
        if not _ACTION_RE.match(act):
            return {"ok": False, "plugin_id": pid, "error": "缺少合法 action 或第一个触发器未声明动作"}
        call_args = dict(args) if isinstance(args, dict) else {}
        wait_s = float(timeout or spec.get("timeout") or _DEFAULT_TIMEOUT)
        proc = None
        oneshot = spec["mode"] == "oneshot"
        if oneshot:
            proc = PluginProcess(pid, manifest, p, plugin_data_dir(pid))
            ok, err = proc.start(timeout=wait_s)
            if not ok:
                _record_recent(pid, {"at": datetime.now().isoformat(timespec="seconds"), "action": act,
                                     "trigger": str(trigger), "ok": False, "error": err[:300], "duration_ms": 0})
                return {"ok": False, "plugin_id": pid, "action": act, "error": err}
        else:
            proc = _RUNTIMES.get(pid)
            if proc is None or not proc.alive():
                ok, err = _start_worker_locked(pid, manifest, p)
                proc = _RUNTIMES.get(pid)
                if not ok or proc is None:
                    _record_recent(pid, {"at": datetime.now().isoformat(timespec="seconds"), "action": act,
                                         "trigger": str(trigger), "ok": False, "error": err[:300], "duration_ms": 0})
                    return {"ok": False, "plugin_id": pid, "action": act, "error": err}
    avail_actions = _known_actions(pid, proc)
    if avail_actions and act not in avail_actions:
        err = f"插件 {pid} 未注册动作：{act}；可用 action：{', '.join(avail_actions)}"
        _record_recent(pid, {
            "at": datetime.now().isoformat(timespec="seconds"), "action": act,
            "trigger": str(trigger or "api"), "ok": False, "error": err[:300], "duration_ms": round((time.time() - t0) * 1000.0, 1),
        })
        if oneshot:
            try:
                proc.stop()
            # silent-except: 未知 action 的 oneshot 清理失败不覆盖真实错误
            except Exception:
                pass
        return {"ok": False, "plugin_id": pid, "action": act, "error": err,
                "available_actions": avail_actions}
    try:
        res = proc.call(act, call_args, trigger=trigger, timeout=wait_s)
    finally:
        if oneshot:
            proc.stop()
    dur = round((time.time() - t0) * 1000.0, 1)
    out = {"ok": bool(res.get("ok")), "plugin_id": pid, "action": act,
           "duration_ms": dur, "result": res.get("result", "") if res.get("ok") else "",
           "trigger": str(trigger or "api")}
    if not res.get("ok"):
        err = str(res.get("error") or "插件执行失败")
        if "未注册动作" in err and avail_actions and "可用 action" not in err:
            err += f"；可用 action：{', '.join(avail_actions)}"
        out["error"] = err
        if avail_actions:
            out["available_actions"] = avail_actions
    _record_recent(pid, {
        "at": datetime.now().isoformat(timespec="seconds"),
        "action": act, "trigger": str(trigger or "api"), "ok": bool(res.get("ok")),
        "duration_ms": dur,
        "error": str(out.get("error") or "")[:300],
        "result_preview": str(out.get("result") or "")[:200],
    })
    return out


def handle_webhook(plugin_id, trigger_key, payload):
    try:
        pid = _safe_id(plugin_id)
        _pid, manifest, _p = _load_manifest_for(pid)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    key = unquote(str(trigger_key or "")).strip().strip("/")
    trigger = None
    for t in manifest_triggers(manifest):
        if t.get("type") != "webhook":
            continue
        if key in (str(t.get("id") or ""), str(t.get("path") or "")):
            trigger = t
            break
    if trigger is None:
        return {"ok": False, "error": f"未找到 Webhook 触发器：{key}"}
    args = {"payload": payload if isinstance(payload, (dict, list)) else {"value": payload}}
    return invoke(pid, trigger.get("action") or trigger.get("id"), args, trigger="webhook")


def tick(now=None, *, run_async=True):
    """调度巡检：按 cron 触发到点的插件动作（同一分钟同一触发器只触发一次）。"""
    try:
        import shared
    except Exception:  # noqa: BLE001 - 调度依赖不可用时跳过本轮
        return []
    now = now or datetime.now()
    minute_key = now.strftime("%Y%m%d%H%M")
    fired = []
    with _LOCK:
        root = plugins_root()
        if not os.path.isdir(root):
            return []
        ids = [d for d in sorted(os.listdir(root)) if _ID_RE.match(d) and os.path.isdir(os.path.join(root, d))]
        for pid in ids:
            if not _is_enabled(pid):
                continue
            try:
                manifest = _read_manifest(os.path.join(root, pid))
            except (OSError, ValueError):
                continue
            if runtime_spec(manifest)["mode"] == "none":
                continue
            for t in manifest_triggers(manifest):
                if t.get("type") != "schedule":
                    continue
                if not shared.cron_match(str(t.get("cron") or ""), now):
                    continue
                key = (pid, str(t.get("id")), minute_key)
                if _LAST_FIRE.get(key):
                    continue
                _LAST_FIRE[key] = True
                action = str(t.get("action") or t.get("id"))
                fired.append((pid, action, t))
    for pid, action, t in fired:
        args = {"scheduled_at": now.isoformat(timespec="seconds"), "trigger_id": t.get("id")}
        if run_async:
            threading.Thread(target=invoke, args=(pid, action, args),
                             kwargs={"trigger": "schedule"}, daemon=True,
                             name=f"plugin-sched-{pid}").start()
        else:
            invoke(pid, action, args, trigger="schedule")
    # 限制内存中的触发去重表
    if len(_LAST_FIRE) > 2000:
        cutoff = (now.timestamp() - 3600)
        for k in list(_LAST_FIRE):
            try:
                dt = datetime.strptime(k[2], "%Y%m%d%H%M")
                if dt.timestamp() < cutoff:
                    _LAST_FIRE.pop(k, None)
            except (ValueError, IndexError):
                _LAST_FIRE.pop(k, None)
    return [{"plugin_id": p, "action": a, "trigger_id": t.get("id")} for p, a, t in fired]


def _scheduler_loop():
    while not _SCHED_STOP.is_set():
        try:
            tick()
        except Exception:  # noqa: BLE001 - 单个调度周期异常不得终止调度线程
            logger.exception("插件定时调度周期异常")
        _SCHED_STOP.wait(15.0)


def start_scheduler():
    global _SCHED_THREAD
    with _LOCK:
        if _SCHED_THREAD is not None and _SCHED_THREAD.is_alive():
            return
        _SCHED_STOP.clear()
        _SCHED_THREAD = threading.Thread(target=_scheduler_loop, daemon=True, name="plugin-scheduler")
        _SCHED_THREAD.start()


def stop_scheduler():
    global _SCHED_THREAD
    _SCHED_STOP.set()
    th = _SCHED_THREAD
    if th is not None and th.is_alive():
        try:
            th.join(timeout=2.0)
        except Exception:  # silent-except: 关闭时尽力等待，不阻塞退出
            pass
    _SCHED_THREAD = None


# ── 启停 / 插拔 / 列表 ────────────────────────────────────────────────────

def sync_bundled_plugins():
    """把仓库自带的 bundled_plugins/<id>/ 同步到 data/plugins（保留配置/启停状态）。

    - 文件指纹一致：只校正 state（标记 bundled=True、origin 指向内置源），不重启 worker；
    - 文件有变化/首次安装：走标准 install_directory 覆盖升级（保留 plugin_data 配置）；
    - 自带插件在 data/plugins 被删会在此处自动恢复，用户不可卸载只能停用。
    """
    root = bundled_plugins_root()
    out = {
        "ok": True, "root": root, "installed": [], "updated": [],
        "unchanged": [], "errors": [],
    }
    if not root or not os.path.isdir(root):
        return out
    os.makedirs(plugins_root(), exist_ok=True)
    for name in sorted(os.listdir(root)):
        if not _ID_RE.match(name):
            continue
        src = os.path.join(root, name)
        if not os.path.isdir(src) or name.startswith("."):
            continue
        ok, errs, manifest = validate_plugin_dir(src)
        if not ok:
            msg = f"{name}: {'；'.join(errs)}"
            out["errors"].append(msg)
            out["ok"] = False
            continue
        pid = str(manifest.get("id") or "").strip()
        if pid != name:
            msg = f"{name}: 目录名与 manifest.id（{pid}）不一致"
            out["errors"].append(msg)
            out["ok"] = False
            continue
        target = plugin_dir(pid)
        existed = os.path.isdir(target)
        src_sig = _dir_fingerprint(src)
        dst_sig = _dir_fingerprint(target) if existed else ""
        if existed and src_sig and src_sig == dst_sig:
            state = _load_state()
            entry = dict(state.get(pid) if isinstance(state.get(pid), dict) else {})
            src_abs = os.path.abspath(src)[:500]
            if (not entry.get("bundled")
                    or os.path.abspath(str(entry.get("origin") or "")) != os.path.abspath(src)):
                entry.update({
                    "enabled": bool(entry.get("enabled", True)),
                    "installed_at": entry.get("installed_at") or datetime.now().isoformat(timespec="seconds"),
                    "updated_at": entry.get("updated_at") or datetime.now().isoformat(timespec="seconds"),
                    "source": "bundled",
                    "origin": src_abs,
                    "bundled": True,
                })
                state[pid] = entry
                _save_state(state)
            out["unchanged"].append(pid)
            continue
        state = _load_state()
        entry = state.get(pid) if isinstance(state.get(pid), dict) else {}
        enabled = bool(entry.get("enabled", True)) if existed else True
        res = install_directory(src, overwrite=True, enable=enabled, source="bundled", origin=src)
        if not res.get("ok"):
            out["ok"] = False
            out["errors"].append(f"{pid}: {res.get('error') or '同步失败'}")
            continue
        (out["updated"] if existed else out["installed"]).append(pid)
    return out


def load_all():
    """扫描已安装插件：为启用的插件注册贡献（不启动进程，启动由 start_workers 完成）。"""
    os.makedirs(plugins_root(), exist_ok=True)
    bundled_summary = {"ok": True, "installed": [], "updated": [], "unchanged": [], "errors": []}
    try:
        bundled_summary = sync_bundled_plugins()
    except Exception as e:  # noqa: BLE001 - 自带插件同步失败不阻塞其它插件
        logger.warning("同步自带插件失败：%s", e)
        bundled_summary = {"ok": False, "errors": [str(e)]}
    loaded, errors = 0, []
    with _LOCK:
        for name in sorted(os.listdir(plugins_root())):
            if not _ID_RE.match(name):
                continue
            p = os.path.join(plugins_root(), name)
            if not os.path.isdir(p) or name.startswith("."):
                continue
            ok, errs, manifest = validate_plugin_dir(p)
            if not ok:
                errors.append(f"{name}: {'；'.join(errs)}")
                continue
            loaded += 1
            if not _is_enabled(name):
                continue
            if name in _CONTRIB or (name in _RUNTIMES and _RUNTIMES[name].alive()):
                continue
            res = _activate_locked(name, manifest, p)
            if not res.get("ok"):
                errors.extend(f"{name}: {e}" for e in res.get("errors") or [])
    return {"ok": not errors, "loaded": loaded, "errors": errors,
            "plugins": len(list_installed()), "bundled": bundled_summary}


def start_workers():
    """启动所有已启用且 runtime.mode=worker 的插件（可放入后台线程）。"""
    started = []
    with _LOCK:
        for info in list_installed():
            pid = info["id"]
            if not info.get("enabled"):
                continue
            try:
                _pid, manifest, p = _load_manifest_for(pid)
            except Exception:  # noqa: BLE001 - 损坏插件跳过，不影响其它插件
                continue
            if runtime_spec(manifest)["mode"] != "worker":
                continue
            ok, err = _start_worker_locked(pid, manifest, p)
            if ok:
                started.append(pid)
            else:
                logger.warning("插件 %s 启动失败（可降级）：%s", pid, err)
    return started


def start_all():
    summary = load_all()
    started = start_workers()
    start_scheduler()
    return {**summary, "started": started}


def stop_all():
    """停止调度线程与全部插件进程（api_server.stop_server / 测试清理调用）。"""
    stop_scheduler()
    with _LOCK:
        for pid in list(_RUNTIMES):
            try:
                _stop_runtime_locked(pid)
            except Exception:  # noqa: BLE001 - 停止单个插件失败不阻塞整体退出
                logger.warning("停止插件进程失败：%s", pid, exc_info=True)
        _RUNTIMES.clear()


def reset_for_tests():
    """测试隔离：停进程/调度、注销工具贡献、清空内存状态（不动数据目录文件）。"""
    stop_all()
    with _LOCK:
        for pid in list(_CONTRIB):
            _deactivate_locked(pid)
        _CONTRIB.clear()
        _RECENT.clear()
        _LAST_FIRE.clear()
        _RUNTIMES.clear()


def enable_plugin(plugin_id):
    pid = _safe_id(plugin_id)
    with _LOCK:
        try:
            pid, manifest, p = _load_manifest_for(pid)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}
        _set_enabled(pid, True)
        if pid in _CONTRIB or (pid in _RUNTIMES and _RUNTIMES[pid].alive()):
            res = {"ok": True}
        else:
            res = _activate_locked(pid, manifest, p)
        if not res.get("ok"):
            _set_enabled(pid, False)
            _deactivate_locked(pid, keep_state=True)
            return {"ok": False, "error": "；".join(res.get("errors") or ["启用失败"]),
                    "errors": res.get("errors") or []}
        return {"ok": True, "plugin": plugin_info(pid)}


def disable_plugin(plugin_id):
    pid = _safe_id(plugin_id)
    with _LOCK:
        if not os.path.isdir(plugin_dir(pid)):
            return {"ok": False, "error": f"插件不存在：{pid}"}
        _set_enabled(pid, False)
        _deactivate_locked(pid)
        return {"ok": True, "plugin": plugin_info(pid)}


def set_plugin_pinned(plugin_id, pinned=True):
    """固定/取消固定带界面的插件到左侧栏（持久化在 plugins_state.json，随插件升级/停用保留）。"""
    pid = _safe_id(plugin_id)
    with _LOCK:
        p = plugin_dir(pid)
        if not os.path.isdir(p):
            return {"ok": False, "error": f"插件不存在：{pid}"}
        try:
            manifest = _read_manifest(p)
        except (OSError, ValueError) as e:
            return {"ok": False, "error": f"plugin.json 读取失败：{e}"}
        ui = manifest.get("ui") if isinstance(manifest.get("ui"), dict) else {}
        if not (str(ui.get("entry") or "").strip() or str(ui.get("url") or "").strip()):
            return {"ok": False, "error": "该插件没有界面，无法固定到侧栏"}
        state = _load_state()
        entry = dict(state.get(pid) or {}) if isinstance(state.get(pid), dict) else {}
        if pinned:
            entry["pinned"] = True
            entry["pinned_at"] = time.time()
        else:
            entry.pop("pinned", None)
            entry.pop("pinned_at", None)
        state[pid] = entry
        _save_state(state)
        return {"ok": True, "plugin": plugin_info(pid)}


def start_plugin(plugin_id):
    pid = _safe_id(plugin_id)
    with _LOCK:
        try:
            pid, manifest, p = _load_manifest_for(pid)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}
        if not _is_enabled(pid):
            return {"ok": False, "error": "插件已停用，请先启用"}
        spec = runtime_spec(manifest)
        if spec["mode"] == "none":
            return {"ok": True, "plugin": plugin_info(pid)}
        if spec["mode"] == "oneshot":
            return {"ok": True, "plugin": plugin_info(pid),
                    "message": "oneshot 插件在每次调用时启动，无需常驻启动"}
        ok, err = _start_worker_locked(pid, manifest, p)
        if not ok:
            return {"ok": False, "error": err}
        return {"ok": True, "plugin": plugin_info(pid)}


def stop_plugin(plugin_id):
    pid = _safe_id(plugin_id)
    with _LOCK:
        if not os.path.isdir(plugin_dir(pid)):
            return {"ok": False, "error": f"插件不存在：{pid}"}
        _stop_runtime_locked(pid)
        _RUNTIMES.pop(pid, None)
        return {"ok": True, "plugin": plugin_info(pid)}


def _reload_diff(old_info, new_info):
    """热重载前后差异：新增/移除的 action 与配置键变化。"""
    def _acts(info):
        out = set()
        for a in (info or {}).get("actions") or []:
            if isinstance(a, dict) and a.get("name"):
                out.add(str(a["name"]))
            elif isinstance(a, str) and a:
                out.add(a)
        return out
    old_actions, new_actions = _acts(old_info), _acts(new_info)
    old_cfg = (old_info or {}).get("config") if isinstance((old_info or {}).get("config"), dict) else {}
    new_cfg = (new_info or {}).get("config") if isinstance((new_info or {}).get("config"), dict) else {}
    cfg_changed = sorted(k for k in (set(old_cfg) | set(new_cfg)) if old_cfg.get(k) != new_cfg.get(k))
    return {
        "added_actions": sorted(new_actions - old_actions),
        "removed_actions": sorted(old_actions - new_actions),
        "config_keys_changed": cfg_changed,
    }


def _run_config_migrate_hook_locked(plugin_id, manifest, current_cfg):
    """调用插件可选钩子 on_config_migrate（经 worker 的 __config_migrate 动作）。

    返回变更列表；无钩子/调用失败一律视为无变更，不影响重载成功。
    """
    proc = _RUNTIMES.get(plugin_id)
    if proc is None or not proc.alive() or "__config_migrate" not in _known_actions(plugin_id, proc):
        return []
    props = _schema_props(manifest)
    version = _config_version(manifest)
    try:
        wait_s = min(15.0, float(runtime_spec(manifest).get("timeout") or 10.0))
        res = proc.call(
            "__config_migrate",
            {"config": dict(current_cfg or {}), "schema": {"type": "object", "properties": props}},
            timeout=wait_s,
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("插件配置迁移钩子调用失败 %s：%s", plugin_id, e)
        return []
    if not res.get("ok"):
        return []
    raw = res.get("result")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    new_cfg = raw.get("config") if isinstance(raw, dict) else None
    if not isinstance(new_cfg, dict):
        return []
    allowed = set(props.keys()) | set((current_cfg or {}).keys())
    merged = dict(current_cfg or {})
    changes = []
    for key, val in new_cfg.items():
        if key not in allowed:
            continue
        if merged.get(key) != val:
            changes.append({
                "key": key, "from": merged.get(key), "to": val,
                "reason": "on_config_migrate 钩子", "config_version": version,
                "source": "hook", "at": datetime.now().isoformat(timespec="seconds"),
            })
            merged[key] = val
    if changes:
        _write_saved_config(plugin_id, merged)
        state = _load_state()
        entry = dict(state.get(plugin_id) or {}) if isinstance(state.get(plugin_id), dict) else {}
        log = list(entry.get("migration_log") or [])
        log.extend(changes)
        entry["migration_log"] = log[-50:]
        state[plugin_id] = entry
        _save_state(state)
    return changes


def _reload_post_activation_locked(plugin_id, manifest, path):
    """激活后执行配置迁移 + 可选钩子；若配置有变化则重启 worker 使新配置生效。"""
    changes = list(_migrate_config_locked(plugin_id, manifest, source="reload")["changes"])
    hook_changes = _run_config_migrate_hook_locked(plugin_id, manifest, get_config(plugin_id))
    if hook_changes:
        changes.extend(hook_changes)
    if changes:
        try:
            _stop_runtime_locked(plugin_id)
            _RUNTIMES.pop(plugin_id, None)
            _start_worker_locked(plugin_id, manifest, path)
        except Exception as e:  # noqa: BLE001
            logger.warning("配置迁移后重启插件失败 %s：%s", plugin_id, e)
    return changes


def reload_plugin(plugin_id):
    """热重载：停旧进程/注销旧贡献 → 重读磁盘 manifest → 迁移配置 → 重新注册并启动。

    若该插件由目录/许愿工具生成安装（state.origin 指向源码目录），先自动从源码目录
    重新打包同步到安装目录——避免「改了源码目录但重载的还是安装目录旧代码」或
    「改了安装目录又被下次安装覆盖」的双份代码漂移。

    返回包含重载前后差异：added_actions / removed_actions / config_keys_changed，
    以及本次配置迁移记录 config_migration（越界旧值按新 schema clamp 并写回）。
    """
    pid = _safe_id(plugin_id)
    with _LOCK:
        if not os.path.isdir(plugin_dir(pid)):
            return {"ok": False, "error": f"插件不存在：{pid}"}
        old_info = plugin_info(pid) or {}
        state = _load_state()
        entry = state.get(pid) if isinstance(state.get(pid), dict) else {}
        origin = str(entry.get("origin") or "").strip()
        if origin and os.path.abspath(origin) != os.path.abspath(plugin_dir(pid)) \
                and os.path.isfile(os.path.join(origin, "plugin.json")):
            res = install_directory(origin, overwrite=True, enable=_is_enabled(pid),
                                    source="directory", origin=origin)
            if not res.get("ok"):
                return {"ok": False, "error": "从源码目录同步失败：" + str(res.get("error") or "未知错误"),
                        "errors": res.get("errors") or []}
            mig_changes = []
            try:
                _pid, manifest, p = _load_manifest_for(pid)
                if _is_enabled(pid):
                    mig_changes = _reload_post_activation_locked(pid, manifest, p)
            except Exception as e:  # noqa: BLE001
                logger.warning("源码同步后配置迁移失败 %s：%s", pid, e)
            new_info = plugin_info(pid) or res.get("plugin") or {}
            out = {"ok": True, "plugin": new_info, "synced_from": origin, "config_migration": mig_changes}
            out.update(_reload_diff(old_info, new_info))
            return out
        _deactivate_locked(pid, keep_state=True)
        try:
            pid, manifest, p = _load_manifest_for(pid)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}
        if not _is_enabled(pid):
            mig_changes = list(_migrate_config_locked(pid, manifest, source="reload")["changes"])
            new_info = plugin_info(pid) or {}
            out = {"ok": True, "plugin": new_info, "config_migration": mig_changes}
            out.update(_reload_diff(old_info, new_info))
            return out
        mig_changes = list(_migrate_config_locked(pid, manifest, source="reload")["changes"])
        res = _activate_locked(pid, manifest, p)
        if not res.get("ok"):
            return {"ok": False, "error": "；".join(res.get("errors") or ["重载失败"])}
        hook_changes = _run_config_migrate_hook_locked(pid, manifest, get_config(pid))
        if hook_changes:
            mig_changes.extend(hook_changes)
            try:
                _stop_runtime_locked(pid)
                _RUNTIMES.pop(pid, None)
                _start_worker_locked(pid, manifest, p)
            except Exception as e:  # noqa: BLE001
                logger.warning("配置迁移后重启插件失败 %s：%s", pid, e)
        new_info = plugin_info(pid) or {}
        out = {"ok": True, "plugin": new_info, "config_migration": mig_changes}
        out.update(_reload_diff(old_info, new_info))
        return out


def uninstall_plugin(plugin_id, *, keep_data=False):
    pid = _safe_id(plugin_id)
    with _LOCK:
        p = plugin_dir(pid)
        if not os.path.isdir(p):
            return {"ok": False, "error": f"插件不存在：{pid}"}
        state0 = _load_state()
        entry0 = state0.get(pid) if isinstance(state0.get(pid), dict) else {}
        if entry0.get("bundled"):
            return {"ok": False, "error": f"自带插件不可卸载：{pid}（可停用；随版本更新自动同步）"}
        backup_dir = ""
        if not keep_data:
            # 先备份再删除：卸载误触/默认删数据的代价不可逆，备份失败则中止卸载
            try:
                backup_dir = _backup_plugin_data(pid)
            except OSError as e:
                return {"ok": False, "error": f"卸载前备份私有数据失败：{e}（可传 keep_data=true 保留数据后重试）"}
        _deactivate_locked(pid)
        _RUNTIMES.pop(pid, None)
        _RECENT.pop(pid, None)
        shutil.rmtree(p, ignore_errors=True)
        if not keep_data:
            shutil.rmtree(plugin_data_dir(pid), ignore_errors=True)
        state = _load_state()
        state.pop(pid, None)
        _save_state(state)
        return {"ok": True, "plugin_id": pid, "kept_data": bool(keep_data), "backup_dir": backup_dir}


def _installed_records(include_invalid=False):
    """扫描安装目录，返回 [(id, manifest, path, valid, errors)]（轻量，用于列表/扫描）。"""
    root = plugins_root()
    out = []
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        if not _ID_RE.match(name) or name.startswith("."):
            continue
        p = os.path.join(root, name)
        if not os.path.isdir(p):
            continue
        ok, errs, manifest = validate_plugin_dir(p)
        if not ok and not include_invalid:
            continue
        out.append((name, manifest if isinstance(manifest, dict) else {}, p, ok, errs))
    return out


def list_installed():
    return [plugin_info(pid) for pid, *_ in _installed_records()]


def plugin_info(plugin_id, *, include_logs=True):
    pid = _safe_id(plugin_id)
    p = plugin_dir(pid)
    if not os.path.isdir(p):
        return None
    try:
        manifest = _read_manifest(p)
    except (OSError, ValueError) as e:
        return {"id": pid, "name": pid, "valid": False, "error": f"plugin.json 读取失败：{e}",
                "status": "invalid", "enabled": _is_enabled(pid)}
    ok, errs, manifest = validate_plugin_dir(p)
    spec = runtime_spec(manifest)
    proc = _RUNTIMES.get(pid)
    running = bool(proc is not None and proc.alive())
    if not ok:
        status = "invalid"
    elif not _is_enabled(pid):
        status = "disabled"
    elif spec["mode"] == "worker":
        status = "running" if running else ("error" if (proc is not None and proc.last_error) else "stopped")
    elif spec["mode"] == "oneshot":
        status = "ready"
    else:
        status = "declared"
    triggers = manifest_triggers(manifest)
    recent = list(_RECENT.get(pid) or [])
    state = _load_state()
    entry = state.get(pid) if isinstance(state.get(pid), dict) else {}
    origin = str(entry.get("origin") or "").strip()
    info = {
        "id": pid,
        "name": str(manifest.get("name") or pid),
        "version": str(manifest.get("version") or ""),
        "description": str(manifest.get("description") or ""),
        "author": str(manifest.get("author") or ""),
        "api": str(manifest.get("api") or ""),
        "source_dir": origin if origin and os.path.isdir(origin) else "",
        "bundled": bool(entry.get("bundled")),
        "pinned": bool(entry.get("pinned")),
        "pinned_at": float(entry.get("pinned_at") or 0),
        "valid": ok,
        "errors": list(errs),
        "enabled": _is_enabled(pid),
        "status": status,
        "runtime": {**spec, "pid": getattr(proc, "proc", None).pid if running and proc.proc else None,
                    "started_at": getattr(proc, "started_at", "") if running else ""},
        "triggers": triggers,
        "commands": [t.get("command") for t in triggers if t.get("type") == "command"],
        "webhooks": [{"id": t.get("id"), "path": t.get("path")} for t in triggers if t.get("type") == "webhook"],
        "schedules": [{"id": t.get("id"), "cron": t.get("cron")} for t in triggers if t.get("type") == "schedule"],
        "capabilities": [str(c.get("name") or "") for c in _capabilities_of(manifest)],
        "contributed_tools": list(_CONTRIB.get(pid) or []),
        "permissions": manifest_permissions(manifest),
        "ui": ui_spec(manifest),
        "config_schema": manifest.get("config_schema") if isinstance(manifest.get("config_schema"), dict) else None,
        "config": get_config(pid),
        "config_version": _config_version(manifest),
        "config_migration": list(entry.get("migration_log") or [])[-20:],
        "actions": _actions_info(pid, proc),
        "last_error": getattr(proc, "last_error", "") if proc is not None else "",
        "recent": recent,
    }
    if include_logs:
        info["logs"] = list(proc.logs)[-80:] if proc is not None else []
    return info


def api_list():
    return {"ok": True, "plugins": list_installed(), "root": plugins_root(),
            "count": len(list_installed())}


def api_action(body):
    """处理 /v1/plugins/action 的统一请求体。"""
    if not isinstance(body, dict):
        return {"ok": False, "error": "请求体必须是 JSON 对象"}
    pid = str(body.get("plugin_id") or body.get("id") or "").strip()
    action = str(body.get("action") or "").strip().lower()
    if not pid:
        return {"ok": False, "error": "缺少 plugin_id"}
    try:
        if action == "enable":
            return enable_plugin(pid)
        if action == "disable":
            return disable_plugin(pid)
        if action in ("pin", "unpin"):
            return set_plugin_pinned(pid, action == "pin")
        if action == "set_pinned":
            return set_plugin_pinned(pid, bool(body.get("pinned", True)))
        if action == "start":
            return start_plugin(pid)
        if action == "stop":
            return stop_plugin(pid)
        if action == "reload":
            return reload_plugin(pid)
        if action == "uninstall":
            if body.get("confirm") is not True:
                return {"ok": False, "error": "卸载是破坏性操作：需要显式传 confirm=true（默认删除私有数据，删除前自动备份到 data/backups/plugin_data/）"}
            return uninstall_plugin(pid, keep_data=bool(body.get("keep_data")))
        if action == "config":
            cfg = body.get("config") if isinstance(body.get("config"), dict) else body.get("values")
            return set_config(pid, cfg if isinstance(cfg, dict) else {})
        if action == "invoke":
            call_action = body.get("call_action") or body.get("call") or body.get("trigger_action") or ""
            args = body.get("args") if isinstance(body.get("args"), dict) else {}
            return invoke(pid, call_action or None, args, trigger="api")
        if action == "export":
            return export_plugin(pid)
        if action == "info":
            info = plugin_info(pid)
            return ({"ok": True, "plugin": info} if info else {"ok": False, "error": f"插件不存在：{pid}"})
        return {"ok": False, "error": f"未知插件操作：{action}（enable/disable/start/stop/reload/uninstall/config/invoke/export/info/pin/unpin）"}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.exception("插件操作失败 %s %s", pid, action)
        return {"ok": False, "error": str(e)}


# ── 插件界面托管与鲸语桥 ──────────────────────────────────────────────────

_UI_MIME = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8", ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".ico": "image/x-icon",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8", ".md": "text/markdown; charset=utf-8",
    ".wasm": "application/wasm", ".map": "application/json",
}

_BRIDGE_SCRIPT_TAG = '<script src="/plugin-ui/_whale_bridge.js"></script>'

BRIDGE_JS = r"""/* 鲸语插件 UI 桥（由宿主在 /plugin-ui/_whale_bridge.js 提供；不依赖任何构建工具） */
(function () {
  if (window.whale && window.whale.__ob) return;
  var pending = {};
  var seq = 0;
  var initResolve;
  var initPromise = new Promise(function (r) { initResolve = r; });

  window.addEventListener("message", function (ev) {
    var msg = ev && ev.data;
    if (!msg || typeof msg !== "object") return;
    if (msg.type === "whale:init") {
      if (initResolve) { initResolve(msg); initResolve = null; }
      return;
    }
    if (msg.type === "whale:response" && msg.id != null && pending[msg.id]) {
      var p = pending[msg.id];
      delete pending[msg.id];
      if (msg.ok) p.resolve(msg.result); else p.reject(new Error(msg.error || "鲸语桥调用失败"));
    }
  });

  function call(method, params) {
    return initPromise.then(function (init) {
      return new Promise(function (resolve, reject) {
        var id = ++seq;
        pending[id] = { resolve: resolve, reject: reject };
        window.parent.postMessage({
          type: "whale:request", id: id, pluginId: init.pluginId || "", method: method, params: params || {}
        }, "*");
      });
    });
  }

  var api = {
    __ob: true,
    ready: initPromise.then(function (i) { return { pluginId: i.pluginId, theme: i.theme || "" }; }),
    call: call,
    chat: {
      ask: function (prompt, options) { return call("chat.ask", { prompt: String(prompt || ""), options: options || {} }); }
    },
    ai: {
      complete: function (messages, options) { return call("ai.complete", { messages: messages, options: options || {} }); }
    },
    tools: {
      call: function (name, args) { return call("tool.call", { name: String(name || ""), args: args || {} }); }
    },
    config: {
      get: function () { return call("config.get", {}); },
      set: function (config) { return call("config.set", { config: config || {} }); }
    },
    plugin: {
      invoke: function (action, args) { return call("plugin.invoke", { action: String(action || ""), args: args || {} }); }
    },
    notify: function (text) { return call("notify", { text: String(text || "") }); }
  };
  window.whale = api;
  try { window.parent.postMessage({ type: "whale:ready" }, "*"); } catch (e) {}
})();
"""


def bridge_script():
    return BRIDGE_JS


def read_ui_file(plugin_id, rel=""):
    """读取插件静态 UI 文件。返回 (http_status, bytes, content_type)。

    - 仅当插件 manifest 声明 ``ui.entry`` 时可用；
    - 只允许读取插件安装目录内文件（realpath 校验，拒绝穿越/隐藏文件）；
    - HTML 文件自动注入鲸语桥脚本（已包含则不重复注入）。
    """
    try:
        pid = _safe_id(plugin_id)
        p = plugin_dir(pid)
        if not os.path.isdir(p):
            return 404, b'{"error":"plugin not found"}', "application/json"
        manifest = _read_manifest(p)
        ui = ui_spec(manifest)
        if not ui or ui.get("kind") != "static":
            return 404, b'{"error":"plugin has no static ui"}', "application/json"
        raw = str(rel or "").replace("\\", "/").strip("/")
        if not raw or raw.endswith("/"):
            raw = (raw + ui["entry"]).strip("/")
        safe = _safe_rel_path(raw)
        if not safe or any(part.startswith(".") for part in safe.split("/")):
            return 403, b'{"error":"forbidden"}', "application/json"
        root_real = os.path.realpath(p)
        full = os.path.realpath(os.path.join(p, *safe.split("/")))
        if not (full == root_real or full.startswith(root_real + os.sep)):
            return 403, b'{"error":"forbidden"}', "application/json"
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            return 404, b'{"error":"not found"}', "application/json"
        ext = os.path.splitext(full)[1].lower()
        ctype = _UI_MIME.get(ext, "application/octet-stream")
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            return 500, b'{"error":"read failed"}', "application/json"
        if ext in (".html", ".htm") and _BRIDGE_SCRIPT_TAG.encode("utf-8") not in data:
            tag = (_BRIDGE_SCRIPT_TAG + "\n").encode("utf-8")
            low = data.lower()
            idx = low.rfind(b"</body>")
            data = data[:idx] + tag + data[idx:] if idx >= 0 else data + tag
        return 200, data, ctype
    except ValueError:
        return 404, b'{"error":"not found"}', "application/json"
    except Exception:  # noqa: BLE001 - 静态 UI 读取失败只返回 500，不拖垮服务
        logger.exception("读取插件 UI 文件失败 %s %s", plugin_id, rel)
        return 500, b'{"error":"internal error"}', "application/json"


# ── 开发脚手架 ────────────────────────────────────────────────────────────

def _slug_plugin_id(text):
    s = re.sub(r"[^a-z0-9_-]+", "_", str(text or "").strip().lower()).strip("_-")
    if not s:
        s = "my_plugin"
    if not re.match(r"^[a-z]", s):
        s = "p_" + s
    s = s[:40].strip("_-") or "my_plugin"
    if len(s) < 2:
        s += "_plugin"
    return s


def scaffold_plugin(target_dir, *, plugin_id=None, name=None):
    """生成可直接运行/打包的示例插件目录。"""
    target = os.path.abspath(str(target_dir or ""))
    pid = _slug_plugin_id(plugin_id or os.path.basename(target))
    pname = str(name or pid)
    cap_name = "p_" + re.sub(r"[^a-z0-9_]", "_", pid.lower())[:40] + "_hello"
    cap_name = cap_name[:60].rstrip("_")
    os.makedirs(target, exist_ok=True)
    if os.path.isfile(os.path.join(target, "plugin.json")):
        return {"ok": False, "error": f"目标目录已有 plugin.json：{target}"}
    manifest = {
        "api": API_VERSION,
        "id": pid,
        "name": pname,
        "version": "0.1.0",
        "description": "鲸语示例插件：独立界面 / 命令 / Webhook / 对话工具",
        "author": "",
        "ui": {"title": pname, "icon": "sparkles", "entry": "ui/index.html", "keep_alive": True},
        "runtime": {"mode": "worker", "entry": "main.py", "timeout": 30},
        "triggers": [
            {"type": "command", "command": "hello", "action": "hello", "description": "向鲸语问好"},
            {"type": "webhook", "id": "hook", "path": "hook", "action": "on_hook"},
        ],
        "permissions": {"tools": [], "secrets": [], "net": False, "files": [], "ai": True},
        "config_schema": {
            "type": "object",
            "properties": {
                "greeting": {"type": "string", "default": "你好，鲸语！"},
                "uppercase": {"type": "boolean", "default": False},
            },
        },
        "contributes": {
            "capabilities": [{
                "name": cap_name,
                "description": "示例插件提供的对话工具：回显问候语。用户让你通过示例插件打招呼或测试插件时调用。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "可选：附加文本"},
                    },
                    "required": [],
                },
                "exec": {"type": "plugin", "plugin": pid, "action": "hello"},
                "perms": {"files": []},
                "groups": ["🔧 系统与基础"],
                "phrases": "示例插件 问候",
                "preactivate": [["示例插件", "插件测试"]],
                "io": {"max_chars": 4000},
                "budget": {"timeout": 20, "write": False},
                "examples": [{"args": {"text": "hi"}, "expect": "非错误"}],
            }],
        },
    }
    main_py = '''"""鲸语插件入口（由 plugin_system 子进程运行）。

只需要继承 whale_plugin.Plugin：@plugin.action 注册动作，动作名对应 plugin.json
里 triggers[*].action 或 contributes.capabilities[*].exec.action。
"""
from whale_plugin import Plugin

plugin = Plugin()


@plugin.action("hello")
def hello(ctx, args):
    """命令 / 手动调用 / 对话工具共用的动作。"""
    text = str(args.get("text") or "").strip()
    msg = str(ctx.cfg("greeting", "你好，鲸语！"))
    if ctx.cfg("uppercase", False):
        msg = msg.upper()
    if text:
        msg = f"{msg} {text}"
    ctx.log("hello called")
    return {"ok": True, "message": msg, "plugin": ctx.plugin_id}


@plugin.action("on_hook")
def on_hook(ctx, args):
    """Webhook 触发器：args.payload 是请求体。"""
    payload = args.get("payload") or {}
    ctx.log("webhook received")
    return {"received": payload}


@plugin.on_start
def start(ctx):
    ctx.log("plugin started")


@plugin.on_stop
def stop(ctx):
    ctx.log("plugin stopped")


if __name__ == "__main__":
    plugin.run()
'''
    ui_html = '''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>__NAME__</title>
  <script src="/plugin-ui/_whale_bridge.js"></script>
  <style>
    :root { color-scheme: light dark; font-family: system-ui, "Microsoft YaHei", sans-serif; }
    body { margin: 0; padding: 24px; background: var(--bg-0, #f6f8fb); color: var(--text-1, #1f2937); }
    .card { max-width: 720px; margin: 0 auto; background: var(--bg-1, #fff); border: 1px solid var(--border, #dbe2ea); border-radius: 14px; padding: 20px; }
    h1 { font-size: 20px; margin: 0 0 6px; }
    p { color: var(--text-3, #64748b); font-size: 14px; line-height: 1.6; }
    textarea, input { width: 100%; box-sizing: border-box; border: 1px solid var(--border, #dbe2ea); border-radius: 8px; padding: 9px 10px; background: var(--bg-0, #fff); color: inherit; font: inherit; }
    button { margin: 8px 8px 0 0; border: 1px solid var(--border, #dbe2ea); border-radius: 8px; padding: 7px 14px; background: var(--brand-soft, #eef2ff); color: inherit; cursor: pointer; }
    pre { white-space: pre-wrap; word-break: break-word; background: var(--bg-2, #f3f5f9); border-radius: 8px; padding: 12px; min-height: 42px; }
  </style>
</head>
<body>
  <div class="card">
    <h1>__NAME__</h1>
    <p>这是插件 <code>__ID__</code> 的独立界面。它通过鲸语桥调用插件动作、鲸语对话与 AI。</p>
    <input id="text" placeholder="给 hello 动作的参数，例如：鲸语" />
    <button id="hello">调用插件动作 hello</button>
    <button id="ask">调用鲸语 AI</button>
    <pre id="out">等待操作…</pre>
  </div>
  <script>
    const out = document.getElementById("out");
    function show(v) { out.textContent = typeof v === "string" ? v : JSON.stringify(v, null, 2); }
    window.addEventListener("message", (ev) => {
      if (ev.data && ev.data.type === "whale:init" && window.whale) show("界面已连接鲸语（插件 __ID__）");
    });
    document.getElementById("hello").onclick = async () => {
      try { show(await window.whale.plugin.invoke("hello", { text: document.getElementById("text").value })); }
      catch (e) { show("错误：" + e.message); }
    };
    document.getElementById("ask").onclick = async () => {
      try { show("思考中…"); show(await window.whale.chat.ask("请用一句话介绍鲸语 WhaleTalk")); }
      catch (e) { show("错误：" + e.message); }
    };
  </script>
</body>
</html>
'''.replace("__NAME__", pname).replace("__ID__", pid)
    readme = f'''# {pname}

鲸语插件 `{pid}`（协议 `{API_VERSION}`）。

## 开发

```bash
# 在插件目录直接运行（本地调试，需仓库根目录在 PYTHONPATH 或已安装 whale_plugin）
python main.py

# 校验 / 打包
python plugin_system.py validate .
python plugin_system.py pack . -o {pid}.wtp

# 安装并启用（写入 data/plugins/）
python plugin_system.py install {pid}.wtp --upgrade

# 调用动作
python plugin_system.py call {pid} hello --args '{{"text": "hi"}}'
```

Web API：`POST /v1/plugins/action` `{{"plugin_id":"{pid}","action":"invoke","call_action":"hello","args":{{}}}}`

## 触发方式

- 命令：`hello`（可在能力页插件面板或 API 调用）
- Webhook：`POST /v1/plugins/webhook/{pid}/hook`
- 对话工具：`{cap_name}`（注册为 `p_` 前缀能力，由模型按需调用）
- 定时：在 `plugin.json` 的 `triggers` 里增加 `{{"type":"schedule","id":"daily","cron":"0 9 * * *","action":"hello"}}`
'''
    try:
        with open(os.path.join(target, "plugin.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
            f.write("\n")
        with open(os.path.join(target, "main.py"), "w", encoding="utf-8", newline="\n") as f:
            f.write(main_py)
        ui_dir = os.path.join(target, "ui")
        os.makedirs(ui_dir, exist_ok=True)
        with open(os.path.join(ui_dir, "index.html"), "w", encoding="utf-8", newline="\n") as f:
            f.write(ui_html)
        with open(os.path.join(target, "README.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(readme)
    except OSError as e:
        return {"ok": False, "error": f"写入脚手架失败：{e}"}
    return {"ok": True, "path": target, "id": pid, "capability": cap_name, "manifest": manifest}


# ── CLI ───────────────────────────────────────────────────────────────────

def _print_json(obj):
    try:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
    except UnicodeEncodeError:
        print(json.dumps(obj, ensure_ascii=True, indent=2))


def cli(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="plugin_system.py", description="鲸语插件系统 CLI")
    parser.add_argument("--data-dir", default="", help="覆盖数据目录（默认 runtime 解析）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="列出已安装插件")

    p_sc = sub.add_parser("scaffold", help="生成示例插件目录")
    p_sc.add_argument("target")
    p_sc.add_argument("--id", default="")
    p_sc.add_argument("--name", default="")

    p_val = sub.add_parser("validate", help="校验插件目录或 .wtp")
    p_val.add_argument("path")

    p_pack = sub.add_parser("pack", help="打包插件目录为 .wtp")
    p_pack.add_argument("path")
    p_pack.add_argument("-o", "--output", default="")

    p_ins = sub.add_parser("install", help="安装目录或 .wtp")
    p_ins.add_argument("path")
    p_ins.add_argument("--upgrade", "--overwrite", dest="overwrite", action="store_true")
    p_ins.add_argument("--disabled", action="store_true")

    for name in ("uninstall", "enable", "disable", "start", "stop", "reload", "info"):
        sp = sub.add_parser(name, help=f"{name} 插件")
        sp.add_argument("plugin_id")
        if name == "uninstall":
            sp.add_argument("--keep-data", action="store_true")

    p_call = sub.add_parser("call", help="调用插件动作")
    p_call.add_argument("plugin_id")
    p_call.add_argument("action", nargs="?", default="")
    p_call.add_argument("--args", default="{}", help="JSON 对象参数")
    p_call.add_argument("--timeout", type=float, default=0)

    p_exp = sub.add_parser("export", help="导出插件为 .wtp")
    p_exp.add_argument("plugin_id")
    p_exp.add_argument("-o", "--output", default="")

    p_cfg = sub.add_parser("config", help="查看/修改插件配置")
    p_cfg.add_argument("plugin_id")
    p_cfg.add_argument("--set", default="", help="JSON 对象（与当前配置合并）")

    args = parser.parse_args(argv)
    if args.data_dir:
        configure(data_dir=args.data_dir)

    def out(res):
        _print_json(res)
        return 0 if res.get("ok", True) else 1

    if args.cmd == "list":
        return out(api_list())
    if args.cmd == "scaffold":
        return out(scaffold_plugin(args.target, plugin_id=args.id or None, name=args.name or None))
    if args.cmd == "validate":
        p = os.path.abspath(args.path)
        if os.path.isdir(p):
            ok, errs, manifest = validate_plugin_dir(p)
            return out({"ok": ok, "errors": errs, "id": manifest.get("id", ""), "version": manifest.get("version", "")})
        if os.path.isfile(p):
            try:
                with open(p, "rb") as f:
                    raw = f.read()
                tmp = tempfile.mkdtemp(prefix="wtp_validate_")
                try:
                    ok, err = _extract_archive(raw, tmp)
                    if not ok:
                        return out({"ok": False, "errors": [err]})
                    ok, errs, manifest = validate_plugin_dir(tmp)
                    return out({"ok": ok, "errors": errs, "id": manifest.get("id", ""),
                                "version": manifest.get("version", "")})
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
            except Exception as e:  # noqa: BLE001
                return out({"ok": False, "errors": [str(e)]})
        return out({"ok": False, "errors": [f"路径不存在：{p}"]})
    if args.cmd == "pack":
        try:
            data = pack_directory(args.path)
            out_path = args.output or (os.path.basename(os.path.abspath(args.path)).rstrip("/\\") + PACKAGE_EXT)
            with open(out_path, "wb") as f:
                f.write(data)
            return out({"ok": True, "path": os.path.abspath(out_path), "size": len(data),
                        "sha256": hashlib.sha256(data).hexdigest()})
        except Exception as e:  # noqa: BLE001
            return out({"ok": False, "error": str(e)})
    if args.cmd == "install":
        return out(install_from_payload({"path": args.path, "overwrite": args.overwrite,
                                         "enable": not args.disabled}))
    if args.cmd == "uninstall":
        return out(uninstall_plugin(args.plugin_id, keep_data=args.keep_data))
    if args.cmd == "enable":
        return out(enable_plugin(args.plugin_id))
    if args.cmd == "disable":
        return out(disable_plugin(args.plugin_id))
    if args.cmd == "start":
        return out(start_plugin(args.plugin_id))
    if args.cmd == "stop":
        return out(stop_plugin(args.plugin_id))
    if args.cmd == "reload":
        return out(reload_plugin(args.plugin_id))
    if args.cmd == "info":
        info = plugin_info(args.plugin_id)
        return out({"ok": bool(info), "plugin": info, "error": "" if info else "插件不存在"})
    if args.cmd == "call":
        try:
            call_args = json.loads(args.args or "{}")
        except ValueError as e:
            return out({"ok": False, "error": f"--args 不是合法 JSON：{e}"})
        if not isinstance(call_args, dict):
            return out({"ok": False, "error": "--args 必须是 JSON 对象"})
        return out(invoke(args.plugin_id, args.action or None, call_args,
                          timeout=args.timeout or None))
    if args.cmd == "export":
        res = export_plugin(args.plugin_id)
        if res.get("ok") and args.output:
            try:
                with open(args.output, "wb") as f:
                    f.write(base64.b64decode(res["package_base64"]))
                out_path = os.path.abspath(args.output)
                res = {k: v for k, v in res.items() if k != "package_base64"}
                res["path"] = out_path
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "error": f"写出失败：{e}"}
        return out(res)
    if args.cmd == "config":
        if args.set:
            try:
                vals = json.loads(args.set)
            except ValueError as e:
                return out({"ok": False, "error": f"--set 不是合法 JSON：{e}"})
            return out(set_config(args.plugin_id, vals if isinstance(vals, dict) else {}))
        return out({"ok": True, "plugin_id": args.plugin_id, "config": get_config(args.plugin_id)})
    return 1


if __name__ == "__main__":
    sys.exit(cli())
