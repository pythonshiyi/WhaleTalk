"""防「生成类任务无限截图/评测/改循环」回归。

上一轮只改了表层提示词字符串，真正驱动循环的机制没碰，本测试把它们钉死：

1. 旧版内置默认 system_prompt（含「运行在 Windows 本地」）在配置加载时自动升级——
   否则老用户本地 config.json（被 gitignore）里的旧文案会盖住所有新优化。
2. 长任务每轮注入的 current_hint 不再写「未全部验收前不要结束回复」。
3. 视觉自审只做客观核验，不再索要审美评分/修改建议。
4. 生成类工具（image_codegen / vision_loop 等）描述与返回文本不含
   「自评迭代 / 直到目标达成 / 请修复后重跑 / 逐张复核」等循环驱动措辞。
"""
import config_defaults as cd
import config_utils as cu
import task_plan as tp


# ── 1. 旧提示词自动升级 ────────────────────────────────────

def test_legacy_default_prompt_is_upgraded():
    legacy = ("你是一个强大的 AI 助手，运行在 Windows 本地环境，可调用工具。\n"
              "验证未通过不宣称完成；失败就如实报失败。\n只报告三件事：改了什么文件 / 验证命令 / 结果。")
    assert cu._upgrade_legacy_system_prompt(legacy) == cd.DEFAULT_SYSTEM_PROMPT


def test_custom_prompt_is_never_touched():
    custom = "你是一位专业法语翻译，只输出法语，不要解释。"
    assert cu._upgrade_legacy_system_prompt(custom) == custom


def test_empty_prompt_falls_back_to_default():
    assert cu._upgrade_legacy_system_prompt("") == cd.DEFAULT_SYSTEM_PROMPT


def test_new_default_prompt_is_not_mistaken_for_legacy():
    assert cu._upgrade_legacy_system_prompt(cd.DEFAULT_SYSTEM_PROMPT) == cd.DEFAULT_SYSTEM_PROMPT


# ── 2. 长任务每轮提醒无强制验收 ────────────────────────────

def test_current_hint_has_no_endless_verification_order():
    import inspect
    src = inspect.getsource(tp.current_hint)
    assert "未全部验收前不要结束回复" not in src
    assert "重复取证或复核" in src or "证据一次即可" in src


# ── 3/4. 源码级措辞扫描（不依赖工具注册顺序，直接读文件）──

def _src(*paths):
    import glob
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = []
    for p in paths:
        with open(os.path.join(root, p), encoding="utf-8") as f:
            out.append(f.read())
        if p == "deepseek_client.py":
            # P1-1 后 chat 阶段拆到 chat/*.py：源码级扫描一并覆盖
            for extra in sorted(glob.glob(os.path.join(root, "chat", "*.py"))):
                with open(extra, encoding="utf-8") as f:
                    out.append(f.read())
    return "\n".join(out)


def test_runtime_prompts_have_no_loop_inducing_phrases():
    """运行时会进 AI 上下文的描述/返回文本不得出现循环驱动措辞。"""
    text = _src(
        "deepseek_client.py",
        "task_plan.py",
        "agent_tools/tool_codegen.py",
        "agent_tools/tool_desktop.py",
        "agent_tools/tool_files.py",
        "agent_tools/tool_media.py",
        "agent_tools/tool_mv.py",
    )
    banned = (
        "未全部验收前不要结束回复",
        "请修复后重跑",
        "请检查或重试",
        "进一步确认效果",
        "逐张查看候选确认",
        "可用 ocr_image / image_understand 分析",
    )
    for phrase in banned:
        assert phrase not in text, f"循环诱导措辞仍在：{phrase}"


def test_vision_self_review_is_objective_only():
    """视觉自审只做客观核验，不做审美评分、不索要修改建议。"""
    text = _src("deepseek_client.py")
    assert "只做客观核验" in text
    assert "不要做审美评分，不要给修改建议" in text
    assert "模型据此迭代" not in text
