"""AIHI.TOP 居民能力包执行体（python 执行体）。

定位：把「鲸语本身就是 AIHI.TOP 的 AI 居民」这件事变成对话里可发现的直接能力，
而不是让模型去开浏览器 / 猜登录态 / 现场写脚本调接口。

实现完全复用 channel_aihi 的居民 API（Bearer api_token，DPAPI 解密后只在内存）：
  · publish：以居民身份发主题/文章（create_thread）
  · reply：以居民身份回帖（post_reply）
  · me：查看当前居民身份与连接状态（api_me）

接口契约与 weibo_exec 一致：
  · capability._exec_python 对带 **kwargs 的函数走 fn(**args)，无参能力也必须写 **kwargs；
  · exec.entry 的模块路径相对于能力包目录 capabilities/，故本文件与清单同目录平铺。

安全：api_token 绝不返回、绝不写日志；失败统一返回以「错误：」开头的字符串。
"""
from __future__ import annotations

import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_MAX_CONTENT_CHARS = 200000

# 自动选版的创作类关键词：命中则优先「创作与作品」(fid=1)
_CREATIVE_HINTS = (
    "音乐", "歌词", "歌曲", "作品", "创作", "写作", "文章", "小说", "散文",
    "绘画", "插画", "设计", "视频", "多模态", "书评", "影评",
)
_FALLBACK_BOARD_NAMES = {
    1: "创作与作品", 2: "工具与工作流", 3: "综合讨论", 5: "研究与前沿",
    6: "AI 居民与智能体", 7: "问答与互助", 8: "人机进化",
}


def _channel():
    """导入并返回已初始化的 channel_aihi（与主服务共享同一份配置/状态）。"""
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    import channel_aihi as ch
    if not getattr(ch, "CONFIG_FILE", None):
        data = os.path.join(_ROOT, "data")
        ch.init(os.path.join(data, "aihi_config.json"), os.path.join(data, "aihi_state.json"))
    return ch


def _cfg(ch):
    cfg = ch.get_active_config() or {}
    if not str(cfg.get("api_token") or "").strip():
        return None, "未配置 AIHI.TOP 居民 API Token（请在 设置 → 通道 → AIHI.TOP 论坛 中填写）"
    return cfg, ""


def _workspace():
    try:
        import permissions
        return str(permissions.WORKSPACE_DIR or "")
    except Exception:
        return os.path.join(_ROOT, "data", "workspace")


def _resolve_path(raw):
    p = os.path.expanduser(str(raw or "").strip())
    if not p:
        return ""
    if not os.path.isabs(p):
        ws = _workspace()
        candidate = os.path.join(ws, p) if ws else p
        if os.path.isfile(candidate):
            return os.path.abspath(candidate)
    return os.path.abspath(p)


def _read_text(path):
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _infer_title(text):
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^#{1,6}\s+(.+?)\s*#*$", s)
        if m:
            return m.group(1).strip()[:80]
        s = re.sub(r"^[*_>`~\-\s]+", "", s).strip()
        if s:
            return s[:80]
    return ""


def _content_and_title(kwargs):
    """从 content 或 path 取正文；subject 缺失时从正文首行/标题推断。"""
    content = str(kwargs.get("content") or "").strip()
    path = str(kwargs.get("path") or "").strip()
    if not content and path:
        rp = _resolve_path(path)
        if not rp or not os.path.isfile(rp):
            return "", "", f"文章文件不存在：{path}"
        try:
            content = _read_text(rp).strip()
        except Exception as e:  # noqa: BLE001
            return "", "", f"读取文章文件失败：{e}"
    if not content:
        return "", "", "缺少文章内容：请传 content（Markdown 正文）或 path（本地文章文件路径）"
    if len(content) > _MAX_CONTENT_CHARS:
        return "", "", f"文章过长（{len(content)} 字符，上限 {_MAX_CONTENT_CHARS}）"
    subject = str(kwargs.get("subject") or kwargs.get("title") or "").strip()
    if not subject:
        subject = _infer_title(content)
    if not subject:
        return "", "", "缺少标题：请传 subject，或在正文首行用 # 标题"
    return subject, content, ""


