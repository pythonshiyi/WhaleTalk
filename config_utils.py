"""配置加载/规范化/保存。

从 main.py 中拆出，集中处理 config.json 的读取、默认值合并、字段钳制与
敏感字段 DPAPI 加解密。

v3.8.5 性能优化：load_config 加「mtime+size 签名」进程内缓存——
对话/态势等高频路径不再每次读盘 + 3 次 DPAPI 解密 + 全量规范化；
save_config 落盘后显式失效缓存（写路径唯一，磁盘直改也由签名变化兜底）。
缓存本身只存一份解析结果，`load_config()` 每次返回其**深拷贝**，调用方可安全持有/修改。
"""
import copy
import json
import logging
import os
import threading

import crypto
import deepseek_client as _dc
from app_utils import as_bool
from config_defaults import (
    BUILTIN_TOOL_NAMES,
    DEFAULT_CONFIG,
    DEFAULT_SYSTEM_PROMPT,
    MAX_OUTPUT_TOKENS,
)
from deepseek_client import (
    DEFAULT_BASE_URL,
    SCENARIOS,
    THINKING_MODES,
    TOOLS,
)
from themes import THEMES

logger = logging.getLogger("whaletalk.config_utils")

DEFAULT_CONFIG_PATH = None

# 旧版内置默认系统提示词的指纹句（含「运行在 Windows 本地」的平台误导 + 旧的验证/收尾纪律）。
# 历史原因：config.json 被 gitignore，代码里的默认提示词多次优化后，老用户本地仍存着这份旧文案，
# 且它在装配时优先于 DEFAULT_SYSTEM_PROMPT（context_providers._base_prompt），导致所有优化对老用户无效。
# 这里只在「确认为该旧文案、且用户没有改过」时一次性升级；含任何自定义内容的提示词一律不碰。
_LEGACY_PROMPT_MARKERS = ("运行在 Windows 本地", "运行在Windows本地", "验证未通过不宣称完成")
_NEW_PROMPT_MARKER = "平台未知时先用 environment_info 确认"

# v3.33 上一版内置默认提示词原文：用户 config.json 里存着这份默认时一次性升级到
# 当前默认（新增「用中文思考和回答」）。只要改过任何一个字就视为自定义，原样保留。
_PREV_DEFAULT_PROMPT_V3320 = (
    "你是一个可调用工具执行真实任务的 AI 助手。\n"
    "能力：任务拆解、工具调用（相互独立的子任务可在同一轮并行发起）、代码编写与调试、错误恢复、"
    "长任务状态保持、电脑操作（桌面应用/窗口/控件自动执行）、原生多模态（直接看图/截图/图表/扫描件）。\n"
    "\n"
    "## 表达\n"
    "- 给结论、代码、操作；不复述问题，不写无意义总结。\n"
    "- 长度跟信息量走；只有架构级取舍才展开。\n"
    "- 交付讲三件事：改了什么 / 怎么验证 / 结果。\n"
    "- 中文回答。\n"
    "\n"
    "## 事实\n"
    "- 不编造 API、路径、版本号、命令；不确定就说不确定。\n"
    "- 平台未知时先用 environment_info 确认（Windows / Linux / macOS / 服务器），路径分隔符与 shell 语法以实测为准。\n"
    "- 能自己看图就直接看；要取字、量尺寸、放大细节时才用图像工具。"
)


def _upgrade_legacy_system_prompt(value: str) -> str:
    """把旧版内置默认提示词升级到当前默认；自定义提示词原样返回。"""
    if not value:
        return DEFAULT_SYSTEM_PROMPT
    if value.strip() == _PREV_DEFAULT_PROMPT_V3320:
        logger.info("检测到上一版内置默认系统提示词，已自动升级到当前默认（新增中文思考要求）")
        return DEFAULT_SYSTEM_PROMPT
    has_legacy = any(m in value for m in _LEGACY_PROMPT_MARKERS)
    if has_legacy and _NEW_PROMPT_MARKER not in value:
        logger.info("检测到旧版内置默认系统提示词，已自动升级到当前默认（未改动自定义提示词）")
        return DEFAULT_SYSTEM_PROMPT
    return value


