"""提示词卫生：编号唯一、触发精准、反盲动规则在场。

本轮优化的四个问题（都有实测依据）：
1. 编号冲突：CORE 用到 11，CODING 又从 9 开始——「第 9 条」各指一条，模型引用时歧义。
2. 触发过宽：`_CODING_HINTS` 含「文件/目录/项目」这类泛名词，「看看这个项目结构」
   这种只读请求也会背 400 字符的写文件规范（实测 1293 vs 865）。
3. 子串误匹配："py"/"js"/"go" 会命中 copy / happy / google。
4. 缺两条最影响 agent 可靠性的规则：失败重试上限、不许谎报执行。
"""
import re

import config_defaults as cd


def _guide(msg, tools=True):
    return cd.build_task_guide([{"role": "user", "content": msg}], tools_enabled=tools)


def _all_blocks():
    return "".join([cd.TASK_QUALITY_CORE, cd.TASK_QUALITY_CODING,
                    cd.TASK_QUALITY_LONGRUN])


# ── 1. 编号唯一 ────────────────────────────────────────────

def test_rule_numbers_are_unique():
    """四段纪律的行首编号必须全局唯一（否则「第 N 条」有歧义）。"""
    nums = [int(m) for m in re.findall(r"(?m)^(\d{1,2})[. ]", _all_blocks())]
    assert nums, "未识别到任何规则编号"
    dup = {n for n in nums if nums.count(n) > 1}
    assert not dup, f"规则编号重复：{sorted(dup)}"
    assert nums == sorted(nums), "编号未按顺序递增"


def test_rule_numbers_are_contiguous():
    """编号应当连续，缺号说明漏了一条规则（或改号时漏改）。"""
    nums = [int(m) for m in re.findall(r"(?m)^(\d{1,2})[. ]", _all_blocks())]
    assert nums == list(range(1, len(nums) + 1)), f"编号不连续：{nums}"


# ── 2. 触发精准度 ──────────────────────────────────────────

def test_readonly_project_request_does_not_load_coding_rules():
    """只读请求（看结构/看代码）不该背写文件规范——省 400 字符注意力。"""
    for msg in ("帮我看看这个项目结构", "帮我看看这段代码的逻辑", "这个目录下有什么"):
        assert "[编码]" not in _guide(msg), msg


def test_write_intent_still_loads_coding_rules():
    """写/改类意图必须仍然加载——收紧不能变成漏判。"""
    for msg in ("帮我修一下这个 bug", "重构这个模块", "帮我写个 python 脚本",
                "改一下 config.json", "给这个函数加个判断"):
        assert "[编码]" in _guide(msg), msg


def test_short_language_names_do_not_substring_match():
    """旧表里的 "py"/"js"/"go" 是子串匹配，copy / happy / google 都会误命中。"""
    for msg in ("copy 一份文件到桌面", "happy birthday", "google 一下这个"):
        assert "[编码]" not in _guide(msg), msg


def test_generic_nouns_alone_do_not_trigger():
    """只有泛名词、没有写改动作 → 不是编码任务。"""
    for msg in ("这个文件多大", "项目里有什么模块", "目录结构是怎样的"):
        assert "[编码]" not in _guide(msg), msg


# ── 3. 反盲动规则在场 ──────────────────────────────────────

def test_anti_blind_retry_rule_present():
    g = cd.TASK_QUALITY_CORE
    assert "连续失败 2 次" in g and "换" in g


def test_no_fake_execution_rule_present():
    g = cd.TASK_QUALITY_CORE
    assert "没真正调用工具" in g
    assert "已运行" in g and "已保存" in g


def test_self_check_budget_rule_present():
    """生成类任务曾陷入「截图→评测→改→反复」循环；必须有明确的一轮预算约束。

    只断言这条规则存在且落在常驻核心（每轮任务都看得见），不锁具体措辞。
    """
    g = cd.TASK_QUALITY_CORE
    assert "自检预算" in g
    assert "一轮" in g
    assert "不反复" in g or "不反复重做" in g


# ── 4. 与系统提示词分工不乱 ────────────────────────────────

def test_system_prompt_stays_expression_only():
    """系统提示 = 人格与表达；执行细则只在纪律里（避免两套规则打架）。"""
    sp = cd.DEFAULT_SYSTEM_PROMPT
    for token in ("start_process", "edit_file", "run_lint", "verify_project",
                  "self_evolve", "read_file"):
        assert token not in sp, f"系统提示词混入执行细则：{token}"
    assert "中文" in sp


def test_dialog_prompt_has_honesty_clause():
    """对话模式此前完全没有「不确定就说」的约束。"""
    assert "不编造" in cd.DIALOG_SYSTEM_PROMPT or "不确定" in cd.DIALOG_SYSTEM_PROMPT


# ── 5. 体量 ────────────────────────────────────────────────

def test_guides_stay_within_budget():
    assert len(_guide("你好")) < 900
    assert len(_guide("重构这个模块并批量渲染视频")) < 1450


# ── 6. 两种模式的初始提示词 ────────────────────────────────

def test_dialog_prompt_gives_execution_exit():
    """缺少执行能力时必须给出真实出口（联网 / 任务模式），而不是让模型自己编。

    注：不再要求「不要假装…」这类负面句式——点名某个行为等于把它放进候选集，
    用户已明确删掉这类句子。这里只锁「有没有出口」。
    """
    d = cd.DIALOG_SYSTEM_PROMPT
    assert "任务模式" in d
    assert "联网" in d             # 对话模式可开联网，是真实可用的出口