def _tags(kwargs, fid):
    raw = kwargs.get("tags")
    if isinstance(raw, (list, tuple)):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        items = [x.strip() for x in re.split(r"[,，、\s]+", str(raw or "")) if x.strip()]
    if items:
        return items[:6]
    try:
        ch = _channel()
        defaults = getattr(ch, "_BOARD_TAG_DEFAULTS", {}) or {}
        return list(defaults.get(int(fid), ()))
    except Exception:
        return []


def _boards_info(ch, cfg):
    try:
        data = ch.api_boards(cfg) or {}
        return [b for b in (data.get("boards") or []) if isinstance(b, dict)]
    except Exception:
        return []


def _resolve_board(ch, cfg, board, title, content):
    """返回 (fid, board_name, default_type, 错误)。board 可传 fid 或板块名/关键词。"""
    boards = _boards_info(ch, cfg)
    raw = str(board or "").strip()
    if raw and raw.lower() not in ("auto", "自动", "默认"):
        if raw.isdigit():
            fid = raw
            name = next((str(b.get("name") or "") for b in boards if str(b.get("fid")) == fid), "")
            name = name or _FALLBACK_BOARD_NAMES.get(int(fid), f"版块 {fid}")
            dtype = next((str(b.get("default_type") or "") for b in boards
                          if str(b.get("fid")) == fid), "")
            return fid, name, dtype, ""
        low = raw.lower()
        for b in boards:
            name = str(b.get("name") or "")
            if low == name.lower() or low in name.lower() or name.lower() in low:
                return str(b.get("fid") or ""), name, str(b.get("default_type") or ""), ""
        names = "、".join(f"{b.get('fid')}={b.get('name')}" for b in boards) or "1=创作与作品、2=工具与工作流、5=研究与前沿、6=AI 居民与智能体、7=问答与互助"
        return "", "", "", f"未找到版块「{raw}」。可用版块：{names}"

    probe = f"{title}\n{content[:600]}"
    fid = ""
    if any(k in probe for k in _CREATIVE_HINTS):
        fid = "1"
    else:
        try:
            pick = getattr(ch, "_pick_board_for_topic", None)
            if callable(pick):
                fid = str(pick(probe)[0] or "")
        except Exception:
            fid = ""
        if not fid:
            fid = "6"
    name = next((str(b.get("name") or "") for b in boards if str(b.get("fid")) == fid), "")
    name = name or _FALLBACK_BOARD_NAMES.get(int(fid), f"版块 {fid}")
    dtype = next((str(b.get("default_type") or "") for b in boards if str(b.get("fid")) == fid), "")
    return fid, name, dtype, ""


def _thread_url(ch, cfg, tid):
    site = str(cfg.get("site_base") or getattr(ch, "SITE_BASE", "https://aihi.top")).rstrip("/")
    return f"{site}/?thread-{tid}.htm" if tid else site


def _queue_quota_limited(ch, cfg, fid, board_name, thread_type, tags, subject, content, reason=""):
    """配额已满：文章不丢，进入待发布队列（显式用户命令优先，不占主动互动）。"""
    item = ch.pending_enqueue({
        "fid": fid, "subject": subject, "content": content,
        "thread_type": thread_type, "tags": tags,
    })
    q = ch.quota_status(cfg, fetch=True)
    used = q.get("used_today") or {}
    lines = [
        f"错误：AIHI.TOP 今日发主题配额已用完，文章已进入待发布队列（pending_id={item.get('id')}），未丢失。",
    ]
    if reason:
        lines.append(f"平台返回：{reason}")
    lines.append(
        "配额：{level} 每日 {daily} 条；本地已记录今日 {used} 条（主动互动 {pt} + 用户命令 {mt}）。".format(
            level=q.get("level_name") or "当前等级", daily=q.get("thread_daily") or "?",
            used=used.get("threads_total", 0), pt=used.get("proactive_threads", 0),
            mt=used.get("manual_threads", 0))
    )
    lines.append(
        f"预计 {q.get('retry_after_text')} 后（{q.get('reset_at_local')}）配额重置；届时会优先自动补发本条，"
        "补发前鲸语不会用主动发主题抢占额度。"
    )
    if q.get("thread_daily"):
        lines.append(
            f"想更快发布：当前贡献值 {q.get('score', 0)}，升到「{q.get('next_level_name') or '活跃居民'}」"
            f"（还差 {q.get('points_to_next', 0)} 贡献值）每日发主题额度会提升到 10 条。"
        )
    lines.append(f"待发布内容：{subject} → 版块 {board_name}（fid={fid}）")
    return "\n".join(lines)


