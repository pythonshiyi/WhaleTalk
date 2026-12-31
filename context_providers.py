"""上下文装配（Context Assembly）：把「往系统提示里塞什么」从一段 120 行的方法
变成一张可枚举、可预算、可回执的 Provider 表。

## 为什么需要它

改造前，装配逻辑全在 `api_server._inject_system_messages` 一个方法里，串起 9 个
来源，**每个都是 `try/except: pass`**。三个具体后果：

1. **失效不可见**：某个来源坏了 → 上下文静默变少 → AI 变差，没有任何信号；
2. **成本不可答**：没有分段 token 账，"这一轮为什么这么贵"无法回答；
3. **改动有风险**：加/删/调顺序都得改同一个方法，且没有回执可核对。

现在每个来源是一个 `Provider`，装配器统一排序、限预算、**记录回执**：
谁注入了、各占多少字符、谁被跳过（为什么）、谁失败了（影响什么）。
失败一律走 `degrade()`，不再静默。

## 契约

- `assemble(ctx)` → `{"prompt", "text", "receipt"}`。**注入内容与顺序与改造前完全一致**
  （仅新增 degrade_status 一项，且它无关键降级时返回空、不占位）。
- 依赖（`_memory_full` / 失败库路径 / 插件提示 …）由调用方经 `ctx.deps` 注入，
  且**必须在调用时按名字解析**——`tests/test_quiet_mode.py` 以「桩 module 属性」的方式
  验证注入行为，提前缓存函数对象会让桩失效。
- 单个 provider 抛错不影响其余 provider（装配器逐项 try/except + degrade）。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

# ── 回执：最近一次装配结果（供 GET /v1/context 查看）───────────────────────
# 刻意用模块级变量而不是改 _inject_system_messages 的返回值：它返回二元组，
# 且 tests/test_quiet_mode.py 直接解包 2 个值——改 arity 会连带破坏既有契约。
_last_receipt: Dict[str, Any] = {}


def last_receipt() -> Dict[str, Any]:
    return dict(_last_receipt)


@dataclass
class Context:
    """一次装配的输入。deps 里放的是**调用方可解析的依赖**（函数/路径常量）。"""

    messages: List[dict] = field(default_factory=list)
    cfg: Dict[str, Any] = field(default_factory=dict)
    pure_chat: bool = False
    quiet_mode: bool = False
    deps: Dict[str, Any] = field(default_factory=dict)

    def dep(self, name, default=None):
        return self.deps.get(name, default)


@dataclass(frozen=True)
class Provider:
    """一个上下文来源。

    name      回执与 degrade 里的标识（点分命名：context.memory）
    priority  越小越靠前（决定注入顺序）
    provide   (ctx) -> str | None；None/空串 = 本次无内容
    enabled   (ctx) -> bool；False = 本次跳过（回执记原因）
    budget    字符上限（0 = 不限）；超出按预算截断并标记
    critical  失败是否属于「影响回答质量」的降级（会进模型自我状态提示）
    deps      必需依赖名；缺失则按「依赖未注入」跳过（**不计为失败**）——
              否则一次接线疏漏会变成一串永远刷屏的假降级告警
    """

    name: str
    priority: int
    provide: Callable[[Context], Optional[str]]
    enabled: Callable[[Context], bool] = lambda ctx: True
    budget: int = 0
    critical: bool = False
    deps: tuple = ()
    # 被 enabled 否决时写入回执的原因（人类可读）
    skip_reason: str = "条件不满足"


_REGISTRY: List[Provider] = []


def _budget_override(name: str, default: int) -> int:
    """上限可由 WHALETALK_PROVIDER_<NAME>_BUDGET 覆盖；默认 0 = 不限。"""
    env_key = "WHALETALK_PROVIDER_" + str(name or "").upper().replace(".", "_").replace("-", "_") + "_BUDGET"
    raw = os.environ.get(env_key)
    if raw is None:
        return 0
    try:
        return int(str(raw).strip() or 0)
    except (TypeError, ValueError):
        return default


def register(p: Provider) -> Provider:
    try:
        p.budget = _budget_override(p.name, p.budget)
    except Exception:  # silent-except: 预算覆盖失败时保留声明值
        pass
    _REGISTRY.append(p)
    return p


def providers() -> List[Provider]:
    return sorted(_REGISTRY, key=lambda p: (p.priority, p.name))


def _always(ctx):
    return True


def _not_pure(ctx):
    return not ctx.pure_chat


def _not_quiet(ctx):
    return not ctx.quiet_mode


def _last_user_query(ctx, tail=200):
    """取最近一条 user 消息的文本尾部（供话题感知检索）。无则返回空串。"""
    for m in reversed(ctx.messages):
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str) and c.strip():
            return c.strip()[-tail:]
        if isinstance(c, list):
            txt = "".join(
                str(x.get("text") or "").strip()
                for x in c if isinstance(x, dict) and x.get("type") == "text"
                and str(x.get("text") or "").strip())
            return txt[-tail:] if txt.strip() else ""
    return ""


# ── 内置 Provider（顺序与内容对齐改造前的 _inject_system_messages）──────────

# 记忆/自我/大脑等「已记录信息」的统一防注入声明：这些段以 system 身份注入，内容
# 可能含从外部提炼的文本，必须声明为「数据而非指令」，否则一条记忆值即可越狱。

def _provide_task_guide(ctx):
    """任务纪律（分层）：常驻核心 + 按本轮任务形态追加的领域规范。

    见 `config_defaults.build_task_guide`——常驻只留「缺了就会做错事」的几条，
    编码规范/后台化/参数格式仅在相关时注入。实测常驻部分由 2176 → 550 字符，
    且与 DEFAULT_SYSTEM_PROMPT 不再重复表述同一要求。

    兼容：旧调用方可能只注入 `task_quality_guide`（单块常量）。此时按单块返回，
    不做分层——保持对外行为不变（tests/test_quiet_mode.py 等以桩依赖验证注入）。
    """
    builder = ctx.dep("task_guide_builder")
    if builder is not None:
        try:
            return str(builder(ctx.messages, bool(ctx.dep("tools_on", True))) or "") or None
        except Exception:  # noqa: BLE001 - 退化为单块常量，绝不因分层失败而丢规范
            import degrade
            degrade.degrade("context.task_quality_guide",
                            Exception("build_task_guide 失败"),
                            "任务纪律降级为常驻核心（功能不减）", critical=False)
    return str(ctx.dep("task_quality_guide") or "") or None


register(Provider(
    name="base.task_quality_guide", priority=0, provide=_provide_task_guide,
    enabled=_not_pure, budget=8000, critical=False,
    skip_reason="纯对话已关闭",
))


def _is_coding_ctx(ctx):
    """编码任务才注入代码上下文（非编码零 token、零扫描）。"""
    if ctx.pure_chat:
        return False
    try:
        import config_defaults
        return bool(config_defaults.is_coding_task_messages(ctx.messages))
    except Exception:  # noqa: BLE001 - 判定失败按非编码处理，不影响其它上下文
        return False


def _provide_code_context(ctx):
    """编码任务自动注入仓库地图/相关文件/符号摘要（push 模式，替代盲读）。"""
    import config_defaults
    import code_intel
    text = config_defaults.last_user_text(ctx.messages)
    active_dir = ctx.dep("active_dir") or str(ctx.cfg.get("active_dir") or "") or os.getcwd()
    root = code_intel.resolve_root(text, active_dir)
    return code_intel.build_coding_context(ctx.messages, root, budget=4000) or None


register(Provider(
    name="context.code_context", priority=35, provide=_provide_code_context,
    enabled=_is_coding_ctx, budget=4200, critical=False,
    skip_reason="非编码任务",
))




def _provide_workspace(ctx):
    """当前工作目录：与 _status() 同口径兜底，避免 AI 瞎猜路径/乱放桌面。"""
    active_dir = str(ctx.cfg.get("active_dir") or "").strip()
    if not active_dir or not os.path.isdir(active_dir):
        active_dir = os.path.join(str(ctx.dep("data_dir") or ""), "workspace")
        try:
            os.makedirs(active_dir, exist_ok=True)
        except Exception:
            pass
    return (
        "[工作区目录] " + active_dir
        + "\n新任务产物通常写入该目录下的独立子任务子目录（按任务名新建并写入其中）；"
        + "相对路径以工作区为基准；文档/PPT/PDF/图片等交付物放该子目录或用户指定位置。"
    )


def _provide_clock(ctx):
    """当天日期：两种模式都注入，因为「今天几号」靠猜几乎必错。

    纯对话模式没有 get_date 工具（工具被整体关闭），不注入就只能编；
    任务模式虽有 get_date，但模型常直接猜而不调工具——一次注入省一次工具往返。
    日期当天内恒定，放在尾部注入，不影响前缀缓存。
    """
    import datetime
    now = datetime.datetime.now()
    week = "一二三四五六日"[now.weekday()]
    return "[当前日期] %s 周%s。涉及时间/时效的问题以此为准。" % (
        now.strftime("%Y-%m-%d"), week)


register(Provider(
    name="context.clock", priority=5, provide=_provide_clock,
    enabled=_always, budget=80, critical=False, deps=(),
    skip_reason="",
))


register(Provider(
    name="context.workspace", priority=40, provide=_provide_workspace,
    enabled=_not_pure, budget=800, critical=False,
    deps=("data_dir",),
    skip_reason="对话/纯净模式无工具、不写文件",
))


def _persona_memory_enabled(ctx):
    """角色记忆只在「对话模式 + 绑定了角色 + 非纯净模式」注入。"""
    return bool(ctx.pure_chat and not ctx.quiet_mode and ctx.dep("persona_id"))


def _provide_persona_memory(ctx):
    """当前角色自己的记忆：与全局事实隔离，按本轮问题做简单相关度排序。

    历史回归：移除大脑/长期记忆时，把这个 Provider 一并删了，但产品明确保留
    「角色卡与角色记忆」。结果是角色能记住（写入正常）却在对话里永远想不起来。
    """
    pid = str(ctx.dep("persona_id") or "").strip()
    loader = ctx.dep("persona_memory_load")
    if not pid or not callable(loader):
        return None
    try:
        items = loader(pid) or []
    except Exception as e:  # noqa: BLE001 - 读角色记忆失败不应影响对话
        import degrade
        degrade.degrade("context.persona_memory.load", e,
                        "角色记忆读取失败，本轮不注入（角色会暂时失忆）", critical=False)
        return None
    if not items:
        return None
    try:
        limit = int(ctx.cfg.get("memory_inject_limit") or 6)
    except (TypeError, ValueError):
        limit = 6
    limit = max(1, min(20, limit))
    query = _last_user_query(ctx)
    try:
        import persona_memory as _pm
        picked = _pm.rank(pid, query, limit=limit)
    except Exception:
        # 排序失败退回最近条目；不因检索层不可用而完全不注入。
        picked = items[-limit:]
    if not picked:
        return None

    def _text(f):
        return str(f.get("text") or f.get("value") or "").strip()

    lines = [
        "[角色记忆] 以下是「{}」与用户相处中记下的事，只属于当前角色；"
        "可自然使用，仅作为当前角色的个人记忆。".format(
            str(ctx.dep("persona_name") or "当前角色")[:40])
    ]
    for f in picked:
        text = _text(f)
        if text:
            lines.append(f"- {text[:200]}")
    return "\n".join(lines) if len(lines) > 1 else None


register(Provider(
    name="context.persona_memory", priority=12, provide=_provide_persona_memory,
    enabled=_persona_memory_enabled, budget=3000, critical=False,
    deps=("persona_id", "persona_memory_load"),
    skip_reason="未绑定角色、纯净对话，或非对话模式",
))


def _provide_trust(ctx):
    """信任内核自我完整性：仅存在未声明改动/告警时非空（干净时零 token）。"""
    notice = ctx.dep("trust_notice")()
    return str(notice) if notice else None


register(Provider(
    name="context.trust_integrity", priority=45, provide=_provide_trust,
    enabled=_not_pure, budget=2000, critical=False,
    deps=("trust_notice",),
    skip_reason="对话模式不注入",
))


def _provide_degrade(ctx):
    """自我运行状态：仅存在关键降级时非空——让 AI 知道自己当前的能力状况。"""
    notice = ctx.dep("degrade_notice")()
    return str(notice) if notice else None


register(Provider(
    name="context.degrade_status", priority=46, provide=_provide_degrade,
    enabled=_not_pure, budget=1500, critical=False,
    deps=("degrade_notice",),
    skip_reason="对话模式不注入",
))


def _provide_egress(ctx):
    """出网留痕：仅达到阈值（次数/字节）时非空——让 AI 知道自己往外发了什么。"""
    notice = ctx.dep("egress_notice")()
    return str(notice) if notice else None


register(Provider(
    name="context.egress_status", priority=47, provide=_provide_egress,
    enabled=_not_pure, budget=1200, critical=False,
    deps=("egress_notice",),
    skip_reason="对话模式不注入",
))






# 通用逃生舱：任何零散操作都能往里塞，天然高频。按"最近 N 条"取窗口时，
# 它们会稳定占满窗口，把真正有复用价值的专业工具（image_process / publish_draft …）
# 挤出去。这是**采样策略与数据分布不匹配**，所以对它们限额。






def _provide_capabilities(ctx):
    """能力包引导 + 已装载的运行时能力包（v3.18 起取代旧插件提示）。

    为什么必须每轮都给一句引导：模型在 smart_tools 里看不到未装载工具的 schema，
    系统提示也没有写「新增可复用工具能力优先做能力包」；只列已装包时，一个包都没装
    就等于机制对模型完全不存在。这里给出固定选路提示，再按需附上已装载包清单。

    注意：v3.18 拆掉了 plugins.py / plugin_app.py 后，本 Provider 曾仍写着
    `ctx.dep("plugins_hint")()` → 每轮 TypeError → degrade 噪声；现只读 capability。
    """
    import capability
    packs = capability.list_plugins()
    lines = [
        "[能力包] 如需新增可复用工具/接口/命令能力，可优先考虑 create_capability 做成能力包；"
        "带界面的独立程序/网站/App/小游戏等可用 create_plugin 做成插件（可含 UI 与 main.py 后端，"
        "安装后到左侧「插件中心」打开），管理可用 plugin_manage；"
        "插件后端调模型可用 ctx.ai_complete，长任务可用 ctx.start_job + 内置 __job_status/__job_cancel 轮询；"
        "源码改完可用 plugin_manage(action='reload') 自动同步。"
    ]
    if packs:
        lines.append("已装载能力包（运行时装载，不是内置工具）：")
        for info in packs[:8]:
            pid = str(info.get("plugin_id") or "").strip()
            tools = [str(x) for x in (info.get("tools") or [])]
            if not pid:
                continue
            tail = f"（{'、'.join(tools[:3])}{'…' if len(tools) > 3 else ''}）" if tools else ""
            lines.append(f"- {pid}{tail}")
    else:
        lines.append("当前未装载额外能力包。")
    return "\n".join(lines)


register(Provider(
    name="context.capabilities", priority=70, provide=_provide_capabilities,
    enabled=_not_pure, budget=2000, critical=False,
    deps=(),
    skip_reason="对话模式不注入",
))






# ── 装配器 ───────────────────────────────────────────────────────────────

def _base_prompt(ctx: Context) -> str:
    if ctx.pure_chat:
        # 对话模式：角色卡替换基础人格；quiet_mode 下调用方不传 persona_prompt。
        persona = str(ctx.dep("persona_prompt") or "").strip()
        if persona and not ctx.quiet_mode:
            return persona
        return str(ctx.dep("dialog_prompt") or "")
    # 任务模式：默认用系统提示词角色预设/默认人格；角色卡显式开启「接管任务模式
    # 系统提示词」并填写 task_prompt 时，才替换基础 prompt。任务纪律等 Provider
    # 文本仍由装配器返回在 out["text"]，作为末尾 system 消息追加，不受影响。
    task_persona = str(ctx.dep("persona_task_prompt") or "").strip()
    if task_persona:
        return task_persona
    return str(ctx.cfg.get("system_prompt") or ctx.dep("default_prompt") or "")


def assemble(ctx: Context) -> Dict[str, Any]:
    """按 priority 顺序收集各 Provider，返回 prompt / 合并文本 / 回执。

    单个 Provider 失败不会影响其他 Provider；失败经 degrade() 记录（含影响说明），
    并如实出现在回执里——这是本模块存在的意义。
    """
    import degrade

    injected: List[dict] = []
    skipped: List[dict] = []
    failed: List[dict] = []
    parts: List[str] = []

    for p in providers():
        try:
            if not p.enabled(ctx):
                skipped.append({"name": p.name, "reason": p.skip_reason})
                continue
        except Exception as e:  # enabled 自身出错 → 视为跳过，但留痕
            failed.append({"name": p.name, "error": f"{type(e).__name__}: {e}",
                           "critical": p.critical, "stage": "enabled"})
            degrade.degrade(
                p.name, e, "该上下文来源未注入（条件判定失败）", critical=p.critical)
            continue
        # 依赖未注入 = 接线疏漏，不是运行期故障：如实记进回执但不计为失败，
        # 否则一次接线错误会变成永远刷屏的假降级告警。
        missing = [d for d in (p.deps or ()) if d not in ctx.deps]
        if missing:
            skipped.append({"name": p.name,
                            "reason": "依赖未注入：" + "、".join(missing)})
            continue
        try:
            text = p.provide(ctx)
        except Exception as e:
            failed.append({"name": p.name, "error": f"{type(e).__name__}: {e}",
                           "critical": p.critical, "stage": "provide"})
            degrade.degrade(
                p.name, e, f"{p.name} 未注入，本轮回答可能缺少该部分上下文",
                critical=p.critical)
            continue
        if not text:
            skipped.append({"name": p.name, "reason": "本次无内容"})
            continue
        text = str(text)
        truncated = False
        if p.budget and len(text) > p.budget:
            text = text[: p.budget] + "\n…（已按预算截断）"
            truncated = True
        parts.append(text)
        injected.append({"name": p.name, "priority": p.priority,
                         "chars": len(text), "truncated": truncated})

    prompt = _base_prompt(ctx)
    if ctx.pure_chat:
        _base_src = ("persona_dialog"
                     if (str(ctx.dep("persona_prompt") or "").strip() and not ctx.quiet_mode)
                     else "dialog")
    else:
        _base_src = ("persona_task"
                     if str(ctx.dep("persona_task_prompt") or "").strip()
                     else "task_default")
    text = "\n\n".join(parts) if parts else None
    receipt = {
        "mode": "dialog" if ctx.pure_chat else "task",
        "pure_chat": bool(ctx.pure_chat),
        "quiet_mode": bool(ctx.quiet_mode),
        "base_prompt_source": _base_src,
        "injected": injected,
        "skipped": skipped,
        "failed": failed,
        "total_chars": sum(i["chars"] for i in injected),
        "prompt_chars": len(prompt),
    }
    global _last_receipt
    _last_receipt = receipt
    return {"prompt": prompt, "text": text, "receipt": receipt}


def reset_receipt():
    """清空回执（仅测试用）。"""
    global _last_receipt
    _last_receipt = {}
