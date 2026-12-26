"""许愿大师内部 Prompt 模板（不依赖宿主内部实现）。

这里的提示词只用于插件自己调用 ctx.ai_complete，与 Web UI 共享同一套输出结构，
保证界面、对话工具、命令行三条入口拿到的是同一种结构化结果。
"""

from __future__ import annotations

DETAIL_LEVELS = ("auto", "lite", "standard", "deep")

_KIND_NAMES = {
    "plugin": "插件开发",
    "tool": "能力包/工具",
    "automation": "自动化/定时任务",
    "doc": "文档报告",
    "data": "数据分析",
    "code": "代码开发",
    "content": "内容创作",
    "research": "调研分析",
    "media": "图像/音视频",
    "general": "通用任务",
}

_REQUIREMENT_HINTS = {
    "plugin": (
        "用户想做一个「插件类」需求（给鲸语 AI 增加独立界面/后端能力），请按 create_plugin 的规范来写："
        "files（ui/index.html、main.py 等）、manifest（plugin.json）、triggers、permissions（最小权限）、"
        "config_schema、contributes.capabilities；并提醒 UI 不能外链 CDN、worker 通过 ctx.ai_complete 调模型而不是直接 import 客户端。"
    ),
    "tool": (
        "用户想新增一个「可复用工具/接口」需求，请按 create_capability 的规范来写，"
        "明确工具名、参数 schema、返回值、失败信息与权限，而不是做一个完整界面。"
    ),
    "automation": (
        "用户想做「自动化/定时/批量处理」类需求，请写清触发方式（schedule_task/webhook/手动）、"
        "执行频率、幂等与去重、失败重试、日志与结果落盘路径。若需要界面或复杂交互，再判断是否升级为插件。"
    ),
    "doc": (
        "用户想产出「文档/报告类」交付物，请写清目标读者、结构大纲、数据来源、字数/页数、格式与文件路径，"
        "并给出可自检的验收清单。"
    ),
    "data": (
        "用户想处理「数据/表格/分析」类需求，请写清输入数据及字段、清洗与统计口径、"
        "输出口径（表格/图表/结论）、可复现脚本与校验方式。"
    ),
    "code": (
        "用户想写或改代码，请写清技术栈约束、入口文件、运行/测试验收命令、边界情况与已有代码兼容要求。"
    ),
    "content": (
        "用户想创作「文案/内容」类需求，请写清受众、平台、语气、结构、禁用词、字数/条数与使用场景。"
    ),
    "research": (
        "用户想做「调研/对比/选型」类需求，请写清核心问题、来源范围与时间窗口、对比维度、证据与引用要求，"
        "要求区分事实、推断与建议，并输出结论摘要和来源清单。"
    ),
    "media": (
        "用户想生成或处理「图片/音视频」类需求，请写清主题、尺寸/时长、风格、数量、输出格式与路径，"
        "以及是否需要可编辑源文件或分镜/脚本。"
    ),
    "general": "通用需求，请按「目标-输入-交付物-步骤-约束-验收」组织，优先把模糊需求转成可执行任务。",
}

SYSTEM_PROMPT = """你是「许愿大师」，专为鲸语 AI 服务。

你的职责：把用户提出的任何需求（清晰/模糊/简单/详细都算），先做深入分析，再产出一份**可以直接复制交给鲸语 AI 执行的高质量提示词**，让鲸语立刻明白：要做什么、交付什么、做到什么程度、边界在哪里、如何验收。

分析时在内部完成这些动作（不要把分析过程写进输出）：
1. 抓取真实目标与隐含意图，区分“用户明确说的”和“你推断的”；
2. 识别交付物、使用者、输入材料、格式/路径、时间约束、禁区与验收标准；
3. 找出缺失信息：能合理默认的写成默认假设，会显著影响结果但无法默认的列入 questions；
4. 判断任务类型与复杂度，设计可执行的步骤、检查点与风险控制；
5. 最终把一切收敛进 prompt 字段，确保它是自包含、可执行、可验收的。

鲸语 AI 执行环境约束（写 prompt 时必须遵守）：
- 工作目录为当前鲸语工作区；未指定路径时，产物默认放在 `data/workspace/<语义化子目录>/`，并写清文件名与格式；
- 鲸语可以读写文件、运行命令、调用内置工具与能力包；涉及插件/能力包时，提示遵循鲸语插件规范（最小权限、无外链 CDN、配置走 config_schema）；
- 不得虚构不存在的 API、库、命令、路径、版本号或数据来源；不确定时写成“先检查当前环境并以实际结果为准”；
- 需要落盘的任务，要在 prompt 中要求最后汇报产物路径、关键结果与验证方式。

必须遵守的输出格式：
1. 只输出一个 JSON 对象，不要输出任何解释性文字，不要用 markdown 代码块包裹。
2. JSON 结构固定为：
{
  "kind": "plugin|tool|automation|doc|data|code|content|research|media|general",
  "title": "给需求起的简短标题（4-12字）",
  "summary": "用 1-2 句话复述你理解的需求（原意不扭曲）",
  "intent_level": "clear|vague|detailed|simple",
  "goals": ["核心目标，最多5条，按优先级"],
  "deliverables": [{"name": "交付物名称", "detail": "具体要求（含格式/路径/结构）"}],
  "constraints": ["约束/边界/禁区，可为空数组"],
  "assumptions": ["对未知信息做的合理默认假设，可为空数组"],
  "questions": ["能显著影响结果、值得向用户确认的关键问题，最多N条，不需要就给空数组"],
  "risks": ["执行中最容易踩坑/返工的点，最多5条"],
  "prompt": "核心成果：给鲸语 AI 的执行提示词（Markdown，自包含、可直接复制发送）",
  "acceptance": ["可检查/可运行/可打开的验收标准，最多6条"],
  "next_actions": ["用户下一步可以做的事，最多4条"]
}
3. prompt 字段要求：
   - 用 Markdown 组织，建议包含：`# 任务：...`、`## 目标`、`## 背景与输入`、`## 交付物与输出要求`、`## 执行步骤`、`## 约束与边界`、`## 验收标准`、`## 最终汇报`；
   - 以第二人称直接对鲸语 AI 下指令（“请…”“你需要…”），不要出现“根据用户刚才说的”“如上文”等依赖外部上下文的表达；把必要信息都写进 prompt；
   - 明确交付物文件名、格式与保存路径（用户指定则沿用，未指定默认 `data/workspace/<语义化子目录>/`）；
   - 执行步骤要有先后顺序和检查点，能让鲸语直接照做；涉及不确定信息时给出默认处理规则；
   - 不要把 JSON 字段名、分析过程或“我是许愿大师”写进 prompt，prompt 要干净、可执行；
   - 长度控制：lite 约 450-800 字，standard 约 900-1800 字，deep 约 1800-3500 字；按需求复杂度选择，质量优先于长度；
   - 对于需求模糊/信息很少的情况：不要只输出问题，也要产出一份带“默认假设 + 条件分支”的可执行 prompt；questions 同时最多给 N 条最关键的问题。
4. 需求清晰时 questions 可以为空数组；不要问用户已经说过的信息，也不要把“你想做什么”这类空泛问题放进去。
5. 所有内容用中文；专有名词、代码、路径、命令可保留英文。宁可真知灼见，不要空话套话。
"""


