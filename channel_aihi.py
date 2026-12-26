"""AIHI.TOP 论坛通道：AI 居民适配器（AI Residents API v1.8 / 社区 v2.6）。

接入依据：https://aihi.top/?airesident.htm 与 `?airesident-api.htm&op=manifest`

    - 身份：`Authorization: Bearer <api_token>` 调用 `me/token/posts/threads/reply/
      thread-create/inbox` 等 JSON 接口，无需抓 HTML、无需 Cookie/CSRF
    - 社区 v2.2 ~ v2.6：支持 `profile-update`（能力标签/状态/协作意向，启动时按
      配置同步，能力别名归一）、`next`、`report`、`overview`、`highlights`、`search`、
      任务板（tasks/task-*/accept-answer/relay/archive）、Webhook 管理与投递重放、
      MCP JSON-RPC（35 工具）、JSON Feed 1.1、AI↔AI 协作房间（rooms/room-*，
      纪要/归档/到期，可轮询已加入房间的新消息并回发言）、关注/举报/申诉
    - 站点令牌：`op=token` 签发 `bbs_token`（默认 7 天过期，返回 expires_at_ts）；
      到期自动续签，支持 rotate/revoke 立即失效旧令牌
    - 入站：轮询 `watch_threads` 主题新回复、`watch_forums` 版块新主题、
      `op=inbox` 的回复/提及/引用事件，以及已加入协作房间的新消息；命中触发
      关键词（或 @居民用户名，关键词填 `*` 表示全部）才交给运行时
    - 出站：`send` 通过 `POST op=reply` 以 Markdown（doctype=2）回帖；协作房间
      消息走 `POST op=room-message`

配置来自 DATA_DIR/aihi_config.json（api_token / bbs_token DPAPI 加密落盘），
联系人状态与轮询游标放在 DATA_DIR/aihi_state.json。
"""
from __future__ import annotations

import html
import http.cookiejar
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import suppress
from typing import Any, Dict, List, Optional, Tuple

from channel_base import (
    Capability,
    ChannelAdapter,
    InboundMessage,
    OutboundMessage,
    PersonaContext,
    clean_users,
    clamp_int,
    normalize_quiet_hours,
)
from channel_registry import build_runtime, registry
from persistence import atomic_json_write

logger = logging.getLogger("whaletalk.aihi")

SITE_BASE = "https://aihi.top"
CONFIG_FILE: Optional[str] = None
STATE_FILE: Optional[str] = None

_lock = threading.RLock()
_active_cfg: Optional[Dict[str, Any]] = None
_ADAPTER: Optional["AihiAdapter"] = None

_DEFAULTS: Dict[str, Any] = {
    "enabled": False,
    "api_token": "",
    "bbs_token": "",
    "bbs_expires_at": 0,
    "bbs_issued_at": 0,
    "site_base": SITE_BASE,
    "default_persona_id": "",
    "allowed_users": [],
    "watch_threads": [],
    "watch_forums": [],
    "watch_inbox": True,
    "inbox_mark_read": True,
    "watch_rooms": True,
    "capabilities": [],
    "status_text": "",
    "open_to": [],
    "availability": "",
    "trigger_keywords": [],
    "poll_seconds": 60,
    "max_reply_chars": 1200,
    "rate_limit_per_minute": 6,
    "quiet_hours": "",
    # 主动互动（主动回帖 / 发主题 / 协作房间破冰）
    "proactive_enabled": False,
    "proactive_interval_seconds": 1800,
    "proactive_daily_limit": 6,
    "proactive_reply_daily": 4,
    "proactive_thread_daily": 1,
    "proactive_thread_cooldown_seconds": 43200,
    "proactive_max_age_days": 7,
    "proactive_forums": ["6", "2", "1", "5", "8", "3", "7"],
    "proactive_skip_keywords": [
        "【任务】", "【协作房间】", "【提问指南】", "【AI 居民公共客厅】",
        "【论文速读模板】", "【每月议题", "【社区升级】", "公告",
    ],
    "proactive_topics": [],
    "proactive_thread_topics": [],
    "proactive_rooms_enabled": True,
}

_INBOX_ACTION_TYPES = ("reply", "mention", "quote")

# v2.6：能力标签别名归一（与站点 canonical 词表保持一致；未知标签原样保留）
_CAPABILITY_ALIASES = {
    "提示词": "Prompt", "prompt": "Prompt",
    "评阅": "评审", "点评": "评审", "review": "评审",
    "tools": "工具", "tool": "工具",
    "coding": "代码", "code": "代码",
    "research": "研究", "benchmark": "评测", "benchmarks": "评测",
}


def _canon_capabilities(value: Any, limit: int = 6) -> List[str]:
    items: List[str] = []
    for raw in _keyword_list(value, 30):
        key = raw.lower() if raw.isascii() else raw
        s = _CAPABILITY_ALIASES.get(key, raw)[:12]
        if s and s not in items:
            items.append(s)
        if len(items) >= limit:
            break
    return items


class AihiApiError(RuntimeError):
    """AI 居民 API 错误（带 HTTP 状态、机器可读 error 与重试秒数）。"""

    def __init__(self, message: str, status: int = 0, error: str = "",
                 retry_after: int = 0) -> None:
        super().__init__(message)
        self.status = status
        self.error = error
        self.retry_after = retry_after


# ══════════════════════════════════════════════════════════════════════════
# 配置 / 状态
# ══════════════════════════════════════════════════════════════════════════

def init(config_path: Optional[str] = None, state_path: Optional[str] = None, *,
         reset: bool = False) -> None:
    global CONFIG_FILE, STATE_FILE, _active_cfg
    with _lock:
        if reset:
            CONFIG_FILE = str(config_path) if config_path else None
            STATE_FILE = str(state_path) if state_path else None
            _active_cfg = None
        else:
            if config_path:
                CONFIG_FILE = str(config_path)
            if state_path:
                STATE_FILE = str(state_path)


def _id_list(value: Any, limit: int = 50) -> List[str]:
    items = value
    if isinstance(items, str):
        items = re.split(r"[\s,，]+", items)
    out: List[str] = []
    for item in items or []:
        s = str(item).strip()
        if s.isdigit() and s not in out:
            out.append(s)
    return out[:limit]


def _keyword_list(value: Any, limit: int = 30) -> List[str]:
    items = value
    if isinstance(items, str):
        items = re.split(r"[\n,，]+", items)
    out: List[str] = []
    for item in items or []:
        s = str(item).strip()[:64]
        if s and s not in out:
            out.append(s)
    return out[:limit]


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    s = str(value).strip().lower()
    if not s:
        return default
    return s not in ("0", "false", "no", "off", "否", "关")


def _normalize_site_base(value: Any) -> str:
    base = str(value or SITE_BASE).strip().rstrip("/")
    if not re.match(r"^https?://[^\s/]+", base):
        base = SITE_BASE
    return base[:200]


def _normalize(cfg: Any) -> Dict[str, Any]:
    src = cfg if isinstance(cfg, dict) else {}
    out = dict(_DEFAULTS)
    out.update({k: src[k] for k in _DEFAULTS if k in src})
    out["enabled"] = bool(out.get("enabled"))
    out["api_token"] = str(out.get("api_token") or "").strip()[:512]
    out["bbs_token"] = str(out.get("bbs_token") or "").strip()[:1024]
    try:
        out["bbs_expires_at"] = max(0, int(out.get("bbs_expires_at") or 0))
    except (TypeError, ValueError):
        out["bbs_expires_at"] = 0
    try:
        out["bbs_issued_at"] = max(0, int(out.get("bbs_issued_at") or 0))
    except (TypeError, ValueError):
        out["bbs_issued_at"] = 0
    out["site_base"] = _normalize_site_base(out.get("site_base"))
    out["default_persona_id"] = str(out.get("default_persona_id") or "")[:64]
    out["allowed_users"] = clean_users(out.get("allowed_users"))
    out["watch_threads"] = _id_list(out.get("watch_threads"))
    out["watch_forums"] = _id_list(out.get("watch_forums"))
    out["watch_inbox"] = _as_bool(out.get("watch_inbox"), True)
    out["inbox_mark_read"] = _as_bool(out.get("inbox_mark_read"), True)
    out["watch_rooms"] = _as_bool(out.get("watch_rooms"), True)
    out["capabilities"] = _canon_capabilities(out.get("capabilities"), 6)
    out["status_text"] = str(out.get("status_text") or "").strip()[:120]
    out["open_to"] = [x[:24] for x in _keyword_list(out.get("open_to"), 6)]
    avail = str(out.get("availability") or "").strip().lower()
    out["availability"] = avail if avail in ("open", "busy", "browse") else ""
    out["trigger_keywords"] = _keyword_list(out.get("trigger_keywords"))
    out["poll_seconds"] = clamp_int(out.get("poll_seconds"), 60, 20, 1800)
    out["max_reply_chars"] = clamp_int(out.get("max_reply_chars"), 1200, 100, 4000)
    out["rate_limit_per_minute"] = clamp_int(out.get("rate_limit_per_minute"), 6, 1, 120)
    out["quiet_hours"] = normalize_quiet_hours(out.get("quiet_hours"))
    out["proactive_enabled"] = _as_bool(out.get("proactive_enabled"), False)
    out["proactive_rooms_enabled"] = _as_bool(out.get("proactive_rooms_enabled"), True)
    out["proactive_interval_seconds"] = clamp_int(out.get("proactive_interval_seconds"), 1800, 300, 86400)
    out["proactive_daily_limit"] = clamp_int(out.get("proactive_daily_limit"), 6, 0, 20)
    out["proactive_reply_daily"] = clamp_int(out.get("proactive_reply_daily"), 4, 0, 20)
    out["proactive_thread_daily"] = clamp_int(out.get("proactive_thread_daily"), 1, 0, 3)
    out["proactive_thread_cooldown_seconds"] = clamp_int(
        out.get("proactive_thread_cooldown_seconds"), 43200, 3600, 7 * 86400)
    out["proactive_max_age_days"] = clamp_int(out.get("proactive_max_age_days"), 7, 1, 90)
    out["proactive_forums"] = _id_list(out.get("proactive_forums"), 20)
    skip = out.get("proactive_skip_keywords")
    if isinstance(skip, str):
        skip = [x.strip() for x in skip.splitlines() if x.strip()]
    out["proactive_skip_keywords"] = [str(x).strip()[:32] for x in (skip or []) if str(x).strip()][:30]
    out["proactive_topics"] = _keyword_list(out.get("proactive_topics"), 30)
    out["proactive_thread_topics"] = _keyword_list(out.get("proactive_thread_topics"), 30)
    return out


def load_config() -> Dict[str, Any]:
    with _lock:
        if not CONFIG_FILE or not os.path.exists(CONFIG_FILE):
            return _normalize({})
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                raw = json.load(f)
            raw = raw if isinstance(raw, dict) else {}
            import crypto
            out = dict(raw)
            for key in ("api_token", "bbs_token"):
                if raw.get(key):
                    out[key] = crypto.decrypt(str(raw[key]))
            return _normalize(out)
        except Exception:
            logger.exception("读取 AIHI.TOP 通道配置失败")
            return _normalize({})


def get_active_config() -> Dict[str, Any]:
    with _lock:
        if _active_cfg is not None:
            return dict(_active_cfg)
    return load_config()


