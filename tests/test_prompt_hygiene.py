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
                    cd.TASK_QUALITY_LONGRUN, cd.TASK_QUALITY_TOOLARGS])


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
        assert "[编码规范]" not in _guide(msg), msg


def test_write_intent_still_loads_coding_rules():
    """写/改类意图必须仍然加载——收紧不能变成漏判。"""
    for msg in ("帮我修一下这个 bug", "重构这个模块", "帮我写个 python 脚本",
                "改一下 config.json", "给这个函数加个判断"):
        assert "[编码规范]" in _guide(msg), msg


def test_short_language_names_do_not_substring_match():
    """旧表里的 "py"/"js"/"go" 是子串匹配，copy / happy / google 都会误命中。"""
    for msg in ("copy 一份文件到桌面", "happy birthday", "google 一下这个"):
        assert "[编码规范]" not in _guide(msg), msg


def test_generic_nouns_alone_do_not_trigger():
    """只有泛名词、没有写改动作 → 不是编码任务。"""
    for msg in ("这个文件多大", "项目里有什么模块", "目录结构是怎样的"):
        assert "[编码规范]" not in _guide(msg), msg


# ── 3. 反盲动规则在场 ──────────────────────────────────────

def test_anti_blind_retry_rule_present():
    g = cd.TASK_QUALITY_CORE
    assert "连续失败 2 次" in g and "换" in g


def test_no_fake_execution_rule_present():
    g = cd.TASK_QUALITY_CORE
    assert "没真正调用工具" in g
    assert "以工具返回为准" in g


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

def test_dialog_prompt_forbids_fake_execution():
    """对话模式没有工具：它必须明确「不许假装查/跑/发」。"""
    d = cd.DIALOG_SYSTEM_PROMPT
    assert "没有可调用的工具" in d
    assert "不要声称" in d
    assert "任务模式" in d          # 给了正确的出口，而不是死路


def test_dialog_prompt_controls_length():
    """对话模式最容易长篇大论，需要篇幅约束。"""
    assert "篇幅" in cd.DIALOG_SYSTEM_PROMPT or "一句话" in cd.DIALOG_SYSTEM_PROMPT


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
                  "egress_notice": lambda: "", "failures_text": lambda: "",
                  "patterns_load": lambda: []}))
        text = out["text"] or ""
        assert re.search(r"\d{4}-\d{2}-\d{2}", text), f"pure={pure} 未注入日期"


def test_clock_provider_has_no_file_dependency():
    """日期源不得依赖 data_dir 之类注入（否则纯对话下会被跳过）。"""
    import context_providers as cp

    prov = next(p for p in cp.providers() if p.name == "context.clock")
    assert not prov.deps
    assert prov.priority < 40          # 紧跟基础提示词之后