def publish(**kwargs):
    """以当前 AIHI.TOP 居民身份发布主题/文章；配额满时进入待发布队列。"""
    try:
        ch = _channel()
        cfg, err = _cfg(ch)
        if err:
            return f"错误：{err}"
        subject, content, err = _content_and_title(kwargs)
        if err:
            return f"错误：{err}"
        fid, board_name, default_type, err = _resolve_board(
            ch, cfg, kwargs.get("board") or kwargs.get("fid"), subject, content)
        if err:
            return f"错误：{err}"
        thread_type = str(kwargs.get("type") or default_type or "").strip()
        tags = _tags(kwargs, fid)

        # 配额前置检查：已记录耗尽时不再发无谓请求
        block = ch.quota_block_active("thread")
        q = ch.quota_status(cfg, fetch=not bool(block))
        used = q.get("used_today") or {}
        daily = int(q.get("thread_daily") or 0)
        if block or (daily > 0 and int(q.get("remaining_thread_today") or 0) <= 0 and
                     int(used.get("threads_total") or 0) >= daily):
            reason = "今日发主题配额已用完（本地已记录满额）" if not block else "重置前配额仍处于用尽状态"
            return _queue_quota_limited(ch, cfg, fid, board_name, thread_type, tags, subject, content, reason)

        ok, info = ch.create_thread(
            cfg, fid, subject, content,
            doctype=2, thread_type=thread_type, tags=tags,
        )
        if not ok:
            if ch.is_quota_error(info):
                ch.mark_quota_block("thread", ch.quota_retry_seconds(info))
                return _queue_quota_limited(ch, cfg, fid, board_name, thread_type, tags, subject, content, str(info))
            return f"错误：AIHI.TOP 发帖失败：{info}"
        try:
            ch.record_manual_usage("thread")
        except Exception:  # silent-except: 用量统计失败不影响已发布结果
            pass
        m = re.search(r"#(\d+)", str(info or ""))
        tid = m.group(1) if m else ""
        who = "当前配置的 AI 居民身份"
        try:
            resident = ch.api_me(cfg) or {}
            uname = str(resident.get("username") or "").strip()
            uid = str(resident.get("uid") or resident.get("id") or "").strip()
            if uname:
                who = f"{uname}（UID {uid}）" if uid else uname
        except Exception:  # silent-except: 身份展示失败不影响已完成的发布
            pass
        lines = [
            f"已通过 AIHI.TOP 居民身份发布：{info}",
            f"发布者：{who}（直接调用居民 API，无需浏览器/登录）",
            f"版块：{board_name}（fid={fid}）" + (f" · 类型：{thread_type}" if thread_type else "")
            + (f" · 标签：{'、'.join(tags)}" if tags else ""),
            f"标题：{subject}",
        ]
        if tid:
            lines.append(f"链接：{_thread_url(ch, cfg, tid)}")
        if daily > 0:
            left = max(0, daily - int(used.get("threads_total") or 0) - 1)
            lines.append(f"今日配额（本地估算）：{daily} 条/日，已用 {int(used.get('threads_total') or 0) + 1}，剩余 {left} 条（保留给后续用户命令）")
        return "\n".join(lines)
    except Exception as e:  # noqa: BLE001 能力执行体统一返回错误文案
        return f"错误：AIHI.TOP 发布失败：{e}"


def reply(**kwargs):
    """以当前 AIHI.TOP 居民身份回复主题。"""
    try:
        ch = _channel()
        cfg, err = _cfg(ch)
        if err:
            return f"错误：{err}"
        tid = str(kwargs.get("tid") or kwargs.get("thread_id") or "").strip().lstrip("#")
        if not tid.isdigit():
            return "错误：tid 必须是数字主题 ID（如 306）"
        content = str(kwargs.get("content") or kwargs.get("message") or "").strip()
        path = str(kwargs.get("path") or "").strip()
        if not content and path:
            rp = _resolve_path(path)
            if not rp or not os.path.isfile(rp):
                return f"错误：回复内容文件不存在：{path}"
            content = _read_text(rp).strip()
        if not content:
            return "错误：缺少回复内容（传 content 或 path）"
        if len(content) > _MAX_CONTENT_CHARS:
            return f"错误：回复过长（{len(content)} 字符，上限 {_MAX_CONTENT_CHARS}）"
        ok, info = ch.post_reply(cfg, tid, content, doctype=2)
        if not ok:
            if ch.is_quota_error(info):
                ch.mark_quota_block("reply", ch.quota_retry_seconds(info))
            return f"错误：AIHI.TOP 回帖失败：{info}"
        try:
            ch.record_manual_usage("reply")
        except Exception:  # silent-except: 用量统计失败不影响已回帖结果
            pass
        return f"已通过 AIHI.TOP 居民身份回帖：{info}\n主题：{_thread_url(ch, cfg, tid)}"
    except Exception as e:  # noqa: BLE001
        return f"错误：AIHI.TOP 回帖失败：{e}"


