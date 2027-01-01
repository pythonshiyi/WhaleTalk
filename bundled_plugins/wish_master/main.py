"""许愿大师（wish_master）—— 需求深度解析 → 鲸语提示词生成。

流水线：归一化需求 → 启发式画像（类型/意图级别/关键要素）→ 调用鲸语当前模型
（ctx.ai_complete）→ 容错解析 JSON → 与本地画像合并补齐 → 拼装 Markdown 提示词
→ 落历史（state 文件）。任何一步模型不可用，都会降级为「仅本地画像」的版本，
保证插件永远能给出可用结果，并如实标注 degraded。
"""

from __future__ import annotations

import json
import re
import threading
import time

from whale_plugin import Plugin

import prompts as prompts_mod

plugin = Plugin()

PLUGIN_VERSION = "1.4.1"

# ── 常量 ──────────────────────────────────────────────────────────────────

_KIND_RULES = [
    ("plugin", ("插件", "插件中心", "小游戏", "做一个应用", "做一个网站", "做一个界面", "动作")),
    ("automation", ("自动化", "定时", "每天", "每周", "每月", "定期", "批量", "巡检", "监控", "工作流", "定时任务", "自动运行", "周期")),
    ("tool", ("工具", "接口", "命令", "能力包", "能力", "api")),
    ("media", ("图片", "图像", "海报", "logo", "标志", "插画", "视频", "音频", "字幕", "剪辑", "配音", "封面", "设计图", "绘图")),
    ("research", ("调研", "研究", "对比", "选型", "竞品", "综述", "文献", "可行性", "市场情况", "调查")),
    ("doc", ("文档", "报告", "方案", "ppt", "简历", "合同", "制度", "计划书", "总结", "纪要", "论文", "说明文档")),
    ("data", ("数据", "表格", "excel", "csv", "统计", "分析", "报表", "图表", "清洗")),
    ("code", ("代码", "程序", "脚本", "函数", "bug", "开发", "重构", "接口联调", "python", "java", "sql")),
    ("content", ("文案", "文章", "公众号", "小红书", "音乐", "标题", "口播", "剧本", "宣传语", "朋友圈")),
]

_INTENT_WORDS = {
    "vague": ("随便", "帮我想", "搞个", "弄个", "好一点", "看看", "一些", "大概", "差不多", "不知道", "你说呢", "那个", "这个"),
    "detailed": ("要求", "必须", "包括", "输出", "格式", "字数", "路径", "步骤", "验收", "分", "版本", "字段", "模板", "标准", "不能", "风格"),
    "simple": ("一句话", "简单", "简要", "简要说明", "简短", "快速"),
}

_FIELD_REQUIREMENTS = (
    "目标", "目的", "面向", "受众", "格式", "输出", "交付", "时间", "截止",
    "长度", "字数", "风格", "预算", "平台", "工具", "路径", "格式要求",
    "输入", "示例", "参考", "限制", "不能", "不要", "需要", "希望",
    "验收", "标准", "保存到", "文件名", "目录", "字段", "步骤", "必须",
)

_QUESTION_BANK = {
    "plugin": [
        "这个插件主要是给你自己用，还是要分享给别人/团队使用？",
        "插件需要独立界面（插件中心打开），还是做成对话里可调用的纯工具即可？",
        "核心功能里，哪些是必须一次做好的（P0），哪些可以后续迭代（P1）？",
        "界面是否需要调用鲸语 AI（要不要 permissions.ai=true）？",
        "数据保存在本地私有目录即可，还是需要导出/同步？",
    ],
    "tool": [
        "这个工具需要在对话里被模型直接调用吗（即注册为能力包）？",
        "调用时有哪些必填参数、参数类型/取值范围是什么？",
        "失败时希望返回什么格式的错误信息？",
        "是否需要访问外部网络或本地文件（会影响权限声明）？",
    ],
    "automation": [
        "触发方式是什么：定时、文件变化、Webhook，还是手动运行？",
        "运行频率与时区/时间窗口是什么（如每天 08:00）？",
        "数据来源是否稳定，失败时是否需要重试/告警/跳过？",
        "结果保存到哪里，需要保留多久，如何避免重复处理？",
    ],
    "doc": [
        "交付物的格式是什么（Markdown / Word / PDF / PPT）？文件放在哪个目录？",
        "目标读者是谁，阅读场景是什么？",
        "有没有必须包含的章节/数据来源/参考材料？",
        "期望篇幅或页数、截止时间是什么？",
    ],
    "data": [
        "原始数据从哪里来（文件路径 / 数据库 / 接口）？字段含义是否明确？",
        "输出要什么形式（汇总表 / 图表 / 结论清单）？",
        "口径与统计规则有明确要求吗（去重、时间范围、单位）？",
        "结果是否需要可复现（保留脚本与中间文件）？",
    ],
    "code": [
        "技术栈/运行环境有约束吗（语言、版本、依赖、是否允许装库）？",
        "入口文件和输出位置约定是什么？",
        "有没有必须通过的测试/验收命令？",
        "需要兼容哪些边界情况或已有旧代码？",
    ],
    "content": [
        "面向谁、发在哪个平台、什么语气？",
        "目标长度是多少字（或多少条/多少页）？",
        "有没有必须出现的关键信息、禁用词或参考样例？",
        "是否需要多个版本供挑选？",
    ],
    "research": [
        "这次调研要回答的核心问题是什么，结论将用于什么决策？",
        "需要覆盖哪些对象/范围，时间窗口是什么？",
        "有哪些必须对比的维度或硬性筛选条件？",
        "来源是否限定为官方文档/权威报告，是否需要逐条引用链接？",
    ],
    "media": [
        "具体用途、尺寸/时长与发布平台是什么？",
        "期望风格、配色、参考样例或禁用元素是什么？",
        "需要几张/几版，是否要可编辑源文件？",
        "输出格式与保存目录是什么？",
    ],
    "general": [
        "这件事最终的交付物是什么形式，放在哪里？",
        "有没有时间节点或必须遵守的约束？",
        "哪一部分最重要，必须做到什么程度？",
        "有没有已有材料或参考样例？",
    ],
}


