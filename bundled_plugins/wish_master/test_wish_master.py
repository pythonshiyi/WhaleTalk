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

    # 桩：whale_plugin.Plugin 只需提供 action/on_start/on_stop 装饰器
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
        obj = m._extract_json('{"a": 1}')
        assert obj == {"a": 1}

    def test_fenced_json(self):
        obj = m._extract_json('```json\n{"a": 1}\n```')
        assert obj == {"a": 1}

    def test_with_prose(self):
        obj = m._extract_json('好的，以下是结果：\n{"a": [1,2]}\n希望有帮助')
        assert obj == {"a": [1, 2]}

    def test_broken_returns_none(self):
        assert m._extract_json("完全不是 JSON") is None
        assert m._extract_json('{"a": 1') is None
        assert m._extract_json("") is None

    def test_nested_braces_and_strings(self):
        raw = '前缀 {"p": "含 } 和 \\" 的字符串", "n": {"x": 1}} 后缀'
        obj = m._extract_json(raw)
        assert obj["n"] == {"x": 1}
        assert "}" in obj["p"]


class TestClassify:
    def test_plugin(self):
        assert m.classify_requirement(SAMPLES["clear"])[0] == "plugin"

    def test_doc(self):
        assert m.classify_requirement("写一份项目总结报告")[0] == "doc"

    def test_general(self):
        assert m.classify_requirement("今天天气不错")[0] == "general"


class TestIntentLevel:
    def test_vague(self):
        assert m.detect_intent_level(SAMPLES["vague"]) == "vague"

    def test_simple(self):
        assert m.detect_intent_level(SAMPLES["simple"]) == "simple"

    def test_detailed(self):
        assert m.detect_intent_level(SAMPLES["detailed"]) == "detailed"

    def test_clear_or_detailed(self):
        lv = m.detect_intent_level(SAMPLES["clear"])
        assert lv in ("clear", "detailed")


class TestProfile:
    def test_profile_fields(self):
        p = m.profile_requirement(SAMPLES["vague"])
        assert p["kind"] in prompts_mod._KIND_NAMES
        assert p["intent_level"] in ("clear", "vague", "detailed", "simple")
        assert isinstance(p["missing"], list)
        assert p["words"] > 0

    def test_detailed_has_deliverable(self):
        p = m.profile_requirement(SAMPLES["detailed"])
        assert p["has"]["format"] is True
        assert p["has"]["deliverable"] is True
        assert p["has"]["constraint"] is True
        assert p["complexity"] == "high"

    def test_detail_concept_removed(self):
        # v1.4：不再有详细度档位选择，画像只保留客观的清晰度/复杂度判断
        assert not hasattr(m, "pick_detail_level")
        assert not hasattr(prompts_mod, "DETAIL_LEVELS")
        p = m.profile_requirement(SAMPLES["vague"])
        assert p["complexity"] == "low"
        assert m.profile_requirement(SAMPLES["detailed"])["complexity"] == "high"


class TestHeuristicQuestions:
    def test_limit(self):
        p = m.profile_requirement(SAMPLES["vague"])
        qs = m.heuristic_questions(p, "plugin", 3)
        assert len(qs) <= 3 and len(qs) > 0

    def test_zero(self):
        p = m.profile_requirement(SAMPLES["vague"])
        assert m.heuristic_questions(p, "plugin", 0) == []


