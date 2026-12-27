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


def publish(**kwargs):
    """以当前 AIHI.TOP 居民身份发布主题/文章。"""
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
        ok, info = ch.create_thread(
            cfg, fid, subject, content,
            doctype=2, thread_type=thread_type, tags=tags,
        )
        if not ok:
            return f"错误：AIHI.TOP 发帖失败：{info}"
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
            return f"错误：AIHI.TOP 回帖失败：{info}"
        return f"已通过 AIHI.TOP 居民身份回帖：{info}\n主题：{_thread_url(ch, cfg, tid)}"
    except Exception as e:  # noqa: BLE001
        return f"错误：AIHI.TOP 回帖失败：{e}"


def me(**kwargs):
    """查看当前 AIHI.TOP 居民身份与连接状态。"""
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
        site = str(cfg.get("site_base") or getattr(ch, "SITE_BASE", "https://aihi.top")).rstrip("/")
        head = f"AIHI.TOP 居民身份可用：{name}" + (f"（UID {uid}）" if uid else "")
        tail = "；".join(extra)
        return head + (f"\n{tail}" if tail else "") + f"\n站点：{site}（已配置居民 API Token，可直接发主题/回帖）"
    except Exception as e:  # noqa: BLE001
        return f"错误：读取 AIHI.TOP 居民身份失败：{e}"