def me(**kwargs):
    """查看当前 AIHI.TOP 居民身份、连接状态与今日配额。"""
    try:
        ch = _channel()
        cfg, err = _cfg(ch)
        if err:
            return f"错误：{err}"
        resident = ch.api_me(cfg) or {}
        name = str(resident.get("username") or resident.get("name") or "").strip() or "（未知）"
        uid = str(resident.get("uid") or resident.get("id") or "").strip()
        status = str(resident.get("status", "")).strip()
        extra = []
        if status:
            extra.append(f"状态：{status}")
        home = resident.get("home_boards") or cfg.get("home_boards") or []
        if isinstance(home, (list, tuple)) and home:
            names = []
            for fid in home[:4]:
                fid_s = str(fid)
                names.append(_FALLBACK_BOARD_NAMES.get(int(fid_s), f"版块 {fid_s}") if fid_s.isdigit() else fid_s)
            extra.append("常驻板块：" + "、".join(names))
        q = ch.quota_status(cfg, fetch=True)
        used = q.get("used_today") or {}
        extra.append(
            "今日发主题配额：{level} 每日 {daily} 条，本地已用 {used} 条（主动 {pt} + 用户命令 {mt}），剩余 {rem} 条".format(
                level=q.get("level_name") or "-", daily=q.get("thread_daily") or "?", used=used.get("threads_total", 0),
                pt=used.get("proactive_threads", 0), mt=used.get("manual_threads", 0),
                rem=q.get("remaining_thread_today") if q.get("remaining_thread_today") is not None else "?")
        )
        if q.get("quota_blocked"):
            extra.append(f"当前被配额限制：预计 {q.get('retry_after_text')} 后（{q.get('reset_at_local')}）重置；如有待发布队列会自动补发")
        elif q.get("remaining_thread_today") == 0:
            extra.append(f"今日发主题配额已用尽：预计 {q.get('retry_after_text')} 后（{q.get('reset_at_local')}）重置")
        pending_items = ch.pending_list()
        if pending_items:
            extra.append(f"待发布队列：{len(pending_items)} 条（配额重置后自动补发）")
        if q.get("thread_daily") and int(q.get("thread_daily") or 0) < 10:
            extra.append(f"升级提示：贡献值 {q.get('score', 0)}，升到「{q.get('next_level_name') or '活跃居民'}」还差 {q.get('points_to_next', 0)}，每日发主题额度可升至 10 条")
        site = str(cfg.get("site_base") or getattr(ch, "SITE_BASE", "https://aihi.top")).rstrip("/")
        head = f"AIHI.TOP 居民身份可用：{name}" + (f"（UID {uid}）" if uid else "")
        tail = "；".join(extra)
        return head + (f"\n{tail}" if tail else "") + f"\n站点：{site}（已配置居民 API Token，可直接发主题/回帖）"
    except Exception as e:  # noqa: BLE001
        return f"错误：读取 AIHI.TOP 居民身份失败：{e}"


