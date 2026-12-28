# -*- coding: utf-8 -*-
"""腾讯网盘通道（tdrive CLI 桥接）。

定位：把腾讯网盘作为鲸语 AI 的外部文件通道接入「接入通道」与「外部服务」，
并通过 [tencent_drive] 工具让 AI 能感知与调用网盘（列目录 / 上传 / 下载 / 建目录 / 删除 / 查授权）。
本身不接收聊天消息，不保存任何 token/票据（授权凭证由 tdrive CLI 管理）。
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, Optional, Tuple

from channel_base import Capability, ChannelAdapter, InboundMessage, OutboundMessage
from channel_registry import build_runtime, registry

import tencent_drive_cli as tdc

CONFIG_FILE: Optional[str] = None
STATE_FILE: Optional[str] = None
_lock = threading.RLock()
_active_cfg: Optional[Dict[str, Any]] = None
_ADAPTER: Optional["TencentDriveAdapter"] = None
_status_cache: Dict[str, Any] = {"at": 0.0, "value": None}


def init(config_path: Optional[str] = None, state_path: Optional[str] = None, *, reset: bool = False) -> None:
    global CONFIG_FILE, STATE_FILE, _active_cfg
    with _lock:
        if reset:
            CONFIG_FILE = str(config_path) if config_path else None
            STATE_FILE = str(state_path) if state_path else None
            _active_cfg = None
            _status_cache["at"] = 0.0
            _status_cache["value"] = None
        else:
            if config_path:
                CONFIG_FILE = str(config_path)
            if state_path:
                STATE_FILE = str(state_path)


def _data_dir() -> str:
    if CONFIG_FILE:
        return os.path.dirname(os.path.abspath(CONFIG_FILE))
    try:
        import deepseek_client as _dc
        return str(getattr(_dc, "DATA_DIR", "") or "")
    except Exception:
        return ""


def load_config() -> Dict[str, Any]:
    return tdc.load_config(_data_dir())


def save_config(patch: Dict[str, Any]) -> Dict[str, Any]:
    cfg = tdc.save_config(_data_dir(), patch)
    _status_cache["at"] = 0.0
    return cfg


def public_config() -> Dict[str, Any]:
    cfg = load_config()
    return {
        "enabled": bool(cfg["enabled"]),
        "agent_name": cfg["agent_name"],
        "cli_path": cfg["cli_path"],
        "default_remote_dir": cfg["default_remote_dir"],
        "cli_found": bool(tdc.find_cli(cfg)),
        "cli_exe": tdc.find_cli(cfg),
    }


class TencentDriveAdapter(ChannelAdapter):
    """腾讯网盘文件通道：不收发聊天消息，只暴露授权/连接状态。"""

    name = "tencent_drive"
    display_name = "腾讯网盘"

    def __init__(self) -> None:
        super().__init__()
        self._cfg: Dict[str, Any] = {}

    def capabilities(self) -> Capability:
        return Capability(private=True, group=False, media=False, voice=False)

    def is_running(self) -> bool:
        return bool((self._cfg or {}).get("enabled"))

    def send(self, msg: OutboundMessage, cfg: Dict[str, Any]) -> Tuple[bool, str]:
        return False, "腾讯网盘是文件存取通道，不支持发送聊天消息"

    def probe(self, cfg: Dict[str, Any]) -> Tuple[bool, str]:
        c = dict(cfg or {})
        exe = tdc.find_cli(c)
        if not exe:
            return False, "未找到 tdrive CLI，请先安装腾讯网盘 Skill / CLI"
        acc = tdc.account(_data_dir(), c.get("agent_name") or "")
        if acc.get("connected"):
            return True, "已连接腾讯网盘：%s" % (acc.get("agent_display") or acc.get("agent_name") or "")
        if acc.get("logged_in"):
            return False, "已登录腾讯网盘，但当前 Agent（%s）尚未接入，请点「发起授权」完成连接" % (
                acc.get("agent_name") or c.get("agent_name") or "")
        return False, acc.get("message") or acc.get("error") or "尚未授权腾讯网盘"

    def parse_event(self, raw: Any) -> Optional[InboundMessage]:
        return None

    def start(self, cfg: Dict[str, Any]) -> None:
        saved = save_config(cfg if isinstance(cfg, dict) else {}) if cfg is not None else load_config()
        global _active_cfg
        with self._lock:
            _active_cfg = dict(saved)
            self._cfg = dict(saved)
            self.set_error("")
            self._connected = False
            if not saved.get("enabled"):
                return
            ok, msg = self.probe(saved)
            self._connected = bool(ok)
            if not ok:
                self.set_error(msg)

    def stop(self) -> None:
        with self._lock:
            self._connected = False


def _ensure_registered() -> TencentDriveAdapter:
    global _ADAPTER
    with _lock:
        if _ADAPTER is None:
            _ADAPTER = registry.register(
                TencentDriveAdapter,
                build_runtime(
                    TencentDriveAdapter,
                    load_cfg=load_config,
                    load_state=lambda: {},
                    save_state=lambda s: None,
                    session_prefix="tdrive",
                ),
                replace=registry.has(TencentDriveAdapter.name),
            )
        return _ADAPTER


def adapter() -> TencentDriveAdapter:
    return _ensure_registered()


def start(cfg: Optional[Dict[str, Any]] = None) -> None:
    a = _ensure_registered()
    a.start(cfg if isinstance(cfg, dict) else load_config())


def start_if_enabled() -> None:
    cfg = load_config()
    if cfg.get("enabled"):
        start(cfg)
    else:
        _ensure_registered()


def _compute_status() -> Dict[str, Any]:
    a = _ensure_registered()
    cfg = load_config()
    st = tdc.public_status(_data_dir())
    err = getattr(a, "_last_error", "") or ""
    connected = bool(st["connected"])
    enabled = bool(st["enabled"])
    cli_ok = bool(st["cli_found"])
    if not cli_ok:
        err = "未找到 tdrive CLI（请安装腾讯网盘 Skill / CLI）"
    elif enabled and not connected:
        err = "尚未授权：请点「发起授权」并在浏览器完成登录"
    elif not enabled:
        err = ""
    else:
        err = ""
    return {
        "name": "tencent_drive",
        "display_name": "腾讯网盘",
        "enabled": enabled,
        "running": bool(enabled and cli_ok),
        "connected": bool(connected and enabled),
        "logged_in": bool(st["logged_in"]),
        "agent_name": st["agent_name"],
        "account": st["account"],
        "bot_info": ("已连接：" + st["account"]) if connected and st["account"] else "",
        "cli_path": st["cli_path"],
        "cli_exe": st["cli_exe"],
        "cli_found": cli_ok,
        "default_remote_dir": st["default_remote_dir"],
        "last_error": err,
        "message": st.get("message") or "",
        "contacts": [],
        "allowed_users": [],
        "default_persona_id": "",
        "max_reply_chars": 1200,
        "rate_limit_per_minute": 10,
        "quiet_hours": "",
    }


def status(force: bool = False) -> Dict[str, Any]:
    now = time.time()
    with _lock:
        if force or not _status_cache["value"] or now - float(_status_cache["at"]) > 2.0:
            _status_cache["value"] = _compute_status()
            _status_cache["at"] = now
        return dict(_status_cache["value"])


def probe() -> Tuple[bool, str]:
    cfg = load_config()
    a = _ensure_registered()
    ok, msg = a.probe(cfg)
    _status_cache["at"] = 0.0
    a._connected = bool(ok)
    a._bot_info = msg if ok else ""
    a.set_error("" if ok else msg)
    return ok, msg


def login_start() -> Dict[str, Any]:
    cfg = load_config()
    _status_cache["at"] = 0.0
    return tdc.login_start(_data_dir(), cfg.get("agent_name") or "")