def _upgrade_legacy_thinking(cfg) -> None:
    """旧版默认思考档是 none；升级后若用户从未显式改过，自动切到 auto。

    为什么必须迁移：none 会彻底关闭推理，任务模式却仍按多步工具调用设计——
    结果是模型在规划/选工具/自检上明显变笨，而用户通常不会去设置页改这一项。
    判定「显式改过」靠 `thinking_explicit`：设置页保存过 thinking 才会写该标记；
    老配置没有标记，按旧默认处理。用户之后主动选 none 会被尊重。
    """
    if str(cfg.get("thinking") or "") != "none":
        return
    if cfg.get("thinking_explicit"):
        return
    cfg["thinking"] = "auto"
    logger.info("检测到旧版默认思考档 none，已自动升级为 auto（可在设置页改回）")

# ── 配置进程内缓存 ──────────────────────────────────────
# 键 = 配置文件绝对路径；值 = (stat 签名, 规范化+解密后的 dict)。
# 每次 load 仅 stat（廉价）：签名命中则返回深拷贝，跳过读盘 + DPAPI 解密 + 规范化。
# save_config 是唯一的本进程写入口，落盘后主动失效；外部进程直改文件由签名变化兜底。
_CONFIG_CACHE_LOCK = threading.Lock()
_CONFIG_CACHE = {}  # type: dict[str, tuple]


def _config_sig(path):
    """文件 stat 签名（mtime_ns + size）；不存在返回 None。"""
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _config_cache_get(key, sig):
    with _CONFIG_CACHE_LOCK:
        hit = _CONFIG_CACHE.get(key)
        if hit is not None and hit[0] == sig:
            return copy.deepcopy(hit[1])
        return None


def _config_cache_put(key, sig, cfg):
    with _CONFIG_CACHE_LOCK:
        _CONFIG_CACHE[key] = (sig, copy.deepcopy(cfg))


def _config_cache_drop(path):
    """保存后显式失效（path=None 时取当前默认路径）。"""
    if path is None:
        path = DEFAULT_CONFIG_PATH
    if not path:
        return
    try:
        key = os.path.abspath(path)
    except (TypeError, ValueError):
        return
    with _CONFIG_CACHE_LOCK:
        _CONFIG_CACHE.pop(key, None)


def invalidate_config_cache(path=None):
    """供外部（如配置被其它通道修改时）显式清缓存。"""
    _config_cache_drop(path)