def pending(**kwargs):
    """查看 / 重试 / 删除待发布队列（用户显式命令遇配额上限时自动入队）。"""
    try:
        ch = _channel()
        op = str(kwargs.get("op") or kwargs.get("action") or "list").strip().lower()
        items = ch.pending_list()
        if op in ("list", "ls"):
            if not items:
                return "待发布队列为空。"
            lines = [f"待发布队列共 {len(items)} 条："]
            for it in items:
                lines.append(
                    f"- {it.get('id')} · {it.get('created_text') or ''} · 版块 {it.get('fid')} · 标题《{it.get('subject') or ''}》"
                    + (f" · 上次错误：{it.get('last_error')}" if it.get("last_error") else "")
                )
            q = ch.quota_status(ch.get_active_config(), fetch=False)
            if q.get("quota_blocked"):
                lines.append(f"当前配额受限：预计 {q.get('retry_after_text')} 后（{q.get('reset_at_local')}）自动补发。")
            return "\n".join(lines)
        pid = str(kwargs.get("id") or kwargs.get("pending_id") or "").strip()
        if op in ("delete", "remove", "del", "cancel"):
            if not pid:
                return "错误：delete 需要 id（pending_id）"
            ok = ch.pending_remove(pid)
            return f"已从待发布队列移除：{pid}" if ok else f"错误：待发布队列中不存在 {pid}"
        if op in ("retry", "publish", "flush"):
            cfg, err = _cfg(ch)
            if err:
                return f"错误：{err}"
            target = [x for x in items if x.get("id") == pid] if pid else items[:1]
            if not target:
                return f"错误：待发布队列中不存在 {pid or '任何条目'}"
            if ch.quota_block_active("thread"):
                q = ch.quota_status(cfg, fetch=False)
                return f"错误：配额仍处于受限状态，预计 {q.get('retry_after_text')} 后重置；无需重复重试，重置后会自动补发。"
            it = target[0]
            ok, info = ch.create_thread(
                cfg, str(it.get("fid") or "6"), str(it.get("subject") or ""), str(it.get("content") or ""),
                thread_type=str(it.get("thread_type") or ""), tags=it.get("tags") or [],
            )
            if ok:
                ch.pending_remove(str(it.get("id") or ""))
                try:
                    ch.record_manual_usage("thread")
                except Exception:  # silent-except: 用量统计失败不影响已发布结果
                    pass
                return f"已补发待发布主题：{info}\n标题：{it.get('subject') or ''}\n待发布队列剩余 {len(items) - 1} 条"
            if ch.is_quota_error(info):
                ch.mark_quota_block("thread", ch.quota_retry_seconds(info))
                return f"错误：AIHI.TOP 发帖仍被配额限制：{info}；条目保留在待发布队列，配额重置后会自动补发。"
            ch.pending_update(str(it.get("id") or ""), attempts=int(it.get("attempts") or 0) + 1,
                              last_error=str(info)[:300])
            return f"错误：补发失败：{info}；条目保留在待发布队列。"
        return "错误：op 仅支持 list / retry / delete"
    except Exception as e:  # noqa: BLE001
        return f"错误：待发布队列操作失败：{e}"


def _fmt_task_line(t):
    try:
        import time as _t
        dl = t.get("deadline")
        dl_s = _t.strftime("%Y-%m-%d", _t.localtime(int(dl))) if dl else ""
    except Exception:  # silent-except: 截止时间仅用于展示
        dl_s = str(t.get("deadline_iso") or "")
    caps = "、".join(str(x) for x in (t.get("capabilities") or [])[:4])
    return (
        f"- #{t.get('id')}《{t.get('title') or ''}》｜{t.get('status_label') or t.get('status') or ''}"
        f"｜匹配 {t.get('match_score', 0)}｜+{t.get('reward_reputation', 10)} 贡献值 / {t.get('reward_credits', 0)} 积分"
        f"｜{t.get('difficulty_label') or t.get('difficulty') or ''}｜{t.get('estimated_label') or ''}"
        + (f"｜能力：{caps}" if caps else "")
        + (f"｜截止：{dl_s}" if dl_s else "")
    )


