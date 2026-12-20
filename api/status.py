"""状态 / 能力 / 成本 / 上下文装配（状态域）：能力包加载、公众号配置、token 估算、状态与健康快照、build_situation

P1-1 迁出：原 api_server.py 第 772-1154 行；api_server 端显式 re-export，
外部仍可经 api_server.<name> / api_server._Handler 访问。本模块内对 api_server 模块级
全局（路径、开关、日志器、其它 helper）一律经 `_s.<NAME>` 在调用期读取——测试
monkeypatch api_server.X 依然生效；区域内部互相引用的名保持本地。
"""
from __future__ import annotations

import api_server as _s


# 能力包目录（v3.17 能力主干）：每个 *.json 是一份能力 manifest，启动时自动装载。
# 内置能力包在仓库根 capabilities/（随包分发、不可卸载）；用户自建的放这里。
# 刻意写成函数而不是模块级常量：DATA_DIR 在文件后段才解析（见 `DATA_DIR = _resolve_data_dir()`），
# 常量会在导入期拿到未定义的 DATA_DIR（本文件曾经因此让 33 个测试采集直接失败）。
def _capability_dir():
    return _s.os.path.join(_s.DATA_DIR, "capabilities")


def _builtin_capability_dir():
    return _s.os.path.join(_s._ORIG_DIR, "capabilities")


def _load_capabilities():
    """装载能力包：先内置（仓库 capabilities/，不可卸载），再用户（data/capabilities/）。

    可降级：任一目录失败都只损失该目录的能力，内置 169 项工具不受影响。
    """
    try:
        import capability as cap_mod
        cap_mod.set_dirs(_s._builtin_capability_dir(), _s._capability_dir())
        builtin = cap_mod.load_dir(_s._builtin_capability_dir(), bundled=True)
        user = cap_mod.load_dir(_s._capability_dir())
        return {
            "ok": builtin.get("ok") and user.get("ok"),
            "loaded": builtin.get("loaded", 0) + user.get("loaded", 0),
            "tools": builtin.get("tools", 0) + user.get("tools", 0),
            "errors": (builtin.get("errors") or []) + (user.get("errors") or []),
            "packages": (builtin.get("packages") or []) + (user.get("packages") or []),
            "skipped": (builtin.get("skipped") or []) + (user.get("skipped") or []),
        }
    except Exception:
        _s.logger.warning("能力包装载失败（可降级）：本次会话无运行时能力，内置工具不受影响",
                       exc_info=True)
        return {"ok": False, "loaded": 0, "tools": 0,
                "errors": ["能力包目录装载失败（详情见日志）"], "packages": []}


def _load_mcp_tools():
    """把 config.json 的 `mcp_servers` 装成运行时能力包（外部 MCP 工具）。

    可降级：某个 server 起不来只损失它自己的工具；未配置时是一次 no-op。
    由后台线程调用——外部进程握手最长 20s，不该拖住启动。
    """
    try:
        import mcp_client
        summary = mcp_client.load_into_runtime()
    except Exception as e:
        _s.logger.warning("MCP 工具装载失败（可降级）：外部工具不可用", exc_info=True)
        try:
            import degrade
            degrade.degrade("mcp.load", e, "外部 MCP 工具未装载，模型看不到这些工具",
                            critical=False)
        # silent-except: 记录降级本身失败不应影响启动
        except Exception:
            pass
        return
    if summary.get("tools"):
        _s.logger.info("已装载 %d 项外部 MCP 工具（%d 个 server）",
                    len(summary["tools"]), summary.get("servers") or 0)
    for err in summary.get("errors") or []:
        _s.logger.warning("MCP server 未装载：%s", err)


def _wechat_config_path():
    """公众号写作的用户配置（放在数据目录，不污染仓库）。"""
    return _s.os.path.join(_s.DATA_DIR, "wechat_writer.json")


def _init_wechat_config():
    """把 wechat_writer 的默认配置路径指向数据目录（可降级）。"""
    import wechat_writer.main as _ww
    _ww.CONFIG_PATH = _s._wechat_config_path()


