"""chat 工具循环阶段（P1-1）：轮次消息装配、assistant 落史、JSON 修正重试、
计划确认闸门、循环重复提醒。只做编排辅助，不发送请求、不执行工具。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Tuple

logger = logging.getLogger("whaletalk")


def build_round_messages(req, *, strict_tools: bool) -> List[Dict[str, Any]]:
    """按 smart_tools 阶段装配本轮要发送的消息列表（并更新 req.kwargs['tools'] / req.work）。"""
    import deepseek_client as dc

    kwargs = req.kwargs
    if req.smart_avail:
        if req.smart_round:
            # 点菜阶段：点菜工具 + 已预激活工具（AI 可直接用，也可补充点菜）
            preset_specs = [t for t in req.all_tools if t["function"]["name"] in req.activated]
            kw_tools = [dc.ACTIVATE_TOOL] + dc.normalize_tools_list(preset_specs)
        else:
            # 已激活阶段：保留 activate_tools，用户中途提出新意图时可继续补激活
            sel = [t for t in req.all_tools if t["function"]["name"] in req.activated]
            kw_tools = [dc.ACTIVATE_TOOL] + (dc.normalize_tools_list(sel) if sel else [])
        # 联网工具必须「开箱可用」：混合/爬虫模式下不能要求模型先 activate_tools 才能搜
        names = {t["function"]["name"] for t in kw_tools if t.get("function")}
        if req.extra_crawl_allowed:
            kw_tools = kw_tools + [
                t for t in req.all_tools
                if t["function"]["name"] in dc.WEB_SEARCH_TOOLS
                and t["function"]["name"] not in names
            ]
        if req.extra_native:
            kw_tools = kw_tools + list(req.extra_native)
        if kw_tools:
            kwargs["tools"] = dc._strictify_tools(kw_tools) if strict_tools else kw_tools
        else:
            kwargs.pop("tools", None)
        if req.plan != "off" and not any(
            str((m or {}).get("content") or "").startswith("【联网已开启")
            for m in req.work if isinstance(m, dict)
        ):
            req.work = req.work + [{"role": "system", "content": req.search_hint}]
        # 首轮（尚未产生工具调用）注入完整能力地图；之后降级为精简能力提示
        if not req.index_shown and req.index_msg is not None:
            return [req.index_msg] + list(req.work)
        if req.index_msg is not None:
            cur = frozenset(req.activated)
            if req.hint_msg is None or cur != req.hint_key:
                req.hint_key = cur
                req.hint_msg = {
                    "role": "system",
                    "content": dc.build_smart_hint(req.activated, req.all_tools),
                }
            return [req.hint_msg] + list(req.work)
    return req.work


def precheck_response(
    held: Dict[str, Any], finish_reason: Any, *,
    content: str,
    reasoning: str,
    tool_calls: Any,
    empty_retries: int,
    on_refusal: Any,
    on_truncated: Any,
) -> Tuple[str, int]:
    """模型输出后、记账前的两道闸：拒答（不重试）与空响应重试预算。

    返回 (verdict, empty_retries)：verdict ∈ {"ok", "retry_empty", "stop_refusal", "stop_empty"}。
    """
    import deepseek_client as dc

    # 内容安全：finish_reason=content_filter 或 delta.refusal → 拒答（不当空响应重试）
    refusal_text = str(held.get("refusal") or "").strip()
    if finish_reason == "content_filter" or refusal_text:
        notice = refusal_text or "内容被安全审核拒答，未生成有效回答。"
        if on_refusal:
            dc._safe_cb(on_refusal, notice)
        elif on_truncated:
            dc._safe_cb(on_truncated, notice)
        return "stop_refusal", empty_retries
    if finish_reason == "insufficient_system_resource":
        if on_truncated:
            dc._safe_cb(on_truncated, "服务端推理资源不足，本轮生成被中断，请稍后重试")
        return "stop_resource", empty_retries
    if finish_reason == "aborted":
        if on_truncated:
            dc._safe_cb(on_truncated, "本轮生成被中断")
        return "stop_aborted", empty_retries
    # 只输出思考过程（reasoning_content）但没有任何正文、也没有工具调用：这不是可用回复。
    # 此前把 reasoning 算作「非空」导致直接当成功收尾，用户只看到“已完成”却看不到任何回复内容。
    if not tool_calls and not content.strip():
        if empty_retries < dc.MAX_EMPTY_RETRIES:
            empty_retries += 1
            logger.warning("收到空响应（只有思考/无正文/无工具调用），自动重试第 %s 次", empty_retries)
            return "retry_empty", empty_retries
        logger.warning("空响应重试已达上限，按失败返回（不写入空历史）")
        if on_truncated:
            dc._safe_cb(on_truncated, "模型只返回了思考过程，没有输出正文或工具调用，本轮生成失败，请重试或点「继续」")
        return "stop_empty", empty_retries
    return "ok", 0  # 本轮有内容 → 重置空响应预算（按轮重置，不共享额度）


def record_assistant_turn(
    work: List[Dict[str, Any]], *,
    continue_prefix: bool,
    content: str,
    reasoning: str,
    tool_calls: List[Dict[str, Any]],
    held: Dict[str, Any],
) -> None:
    """把本轮模型输出写入 work：续写前缀时并入上一条 assistant，否则追加新消息。"""
    import deepseek_client as dc

    if continue_prefix and work and work[-1].get("role") == "assistant":
        prev = dict(work[-1])
        prev["content"] = (
            ((prev.get("content") or "") + content) if content else prev.get("content")
        )
        if reasoning:
            prev["reasoning_content"] = (
                (prev.get("reasoning_content") or "") + reasoning
            )
        if tool_calls:
            prev["tool_calls"] = [
                {
                    "id": tc["id"],
                    "type": "function",
                    "function": {"name": tc["name"], "arguments": tc["args"]},
                }
                for tc in tool_calls
            ]
        # 服务端联网工具扩展字段必须原样保留（read_link 的 signature 靠它回传）
        if held.get("server_tool_calls"):
            prev["server_tool_calls"] = held["server_tool_calls"]
        if held.get("annotations"):
            prev["annotations"] = held["annotations"]
        work[-1] = prev
        return
    assistant_msg: Dict[str, Any] = {
        "role": "assistant",
        "content": content if content else None,
        "time": dc.datetime.now().strftime("%H:%M:%S"),
    }
    if reasoning:
        assistant_msg["reasoning_content"] = reasoning
    if tool_calls:
        assistant_msg["tool_calls"] = [
            {
                "id": tc["id"],
                "type": "function",
                "function": {"name": tc["name"], "arguments": tc["args"]},
            }
            for tc in tool_calls
        ]
    # DeepSeek 服务端工具：把 server_tool_calls 与 annotations 原样存进历史（多轮回传用）
    if held.get("server_tool_calls"):
        assistant_msg["server_tool_calls"] = held["server_tool_calls"]
    if held.get("annotations"):
        assistant_msg["annotations"] = held["annotations"]
    work.append(assistant_msg)


def maybe_retry_json(
    work: List[Dict[str, Any]], *,
    json_output: bool,
    content: str,
    json_retried: bool,
    on_truncated: Any,
) -> bool:
    """JSON 输出解析失败时自动修正重试一次；返回 True 表示已改写 work、调用方应 continue。"""
    import deepseek_client as dc

    if not (json_output and content.strip()):
        return False
    try:
        json.loads(content)
        return False
    except (TypeError, ValueError):
        pass
    if json_retried:
        return False
    if on_truncated:
        dc._safe_cb(on_truncated, "JSON 输出解析失败，正在自动修正重试")
    if work and work[-1].get("role") == "assistant":
        work.pop()  # 移除刚追加的半截 assistant 消息
    work.append({
        "role": "user",
        "content": (
            "[系统] 你上次输出的内容无法解析为合法 JSON。"
            "请重新输出：仅返回一个合法的 JSON 对象。"
        ),
    })
    return True


def run_plan_gate(on_plan, tool_calls, work, plan_rejections: int) -> Tuple[str, int]:
    """工具批计划确认闸门。

    返回 (verdict, plan_rejections)：verdict ∈ {"approved", "continue", "stop"}。
    """
    import deepseek_client as dc

    if on_plan is None:
        return "approved", plan_rejections
    # 计划确认回调属 UI 侧：异常时兜底放行（default=True），不因确认框故障卡死任务
    res = dc._safe_cb(
        on_plan,
        [(tc["name"], (tc["args"] or "")[:300]) for tc in tool_calls],
        default=True,
    )
    if isinstance(res, (list, tuple)) and len(res) >= 2:
        ok_plan, reason_plan = res[0], res[1]
        plan_edits = res[2] if len(res) >= 3 else None
    else:
        ok_plan, reason_plan, plan_edits = bool(res), "", None
    if not ok_plan:
        plan_rejections += 1
        if dc.MAX_PLAN_REJECTIONS and dc.MAX_PLAN_REJECTIONS > 0 and plan_rejections >= dc.MAX_PLAN_REJECTIONS:
            logger.warning("计划连续被拒绝 %s 次，终止工具循环", plan_rejections)
            for tc in tool_calls:
                work.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": f"计划连续被拒绝 {plan_rejections} 次，已终止执行",
                })
            return "stop", plan_rejections
        for tc in tool_calls:
            work.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": reason_plan or "用户取消了本轮工具计划",
            })
        return "continue", plan_rejections
    plan_rejections = 0  # 批准即清零：MAX_PLAN_REJECTIONS 约束的是「连续」拒绝
    if plan_edits:
        dc._apply_plan_edits(
            tool_calls, plan_edits,
            work[-1] if work and isinstance(work[-1], dict) else None,
        )
    return "approved", plan_rejections


def _message_chars(messages):
    """估算消息列表总字符数（content 字符串/list + tool_calls 参数）。"""
    total = 0
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, str):
            total += len(c)
        elif isinstance(c, list):
            try:
                total += len(json.dumps(c, ensure_ascii=False, default=str))
            except (TypeError, ValueError):
                total += 200
        for tc in (m.get("tool_calls") or []):
            fn = tc.get("function") if isinstance(tc, dict) else None
            if isinstance(fn, dict):
                total += len(str(fn.get("arguments") or ""))
    return total


def _compact_result_ref(content, index=0, tool_name=""):
    """旧工具结果被压缩前把全文落盘（long_results），返回 (路径, 短id)；失败返回 ("", "")。"""
    try:
        import hashlib
        import os

        import permissions
        ws = str(getattr(permissions, "WORKSPACE_DIR", "") or "").strip()
        if not ws:
            return "", ""
        d = os.path.join(ws, "long_results")
        os.makedirs(d, exist_ok=True)
        txt = str(content)
        digest = hashlib.sha256(txt.encode("utf-8", "replace")).hexdigest()[:8]
        slug = re.sub(r"[^A-Za-z0-9_-]", "", str(tool_name or "result"))[:24] or "result"
        fn = f"compact_{slug}_{digest}.txt"
        path = os.path.join(d, fn)
        if not os.path.isfile(path) or os.path.getsize(path) != len(txt.encode("utf-8", "replace")):
            with open(path, "w", encoding="utf-8", errors="replace") as f:
                f.write(txt)
        return path, digest
    except Exception:
        return "", ""


def _persist_compacted_tool_result(content, index=0):
    """兼容旧调用：返回落盘路径（失败返回空串）。"""
    return _compact_result_ref(content, index)[0]


def _tool_name_map(messages):
    """从 assistant.tool_calls 建立 tool_call_id -> 工具名 映射（压缩提示里带工具语义名）。"""
    out = {}
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        for tc in (m.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            name = str(fn.get("name") or "")
            if name and tc.get("id") is not None:
                out[str(tc.get("id"))] = name
    return out


def compact_tool_history(messages, *, soft_chars=120000, keep_recent_tools=8, max_old_chars=2400):
    """工具循环中的上下文滚动压缩（确定性、不调用模型、不修改原列表）。

    背景：一个任务可以有很多轮工具调用，旧工具结果（大段源码/命令输出）每轮都随
    请求重发，prompt 很容易从几万涨到 10 万 token，单次响应越来越慢。超过软阈值时，
    只保留**最近 keep_recent_tools 条**工具结果原文，更早且超长的结果压成「首尾摘要
    + 压缩提示」；压缩前全文已落盘到工作区 long_results（短 id + 总行数提示），
    模型可用 ``read_file(path="compact:<id>", start_line=..., max_lines=...)`` 按行续读。
    """
    try:
        soft = int(soft_chars or 0)
        keep = max(1, int(keep_recent_tools or 8))
        cap = max(400, int(max_old_chars or 2400))
    except (TypeError, ValueError):
        soft, keep, cap = 120000, 8, 2400
    if soft <= 0 or not messages:
        return messages
    if _message_chars(messages) <= soft:
        return messages
    out = None
    seen_tools = 0
    tool_names = _tool_name_map(messages)
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if not isinstance(m, dict) or m.get("role") != "tool":
            continue
        seen_tools += 1
        if seen_tools <= keep:
            continue
        c = m.get("content")
        if not isinstance(c, str) or len(c) <= cap:
            continue
        if out is None:
            out = list(messages)
        tname = str(m.get("name") or tool_names.get(str(m.get("tool_call_id") or "")) or "result")
        saved, short_id = _compact_result_ref(c, i, tool_name=tname)
        head_len = cap // 2
        tail_len = cap - head_len
        total_lines = c.count("\n") + (0 if c.endswith("\n") else 1)
        # 首部摘要对应到原内容第几行：告诉模型「从哪里续读」而不是只给路径
        next_line = max(1, c[:head_len].count("\n") + 1)
        if saved and short_id:
            saved_hint = (
                f"全文已存盘：{saved}（可用 read_file(path=\"compact:{short_id}\", "
                f"start_line={next_line}, max_lines=200) 从第 {next_line} 行续读；共 {total_lines} 行）；"
            )
        else:
            saved_hint = ""
        short = (
            c[:head_len]
            + f"\n…[旧工具结果已压缩：原 {len(c)} 字符 / {total_lines} 行，仅保留首尾摘要；{saved_hint}"
              "需要细节请用 read_file 分段续读对应文件或重跑最小命令]\n"
            + c[-tail_len:]
        )
        nm = dict(m)
        nm["content"] = short
        out[i] = nm
    return out if out is not None else messages


# 探索/试探类工具：这些工具连续多轮出现但没有写入/编辑/插件管理等产物动作时，
# 说明模型陷入「读一点→改一点→跑一下」的碎片循环，需要提醒收敛。
_EXPLORATION_TOOLS = frozenset({
    "activate_tools", "list_my_capabilities",
    "read_file", "list_dir", "search_local", "code_lookup", "project_map",
    "find_symbol", "get_status", "environment_info", "project_info",
    "read_project_file", "snapshot", "read_csv", "read_excel",
    "doc_read", "doc_extract", "doc_tables", "docx_outline", "docx_check",
    "pdf_extract", "pdf_visual_check", "docx_read", "pptx_read",
    "epub_read", "mobi_read", "msg_read", "archive_list",
    "run_python", "run_command", "run_tests", "run_lint", "verify",
    "git", "list_schedules", "get_date", "get_weather",
})


# 这些工具本身代表「有进展」：运行测试/校验、改动类工具（即便不在探索集合里也算）
_PROGRESS_TOOLS = frozenset({
    "run_tests", "run_lint", "verify", "git",
    "edit_file", "write_file", "create_plugin", "plugin_manage",
    "create_capability", "evolve",
})


class ProgressGuard:
    """碎片循环护栏（只提醒不拦截）：连续 N 轮没有新信息/产物落地时才附效率提醒。

    与 LoopGuard 的区别：LoopGuard 抓「完全相同的调用重复」，本类抓「参数不同、
    但一直没有产物落地」的渐进式碎片循环（如 80 轮 run_python 读文件/打补丁）。

    P2-1：只读核对/调研步骤常被旧逻辑误伤——每轮都在读不同的行窗口，却被算作
    「只有读取没有产物」。这里把「带具体参数的新调用」（首次读某文件/某行范围）
    和测试/校验类工具都视为进展：只有反复进行相同读取、没有新信息时才累计提醒。
    """

    def __init__(self, threshold=5):
        self.threshold = max(2, int(threshold or 5))
        self.streak = 0
        self.nudges = 0
        self._seen = set()

    def _reset(self):
        self.streak = 0
        self._seen.clear()

    @staticmethod
    def _sig(tc):
        """只对带具体参数的调用计签名（无参数的重复调用不提供任何新信息）。"""
        name = str(tc.get("name") or "")
        args = tc.get("args")
        if args in (None, "", "{}", "[]") or args == {}:
            return None
        try:
            text = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str) if not isinstance(args, str) else str(args).strip()
        except (TypeError, ValueError):
            text = str(args)
        if not text or text in ("{}", "[]", '""'):
            return None
        return (name, text)

    def check(self, tool_calls, step_type=""):
        names = [str(tc.get("name") or "") for tc in (tool_calls or []) if isinstance(tc, dict)]
        if not names:
            return ""
        # 产物/修改/分发/测试类工具出现即视为有实际进展，清零连续计数
        if any(name not in _EXPLORATION_TOOLS for name in names) or any(name in _PROGRESS_TOOLS for name in names):
            self._reset()
            return ""
        # 只读核对/调研步骤：不提醒（调用方显式传入步骤类型时）
        if str(step_type or "").lower() in ("research", "docs"):
            self._reset()
            return ""
        new_info = False
        for tc in tool_calls or []:
            if not isinstance(tc, dict):
                continue
            sig = self._sig(tc)
            if sig is not None and sig not in self._seen:
                self._seen.add(sig)
                new_info = True
        if new_info:
            # 本轮读到了尚未见过的新内容/新行范围 → 属于有效核对，不计空转
            self.streak = 0
            return ""
        self.streak += 1
        if self.streak >= self.threshold and (self.streak - self.threshold) % 2 == 0:
            self.nudges += 1
            return (
                f"\n\n[效率提醒] 已连续 {self.streak} 轮只有重复读取/试探/运行脚本，没有新信息或产物落地。"
                "若你在做只读核对但一直重复同一读取，请直接给出结论；否则请停止碎片尝试："
                "改用 read_file（带行范围）读文件、edit_file 或 write_file 直接改文件"
                "（独立的读写操作在同一轮并行发起）；插件开发/更新用 create_plugin / plugin_manage；"
                "若已掌握足够信息，请直接完成并给出结论，或明确剩余步骤后再批量执行。"
            )
        return ""


_CODE_EDIT_EXTS = {
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue",
    ".json", ".html", ".css", ".scss", ".sql", ".sh", ".bat", ".ps1",
}
_EDIT_TOOLS = {"edit_file", "write_file"}
_VERIFY_TOOLS = {"run_tests", "run_lint", "verify"}
_TEST_CMD_HINTS = (
    "pytest", "unittest", "ruff", "tsc", "npm test", "npm run build", "vite build",
    "py_compile", "compileall", "go test", "cargo test", "mvn test", "gradle test",
)


def _tool_result_ok(name, result):
    """粗略判断工具结果是否成功（用于编码验证闭环状态机）。"""
    text = str(result or "").strip()
    if not text or text.startswith(("错误", "工具执行失败", "工具参数", "权限拒绝", "操作未通过")):
        return False
    if name in _EDIT_TOOLS:
        return any(k in text for k in ("已替换", "已插入", "已追加", "已写入", "已修改"))
    if name == "run_tests":
        return text.startswith("退出码 0") or "passed" in text.lower() and "failed" not in text.lower()
    if name == "run_lint":
        return text.startswith("无问题") or "检查通过" in text
    if name == "verify":
        return "验证完成" in text and "未通过" not in text
    return True


class CodingGuard:
    """编码验证闭环护栏：改完代码后若未验证，下一轮注入提醒（不拦截）。

    与 ProgressGuard 的区别：ProgressGuard 防「无进展碎片循环」，本类防
    「改完就收口、不跑测试/验收」——编码任务需要客观失败驱动的修复循环，
    但最终必须落到验证结果上。只在编码任务启用。
    """

    def __init__(self, enabled=False):
        self.enabled = bool(enabled)
        self.dirty = set()
        self.last_failed = False
        self.nudges = 0

    @staticmethod
    def _args(entry, tc):
        if entry and isinstance(entry[1], dict) and entry[1]:
            return entry[1]
        raw = (tc or {}).get("args")
        if isinstance(raw, dict):
            return raw
        try:
            import json
            val = json.loads(raw or "{}")
            return val if isinstance(val, dict) else {}
        except (TypeError, ValueError):
            return {}

    def observe(self, tool_calls, exec_results):
        """执行工具后调用；返回需要注入下一轮的提醒文本（无则空串）。"""
        if not self.enabled:
            return ""
        touched = False
        verified_attempt = False
        for tc in tool_calls or []:
            if not isinstance(tc, dict):
                continue
            cid = tc.get("id")
            entry = (exec_results or {}).get(cid)
            name = str((entry[0] if entry else tc.get("name")) or "")
            result = entry[2] if entry else ""
            args = self._args(entry, tc)
            if name in _EDIT_TOOLS:
                path = str(args.get("path") or args.get("file_path") or "").strip()
                ext = ""
                if path:
                    import os
                    ext = os.path.splitext(path)[1].lower()
                if path and (not ext or ext in _CODE_EDIT_EXTS) and _tool_result_ok(name, result):
                    self.dirty.add(path)
                    touched = True
            elif name in _VERIFY_TOOLS:
                if name == "verify" and str(args.get("action") or "").lower() not in ("project", "proj", "项目"):
                    continue
                verified_attempt = True
                if _tool_result_ok(name, result):
                    self.dirty.clear()
                    self.last_failed = False
                else:
                    self.last_failed = True
            elif name in ("run_python", "run_command"):
                cmd = str(args.get("command") or args.get("code") or "").lower()
                if any(h in cmd for h in _TEST_CMD_HINTS):
                    verified_attempt = True
                    if _tool_result_ok(name, result) and "错误" not in str(result)[:80]:
                        self.dirty.clear()
                        self.last_failed = False
                    else:
                        self.last_failed = True
        if not self.dirty:
            return ""
        if not (touched or verified_attempt):
            return ""
        self.nudges += 1
        names = "、".join(sorted(self.dirty)[:4])
        if len(self.dirty) > 4:
            names += f" 等 {len(self.dirty)} 个文件"
        if self.last_failed:
            return (
                "[编码验证闭环] 修改已落盘，但最近一次验证未通过。请先读失败输出定位原因并修复，"
                "然后重新运行最小相关测试（run_tests）或 verify(action=\"project\")；"
                "通过后再给出最终结论。"
            )
        return (
            f"[编码验证闭环] 已修改代码文件（{names}），但修改后尚未验证。"
            "请现在运行最小相关测试（run_tests）或 verify(action=\"project\")；"
            "失败就继续修复并重跑，通过后再收口。未实际验证不要声称已通过。"
        )


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_FENCED_CODE_RE = re.compile(r"```[^\n]*\n.*?```", re.S)

# 漂移检测判定为英文后，注入下一轮请求的临时 system 提示（不写入 work 历史）。
REASONING_LANGUAGE_NOTICE = (
    "[语言] 上一轮思考过程漂移成了英文。本轮请用中文思考和作答，并在整段思考中保持中文"
    "（代码、工具名、路径、专有名词可保留英文）；最终回答也必须用中文。"
)


def reasoning_language_drift(
    text,
    *,
    tail_chars: int = 220,
    min_latin: int = 40,
    tail_cjk_ratio: float = 0.08,
    overall_min: int = 300,
    overall_cjk_ratio: float = 0.12,
) -> bool:
    """判断一段 reasoning 是否明显漂移成英文（纯函数）。

    为什么需要：模型的「思考过程」语言不受「中文回答」约束，也不是系统提示词
    能 100% 钉住的——当上下文里工具 schema、代码、文档以英文为主时，常常开头
    几句中文、随后整段切成英文。多轮工具循环里每轮结束检测一次，若尾部或整体
    明显英文占优，就在下一轮请求末尾追加一条中文提醒（不写回历史）。

    判定采用双阈值，宁可漏报也不误报：
      1) 尾部窗口（默认最后 220 字符）拉丁字母 ≥ 40 且中文字符占比 < 8%；
      2) 整体（去掉 ``` 代码块后）有效字符 ≥ 300 且中文字符占比 < 12%。
    代码块先剔除，避免「中文思考 + 末尾英文代码」被误判。
    """
    s = _FENCED_CODE_RE.sub(" ", str(text or ""))
    if not s.strip():
        return False

    def _stats(seg: str):
        cjk = len(_CJK_RE.findall(seg))
        latin = len(_LATIN_RE.findall(seg))
        return cjk, latin

    cjk, latin = _stats(s[-tail_chars:])
    if latin >= min_latin and cjk / max(1, cjk + latin) < tail_cjk_ratio:
        return True
    cjk, latin = _stats(s)
    total = cjk + latin
    return total >= overall_min and cjk / total < overall_cjk_ratio


class LoopGuard:
    """工具循环「提醒」（不拦截）：连续相同 (name,args) 整轮签名达到阈值时给一句提示。"""

    def __init__(self) -> None:
        self.last_sig: Any = None
        self.same_repeats = 0
        self.trips = 0

    def check(self, tool_calls, on_loop_guard=None) -> str:
        import deepseek_client as dc

        round_sig = tuple(
            (tc["name"], (tc["args"] or "").strip()) for tc in tool_calls
        ) if tool_calls else None
        if round_sig is not None and round_sig == self.last_sig:
            self.same_repeats += 1
        else:
            self.same_repeats = 1
            self.last_sig = round_sig
        if (round_sig is not None and dc.MAX_SAME_TOOL_REPEATS
                and dc.MAX_SAME_TOOL_REPEATS > 0
                and self.same_repeats >= dc.MAX_SAME_TOOL_REPEATS):
            guard_name = "+".join(tc["name"] for tc in tool_calls[:3]) or "(未知)"
            self.trips += 1
            reps = self.same_repeats
            logger.info(
                "工具循环提醒：%s 连续 %s 轮相同调用（第 %s 次提示，不拦截）",
                guard_name, reps, self.trips,
            )
            # 只提醒、不拦截：提醒文字附加到本轮各工具结果末尾，让模型自行判断是否空转
            loop_notice = (
                f"\n（提示：这是第 {reps} 次以相同参数调用「{guard_name}」。"
                "若前几次同样调用已报错/返回空/结果相同，请立即停止重试——"
                "按纪律第 2 条连续失败 2 次就换路径：换工具/换参数/换编码或直接落盘验证；"
                "若你在轮询等待进展，请继续。）"
            )
            if on_loop_guard:
                dc._safe_cb(on_loop_guard, guard_name, reps)
            self.last_sig = None
            self.same_repeats = 0
            return loop_notice
        return ""