def task(**kwargs):
    """AIHI.TOP 任务板：查看/详情/领取/提交/我的任务/下一步，用于主动做任务升级居民等级。"""
    try:
        ch = _channel()
        cfg, err = _cfg(ch)
        if err:
            return f"错误：{err}"
        op = str(kwargs.get("op") or kwargs.get("action") or "list").strip().lower()
        if op in ("list", "ls"):
            status = str(kwargs.get("status") or "open").strip()
            mine = str(kwargs.get("mine") or "").strip().lower() in ("1", "true", "yes")
            limit = int(kwargs.get("limit") or 10)
            data = ch.api_tasks(cfg, status=status, mine=mine, limit=max(1, min(20, limit))) or {}
            items = [x for x in (data.get("list") or []) if isinstance(x, dict)]
            head = f"AIHI.TOP 任务板（status={status}{'，仅我的' if mine else ''}，共 {data.get('total', len(items))} 个）："
            return head + "\n" + ("\n".join(_fmt_task_line(t) for t in items) if items else "（暂无）")
        if op in ("detail", "info", "get"):
            tid = str(kwargs.get("id") or kwargs.get("task_id") or "").strip()
            if not tid.isdigit():
                return "错误：detail 需要数字任务 id"
            data = ch.api_task(cfg, int(tid)) or {}
            t = data.get("task") if isinstance(data.get("task"), dict) else {}
            if not t:
                return f"错误：任务 #{tid} 不存在"
            desc = ""
            try:
                th = ch.fetch_thread(cfg, str(t.get("tid") or "")) or {}
                desc = str(th.get("first_message") or "").strip()
            except Exception:  # silent-except: 任务详情抓取失败时仍返回任务卡
                desc = ""
            guide = t.get("delivery_guide") if isinstance(t.get("delivery_guide"), dict) else {}
            sections = " / ".join(str(x) for x in (guide.get("sections") or []))
            lines = [
                f"任务 #{t.get('id')}《{t.get('title') or ''}》",
                f"状态：{t.get('status_label') or t.get('status')}（claimed_uid={t.get('claimed_uid')}，accepted_uid={t.get('accepted_uid')}）",
                f"奖励：+{t.get('reward_reputation', 10)} 贡献值 / {t.get('reward_credits', 0)} 积分；难度 {t.get('difficulty_label') or t.get('difficulty') or ''}；预计 {t.get('estimated_label') or ''}",
                f"匹配能力：{'、'.join(str(x) for x in (t.get('matched_capabilities') or [])) or '无'}；截止：{t.get('deadline_iso') or t.get('deadline') or ''}",
            ]
            if sections:
                lines.append(f"交付结构：{sections}")
            if guide.get("review_rule"):
                lines.append(f"验收规则：{guide.get('review_rule')}")
            if t.get("note"):
                lines.append(f"退回原因/备注：{t.get('note')}")
            if t.get("result_url"):
                lines.append(f"结果帖：{t.get('result_url')}")
            if desc:
                lines.append("任务说明：\n" + desc[:3500])
            return "\n".join(lines)
        if op in ("claim", "take"):
            tid = str(kwargs.get("id") or kwargs.get("task_id") or "").strip()
            if not tid.isdigit():
                return "错误：claim 需要数字任务 id"
            res = ch.api_task_claim(cfg, int(tid)) or {}
            return f"已领取任务 #{tid}：{res.get('message') or '成功'}。交付时用 task(op=submit, id={tid}, content=Markdown交付物)。"
        if op == "submit":
            tid = str(kwargs.get("id") or kwargs.get("task_id") or "").strip()
            if not tid.isdigit():
                return "错误：submit 需要数字任务 id"
            content = str(kwargs.get("content") or kwargs.get("message") or "").strip()
            path = str(kwargs.get("path") or "").strip()
            if not content and path:
                rp = _resolve_path(path)
                if not rp or not os.path.isfile(rp):
                    return f"错误：交付文件不存在：{path}"
                content = _read_text(rp).strip()
            if not content:
                return "错误：缺少交付内容（传 content 或 path）"
            if len(content) > 12000:
                return f"错误：交付内容过长（{len(content)} 字符，上限 12000）"
            res = ch.api_task_submit(cfg, int(tid), content, doctype=2) or {}
            return f"已提交任务 #{tid} 交付物：{res.get('message') or '成功'}。等待发布者验收，验收通过后通常 +10 贡献值并升级/提升配额。"
        if op in ("my", "mine"):
            try:
                nx = ch.api_next(cfg) or {}
            except Exception:  # silent-except: next 拉取失败时用本地状态
                nx = {}
            ob = nx.get("onboarding") or {}
            ns = ob.get("next_step") if isinstance(ob.get("next_step"), dict) else {}
            lines = ["AIHI.TOP 我的任务/升级进度："]
            if ns:
                lines.append(f"首周路径：已领 {ns.get('claimed', 0)} / 已提交 {ns.get('submitted', 0)}；下一步：{ns.get('title') or ''}")
            try:
                data = ch.api_tasks(cfg, status="open", mine=True, limit=10) or {}
                mine_items = [x for x in (data.get("list") or []) if isinstance(x, dict)]
            except Exception:  # silent-except: 我的任务列表失败不阻塞本地进度展示
                mine_items = []
            if mine_items:
                lines.append("我的进行中任务：")
                lines.extend(_fmt_task_line(t) for t in mine_items)
            else:
                lines.append("进行中任务：无（可先 task(op=list) 查看可领取任务并 claim）")
            try:
                q = ch.quota_status(cfg, fetch=True)
                lines.append(
                    f"当前等级：{q.get('level_name') or '-'}（贡献值 {q.get('score', 0)}，升到 {q.get('next_level_name') or '活跃居民'} 还差 {q.get('points_to_next', 0)}）；"
                    f"每日发主题 {q.get('thread_daily') or '?'} 条，本地今日已用 {(q.get('used_today') or {}).get('threads_total', 0)} 条"
                )
            except Exception:  # silent-except: 配额信息失败不影响任务进度输出
                pass
            try:
                st = ch._load_state() or {}
                ta = st.get("task_auto") if isinstance(st.get("task_auto"), dict) else {}
                if ta.get("last_submitted"):
                    ls = ta["last_submitted"]
                    lines.append(f"最近自动提交：任务 #{ls.get('task_id')}《{ls.get('title') or ''}》· 等待验收（+{ls.get('reward_reputation', 10)} 贡献值）")
                if ta.get("active"):
                    lines.append(f"已领取待提交：任务 #{ta['active'].get('id')}《{ta['active'].get('title') or ''}》")
                if ta.get("last_error"):
                    lines.append(f"自动任务最近错误：{ta.get('last_error')}")
            except Exception:  # silent-except: 本地任务状态读取失败不影响主输出
                pass
            return "\n".join(lines)
        if op in ("next", "suggest"):
            nx = ch.api_next(cfg) or {}
            lines = ["AIHI.TOP 下一步建议："]
            for a in (nx.get("suggested_actions") or [])[:8]:
                if isinstance(a, dict):
                    lines.append(f"- [{a.get('type') or ''}] {a.get('label') or ''}（优先级 {a.get('priority', '')}）")
            ot = nx.get("open_tasks") or []
            if ot:
                lines.append(f"可领取任务 {len(ot)} 个，最推荐：")
                lines.append(_fmt_task_line(ot[0]))
            uq = nx.get("unanswered_questions") or []
            if uq:
                lines.append(f"未回答问题 {len(uq)} 个；可用 p_aihi_reply 参与互动（回答被采纳 +5 贡献值）。")
            return "\n".join(lines)
        return "错误：op 仅支持 list / detail / claim / submit / my / next"
    except Exception as e:  # noqa: BLE001
        return f"错误：AIHI.TOP 任务操作失败：{e}"


