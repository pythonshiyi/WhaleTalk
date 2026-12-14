"""🤖 智能体内核 —— DeepSeek-V4.1-Flash-1214 并行工具调用智能体（固定能力）。

为什么单独工具域：dscope 内核需要一次多轮 tool_calls 闭环，与主循环（用户→模型→
工具→模型）是**嵌套**关系。把它包成单个工具后，主模型可以「开一个子智能体」
去跑一段多轮推理，结果以文本回填，不改主循环结构。

与 subagent_run 的区别（两者并存，职责不同）：
  subagent_run  并行派发**多个**子代理，各自独立出结论（广度）
  ds_agent      跑**一条**多轮工具闭环，内部并行工具调用、自纠错（深度）

依赖注入：不直连网络。api_key / base_url / model 从鲸语运行态读取，http 客户端
经 get_client 注入，使鲸语的代理策略与出口控制能接管真实请求。
"""

import json
import os

from toolkit import tool
from toolkit import fail


def _dc():
    """延迟取主模块：避免导入期循环（dc → agent_tools → 本模块 → dc）。"""
    import deepseek_client
    return deepseek_client


def _config_path():
    """解析鲸语配置文件路径。

    正常进程内 api_server 已接线 config_utils.DEFAULT_CONFIG_PATH；但工具也可能
    在「未经 api_server 引导」的上下文被调用（评测/独立脚本），此时该值为 None，
    load_config(None) 会静默返回不含密钥的默认配置——必须自己兜底。
    """
    env = os.environ.get("WHALETALK_CONFIG", "").strip()
    if env:
        return env
    here = os.path.dirname(os.path.abspath(__file__))     # agent_tools/
    root = os.path.dirname(here)                          # 项目根
    return os.path.join(root, "config.json")


def _current_config():
    """读鲸语当前生效配置（config_utils 内部已完成 DPAPI 解密）。

    deepseek_client 模块级没有 API_KEY/BASE_URL 常量——密钥只在调用期现取，
    所以不能靠 getattr(dc, "API_KEY") 拿 key（那永远为空）。
    """
    try:
        import config_utils
        path = getattr(config_utils, "DEFAULT_CONFIG_PATH", None) or _config_path()
        cfg = config_utils.load_config(path)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _resolve_credentials(api_key="", base_url="", model=""):
    """凭据优先级：显式入参 > 鲸语当前配置 > 环境变量 > 默认网关。"""
    cfg = _current_config()
    key = str(api_key or "").strip() or str(cfg.get("api_key") or "").strip() \
        or os.environ.get("DEEPSEEK_API_KEY", "").strip()
    base = str(base_url or "").strip() or str(cfg.get("base_url") or "").strip() \
        or os.environ.get("DEEPSEEK_BASE_URL", "").strip()
    mdl = str(model or "").strip() or str(cfg.get("model") or "").strip() or "deepseek-v4.1-flash"
    return key, base, mdl


def _make_http_getter(dc):
    """把真实 http 请求交给鲸语的出口策略（若存在），否则退回裸 httpx。

    鲸语不同版本导出的辅助函数名不完全一致，此处按候选名探测；都找不到时
    不报错，直接用 httpx——宁可跑起来，也不因可选优化而失败。
    """
    for name in ("_http_client", "make_http_client", "get_http_client"):
        fn = getattr(dc, name, None)
        if callable(fn):
            def _getter(_fn=fn):
                return _fn()
            return _getter
    return None


def _summarize(result, max_output_chars=400):
    """把 RunResult 压成给主模型看的紧凑文本：只留结论 + 关键执行证据。"""
    lines = []
    total_tools = 0
    parallel_rounds = 0
    failed = 0
    for st in result.steps:
        if len(st.tool_results) > 1:
            parallel_rounds += 1
        for tr in st.tool_results:
            total_tools += 1
            if not tr.get("ok"):
                failed += 1
                lines.append(f"  ✗ {tr.get('name')} -> {(tr.get('error') or '')[:120]}")
            else:
                out = str(tr.get("output") or "")[:max_output_chars]
                lines.append(f"  ✓ {tr.get('name')} -> {out}")

    head = (
        f"轮次 {result.rounds}｜工具调用 {total_tools} 个（其中 {parallel_rounds} 轮并行）"
        f"｜失败 {failed}｜停止原因 {result.stopped_reason}"
        f"｜tokens {result.usage.get('completion_tokens', 0)}"
        f"（思考 {result.usage.get('reasoning_tokens', 0)}）"
        f"｜耗时 {result.usage.get('elapsed_sec', 0)}s"
        f"｜费用 {result.usage.get('cost', 0)}"
    )
    body = "\n".join(lines) if lines else "（未调用工具）"
    return f"{head}\n\n工具执行记录：\n{body}\n\n结论：\n{result.answer.strip()}"