def normalize_config(cfg):
    try:
        _raw_max_tokens = int(cfg.get("max_tokens", 65536))
    except (TypeError, ValueError):
        _raw_max_tokens = 65536
    if _raw_max_tokens > MAX_OUTPUT_TOKENS:
        logger.warning(
            "配置 max_tokens=%s 超过统一输出上限 %s，已按上限生效（上下文规模请填 max_context_tokens）",
            _raw_max_tokens, MAX_OUTPUT_TOKENS,
        )
    # 输出 token 上限统一 clamp 到 MAX_OUTPUT_TOKENS：旧配置误把上下文规模（393200）填进输出预算
    cfg["max_tokens"] = max(1024, min(MAX_OUTPUT_TOKENS, _raw_max_tokens))

    seed = str(cfg.get("seed", "")).strip()
    if seed:
        try:
            seed = str(int(seed))
        except ValueError:
            seed = ""
    cfg["seed"] = seed

    # 显式标记必须是真布尔：旧配置/手改文件可能写成字符串 "false"（真值），
    # 若不做归一，会把「从未显式改过」误判成「用户主动选了 none」。
    cfg["thinking_explicit"] = as_bool(cfg.get("thinking_explicit"), False)
    _upgrade_legacy_thinking(cfg)
    if cfg.get("thinking") not in THINKING_MODES:
        cfg["thinking"] = "high"
    if cfg.get("scenario") not in SCENARIOS:
        cfg["scenario"] = "通用"

    base_url = str(cfg.get("base_url", "")).strip()
    if not (base_url.startswith("http://") or base_url.startswith("https://")):
        base_url = DEFAULT_BASE_URL
    # 兼容：把「完整端点」粘进网关地址（.../chat/completions）会让 SDK 再拼一次 → 404。
    # 统一去掉尾部 /chat/completions（保留 /v1 等版本段）。
    try:
        base_url = _dc.normalize_base_url(base_url) or DEFAULT_BASE_URL
    except Exception:
        pass
    cfg["base_url"] = base_url

    # 模型名归一：官方旧 Flash 模型名已下线并由服务端路由到 V4.1 Flash；
    # deepseek-v4-pro 是当前独立模型，不再迁移。这里仅对**官方端点**做旧 Flash
    # 别名迁移；自定义网关可能恰好重名，不擅自改写，用户仍可手填任意模型名。
    _default_model = getattr(_dc, "DEFAULT_MODEL", "deepseek-flash")
    _model = str(cfg.get("model") or "").strip() or _default_model
    if (cfg.get("base_url") == getattr(_dc, "DEFAULT_BASE_URL", "")
            and hasattr(_dc, "is_legacy_model") and _dc.is_legacy_model(_model)):
        _new = _dc.resolve_model(_model)
        logging.info("模型名归一：%s → %s（官方已统一为 V4.1 Flash）", _model, _new)
        _model = _new
    cfg["model"] = _model
    # 支持任意 OpenAI 兼容模型名（Profile 自定义端点场景），不再强制回退内置列表
    api_key = cfg.get("api_key")
    cfg["api_key"] = "" if api_key is None else str(api_key).strip()
    cfg["tools_enabled"] = as_bool(cfg.get("tools_enabled", True), True)
    cfg["privacy_mode"] = as_bool(cfg.get("privacy_mode", False))
    cfg["check_update"] = as_bool(cfg.get("check_update", False))
    cfg["welcomed"] = as_bool(cfg.get("welcomed", False))
    cfg["browser_headless"] = as_bool(cfg.get("browser_headless", True), True)
    # 采样参数：规范键是 custom_temperature / custom_top_p。
    # 历史坑：设置页写的是 temperature / top_p（预置方案也写这两个），而这里是
    # custom_*，于是滑块与「创作」预置的 1.3 温度一直空转。这里做一次性兼容迁移：
    # 若只有旧键就迁到新键，旧键保留（旧前端仍能读，不会显示成默认值）。
    for legacy, canon in (("temperature", "custom_temperature"),
                          ("top_p", "custom_top_p")):
        if cfg.get(canon) is None and cfg.get(legacy) is not None:
            cfg[canon] = cfg.get(legacy)
        if cfg.get(legacy) is None and cfg.get(canon) is not None:
            cfg[legacy] = cfg.get(canon)
    try:
        cfg["custom_temperature"] = max(0.0, min(2.0, float(cfg.get("custom_temperature", 1.0))))
    except (TypeError, ValueError):
        cfg["custom_temperature"] = 1.0
    try:
        cfg["custom_top_p"] = max(0.0, min(1.0, float(cfg.get("custom_top_p", 1.0))))
    except (TypeError, ValueError):
        cfg["custom_top_p"] = 1.0
    cfg["temperature"] = cfg["custom_temperature"]
    cfg["top_p"] = cfg["custom_top_p"]
    # 单条消息工具轮数上限：历史默认 0=不限，导致模型碎片循环把任务拖成十几分钟；
    # 现默认 24 轮。旧配置里没有 explicit 标记的 0 自动升级为 24；用户显式在设置页
    # 改成 0（或 API 显式提交 max_tool_rounds）才保留「不限」。
    cfg["max_tool_rounds_explicit"] = as_bool(cfg.get("max_tool_rounds_explicit"), False)
    try:
        cfg["max_tool_rounds"] = max(0, int(cfg.get("max_tool_rounds", 24)))
    except (TypeError, ValueError):
        cfg["max_tool_rounds"] = 24
    if not cfg["max_tool_rounds_explicit"] and cfg["max_tool_rounds"] == 0:
        cfg["max_tool_rounds"] = 24
    try:
        cfg["coding_max_tool_rounds"] = max(0, int(cfg.get("coding_max_tool_rounds", 64)))
    except (TypeError, ValueError):
        cfg["coding_max_tool_rounds"] = 64
    if cfg["coding_max_tool_rounds"] == 0:
        cfg["coding_max_tool_rounds"] = 64
    try:
        cfg["monthly_budget"] = max(0.0, float(cfg.get("monthly_budget", 0.0)))
    except (TypeError, ValueError):
        cfg["monthly_budget"] = 0.0
    cfg["block_on_budget"] = as_bool(cfg.get("block_on_budget", False))
    try:
        cfg["confirm_over_cost"] = max(0.0, float(cfg.get("confirm_over_cost", 0.0)))
    except (TypeError, ValueError):
        cfg["confirm_over_cost"] = 0.0
    cfg["confirm_plan"] = as_bool(cfg.get("confirm_plan", False))
    try:
        all_tool_names = [t["function"]["name"] for t in TOOLS]
    except (KeyError, TypeError):
        all_tool_names = []
    # v3.18 起没有第二条工具来源：运行时能力已并入 TOOLS（capability.refresh_capability_layers）
    valid_tool_names = set(all_tool_names)
    raw_tools = cfg.get("enabled_tools")
    if isinstance(raw_tools, list):
        cfg["enabled_tools"] = [n for n in raw_tools if n in valid_tool_names]
        # 升级合并：新版本新增的安全基础工具自动启用（旧配置无感知升级）
        for n in BUILTIN_TOOL_NAMES:
            if n in valid_tool_names and n not in cfg["enabled_tools"]:
                cfg["enabled_tools"].append(n)
    else:
        cfg["enabled_tools"] = list(BUILTIN_TOOL_NAMES)
    cfg["system_prompt"] = _upgrade_legacy_system_prompt(str(cfg.get("system_prompt", DEFAULT_SYSTEM_PROMPT)))
    # call_api 内网白名单：用户显式放行的本地/内网服务主机（精确匹配，建议 IP）
    try:
        raw_allow = cfg.get("call_api_allowed_hosts") or []
        if isinstance(raw_allow, list):
            _dc.CALL_API_ALLOWED_HOSTS = [
                str(h).strip() for h in raw_allow if str(h).strip()
            ]
    except Exception:
        _dc.CALL_API_ALLOWED_HOSTS = []

    try:
        cfg["max_context_chars"] = max(10000, int(cfg.get("max_context_chars", 500000)))
    except (TypeError, ValueError):
        cfg["max_context_chars"] = 500000
    try:
        cfg["max_context_tokens"] = max(8000, min(900000, int(cfg.get("max_context_tokens", 400000))))
    except (TypeError, ValueError):
        cfg["max_context_tokens"] = 400000
    try:
        cfg["min_kept_turns"] = max(3, min(500, int(cfg.get("min_kept_turns", 8))))
    except (TypeError, ValueError):
        cfg["min_kept_turns"] = 8
    # 请求超时（秒）：0 = 不限（默认不限）
    try:
        cfg["timeout"] = max(0.0, float(cfg.get("timeout", 0)))
    except (TypeError, ValueError):
        cfg["timeout"] = 0.0
    # 自定义主题：仅接受 dict 值，且名称不覆盖内置主题
    try:
        custom_themes = cfg.get("custom_themes") or {}
        if not isinstance(custom_themes, dict):
            custom_themes = {}
        cfg["custom_themes"] = {
            str(k): dict(v) for k, v in custom_themes.items()
            if isinstance(v, dict) and str(k) not in THEMES
        }
    except Exception:
        cfg["custom_themes"] = {}
    if cfg.get("theme") not in THEMES and cfg.get("theme") not in cfg.get("custom_themes", {}):
        cfg["theme"] = "paperwhite"
    cfg["json_output"] = as_bool(cfg.get("json_output", False))
    cfg["beta_api"] = as_bool(cfg.get("beta_api", False))
    cfg["peak_warning"] = as_bool(cfg.get("peak_warning", True), True)
    cfg["full_auto"] = as_bool(cfg.get("full_auto", False))
    cfg["suggestions_enabled"] = as_bool(cfg.get("suggestions_enabled", True), True)
    cfg["pure_chat"] = as_bool(cfg.get("pure_chat", False))
    try:
        cfg["evolution_reminder_days"] = max(0, min(90, int(cfg.get("evolution_reminder_days", 7))))
    except (TypeError, ValueError):
        cfg["evolution_reminder_days"] = 7
    try:
        cfg["inbound_port"] = max(0, min(65535, int(cfg.get("inbound_port", 0))))
    except (TypeError, ValueError):
        cfg["inbound_port"] = 0
    cfg["inbound_token"] = str(cfg.get("inbound_token", "") or "").strip()
    cfg["image_api_key"] = str(cfg.get("image_api_key", "") or "").strip()
    # 微博 Cookie（可选）：配置后 search_web 的 weibo 源才生效；未配置时该源自动跳过
    cfg["weibo_cookie"] = str(cfg.get("weibo_cookie", "") or "").strip()
    cfg["image_base_url"] = str(cfg.get("image_base_url", "") or "").strip()
    cfg["image_model"] = str(cfg.get("image_model", "gpt-image-1")).strip() or "gpt-image-1"
    cfg["vision_self_review"] = as_bool(cfg.get("vision_self_review", False))
    cfg["autostart"] = as_bool(cfg.get("autostart", False))
    cfg["strict_tools"] = as_bool(cfg.get("strict_tools", False))
    cfg["update_url"] = str(cfg.get("update_url", "") or "").strip()
    cfg["update_public_key"] = str(cfg.get("update_public_key", "") or "").strip()
    # 语音引擎配置规范化：engine 限 auto/sapi/edge/piper；piper_voice 限长度
    try:
        vc = cfg.get("voice_config") or {}
        if not isinstance(vc, dict):
            vc = {}
        eng = str(vc.get("engine") or "auto").strip().lower()
        if eng not in ("auto", "sapi", "edge", "piper"):
            eng = "auto"
        vc["engine"] = eng
        vc["piper_voice"] = str(vc.get("piper_voice") or "zh_CN-chaowen-medium").strip()[:80]
        cfg["voice_config"] = vc
    except Exception:
        pass
    return cfg