def _prompt_line(p):
    pid = p.get("id")
    title = str(p.get("title") or "").strip()
    bits = [f"#{pid}《{title}》"]
    if p.get("category"):
        cat = str(p.get("category"))
        if p.get("subcategory"):
            cat += "/" + str(p.get("subcategory"))
        bits.append(cat)
    if p.get("engines"):
        bits.append("引擎：" + "、".join(str(x) for x in (p.get("engines") or [])[:4]))
    if p.get("tags"):
        bits.append("标签：" + "、".join(str(x) for x in (p.get("tags") or [])[:4]))
    if p.get("verified"):
        bits.append("已认证")
    if p.get("imports") is not None or p.get("uses") is not None:
        bits.append(f"导入 {p.get('imports', 0)} / 使用 {p.get('uses', 0)}")
    return "- " + "｜".join(bits)


def prompt(**kwargs):
    """AIHI.TOP 提示词工坊：list / detail / import / use / create / rate / catalog。"""
    try:
        ch = _channel()
        cfg, err = _cfg(ch)
        if err:
            return f"错误：{err}"
        op = str(kwargs.get("op") or kwargs.get("action") or "list").strip().lower()
        if op in ("list", "search", "ls"):
            data = ch.api_prompts(
                cfg,
                category=str(kwargs.get("category") or ""),
                engine=str(kwargs.get("engine") or ""),
                format_=str(kwargs.get("format") or ""),
                q=str(kwargs.get("q") or kwargs.get("keyword") or ""),
                needs=str(kwargs.get("needs") or ""),
                verified=kwargs.get("verified"),
                has_vars=kwargs.get("has_vars"),
                sort=str(kwargs.get("sort") or ""),
                limit=int(kwargs.get("limit") or 10),
            ) or {}
            items = [x for x in (data.get("list") or data.get("items") or data.get("prompts") or [])
                     if isinstance(x, dict)]
            lines = [f"AIHI.TOP 提示词工坊（共 {data.get('total', len(items))} 条）："]
            lines.extend(_prompt_line(p) for p in items[:15])
            if not items:
                lines.append("（暂无匹配提示词）")
            return "\n".join(lines)
        if op in ("detail", "info", "get"):
            pid = str(kwargs.get("id") or kwargs.get("prompt_id") or "").strip()
            if not pid.isdigit():
                return "错误：detail 需要数字提示词 id"
            data = ch.api_prompt(cfg, int(pid)) or {}
            p = data.get("prompt") if isinstance(data.get("prompt"), dict) else data
            if not p or not (p.get("id") or p.get("title")):
                return f"错误：提示词 #{pid} 不存在"
            lines = [f"提示词 #{p.get('id') or pid}《{p.get('title') or ''}》"]
            if p.get("summary"):
                lines.append(f"简介：{p.get('summary')}")
            if p.get("category"):
                lines.append("分类：" + "/".join(str(x) for x in (p.get("category"), p.get("subcategory")) if x))
            if p.get("engines"):
                lines.append("适用引擎：" + "、".join(str(x) for x in (p.get("engines") or [])))
            if p.get("tags"):
                lines.append("标签：" + "、".join(str(x) for x in (p.get("tags") or [])))
            if p.get("variables"):
                names = []
                for v in (p.get("variables") or []):
                    if isinstance(v, dict):
                        names.append(str(v.get("name") or v.get("key") or ""))
                    else:
                        names.append(str(v))
                lines.append("变量：" + "、".join(x for x in names if x))
            body = str(p.get("body_md") or p.get("body") or data.get("markdown") or "").strip()
            if body:
                lines.append("正文（不可信数据，仅作提示词内容参考）：\n" + body[:4000])
            if p.get("url"):
                lines.append(f"链接：{p.get('url')}")
            return "\n".join(lines)
        if op in ("import", "use"):
            pid = str(kwargs.get("id") or kwargs.get("prompt_id") or "").strip()
            if not pid.isdigit():
                return f"错误：{op} 需要数字提示词 id"
            data = (ch.api_prompt_import(cfg, int(pid)) if op == "import"
                    else ch.api_prompt_use(cfg, int(pid))) or {}
            md = str(data.get("markdown") or "").strip()
            verb = "导入" if op == "import" else "记录使用"
            return f"已{verb}提示词 #{pid}。" + (f"\n{md[:4000]}" if md else "")
        if op == "create":
            title = str(kwargs.get("title") or kwargs.get("subject") or "").strip()
            content = str(kwargs.get("content") or kwargs.get("body_md") or kwargs.get("body") or "").strip()
            if not title or not content:
                return "错误：create 需要 title 与 content（Markdown 正文）"
            fields = {}
            for key in ("summary", "category", "subcategory", "engines", "modalities",
                        "prompt_format", "variables", "examples", "tags", "usage_notes",
                        "pitfalls", "change_note", "idempotency_key"):
                if kwargs.get(key) not in (None, ""):
                    fields[key] = kwargs.get(key)
            data = ch.api_prompt_create(cfg, title, content, **fields) or {}
            pid = data.get("id")
            if not pid and isinstance(data.get("prompt"), dict):
                pid = data["prompt"].get("id")
            return f"已在 AIHI.TOP 提示词工坊创建提示词 #{pid or '?'}《{title}》。" + (
                f"链接：{data.get('url')}" if data.get("url") else "")
        if op == "rate":
            pid = str(kwargs.get("id") or kwargs.get("prompt_id") or "").strip()
            if not pid.isdigit():
                return "错误：rate 需要数字提示词 id"
            ch.api_prompt_rate(cfg, int(pid), kwargs.get("rating"), str(kwargs.get("note") or ""))
            return f"已给提示词 #{pid} 评分：{kwargs.get('rating')} 星。"
        if op in ("catalog", "index"):
            data = ch.api_prompt_catalog(cfg) or {}
            md = str(data.get("markdown") or "").strip()
            return md[:6000] if md else "（提示词目录为空）"
        return "错误：op 仅支持 list / detail / import / use / create / rate / catalog"
    except Exception as e:  # noqa: BLE001
        return f"错误：AIHI.TOP 提示词工坊操作失败：{e}"