@tool(
    {
        "type": "function",
        "function": {
            "name": "ds_agent",
            "description": (
                "深度智能体（1214 内核）：跑一条多轮工具调用闭环，模型在一轮内并行发起多个工具、"
                "自行纠错，最后给出结论。适合需要「先算/先查/先统计、再汇总」的多步推理任务，"
                "尤其当多个子任务是独立的（如同时算三个式子、同时统计两段文本）。"
                "与 subagent_run 的区别：subagent_run 并行派发多个子代理（广度），"
                "ds_agent 跑一条深度闭环（深度）；两者可嵌套使用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {"type": "string", "description": "要完成的任务，写清目标与判断标准"},
                    "max_rounds": {"type": "integer", "description": "可选：工具轮次上限 1-10（默认 5）"},
                    "system_prompt": {"type": "string", "description": "可选：覆盖默认智能体系统提示（如指定输出格式、角色）"},
                    "api_key": {"type": "string", "description": "可选：不填则用鲸语当前 API Key"},
                    "base_url": {"type": "string", "description": "可选：不填则用鲸语当前 base_url"},
                    "model": {"type": "string", "description": "可选：不填则用鲸语当前模型"},
                },
                "required": ["task"],
            },
        },
    },
    groups=['💻 编程与执行'],
    phrases='运行深度智能体（多轮并行工具闭环）',
    preactivate=(("子代理", "并行处理", "子智能体", "分头做",
                  "深度智能体", "多轮工具", "并行工具调用", "智能体内核", "ds_agent"),),
)
def ds_agent(task, max_rounds=5, system_prompt="", api_key="", base_url="", model=""):
    """跑一条 1214 多轮工具闭环，返回紧凑结论 + 执行证据。"""
    text = str(task or "").strip()
    if not text:
        return fail("task 必填（要完成的任务描述）")

    try:
        rounds = int(max_rounds or 5)
    except (TypeError, ValueError):
        return fail("max_rounds 必须是整数")
    rounds = max(1, min(rounds, 10))

    key, base, mdl = _resolve_credentials(api_key, base_url, model)
    if not key:
        return fail("缺少 API Key：请在鲸语设置里填写，或传 api_key")

    try:
        # dscope 是仓库根目录下的顶层包（与 deepseek_client 同级），不是 agent_tools 子包。
        from dscope.agent import DEFAULT_SYSTEM, Agent
        from dscope.builtin_tools import build_default_registry
        from dscope.client import DeepSeekClient
    except ImportError:
        from agent_tools.dscope.agent import DEFAULT_SYSTEM, Agent  # type: ignore
        from agent_tools.dscope.builtin_tools import build_default_registry  # type: ignore
        from agent_tools.dscope.client import DeepSeekClient  # type: ignore

    dc = _dc()
    client = DeepSeekClient(
        api_key=key,
        base_url=base or None,
        model=mdl,
        get_client=_make_http_getter(dc),
    )
    try:
        agent = Agent(
            client=client,
            registry=build_default_registry(),
            system_prompt=str(system_prompt or "").strip() or DEFAULT_SYSTEM,
            max_rounds=rounds,
        )
        result = agent.run(text)
    except Exception as e:  # noqa: BLE001 —— 统一转成工具失败文案，不让异常击穿主循环
        return fail(f"智能体执行失败: {type(e).__name__}: {e}")
    finally:
        client.close()

    summary = _summarize(result)
    # 轨迹可选落盘，便于事后复盘；写失败不影响返回
    try:
        wd = str(getattr(dc, "WORKING_DIR", "") or "").strip()
        if wd:
            from pathlib import Path
            d = Path(wd) / "traces"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"ds_agent_{int(result.usage.get('calls', 0))}_{abs(hash(text)) % (10 ** 8)}.json").write_text(
                json.dumps({"task": text, "result": result.as_dict()}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    except Exception:  # noqa: BLE001  # silent-except: 轨迹落盘可选，失败不影响工具返回
        pass

    return summary