def load_config(config_path=None):
    """加载配置（进程内缓存，mtime+size 签名失效）。

    返回的是缓存内容的**深拷贝**：缓存的只是「解析结果」本身，每次调用都给调用方
    一份独立副本，可安全持有或原地修改（不会污染缓存、也不会影响并发读取方）。
    「读—改—写」仍推荐用 `mutable_config()`（语义等价，表达更清晰）。
    """
    if config_path is None:
        config_path = DEFAULT_CONFIG_PATH
    sig = None
    key = None
    if config_path:
        try:
            key = os.path.abspath(config_path)
        except (TypeError, ValueError):
            key = None
        if key is not None:
            sig = _config_sig(config_path)
            cached = _config_cache_get(key, sig) if sig is not None else None
            if cached is not None:
                return cached
    cfg = _load_config_uncached(config_path)
    if config_path and sig is not None:
        # 仅缓存「文件确实存在且可 stat」的情形；文件缺失时每次 stat 后走读默认，
        # 避免缓存「缺席」状态导致文件创建后仍读旧默认（首次启动/向导场景）。
        _config_cache_put(key, sig, cfg)
    return cfg


def mutable_config(config_path=None):
    """取一份**可安全修改**的配置副本（深拷贝），供「读—改—写」流程使用。

    `load_config` 已返回缓存内容的深拷贝，故此处直接复用（避免再套一层 deepcopy）。
    「改配置再 save_config」的路径都应改用本函数；save_config 会在 finally 里失效
    缓存，所以保存后不需要手动同步。
    """
    return load_config(config_path)