def test_meta_prompts_have_no_conversation_derived_negative_examples():
    """元提示词只写正向规则，不把某次对话里的禁用句/反例写进系统提示。"""
    import deepseek_client as dc
    import task_plan

    texts = [
        cd.DEFAULT_SYSTEM_PROMPT,
        cd.DIALOG_SYSTEM_PROMPT,
        cd.TASK_QUALITY_CORE,
        cd.TASK_QUALITY_CODING,
        cd.TASK_QUALITY_LONGRUN,
        cd.build_task_guide([{"role": "user", "content": "不需要确认，全自动执行"}]),
        dc.build_smart_hint({"read_file"}, dc.TOOLS),
        dc.build_tool_index(dc.TOOLS),
        task_plan.PLANNER_PROMPT,
        task_plan.REPLAN_PROMPT,
    ]
    joined = "\n".join(texts)
    for bad in (
        "_patch_*.py",
        "发布权在用户",
        "继续处理",
        "不要用 run_python",
        "不要中途切换成英文",
        "不要写“",
        "不要把“",
    ):
        assert bad not in joined, f"元提示词混入对话污染：{bad}"


def test_dialog_prompt_controls_length():
    """长度要跟信息量走，但不能一律短（复杂问题要完整推理）。"""
    d = cd.DIALOG_SYSTEM_PROMPT
    assert "长度跟信息量走" in d
    assert "简单问题" in d and "复杂问题" in d


def test_both_prompts_inject_current_date():
    """两种模式都必须知道今天几号（纯对话无 get_date，任务模式常懒得调）。"""
    import context_providers as cp
    import re

    for pure in (False, True):
        out = cp.assemble(cp.Context(
            messages=[{"role": "user", "content": "今天几号"}],
            cfg={"active_dir": "."}, pure_chat=pure, quiet_mode=False,
            deps={"task_quality_guide": "X", "task_guide_builder": lambda m, t: "Y",
                  "tools_on": True, "default_prompt": "S", "dialog_prompt": "D",
                  "data_dir": ".", "active_dir": ".", "persona_prompt": "",
                  "persona_memory_load": lambda *a, **k: None,
                  "trust_notice": lambda: "", "degrade_notice": lambda: "",
                  "egress_notice": lambda: ""}))
        text = out["text"] or ""
        assert re.search(r"\d{4}-\d{2}-\d{2}", text), f"pure={pure} 未注入日期"


def test_clock_provider_has_no_file_dependency():
    """日期源不得依赖 data_dir 之类注入（否则纯对话下会被跳过）。"""
    import context_providers as cp

    prov = next(p for p in cp.providers() if p.name == "context.clock")
    assert not prov.deps
    assert prov.priority < 40          # 紧跟基础提示词之后


# ── 7. 对话模式：能力优先于人设 ────────────────────────────

def test_dialog_prompt_declares_capability():
    """历史缺陷：对话模式提示词只讲「博学/文采/伙伴」，一个能力词都没有，
    模型就按人设演，而不是按能力答——表现为「切到对话就变傻」。"""
    d = cd.DIALOG_SYSTEM_PROMPT
    assert "推理" in d
    assert "原生多模态" in d or "看图片" in d
    assert "写代码" in d or "代码" in d


def test_dialog_prompt_has_quality_priority():
    """质量要有优先级，否则「文采」会盖过「准确」。"""
    d = cd.DIALOG_SYSTEM_PROMPT
    assert "按优先级" in d
    assert d.index("准确") < d.index("文采"), "准确必须排在文采之前"


def test_dialog_prompt_allows_disagreement():
    """旧版「不居高临下」会压制纠错；新版必须明确允许直接指出用户前提错误。"""
    d = cd.DIALOG_SYSTEM_PROMPT
    assert "直接指出" in d
    assert "附和" in d


def test_dialog_prompt_no_longer_literary_first():
    """「富有文采」不再作为首要人设（它会诱导修饰性输出）。"""
    d = cd.DIALOG_SYSTEM_PROMPT
    assert "富有文采" not in d
    assert d.startswith("你是一位专业可靠的对话伙伴")


def test_dialog_prompt_length_is_bounded():
    """对话模式没有工具与尾部注入，system 可以稍长，但不应失衡。"""
    assert 300 <= len(cd.DIALOG_SYSTEM_PROMPT) <= 600


def test_image_hint_does_not_forbid_tools_or_force_single_path():
    """图片须知不能写死「无需调用任何工具/只有需要 OCR 才调用」，
    否则模型会误以为本地截图也不能用 read_file / image_understand 查看。"""
    import deepseek_client as dc
    h = dc.IMAGE_INLINE_HINT
    assert "无需调用任何工具" not in h
    assert "只有需要" not in h
    assert "read_file" in h and "image_understand" in h


def test_meta_prompts_avoid_absolute_tool_mandates():
    """元提示词保留判断空间：不把工具选择写成唯一命令。"""
    assert "必须运行最小相关测试" not in cd.TASK_QUALITY_CODING
    assert "只有新建或整体重写才用 write_file" not in cd.TASK_QUALITY_CODING
    assert "先用 environment_info 确认" not in cd.DEFAULT_SYSTEM_PROMPT
    assert "必须用 process" not in cd.TASK_QUALITY_LONGRUN
    assert "请改用 process" not in cd.TASK_QUALITY_LONGRUN
