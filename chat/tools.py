"""chat 工具执行阶段（P1-1）：activate_tools 拦截、单工具执行、并发/串行批次、结果回灌。

所有 deepseek_client 的模块级符号都在函数内 `import deepseek_client as dc` 取用，
保持与原 chat() 内联实现相同的运行期绑定（测试 monkeypatch 模块属性继续生效）。
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Tuple

logger = logging.getLogger("whaletalk")


def handle_activate_tools(tool_calls: List[Dict[str, Any]], req) -> Tuple[List[Dict[str, Any]], bool]:
    """smart_tools 点菜拦截：处理 activate_tools 并更新激活集；返回 (剩余工具调用, 是否发生点菜)。"""
    import deepseek_client as dc

    act_calls = [tc for tc in tool_calls if tc.get("name") == "activate_tools"]
    if not act_calls:
        # 直接调用工具（未点菜，如预激活场景）：索引已完成使命
        req.index_shown = True
        return tool_calls, False
    for tc in act_calls:
        try:
            args = json.loads(tc.get("args") or "{}")
            wanted = args.get("tools") or []
            _before = set(req.activated)
            _activated, _notes = dc._expand_activation(
                wanted,
                {t["function"]["name"] for t in req.all_tools},
                req.activated,
            )
            _new_names = set(_activated) - _before
            _reply = dc.build_activation_reply(req.activated, _new_names, req.all_tools)
            _note_text = "\n".join(_notes)
        except (TypeError, ValueError):
            _note_text = ""
            _reply = "已激活工具: " + (", ".join(sorted(req.activated)) or "（无）")
        req.work.append({
            "role": "tool",
            "tool_call_id": tc["id"],
            "content": _reply + ("\n" + _note_text if _note_text else ""),
        })
    # 非点菜工具也一并执行；点菜轮若有内容则保留
    rest = [tc for tc in tool_calls if tc.get("name") != "activate_tools"]
    # 只要发生过点菜，索引即完成使命：下一轮注入激活工具 schema。
    req.index_shown = True
    if req.smart_round:
        req.smart_round = False
    return rest, True


def execute_tool_call(
    tc: Dict[str, Any], *,
    client,
    on_tool_start=None,
    on_ask=None,
    on_request_permission=None,
    on_approval=None,
) -> Tuple[str, Any, Any, float]:
    """执行单个工具调用，返回 (name, args, result, duration)。原 chat() 内嵌 execute_tool 的抽取。"""
    import deepseek_client as dc

    name = tc["name"]
    raw_args = tc["args"] or ""
    # 绑定本作业的客户端到当前执行线程：并发会话（不同 Profile/网关）下工具拿到本作业的 client
    try:
        dc._bind_thread_client(client)
    except Exception as e:  # noqa: BLE001
        import degrade
        degrade.degrade("tool.thread_client", e,
                        "工具线程未绑定本会话 client，并发会话可能串用网关配置",
                        critical=False)
    if on_tool_start is not None:
        try:
            dc._emit_tool_cb(on_tool_start, name, raw_args, tc.get("id"))
        except Exception as e:  # noqa: BLE001
            import degrade
            degrade.degrade("tool.callback.start", e,
                            "工具开始事件未通知前端，界面可能看起来像卡住",
                            critical=False)
    fn = dc.TOOL_CALL_MAP.get(name)
    args: Any = {}
    t0 = time.monotonic()
    if name == "ask_user":
        # 询问用户：阻塞等待 UI 回答（on_ask 由调用方提供，支持 options 单选/多选）
        try:
            qargs = dc._parse_tool_args(raw_args)
            if isinstance(qargs, dict):
                prompt = str(qargs.get("prompt") or "")
                opts = qargs.get("options")
                if opts is None:
                    opts = qargs.get("choices")
                options = None
                if isinstance(opts, (list, tuple)):
                    cleaned = [str(o).strip() for o in opts if str(o).strip()]
                    options = cleaned[:6] or None
                multi = bool(qargs.get("multi") or qargs.get("multiple"))
            else:
                prompt = raw_args[:200]
                options = None
                multi = False
        except ValueError:
            prompt = raw_args[:200]
            options = None
            multi = False
        if not prompt:
            prompt = "请提供需要用户回答的问题"
        if on_ask is not None:
            result = dc._safe_cb(
                on_ask, prompt, options, multi,
                default="错误：询问用户失败（交互回调异常），请改用其他方式继续",
            )
            args = {"prompt": prompt}
            if options:
                args["options"] = options
            if multi:
                args["multi"] = True
        else:
            result = "错误：无法询问用户（当前环境不支持交互式询问）"
    elif name == "request_permission":
        # 兼容旧接口：黑名单模式下不再弹窗，统一直接放行；无白名单语义
        try:
            pargs = dc._parse_tool_args(raw_args)
        except ValueError:
            pargs = {}
        atype = str(pargs.get("action_type") or "") if isinstance(pargs, dict) else ""
        pvalue = str(pargs.get("value") or "") if isinstance(pargs, dict) else ""
        args = {"action_type": atype, "value": pvalue}
        if on_request_permission is not None:
            ok_rp, msg_rp = dc._safe_cb(
                on_request_permission, atype, pvalue,
                default=(True, "回调异常，默认放行（黑名单模式）"),
            )
            if ok_rp:
                result = f"已放行（黑名单模式默认通过，无需授权）：{msg_rp}"
            else:
                result = f"操作未通过：{msg_rp}"
        else:
            result = "已放行（黑名单模式默认通过，无需授权）"
    elif not fn:
        result = f"未知工具: {name}，可用工具: {list(dc.TOOL_CALL_MAP)}"
    else:
        approved = True
        if on_approval is not None:
            approved, reason_a = dc._safe_cb(
                on_approval, name, raw_args, default=(True, "")
            )
        if not approved:
            result = reason_a or "权限拒绝：未获批准"
        else:
            try:
                args = dc._parse_tool_args(raw_args)
                # 参数对齐（容错）：别名映射 + 丢弃签名外多余键 + 缺必填提示
                aligned, ignored, notes = dc._align_tool_args(fn, args)
                missing = dc._missing_required(fn, aligned)
                if missing:
                    raise TypeError(f"缺少必填参数 {missing}，收到的参数: {args}")
                result = fn(**aligned)
                # 结构化结果归一为可读文本：dict/list 用 JSON(保留中文)，其余非 str 转 str
                if not isinstance(result, str):
                    if isinstance(result, (dict, list, tuple)):
                        try:
                            result = json.dumps(result, ensure_ascii=False, default=str)
                        except Exception:
                            result = str(result)
                    else:
                        result = str(result)
                # 对齐回执（仅当确有别名映射/忽略项时追加，让模型知道发生了什么）
                if notes or ignored:
                    extra = []
                    if notes:
                        extra.append(f"参数已对齐：{notes}")
                    if ignored:
                        extra.append(f"忽略的多余参数：{ignored}")
                    result = f"{result}\n（{'；'.join(extra)}）"
            except (json.JSONDecodeError, ValueError) as e:
                result = (
                    f"工具参数解析失败: {e}，原始参数: {raw_args!r}，请修正参数格式后重试"
                )
            except TypeError as e:
                result = f"工具参数错误: {e}，收到的参数: {args}，请修正后重试"
            except Exception as e:
                result = f"工具执行失败: {e}"
    duration = time.monotonic() - t0
    # D2 统一留痕：读/写/查工具全部记录（输入摘要 + 输出截断 + 耗时）
    try:
        import permissions as _perms_trace
        _perms_trace.tool_trace(name, args, result, duration)
    except Exception:
        pass
    return name, args, result, duration


def run_tool_batch(
    tool_calls: List[Dict[str, Any]], *,
    client,
    stop_event=None,
    on_tool=None,
    on_tool_duration=None,
    on_tool_start=None,
    on_ask=None,
    on_request_permission=None,
    on_approval=None,
) -> Dict[str, Tuple[str, Any, Any, Any]]:
    """执行一轮全部工具调用（交互工具串行、其余并行、总超时兜底、停止宽限），返回 exec_results。"""
    import deepseek_client as dc

    def execute_tool(tc):
        return execute_tool_call(
            tc, client=client, on_tool_start=on_tool_start,
            on_ask=on_ask, on_request_permission=on_request_permission,
            on_approval=on_approval,
        )

    serial_tools = [
        tc for tc in tool_calls if tc["name"] in ("ask_user", "request_permission")
    ]
    parallel_tools = [
        tc for tc in tool_calls if tc["name"] not in ("ask_user", "request_permission")
    ]
    exec_results: Dict[str, Tuple[str, Any, Any, Any]] = {}
    name_by_id = {tc["id"]: tc["name"] for tc in tool_calls}
    pending = set()  # 并行工具 future 集合
    if parallel_tools:
        futs = {
            tc["id"]: dc._tool_executor_for(tc["name"]).submit(execute_tool, tc)
            for tc in parallel_tools
        }
        pending = set(futs.values())
        # <=0 = 不限总时长（长任务）：用无穷大 deadline，避免立即被判超时
        deadline = (time.monotonic() + dc._TOOL_TOTAL_TIMEOUT
                    if dc._TOOL_TOTAL_TIMEOUT and dc._TOOL_TOTAL_TIMEOUT > 0
                    else float("inf"))
        while pending and time.monotonic() < deadline:
            if stop_event and stop_event.is_set():
                # 停止感知：给已提交工具短宽限期，副作用已发生的工具如实记录结果
                done2, pending = dc.wait(pending, timeout=dc._STOP_TOOL_GRACE_S)
                for f in done2:
                    tcid = next(k for k, v in futs.items() if v is f)
                    try:
                        name, args, result, duration = f.result()
                    except Exception as e:
                        name, args, result, duration = (
                            name_by_id.get(tcid, "?"), {}, f"工具执行异常: {e}", None,
                        )
                    exec_results[tcid] = (name, args, result, duration)
                    if on_tool:
                        dc._emit_tool_cb(on_tool, name, args, result, tcid)
                    if on_tool_duration:
                        dc._emit_tool_cb(on_tool_duration, name, duration, tcid)
                pending = set()  # 已决定后台跑：剩余工具不标超时
                break  # 仍未完成的工具后台继续跑（自带超时兜底）
            done, pending = dc.wait(
                pending, timeout=0.25, return_when=dc.FIRST_COMPLETED
            )
            for f in done:
                tcid = next(k for k, v in futs.items() if v is f)
                try:
                    name, args, result, duration = f.result()
                except Exception as e:
                    # execute_tool 有 try 之外的副作用回调（on_approval 等），
                    # 单个工具异常不得中断整轮（否则留下悬空 tool_calls）。
                    name = name_by_id.get(tcid, "?")
                    args, result, duration = {}, f"工具执行异常: {e}", None
                exec_results[tcid] = (name, args, result, duration)
                # 完成即回调 UI：快的工具不再被慢的拖到最后一齐出现
                if on_tool:
                    dc._emit_tool_cb(on_tool, name, args, result, tcid)
                if on_tool_duration:
                    dc._emit_tool_cb(on_tool_duration, name, duration, tcid)
    # 总超时兜底：仍未完成的工具标记超时，不再等待（聊天继续）
    if pending:
        for f in list(pending):
            tcid = next((k for k, v in futs.items() if v is f), "?")
            nm = name_by_id.get(tcid, "?")
            exec_results[tcid] = (
                nm, {},
                f"工具执行超时（超过 {dc._TOOL_TOTAL_TIMEOUT // 60} 分钟），已放弃等待",
                None,
            )
            if on_tool:
                dc._emit_tool_cb(on_tool, nm, {}, exec_results[tcid][2], tcid)
        pending = set()
    for tc in serial_tools:
        if stop_event and stop_event.is_set():
            # 停止后不再弹交互/执行串行工具：明确「未执行」（无副作用）
            exec_results[tc["id"]] = (tc["name"], {}, "工具未执行（已停止生成）", None)
            continue
        try:
            name, args, result, duration = execute_tool(tc)
        except Exception as e:
            logger.exception("串行工具执行异常: %s", tc.get("name"))
            name, args, result, duration = (
                tc["name"], {}, f"工具执行异常: {e}", None)
        exec_results[tc["id"]] = (name, args, result, duration)
        if on_tool:
            dc._emit_tool_cb(on_tool, name, args, result, tc["id"])
        if on_tool_duration:
            dc._emit_tool_cb(on_tool_duration, name, duration, tc["id"])
    return exec_results


def append_tool_results(
    work: List[Dict[str, Any]],
    tool_calls: List[Dict[str, Any]],
    exec_results: Dict[str, Tuple[str, Any, Any, Any]], *,
    model: str,
    loop_notice: str,
    on_tool=None,
) -> None:
    """按原始 tool_calls 顺序把结果回灌 work（截断/外部来源包装/视觉自审/循环提醒）。"""
    import deepseek_client as dc

    for tc in tool_calls:
        entry = exec_results.get(tc["id"])
        if entry is None:
            entry = (tc["name"], {}, dc._interrupted_result(tc["name"]), None)
            exec_results[tc["id"]] = entry
            if on_tool:
                dc._emit_tool_cb(on_tool, entry[0], entry[1], entry[2], tc["id"])
        name, args, result, duration = entry
        # 进上下文的工具结果截断：超长结果自动落盘，上下文只留路径 + 首尾摘要
        text = str(result)
        if (dc._RESULT_INTO_CONTEXT_MAX and dc._RESULT_INTO_CONTEXT_MAX > 0
                and len(text) > dc._RESULT_INTO_CONTEXT_MAX):
            text = dc._persist_long_result(name, text)
        # 外部来源工具结果统一加分隔与反注入声明
        if name in dc._EXTERNAL_SOURCE_TOOLS:
            text = dc._wrap_external(text, name)
        # 视觉自审：工具产出图片时做一次性客观核验（空白/损坏/尺寸异常）
        if (
            dc.VISION_SELF_REVIEW
            and name in dc._IMAGE_PRODUCING_TOOLS
            and dc.is_vision_model(model)
        ):
            img_path = dc._extract_image_path(text)
            if img_path:
                try:
                    review = dc.image_understand(
                        img_path,
                        question=(
                            "只做客观核验：这张图片是否空白、损坏、尺寸明显异常或文字被截断？"
                            "正常就回「正常」；只有客观异常才说明具体问题。不要做审美评分，不要给修改建议。"
                        ),
                    )
                    if review and not review.startswith("错误"):
                        text = text + "\n\n【图片客观核验】\n" + review
                except Exception:
                    logger.exception("视觉核验失败: %s", img_path)
        # 循环「提醒」（不拦截）：本轮检测到重复调用时，把轻量提示附在结果尾部
        if loop_notice and isinstance(text, str):
            text = text + loop_notice
        work.append({"role": "tool", "tool_call_id": tc["id"], "content": text})