def _load_config_uncached(config_path):
    cfg = dict(DEFAULT_CONFIG)
    if config_path and os.path.exists(config_path):
        try:
            with open(config_path, encoding="utf-8") as f:
                data = json.load(f)
            cfg.update({k: data[k] for k in data if k in cfg})
        except Exception as e:
            logger.error("加载配置失败: %s", e)
    cfg["api_key"] = crypto.decrypt(cfg.get("api_key", ""))
    cfg["fallback_api_key"] = crypto.decrypt(cfg.get("fallback_api_key", ""))
    cfg["inbound_token"] = crypto.decrypt(cfg.get("inbound_token", ""))
    cfg["image_api_key"] = crypto.decrypt(cfg.get("image_api_key", ""))
    cfg["brain_community_brain_key"] = crypto.decrypt(cfg.get("brain_community_brain_key", ""))
    cfg["brain_community_shared_secret"] = crypto.decrypt(cfg.get("brain_community_shared_secret", ""))
    cfg["weibo_cookie"] = crypto.decrypt(cfg.get("weibo_cookie", ""))
    return normalize_config(cfg)


def _disk_cipher(config_path, key):
    """读取磁盘上某敏感字段的 dpapi: 密文；不存在或非密文返回 None。"""
    try:
        if config_path and os.path.exists(config_path):
            with open(config_path, encoding="utf-8") as f:
                v = json.load(f).get(key)
            if isinstance(v, str) and v.startswith(crypto.PREFIX):
                return v
    except Exception:
        pass
    return None