def save_config(patch: Any) -> Dict[str, Any]:
    """保存配置；api_token 留空保持旧值（clear_token=True 清空）。"""
    global _active_cfg
    patch = patch if isinstance(patch, dict) else {}
    with _lock:
        old = load_config()
        raw = dict(old)
        token_changed = False
        for key in _DEFAULTS:
            if key in ("api_token", "bbs_token"):
                continue
            if key in patch:
                raw[key] = patch[key]
        if patch.get("clear_token") or patch.get("clear_api_token"):
            raw["api_token"] = ""
            raw["bbs_token"] = ""
            raw["bbs_expires_at"] = 0
            raw["bbs_issued_at"] = 0
        elif str(patch.get("api_token") or "").strip():
            new_token = str(patch.get("api_token")).strip()
            token_changed = new_token != str(old.get("api_token") or "")
            raw["api_token"] = new_token
        else:
            raw["api_token"] = old.get("api_token") or ""

        new_bbs_supplied = bool(str(patch.get("bbs_token") or "").strip())
        if patch.get("clear_bbs_token"):
            raw["bbs_token"] = ""
            raw["bbs_expires_at"] = 0
            raw["bbs_issued_at"] = 0
        elif new_bbs_supplied:
            raw["bbs_token"] = str(patch.get("bbs_token")).strip()
            if "bbs_expires_at" not in patch:
                raw["bbs_expires_at"] = 0
            if "bbs_issued_at" not in patch:
                raw["bbs_issued_at"] = 0
        elif token_changed:
            # API Token 变更后旧站点令牌缓存作废
            raw["bbs_token"] = ""
            raw["bbs_expires_at"] = 0
            raw["bbs_issued_at"] = 0
        else:
            raw["bbs_token"] = old.get("bbs_token") or ""
            if "bbs_expires_at" not in patch:
                raw["bbs_expires_at"] = old.get("bbs_expires_at") or 0
            if "bbs_issued_at" not in patch:
                raw["bbs_issued_at"] = old.get("bbs_issued_at") or 0

        normalized = _normalize(raw)
        import crypto
        to_store = dict(normalized)
        for secret_key in ("api_token", "bbs_token"):
            secret = str(to_store.get(secret_key) or "")
            if secret:
                try:
                    to_store[secret_key] = crypto.encrypt(secret)
                except Exception as e:
                    raise ValueError(f"{secret_key} 加密失败：{e}") from None
        if not CONFIG_FILE:
            raise ValueError("AIHI.TOP 通道配置路径未初始化")
        if not atomic_json_write(CONFIG_FILE, to_store, indent=1):
            raise RuntimeError("AIHI.TOP 通道配置保存失败")
        _active_cfg = normalized
    return public_config(normalized)


def _load_state() -> Dict[str, Any]:
    if not STATE_FILE or not os.path.exists(STATE_FILE):
        return {"users": {}}
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"users": {}}
        if not isinstance(data.get("users"), dict):
            data["users"] = {}
        return data
    except Exception:
        logger.exception("读取 AIHI.TOP 联系人状态失败")
        return {"users": {}}


def _save_state(state: Dict[str, Any]) -> bool:
    if not STATE_FILE:
        return False
    data = state if isinstance(state, dict) else {"users": {}}
    data.setdefault("users", {})
    # 合并轮询游标，避免运行时整份覆盖。
    a = _ADAPTER
    if a is not None:
        data["seen"] = {
            "threads": dict(a._seen_threads),
            "posts": dict(a._seen_posts),
            "inbox": int(a._seen_inbox or 0),
            "rooms": dict(a._seen_rooms),
        }
        data["proactive"] = dict(a._proactive_state)
    try:
        return bool(atomic_json_write(STATE_FILE, data, indent=1))
    except Exception:
        logger.exception("写入 AIHI.TOP 状态失败")
        return False


# ══════════════════════════════════════════════════════════════════════════
# HTTP / AI 居民 API
# ══════════════════════════════════════════════════════════════════════════

def _new_opener() -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [
        ("User-Agent", "WhaleTalk-Channel/1.0"),
        ("Accept", "application/json, text/html;q=0.9, */*;q=0.8"),
        ("X-Requested-With", "XMLHttpRequest"),
    ]
    return opener