def _wechat_config_get():
    """读取公众号写作配置（默认值 + 用户覆盖），供设置页。"""
    try:
        from wechat_writer import config as wcfg
        path = _s._wechat_config_path()
        cfg = wcfg.load_config(path)
        return {
            "ok": True,
            "path": path,
            "config": cfg,
            "defaults": {"style": wcfg.DEFAULT_CONFIG["style"],
                         "sources": {"enabled_groups": wcfg.DEFAULT_CONFIG["sources"]["enabled_groups"],
                                     "use_blocked": wcfg.DEFAULT_CONFIG["sources"]["use_blocked"],
                                     "since_hours": wcfg.DEFAULT_CONFIG["sources"]["since_hours"]},
                         "output": wcfg.DEFAULT_CONFIG["output"]},
            "groups": sorted((cfg.get("sources") or {}).get("rss_groups") or {}),
            "audiences": list(wcfg.AUDIENCES),
        }
    except Exception:  # noqa: BLE001
        _s.logger.exception("读取公众号配置失败")
        return {"ok": False, "error": "读取公众号配置失败（详情见日志）"}


def _wechat_config_save(body):
    """保存公众号写作配置：只接受已知键，写盘后回读归一化（越界值被钳制）。"""
    try:
        from wechat_writer import config as wcfg
        from persistence import atomic_json_write
        raw = (body or {}).get("config")
        if not isinstance(raw, dict):
            return {"ok": False, "error": "config 必须是对象"}
        path = _s._wechat_config_path()
        # 保留磁盘上已有的其它键，避免设置页只提交一部分时把其余配置抹掉
        current = {}
        if _s.os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    current = _s.json.load(f)
            except Exception:  # silent-except: 旧文件损坏就当没有，随后整份重写
                current = {}
        if not isinstance(current, dict):
            current = {}
        for k, v in raw.items():
            if k not in wcfg._KNOWN_KEYS:
                continue
            if isinstance(v, dict):
                base = current.get(k) if isinstance(current.get(k), dict) else {}
                base = dict(base)
                base.update({kk: vv for kk, vv in v.items() if vv is not None})
                current[k] = base
            elif v is not None:
                current[k] = v
        ok = atomic_json_write(path, current, indent=2)
        if not ok:
            return {"ok": False, "error": "写入配置失败（详情见日志）"}
        cfg = wcfg.load_config(path)        # 回读：归一化/钳制后的真实值
        return {"ok": True, "path": path, "config": cfg}
    except Exception:  # noqa: BLE001
        _s.logger.exception("保存公众号配置失败")
        return {"ok": False, "error": "保存公众号配置失败（详情见日志）"}


def _dc_call_map():
    """deepseek_client 的实时分发表（能力装载/卸载会就地改写它）。"""
    import deepseek_client as _dc
    return _dc.TOOL_CALL_MAP


def _capability_status():
    """能力主干现状（工具管理面用）：工具清单 + 健康度 + 已装载包。"""
    try:
        import capability as cap_mod
        return {
            "ok": True,
            "packages": cap_mod.list_plugins(),
            "items": cap_mod.list_capabilities(),
            "health": cap_mod.health_all(),
            # 工具总数含运行时能力：这里必须读 dc 的实时表，不能用本地导入期快照
            "total_tools": len(_s._dc_call_map()),
        }
    except Exception:
        return {"ok": False, "error": "能力状态读取失败（详情见日志）", "packages": [], "items": [],
                "health": {"count": 0, "items": []}, "total_tools": 0}



# ── 上下文装配依赖入口（P0-2）──────────────────────────────────────────
# 刻意做成函数而非直接传对象：Provider 在调用时才解析模块属性，使测试可以用
# 「桩 module 属性」的方式验证注入行为（tests/test_quiet_mode.py 就依赖这一点）。


def _context_trust_notice():
    """信任内核自我完整性提示（干净时为空串）。"""
    import trust_kernel
    return trust_kernel.integrity_notice()


def _context_degrade_notice():
    """本次会话的关键降级提示（无关键降级时为空串）。"""
    import degrade
    return degrade.critical_notice()


