"""上下文压缩与全局搜索域：滚动摘要、_compress_messages、_global_search

P1-1 迁出：原 api_server.py 第 4004-4313 行；api_server 端显式 re-export，
外部仍可经 api_server.<name> / api_server._Handler 访问。本模块内对 api_server 模块级
全局（路径、开关、日志器、其它 helper）一律经 `_s.<NAME>` 在调用期读取——测试
monkeypatch api_server.X 依然生效；区域内部互相引用的名保持本地。
"""
from __future__ import annotations

import api_server as _s


# 滚动摘要：按会话持久化（SUMMARIES_DIR），跨轮增量更新——避免每轮从头重算、且不丢更早结论。
_SUMMARY_MEM = {}
_SUMMARY_LOCK = _s.threading.Lock()


def _safe_summary_sid(sid):
    return _s.re.sub(r"[^0-9a-zA-Z_-]", "", str(sid or ""))[:64]


def _summary_path(sid):
    return _s.os.path.join(_s.SUMMARIES_DIR, f"{sid}.json")


def _load_rolling_summary(sid):
    """读取会话滚动摘要 {text, covered}；无 sid / 不存在 → None。"""
    sid = _s._safe_summary_sid(sid)
    if not sid:
        return None
    with _s._SUMMARY_LOCK:
        mem = _s._SUMMARY_MEM.get(sid)
    if mem:
        return mem
    try:
        p = _s._summary_path(sid)
        if _s.os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                d = _s.json.load(f)
            text = str(d.get("text") or "")
            if text:
                return {"text": text, "covered": int(d.get("covered") or 0),
                        "archive": str(d.get("archive") or "")}
    except Exception:
        _s.logger.exception("读取滚动摘要失败")
    return None


def _save_rolling_summary(sid, text, covered, privacy=False, archive=""):
    sid = _s._safe_summary_sid(sid)
    if not sid or not text:
        return
    rec = {"text": text, "covered": int(covered), "archive": str(archive or "")}
    with _s._SUMMARY_LOCK:
        _s._SUMMARY_MEM[sid] = rec
    if privacy:
        return  # 隐私模式只留内存，不落盘
    try:
        _s.os.makedirs(_s.SUMMARIES_DIR, exist_ok=True)
        from persistence import atomic_json_write
        atomic_json_write(_s._summary_path(sid), {
            "text": text, "covered": int(covered), "archive": str(archive or ""),
            "updated_at": _s.time.strftime("%Y-%m-%d %H:%M:%S"),
        }, compact=True)
    except Exception:
        _s.logger.exception("保存滚动摘要失败")