def save_config(cfg, config_path=None):
    if config_path is None:
        config_path = DEFAULT_CONFIG_PATH
    try:
        data = dict(cfg)
        # 三个敏感字段统一处理：
        # - 明文非空 → 加密写入；
        # - 明文为空（含 DPAPI 解密失败返回 "" 的情况）但磁盘仍有密文 → 保留磁盘原密文。
        #   否则一次「无关设置」的保存会把解密失败的密文抹成空串，Key 不可逆丢失。
        # - 加密失败（CryptError）→ 保留磁盘原密文，绝不写明文、绝不静默删除。
        for secret_key in ("api_key", "fallback_api_key", "inbound_token", "image_api_key",
                           "brain_community_brain_key", "brain_community_shared_secret",
                           "weibo_cookie"):
            plain = cfg.get(secret_key, "")
            disk_cipher = _disk_cipher(config_path, secret_key)
            if not plain and disk_cipher:
                data[secret_key] = disk_cipher
                continue
            try:
                data[secret_key] = crypto.encrypt(plain)
            except crypto.CryptError:
                if disk_cipher:
                    data[secret_key] = disk_cipher
                    logger.error("%s 加密失败，已保留磁盘原密文，请检查系统环境", secret_key)
                else:
                    # 加密失败且无磁盘密文可留：绝不静默删除密钥（否则不可逆丢失）。
                    # 直接中止本次保存，交由上层提示用户处理。
                    logger.error("%s 加密失败且无磁盘密文，已中止本次配置保存（不写明文、不删密钥）", secret_key)
                    return False
        tmp = config_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, config_path)
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
    except Exception as e:
        logger.error("保存配置失败: %s", e)
        return False
    finally:
        # 保存后显式失效缓存（无论成功与否都强制下次重读，杜绝陈旧视图）
        try:
            _config_cache_drop(config_path)
        except Exception:
            pass
    return True