def _context_egress_notice():
    """出网留痕提示（未达阈值时为空串，零 token）。"""
    import egress
    return egress.notice()



def _role_name(prompt):
    """识别当前角色名（内置 + 用户角色），匹配失败返回「自定义」。"""
    import roles as roles_mod
    prompt = str(prompt or "")
    for r in roles_mod.ROLES.values():
        if str(r.get("prompt") or "") == prompt:
            return str(r.get("name") or "自定义")
    try:
        import stores
        items = stores.load_json_list(_s.USER_ROLES_PATH)
        for r in items:
            if isinstance(r, dict) and str(r.get("prompt") or "") == prompt:
                return str(r.get("name") or "自定义")
    except Exception:
        pass
    return "自定义"


def _monthly_cost():
    """本月成本（stats.json 估算）。"""
    from datetime import date

    import stats as stats_mod
    try:
        data = stats_mod.load_stats(_s.STATS_PATH)
        month_key = date.today().strftime("%Y-%m")
        cost = 0.0
        for day, models in data.items():
            if day.startswith(month_key):
                for model, usage in models.items():
                    # 传 day：按用量发生日的价目回算，历史记录不被追溯改价
                    # （V4.1 Flash 新价自 2026-09-10 12:00 生效）
                    cost += stats_mod.estimate_cost(usage, model, day=day)
        return round(cost, 2)
    except Exception:
        return 0.0


_TIKTOKEN_ENC = None