def _compress_messages(messages, cfg, client, session_id=None, pure_chat=False):
    """上下文压缩（v3.16.4：结构化摘要 + 最近原文 + 长结果外置 + 滚动更新）。

    - 触发：token > max_context_tokens 或 字符 > max_context_chars
    - 保留最后 min_kept_turns 轮**原文**；更早轮次交给 LLM 生成结构化状态
    - **原始诉求**（首条 user）永久保留（摘要之外再钉一条原文），摘要失败也不丢
    - 被压缩内容写 ARCHIVES_DIR（隐私模式不写），摘要附归档路径可回查
    - 滚动摘要按 session_id 持久化、增量更新（不重复摘要）
    - pure_chat=True（对话模式）用对话纪要提示词，任务模式用任务状态提示词
    返回 (new_messages, info_dict)。
    """
    summary_prompt = _s._DIALOG_SUMMARY_PROMPT if pure_chat else _s._SUMMARY_PROMPT
    max_tokens = int(cfg.get("max_context_tokens") or 400000)
    max_chars = int(cfg.get("max_context_chars") or 500000)
    kept_turns = max(3, int(cfg.get("min_kept_turns") or 8))
    tokens_total, chars_total = _s._context_size(messages)
    if tokens_total <= max_tokens and chars_total <= max_chars:
        return messages, None

    # 基础系统提示词固定保留：先摘出全部 system 消息（不参与轮次裁剪），
    # 否则 `[system, user1, ...]` 会让首轮恰好只含 system，压缩时被当旧轮丢弃
    # → 长会话丢失人格/语言/能力说明（压缩后 AI 变差的根因之一）。
    sys_msgs = [m for m in messages if m.get("role") == "system"]
    body_msgs = [m for m in messages if m.get("role") != "system"]

    # 按 user 消息切轮次（仅对非 system 消息）
    turns = []
    cur = []
    for m in body_msgs:
        if m.get("role") == "user" and cur:
            turns.append(cur)
            cur = []
        cur.append(m)
    if cur:
        turns.append(cur)
    total = len(turns)
    if total <= kept_turns:
        return messages, None  # 轮次不足，交给服务端（1M 窗口足够）

    removed_turns = turns[: total - kept_turns]
    kept_turns_list = turns[total - kept_turns:]
    # 原始任务永久保留：摘要之外再钉一条**原文**，即使摘要生成失败也不丢用户指令。
    pinned = []
    first_user = next((m for m in removed_turns[0] if m.get("role") == "user"), None)
    if first_user is not None:
        pinned = [{
            "role": "system",
            "content": "[原始任务·不可裁剪]\n" + str(first_user.get("content") or "")[:4000],
        }]
    kept = sys_msgs + pinned + [m for t in kept_turns_list for m in t]
    removed_msgs = [m for t in removed_turns for m in t]

    # ── 滚动摘要状态：已覆盖轮数不增时直接复用（无需重复归档 / 重复调 LLM）──
    privacy = bool(cfg.get("privacy_mode"))
    prev = _s._load_rolling_summary(session_id)
    reused = bool(prev and prev.get("text") and prev.get("covered", 0) >= len(removed_turns))

    # 归档被压缩内容（仅真正发生新压缩时归档，复用摘要不重复写盘）
    archived_path = ""
    if not reused and not privacy:
        try:
            _s.os.makedirs(_s.ARCHIVES_DIR, exist_ok=True)
            name = f"session_{_s.time.strftime('%Y%m%d_%H%M%S')}"
            archived_path = _s.os.path.join(_s.ARCHIVES_DIR, f"{name}.md")
            lines = [f"# 上下文压缩归档 {_s.time.strftime('%Y-%m-%d %H:%M')}", ""]
            for m in removed_msgs:
                role = m.get("role")
                content = str(m.get("content") or "")
                if not content:
                    continue
                lines.append(f"## {role}")
                lines.append(content)
                lines.append("")
            with open(archived_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        except Exception as e:
            import degrade
            degrade.degrade("api.compress.archive", e,
                            "被压缩的历史未能归档（原文已不在本会话，且无归档可回溯）")
            archived_path = ""

    # ── 结构化摘要：在「已有摘要」基础上增量合并新脱离上下文的轮次 ──
    summary_text = ""
    if reused:
        summary_text = prev["text"]
        archived_path = str(prev.get("archive") or "")  # 复用摘要时沿用上次归档路径
    else:
        if prev and prev.get("text") and prev.get("covered", 0) < len(removed_turns):
            newly_turns = removed_turns[prev["covered"]:]
        else:
            newly_turns = removed_turns
        try:
            payload = "\n".join(
                f"{m.get('role')}: {str(m.get('content') or '')[:4000]}"
                for m in [x for t in newly_turns for x in t] if m.get("content")
            )[:60000]
            parts = [summary_prompt]
            if prev and prev.get("text"):
                parts.append("### 已有摘要（在此基础上增量更新，保留仍有效的信息）\n" + prev["text"])
            if archived_path:
                parts.append(f"### 更早的完整历史归档（需要细节时可读取）\n{archived_path}")
            parts.append("### 本轮新脱离上下文的对话\n" + payload)
            summary_messages = [{"role": "user", "content": "\n\n".join(parts)}]
            summary_parts = []
            client.chat(
                summary_messages,
                thinking="none",
                tools_enabled=False,
                on_content=lambda t: summary_parts.append(t),
            )
            summary_text = "".join(summary_parts).strip()
        except Exception as e:
            _s.logger.exception("上下文摘要失败，回退硬裁剪")
            import degrade
            degrade.degrade("api.compress.summary", e,
                            "上下文摘要失败，已回退硬裁剪（历史细节可能丢失，影响长程一致性）",
                            critical=True)
            summary_text = ""

    if summary_text:
        tail = f"\n\n[更早的完整历史已归档：{archived_path}（需要细节时可 read_file）]" if archived_path else ""
        summary_msg = {"role": "system", "content": f"[历史对话摘要]\n{summary_text}{tail}"}
        # 插在最早保留消息之前（不破坏后续轮次顺序）
        # 找到第一个非 system 位置之后插入（base 提示词 / 原始任务 / 摘要依次在前）
        insert_at = 0
        while insert_at < len(kept) and kept[insert_at].get("role") == "system":
            insert_at += 1
        kept.insert(insert_at, summary_msg)
        mode = "summary"
        if not reused:
            _s._save_rolling_summary(session_id, summary_text, len(removed_turns),
                                  privacy=privacy, archive=archived_path)
    else:
        mode = "trim"

    info = {
        "removed_turns": len(removed_turns),
        "removed_msgs": len(removed_msgs),
        "archived_path": archived_path or "",
        "mode": mode,
        "tokens_before": tokens_total,
        "summary_reused": reused,
        "rolling": bool(session_id),
    }

    # ── 压缩后二次校验：若仍超限（单轮过大/摘要过大），做更激进的兜底 ──
    # ① 先试保留更少轮次；② 仍超则截断超长消息内容；③ 仍超则丢弃最老的保留轮。
    # 避免"压缩后仍超限 → 请求直接被服务端拒绝"导致整轮卡死。
    try:
        t_after, c_after = _s._context_size(kept)
        rounds = 0
        while (t_after > max_tokens or c_after > max_chars) and rounds < 4:
            # 丢一条最老的保留消息，但**保留全部前置 system**（基础提示词 / 原始任务 /
            # 结构化摘要都在前面，丢它们等于丢人格与任务指令）。
            drop_idx = next((i for i, m in enumerate(kept) if m.get("role") != "system"), -1)
            if drop_idx >= 0:
                kept = kept[:drop_idx] + kept[drop_idx + 1:]
            # 再截断超长单条（>6000 字符压到 6000）
            for idx, m in enumerate(kept):
                c = m.get("content")
                if isinstance(c, str) and len(c) > 6000:
                    kept[idx] = dict(m)
                    kept[idx]["content"] = c[:6000] + "\n…[超长已截断]"
            t_after, c_after = _s._context_size(kept)
            rounds += 1
        if t_after > max_tokens or c_after > max_chars:
            # 终极兜底：保留系统提示词 + 原始任务 + 最后 kept_turns 轮且每轮截断（极少发生）
            _tail = [dict(m) for m in body_msgs[-max(8, kept_turns):]]
            kept = [dict(m) for m in sys_msgs] + [dict(m) for m in pinned] + _tail
            for m in kept:
                if isinstance(m.get("content"), str) and len(m["content"]) > 6000:
                    m["content"] = m["content"][:6000] + "\n…[超长已截断]"
            info["mode"] = "trim"
            info["hard_trim"] = True
    except Exception as e:
        _s.logger.exception("压缩后二次校验失败（不影响主流程）")
        import degrade
        degrade.degrade("api.compress.recheck", e,
                        "压缩后二次校验失败，存在请求超限被服务端拒绝的风险", critical=True)

    return kept, info


def _global_search(query, filters=None):
    """全局搜索：跨全部会话文件匹配 content + reasoning_content（对齐原程序 search_all_sessions）。

    filters 可选：{tag, time_from, time_to, type}，其中 type 为 "message" | "artifact"。
    产物（artifact）搜索：匹配消息文本里的绝对文件路径（md/txt/png/...），便于跨会话找历史产物。
    """
    q = str(query or "").strip().lower()
    if not q or not _s.os.path.isdir(_s.SESSIONS_DIR):
        return {"results": []}
    filters = filters or {}
    ftype = (filters.get("type") or "message").lower()
    f_tag = str(filters.get("tag") or "").strip()
    ft_from = str(filters.get("time_from") or "").strip()
    ft_to = str(filters.get("time_to") or "").strip()
    # P2-1：SQLite FTS 快速路径（不带标签/时间过滤的纯消息检索）；镜像未配置/为空时回退 JSON 扫描
    if ftype == "message" and not (f_tag or ft_from or ft_to):
        try:
            import storage as _storage_mod
            _hits = _storage_mod.search_sessions(q, limit=300)
            if _hits is not None and (_hits or _storage_mod.sessions_count() > 0):
                out = [{
                    "session_id": h.get("session_id", ""),
                    "session_name": h.get("session_name") or "未命名会话",
                    "index": h.get("index", 0),
                    "role": h.get("role", ""),
                    "snippet": h.get("snippet", ""),
                    "time": h.get("time", ""),
                    "kind": "message",
                } for h in _hits]
                out.sort(key=lambda r: (r["session_name"], r["index"]))
                return {"results": out[:300]}
        except Exception:
            pass
    # 产物路径匹配：以产物扩展名结尾的绝对路径
    art_re = _s.re.compile(r"[A-Za-z]:[\\/][^\s\"“”“<>|,，;；。]*?[.](?:md|txt|json|csv|xlsx|docx|pptx|pdf|png|jpg|jpeg|html|htm|zip|py|log)\b", _s.re.I)
    results = []
    for fn in _s.os.listdir(_s.SESSIONS_DIR):
        if not fn.endswith(".json"):
            continue
        try:
            with open(_s.os.path.join(_s.SESSIONS_DIR, fn), encoding="utf-8") as f:
                d = _s.json.load(f)
        except Exception:
            continue
        sess_name = str(d.get("name") or "未命名会话")
        sess_tags = d.get("tags") or []
        sess_time = str(d.get("saved_at") or "")
        # 标签过滤
        if f_tag and f_tag not in [str(t) for t in sess_tags]:
            continue
        # 时间过滤（saved_at 形如 YYYY-MM-DDTHH:MM:SS）
        if (ft_from or ft_to) and sess_time:
            date_part = sess_time[:10]
            if ft_from and date_part < ft_from:
                continue
            if ft_to and date_part > ft_to:
                continue
        msgs = d.get("messages") or []
        for i, m in enumerate(msgs):
            content = str(m.get("content") or "")
            if ftype == "artifact":
                # 只在产物路径中检索
                for am in art_re.finditer(content):
                    path = am.group(0).rstrip("，。、,;；:()")
                    if q in path.lower():
                        results.append({
                            "session_id": str(d.get("id") or fn[:-5]),
                            "session_name": sess_name,
                            "index": i, "role": str(m.get("role") or ""),
                            "snippet": path, "time": str(m.get("time") or ""), "kind": "artifact", "path": path,
                        })
                continue
            joined = (content + " " + str(m.get("reasoning_content") or "")).lower()
            if q not in joined:
                continue
            idx = content.lower().find(q)
            if idx >= 0:
                start = max(0, idx - 20)
                end = min(len(content), idx + len(q) + 40)
                snippet = content[start:end]
            else:
                snippet = str(m.get("reasoning_content") or "")[:80]
            results.append({
                "session_id": str(d.get("id") or fn[:-5]),
                "session_name": sess_name,
                "index": i, "role": str(m.get("role") or ""),
                "snippet": snippet, "time": str(m.get("time") or ""), "kind": "message",
            })
    results.sort(key=lambda r: (r["session_name"], r["index"]))
    return {"results": results[:300]}