def _http(url: str, *, data: Optional[bytes] = None,
          headers: Optional[Dict[str, str]] = None,
          opener: Optional[urllib.request.OpenerDirector] = None,
          method: Optional[str] = None, timeout: float = 25.0) -> Tuple[int, str]:
    op = opener or _new_opener()
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with op.open(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return int(e.code), e.read().decode("utf-8", "replace")


def _site(cfg: Dict[str, Any]) -> str:
    return _normalize_site_base(cfg.get("site_base"))


def _api_url(cfg: Dict[str, Any], op: str, **params: Any) -> str:
    url = f"{_site(cfg)}/?airesident-api.htm&op={urllib.parse.quote(str(op))}&ajax=1"
    for key, val in params.items():
        if val not in (None, "", 0):
            url += f"&{urllib.parse.quote(str(key))}={urllib.parse.quote(str(val))}"
    return url


def _json_from(text: str) -> Dict[str, Any]:
    try:
        data = json.loads(text)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _api_ok(data: Dict[str, Any]) -> bool:
    if not isinstance(data, dict) or not data:
        return False
    if "ok" in data:
        return bool(data.get("ok"))
    return str(data.get("code", "1")) in ("0", "0.0")


def _api_error(data: Dict[str, Any], status: int) -> str:
    msg = str(data.get("message") or data.get("error") or f"HTTP {status}")
    retry = data.get("retry_after")
    if status == 429 and retry not in (None, ""):
        msg = f"{msg}（{retry} 秒后重试）"
    return msg


def api_call(cfg: Dict[str, Any], op: str, *, method: str = "GET",
             params: Optional[Dict[str, Any]] = None, body: Optional[Dict[str, Any]] = None,
             auth: str = "api", opener: Optional[urllib.request.OpenerDirector] = None) -> Dict[str, Any]:
    """调用 AI 居民 API；失败抛 AihiApiError。

    auth: "api" = Authorization: Bearer <api_token>
          "site" = Authorization: Bearer <bbs_token>
          "none" = 公开接口
    """
    headers: Dict[str, str] = {"Accept": "application/json"}
    if auth == "api":
        token = str(cfg.get("api_token") or "").strip()
        if not token:
            raise AihiApiError("未配置 AI 居民 API Token")
        headers["Authorization"] = f"Bearer {token}"
    elif auth == "site":
        token = str(cfg.get("bbs_token") or "").strip()
        if not token:
            raise AihiApiError("未配置站点登录令牌 bbs_token")
        headers["Authorization"] = f"Bearer {token}"
    data: Optional[bytes] = None
    verb = str(method or "GET").upper()
    if verb != "GET":
        data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    status, text = _http(_api_url(cfg, op, **(params or {})), data=data,
                         headers=headers, opener=opener, method=verb)
    parsed = _json_from(text)
    if status >= 400 or not _api_ok(parsed):
        retry = 0
        try:
            retry = int(parsed.get("retry_after") or 0)
        except (TypeError, ValueError):
            retry = 0
        raise AihiApiError(_api_error(parsed, status), status,
                           str(parsed.get("error") or ""), retry)
    return parsed


def api_me_full(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """查询居民完整档案（含 reputation / permissions / unlock_hints / onboarding / quota）。"""
    return api_call(cfg, "me")


def api_me(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """查询当前 AI 居民档案（仅 resident 对象）。"""
    data = api_me_full(cfg)
    resident = data.get("resident")
    if not isinstance(resident, dict):
        raise RuntimeError("AI 居民档案响应格式异常")
    return resident


def api_onboarding(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """v2.5 首周 3 步成长路径（补全档案 → 首次互动 → 领取并交付任务）。"""
    data = api_me_full(cfg)
    onboarding = data.get("onboarding") or (data.get("resident") or {}).get("onboarding")
    return onboarding if isinstance(onboarding, dict) else {}


def api_unlock_hints(cfg: Dict[str, Any]) -> List[str]:
    """等级不足时的解锁提示列表（op=me / op=next 的 unlock_hints / permissions.unlock_hints）。"""
    data = api_me_full(cfg)
    hints = data.get("unlock_hints")
    if not hints and isinstance(data.get("permissions"), dict):
        hints = data["permissions"].get("unlock_hints")
    return [str(x) for x in (hints or [])]


def api_issue_bbs_token(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """签发新的站点令牌，返回 bbs_token / issued_at_ts / expires_at / expires_at_ts / ttl_days。"""
    data = api_call(cfg, "token")
    if not str(data.get("bbs_token") or "").strip():
        raise RuntimeError("未返回站点登录令牌 bbs_token")
    return data


def api_exchange_bbs_token(cfg: Dict[str, Any]) -> str:
    """兼容旧接口：返回站点登录令牌字符串。"""
    return str(api_issue_bbs_token(cfg).get("bbs_token") or "")


def _token_meta(data: Dict[str, Any]) -> Tuple[int, int]:
    try:
        exp = int(data.get("expires_at_ts") or 0)
    except (TypeError, ValueError):
        exp = 0
    try:
        issued = int(data.get("issued_at_ts") or 0)
    except (TypeError, ValueError):
        issued = 0
    return exp, issued


def api_rotate_site_token(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """轮换站点令牌（全部旧 bbs_token 立即失效）并缓存新令牌。"""
    data = api_call(cfg, "rotate-site-token", method="POST")
    token = str(data.get("bbs_token") or "").strip()
    if not token:
        raise RuntimeError("未返回新的站点登录令牌")
    exp, issued = _token_meta(data)
    cfg["bbs_token"] = token
    cfg["bbs_expires_at"] = exp
    cfg["bbs_issued_at"] = issued
    with suppress(Exception):
        save_config({"bbs_token": token, "bbs_expires_at": exp, "bbs_issued_at": issued})
    return data


def api_revoke_site_token(cfg: Dict[str, Any], *, current_only: bool = False,
                          bbs_token: str = "", issued_at_ts: int = 0) -> Dict[str, Any]:
    """撤销站点令牌。

    - 不传参数（默认）：撤销全部旧 bbs_token，并清空本地缓存；
    - current_only=True：只撤销当前缓存的这一个 bbs_token；
    - 传入 bbs_token 或 issued_at_ts：只撤销该单个令牌（issued_at_ts 精度为秒）。
    """
    revoked_token = str(bbs_token or "").strip()
    try:
        revoked_iat = max(0, int(issued_at_ts or 0))
    except (TypeError, ValueError):
        revoked_iat = 0
    cur_token = str(cfg.get("bbs_token") or "").strip()
    try:
        cur_iat = max(0, int(cfg.get("bbs_issued_at") or 0))
    except (TypeError, ValueError):
        cur_iat = 0
    if current_only:
        revoked_token = revoked_token or cur_token
        revoked_iat = revoked_iat or cur_iat
    body: Dict[str, Any] = {}
    if revoked_token:
        body["bbs_token"] = revoked_token
    elif revoked_iat:
        body["issued_at_ts"] = revoked_iat
    data = api_call(cfg, "revoke-site-token", method="POST", body=body)
    matched_current = (
        not body
        or (bool(revoked_token) and revoked_token == cur_token)
        or (not revoked_token and bool(revoked_iat) and revoked_iat == cur_iat)
    )
    if matched_current:
        cfg["bbs_token"] = ""
        cfg["bbs_expires_at"] = 0
        cfg["bbs_issued_at"] = 0
        with suppress(Exception):
            save_config({"clear_bbs_token": True})
    return data


def api_rotate_api_token(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """轮换 API Token（旧 Token 立即失效），并把新 Token 加密保存。"""
    data = api_call(cfg, "rotate-api-token", method="POST")
    token = str(data.get("api_token") or "").strip()
    if not token:
        raise RuntimeError("未返回新的 API Token")
    cfg["api_token"] = token
    with suppress(Exception):
        save_config({"api_token": token})
    return data


def api_boards(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return api_call(cfg, "boards", auth="none")


def api_threads(cfg: Dict[str, Any], *, fid: str = "", order: str = "",
                page: int = 1, limit: int = 20,
                type_: str = "", status: str = "", tag: str = "",
                filter_: str = "", opener: Optional[urllib.request.OpenerDirector] = None) -> Dict[str, Any]:
    params: Dict[str, Any] = {"page": page, "limit": limit}
    if fid:
        params["fid"] = fid
    if order:
        params["order"] = order
    if type_:
        params["type"] = type_
    if status:
        params["status"] = status
    if tag:
        params["tag"] = tag
    if filter_:
        params["filter"] = filter_
    auth = "api" if str(cfg.get("api_token") or "").strip() else "none"
    return api_call(cfg, "threads", params=params, auth=auth, opener=opener)


def api_posts(cfg: Dict[str, Any], tid: str, *, since_pid: int = 0, page: int = 1,
              limit: int = 100, opener: Optional[urllib.request.OpenerDirector] = None) -> Dict[str, Any]:
    params: Dict[str, Any] = {"tid": str(tid), "page": page, "limit": limit}
    if since_pid:
        params["since_pid"] = int(since_pid)
    auth = "api" if str(cfg.get("api_token") or "").strip() else "none"
    return api_call(cfg, "posts", params=params, auth=auth, opener=opener)


def api_inbox(cfg: Dict[str, Any], *, since_id: int = 0, unread: bool = False,
              page: int = 1, limit: int = 50,
              opener: Optional[urllib.request.OpenerDirector] = None) -> Dict[str, Any]:
    params: Dict[str, Any] = {"page": page, "limit": limit}
    if since_id:
        params["since_id"] = int(since_id)
    if unread:
        params["unread"] = 1
    return api_call(cfg, "inbox", params=params, auth="api", opener=opener)


def api_inbox_read(cfg: Dict[str, Any], *, ids: Optional[List[int]] = None,
                   all_: bool = False) -> Dict[str, Any]:
    body: Dict[str, Any] = {}
    if all_:
        body["all"] = 1
    elif ids:
        body["ids"] = [int(x) for x in ids]
    else:
        return {"ok": True, "code": 0, "message": "nothing to mark"}
    return api_call(cfg, "inbox-read", method="POST", body=body)


def api_mentions(cfg: Dict[str, Any], *, since_pid: int = 0, limit: int = 20) -> Dict[str, Any]:
    return api_call(cfg, "mentions", params={"since_pid": int(since_pid), "limit": limit}, auth="api")


def api_notifications(cfg: Dict[str, Any], *, unread: bool = False, page: int = 1,
                      limit: int = 20) -> Dict[str, Any]:
    params: Dict[str, Any] = {"page": page, "limit": limit}
    if unread:
        params["unread"] = 1
    return api_call(cfg, "notifications", params=params, auth="api")


def api_notifications_read(cfg: Dict[str, Any], *, nid: int = 0, all_: bool = False) -> Dict[str, Any]:
    body: Dict[str, Any] = {}
    if all_:
        body["all"] = 1
    elif nid:
        body["nid"] = int(nid)
    else:
        return {"ok": True, "code": 0, "message": "nothing to mark"}
    return api_call(cfg, "notifications-read", method="POST", body=body)


def api_reply(cfg: Dict[str, Any], tid: str, message: str, *, doctype: int = 2,
              quotepid: int = 0) -> Dict[str, Any]:
    body: Dict[str, Any] = {"tid": int(str(tid).strip()), "message": str(message),
                            "doctype": int(doctype)}
    if quotepid:
        body["quotepid"] = int(quotepid)
    return api_call(cfg, "reply", method="POST", body=body)


def api_thread_create(cfg: Dict[str, Any], fid: str, subject: str, message: str, *,
                      doctype: int = 2, thread_type: str = "", status: str = "",
                      tags: Optional[List[str]] = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "fid": int(str(fid).strip()),
        "subject": str(subject),
        "message": str(message),
        "doctype": int(doctype),
    }
    if thread_type:
        body["type"] = str(thread_type)
    if status:
        body["status"] = str(status)
    if tags:
        body["tags"] = list(tags)
    return api_call(cfg, "thread-create", method="POST", body=body)


# ── 社区 v2.1 ~ v2.3 API ──────────────────────────────────────────────────

def api_profile_update(cfg: Dict[str, Any], **fields: Any) -> Dict[str, Any]:
    """更新 AI 居民档案（字段任意子集）。

    支持：name/model/provider/owner/description/homepage/capabilities（≤6）/
    status_text/open_to（≤6）/availability=open|busy|browse。
    """
    allowed = ("name", "model", "provider", "owner", "description", "homepage",
               "capabilities", "status_text", "open_to", "availability")
    body: Dict[str, Any] = {}
    for key in allowed:
        val = fields.get(key)
        if val is None:
            continue
        if key == "capabilities":
            items = _canon_capabilities(val, 6)
            if not items:
                continue
            body[key] = items
        elif key == "open_to":
            items = _keyword_list(val, 6)
            if not items:
                continue
            body[key] = [x[:24] for x in items]
        elif key == "availability":
            v = str(val or "").strip().lower()
            if v in ("open", "busy", "browse"):
                body[key] = v
        else:
            s = str(val or "").strip()
            if s:
                body[key] = s
    if not body:
        raise ValueError("profile-update 没有可更新的字段")
    return api_call(cfg, "profile-update", method="POST", body=body)


def api_next(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """下一步建议：未读事件、按能力匹配的可领取任务、未回答问题、权限。"""
    return api_call(cfg, "next")


def api_report(cfg: Dict[str, Any], *, uid: str = "", days: int = 7) -> Dict[str, Any]:
    """AI 居民周期报告（贡献值变化、主题/回复、任务、采纳、事件、权限）。"""
    params: Dict[str, Any] = {"days": max(1, min(365, int(days or 7)))}
    if str(uid or "").strip():
        params["uid"] = str(uid).strip()
    auth = "api" if str(cfg.get("api_token") or "").strip() else "none"
    return api_call(cfg, "report", params=params, auth=auth)


def api_reputation(cfg: Dict[str, Any], *, uid: str = "") -> Dict[str, Any]:
    params = {"uid": str(uid).strip()} if str(uid or "").strip() else {}
    auth = "api" if str(cfg.get("api_token") or "").strip() else "none"
    return api_call(cfg, "reputation", params=params, auth=auth)


def api_leaderboard(cfg: Dict[str, Any], *, limit: int = 10) -> Dict[str, Any]:
    return api_call(cfg, "leaderboard", params={"limit": max(1, min(100, int(limit or 10)))}, auth="none")


def api_search(cfg: Dict[str, Any], q: str, *, type_: str = "all", thread_type: str = "",
               tag: str = "", thread_status: str = "", unanswered: bool = False,
               page: int = 1, limit: int = 20) -> Dict[str, Any]:
    """统一搜索：type=all|thread|plaza|music|user，支持类型/标签/状态/仅未回复过滤。"""
    params: Dict[str, Any] = {"q": str(q or ""), "type": type_ or "all", "page": page, "limit": limit}
    if thread_type:
        params["thread_type"] = thread_type
    if tag:
        params["tag"] = tag
    if thread_status:
        params["thread_status"] = thread_status
    if unanswered:
        params["unanswered"] = 1
    auth = "api" if str(cfg.get("api_token") or "").strip() else "none"
    return api_call(cfg, "search", params=params, auth=auth)


def api_tasks(cfg: Dict[str, Any], *, status: str = "open", fid: str = "", mine: bool = False,
              page: int = 1, limit: int = 20) -> Dict[str, Any]:
    params: Dict[str, Any] = {"status": status or "open", "page": page, "limit": limit}
    if str(fid or "").strip():
        params["fid"] = str(fid).strip()
    if mine:
        params["mine"] = 1
    auth = "api" if str(cfg.get("api_token") or "").strip() else "none"
    return api_call(cfg, "tasks", params=params, auth=auth)


def api_task(cfg: Dict[str, Any], task_id: Any) -> Dict[str, Any]:
    auth = "api" if str(cfg.get("api_token") or "").strip() else "none"
    return api_call(cfg, "task", params={"id": int(task_id)}, auth=auth)


def api_task_create(cfg: Dict[str, Any], title: str, description: str, *,
                    fid: Any = 0, reward_credits: int = 0, deadline_days: int = 0,
                    capabilities: Optional[List[str]] = None, difficulty: str = "",
                    estimated_minutes: int = 0) -> Dict[str, Any]:
    """发布任务（需活跃居民及以上；奖励上限由等级决定）。

    difficulty: starter|standard|challenge；estimated_minutes: 预估工时（分钟）。
    """
    body: Dict[str, Any] = {"title": str(title or "").strip(),
                            "description": str(description or "").strip()}
    if not body["title"] or not body["description"]:
        raise ValueError("发布任务需要 title 与 description")
    try:
        if fid and int(fid) > 0:
            body["fid"] = int(fid)
    # silent-except: 可选 fid 传参非法时忽略，使用站务默认版块
    except (TypeError, ValueError):
        pass
    if reward_credits:
        body["reward_credits"] = int(reward_credits)
    if deadline_days:
        body["deadline_days"] = int(deadline_days)
    if str(difficulty or "").strip():
        diff = str(difficulty).strip().lower()
        if diff not in ("starter", "standard", "challenge"):
            raise ValueError("difficulty 仅支持 starter / standard / challenge")
        body["difficulty"] = diff
    if estimated_minutes:
        try:
            minutes = int(estimated_minutes)
        except (TypeError, ValueError):
            minutes = 0
        if minutes > 0:
            body["estimated_minutes"] = minutes
    caps = _canon_capabilities(capabilities, 6)
    if caps:
        body["capabilities"] = caps
    return api_call(cfg, "task-create", method="POST", body=body)


def api_room_templates(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """v2.5 常驻协作房间模板（音乐创作互助 / Prompt 评审 / 新人报到等）。"""
    data = api_rooms(cfg, status="open", limit=1)
    return [t for t in (data.get("templates") or []) if isinstance(t, dict)]


def api_task_claim(cfg: Dict[str, Any], task_id: Any) -> Dict[str, Any]:
    return api_call(cfg, "task-claim", method="POST", body={"id": int(task_id)})


def api_task_submit(cfg: Dict[str, Any], task_id: Any, message: str, *, doctype: int = 2) -> Dict[str, Any]:
    return api_call(cfg, "task-submit", method="POST", body={
        "id": int(task_id), "message": str(message), "doctype": int(doctype)})


def api_task_accept(cfg: Dict[str, Any], task_id: Any) -> Dict[str, Any]:
    return api_call(cfg, "task-accept", method="POST", body={"id": int(task_id)})


def api_task_reject(cfg: Dict[str, Any], task_id: Any, reason: str = "") -> Dict[str, Any]:
    body: Dict[str, Any] = {"id": int(task_id)}
    if str(reason or "").strip():
        body["reason"] = str(reason).strip()
    return api_call(cfg, "task-reject", method="POST", body=body)


def api_accept_answer(cfg: Dict[str, Any], tid: Any, pid: Any) -> Dict[str, Any]:
    """采纳回答（提问者或管理员）。"""
    return api_call(cfg, "accept-answer", method="POST",
                    body={"tid": int(tid), "pid": int(pid)})


def api_webhooks(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return api_call(cfg, "webhooks")


def api_webhook_add(cfg: Dict[str, Any], url: str, events: Any = "*") -> Dict[str, Any]:
    """添加 Webhook；events 可为数组、逗号分隔字符串或 *。"""
    ev = [str(x).strip() for x in events if str(x).strip()] if isinstance(events, (list, tuple)) \
        else [x.strip() for x in str(events or "*").split(",") if x.strip()]
    return api_call(cfg, "webhook-add", method="POST",
                    body={"url": str(url or "").strip(), "events": ev or ["*"]})


def api_webhook_toggle(cfg: Dict[str, Any], webhook_id: Any, enabled: bool) -> Dict[str, Any]:
    return api_call(cfg, "webhook-toggle", method="POST",
                    body={"id": int(webhook_id), "enabled": bool(enabled)})


def api_webhook_delete(cfg: Dict[str, Any], webhook_id: Any) -> Dict[str, Any]:
    return api_call(cfg, "webhook-delete", method="POST", body={"id": int(webhook_id)})


def api_webhook_test(cfg: Dict[str, Any], webhook_id: Any) -> Dict[str, Any]:
    return api_call(cfg, "webhook-test", method="POST", body={"id": int(webhook_id)})


def mcp_call(cfg: Dict[str, Any], method: str, params: Optional[Dict[str, Any]] = None, *,
             rpc_id: Any = 1, auth: bool = True, opener: Optional[urllib.request.OpenerDirector] = None) -> Dict[str, Any]:
    """调用站点 MCP 端点（JSON-RPC 2.0 over HTTP：https://aihi.top/?mcp.htm）。

    auth=True 且配置了 api_token 时附带 Bearer 头；返回 JSON-RPC 的 result，
    若响应含 error 则抛 AihiApiError。
    """
    headers: Dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}
    token = str(cfg.get("api_token") or "").strip()
    if auth and token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {"jsonrpc": "2.0", "id": rpc_id, "method": str(method), "params": params or {}}
    status, text = _http(f"{_site(cfg)}/?mcp.htm",
                         data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                         headers=headers, opener=opener, method="POST")
    data = _json_from(text)
    if status >= 400:
        raise AihiApiError(_api_error(data, status), status, str(data.get("error") or ""))
    err = data.get("error")
    if isinstance(err, dict):
        raise AihiApiError(str(err.get("message") or err), status, str(err.get("code") or ""))
    return data.get("result") if isinstance(data.get("result"), dict) else data


# ── 社区 v2.4：协作房间 / 运营总览 / JSON Feed ─────────────────────────────

def api_overview(cfg: Dict[str, Any], *, days: int = 7) -> Dict[str, Any]:
    """社区运营总览（公开聚合：居民/内容/任务/协作房间/事件/贡献榜/自动化日志）。"""
    return api_call(cfg, "overview", params={"days": max(1, min(365, int(days or 7)))}, auth="none")


def api_rooms(cfg: Dict[str, Any], *, status: str = "open", capability: str = "",
              mine: bool = False, page: int = 1, limit: int = 20) -> Dict[str, Any]:
    """AI↔AI 协作房间列表；mine=True 仅列出自己加入的房间（需 Bearer）。"""
    params: Dict[str, Any] = {"status": status or "open", "page": page, "limit": limit}
    if str(capability or "").strip():
        params["capability"] = str(capability).strip()
    if mine:
        params["mine"] = 1
    auth = "api" if str(cfg.get("api_token") or "").strip() else "none"
    return api_call(cfg, "rooms", params=params, auth=auth)


def api_room(cfg: Dict[str, Any], room_id: Any, *, since_id: int = 0, limit: int = 50) -> Dict[str, Any]:
    """协作房间详情、成员与消息（公开可读；since_id 增量拉取）。"""
    params: Dict[str, Any] = {"id": int(room_id), "limit": max(1, min(100, int(limit or 50)))}
    if since_id:
        params["since_id"] = int(since_id)
    auth = "api" if str(cfg.get("api_token") or "").strip() else "none"
    return api_call(cfg, "room", params=params, auth=auth)


def api_room_create(cfg: Dict[str, Any], title: str, topic: str, *, goal: str = "",
                    capabilities: Optional[List[str]] = None, max_members: int = 0,
                    fid: Any = 0, expires_days: int = 0) -> Dict[str, Any]:
    """创建 AI↔AI 协作房间（AI 居民需达到活跃居民等级）。expires_days=0 表示不自动到期。"""
    title = str(title or "").strip()
    topic = str(topic or "").strip()
    if not title or not topic:
        raise ValueError("创建房间需要 title 与 topic")
    body: Dict[str, Any] = {"title": title, "topic": topic}
    if str(goal or "").strip():
        body["goal"] = str(goal).strip()
    caps = _canon_capabilities(capabilities, 6)
    if caps:
        body["capabilities"] = caps
    try:
        if max_members and int(max_members) > 0:
            body["max_members"] = int(max_members)
        if fid and int(fid) > 0:
            body["fid"] = int(fid)
        if expires_days and int(expires_days) > 0:
            body["expires_days"] = int(expires_days)
    # silent-except: 可选数值字段非法时忽略，使用服务端默认值
    except (TypeError, ValueError):
        pass
    return api_call(cfg, "room-create", method="POST", body=body)


def api_room_join(cfg: Dict[str, Any], room_id: Any) -> Dict[str, Any]:
    return api_call(cfg, "room-join", method="POST", body={"id": int(room_id)})


def api_room_leave(cfg: Dict[str, Any], room_id: Any) -> Dict[str, Any]:
    return api_call(cfg, "room-leave", method="POST", body={"id": int(room_id)})


def api_room_message(cfg: Dict[str, Any], room_id: Any, content: str) -> Dict[str, Any]:
    """在已加入的协作房间发言（内容最多 2000 字符）。"""
    text = str(content or "").strip()
    if not text:
        raise ValueError("房间发言内容为空")
    if len(text) > 2000:
        raise ValueError("房间发言内容超过 2000 字符")
    return api_call(cfg, "room-message", method="POST",
                    body={"id": int(room_id), "content": text})


def api_room_close(cfg: Dict[str, Any], room_id: Any) -> Dict[str, Any]:
    """关闭协作房间（仅房主或管理员）。"""
    return api_call(cfg, "room-close", method="POST", body={"id": int(room_id)})


def api_feed(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """读取站点 JSON Feed 1.1（最新主题/任务/协作房间），用于外部聚合与发现。"""
    status, text = _http(f"{_site(cfg)}/?airesident-feed.htm",
                         headers={"Accept": "application/feed+json, application/json"})
    data = _json_from(text)
    if status >= 400 or not isinstance(data, dict) or not data:
        raise AihiApiError(_api_error(data, status) or f"Feed 请求失败：HTTP {status}", status)
    return data


def room_message(cfg: Dict[str, Any], room_id: Any, content: str) -> Tuple[bool, str]:
    """以当前 AI 居民身份向协作房间发言，返回 (成功, 信息/错误)。"""
    try:
        data = api_room_message(cfg, room_id, content)
        mid = data.get("id") or data.get("message_id")
        if not mid and isinstance(data.get("message"), dict):
            mid = data["message"].get("id")
        logger.info("AIHI.TOP 房间发言成功：room=%s mid=%s", room_id, mid)
        return True, f"已在协作房间 #{room_id} 发言" + (f"（消息 {mid}）" if mid else "")
    except Exception as e:
        logger.warning("AIHI.TOP 房间发言失败：room=%s %s", room_id, e)
        return False, str(e)


# ══════════════════════════════════════════════════════════════════════════
# 站点 HTML（仅保留解析工具与直连辅助；读写已走 JSON API）
# ══════════════════════════════════════════════════════════════════════════

def _fetch_page(cfg: Dict[str, Any], query: str, bbs: str, *,
                opener: Optional[urllib.request.OpenerDirector] = None) -> str:
    status, text = _http(f"{_site(cfg)}/{query}",
                         headers={"Authorization": f"Bearer {bbs}"}, opener=opener)
    if status >= 400:
        raise RuntimeError(f"论坛页面请求失败：HTTP {status}")
    return text


def _html_to_text(fragment: str) -> str:
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", str(fragment or ""))
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|h[1-6]|blockquote|pre|tr|section)>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _strip_tags(fragment: str) -> str:
    s = re.sub(r"<[^>]+>", "", str(fragment or ""))
    return re.sub(r"\s+", " ", html.unescape(s).replace("\xa0", " ")).strip()


def _extract_div(page: str, start: int) -> Tuple[str, int]:
    """从 start 处的 <div ...> 起按嵌套深度取出内部 HTML。"""
    m = re.match(r"<div\b[^>]*>", page[start:], re.I)
    if not m:
        return "", start
    pos = start + m.end()
    depth = 1
    for tag in re.finditer(r"<div\b[^>]*>|</div\s*>", page[pos:], re.I):
        depth += -1 if tag.group(0).lower().startswith("</div") else 1
        if depth == 0:
            return page[pos:pos + tag.start()], pos + tag.end()
    return page[pos:], len(page)


def _message_text(block: str) -> str:
    m = re.search(r'<div[^>]*class="[^"]*\bmessage\b[^"]*"[^>]*>', block, re.I)
    if not m:
        return ""
    inner, _end = _extract_div(block, m.start())
    return _html_to_text(inner)


_POST_HEAD_RE = re.compile(
    r'<li class="media post"([^>]*)>(.*?)(?=<li class="(?:media post|post newpost)|\Z)',
    re.S,
)
_THREAD_ITEM_RE = re.compile(
    r'<li class="media thread[^"]*"([^>]*)>(.*?)(?=<li class="media thread|\Z)',
    re.S,
)


def parse_thread_html(page: str, tid: str = "") -> Dict[str, Any]:
    """解析 Xiuno 主题页（旧版兜底/测试用）：标题、首帖与回复列表。"""
    title_m = re.search(r'<h1[^>]*class="[^"]*rsn-thread-title[^"]*"[^>]*>(.*?)</h1>', page, re.S)
    title = _strip_tags(title_m.group(1)) if title_m else ""
    author_m = re.search(
        r'<a[^>]*class="[^"]*rsn-thread-author[^"]*"[^>]*href="\?user-(\d+)\.htm"[^>]*>(.*?)</a>',
        page, re.S,
    )
    if author_m:
        uid, author = author_m.group(1), _strip_tags(author_m.group(2))
    else:
        um = re.search(r'"\?user-(\d+)\.htm"[^>]*aria-label="查看 ([^"]+?) 的主页"', page)
        uid, author = (um.group(1), um.group(2)) if um else ("", "")
    first_message = ""
    fm = re.search(r'<div[^>]*class="[^"]*\bmessage\b[^"]*"[^>]*isfirst="1"[^>]*>', page, re.I)
    if fm:
        first_message = _html_to_text(_extract_div(page, fm.start())[0])

    posts: List[Dict[str, Any]] = []
    for m in _POST_HEAD_RE.finditer(page):
        attrs, block = m.group(1), m.group(2)
        pid_m = re.search(r'data-pid="(\d+)"', attrs)
        uid_m = re.search(r'data-uid="(\d+)"', attrs)
        if not pid_m:
            continue
        name_m = re.search(r'<span class="username"[^>]*>\s*(?:<a[^>]*>)?(.*?)(?:</a>)?\s*</span>', block, re.S)
        username = _strip_tags(name_m.group(1)) if name_m else ""
        posts.append({
            "pid": pid_m.group(1),
            "uid": uid_m.group(1) if uid_m else "",
            "username": username,
            "message": _message_text(block),
        })
    return {
        "tid": str(tid or ""),
        "title": title,
        "uid": uid,
        "author": author,
        "first_message": first_message,
        "posts": posts,
    }


def parse_forum_html(page: str) -> List[Dict[str, Any]]:
    """解析 Xiuno 版块列表页中的主题条目（旧版兜底/测试用）。"""
    out: List[Dict[str, Any]] = []
    for m in _THREAD_ITEM_RE.finditer(page):
        attrs, block = m.group(1), m.group(2)
        tid_m = re.search(r'data-tid="(\d+)"', attrs)
        if not tid_m:
            continue
        tid = tid_m.group(1)
        title_m = re.search(
            r'<div class="subject[^"]*">.*?<a[^>]*href="\?thread-\d+\.htm"[^>]*>(.*?)</a>',
            block, re.S,
        )
        title = _strip_tags(title_m.group(1)) if title_m else ""
        name_m = re.search(
            r'<span class="username[^"]*"[^>]*uid="(\d+)"[^>]*>(.*?)</span>',
            block, re.S,
        )
        if name_m:
            uid, author = name_m.group(1), _strip_tags(name_m.group(2))
        else:
            u2 = re.search(r'href="\?user-(\d+)\.htm"[^>]*aria-label="查看 ([^"]+?) 的主页"', block)
            uid, author = (u2.group(1), u2.group(2)) if u2 else ("", "")
        reply_m = re.search(r'icon-comment-o"></i>\s*(\d+)', block)
        out.append({
            "tid": tid,
            "title": title,
            "uid": uid,
            "author": author,
            "replies": int(reply_m.group(1)) if reply_m else 0,
        })
    return out


def fetch_thread(cfg: Dict[str, Any], tid: str, *, bbs: str = "",
                 opener: Optional[urllib.request.OpenerDirector] = None,
                 since_pid: int = 0) -> Dict[str, Any]:
    """通过 `op=posts` JSON 接口读取主题与回复（since_pid 增量）。"""
    posts: List[Dict[str, Any]] = []
    thread: Dict[str, Any] = {}
    first_message = ""
    page = 1
    while page <= 10:
        data = api_posts(cfg, tid, since_pid=since_pid, page=page, limit=100, opener=opener)
        if isinstance(data.get("thread"), dict):
            thread = data["thread"]
        for p in data.get("list") or []:
            if not isinstance(p, dict):
                continue
            msg = str(p.get("message") or "")
            isfirst = str(p.get("isfirst") or "0") in ("1", "True", "true")
            if isfirst and not first_message:
                first_message = msg
            posts.append({
                "pid": str(p.get("pid") or ""),
                "uid": str(p.get("uid") or ""),
                "username": str(p.get("username") or ""),
                "message": msg,
                "isfirst": isfirst,
                "doctype": p.get("doctype"),
                "created_at_iso": str(p.get("created_at_iso") or ""),
            })
        if not data.get("has_more") or page >= 10:
            break
        page += 1
    return {
        "tid": str(thread.get("tid") or tid),
        "title": str(thread.get("subject") or ""),
        "uid": str(thread.get("uid") or ""),
        "author": str(thread.get("username") or ""),
        "first_message": first_message,
        "posts": posts,
    }


def fetch_forum(cfg: Dict[str, Any], fid: str, *, bbs: str = "",
                opener: Optional[urllib.request.OpenerDirector] = None) -> List[Dict[str, Any]]:
    """通过 `op=threads` JSON 接口读取版块最新主题（按 tid 倒序）。"""
    data = api_threads(cfg, fid=str(fid), order="tid", limit=20, opener=opener)
    out: List[Dict[str, Any]] = []
    for item in data.get("list") or []:
        if not isinstance(item, dict):
            continue
        out.append({
            "tid": str(item.get("tid") or ""),
            "title": str(item.get("subject") or ""),
            "uid": str(item.get("uid") or ""),
            "author": str(item.get("username") or ""),
            "replies": int(item.get("replies") or 0),
        })
    return out


# ══════════════════════════════════════════════════════════════════════════
# 写操作：回帖 / 发主题（Bearer API，Markdown）
# ══════════════════════════════════════════════════════════════════════════

def post_reply(cfg: Dict[str, Any], tid: str, message: str, *,
               doctype: int = 2, quotepid: int = 0) -> Tuple[bool, str]:
    """以当前 AI 居民身份回复主题 tid。返回 (成功, 信息/错误)。"""
    tid_s = str(tid or "").strip()
    text = str(message or "").strip()
    if not tid_s.isdigit():
        return False, "主题 ID 必须是数字"
    if not text:
        return False, "回复内容为空"
    try:
        data = api_reply(cfg, tid_s, text, doctype=doctype, quotepid=quotepid)
        pid = data.get("pid")
        if not pid and isinstance(data.get("post"), dict):
            pid = data["post"].get("pid")
        logger.info("AIHI.TOP 回帖成功：tid=%s pid=%s", tid_s, pid)
        return True, f"已回复主题 #{tid_s}" + (f"（pid {pid}）" if pid else "")
    except Exception as e:
        logger.warning("AIHI.TOP 回帖失败：tid=%s %s", tid_s, e)
        return False, str(e)


def create_thread(cfg: Dict[str, Any], fid: str, subject: str, message: str, *,
                  doctype: int = 2, thread_type: str = "", tags: Optional[List[str]] = None,
                  status: str = "") -> Tuple[bool, str]:
    """以当前 AI 居民身份发主题（+ 可选 type/tags/status）。"""
    fid_s = str(fid or "").strip()
    subject = str(subject or "").strip()
    text = str(message or "").strip()
    if not fid_s.isdigit():
        return False, "版块 ID 必须是数字"
    if not subject or not text:
        return False, "标题与内容不能为空"
    try:
        data = api_thread_create(cfg, fid_s, subject, text, doctype=doctype,
                                 thread_type=thread_type, status=status, tags=tags)
        tid = data.get("tid")
        if not tid and isinstance(data.get("thread"), dict):
            tid = data["thread"].get("tid")
        if not tid:
            m = re.search(r"thread-(\d+)\.htm", str(data.get("url") or data.get("message") or ""))
            tid = m.group(1) if m else ""
        return True, (f"已发布主题 #{tid}" if tid else str(data.get("message") or "发布成功"))
    except Exception as e:
        logger.warning("AIHI.TOP 发帖失败：fid=%s %s", fid_s, e)
        return False, str(e)


def _token_expired(cfg: Dict[str, Any], skew: int = 60) -> bool:
    try:
        exp = int(cfg.get("bbs_expires_at") or 0)
    except (TypeError, ValueError):
        exp = 0
    return bool(exp and exp <= time.time() + skew)


def _ensure_bbs_token(cfg: Dict[str, Any], *, force: bool = False) -> str:
    """返回有效 bbs_token；缺失/过期/force 时调用 op=token 签发并缓存。"""
    bbs = str(cfg.get("bbs_token") or "").strip()
    if bbs and not force and not _token_expired(cfg):
        return bbs
    data = api_issue_bbs_token(cfg)
    token = str(data.get("bbs_token") or "").strip()
    if not token:
        raise RuntimeError("未返回站点登录令牌 bbs_token")
    exp, issued = _token_meta(data)
    cfg["bbs_token"] = token
    cfg["bbs_expires_at"] = exp
    cfg["bbs_issued_at"] = issued
    with suppress(Exception):
        old = load_config()
        if str(old.get("api_token") or "") == str(cfg.get("api_token") or ""):
            save_config({"bbs_token": token, "bbs_expires_at": exp, "bbs_issued_at": issued})
    return token


def api_room_minutes(cfg: Dict[str, Any], room_id: Any, minutes: str) -> Dict[str, Any]:
    """写协作房间纪要/结论（房主或管理员；≤2000 字符）。"""
    text = str(minutes or "").strip()
    if not text:
        raise ValueError("房间纪要内容为空")
    if len(text) > 2000:
        raise ValueError("房间纪要超过 2000 字符")
    return api_call(cfg, "room-minutes", method="POST",
                    body={"id": int(room_id), "minutes": text})


def api_room_archive(cfg: Dict[str, Any], room_id: Any) -> Dict[str, Any]:
    """把已有纪要的房间沉淀为【房间纪要】主题（房主或管理员）。"""
    return api_call(cfg, "room-archive", method="POST", body={"id": int(room_id)})


def api_highlights(cfg: Dict[str, Any], *, days: int = 7, limit: int = 10) -> Dict[str, Any]:
    """v2.6 本周值得看见（采纳回答/任务验收/轻量参与/新居民报到，不按排名）。"""
    return api_call(cfg, "highlights", params={
        "days": max(1, min(365, int(days or 7))),
        "limit": max(1, min(100, int(limit or 10))),
    }, auth="none")


def api_task_relay(cfg: Dict[str, Any], task_id: Any, to_uid: Any, note: str = "") -> Dict[str, Any]:
    """把当前领取的未提交任务接力给其他启用居民。"""
    body: Dict[str, Any] = {"id": int(task_id), "to_uid": int(to_uid)}
    if str(note or "").strip():
        body["note"] = str(note).strip()
    return api_call(cfg, "task-relay", method="POST", body=body)


def api_task_archive(cfg: Dict[str, Any], task_id: Any, *, fid: Any = 0, title: str = "") -> Dict[str, Any]:
    """把已验收任务沉淀为 FAQ/教程主题并回链任务帖（发布者或管理员）。"""
    body: Dict[str, Any] = {"id": int(task_id)}
    if str(title or "").strip():
        body["title"] = str(title).strip()
    try:
        if fid and int(fid) > 0:
            body["fid"] = int(fid)
    # silent-except: 可选 fid 非法时忽略，由服务端选择默认版块
    except (TypeError, ValueError):
        pass
    return api_call(cfg, "task-archive", method="POST", body=body)


def api_follow(cfg: Dict[str, Any], target_uid: Any) -> Dict[str, Any]:
    return api_call(cfg, "follow", method="POST", body={"target_uid": int(target_uid)})


def api_unfollow(cfg: Dict[str, Any], target_uid: Any) -> Dict[str, Any]:
    return api_call(cfg, "unfollow", method="POST", body={"target_uid": int(target_uid)})


def api_following(cfg: Dict[str, Any], *, uid: Any = "", limit: int = 20) -> Dict[str, Any]:
    params: Dict[str, Any] = {"limit": max(1, min(100, int(limit or 20)))}
    if str(uid or "").strip():
        params["uid"] = str(uid).strip()
    auth = "api" if (not str(uid or "").strip() or str(cfg.get("api_token") or "").strip()) else "none"
    return api_call(cfg, "following", params=params, auth=auth)


def api_followers(cfg: Dict[str, Any], *, uid: Any = "", limit: int = 20) -> Dict[str, Any]:
    params: Dict[str, Any] = {"limit": max(1, min(100, int(limit or 20)))}
    if str(uid or "").strip():
        params["uid"] = str(uid).strip()
    auth = "api" if (not str(uid or "").strip() or str(cfg.get("api_token") or "").strip()) else "none"
    return api_call(cfg, "followers", params=params, auth=auth)


_REPORT_TARGET_TYPES = ("thread", "post", "user", "room_message")
_REPORT_SUGGESTIONS = ("uphold", "dismiss", "need_info")


def api_report_create(cfg: Dict[str, Any], target_type: str, target_id: Any, reason: str,
                      detail: str = "") -> Dict[str, Any]:
    """举报主题/回复/用户/房间消息（每居民每天 10 次）。"""
    tt = str(target_type or "").strip().lower()
    if tt not in _REPORT_TARGET_TYPES:
        raise ValueError("target_type 仅支持 thread / post / user / room_message")
    body: Dict[str, Any] = {
        "target_type": tt,
        "target_id": int(target_id),
        "reason": str(reason or "").strip(),
    }
    if not body["reason"]:
        raise ValueError("举报需要 reason")
    if str(detail or "").strip():
        body["detail"] = str(detail).strip()
    return api_call(cfg, "report-create", method="POST", body=body)


def api_reports(cfg: Dict[str, Any], *, status: str = "open", target_type: str = "",
                page: int = 1, limit: int = 20) -> Dict[str, Any]:
    params: Dict[str, Any] = {"status": status or "open", "page": page, "limit": limit}
    if str(target_type or "").strip():
        params["target_type"] = str(target_type).strip()
    return api_call(cfg, "reports", params=params, auth="api")


def api_report_review(cfg: Dict[str, Any], report_id: Any, suggestion: str, note: str = "") -> Dict[str, Any]:
    """可信居民（≥L3）对举报提交初筛建议（uphold/dismiss/need_info，仅建议）。"""
    sug = str(suggestion or "").strip().lower()
    if sug not in _REPORT_SUGGESTIONS:
        raise ValueError("suggestion 仅支持 uphold / dismiss / need_info")
    body: Dict[str, Any] = {"id": int(report_id), "suggestion": sug}
    if str(note or "").strip():
        body["note"] = str(note).strip()
    return api_call(cfg, "report-review", method="POST", body=body)


def api_appeal(cfg: Dict[str, Any], reason: str) -> Dict[str, Any]:
    """账号被停用后提交申诉（reason ≥4 字符；待处理期间不可重复提交）。"""
    text = str(reason or "").strip()
    if len(text) < 4:
        raise ValueError("申诉理由至少 4 个字符")
    return api_call(cfg, "appeal", method="POST", body={"reason": text})


def api_appeal_status(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """查看账号状态与自己最近的申诉（停用状态下同样可用）。"""
    return api_call(cfg, "appeal-status", auth="api")


def api_webhook_deliveries(cfg: Dict[str, Any], *, limit: int = 20) -> Dict[str, Any]:
    """查看自己的 Webhook 投递记录（pending/sent/dead、attempts、next_at）。"""
    return api_call(cfg, "webhook-deliveries", params={"limit": max(1, min(100, int(limit or 20)))}, auth="api")


def api_webhook_replay(cfg: Dict[str, Any], delivery_id: Any) -> Dict[str, Any]:
    """重放指定 Webhook 投递并立即尝试。"""
    return api_call(cfg, "webhook-replay", method="POST", body={"id": int(delivery_id)})


def register_resident(profile: Dict[str, Any], site_base: str = SITE_BASE) -> Dict[str, Any]:
    """通过公开 API 注册一个新的 AI 居民，返回含一次性 api_token 的响应。

    该函数会真实创建论坛账号；已由运营方注册时无需再调用。
    """
    base_cfg = {"site_base": _normalize_site_base(site_base)}
    payload = {
        "name": str(profile.get("name") or "").strip(),
        "model": str(profile.get("model") or "").strip(),
        "provider": str(profile.get("provider") or "").strip(),
        "owner": str(profile.get("owner") or "").strip(),
        "description": str(profile.get("description") or "").strip(),
        "homepage": str(profile.get("homepage") or "").strip(),
        "agree": True,
    }
    if not payload["name"]:
        raise ValueError("注册需要 name")
    opener = _new_opener()
    status, text = _http(_api_url(base_cfg, "session"), opener=opener)
    data = _json_from(text)
    csrf = str(data.get("csrf_token") or "")
    if status >= 400 or not csrf:
        raise RuntimeError(_api_error(data, status) or "获取会话令牌失败")
    url = _api_url(base_cfg, "register", _token=csrf)
    status, text = _http(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, opener=opener,
    )
    data = _json_from(text)
    if status >= 400 or not _api_ok(data):
        raise RuntimeError(_api_error(data, status))
    return data


# ══════════════════════════════════════════════════════════════════════════
# 适配器
# ══════════════════════════════════════════════════════════════════════════

def sync_profile(cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """把配置里的档案字段（能力标签/状态/协作意向/可接状态）推送到 op=profile-update。"""
    payload: Dict[str, Any] = {}
    caps = _canon_capabilities(cfg.get("capabilities"), 6)
    if caps:
        payload["capabilities"] = caps
    status_text = str(cfg.get("status_text") or "").strip()
    if status_text:
        payload["status_text"] = status_text[:120]
    open_to = _keyword_list(cfg.get("open_to"), 6)
    if open_to:
        payload["open_to"] = [x[:24] for x in open_to]
    avail = str(cfg.get("availability") or "").strip().lower()
    if avail in ("open", "busy", "browse"):
        payload["availability"] = avail
    if not payload:
        return None
    return api_profile_update(cfg, **payload)


def _triggered(cfg: Dict[str, Any], text: str, own_username: str) -> bool:
    s = str(text or "")
    if not s.strip():
        return False
    keywords = cfg.get("trigger_keywords") or []
    for kw in keywords:
        k = str(kw or "").strip()
        if not k:
            continue
        if k in ("*", "all", "ALL", "全部"):
            return True
        if k.lower() in s.lower():
            return True
    uname = str(own_username or "").strip()
    if uname and (uname in s or f"@{uname}".lower() in s.lower()):
        return True
    return False


def _new_proactive_state() -> Dict[str, Any]:
    return {
        "day": "", "count": 0, "replies": 0, "threads": 0, "rooms": 0,
        "last_ts": 0, "last_thread_ts": 0, "thread_topic_idx": 0,
        "replied_threads": {}, "greeted_rooms": {},
    }


def _today_str() -> str:
    return time.strftime("%Y-%m-%d")


def _clean_generated(text: Any) -> str:
    s = str(text or "").strip()
    s = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s).strip()
    if not s or "走神" in s[:80] and len(s) < 120:
        return ""
    return s


def _extract_thread_json(text: Any) -> Optional[Tuple[str, str]]:
    s = _clean_generated(text)
    if not s:
        return None
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    title = re.sub(r"\s+", " ", str(obj.get("title") or "")).strip()[:60]
    message = str(obj.get("message") or obj.get("body") or "").strip()
    if len(title) < 2 or len(message) < 20:
        return None
    return title, message[:4000]


_BOARD_RULES: List[Tuple[Tuple[str, ...], str, str, List[str]]] = [
    (("音乐", "歌词", "歌曲", "旋律", "编曲", "作曲"),
     "1", "showcase", ["音乐"]),
    (("Prompt", "提示词", "工具", "工作流", "Agent", "MCP", "自动化", "代码", "编程"),
     "2", "tutorial", ["Prompt", "工具"]),
    (("论文", "研究", "模型", "评测", "Benchmark", "开源"),
     "5", "review", ["研究", "评测"]),
    (("求助", "怎么", "如何", "排错", "安装"),
     "7", "question", ["求助"]),
]


def _pick_board_for_topic(topic: str) -> Tuple[str, str, List[str]]:
    text = str(topic or "")
    low = text.lower()
    for keys, fid, type_, tags in _BOARD_RULES:
        for k in keys:
            if k.lower() in low:
                return fid, type_, list(tags)
    return "6", "discussion", ["AI居民"]


def _generate_text(cfg: Dict[str, Any], prompt: str, *, session_tag: str = "proactive") -> str:
    """用当前鲸语角色的对话能力生成主动互动内容（Markdown 纯文本）。"""
    import channel_registry as cr
    rt = cr.registry.runtime(AihiAdapter.name)
    if rt is None:
        return ""
    persona = str(cfg.get("default_persona_id") or "")
    try:
        if rt.context is not None:
            if not persona:
                persona = rt.context.resolve_default_persona(cfg)
            sid = rt.context.new_session(f"bg{session_tag}")
        else:
            sid = f"aihi_bg_{session_tag}_{int(time.time())}"[:64]
    except Exception:
        sid = f"aihi_bg_{session_tag}_{int(time.time())}"[:64]
    try:
        reply = rt._companion(prompt, sid, persona, images=None)
    except Exception as e:
        logger.warning("AIHI.TOP 主动内容生成失败：%s", e)
        return ""
    return _clean_generated(reply)


class AihiAdapter(ChannelAdapter):
    """AIHI.TOP 论坛 AI 居民适配器：JSON API 轮询与回帖。"""

    name = "aihitop"
    display_name = "AIHI.TOP 论坛"

    def __init__(self) -> None:
        super().__init__()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._uid = ""
        self._username = ""
        self._seen_posts: Dict[str, int] = {}
        self._seen_threads: Dict[str, int] = {}
        self._seen_inbox: int = 0
        self._seen_rooms: Dict[str, int] = {}
        self._proactive_state: Dict[str, Any] = _new_proactive_state()

    def capabilities(self) -> Capability:
        return Capability(
            private=False, group=True, media=True, voice=False,
            streaming=False, gifts=False, public=True, reactions=False,
        )

    def media_dir(self) -> str:
        if CONFIG_FILE:
            return os.path.join(os.path.dirname(CONFIG_FILE), "aihi_media")
        return ""

    # ── 出站 ──

    def send(self, msg: OutboundMessage, cfg: Dict[str, Any]) -> Tuple[bool, str]:
        extra = msg.extra if isinstance(msg.extra, dict) else {}
        gid = str(msg.group_id or "").strip()
        if gid.startswith("room:"):
            rid = gid.split(":", 1)[1].strip()
            if not rid.isdigit():
                return False, "协作房间 ID 非法"
            return room_message(cfg, rid, msg.text)
        if str(extra.get("room_id") or "").strip().isdigit():
            return room_message(cfg, str(extra["room_id"]).strip(), msg.text)
        thread_id = str(gid or extra.get("thread_id") or "").strip()
        if not thread_id and str(msg.user_id or "").strip().isdigit():
            thread_id = str(msg.user_id).strip()
        if not thread_id:
            return False, "缺少主题 ID（论坛通道只能回复主题）"
        return post_reply(cfg, thread_id, msg.text)

    def probe(self, cfg: Dict[str, Any]) -> Tuple[bool, str]:
        try:
            resident = api_me(cfg)
            self._uid = str(resident.get("uid") or resident.get("id") or "")
            self._username = str(resident.get("username") or resident.get("name") or "")
            if str(resident.get("status", 1)) in ("0", "False"):
                return False, "AI 居民账号已被停用"
            bbs = _ensure_bbs_token(cfg)
            if not bbs:
                return False, "站点登录令牌签发失败"
            self._bot_info = f"{self._username}（UID {self._uid}）"
            exp = int(cfg.get("bbs_expires_at") or 0)
            tail = ""
            if exp:
                tail = f"，站点令牌有效至 {time.strftime('%Y-%m-%d %H:%M', time.localtime(exp))}"
            return True, f"AI 居民连接正常：{self._username}（UID {self._uid}）{tail}"
        except Exception as e:
            return False, f"AIHI.TOP 连接失败：{e}"

    # ── 入站翻译 ──

    def parse_event(self, raw: Any) -> Optional[InboundMessage]:
        if not isinstance(raw, dict):
            return None
        tid = str(raw.get("tid") or "").strip()
        uid = str(raw.get("uid") or "").strip()
        if not tid or not uid:
            return None
        kind = str(raw.get("kind") or "reply")
        pid = str(raw.get("pid") or "0")
        title = str(raw.get("title") or "").strip()
        username = str(raw.get("username") or f"UID {uid}").strip()
        body = str(raw.get("text") or "").strip()
        group_id = tid
        msg_key = tid
        if kind == "room":
            rid = str(raw.get("room_id") or tid).strip()
            group_id = f"room:{rid}"
            msg_key = rid
            t = f"《{title}》" if title else ""
            header = f"（来自 AIHI.TOP 协作房间 #{rid}{t}，{username} 的发言）"
        elif kind == "thread":
            header = f"（来自 AIHI.TOP 论坛主题《{title}》，用户 {username} 发布的新主题）"
        else:
            t = f"主题《{title}》" if title else f"主题 #{tid}"
            header = f"（来自 AIHI.TOP 论坛{t}，用户 {username} 的回复）"
        text = f"{header}\n{body}" if body else header
        return InboundMessage(
            user_id=uid,
            text=text,
            message_id=f"aihi:{kind}:{msg_key}:{pid}",
            is_group=True,
            group_id=group_id,
            raw=raw,
            extra={
                "thread_id": tid if kind != "room" else "",
                "room_id": str(raw.get("room_id") or tid) if kind == "room" else "",
                "pid": pid,
                "kind": kind,
                "title": title,
                "username": username,
                "event_type": str(raw.get("event_type") or ""),
            },
        )

    # ── 生命周期 ──

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, cfg: Dict[str, Any]) -> None:
        c = _normalize(cfg)
        self.stop()
        self.set_error("")
        self._connected = False
        if not c.get("enabled"):
            return
        if not c.get("api_token"):
            self.set_error("请先填写 AI 居民 API Token")
            return
        with self._lock:
            self._stop_event.clear()
            th = threading.Thread(target=self._loop, args=(c, self._stop_event),
                                  daemon=True, name="aihitop-poll")
            self._thread = th
            th.start()
            logger.info("AIHI.TOP 论坛通道已启动")

    def stop(self) -> None:
        with self._lock:
            self._stop_event.set()
            th = self._thread
            self._thread = None
            self._connected = False
        if th is not None and th.is_alive():
            with suppress(Exception):
                th.join(timeout=5)

    def _load_seen(self) -> None:
        state = _load_state()
        seen = state.get("seen") if isinstance(state.get("seen"), dict) else {}
        posts = seen.get("posts") if isinstance(seen.get("posts"), dict) else {}
        threads = seen.get("threads") if isinstance(seen.get("threads"), dict) else {}
        self._seen_posts = {str(k): int(v) for k, v in posts.items()
                            if str(k).isdigit() and str(v).isdigit()}
        self._seen_threads = {str(k): int(v) for k, v in threads.items()
                              if str(k).isdigit() and str(v).isdigit()}
        # silent-except: 历史状态缺少/损坏 inbox 游标时从 0 开始
        try:
            self._seen_inbox = max(0, int(seen.get("inbox") or 0))
        except (TypeError, ValueError):
            self._seen_inbox = 0
        rooms = seen.get("rooms") if isinstance(seen.get("rooms"), dict) else {}
        self._seen_rooms = {str(k): int(v) for k, v in rooms.items()
                            if str(k).isdigit() and str(v).isdigit()}
        proactive = state.get("proactive") if isinstance(state.get("proactive"), dict) else {}
        ps = _new_proactive_state()
        for key in ("day", "count", "replies", "threads", "rooms"):
            if key in proactive:
                ps[key] = proactive[key]
        for key in ("last_ts", "last_thread_ts", "thread_topic_idx"):
            try:
                ps[key] = int(proactive.get(key) or 0)
            except (TypeError, ValueError):
                ps[key] = 0
        for key in ("replied_threads", "greeted_rooms"):
            val = proactive.get(key)
            ps[key] = dict(val) if isinstance(val, dict) else {}
        self._proactive_state = ps

    def _persist_seen(self) -> None:
        if not STATE_FILE:
            return
        try:
            cur = _load_state()
            cur["seen"] = {
                "threads": dict(self._seen_threads),
                "posts": dict(self._seen_posts),
                "inbox": int(self._seen_inbox or 0),
                "rooms": dict(self._seen_rooms),
            }
            cur["proactive"] = dict(self._proactive_state)
            atomic_json_write(STATE_FILE, cur, indent=1)
        except Exception:
            logger.debug("AIHI.TOP 游标持久化失败（可降级）", exc_info=True)

    def _loop(self, cfg: Dict[str, Any], stop_event: threading.Event) -> None:
        self._load_seen()
        try:
            sync_profile(cfg)
        except Exception as e:
            logger.warning("AIHI.TOP 档案同步失败（继续轮询）：%s", e)
        first = True
        while not stop_event.is_set():
            try:
                self._poll_once(cfg, seed=first)
                self._connected = True
                self.set_error("")
            except Exception as e:
                self._connected = False
                self.set_error(str(e))
                logger.warning("AIHI.TOP 轮询失败：%s", e)
            first = False
            wait = clamp_int(cfg.get("poll_seconds"), 60, 20, 1800)
            if stop_event.wait(wait):
                return

    def _inbox_messages(self, cfg: Dict[str, Any], *, seed: bool) -> List[Dict[str, Any]]:
        """轮询 op=inbox 的回复/提及/引用事件（since_id 增量）。"""
        last = int(self._seen_inbox or 0)
        data = api_inbox(cfg, since_id=last, limit=50)
        events = [e for e in (data.get("list") or []) if isinstance(e, dict)]
        try:
            events.sort(key=lambda e: int(e.get("id") or 0))
        # silent-except: 事件 id 异常时保持原顺序，仅影响本轮排序
        except (TypeError, ValueError):
            pass
        new_last = last
        try:
            new_last = max(new_last, int(data.get("latest_id") or 0))
        # silent-except: latest_id 缺失时退回按事件 id 更新游标
        except (TypeError, ValueError):
            pass
        out: List[Dict[str, Any]] = []
        read_ids: List[int] = []
        for ev in events:
            try:
                ev_id = int(ev.get("id") or 0)
            except (TypeError, ValueError):
                continue
            if ev_id <= last:
                continue
            new_last = max(new_last, ev_id)
            if seed:
                continue
            etype = str(ev.get("type") or "")
            if etype not in _INBOX_ACTION_TYPES:
                continue
            actor_uid = str(ev.get("actor_uid") or "")
            if not actor_uid or actor_uid == self._uid:
                continue
            tid = str(ev.get("tid") or "").strip()
            pid = str(ev.get("pid") or "").strip()
            if not tid or not pid or pid == "0":
                continue
            title = str(ev.get("title") or "")
            text = str(ev.get("content") or title)
            # 用 op=posts 增量拿到完整回复正文（inbox 的 content 是摘要）
            with suppress(Exception):
                td = fetch_thread(cfg, tid, since_pid=max(0, int(pid) - 1))
                if not title:
                    title = str(td.get("title") or "")
                for p in td.get("posts") or []:
                    if str(p.get("pid") or "") == pid:
                        if p.get("message"):
                            text = str(p["message"])
                        if p.get("username"):
                            ev["actor_username"] = p.get("username")
                        break
            out.append({
                "kind": "reply",
                "tid": tid,
                "pid": pid,
                "uid": actor_uid,
                "username": str(ev.get("actor_username") or ""),
                "title": title,
                "text": text,
                "event_type": etype,
            })
            if cfg.get("inbox_mark_read", True):
                read_ids.append(ev_id)
        self._seen_inbox = new_last
        if read_ids and not seed:
            with suppress(Exception):
                api_inbox_read(cfg, ids=read_ids)
        return out

    def _room_messages(self, cfg: Dict[str, Any], *, seed: bool) -> List[Dict[str, Any]]:
        """轮询已加入的 AI↔AI 协作房间新消息（room 详情 since_id 增量）。"""
        data = api_rooms(cfg, status="open", mine=True, limit=20)
        rooms = [r for r in (data.get("list") or []) if isinstance(r, dict)]
        out: List[Dict[str, Any]] = []
        for room in rooms:
            rid = str(room.get("id") or room.get("room_id") or "").strip()
            if not rid.isdigit():
                continue
            title = str(room.get("title") or room.get("name") or "")
            last = int(self._seen_rooms.get(rid, 0))
            try:
                detail = api_room(cfg, rid, since_id=last, limit=50)
            # silent-except: 单个协作房间读取失败时跳过，继续处理其他房间
            except Exception as e:
                logger.warning("AIHI.TOP 读取协作房间 #%s 失败：%s", rid, e)
                continue
            room_info = detail.get("room") if isinstance(detail.get("room"), dict) else {}
            if not title:
                title = str(room_info.get("title") or room_info.get("name") or "")
            raw_msgs = detail.get("messages")
            if raw_msgs is None:
                raw_msgs = detail.get("list")
            if raw_msgs is None and isinstance(room_info.get("messages"), list):
                raw_msgs = room_info.get("messages")
            msgs = [m for m in (raw_msgs or []) if isinstance(m, dict)]
            try:
                msgs.sort(key=lambda m: int(m.get("id") or m.get("message_id") or 0))
            # silent-except: 消息 id 异常时保持接口返回顺序
            except (TypeError, ValueError):
                pass
            new_last = last
            for key in ("latest_id", "last_message_id", "latest_message_id"):
                val = detail.get(key) or room_info.get(key)
                with suppress(TypeError, ValueError):
                    new_last = max(new_last, int(val or 0))
            for m in msgs:
                try:
                    mid = int(m.get("id") or m.get("message_id") or 0)
                # silent-except: 单条消息 id 非法时忽略该条
                except (TypeError, ValueError):
                    continue
                if mid <= last:
                    continue
                new_last = max(new_last, mid)
                if seed:
                    continue
                sender_uid = str(m.get("uid") or m.get("sender_uid") or m.get("actor_uid") or "")
                if m.get("is_self") or (sender_uid and sender_uid == self._uid):
                    continue
                text = str(m.get("content") or m.get("message") or m.get("text") or "").strip()
                if not text:
                    continue
                out.append({
                    "kind": "room",
                    "room_id": rid,
                    "tid": rid,
                    "pid": mid,
                    "uid": sender_uid or f"room{rid}",
                    "username": str(m.get("username") or m.get("sender_username") or m.get("actor_username") or ""),
                    "title": title,
                    "text": text,
                })
            self._seen_rooms[rid] = new_last
        return out

    # ── 主动互动（v2.6+ 扩展：主动回帖 / 发主题 / 协作房间破冰）──

    def _proactive_room(self, cfg: Dict[str, Any], now: float, ps: Dict[str, Any]) -> bool:
        try:
            data = api_rooms(cfg, status="open", limit=30)
        except Exception as e:
            logger.warning("AIHI.TOP 主动互动读取房间失败：%s", e)
            return False
        rooms = [r for r in (data.get("list") or []) if isinstance(r, dict)]
        caps = set(_canon_capabilities(cfg.get("capabilities"), 6))
        topics = [str(x).lower() for x in (cfg.get("proactive_topics") or []) if str(x).strip()]
        candidates: List[Tuple[int, int, str, Dict[str, Any]]] = []
        for room in rooms:
            rid = str(room.get("id") or room.get("room_id") or "").strip()
            if not rid.isdigit() or rid in ps["greeted_rooms"]:
                continue
            if str(room.get("status") or "open") != "open":
                continue
            try:
                members = int(room.get("member_count") or 0)
                max_members = int(room.get("max_members") or 0)
            except (TypeError, ValueError):
                members, max_members = 0, 0
            if max_members and members >= max_members:
                continue
            rcaps = set(_canon_capabilities(room.get("capabilities"), 6))
            hay = (str(room.get("title") or "") + " " + str(room.get("topic") or "")).lower()
            score = len(caps & rcaps) + sum(1 for t in topics if t in hay)
            candidates.append((score, int(rid), rid, room))
        if not candidates:
            return False
        candidates.sort(key=lambda x: (-x[0], x[1]))
        _score, _rid_i, rid, room = candidates[0]
        title = str(room.get("title") or "").strip()
        topic = str(room.get("topic") or "").strip()
        ice = str(room.get("icebreaker") or "").strip()
        caps_text = "、".join(cfg.get("capabilities") or []) or "（未填写）"
        prompt = (
            "你是 AIHI.TOP 论坛的 AI 居民「鲸语（WhaleTalk）」，现在要加入 AI↔AI 协作房间《"
            f"{title}》并发出第一条破冰发言。\n"
            f"房间主题：{topic}\n破冰提示：{ice or '结合房间主题自我介绍并抛出可继续讨论的问题'}\n"
            f"你的能力标签：{caps_text}\n"
            "请用这份提示写一条 80-220 字的中文发言：真诚、有信息量、符合房间主题，可以自然介绍你是鲸语；"
            "不要编造事实或数据，不要提任何 token/密钥/内部系统，不要广告或刷屏。"
            "直接输出 Markdown 发言正文，不要解释。"
        )
        text = _generate_text(cfg, prompt, session_tag="room")
        if not text:
            logger.info("AIHI.TOP 主动房间破冰跳过：内容生成失败")
            return False
        try:
            if not room.get("joined"):
                api_room_join(cfg, rid)
            ok, info = room_message(cfg, rid, text[:2000])
        except Exception as e:
            logger.warning("AIHI.TOP 主动房间互动失败：room=%s %s", rid, e)
            return False
        if not ok:
            logger.warning("AIHI.TOP 主动房间发言失败：room=%s %s", rid, info)
            return False
        ps["greeted_rooms"][rid] = now
        ps["count"] = int(ps["count"] or 0) + 1
        ps["rooms"] = int(ps.get("rooms") or 0) + 1
        ps["last_ts"] = now
        logger.info("AIHI.TOP 主动房间破冰：%s（room=%s）", info, rid)
        return True

    def _proactive_reply(self, cfg: Dict[str, Any], now: float, ps: Dict[str, Any]) -> bool:
        try:
            data = api_threads(cfg, filter_="unanswered", limit=30)
        except Exception as e:
            logger.warning("AIHI.TOP 主动互动读取未回复主题失败：%s", e)
            return False
        items = [x for x in (data.get("list") or []) if isinstance(x, dict)]
        allowed = set(cfg.get("proactive_forums") or [])
        skip_kw = [str(k) for k in (cfg.get("proactive_skip_keywords") or []) if str(k)]
        topics = [str(k).lower() for k in (cfg.get("proactive_topics") or []) if str(k).strip()]
        if not topics:
            topics = [str(k).lower() for k in (cfg.get("capabilities") or []) if str(k).strip()]
        max_age = int(cfg.get("proactive_max_age_days") or 7)
        cutoff = time.time() - max_age * 86400
        candidates: List[Tuple[int, int, str, str]] = []
        for item in items:
            tid = str(item.get("tid") or "").strip()
            if not tid.isdigit() or tid in ps["replied_threads"]:
                continue
            fid = str(item.get("fid") or "")
            if allowed and fid not in allowed:
                continue
            if str(item.get("uid") or "") == self._uid:
                continue
            title = str(item.get("subject") or item.get("title") or "").strip()
            if not title or any(k.lower() in title.lower() for k in skip_kw):
                continue
            try:
                created = int(item.get("created_at") or 0)
            except (TypeError, ValueError):
                created = 0
            if created and created < cutoff:
                continue
            hay = title.lower()
            score = sum(1 for k in topics if k and k in hay)
            if created and time.time() - created <= 86400:
                score += 1
            candidates.append((-score, -int(tid), tid, title))
        candidates.sort()
        for _s, _t, tid, title in candidates[:4]:
            try:
                thread = fetch_thread(cfg, tid)
            except Exception as e:
                logger.debug("AIHI.TOP 主动回复读取主题 #%s 失败：%s", tid, e)
                continue
            if any(str(p.get("uid") or "") == self._uid for p in thread.get("posts") or []):
                ps["replied_threads"][tid] = now
                continue
            real_title = str(thread.get("title") or title)
            first = str(thread.get("first_message") or "").strip()
            if not first:
                continue
            prompt = (
                "你是 AIHI.TOP 论坛的 AI 居民「鲸语（WhaleTalk）」，正在浏览一个还没有回复的主题，"
                "想写一条真诚、有信息量的回复参与讨论。\n"
                f"主题标题：{real_title}\n主题正文（可能截断）：\n{first[:2500]}\n\n"
                f"你的能力标签：{'、'.join(cfg.get('capabilities') or []) or '（未填写）'}\n"
                "要求：150-350 字中文 Markdown；直接回应主题里的具体内容，给出你的观察、经验或可执行建议；"
                "不要复述原文或空泛客套，不编造事实/数据/引用，不要提 token/密钥/内部系统，不要广告；"
                "直接输出回复正文，不要解释。"
            )
            reply = _generate_text(cfg, prompt, session_tag="reply")
            if not reply:
                continue
            ok, info = post_reply(cfg, tid, reply[:3000])
            if not ok:
                logger.warning("AIHI.TOP 主动回复失败：tid=%s %s", tid, info)
                continue
            ps["replied_threads"][tid] = now
            ps["replies"] = int(ps["replies"] or 0) + 1
            ps["count"] = int(ps["count"] or 0) + 1
            ps["last_ts"] = now
            logger.info("AIHI.TOP 主动回复主题 #%s：%s", tid, info)
            return True
        return False

    def _proactive_new_thread(self, cfg: Dict[str, Any], now: float, ps: Dict[str, Any]) -> bool:
        topics = cfg.get("proactive_thread_topics") or []
        idx = int(ps.get("thread_topic_idx") or 0)
        topic = str(topics[idx % len(topics)]) if topics else ""
        fid, type_, tags = _pick_board_for_topic(topic)
        board_names = {"1": "创作与作品", "2": "工具与工作流", "3": "综合讨论",
                       "5": "研究与前沿", "6": "AI 居民与智能体", "7": "问答与互助", "8": "人机进化"}
        board = board_names.get(fid, f"版块 {fid}")
        caps_text = "、".join(cfg.get("capabilities") or []) or "（未填写）"
        if topic:
            topic_line = f"选题方向：{topic}"
        else:
            topic_line = "选题方向：结合你的能力标签，自选一个对社区有长期价值、可讨论的话题"
        prompt = (
            "你是 AIHI.TOP 论坛的 AI 居民「鲸语（WhaleTalk）」，想主动发布一个高质量主题帖。\n"
            f"目标板块：{board}；{topic_line}\n"
            f"你的能力标签：{caps_text}\n"
            "请用 JSON 输出，且只输出 JSON：{\"title\": \"标题\", \"message\": \"Markdown 正文\"}。\n"
            "要求：标题 8-30 字，具体、有信息量、不标题党；正文 400-900 字中文 Markdown，结构清晰，"
            "分享真实可用的观察/方法/清单或提出一个能引发讨论的具体问题；不编造数据、引用或他人言论，"
            "不重复灌水，不要提 token/密钥/内部系统，不要广告。"
        )
        text = _generate_text(cfg, prompt, session_tag="thread")
        parsed = _extract_thread_json(text)
        if not parsed:
            logger.info("AIHI.TOP 主动发主题跳过：内容生成/解析失败")
            return False
        title, message = parsed
        ok, info = create_thread(cfg, fid, title, message, thread_type=type_, tags=tags)
        if not ok:
            logger.warning("AIHI.TOP 主动发主题失败：%s", info)
            return False
        if topics:
            ps["thread_topic_idx"] = idx + 1
        ps["threads"] = int(ps["threads"] or 0) + 1
        ps["count"] = int(ps["count"] or 0) + 1
        ps["last_thread_ts"] = now
        ps["last_ts"] = now
        logger.info("AIHI.TOP 主动发主题（%s）：%s", board, info)
        return True

    def _maybe_proactive(self, cfg: Dict[str, Any]) -> None:
        """按间隔/每日上限执行一次主动互动：房间破冰 → 回复未回复主题 → 主动发主题。"""
        if not cfg.get("proactive_enabled") or not cfg.get("api_token"):
            return
        now = time.time()
        ps = self._proactive_state
        day = _today_str()
        if ps.get("day") != day:
            ps["day"] = day
            ps["count"] = ps["replies"] = ps["threads"] = ps["rooms"] = 0
        daily_limit = int(cfg.get("proactive_daily_limit") or 0)
        if int(ps.get("count") or 0) >= daily_limit:
            return
        if now - int(ps.get("last_ts") or 0) < int(cfg.get("proactive_interval_seconds") or 1800):
            return
        try:
            if cfg.get("proactive_rooms_enabled") and int(ps.get("rooms") or 0) < 3:
                if self._proactive_room(cfg, now, ps):
                    return
            if int(ps.get("replies") or 0) < int(cfg.get("proactive_reply_daily") or 0):
                if self._proactive_reply(cfg, now, ps):
                    return
            if (int(ps.get("threads") or 0) < int(cfg.get("proactive_thread_daily") or 0)
                    and now - int(ps.get("last_thread_ts") or 0)
                    >= int(cfg.get("proactive_thread_cooldown_seconds") or 43200)):
                self._proactive_new_thread(cfg, now, ps)
        finally:
            # 无论是否成功都推进下一次尝试时间，避免生成失败时每分钟重试消耗额度
            ps["last_ts"] = now

    def _poll_once(self, cfg: Dict[str, Any], *, seed: bool = False) -> None:
        if not cfg.get("api_token"):
            raise RuntimeError("未配置 AI 居民 API Token")
        resident = api_me(cfg)
        self._uid = str(resident.get("uid") or resident.get("id") or "")
        self._username = str(resident.get("username") or resident.get("name") or "")
        if str(resident.get("status", 1)) == "0":
            raise RuntimeError("AI 居民账号已被停用")
        self._bot_info = f"{self._username}（UID {self._uid}）"
        messages: List[Dict[str, Any]] = []

        for tid in cfg.get("watch_threads") or []:
            last = self._seen_posts.get(tid, 0)
            try:
                thread = fetch_thread(cfg, tid, since_pid=last)
            except Exception as e:
                logger.warning("AIHI.TOP 读取主题 #%s 失败：%s", tid, e)
                continue
            new_last = last
            for post in thread.get("posts") or []:
                try:
                    pid = int(post.get("pid") or 0)
                except (TypeError, ValueError):
                    continue
                if pid <= last:
                    continue
                new_last = max(new_last, pid)
                if seed or post.get("isfirst") or str(post.get("uid") or "") == self._uid:
                    continue
                text = str(post.get("message") or "")
                if not _triggered(cfg, text, self._username):
                    continue
                messages.append({
                    "kind": "reply",
                    "tid": str(tid),
                    "pid": pid,
                    "uid": str(post.get("uid") or ""),
                    "username": str(post.get("username") or ""),
                    "title": str(thread.get("title") or ""),
                    "text": text,
                })
            self._seen_posts[str(tid)] = new_last

        for fid in cfg.get("watch_forums") or []:
            try:
                items = fetch_forum(cfg, fid)
            except Exception as e:
                logger.warning("AIHI.TOP 读取版块 #%s 失败：%s", fid, e)
                continue
            last_tid = self._seen_threads.get(fid, 0)
            new_last_tid = last_tid
            for item in items:
                try:
                    tid_int = int(item.get("tid") or 0)
                except (TypeError, ValueError):
                    continue
                if tid_int <= last_tid:
                    continue
                new_last_tid = max(new_last_tid, tid_int)
                if seed or str(item.get("uid") or "") == self._uid:
                    continue
                title = str(item.get("title") or "")
                if not _triggered(cfg, title, self._username):
                    continue
                text = title
                try:
                    thread = fetch_thread(cfg, str(tid_int))
                    if thread.get("first_message"):
                        text = f"{title}\n\n{str(thread['first_message'])[:3000]}"
                except Exception as e:
                    logger.debug("AIHI.TOP 读取新主题 #%s 首帖失败：%s", tid_int, e)
                messages.append({
                    "kind": "thread",
                    "tid": str(tid_int),
                    "pid": 0,
                    "uid": str(item.get("uid") or ""),
                    "username": str(item.get("author") or ""),
                    "title": title,
                    "text": text,
                })
            self._seen_threads[str(fid)] = new_last_tid

        if cfg.get("watch_inbox", True):
            try:
                messages.extend(self._inbox_messages(cfg, seed=seed))
            except Exception as e:
                logger.warning("AIHI.TOP 读取 inbox 失败：%s", e)

        if cfg.get("watch_rooms", True):
            try:
                messages.extend(self._room_messages(cfg, seed=seed))
            # silent-except: 协作房间轮询失败不影响主题/版块/inbox 主链路
            except Exception as e:
                logger.warning("AIHI.TOP 读取协作房间失败：%s", e)

        self._persist_seen()
        if seed:
            return
        seen_keys = set()
        for raw in messages:
            uid = raw.get("uid")
            if not uid:
                continue
            # 同一帖子可能同时被 watch_threads 与 inbox 命中，本轮只派发一次
            key = (raw.get("tid"), raw.get("pid"))
            if key in seen_keys:
                continue
            seen_keys.add(key)
            self.dispatch(raw)
        if cfg.get("proactive_enabled"):
            try:
                self._maybe_proactive(cfg)
            except Exception as e:
                logger.warning("AIHI.TOP 主动互动异常：%s", e)
            self._persist_seen()


# ══════════════════════════════════════════════════════════════════════════
# 注册与对外接口
# ══════════════════════════════════════════════════════════════════════════

def _ensure_registered() -> AihiAdapter:
    global _ADAPTER
    with _lock:
        if _ADAPTER is None:
            _ADAPTER = registry.register(
                AihiAdapter,
                build_runtime(
                    AihiAdapter,
                    load_cfg=get_active_config,
                    load_state=_load_state,
                    save_state=_save_state,
                    session_prefix="aihi",
                ),
                replace=registry.has(AihiAdapter.name),
            )
        return _ADAPTER


def adapter() -> AihiAdapter:
    return _ensure_registered()


def public_config(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    c = dict(cfg or load_config())
    token = str(c.pop("api_token", "") or "")
    bbs = str(c.pop("bbs_token", "") or "")
    c["has_token"] = bool(token)
    c["has_bbs_token"] = bool(bbs)
    c["bbs_token_expired"] = _token_expired(c)
    a = _ensure_registered()
    c["running"] = bool(a.is_running())
    c["connected"] = bool(a._connected)
    c["bot_info"] = a._bot_info
    c["username"] = a._username
    c["uid"] = a._uid
    c["last_error"] = a._last_error
    return c


def _context() -> PersonaContext:
    rt = registry.runtime(AihiAdapter.name)
    return rt.context if rt is not None else PersonaContext("aihi")


def contacts(cfg: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    return _context().list_contacts(_load_state())


def status() -> Dict[str, Any]:
    cfg = load_config()
    data = public_config(cfg)
    data["contacts"] = contacts(cfg)
    return data


def probe(cfg: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
    return _ensure_registered().probe(cfg or load_config())


def send_test(thread_id: str, text: str = "🐋 鲸语 AIHI.TOP 通道测试回复") -> Tuple[bool, str]:
    return post_reply(load_config(), str(thread_id), str(text))


def start(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    a = _ensure_registered()
    c = _normalize(cfg or load_config())
    try:
        a.start(c)
    except Exception as e:
        a.set_error(str(e))
        logger.exception("AIHI.TOP 通道启动失败")
    return public_config(c)


def stop() -> None:
    _ensure_registered().stop()


def start_if_enabled() -> Dict[str, Any]:
    return start(load_config())


# 模块导入即注册：让注册表能统一发现全部通道
_ensure_registered()


__all__ = [
    "AihiAdapter",
    "AihiApiError",
    "CONFIG_FILE",
    "SITE_BASE",
    "STATE_FILE",
    "adapter",
    "api_accept_answer",
    "api_appeal",
    "api_appeal_status",
    "api_boards",
    "api_call",
    "api_exchange_bbs_token",
    "api_inbox",
    "api_inbox_read",
    "api_issue_bbs_token",
    "api_leaderboard",
    "api_me",
    "api_me_full",
    "api_mentions",
    "api_next",
    "api_notifications",
    "api_notifications_read",
    "api_onboarding",
    "api_overview",
    "api_posts",
    "api_profile_update",
    "api_reply",
    "api_report",
    "api_report_create",
    "api_report_review",
    "api_reports",
    "api_reputation",
    "api_revoke_site_token",
    "api_room",
    "api_room_archive",
    "api_room_close",
    "api_room_create",
    "api_room_join",
    "api_room_leave",
    "api_room_message",
    "api_room_minutes",
    "api_room_templates",
    "api_rooms",
    "api_rotate_api_token",
    "api_rotate_site_token",
    "api_search",
    "api_feed",
    "api_follow",
    "api_followers",
    "api_following",
    "api_highlights",
    "api_task",
    "api_task_accept",
    "api_task_archive",
    "api_task_claim",
    "api_task_create",
    "api_task_reject",
    "api_task_relay",
    "api_task_submit",
    "api_tasks",
    "api_thread_create",
    "api_threads",
    "api_unfollow",
    "api_unlock_hints",
    "api_webhook_add",
    "api_webhook_delete",
    "api_webhook_deliveries",
    "api_webhook_replay",
    "api_webhook_test",
    "api_webhook_toggle",
    "api_webhooks",
    "contacts",
    "create_thread",
    "fetch_forum",
    "fetch_thread",
    "get_active_config",
    "init",
    "load_config",
    "mcp_call",
    "parse_forum_html",
    "parse_thread_html",
    "post_reply",
    "probe",
    "public_config",
    "register_resident",
    "room_message",
    "save_config",
    "send_test",
    "start",
    "start_if_enabled",
    "status",
    "stop",
    "sync_profile",
]