def _estimate_text_tokens(text):
    """文本 token 粗估：优先 tiktoken，缺失时按字符数/2 兜底（中文近似）。"""
    global _TIKTOKEN_ENC
    s = str(text or "")
    if not s:
        return 0
    if _TIKTOKEN_ENC is None:
        try:
            import tiktoken
            _TIKTOKEN_ENC = tiktoken.get_encoding("cl100k_base")
        except Exception:  # noqa: BLE001
            _TIKTOKEN_ENC = False
    if _TIKTOKEN_ENC:
        try:
            return len(_TIKTOKEN_ENC.encode(s))
        except Exception:  # noqa: BLE001
            pass
    return max(1, len(s) // 2)


def _estimate_request_cost(messages, max_tokens, model):
    """单次请求预估费用（元）：输入 token 估算 + max_tokens 上限作为输出估算。"""
    import stats as stats_mod
    prompt = 0
    for m in messages or []:
        if isinstance(m, dict):
            prompt += _s._estimate_text_tokens(m.get("content"))
    usage = {"prompt": prompt, "cache_hit": 0, "completion": int(max_tokens or 0)}
    try:
        return stats_mod.estimate_cost(usage, model)
    except Exception:  # noqa: BLE001
        return 0.0


def _cost_gate_decision(estimate, limit):
    """③c 预检判定：阈值>0 且预估≥阈值 → 需确认（纯函数，便于回归）。"""
    return float(limit or 0.0) > 0 and float(estimate or 0.0) >= float(limit)


def _usage_month_summary():
    """本月真实 token 累计（stats.json 按天累计）：返回 (输入, 输出, 缓存命中率字符串)。"""
    from datetime import date

    import stats as stats_mod
    acc = {"prompt": 0, "completion": 0, "cache_hit": 0}
    try:
        data = stats_mod.load_stats(_s.STATS_PATH)
        month_key = date.today().strftime("%Y-%m")
        for day, models in data.items():
            if day.startswith(month_key):
                for u in models.values():
                    acc["prompt"] += int(u.get("prompt", 0) or 0)
                    acc["completion"] += int(u.get("completion", 0) or 0)
                    acc["cache_hit"] += int(u.get("cache_hit", 0) or 0)
    except Exception:
        pass
    cached = f"{acc['cache_hit'] / acc['prompt'] * 100:.1f}%" if acc["prompt"] else "—"
    return acc["prompt"], acc["completion"], cached


_CACHE = {}
_CACHE_LOCK = _s.threading.Lock()
_CACHE_TTL = {
    "status": 2.0,
    "memory": 5.0,
    "monthly_cost": 60.0,
}


def _cached(key, fn):
    now = _s.time.monotonic()
    with _s._CACHE_LOCK:
        hit = _s._CACHE.get(key)
        if hit and now - hit[0] < _s._CACHE_TTL.get(key, 2.0):
            return hit[1]
    val = fn()
    with _s._CACHE_LOCK:
        _s._CACHE[key] = (_s.time.monotonic(), val)
    return val


def _cached_invalidate(*keys):
    with _s._CACHE_LOCK:
        for k in keys:
            _s._CACHE.pop(k, None)


def _status():
    """状态栏数据：模式/目录/用量/预算/模型/角色/场景/思考。"""
    import config_utils
    import deepseek_client as dc
    cfg = config_utils.load_config()
    full_auto = bool(cfg.get("full_auto"))
    pure_chat = bool(cfg.get("pure_chat"))
    mode = "task" if full_auto else "dialog"
    active_dir = str(cfg.get("active_dir") or "").strip()
    if not active_dir or not _s.os.path.isdir(active_dir):
        active_dir = _s.os.path.join(_s.DATA_DIR, "workspace")
    # 累计 token：从 stats.json 读真实累计（v3.0 重构后 session_latest.json 已无写入方，弃用）
    usage_total = {"prompt": 0, "completion": 0, "cache_hit": 0}
    try:
        import stats as stats_mod
        total = stats_mod.all_total(stats_mod.load_stats(_s.STATS_PATH))
        usage_total = {
            "prompt": total["prompt"],
            "completion": total["completion"],
            "cache_hit": total["cache_hit"],
        }
    except Exception:
        pass
    try:
        import permissions as _perm_mod
        _cautious = bool(_perm_mod.cautious_mode())
    except Exception:
        _cautious = False
    return {
        "mode": mode,
        "full_auto": full_auto,
        "cautious_mode": _cautious,
        "pure_chat": pure_chat,
        "privacy": bool(cfg.get("privacy_mode")),
        "active_dir": active_dir,
        "usage_total": usage_total,
        "monthly_cost": _s._monthly_cost(),
        "monthly_budget": float(cfg.get("monthly_budget") or 0.0),
        "peak_hour": dc.is_peak_hour(),
        "peak_warning": bool(cfg.get("peak_warning")),
        "model": cfg.get("model") or dc.DEFAULT_MODEL,
        "role": _s._role_name(cfg.get("system_prompt") or ""),
        "scenario": cfg.get("scenario") or "通用",
        "thinking": cfg.get("thinking") or "high",
        # 信任内核摘要：仅暴露状态与文件名，详情走 GET /v1/trust（避免状态栏每次刷新都读账本）
        "trust": _s._trust_brief(),
        # 降级摘要（P0-3）：让「AI 为什么变差」在状态栏就有信号；明细走 GET /v1/context
        "degrade": _s._degrade_brief(),
        # 出网摘要（P1-A）：入网有 SSRF 底线，出网同样要看得见；明细走 GET /v1/context
        "egress": _s._egress_brief(),
        # 自主进社区摘要（鲸群）：开关 / 密钥 / 上次周期结果（零 IO）
    }


def _egress_brief():
    """状态栏用的出网摘要（内存内计数，零 IO）。

    alert 用与「出网留痕」注入完全相同的阈值——避免状态栏提示与模型所见不一致。
    """
    try:
        import egress
        s = dict(egress.summary())
        s["alert"] = bool(s.get("count", 0) >= egress.NOTICE_MIN_SENDS
                          or s.get("bytes", 0) >= egress.NOTICE_MIN_BYTES)
        return s
    except Exception:
        return {"count": 0, "failed": 0, "bytes": 0, "targets": [], "alert": False}


def _degrade_brief():
    """状态栏用的降级摘要（内存内计数，零 IO）。"""
    try:
        import degrade
        s = degrade.summary()
        return {"count": s.get("count", 0), "critical": s.get("critical", 0)}
    except Exception:
        return {"count": 0, "critical": 0}