class TestMergeResult:
    def test_merges_and_builds_prompt(self):
        profile = m.profile_requirement(SAMPLES["clear"])
        obj = {
            "kind": "plugin", "title": "AI 新闻插件", "summary": "每天汇总新闻",
            "goals": ["每天抓取", "生成日报"],
            "deliverables": [{"name": "插件", "detail": "ui + main.py"}],
            "constraints": ["不要外链 CDN"],
            "assumptions": [],
            "questions": ["要不要定时？"],
            "prompt": "# 任务\n做插件",
            "acceptance": ["能运行"],
            "next_actions": ["发给鲸语"],
        }
        data = m.merge_result(obj, profile, requirement=SAMPLES["clear"], context="")
        assert data["kind"] == "plugin"
        assert data["prompt"].startswith("# 任务")
        assert data["deliverables"][0]["name"] == "插件"
        assert data["goals"] == ["每天抓取", "生成日报"]

    def test_missing_prompt_falls_back_to_markdown(self):
        profile = m.profile_requirement(SAMPLES["simple"])
        obj = {"kind": "content", "title": "奶茶店文案", "goals": ["吸引路人"], "prompt": ""}
        data = m.merge_result(obj, profile, requirement=SAMPLES["simple"], context="")
        assert data["prompt"].startswith("# 任务：奶茶店文案")
        assert "任务目标" in data["prompt"]
        assert "执行步骤" in data["prompt"]
        assert "验收标准" in data["prompt"]
        assert data["questions"] == []

    def test_raw_prompt_field_is_cleaned(self):
        profile = m.profile_requirement(SAMPLES["clear"])
        data = m.merge_result(
            {"prompt": "提示词：\n```markdown\n# 任务：AI 新闻插件\n\n## 任务目标\n- 做插件\n```"},
            profile, requirement=SAMPLES["clear"], context="",
        )
        assert data["prompt"] == "# 任务：AI 新闻插件\n\n## 任务目标\n- 做插件"
        assert data["risks"] == []

    def test_risks_and_questions_are_merged(self):
        profile = m.profile_requirement(SAMPLES["vague"])
        data = m.merge_result(
            {"kind": "automation", "title": "自动汇总", "risks": ["数据源不稳定", "重复抓取"],
             "questions": ["几点运行？"]},
            profile, requirement=SAMPLES["vague"], context="",
        )
        assert data["risks"] == ["数据源不稳定", "重复抓取"]
        assert data["questions"] == ["几点运行？"]

    def test_ai_empty_questions_not_overridden(self):
        """AI 判断不需要澄清时，即使需求很短也不强行塞本地题库问题。"""
        profile = m.profile_requirement(SAMPLES["vague"])
        data = m.merge_result({"kind": "plugin", "prompt": "x", "questions": []},
                              profile, requirement=SAMPLES["vague"], context="")
        assert data["questions"] == []

    def test_ai_questions_preserved_and_safely_capped(self):
        profile = m.profile_requirement(SAMPLES["vague"])
        many = [f"问题{i}" for i in range(12)]
        data = m.merge_result({"kind": "plugin", "prompt": "x", "questions": many},
                              profile, requirement=SAMPLES["vague"], context="")
        assert data["questions"] == many[:8]

    def test_no_goals_gets_fallback_and_assumption(self):
        profile = m.profile_requirement(SAMPLES["vague"])
        data = m.merge_result({}, profile, requirement=SAMPLES["vague"], context="")
        assert data["goals"]
        assert data["assumptions"]
        assert data["questions"] == []


class TestRender:
    def test_render_contains_sections(self):
        profile = m.profile_requirement(SAMPLES["clear"])
        data = m.merge_result({"kind": "plugin", "title": "T", "prompt": "# P",
                               "goals": ["g"], "questions": ["q"], "acceptance": ["a"]},
                              profile, requirement=SAMPLES["clear"], context="")
        txt = m.render_text(data)
        for token in ("许愿大师", "核心目标", "需要澄清的要点", "验收标准", "可直接复制的鲸语提示词"):
            assert token in txt
        assert "# P" in txt


class TestFallbackPrompt:
    def test_has_structure(self):
        p = m.profile_requirement(SAMPLES["vague"])
        txt = m._fallback_prompt(SAMPLES["vague"], p, ["问题1"])
        for token in ("## 任务目标", "## 执行步骤", "## 输出格式", "## 验收标准"):
            assert token in txt


