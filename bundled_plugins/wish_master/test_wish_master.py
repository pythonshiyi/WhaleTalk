"""许愿大师核心函数单元测试（纯本地，不依赖模型/网络/宿主运行环境）。"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import prompts as prompts_mod  # noqa: E402


def _import_main():
    """导入 main.py，但跳过 whale_plugin 依赖（若不可用则用桩）。"""
    try:
        import main as m  # noqa: PLC0415
        return m
    except Exception:  # noqa: BLE001
        pass
    import types

    wk = types.ModuleType("whale_plugin")

    class _P:
        def action(self, name):
            def deco(fn):
                return fn
            return deco

        def on_start(self, fn):
            return fn

        def on_stop(self, fn):
            return fn

    wk.Plugin = _P
    sys.modules["whale_plugin"] = wk
    import main as m  # noqa: PLC0415
    return m


m = _import_main()

SAMPLES = {
    "vague": "帮我弄个 AI 新闻的东西",
    "simple": "写个奶茶店开业文案",
    "clear": "帮我做一个插件，每天 8 点汇总 AI 新闻并输出到 data/workspace/news/ 目录的 markdown 文件",
    "detailed": (
        "需求：开发一个鲸语插件，名为「AI 日报」。\n"
        "1. 每天 8:00 自动抓取 5 个科技媒体的头条；\n"
        "2. 输出 Markdown 到 data/workspace/ai_daily/，字段包括标题、来源、链接、摘要；\n"
        "3. 同时用鲸语 AI 生成 200 字点评；\n"
        "4. 验收标准：文件存在且可直接打开，来源可点击。\n"
        "5. 约束：不要外链 CDN，不要虚构链接。"
    ),
}


class TestJsonExtraction:
    def test_pure_json(self):
        assert m._extract_json('{"a": 1}') == {"a": 1}

    def test_fenced_json(self):
        assert m._extract_json('```json\n{"a": 1}\n```') == {"a": 1}

    def test_with_prose(self):
        assert m._extract_json('好的，以下是结果：\n{"a": [1,2]}\n希望有帮助') == {"a": [1, 2]}

    def test_broken_returns_none(self):
        assert m._extract_json("完全不是 JSON") is None
        assert m._extract_json('{"a": 1') is None
        assert m._extract_json("") is None

    def test_nested_braces_and_strings(self):
        raw = '前缀 {"p": "含 } 和 \\" 的字符串", "n": {"x": 1}} 后缀'
        obj = m._extract_json(raw)
        assert obj["n"] == {"x": 1}
        assert "}" in obj["p"]


class TestMergeResult:
    def test_only_title_and_prompt_survive(self):
        obj = {
            "title": "AI 新闻插件",
            "prompt": "请做一个每天汇总 AI 新闻的插件。",
            # 旧版/模型多给的字段都当作噪音丢弃
            "goals": ["g"], "deliverables": [{"name": "d"}], "constraints": ["c"],
            "assumptions": ["a"], "questions": ["q"], "risks": ["r"],
            "acceptance": ["ok"], "next_actions": ["n"], "summary": "s", "kind": "plugin",
        }
        data = m.merge_result(obj, m.profile_requirement(SAMPLES["clear"]),
                              requirement=SAMPLES["clear"], context="")
        assert data == {"title": "AI 新闻插件", "prompt": "请做一个每天汇总 AI 新闻的插件。"}

    def test_missing_prompt_falls_back_to_clean_requirement(self):
        data = m.merge_result({}, None, requirement=SAMPLES["simple"], context="发朋友圈")
        assert data["prompt"] == "写个奶茶店开业文案\n\n补充背景：发朋友圈"
        assert data["title"] == "写个奶茶店开业文案"
        # 不再拼装 任务目标/执行步骤/验收标准 模板
        for noise in ("## 任务目标", "## 执行步骤", "## 验收标准", "## 最终汇报", "## 交付物"):
            assert noise not in data["prompt"]

    def test_prompt_field_is_cleaned(self):
        data = m.merge_result(
            {"title": "T", "prompt": "提示词：\n```markdown\n请完成这件事。\n```"},
            None, requirement=SAMPLES["clear"], context="",
        )
        assert data["prompt"] == "请完成这件事。"

    def test_raw_prompt_mode(self):
        data = m.merge_result({"_raw_prompt": "请直接写一首关于秋天的短诗。"},
                              None, requirement=SAMPLES["simple"], context="")
        assert data["prompt"] == "请直接写一首关于秋天的短诗。"
        assert data["title"]


class TestRender:
    def test_render_is_prompt_only(self):
        data = {"title": "标题", "prompt": "# 任意的干净提示词\n\n只写需求。"}
        assert m.render_text(data) == data["prompt"]


class TestFallbackPrompt:
    def test_clean_no_template_noise(self):
        txt = m._fallback_prompt(SAMPLES["vague"], context="给团队看")
        assert txt == "帮我弄个 AI 新闻的东西\n\n补充背景：给团队看"
        for noise in ("任务目标", "执行步骤", "验收标准", "待确认问题", "假设"):
            assert noise not in txt


class TestPromptTemplate:
    def test_system_prompt_is_minimal_and_clean(self):
        sp = prompts_mod.SYSTEM_PROMPT
        for token in ("只做一件事", "提示词", "不要写执行步骤", "不要写验收清单", "不要输出问题清单"):
            assert token in sp, token
        # 不再要求固定档位、篇幅、工具名、工作区、并行、汇报模板
        for removed in ("## 任务目标", "## 执行步骤", "## 验收标准", "## 最终汇报",
                        "workspace_dir", "并行", "acceptance", "deliverables"):
            assert removed not in sp, removed

    def test_build_user_prompt(self):
        up = prompts_mod.build_user_prompt(SAMPLES["clear"], context="背景", extra="额外说明")
        assert "用户原始需求" in up
        assert "补充背景" in up
        assert "额外说明" in up
        assert '{"title"' in up and '"prompt"' in up
        assert "不要附加分析报告" in up

    def test_messages_roles(self):
        msgs = prompts_mod.build_messages(SAMPLES["clear"])
        assert msgs[0]["role"] == "system"
        assert msgs[1]["role"] == "user"
        assert "许愿大师" in msgs[0]["content"]


class TestAnalyzeEndToEnd:
    """用假 ctx 端到端跑 analyze：仅返回 title + prompt。"""

    class _Ctx:
        def __init__(self, reply=None, raise_err=False):
            self.reply = reply
            self.raise_err = raise_err
            self.saved = {}
            self.config = {"model_timeout": 90, "temperature": 0.4, "history_limit": 20}
            self.logs = []
            self.notified = []

        def notify(self, text, title=""):
            self.notified.append((title, text))
            return True

        def cfg(self, k, d=None):
            return self.config.get(k, d)

        def log(self, msg, level="info"):
            self.logs.append(msg)

        def ai_budget(self, target_chars, json_output=True):
            return 2048

        def host_info(self):
            return {"model": "test-model", "workspace_dir": "E:/wt/data/workspace"}

        def list_tools(self):
            return {"ok": True, "tools": [{"name": "read_file", "description": "读文件"}]}

        def start_job(self, kind, fn, meta=None, resume_action=None):
            class _Job:
                id = "job_test"

                def __init__(self):
                    self.updates = []
                    self.result = None

                def update(self, **kw):
                    self.updates.append(kw)

            job = _Job()
            job.resume_action = resume_action
            job.result = fn(job)
            self.started_job = job
            return job

        def ai_complete(self, messages, **kw):
            self.last_messages = messages
            if self.raise_err:
                raise RuntimeError("未配置模型")
            txt = self.reply
            on_chunk = kw.get("on_chunk")
            if callable(on_chunk):
                on_chunk(txt[:5])
                on_chunk(txt[5:])
            return {"ok": True, "text": txt, "truncated": False, "elapsed_ms": 12}

        def state_load(self, name, default=None):
            return self.saved.get(name, default)

        def state_save(self, name, value):
            self.saved[name] = value
            return "ok"

    GOOD = json.dumps({
        "title": "AI 新闻插件",
        "prompt": "# 任务：做 AI 新闻插件\n\n请做一个每天汇总 AI 新闻的插件。",
    }, ensure_ascii=False)

    def test_with_model_returns_clean_prompt_only(self):
        ctx = self._Ctx(reply="好的：\n```json\n" + self.GOOD + "\n```")
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"]})
        assert out["ok"] is True and out["degraded"] is False
        assert out["title"] == "AI 新闻插件"
        assert out["prompt"].startswith("# 任务：做 AI 新闻插件")
        assert out["text"] == out["prompt"]
        for noise in ("goals", "deliverables", "constraints", "assumptions", "questions",
                      "risks", "acceptance", "next_actions", "summary", "kind"):
            assert noise not in out, noise
        snap = ctx.saved["history"][0]
        assert snap["prompt"] == out["prompt"] and snap["title"] == "AI 新闻插件"
        assert "goals" not in snap and "questions" not in snap

    def test_model_unavailable_degrades_to_clean_requirement(self):
        ctx = self._Ctx(raise_err=True)
        out = m.analyze(ctx, {"requirement": SAMPLES["vague"], "context": "给团队成员看"})
        assert out["ok"] is True and out["degraded"] is True
        assert out["prompt"] == "帮我弄个 AI 新闻的东西\n\n补充背景：给团队成员看"
        assert out["model"]["used"] is False
        for noise in ("## 验收标准", "## 执行步骤", "## 任务目标"):
            assert noise not in out["prompt"]

    def test_empty_requirement(self):
        out = m.analyze(self._Ctx(), {"requirement": "   "})
        assert out["ok"] is False and "requirement" in out["error"]

    def test_history_action(self):
        ctx = self._Ctx(reply=self.GOOD)
        m.analyze(ctx, {"requirement": SAMPLES["clear"]})
        hist = m.history(ctx, {"limit": 5})
        assert hist["ok"] and hist["count"] == 1
        assert hist["items"][0]["prompt"].startswith("# 任务")
        cleared = m.clear_history(ctx, {})
        assert cleared["ok"]
        assert m.history(ctx, {})["count"] == 0

    def test_legacy_args_no_effect(self):
        ctx = self._Ctx(reply=self.GOOD)
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"], "detail_level": "lite",
                              "clarify": False, "max_questions": 0})
        assert out["prompt"].startswith("# 任务：做 AI 新闻插件")
        for legacy in ("detail_level", "questions", "clarify"):
            assert legacy not in out

    def test_raw_markdown_reply_is_salvaged(self):
        raw = "# 任务：AI 新闻插件\n\n请每天汇总 5 条 AI 新闻。"
        ctx = self._Ctx(reply=raw)
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"]})
        assert out["ok"] is True and out["degraded"] is False
        assert out["model"]["parse_mode"] == "raw"
        assert out["prompt"] == raw

    def test_parse_failure_degrades_to_requirement(self):
        ctx = self._Ctx(reply="这一小段")
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"]})
        assert out["ok"] is True and out["degraded"] is True
        assert out["degraded_reason"] == "parse_failed"
        assert out["prompt"] == SAMPLES["clear"]

    def test_async_job_reports_steps_and_streaming(self):
        ctx = self._Ctx(reply=self.GOOD)
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"], "async": True})
        assert out["ok"] is True and out["async"] is True
        assert out["job_id"] == "job_test"
        job = ctx.started_job
        assert job.result["ok"] is True
        phases = [u.get("phase") for u in job.updates if u.get("phase")]
        assert phases and phases[-1] == "done"
        assert any(p == "generating" for p in phases)
        assert any(u.get("output") for u in job.updates), "模型输出应通过 job.output 流式上报"
        final_steps = next(u["steps"] for u in reversed(job.updates) if u.get("steps"))
        assert len(final_steps) == 4
        assert all(s["status"] == "done" for s in final_steps), final_steps

    def test_no_host_tools_injected_into_model_request(self):
        ctx = self._Ctx(reply=self.GOOD)
        m.analyze(ctx, {"requirement": SAMPLES["clear"]})
        user_msg = ctx.last_messages[1]["content"]
        assert "read_file" not in user_msg
        assert "workspace_dir" not in user_msg
        assert SAMPLES["clear"] in user_msg

    def test_degraded_reason_timeout_and_key(self):
        assert m._classify_degraded("timeout") == "timeout"
        assert m._classify_degraded("未配置可用的模型 API Key") == "no_api_key"
        assert m._classify_degraded("模型返回内容不是可解析的 JSON") == "parse_failed"

        class _TimeoutCtx(self._Ctx):
            def ai_complete(self, messages, **kw):
                return {"ok": False, "text": "", "timed_out": True,
                        "error": "timeout", "truncated": True, "elapsed_ms": 90000}

        out = m.analyze(_TimeoutCtx(), {"requirement": SAMPLES["clear"]})
        assert out["degraded"] is True and out["degraded_reason"] == "timeout"
        assert out["model"]["timed_out"] is True

    def test_health_selftest_and_manifest(self):
        h = m.health(None, {})
        assert h["ok"] is True and h["plugin"] == "wish_master"
        assert h["version"] == m.PLUGIN_VERSION and "resume_action" in h["features"]
        manifest_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin.json")
        man = json.load(open(manifest_path, encoding="utf-8"))
        assert man["version"] == m.PLUGIN_VERSION == "1.5.0"
        assert man["selftest"]["action"] == "health"
        props = man["config_schema"]["properties"]
        assert "notify_on_done" in props
        assert "detail_level" not in props and "ask_questions_max" not in props
        cap = man["contributes"]["capabilities"][0]
        assert set(cap["parameters"]["properties"]) == {"requirement", "context"}
        ui = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "index.html"),
                  encoding="utf-8").read()
        for token in ("whale.on", "job.progress", "job.done"):
            assert token in ui, token
        # UI 不再展示分析报告/详情/完整报告复制，也没有旧设置控件
        for removed in ('id="level"', 'id="qmax"', 'id="clarify"', "详细度", "澄清问题数",
                        "需要澄清要点", "需求分析详情", "复制完整报告", "核心目标", "合理假设",
                        "验收标准", "risk", "acceptance", "questions", "goals"):
            assert removed not in ui, removed

    def test_async_job_declares_resume_and_notifies(self):
        ctx = self._Ctx(reply=self.GOOD)
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"], "async": True,
                              "context": "补充背景"})
        assert out["ok"] is True and out["job_id"] == "job_test"
        job = ctx.started_job
        assert job.resume_action == "resume"
        assert ctx.notified and ctx.notified[0][0] == "许愿大师"
        assert "提示词已生成" in ctx.notified[0][1]

        ctx2 = self._Ctx(reply=self.GOOD)
        res = m.resume(ctx2, {"job_id": "job_old", "meta": {
            "requirement": SAMPLES["clear"], "context": "补充背景",
            "detail_level": "standard", "clarify": True, "max_questions": 3,
        }})
        assert res["ok"] is True and res["async"] is True
        assert res["resumed_from"] == "job_old"
        assert ctx2.started_job.result["ok"] is True
        assert m.resume(self._Ctx(), {"meta": {}})["ok"] is False