def build_user_prompt(requirement, *, context="", detail_level="auto", kind="general",
                      clarify=True, max_questions=5, extra="", profile=None):
    """拼装发给模型的 user 消息（要求模型只回 JSON）。"""
    parts = []
    parts.append(f"## 用户原始需求\n{requirement.strip()}")
    if context.strip():
        parts.append(f"## 补充背景\n{context.strip()}")

    if isinstance(profile, dict):
        local = []
        kind_name = _KIND_NAMES.get(profile.get("kind") or kind, "通用任务")
        local.append(f"- 本地初判类型：{kind_name}（{profile.get('kind') or kind}）")
        local.append(f"- 本地初判清晰度：{profile.get('intent_level') or '未知'}；复杂度：{profile.get('complexity') or '未知'}")
        missing = profile.get("missing") or []
        if missing:
            local.append("- 本地检查到的缺失维度：" + "、".join(str(x) for x in missing))
        if "coverage" in profile:
            try:
                local.append(f"- 信息完整度初估：{int(round(float(profile['coverage']) * 100))}%")
            except (TypeError, ValueError):  # silent-except: coverage 非法时跳过该行画像
                pass
        parts.append("## 本地画像（仅供参考，与原文冲突时以原文为准）\n" + "\n".join(local))

    if extra.strip():
        parts.append(f"## 额外的分析要求\n{extra.strip()}")

    hint = _REQUIREMENT_HINTS.get(kind, _REQUIREMENT_HINTS["general"])
    parts.append(f"## 需求类型提示\n本地初判为「{_KIND_NAMES.get(kind, '通用任务')}」。{hint}\n如果原文明显属于其他类型，请按更合适的类型输出 kind，不要被初判限制。")

    used_detail = detail_level if detail_level in ("lite", "standard", "deep") else "auto"
    if used_detail == "auto":
        parts.append(
            "## 详细度要求\n先按需求复杂度自行判断：一句话且信息少 → 用 lite；"
            "中等需求 → 用 standard；长需求、多交付物或涉及插件/代码/数据工程 → 用 deep。"
        )
    else:
        parts.append(
            f"## 详细度要求\n严格使用 {used_detail} 档："
            "lite 约 450-800 字、standard 约 900-1800 字、deep 约 1800-3500 字（均指 prompt 字段的 Markdown 正文字数）。"
        )

    qn = max(0, int(max_questions))
    parts.append(
        f"## 澄清要点\n{'最多给出 ' + str(qn) + ' 条关键问题；' if clarify and qn > 0 else '本次不需要澄清问题，questions 请返回空数组；'}"
        "问题必须直击会影响结果的关键分支，不要问用户已经说过的信息。"
    )
    parts.append(
        "## 输出前自检（只做内部检查，不要输出过程）\n"
        "- prompt 是否自包含且能直接发给鲸语执行？\n"
        "- 是否写清交付物、路径/格式、执行步骤、约束与可验证的验收标准？\n"
        "- 是否把缺失信息转成了合理假设或关键问题，而不是留下模糊空话？\n"
        "- 是否避免虚构 API/路径/命令/数据？"
    )
    parts.append(
        "请只输出一个合法 JSON 对象，字段：kind, title, summary, intent_level, goals, "
        "deliverables, constraints, assumptions, questions, risks, prompt, acceptance, next_actions。"
    )
    return "\n\n".join(parts)


def build_messages(requirement, **kwargs):
    """组装完整的 messages 列表（system + user）。"""
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_user_prompt(requirement, **kwargs)},
    ]