class TestPromptTemplate:
    def test_build_user_prompt(self):
        up = prompts_mod.build_user_prompt(SAMPLES["clear"], context="背景", kind="plugin",
                                           extra="当前工作区（workspace_dir）：D:/wt/data/workspace")
        assert "用户原始需求" in up
        assert "补充背景" in up
        assert "workspace_dir" in up
        assert "由你自主判断" in up
        # 不再要求固定详细度档位，也不限制澄清问题条数
        assert "详细度要求" not in up and "strict" not in up.lower()
        assert "最多给出" not in up

    def test_system_prompt_adapted_to_whale(self):
        sp = prompts_mod.SYSTEM_PROMPT
        for token in ("鲸语 AI", "真实工具", "并行", "workspace_dir", "由你决定", "questions", "空数组"):
            assert token in sp, token
        assert "lite" not in sp and "standard" not in sp and "deep" not in sp

    def test_messages_roles(self):
        msgs = prompts_mod.build_messages(SAMPLES["clear"])
        assert msgs[0]["role"] == "system"
        assert msgs[1]["role"] == "user"
        assert "许愿大师" in msgs[0]["content"]


class TestAnalyzeHeuristicEndToEnd:
    """用假 ctx 端到端跑 analyze：模型返回 JSON 与模型不可用两条路径。"""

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
            return {"ok": True, "tools": [
                {"name": "web_crawl", "description": "抓取网页正文并提取为 Markdown"},
                {"name": "read_file", "description": "读取本地文本文件内容"},
                {"name": "create_plugin", "description": "按鲸语插件规范创建或修改插件"},
                {"name": "run_python", "description": "执行 Python 代码并返回输出"},
                {"name": "notify_desktop", "description": "发送系统桌面通知"},
            ]}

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
        "kind": "plugin", "title": "AI 新闻插件",
        "summary": "每天自动汇总 AI 新闻的插件",
        "intent_level": "clear",
        "goals": ["每日汇总", "输出 Markdown"],
        "deliverables": [{"name": "插件源码", "detail": "main.py + ui/index.html"}],
        "constraints": ["不要外链 CDN"],
        "assumptions": ["默认 8:00 运行"],
        "questions": ["是否需要推送？"],
        "prompt": "# 任务：做 AI 新闻插件\n\n## 执行步骤\n1. ...",
        "acceptance": ["文件可打开"],
        "next_actions": ["发送给鲸语"],
    }, ensure_ascii=False)

    def test_with_model(self):
        ctx = self._Ctx(reply="好的：\n```json\n" + self.GOOD + "\n```")
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"]})
        assert out["ok"] is True
        assert out["degraded"] is False
        assert out["kind"] == "plugin"
        assert out["prompt"].startswith("# 任务：做 AI 新闻插件")
        assert "许愿大师" in out["text"]
        assert ctx.saved["history"][0]["title"] == "AI 新闻插件"

    def test_model_unavailable_degrades(self):
        ctx = self._Ctx(raise_err=True)
        out = m.analyze(ctx, {"requirement": SAMPLES["vague"]})
        assert out["ok"] is True
        assert out["degraded"] is True
        assert out["prompt"]
        assert "## 验收标准" in out["prompt"]
        assert out["model"]["used"] is False

    def test_empty_requirement(self):
        out = m.analyze(self._Ctx(), {"requirement": "   "})
        assert out["ok"] is False and "requirement" in out["error"]

    def test_history_action(self):
        ctx = self._Ctx(reply=self.GOOD)
        m.analyze(ctx, {"requirement": SAMPLES["clear"]})
        hist = m.history(ctx, {"limit": 5})
        assert hist["ok"] and hist["count"] == 1
        cleared = m.clear_history(ctx, {})
        assert cleared["ok"]
        assert m.history(ctx, {})["count"] == 0

    def test_ai_autonomous_legacy_args_ignored(self):
        """旧参数（详细度/是否澄清/问题数）不再控制行为：AI 返回的问题照常保留。"""
        ctx = self._Ctx(reply=self.GOOD)
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"], "detail_level": "lite",
                              "clarify": False, "max_questions": 0})
        assert "detail_level" not in out
        assert out["questions"] == ["是否需要推送？"]
        assert "detail_level" not in ctx.saved["history"][0]

    def test_ai_empty_questions_kept_empty_for_vague(self):
        reply = json.dumps({
            "kind": "content", "title": "奶茶店文案", "summary": "写开业文案",
            "questions": [], "prompt": "# 任务：写开业文案\n\n请写一段 150 字朋友圈文案。",
            "acceptance": ["字数约 150 字"],
        }, ensure_ascii=False)
        ctx = self._Ctx(reply=reply)
        out = m.analyze(ctx, {"requirement": SAMPLES["vague"]})
        assert out["degraded"] is False
        assert out["questions"] == []

    def test_degraded_fallback_keeps_local_questions(self):
        ctx = self._Ctx(raise_err=True)
        out = m.analyze(ctx, {"requirement": SAMPLES["vague"]})
        assert out["degraded"] is True
        assert out["questions"]
        assert len(out["questions"]) <= 4

    def test_raw_markdown_reply_is_salvaged(self):
        raw = "# 任务：AI 新闻插件\n\n## 任务目标\n- 每天汇总 5 条 AI 新闻\n\n## 验收标准\n- 输出文件可直接打开"
        ctx = self._Ctx(reply=raw)
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"]})
        assert out["ok"] is True
        assert out["degraded"] is False
        assert out["model"]["parse_mode"] == "raw"
        assert out["prompt"].startswith("# 任务：AI 新闻插件")
        assert out["acceptance"]

    def test_parse_failure_marks_parse_failed(self):
        ctx = self._Ctx(reply="这是一段不像提示词也不是 JSON 的短回复")
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"]})
        assert out["ok"] is True
        assert out["degraded"] is True
        assert out["degraded_reason"] == "parse_failed"
        assert out["prompt"]

    def test_history_snapshot_has_full_result(self):
        ctx = self._Ctx(reply=self.GOOD)
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"], "context": "周五前要"})
        item = ctx.saved["history"][0]
        assert item["prompt"] == out["prompt"]
        assert item["goals"] == out["goals"]
        assert isinstance(item["deliverables"], list)
        assert item["profile"]["kind"] == "plugin"
        assert item["context"] == "周五前要"

    def test_automation_and_research_kinds(self):
        assert m.classify_requirement("每天自动汇总 AI 新闻并发到工作区")[0] == "automation"
        assert m.classify_requirement("帮我调研 3 款笔记工具的优缺点并给选型建议")[0] == "research"
        p = m.profile_requirement("每天自动汇总 AI 新闻，输出到 data/workspace/news/daily.md，验收标准是可打开")
        assert p["kind"] == "automation"
        assert p["has"]["format"] is True
        assert p["has"]["acceptance"] is True
        assert p["coverage"] > 0

    def test_fallback_prompt_has_context(self):
        ctx = self._Ctx(raise_err=True)
        out = m.analyze(ctx, {"requirement": SAMPLES["vague"], "context": "给团队成员看"})
        assert out["degraded"] is True
        assert "给团队成员看" in out["prompt"]
        assert "## 任务目标" in out["prompt"]
        assert "## 执行步骤" in out["prompt"]

    def test_async_job_reports_steps_and_streaming(self):
        ctx = self._Ctx(reply=self.GOOD)
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"], "async": True})
        assert out["ok"] is True and out["async"] is True
        assert out["job_id"] == "job_test"
        job = ctx.started_job
        assert job.result["ok"] is True
        phases = [u.get("phase") for u in job.updates if u.get("phase")]
        assert phases and phases[-1] == "done"
        assert any("generating" == p for p in phases)
        assert any(u.get("output") for u in job.updates), "模型输出应通过 job.output 流式上报"
        final_steps = next(u["steps"] for u in reversed(job.updates) if u.get("steps"))
        assert len(final_steps) == 5
        assert all(s["status"] == "done" for s in final_steps), final_steps

    def test_host_capabilities_are_injected(self):
        ctx = self._Ctx(reply=self.GOOD)
        m.analyze(ctx, {"requirement": "帮我写一个抓取网页并生成文档的插件"})
        user_msg = ctx.last_messages[1]["content"]
        assert "web_crawl" in user_msg and "create_plugin" in user_msg
        assert "test-model" in user_msg
        assert "E:/wt/data/workspace" in user_msg
        # 工具简介和宿主工作区一起提供给模型，便于写出贴合鲸语的指令
        assert "抓取网页正文" in user_msg
        assert "workspace_dir" in user_msg

    def test_tool_lines_prefers_relevant_tools(self):
        tools = [{"name": f"tool_{i}", "description": "无关工具"} for i in range(30)]
        tools += [{"name": "web_crawl", "description": "抓取网页正文并提取为 Markdown"}]
        lines = m._tool_lines(tools, "请帮我抓取网页内容", max_tools=5)
        assert any("web_crawl" in ln for ln in lines)
        assert any("抓取网页正文" in ln for ln in lines)

    def test_degraded_reason_timeout_and_key(self):
        assert m._classify_degraded("timeout") == "timeout"
        assert m._classify_degraded("模型调用超时（>90 秒）") == "timeout"
        assert m._classify_degraded("未配置可用的模型 API Key") == "no_api_key"
        assert m._classify_degraded("模型返回内容不是可解析的 JSON") == "parse_failed"

        class _TimeoutCtx(self._Ctx):
            def ai_complete(self, messages, **kw):
                return {"ok": False, "text": "", "timed_out": True,
                        "error": "timeout", "truncated": True, "elapsed_ms": 90000}

        out = m.analyze(_TimeoutCtx(), {"requirement": SAMPLES["clear"]})
        assert out["degraded"] is True
        assert out["degraded_reason"] == "timeout"
        assert out["model"]["timed_out"] is True

    def test_health_selftest_and_base_adaptation(self):
        h = m.health(None, {})
        assert h["ok"] is True and h["plugin"] == "wish_master"
        assert h["version"] == m.PLUGIN_VERSION and "resume_action" in h["features"]
        manifest_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin.json")
        import json as _json
        man = _json.load(open(manifest_path, encoding="utf-8"))
        assert man["version"] == m.PLUGIN_VERSION
        assert man["selftest"]["action"] == "health"
        props = man["config_schema"]["properties"]
        assert "notify_on_done" in props
        # v1.4：详细度 / 澄清问题数设置已移除
        assert "detail_level" not in props and "ask_questions_max" not in props
        cap_params = man["contributes"]["capabilities"][0]["parameters"]["properties"]
        assert set(cap_params) == {"requirement", "context"}
        ui = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "index.html"),
                  encoding="utf-8").read()
        for token in ("whale.on", "job.progress", "job.done"):
            assert token in ui, token
        # UI 不再暴露三个设置控件，也不再向 analyze 传旧参数
        for removed in ('id="level"', 'id="qmax"', 'id="clarify"', "详细度", "澄清问题数", "需要澄清要点",
                        "detail_level", "max_questions", "LEVEL_NAMES"):
            assert removed not in ui, removed

    def test_async_job_declares_resume_and_notifies(self):
        ctx = self._Ctx(reply=self.GOOD)
        out = m.analyze(ctx, {"requirement": SAMPLES["clear"], "async": True,
                              "context": "补充背景", "detail_level": "standard"})
        assert out["ok"] is True and out["job_id"] == "job_test"
        job = ctx.started_job
        assert job.resume_action == "resume"
        assert ctx.notified and ctx.notified[0][0] == "许愿大师"
        assert "提示词已生成" in ctx.notified[0][1]

        ctx2 = self._Ctx(reply=self.GOOD)
        # 兼容旧任务账本：meta 里残留 detail_level / clarify / max_questions 也能正常恢复
        res = m.resume(ctx2, {"job_id": "job_old", "meta": {
            "requirement": SAMPLES["clear"], "context": "补充背景",
            "detail_level": "standard", "clarify": True, "max_questions": 3,
        }})
        assert res["ok"] is True and res["async"] is True
        assert res["resumed_from"] == "job_old"
        assert ctx2.started_job.result["ok"] is True
        assert m.resume(self._Ctx(), {"meta": {}})["ok"] is False
