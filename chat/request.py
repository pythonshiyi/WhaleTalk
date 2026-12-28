"""chat 请求装配阶段（P1-1：从 DeepSeekClient.chat 抽出）。

职责：把「本轮参数 + 工具开关 + 联网策略 + 安全约束 + smart_tools 能力地图状态」
装配成 RequestState；不发送请求、不碰回调、不做 IO。
依赖 deepseek_client 的模块级常量/函数时在函数内 `import deepseek_client as dc`
（延迟导入避免循环依赖，且能感知测试对模块属性的 monkeypatch）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set

import logging

logger = logging.getLogger("whaletalk")


def preactivate_history_tools(
    messages: List[Dict[str, Any]],
    activated: Set[str],
    available: Set[str],
) -> Set[str]:
    """把本会话历史里实际调用过的工具重新加入激活集。

    模型天然认为「上一轮用过的工具这一轮仍然可用」，会直接尝试调用 write_file
    等历史工具。smart_tools 首轮若只下发 activate_tools，模型会尝试调用未出现在
    tools schema 中的工具：推理型网关此时可能只返回 reasoning_content，既无正文
    也无 tool_calls（表现为「只思考、不回复」）。历史调用过的可用工具必须从
    第一轮起就带完整 schema。
    """
    for m in messages:
        if not (isinstance(m, dict) and m.get("role") == "assistant"):
            continue
        for tc in (m.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            name = fn.get("name") if isinstance(fn, dict) else None
            if name and name in available:
                activated.add(name)
    return activated


@dataclass
class RequestState:
    """一次 chat 调用中会被循环读写的请求态（原 chat() 里的局部变量集合）。"""

    kwargs: Dict[str, Any]
    work: List[Dict[str, Any]]
    all_tools: List[Dict[str, Any]]
    smart_avail: bool
    activated: Set[str]
    plan: str                       # off / native / hybrid / crawler
    extra_native: List[Any]
    extra_crawl_allowed: bool
    search_hint: str
    index_msg: Optional[Dict[str, Any]]
    hint_msg: Optional[Dict[str, Any]] = None
    hint_key: Any = None
    index_shown: bool = False
    smart_round: bool = False
    coding_task: bool = False


def build_request_state(
    client,
    *,
    eff_model: str,
    work: List[Dict[str, Any]],
    scenario: str,
    max_tokens: int,
    json_output: bool,
    thinking_key: str,
    thinking: str,
    temperature: Optional[float],
    top_p: Optional[float],
    seed: Any,
    stop: Any,
    logprobs: bool,
    tool_choice: Any,
    continue_prefix: bool,
    tools_enabled: bool,
    enabled_tools: Any,
    web_search: bool,
    pure_chat: bool,
    strict_tools: bool,
    smart_tools: bool,
    preset_tools: Any,
) -> RequestState:
    """装配 kwargs 与工具/能力地图状态；语义与原 chat() 内联实现逐行一致。"""
    import deepseek_client as dc

    cfg = dc.SCENARIOS.get(scenario, dc.SCENARIOS["通用"])
    kwargs: Dict[str, Any] = {
        "model": eff_model,
        "messages": work,
        "max_tokens": max_tokens,
        "stream": True,
    }

    # 流式 usage：官方/兼容端点需要显式请求才会返回末尾 usage chunk；但少数第三方
    # 网关不认该字段并直接 400 —— 与其它官方专属字段一致，仅官方端点下发。
    if client.is_official:
        kwargs["stream_options"] = {"include_usage": True}
    # 能识别「思考开关 + effort」的端点：DeepSeek 官方，以及 OpenCode Go/Zen。
    reasoning_capable = client.is_official or dc.is_opencode_endpoint(client.base_url)

    if thinking_key == "auto":
        effort = dc._auto_effort(work)
    elif thinking_key == "none":
        effort = "none"
    else:
        effort = dc.EFFORT_BY_THINKING.get(thinking_key)
    thinking_on = effort != "none"

    # thinking 开关（extra_body）：官方/推理网关**开与关都下发**；非推理网关仅在关闭时
    # 尝试下发，不支持的网关由 _create_with_retry 捕获 400 后自动去掉该字段重试。
    if reasoning_capable or not thinking_on:
        kwargs["extra_body"] = {
            "thinking": {"type": "enabled" if thinking_on else "disabled"}
        }
    if json_output:
        kwargs["response_format"] = {"type": "json_object"}
    if stop:
        if isinstance(stop, str):
            kwargs["stop"] = [stop]
        elif isinstance(stop, (list, tuple)):
            kwargs["stop"] = [str(s) for s in stop][:16]
    if logprobs:
        kwargs["logprobs"] = True
    if tool_choice is not None:
        kwargs["tool_choice"] = tool_choice
    # 官方思考模式不支持 tool_choice=required 或指定具体工具（会 400）；
    # 仅 auto / none 合法，其余收口为 auto。
    if thinking_on and reasoning_capable and kwargs.get("tool_choice") is not None:
        _tc = kwargs["tool_choice"]
        if isinstance(_tc, str):
            if _tc.strip().lower() not in ("auto", "none"):
                kwargs["tool_choice"] = "auto"
        elif isinstance(_tc, dict):
            kwargs["tool_choice"] = "auto"
    if continue_prefix and work and work[-1].get("role") == "assistant" and client.is_official:
        last = dict(work[-1])
        last["prefix"] = True
        work[-1] = last
    if thinking_on and reasoning_capable:
        if not effort:
            effort = cfg["reasoning_effort"]
        kwargs["reasoning_effort"] = effort
    else:
        kwargs["temperature"] = cfg["temperature"] if temperature is None else temperature
        kwargs["top_p"] = cfg["top_p"] if top_p is None else top_p
    if seed is not None:
        kwargs["seed"] = seed

    all_tools = dc._cached_all_tools()
    # 兜底：array 参数缺 items 会导致 API 400，内置/自定义/插件工具一律补齐
    dc._patch_array_items(all_tools)
    # smart_tools：enabled_tools 为 None 或「覆盖全部工具」时视为全量 → 可启用点菜
    builtin_names = {t["function"]["name"] for t in dc.TOOLS}
    if enabled_tools is not None:
        sel_names = set(enabled_tools)
        if not (sel_names >= builtin_names):
            enabled_tools = list(sel_names)
            smart_avail = False
        else:
            enabled_tools = None
            smart_avail = True
    else:
        smart_avail = True
    smart_avail = bool(smart_tools and tools_enabled and smart_avail)
    # 联网策略：一次请求内固定，工具装配与提示词共用同一判定
    plan = dc._search_plan(client, web_search)
    extra_native = list(dc.NATIVE_WEB_TOOLS) if plan in ("native", "hybrid") else []
    extra_crawl_allowed = plan in ("crawler", "hybrid")
    safety_level = dc.safety_check_level() if client.is_official else ""
    if safety_level:
        kwargs["safety_check"] = {"level": safety_level}
    if extra_native or safety_level:
        for _k in ("response_format", "logprobs", "top_logprobs"):
            kwargs.pop(_k, None)
        _tc = kwargs.get("tool_choice")
        if _tc is not None:
            _tcs = str(_tc).strip()
            if (_tcs in dc.NATIVE_WEB_TOOL_TYPES or _tcs == "required"
                    or (safety_level and not extra_native and _tcs not in ("auto", "none"))):
                kwargs["tool_choice"] = "auto"
    search_hint = (
        dc.NATIVE_WEB_HINT if plan == "native"
        else dc.HYBRID_SEARCH_HINT if plan == "hybrid"
        else dc.WEB_SEARCH_HINT
    )
    activated = set(preset_tools or ())
    import config_defaults as _cd
    coding_task = _cd.is_coding_task_messages(work)
    if coding_task:
        # 编码任务默认把主链路工具直接预激活：避免 smart_tools 下先浪费一轮
        # activate_tools 才发现 read_file/edit_file/run_tests/verify 等工具。
        _avail = {t["function"]["name"] for t in all_tools if t.get("function")}
        activated.update(n for n in _cd.CODING_TOOLS if n in _avail)
    if smart_avail:
        # 历史里实际调用过的工具始终预激活（确定性，不依赖关键词/模型自觉）：
        # 模型会理所当然地继续调用上一轮用过的工具，首轮缺 schema 就会只思考不输出。
        _avail_names = {t["function"]["name"] for t in all_tools if t.get("function")}
        preactivate_history_tools(work, activated, _avail_names)
        if dc._tool_preactivate_enabled():
            dc._preactivate_from_messages(work, activated)
    index_msg = None
    if smart_avail:
        index_msg = {
            "role": "system",
            "content": dc.build_tool_index(all_tools, max_chars=dc._tool_map_budget()),
        }
    if pure_chat:
        # 纯对话模式：默认完全不传 tools schema；web_search 开启时仅注入 search_web 等联网工具
        if web_search and plan != "off":
            _tools = list(extra_native)
            if extra_crawl_allowed:
                _crawl = [t for t in all_tools if t["function"]["name"] in dc.WEB_SEARCH_TOOLS]
                _tools += dc._strictify_tools(_crawl) if strict_tools else list(_crawl)
            if _tools:
                kwargs["tools"] = _tools
                work = work + [{"role": "system", "content": search_hint}]
    elif tools_enabled:
        tools = all_tools
        if enabled_tools is not None:
            tools = [
                t for t in all_tools
                if t["function"]["name"] in enabled_tools
                or t["function"]["name"] in dc.SELF_EVOLUTION_TOOLS
            ]
            smart_avail = False
        if tools:
            _tool_list = dc._strictify_tools(tools) if strict_tools else list(tools)
            _names = {t["function"]["name"] for t in _tool_list if t.get("function")}
            if extra_crawl_allowed:
                _tool_list += [
                    t for t in all_tools
                    if t["function"]["name"] in dc.WEB_SEARCH_TOOLS
                    and t["function"]["name"] not in _names
                ]
            _tool_list += list(extra_native)
            kwargs["tools"] = _tool_list
            if plan != "off":
                work = work + [{"role": "system", "content": search_hint}]
    elif any(t["function"]["name"] in dc.SELF_EVOLUTION_TOOLS for t in all_tools):
        kwargs["tools"] = [
            t for t in all_tools if t["function"]["name"] in dc.SELF_EVOLUTION_TOOLS
        ]

    return RequestState(
        kwargs=kwargs,
        work=work,
        all_tools=all_tools,
        smart_avail=smart_avail,
        activated=activated,
        plan=plan,
        extra_native=extra_native,
        extra_crawl_allowed=extra_crawl_allowed,
        search_hint=search_hint,
        index_msg=index_msg,
        smart_round=smart_avail,
        coding_task=coding_task,
    )


def inject_trailing(req_msgs: List[Dict[str, Any]], trailing: Any) -> List[Dict[str, Any]]:
    """把动态上下文（trailing_text）追加到最近一条 user 消息尾部；callable 每轮重新求值。"""
    _trailing_now = trailing() if callable(trailing) else trailing
    if not _trailing_now:
        return req_msgs
    req_msgs = list(req_msgs)
    for i in range(len(req_msgs) - 1, -1, -1):
        if req_msgs[i].get("role") == "user":
            last = dict(req_msgs[i])
            if isinstance(last.get("content"), list):
                last["content"] = list(last["content"]) + [
                    {"type": "text", "text": _trailing_now}
                ]
            else:
                last["content"] = str(last.get("content") or "") + "\n\n" + _trailing_now
            req_msgs[i] = last
            break
    else:
        req_msgs.append({"role": "user", "content": _trailing_now})
    return req_msgs