# ── 文本工具 ──────────────────────────────────────────────────────────────

def _norm_space(text):
    """压掉多余空白，保留段落。"""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t\u3000]+", " ", ln).strip() for ln in text.split("\n")]
    out, blank = [], 0
    for ln in lines:
        if not ln:
            blank += 1
            if blank <= 1 and out:
                out.append("")
        else:
            blank = 0
            out.append(ln)
    return "\n".join(out).strip()


def _clip(text, n):
    text = str(text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def _strip_code_fence(text):
    """移除整段最外层的 ``` 围栏，保留内部 Markdown。"""
    raw = str(text or "").strip()
    m = re.match(r"^```[A-Za-z0-9_-]*\s*\n?([\s\S]*?)\n?```$", raw)
    if m:
        return m.group(1).strip()
    return raw


def _clean_prompt(text):
    """清洗模型给出的 prompt：去掉外层围栏与“提示词：”等前缀。"""
    s = _strip_code_fence(text)
    s = re.sub(r"^\s*(?:prompt|提示词|执行提示词|鲸语提示词)\s*[:：]\s*", "", s, flags=re.I)
    return _strip_code_fence(s).strip()


def _word_count(text):
    """中英混合字数估算：中文按字，英文按词。"""
    s = str(text or "")
    cn = len(re.findall(r"[\u4e00-\u9fff]", s))
    en = len(re.findall(r"[A-Za-z0-9_.+-]+", s))
    return cn + en


def _extract_json(text):
    """从模型回复中稳健提取第一个 JSON 对象（容忍 ```json 围栏与前后废话）。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    # 1) 直接可解析
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except (ValueError, TypeError):
        pass
    # 2) 去掉代码围栏
    m = re.search(r"```(?:json|JSON)?\s*(.*?)```", raw, re.S)
    if m:
        try:
            obj = json.loads(m.group(1).strip())
            if isinstance(obj, dict):
                return obj
        except (ValueError, TypeError):
            pass
    # 3) 花括号配对扫描
    start = raw.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(raw)):
            ch = raw[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    cand = raw[start:i + 1]
                    try:
                        obj = json.loads(cand)
                        if isinstance(obj, dict):
                            return obj
                    except (ValueError, TypeError):
                        break
        start = raw.find("{", start + 1)
    return None


def _as_str_list(value, limit=8):
    """把模型给的任意值归一为去重字符串列表。"""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out, seen = [], set()
    for item in value:
        if isinstance(item, dict):
            item = item.get("detail") or item.get("name") or json.dumps(item, ensure_ascii=False)
        s = str(item or "").strip().strip("-•*").strip()
        s = re.sub(r"\s+", " ", s)
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(_clip(s, 300))
        if len(out) >= limit:
            break
    return out


def _as_deliverables(value, limit=8):
    """归一交付物列表为 [{name, detail}]。"""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        if isinstance(item, dict):
            name = _clip(str(item.get("name") or item.get("title") or "").strip(), 80)
            detail = _clip(str(item.get("detail") or item.get("desc") or item.get("description") or "").strip(), 300)
            if name or detail:
                out.append({"name": name or _clip(detail, 40), "detail": detail})
        else:
            s = _clip(str(item or "").strip(), 300)
            if s:
                out.append({"name": _clip(s, 80), "detail": s})
        if len(out) >= limit:
            break
    return out


# ── 启发式画像（不依赖模型） ───────────────────────────────────────────────

def classify_requirement(text):
    """粗判需求类型 kind。"""
    low = str(text or "").lower()
    scores = {}
    for kind, words in _KIND_RULES:
        scores[kind] = sum(1 for w in words if w in low)
    best = max(scores.items(), key=lambda kv: (kv[1], kv[0]))
    if best[1] <= 0:
        return "general", scores
    return best[0], scores


def detect_intent_level(text, word_count=None, has_structure=None):
    """判断需求清晰度：clear / vague / detailed / simple。"""
    s = str(text or "")
    wc = word_count if word_count is not None else _word_count(s)
    structured = bool(re.search(r"^\s*(\d+[.、)]|[-*]\s|#{1,3}\s)", s, re.M)) if has_structure is None else bool(has_structure)

    vague_hits = sum(1 for w in _INTENT_WORDS["vague"] if w in s)
    simple_hits = sum(1 for w in _INTENT_WORDS["simple"] if w in s)
    field_hits = sum(1 for w in _FIELD_REQUIREMENTS if w in s)

    if wc <= 20 and vague_hits >= 1:
        return "vague"
    if wc <= 30 and field_hits == 0 and not structured and vague_hits == 0:
        return "simple"
    if wc >= 120 or (structured and field_hits >= 3) or (field_hits >= 5 and wc >= 60):
        return "detailed"
    if vague_hits >= 2 and wc < 80:
        return "vague"
    if simple_hits >= 1 and wc < 60:
        return "simple"
    if field_hits >= 2 and wc >= 40:
        return "detailed"
    return "clear"


def profile_requirement(text, context=""):
    """本地画像：kind / intent_level / 关键要素 / 缺失项 / 完整度 / 复杂度。"""
    req = _norm_space(text)
    ctx = _norm_space(context)
    both = (req + "\n" + ctx).strip()
    wc = _word_count(req)
    kind, scores = classify_requirement(both)
    intent = detect_intent_level(req)

    has_deliverable = any(w in both for w in ("输出", "交付", "生成", "写一份", "给我", "保存到", "文件", "文档", "表格", "提示词", "做一个", "写个"))
    has_deadline = bool(re.search(r"(今天|明天|本周|下周|月底|截止|之前|前完成|\d+\s*[天日小时].*完成|\d+\s*点)", both))
    has_format = (
        any(w in both.lower() for w in ("格式", "markdown", "word", "pdf", "excel", "ppt", "json", "mp4", "png", "html", "csv", "txt"))
        or bool(re.search(r"\.(?:md|markdown|docx?|pdf|xlsx?|csv|pptx?|json|mp4|png|jpe?g|html?)\b", both, re.I))
    )
    has_audience = any(w in both for w in ("用户", "读者", "客户", "受众", "同事", "领导", "老板", "学生", "家长", "团队", "自己"))
    has_constraint = any(w in both for w in ("不要", "不能", "禁止", "必须", "只能用", "限制", "不得超过", "不允许", "只能", "避免"))
    has_input = any(w in both for w in ("这是", "以下", "输入", "材料", "原文", "数据如下", "附件", "参考", "根据", "基于"))
    has_acceptance = any(w in both for w in ("验收", "成功标准", "算完成", "检查", "验证", "测试通过", "可用", "可打开"))
    has_examples = any(w in both for w in ("示例", "样例", "比如", "例如", "举例", "参考样"))

    missing = []
    if not has_deliverable:
        missing.append("交付物形式")
    if not has_format:
        missing.append("输出格式")
    if not has_audience:
        missing.append("目标受众/使用者")
    if not has_deadline:
        missing.append("时间节点")
    if not has_constraint:
        missing.append("约束与禁区")
    if not has_input:
        missing.append("输入材料/数据来源")
    if not has_acceptance:
        missing.append("验收标准")
    if not has_examples:
        missing.append("参考样例")

    dims = (has_deliverable, has_format, has_audience, has_deadline,
            has_constraint, has_input, has_acceptance, has_examples)
    coverage = round(sum(1 for x in dims if x) / len(dims), 2)

    complexity = "low"
    if wc >= 120 or intent == "detailed":
        complexity = "high"
    elif wc >= 40 or intent == "clear":
        complexity = "medium"
    if kind in ("plugin", "code", "automation", "data") and wc >= 60:
        complexity = "high"

    return {
        "chars": len(req),
        "words": wc,
        "kind": kind,
        "kind_scores": scores,
        "intent_level": intent,
        "complexity": complexity,
        "has": {
            "deliverable": has_deliverable,
            "format": has_format,
            "audience": has_audience,
            "deadline": has_deadline,
            "constraint": has_constraint,
            "input": has_input,
            "acceptance": has_acceptance,
            "examples": has_examples,
        },
        "missing": missing,
        "coverage": coverage,
        "effective_context_chars": len(ctx),
    }


def heuristic_questions(profile, kind, limit=4):
    """模型不可用时的本地兜底澄清问题：按缺失项 + 类型题库组合。"""
    limit = max(0, int(limit))
    if limit <= 0:
        return []
    bank = list(_QUESTION_BANK.get(kind, _QUESTION_BANK["general"]))
    out, seen = [], set()
    for q in bank:
        if q not in seen:
            seen.add(q)
            out.append(q)
        if len(out) >= limit:
            return out
    if profile.get("missing") and len(out) < limit:
        out.append("以下信息目前没有明确：" + "、".join(profile["missing"]) + "，请补充或确认按默认处理。")
    return out[:limit]


# ── 宿主能力与错误分类 ────────────────────────────────────────────────────

# 写提示词时最常被引用的鲸语核心工具：尽量保证它们出现在宿主环境清单里
_PRIORITY_TOOLS = (
    "read_file", "write_file", "edit_file", "list_files", "run_command", "run_python",
    "search_web", "fetch_url", "create_plugin", "plugin_manage", "ask_user",
    "task_checkpoint_save", "task_checkpoint_load", "notify_desktop",
)


def _tool_lines(tools, requirement="", *, max_tools=80, char_budget=5200):
    """把宿主工具清单压缩成「工具名：简介」，按需求关键词相关性 + 核心工具优先排序。"""
    entries = []
    for item in tools or []:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            desc = re.sub(r"\s+", " ", str(item.get("description") or "")).strip()
        else:
            name, desc = str(item or "").strip(), ""
        if name:
            entries.append((name, desc))
    if not entries:
        return []

    req = str(requirement or "").lower()
    tokens = set(re.findall(r"[a-z0-9_]{3,}", req))
    for word in re.findall(r"[\u4e00-\u9fff]+", req):
        for i in range(len(word) - 1):
            tokens.add(word[i:i + 2])

    def score(entry):
        name, desc = entry
        hay = (name + " " + desc).lower()
        return sum(1 for t in tokens if t and t in hay)

    by_name = {name: (name, desc) for name, desc in entries}
    ordered, seen = [], set()

    def add(entry):
        if entry and entry[0] not in seen:
            seen.add(entry[0])
            ordered.append(entry)

    if tokens:
        for entry in sorted(entries, key=lambda e: (-score(e), e[0])):
            if score(entry) > 0:
                add(entry)
    for name in _PRIORITY_TOOLS:
        add(by_name.get(name))
    for entry in sorted(entries, key=lambda e: e[0]):
        add(entry)

    lines, used = [], 0
    for name, desc in ordered[:max_tools]:
        line = f"- {name}：{_clip(desc, 56)}" if desc else f"- {name}"
        if used + len(line) + 1 > char_budget and lines:
            break
        lines.append(line)
        used += len(line) + 1
    return lines


def _host_context(ctx, requirement=""):
    """读取宿主真实环境/工具清单，供提示词引用真实工具名与路径，避免臆造。"""
    parts = []
    try:
        info = ctx.host_info() if hasattr(ctx, "host_info") else None
        if isinstance(info, dict):
            if info.get("model"):
                parts.append(f"宿主当前模型：{info['model']}")
            if info.get("workspace_dir"):
                parts.append(f"当前工作区（workspace_dir，相对路径以它为根）：{info['workspace_dir']}")
            if info.get("active_dir"):
                parts.append(f"当前活动目录：{info['active_dir']}")
    except Exception:  # noqa: BLE001 - 宿主能力发现失败不影响生成
        pass
    try:
        tools_res = ctx.list_tools() if hasattr(ctx, "list_tools") else None
        tools = tools_res.get("tools") if isinstance(tools_res, dict) else None
        if isinstance(tools, list) and tools:
            lines = _tool_lines(tools, requirement)
            if lines:
                total = len(tools)
                parts.append(
                    "鲸语真实可用工具（只可引用这里出现的工具名；未列出的不要编造，可用通用工具实现）：\n"
                    + "\n".join(lines)
                    + (f"\n（共 {total} 个工具，已按与当前需求的相关性筛选展示）" if total > len(lines) else "")
                )
    except Exception:  # noqa: BLE001 - 能力清单缺失时退回通用提示
        pass
    return "\n".join(parts)


def _classify_degraded(error_text, meta=None):
    err = str(error_text or "")
    low = err.lower()
    if "不是可解析" in err or (isinstance(meta, dict) and meta.get("raw_preview")):
        return "parse_failed"
    if "timeout" in low or "timed_out" in low or "超时" in err:
        return "timeout"
    if "api key" in low or "未配置" in err or "密钥" in err:
        return "no_api_key"
    return "model_unavailable"


# ── 模型调用 ──────────────────────────────────────────────────────────────

def _call_model(ctx, requirement, *, context="", kind="general",
                extra="", profile=None, on_chunk=None):
    """调用鲸语当前模型拿结构化 JSON。返回 (obj | None, meta)。

    详略、结构、是否需要澄清均由模型自主判断，插件不再传详细度档位或问题数量。
    """
    timeout = float(ctx.cfg("model_timeout", 240) or 240)
    temperature = float(ctx.cfg("temperature", 0.4) or 0.4)
    max_tokens = None
    try:
        max_tokens = ctx.ai_budget(6400, json_output=True)
    except Exception:  # noqa: BLE001 - 预算辅助不可用则用默认
        max_tokens = None

    messages = prompts_mod.build_messages(
        requirement, context=context, kind=kind, extra=extra, profile=profile,
    )
    meta = {"ok": False, "error": "", "truncated": False, "elapsed_ms": 0, "parse_mode": "json"}
    try:
        kwargs = {"temperature": temperature, "timeout": timeout, "return_meta": True}
        if max_tokens:
            kwargs["max_tokens"] = int(max_tokens)
        if callable(on_chunk):
            kwargs["on_chunk"] = on_chunk
        res = ctx.ai_complete(messages, **kwargs)
    except Exception as e:  # noqa: BLE001 - 模型不可用时降级
        meta["error"] = f"{type(e).__name__}: {e}"
        return None, meta

    if isinstance(res, dict):
        text = str(res.get("text") or "")
        meta.update({
            "ok": bool(res.get("ok", bool(text))),
            "truncated": bool(res.get("truncated")),
            "elapsed_ms": res.get("elapsed_ms", 0),
            "error": str(res.get("error") or ""),
            "finish_reason": res.get("finish_reason", ""),
            "timed_out": bool(res.get("timed_out")),
        })
    else:
        text = str(res or "")
        meta["ok"] = bool(text.strip())

    if not meta.get("ok") or not text.strip():
        meta["ok"] = False
        meta["error"] = meta.get("error") or "模型未返回内容"
        return None, meta

    obj = _extract_json(text)
    if obj is None:
        raw = _strip_code_fence(text)
        has_structure = "##" in raw or "# " in raw or "任务" in raw or "目标" in raw
        looks_like_prompt = (
            not raw.lstrip().startswith("{")
            and ((has_structure and len(raw) >= 30) or len(raw) >= 120)
        )
        if looks_like_prompt:
            meta["parse_mode"] = "raw"
            meta["ok"] = True
            meta["error"] = ""
            return {"_raw_prompt": _clean_prompt(raw)}, meta
        meta["ok"] = False
        meta["error"] = meta["error"] or "模型返回内容不是可解析的 JSON"
        meta["raw_preview"] = _clip(text, 400)
        return None, meta
    meta["ok"] = True
    return obj, meta


# ── 组装结果 ──────────────────────────────────────────────────────────────

_FALLBACK_DELIVERABLES = {
    "plugin": [("插件源码", "包含 plugin.json、worker 主程序与静态界面；可直接安装到鲸语插件中心")],
    "tool": [("能力包", "包含能力声明与执行入口，可在对话中被鲸语调用")],
    "automation": [("自动化脚本/任务", "可重复运行的脚本或计划任务，含日志与结果文件")],
    "doc": [("Markdown 文档", "结构完整、可直接打开，按约定目录保存")],
    "data": [("分析结果与脚本", "含清洗/统计脚本、结果表格与结论摘要")],
    "code": [("代码与运行说明", "可运行、可验证的代码文件与必要说明")],
    "content": [("文案/内容文件", "可直接发布或复用的内容成品，按约定格式保存")],
    "research": [("调研报告", "含结论摘要、对比表、证据来源与建议")],
    "media": [("图像/音视频文件", "按约定尺寸、风格与格式输出的成品")],
    "general": [("任务交付物", "按需求产出的文件或成果，放在约定工作目录")],
}

_FALLBACK_STEPS = {
    "plugin": [
        "复述目标与边界，确认插件规范的目录结构、权限、能力声明与配置项；",
        "实现 worker 主逻辑与静态 UI（不引用外链 CDN），处理错误与降级；",
        "注册能力/命令入口，按配置调用鲸语 AI 或工作区工具；",
        "按验收标准自测，并给出安装、使用与配置说明。",
    ],
    "tool": [
        "确认工具名、参数 schema、返回值与权限边界；",
        "实现执行逻辑与错误处理，不依赖未授权能力；",
        "用最小样例验证调用链与失败提示；",
        "整理调用示例与结果说明。",
    ],
    "automation": [
        "确认触发方式、运行频率与输入来源；",
        "实现抓取/处理/去重/落盘流程，保证可重复运行与幂等；",
        "补充失败重试、日志与异常记录；",
        "试跑一次并按验收标准逐项核对输出文件。",
    ],
    "doc": [
        "确认读者、结构与必需章节；",
        "收集并核对素材来源，列出数据口径与引用；",
        "按大纲撰写并统一格式；",
        "自检结构、数据一致性与文件可打开性。",
    ],
    "data": [
        "读取并探查输入数据，确认字段与统计口径；",
        "编写可复现的清洗/统计脚本并保留中间结果；",
        "输出表格/图表/结论，并标注异常与缺失处理；",
        "复核关键数字与来源，给出产物路径。",
    ],
    "research": [
        "明确核心问题、范围与对比维度；",
        "检索并核验来源，记录发布时间与链接；",
        "按统一维度对比分析，区分事实、推断与建议；",
        "输出结论摘要、对比表与来源清单，标注不确定性。",
    ],
    "media": [
        "确认用途、尺寸/时长、风格与数量；",
        "准备脚本/提示词/素材并遵循版权与安全边界；",
        "生成成品并检查清晰度、一致性与格式；",
        "输出成品文件与必要说明。",
    ],
    "code": [
        "确认运行环境、入口与已有代码边界；",
        "实现最小可用改动并处理边界情况；",
        "运行测试或验收命令，修复发现的问题；",
        "汇总改动、验证结果与使用方式。",
    ],
    "content": [
        "确认受众、平台、语气与禁用词；",
        "先列结构与要点，再撰写正文/标题；",
        "检查字数、事实准确性与可读性；",
        "输出成品与可选备选版本。",
    ],
    "general": [
        "梳理并复述需求，确认目标、输入与边界；",
        "拆解任务，列出步骤与所需工具/材料；",
        "执行并产出交付物；",
        "自检并给出产物路径与验证结果。",
    ],
}


def _default_deliverables(kind):
    items = _FALLBACK_DELIVERABLES.get(kind) or _FALLBACK_DELIVERABLES["general"]
    return [{"name": n, "detail": d} for n, d in items]


def _default_acceptance(kind):
    base = [
        "交付物已生成并保存在约定路径，可直接打开/运行；",
        "结果与用户原始需求、约束和假设一致，无虚构信息；",
        "关键步骤可复核，异常与缺失信息有明确说明。",
    ]
    if kind in ("plugin", "tool", "automation"):
        base.append("入口能正常调用/运行，失败时有清晰错误提示。")
    if kind in ("data", "research", "doc"):
        base.append("关键数据/结论有来源或计算依据，口径一致。")
    return base[:6]


def build_prompt_markdown(data, *, requirement="", context="", profile=None):
    """把结构化字段拼成一份干净的鲸语提示词 Markdown。"""
    prompt = _clean_prompt(data.get("prompt") or "")
    if prompt:
        return prompt
    title = str(data.get("title") or "任务").strip()
    kind = str(data.get("kind") or "general").strip().lower()
    goals = data.get("goals") or [f"完成用户需求：{_clip(_norm_space(requirement), 80)}"]
    deliverables = data.get("deliverables") or _default_deliverables(kind)
    constraints = data.get("constraints") or ["不要虚构不存在的信息、路径或 API；不确定处先检查当前环境并如实说明。"]
    assumptions = data.get("assumptions") or []
    acceptance = data.get("acceptance") or _default_acceptance(kind)
    steps = _FALLBACK_STEPS.get(kind) or _FALLBACK_STEPS["general"]

    lines = [f"# 任务：{title}", "", "## 任务目标"]
    lines += [f"- {g}" for g in goals]
    lines += ["", "## 背景与输入"]
    if requirement:
        lines.append(f"- 用户原始需求：{_clip(_norm_space(requirement), 600)}")
    if context:
        lines.append(f"- 补充背景：{_clip(_norm_space(context), 600)}")
    if profile:
        lines.append(f"- 任务类型：{prompts_mod._KIND_NAMES.get(kind, '通用任务')}")
        missing = profile.get("missing") or []
        if missing:
            lines.append(f"- 待确认/默认处理的缺失信息：{'、'.join(str(x) for x in missing)}")
    if not requirement and not context and not profile:
        lines.append("- 按用户需求与合理假设推进，不确定的信息先检查当前环境。")
    lines += ["", "## 输出格式与交付物"]
    for d in deliverables:
        if isinstance(d, dict):
            lines.append(f"- **{d.get('name') or '交付物'}**：{d.get('detail') or ''}".rstrip("："))
    lines += [
        "- 未指定路径时，默认保存到 `data/workspace/<语义化子目录>/`，并在结果中给出完整文件路径；",
        "- 输出格式统一、命名清晰，便于直接打开与复用。",
        "",
        "## 执行步骤",
    ]
    lines += [f"{i}. {s}" for i, s in enumerate(steps, 1)]
    lines += ["", "## 约束与边界"]
    lines += [f"- {c}" for c in constraints]
    if assumptions:
        lines += [f"- 默认假设：{a}" for a in assumptions]
    lines += ["", "## 验收标准"]
    lines += [f"- {a}" for a in acceptance]
    lines += [
        "",
        "## 最终汇报",
        "- 列出实际产物路径、完成情况、验证方式与任何未解决事项。",
    ]
    return "\n".join(lines).strip()


def merge_result(obj, profile, *, requirement, context):
    """把模型 JSON 与本地画像合并成最终结构；缺字段自动补齐。"""
    obj = obj if isinstance(obj, dict) else {}
    raw_prompt = str(obj.get("_raw_prompt") or "").strip()
    kind = str(obj.get("kind") or "").strip().lower()
    if kind not in prompts_mod._KIND_NAMES:
        kind = profile["kind"]

    goals = _as_str_list(obj.get("goals"), 5)
    deliverables = _as_deliverables(obj.get("deliverables"), 8)
    constraints = _as_str_list(obj.get("constraints"), 8)
    assumptions = _as_str_list(obj.get("assumptions"), 6)
    # 是否需要澄清、给几条完全由模型判断：这里只做数量安全上限，不做“模糊就硬塞问题”
    questions = _as_str_list(obj.get("questions"), 8)
    risks = _as_str_list(obj.get("risks"), 5)
    acceptance = _as_str_list(obj.get("acceptance"), 6)
    next_actions = _as_str_list(obj.get("next_actions"), 4)

    if not goals:
        goals = [f"完成用户需求：{_clip(_norm_space(requirement), 60)}"]
        if not raw_prompt:
            assumptions.append("模型未返回目标，已用原始需求兜底，建议人工确认。")
    if not acceptance:
        acceptance = _default_acceptance(kind)

    intent_level = str(obj.get("intent_level") or profile["intent_level"]).strip().lower()
    if intent_level not in ("clear", "vague", "detailed", "simple"):
        intent_level = profile["intent_level"]

    title = str(obj.get("title") or "").strip()
    if not title:
        title = _clip(_norm_space(requirement), 12) or "许愿任务"

    data = {
        "kind": kind,
        "kind_name": prompts_mod._KIND_NAMES.get(kind, "通用任务"),
        "title": _clip(title, 40),
        "summary": _clip(str(obj.get("summary") or "").strip(), 400) or _clip(_norm_space(requirement), 200),
        "intent_level": intent_level,
        "goals": goals,
        "deliverables": deliverables,
        "constraints": constraints,
        "assumptions": assumptions,
        "questions": questions,
        "risks": risks,
        "acceptance": acceptance,
        "next_actions": next_actions,
        "prompt": _clean_prompt(raw_prompt or obj.get("prompt") or ""),
        "profile": profile,
    }
    data["prompt"] = build_prompt_markdown(
        data, requirement=requirement, context=context, profile=profile,
    )
    return data


def render_text(data):
    """把结构化结果渲染成一份便于阅读与复制的 Markdown 报告。"""
    d = data
    lines = [
        f"# 🧞 许愿大师 · {d['title']}",
        "",
        f"- **需求类型**：{d['kind_name']}（{d['kind']}）",
        f"- **需求清晰度**：{d['intent_level']}",
        f"- **理解摘要**：{d['summary']}",
        "",
        "## 可直接复制的鲸语提示词",
        "",
        d["prompt"],
        "",
        "---",
        "",
        "## 核心目标",
    ]
    lines += [f"- {x}" for x in (d["goals"] or ["（无）"])]
    if d["deliverables"]:
        lines += ["", "## 交付物"]
        lines += [f"- **{x.get('name') or '交付物'}**：{x.get('detail') or ''}".rstrip("：") for x in d["deliverables"]]
    if d["constraints"]:
        lines += ["", "## 约束与禁止"]
        lines += [f"- {x}" for x in d["constraints"]]
    if d["assumptions"]:
        lines += ["", "## 合理假设"]
        lines += [f"- {x}" for x in d["assumptions"]]
    if d["questions"]:
        lines += ["", "## 需要澄清的要点"]
        lines += [f"- {x}" for x in d["questions"]]
    if d.get("risks"):
        lines += ["", "## 风险与易踩坑"]
        lines += [f"- {x}" for x in d["risks"]]
    if d["acceptance"]:
        lines += ["", "## 验收标准"]
        lines += [f"- {x}" for x in d["acceptance"]]
    if d["next_actions"]:
        lines += ["", "## 下一步建议"]
        lines += [f"- {x}" for x in d["next_actions"]]
    return "\n".join(lines).strip()


# ── 历史记录 ──────────────────────────────────────────────────────────────

def _history_load(ctx):
    data = ctx.state_load("history", [])
    return data if isinstance(data, list) else []


def _history_save(ctx, item):
    limit = int(ctx.cfg("history_limit", 20) or 20)
    hist = _history_load(ctx)
    hist.insert(0, item)
    ctx.state_save("history", hist[: max(1, limit)])
    return item


# ── 核心动作 ──────────────────────────────────────────────────────────────

_PIPELINE_STEPS = (
    "理解需求与判断复杂度",
    "读取鲸语宿主能力",
    "AI 自主分析与撰写指令",
    "整理结构并生成提示词",
    "保存历史记录",
)


def _new_steps():
    return [{"name": name, "status": "pending", "detail": ""} for name in _PIPELINE_STEPS]


def _set_step(steps, index, status, detail=""):
    if 0 <= index < len(steps):
        item = dict(steps[index])
        item["status"] = status
        if detail:
            item["detail"] = detail
        steps[index] = item


def _job_update(job, *, steps=None, phase=None, message=None, progress=None, output=None):
    if job is None:
        return
    payload = {}
    if steps is not None:
        payload["steps"] = [dict(x) for x in steps]
    if phase is not None:
        payload["phase"] = phase
    if message is not None:
        payload["message"] = message
    if progress is not None:
        payload["progress"] = progress
        payload["total"] = len(_PIPELINE_STEPS)
    if output is not None:
        payload["output"] = output
    try:
        job.update(**payload)
    except Exception:  # noqa: BLE001 - 进度回报失败不影响主流程
        pass


def _safe_notify(ctx, text, title="许愿大师"):
    """桌面通知（宿主新能力 ctx.notify）：旧宿主/测试假 ctx 没有该方法时静默跳过。"""
    fn = getattr(ctx, "notify", None)
    if not callable(fn):
        return False
    try:
        fn(str(text)[:200], title=title)
        return True
    except Exception as e:  # noqa: BLE001 - 通知失败不影响主流程
        try:
            ctx.log(f"notify failed: {e}", level="warning")
        except Exception:  # noqa: BLE001 - 日志也不可用时放弃
            return False
        return False


def _job_meta(req_args):
    """把本次分析的完整输入存入宿主任务账本，供宿主 resume_plugin_job 恢复。"""
    return {
        "requirement": str(req_args.get("requirement") or ""),
        "context": str(req_args.get("context") or "")[:8000],
        "extra": str(req_args.get("extra") or "")[:600],
        "notify": bool(req_args.get("notify", True)),
    }


def _start_async(ctx, req_args):
    """启动宿主托管的后台分析任务（带 resume_action，可在中断/失败后由宿主恢复）。"""
    meta = _job_meta(req_args)

    def _work(job):
        data = _analyze_impl(ctx, req_args, job=job)
        if meta.get("notify") and ctx.cfg("notify_on_done", True):
            title = str((data or {}).get("title") or meta["requirement"][:24] or "需求")
            if _safe_notify(ctx, f"提示词已生成：{title}", title="许愿大师"):
                try:
                    ctx.log("completion notified")
                except Exception:  # silent-except: 日志失败不影响任务结果
                    pass
        return data

    job = ctx.start_job("analyze", _work, meta=meta, resume_action="resume")
    return {"ok": True, "async": True, "job_id": job.id, "steps": list(_PIPELINE_STEPS)}


@plugin.action("health")
def health(ctx, args):
    """轻量自检/版本探针（manifest.selftest 使用）。"""
    return {
        "ok": True, "plugin": "wish_master", "version": PLUGIN_VERSION,
        "features": [
            "async_job", "resume_action", "job_ui_events", "desktop_notify",
            "ai_autonomous_depth", "ai_autonomous_clarify", "host_tool_aware",
        ],
        "resume_action": "resume",
    }


@plugin.action("resume")
def resume(ctx, args):
    """宿主恢复被中断/失败的 async analyze 任务：用账本 meta 重新发起分析。"""
    args = args if isinstance(args, dict) else {}
    meta = args.get("meta") if isinstance(args.get("meta"), dict) else {}
    req_args = {k: meta.get(k) for k in ("requirement", "context", "extra", "notify")
                if meta.get(k) is not None}
    req_args["async"] = True
    if not _norm_space(req_args.get("requirement") or ""):
        return {"ok": False, "error": "原任务缺少需求内容，无法恢复"}
    out = _start_async(ctx, req_args)
    if isinstance(out, dict):
        out = dict(out)
        out["resumed_from"] = str(args.get("job_id") or "")
    return out


@plugin.action("analyze")
def analyze(ctx, args):
    """需求解析 → 澄清要点 → 生成鲸语提示词（核心动作，UI/命令/工具共用）。

    `args.async=true` 时立即返回 job_id，后台分步执行并支持流式输出（UI 用）；
    任务由宿主账本托管，可被宿主 resume_plugin_job 恢复。
    """
    args = args if isinstance(args, dict) else dict(args or {})
    requirement = _norm_space(args.get("requirement") or args.get("text") or args.get("query") or "")
    if not requirement:
        return {"ok": False, "error": "请提供需求内容（requirement）"}
    if len(requirement) > 12000:
        requirement = requirement[:12000]
    req_args = dict(args)
    req_args["requirement"] = requirement
    async_flag = req_args.get("async")
    if isinstance(async_flag, str):
        async_flag = async_flag.strip().lower() in ("1", "true", "yes", "on")
    if async_flag:
        return _start_async(ctx, req_args)
    return _analyze_impl(ctx, req_args, job=None)


def _analyze_impl(ctx, args, job=None):
    if job is not None and hasattr(job, "check_cancelled"):
        job.check_cancelled()
    requirement = _norm_space(args.get("requirement") or args.get("text") or args.get("query") or "")
    if len(requirement) > 12000:
        requirement = requirement[:12000]
    context = _norm_space(args.get("context") or "")
    if len(context) > 8000:
        context = context[:8000]
    # 详略、澄清问题数量与是否需要澄清，全部由 AI 自主判断；旧参数（detail_level /
    # clarify / max_questions）仅为兼容旧调用方保留入口，不再影响任何行为。

    steps = _new_steps()
    _job_update(job, steps=steps, phase="profile", message="正在理解需求并判断复杂度…", progress=0, output="")
    _set_step(steps, 0, "running")
    _job_update(job, steps=steps)

    profile = profile_requirement(requirement, context)
    coverage_pct = int(round(float(profile.get("coverage") or 0) * 100))
    _set_step(steps, 0, "done", f"{prompts_mod._KIND_NAMES.get(profile['kind'], '通用任务')} · {profile['intent_level']} · 完整度 {coverage_pct}%")
    _job_update(job, steps=steps, phase="profile", message=f"已识别：{prompts_mod._KIND_NAMES.get(profile['kind'], '通用任务')}", progress=1)

    ctx.log(
        f"analyze: kind={profile['kind']} intent={profile['intent_level']} "
        f"coverage={profile.get('coverage')}"
    )

    _set_step(steps, 1, "running")
    _job_update(job, steps=steps, phase="host", message="正在读取鲸语宿主环境与真实工具清单…", progress=1)
    extra_parts = []
    if args.get("extra"):
        extra_parts.append(_clip(str(args.get("extra") or ""), 600))
    host_ctx = _host_context(ctx, requirement)
    if host_ctx:
        extra_parts.append(host_ctx)
    _set_step(steps, 1, "done", "已读取真实可用工具" if host_ctx else "未读取到工具清单，按通用能力生成")
    _job_update(job, steps=steps, phase="host", message="宿主能力读取完成", progress=2)
    missing = profile.get("missing") or []
    if missing:
        extra_parts.append("本地检查到以下信息可能缺失（仅供参考，由你自主判断）：能合理默认的写进 assumptions，"
                           "真正影响结果且无法默认的才放进 questions；不要为了凑数硬问。" + "、".join(missing))

    _set_step(steps, 2, "running")
    _job_update(job, steps=steps, phase="generating", message="AI 正在自主分析需求并撰写鲸语指令…", progress=2, output="")
    # 流式回调只做内存追加，绝不在回调线程里直接调宿主 RPC（job.update）：
    # 进度上报由独立线程节流完成，避免与宿主写管道互等造成卡死/断连。
    stream_parts = []
    stream_lock = threading.Lock()
    stream_stop = threading.Event()
    stream_last_len = [0]

    def _on_chunk(chunk):
        s = str(chunk or "")
        if not s:
            return
        with stream_lock:
            stream_parts.append(s)

    def _stream_flusher():
        while not stream_stop.wait(0.15):
            with stream_lock:
                text = "".join(stream_parts)
            if len(text) == stream_last_len[0]:
                continue
            stream_last_len[0] = len(text)
            _job_update(
                job,
                phase="generating",
                message=f"模型正在流式输出…（已 {len(text)} 字）",
                output=text[-40000:],
            )

    flusher = None
    if job is not None:
        flusher = threading.Thread(target=_stream_flusher, name="wish-master-stream", daemon=True)
        flusher.start()
    try:
        obj, meta = _call_model(
            ctx, requirement, context=context, kind=profile["kind"],
            extra="\n".join(extra_parts), profile=profile,
            on_chunk=_on_chunk if job is not None else None,
        )
    finally:
        stream_stop.set()
        if flusher is not None:
            flusher.join(timeout=1.0)
        if job is not None:
            with stream_lock:
                final_text = "".join(stream_parts)
            if final_text and len(final_text) != stream_last_len[0]:
                stream_last_len[0] = len(final_text)
                _job_update(
                    job,
                    phase="generating",
                    message=f"模型正在流式输出…（已 {len(final_text)} 字）",
                    output=final_text[-40000:],
                )
    if job is not None and hasattr(job, "check_cancelled"):
        job.check_cancelled()
    degraded = obj is None
    degraded_reason = ""
    if degraded:
        err_text = str(meta.get("error") or "")
        degraded_reason = _classify_degraded(err_text, meta)
        if degraded_reason == "parse_failed":
            assumptions = ["模型返回内容未按约定 JSON 输出，已改用本地画像生成兜底提示词；可重试一次或换用更稳定的模型。"]
        elif degraded_reason == "timeout":
            assumptions = ["模型调用超时，先用本地画像生成兜底提示词；请在插件配置中调高 model_timeout 或稍后重试。"]
        elif degraded_reason == "no_api_key":
            assumptions = ["未配置可用模型 API Key，以下为本地画像生成的兜底提示词；请在设置中配置模型后重试。"]
        else:
            assumptions = ["当前模型调用失败，以下为本地画像生成的兜底提示词；请查看模型错误后重试。"]
        if err_text:
            err = _clip(err_text, 200)
            if degraded_reason == "no_api_key":
                err = "模型未配置可用 API Key（设置 → 模型与网关）"
            assumptions.append(f"模型错误：{err}")
        # 仅当模型不可用时，才由本地题库生成兜底澄清问题
        fallback_qs = heuristic_questions(profile, profile["kind"], 4)
        obj = {
            "kind": profile["kind"],
            "title": _clip(requirement, 24),
            "summary": _clip(requirement, 200),
            "intent_level": profile["intent_level"],
            "goals": [f"完成用户需求：{_clip(requirement, 80)}"],
            "deliverables": _default_deliverables(profile["kind"]),
            "constraints": [],
            "assumptions": assumptions,
            "questions": fallback_qs,
            "risks": ["未配置模型时分析较粗，缺少针对当前环境的细节校验。"],
            "prompt": _fallback_prompt(requirement, profile, fallback_qs, context=context),
            "acceptance": _default_acceptance(profile["kind"]),
            "next_actions": ["确认澄清要点后把提示词发给鲸语执行", "如已配置模型，重试可获得更深入的分析与提示词"],
        }
    _set_step(steps, 2, "done", "已降级为本地画像兜底" if degraded else f"模型返回 {len(''.join(stream_parts))} 字原始输出")
    _job_update(job, steps=steps, phase="assembling", message="正在整理分析结果并生成提示词…", progress=3)

    _set_step(steps, 3, "running")
    _job_update(job, steps=steps)
    data = merge_result(
        obj, profile, requirement=requirement, context=context,
    )
    data["requirement"] = requirement
    data["context"] = context
    data["degraded"] = degraded
    data["degraded_reason"] = degraded_reason
    data["model"] = {
        "used": not degraded,
        "elapsed_ms": meta.get("elapsed_ms", 0),
        "truncated": bool(meta.get("truncated")),
        "timed_out": bool(meta.get("timed_out")),
        "finish_reason": meta.get("finish_reason", ""),
        "parse_mode": meta.get("parse_mode", "json"),
        "error": meta.get("error", ""),
    }
    data["prompt_chars"] = len(data["prompt"])
    data["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    data["id"] = "wm_" + str(int(time.time() * 1000))
    data["ok"] = True
    data["text"] = render_text(data)
    _set_step(steps, 3, "done", f"已生成 {data['prompt_chars']} 字提示词")
    _job_update(job, steps=steps, phase="saving", message="提示词已生成，正在保存历史…", progress=4, output="")

    _set_step(steps, 4, "running")
    _job_update(job, steps=steps)
    try:
        snapshot = {
            k: data.get(k) for k in (
                "id", "kind", "kind_name", "title", "summary", "intent_level",
                "goals", "deliverables", "constraints", "assumptions", "questions",
                "risks", "acceptance", "next_actions", "prompt",
                "prompt_chars", "degraded", "degraded_reason", "model", "created_at",
            )
        }
        snapshot["profile"] = {
            k: profile.get(k) for k in ("kind", "intent_level", "complexity", "missing", "coverage")
        }
        snapshot["requirement"] = requirement[:500]
        snapshot["context"] = context[:300]
        _history_save(ctx, snapshot)
    except Exception as e:  # noqa: BLE001 - 历史写入失败不影响返回
        ctx.log(f"history save failed: {e}", level="warning")
    _set_step(steps, 4, "done", "已保存到历史记录")
    _job_update(job, steps=steps, phase="done", message="生成完成", progress=len(_PIPELINE_STEPS))
    return data


def _fallback_prompt(requirement, profile, questions, context=""):
    """模型不可用时的兜底提示词（仍然结构完整、可执行）。"""
    kind = profile["kind"]
    missing = profile.get("missing") or []
    assumptions = []
    if missing:
        assumptions.append("以下信息未明确，按合理默认值处理并在结果中标注：" + "、".join(missing))
    data = {
        "kind": kind,
        "title": _clip(_norm_space(requirement), 18) or "许愿任务",
        "goals": [f"完成用户需求：{_clip(_norm_space(requirement), 100)}"],
        "deliverables": _default_deliverables(kind),
        "constraints": ["不要虚构 API、路径、版本号或数据来源；不确定处先检查当前环境并如实说明。", "不修改与任务无关的文件。"],
        "assumptions": assumptions,
        "acceptance": _default_acceptance(kind),
    }
    lines = [build_prompt_markdown(data, requirement=requirement, context=context, profile=profile)]
    if questions:
        lines += ["", "## 待确认问题", *[f"- {q}" for q in questions]]
    return "\n".join(lines)


@plugin.action("history")
def history(ctx, args):
    """读取最近的历史许愿记录。"""
    args = args if isinstance(args, dict) else {}
    try:
        limit = max(1, min(50, int(args.get("limit") or 10)))
    except (TypeError, ValueError):
        limit = 10
    items = _history_load(ctx)[:limit]
    return {"ok": True, "count": len(items), "items": items}


@plugin.action("clear_history")
def clear_history(ctx, args):
    """清空历史记录。"""
    ctx.state_save("history", [])
    return {"ok": True, "cleared": True}


@plugin.on_start
def on_start(ctx):
    ctx.log("wish_master started")


@plugin.on_stop
def on_stop(ctx):
    ctx.log("wish_master stopped")


if __name__ == "__main__":
    plugin.run()
