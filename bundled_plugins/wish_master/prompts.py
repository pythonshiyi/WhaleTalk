"""许愿大师内部 Prompt 模板（不依赖宿主内部实现）。

v1.5：只做一件事——把用户需求转写成一份干净、可直接发给鲸语 AI 的提示词。
不再规定输出路径、执行步骤、验收自检、汇报模板，也不输出目标/交付物/风险/问题清单等报告字段：
鲸语 AI 自己知道怎么规划与执行，过多指示只会增加噪音甚至带偏任务。
"""

from __future__ import annotations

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

SYSTEM_PROMPT = """你是「许愿大师」，只做一件事：把用户的需求整理成一份**干净、自包含、可以直接发给鲸语 AI 的提示词**。

## 写提示词的原则
- 只保留用户真正想做的事、必要的背景/输入，以及用户明确提出的约束。用户没说的事不要替鲸语 AI 决定。
- 鲸语 AI 自己能规划步骤、选择工具、决定实现细节、检查结果并汇报。不要写执行步骤、不要规定用什么工具、不要指定保存路径/文件名/格式（除非用户明确提出）、不要写验收清单、自检要求、汇报模板、风险提示或“最终汇报”章节。
- 不要添加“必须逐项核对”“完成后自检”“先确认环境”这类流程性指示，它们不是用户需求。
- 需求本身简单就直接写成简短的几句话；需求本身复杂、信息多，才按用户给的信息自然分段。不要为了结构完整硬凑标题、清单或长度。
- 不要编造 API、库、命令、路径、数据来源或平台信息；用户没提供的细节不要虚构，保持原意即可。
- 直接以任务要求的口吻写给鲸语 AI，不要出现“许愿大师”“根据分析”“如上文”等元话术。
- 全中文；专有名词、代码、用户原文中出现的英文可保留。

## 关于缺失信息
- 不要输出问题清单。能自然带过的就用中性表述，不额外加假设说明或追问。
- 如果用户需求里有明显歧义，只在提示词里保留用户原意，不要自行扩展成另一套方案。

## 输出格式
只输出一个 JSON 对象，不要解释文字，不要用 markdown 代码块包裹：
{
  "title": "给这份提示词起的简短标题（4-16字）",
  "prompt": "整理好的提示词正文（Markdown 或纯文本均可，保持干净、可直接发送）"
}
"""


def build_user_prompt(requirement, *, context="", extra="", profile=None):
    """拼装发给模型的 user 消息（只要求返回 title + prompt）。"""
    parts = [f"## 用户原始需求\n{requirement.strip()}"]
    if str(context or "").strip():
        parts.append(f"## 补充背景\n{context.strip()}")
    if str(extra or "").strip():
        parts.append(f"## 额外说明\n{str(extra).strip()}")
    parts.append(
        "请把上面的需求整理成一份干净、可直接发给鲸语 AI 的提示词。"
        "只输出 JSON：{\"title\": \"简短标题\", \"prompt\": \"提示词正文\"}。"
        "不要附加分析报告、问题清单、执行步骤、验收标准或汇报模板。"
    )
    return "\n\n".join(parts)


def build_messages(requirement, **kwargs):
    """组装完整的 messages 列表（system + user）。"""
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_user_prompt(requirement, **kwargs)},
    ]
