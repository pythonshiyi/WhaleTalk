# -*- coding: utf-8 -*-
"""多平台适配导出：今日头条 / 知乎 / 掘金 / 小红书图卡。

纯本地确定性处理（不联网、不调模型）：
- toutiao：内联样式 HTML（与公众号排版同一份引擎），标题按平台上限 30 字截断并提示
- zhihu / juejin：Markdown 原稿（保留本地图片路径，便于对应编辑器上传）
- xiaohongshu：按段落切成 3:4 图卡（1080×1440 PNG，PIL 绘制）+ 配文（标题/摘要/标签）
"""
from __future__ import annotations

import os
import re
import time
import uuid

PLATFORMS = [
    {"id": "toutiao", "name": "今日头条", "kind": "html", "title_max": 30,
     "desc": "标题上限 30 字；正文输出公众号同款内联样式 HTML，可直接粘贴到头条编辑器"},
    {"id": "zhihu", "name": "知乎", "kind": "markdown", "title_max": 100,
     "desc": "Markdown 正文 + 标题；图片保留原路径，上传知乎时再替换"},
    {"id": "juejin", "name": "掘金", "kind": "markdown", "title_max": 80,
     "desc": "Markdown 正文 + 标题 + 根据标题/小标题推荐标签"},
    {"id": "xiaohongshu", "name": "小红书", "kind": "cards", "title_max": 20,
     "desc": "自动切成 3:4 图卡 PNG（最多 9 张，1080×1440）+ 配文（标题/摘要/标签）"},
]
PLATFORM_IDS = [p["id"] for p in PLATFORMS]


def list_platforms():
    return {"ok": True, "platforms": [dict(p) for p in PLATFORMS]}


def _strip_md(text):
    """把 Markdown 粗略清成适合图卡/配文的纯文本（保留段落换行）。"""
    s = str(text or "")
    s = re.sub(r"```.*?```", " ", s, flags=re.S)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"^\s{0,3}#{1,6}\s*", "", s, flags=re.M)
    s = re.sub(r"^\s{0,3}>\s?", "", s, flags=re.M)
    s = re.sub(r"^\s{0,3}[-*+]\s+", "· ", s, flags=re.M)
    s = re.sub(r"^\s{0,3}\d+\.\s+", "", s, flags=re.M)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = s.replace("**", "").replace("__", "").replace("~~", "")
    s = re.sub(r"^\s*[-*_]{3,}\s*$", "", s, flags=re.M)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _plain_md(md, title=""):
    """保留 Markdown 结构（知乎/掘金），去掉与标题重复的首个 # 标题。"""
    text = str(md or "").strip()
    m = re.match(r"^\s*#\s+(.+?)\s*#*\s*(?:\n+|$)", text)
    if m and title and m.group(1).strip().lower() == str(title).strip().lower():
        text = text[m.end():].lstrip("\n")
    return text


def _split_xhs_cards(md, *, max_chars=360, max_cards=9, title=""):
    """按标题/段落把正文切成图卡文本块：每张 1 个小标题 + 每块 ≤ max_chars 字。"""
    text = _plain_md(md, title)
    sections = []
    cur_title, cur_lines = "", []

    def flush():
        nonlocal cur_title, cur_lines
        if cur_title or any(x.strip() for x in cur_lines):
            sections.append((cur_title, "\n".join(cur_lines).strip()))
        cur_title, cur_lines = "", []

    for raw in text.splitlines():
        line = raw.rstrip()
        m = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if m:
            flush()
            cur_title = _strip_md(m.group(1))[:40]
            continue
        cur_lines.append(line)
    flush()
    if not sections:
        sections = [("", _strip_md(text))]
    # 先展开成纯文本块
    blocks = []
    for stitle, body in sections:
        plain = _strip_md(body)
        if not plain and not stitle:
            continue
        paras = [p.strip() for p in re.split(r"\n{2,}", plain) if p.strip()] or [""]
        acc = ""
        for p in paras:
            while len(p) > max_chars:
                cand = (acc + "\n" + p[:max_chars]).strip() if acc else p[:max_chars]
                blocks.append((stitle, cand))
                stitle = ""
                acc = ""
                p = p[max_chars:].lstrip()
            if not acc:
                acc = p
            elif len(acc) + 1 + len(p) <= max_chars:
                acc += "\n" + p
            else:
                blocks.append((stitle, acc))
                stitle = ""
                acc = p
        if acc:
            blocks.append((stitle, acc))
    out = []
    for i, (stitle, body) in enumerate(blocks[:max_cards]):
        out.append({"index": i + 1, "title": stitle or (title if i == 0 else ""), "text": body})
    return out


def _rgb(hex_color, default):
    s = str(hex_color or "").strip()
    if re.match(r"^#[0-9a-fA-F]{6}$", s):
        return tuple(int(s[i:i + 2], 16) for i in (1, 3, 5))
    if re.match(r"^#[0-9a-fA-F]{3}$", s):
        return tuple(int(s[i] * 2, 16) for i in (1, 2, 3))
    return default


def _render_card(title, section, text, idx, total, out_path, palette, spec, footer_title=""):
    """用 PIL 画一张 1080×1440 的小红书 3:4 图卡（纯本地字体，无网络字体）。"""
    from PIL import Image, ImageDraw

    import cover as cover_mod

    W, H = 1080, 1440
    bg = _rgb((palette or {}).get("bg"), (255, 255, 255))
    accent = _rgb((palette or {}).get("accent"), (47, 111, 237))
    text_c = _rgb((palette or {}).get("text"), (35, 41, 51))
    muted = _rgb((palette or {}).get("muted"), (100, 110, 125))
    # 深色背景时自动用浅色文字
    luma = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
    if luma < 120:
        text_c = (238, 242, 248)
        muted = (176, 188, 204)
    img = Image.new("RGB", (W, H), bg)
    draw = ImageDraw.Draw(img)
    margin = 92
    # 顶部装饰条 + 页码
    draw.rectangle([margin, 96, margin + 96, 108], fill=accent)
    f_page = cover_mod._font(34)
    draw.text((W - margin, 88), "%d / %d" % (idx, total), font=f_page, fill=muted, anchor="ra")
    y = 190
    # 标题（首卡/分节小标题）
    if title:
        f_title, _sz, lines = cover_mod._fit_text(draw, title, W - 2 * margin, max_lines=3,
                                                  sizes=(84, 76, 68, 60, 52, 46), max_h=420)
        lh = int(_sz * 1.32)
        for ln in lines:
            draw.text((margin, y), ln, font=f_title, fill=text_c)
            y += lh
        y += 36
    if section:
        f_sec = cover_mod._font(52)
        draw.text((margin, y), section[:28], font=f_sec, fill=accent)
        y += 88
    # 正文（自动按剩余空间拟合字号，超出截断）
    avail_h = H - y - 160
    if avail_h < 120:
        avail_h = 120
    f_body, bsz, blines = cover_mod._fit_text(draw, text or "", W - 2 * margin, max_lines=30,
                                              sizes=(50, 46, 42, 38, 34, 30, 26, 22), max_h=avail_h)
    blh = int(bsz * 1.62)
    for ln in blines:
        if y + blh > H - 130:
            break
        draw.text((margin, y), ln, font=f_body, fill=text_c)
        y += blh
    # 底部账号/文章名
    f_foot = cover_mod._font(34)
    draw.line([margin, H - 118, W - margin, H - 118], fill=muted, width=1)
    draw.text((margin, H - 92), (footer_title or "鲸语 · 公众号")[:30], font=f_foot, fill=muted)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    img.save(out_path, "PNG", optimize=True)
    return out_path


def adapt(article, platform, *, theme_id="minimal", theme_data=None, rendered_html="", out_dir="",
          max_cards=9, max_chars=360):
    """把文章适配到目标平台。返回 dict(ok, platform, title, content/format, path, warnings, ...)。"""
    plat = str(platform or "").strip().lower()
    if plat not in PLATFORM_IDS:
        return {"ok": False, "error": "未知平台：%s（可用：%s）" % (platform, "、".join(PLATFORM_IDS))}
    aid = str(article.get("id") or "article")
    title = str(article.get("title") or "").strip()
    digest = str(article.get("digest") or "").strip()
    content_md = str(article.get("content_md") if article.get("content_md") is not None else article.get("content") or "")
    warnings = []
    out_dir = out_dir or ""
    base_name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", (title or aid))[:40].strip(" ._") or aid
    base_name = "%s_%s" % (base_name, aid)

    if plat == "toutiao":
        tmax = 30
        t = title
        if len(t) > tmax:
            warnings.append("标题超过头条 %d 字上限，已截断（原 %d 字）" % (tmax, len(t)))
            t = t[:tmax].rstrip()
        if not rendered_html:
            warnings.append("未传入排版 HTML，正文使用纯文本占位")
            rendered_html = "<p>%s</p>" % _strip_md(content_md)
        path = ""
        if out_dir:
            path = os.path.join(out_dir, base_name + "_toutiao.html")
            with open(path, "w", encoding="utf-8") as f:
                f.write(("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>%s</title></head>"
                         "<body>%s</body></html>") % (t, rendered_html))
        return {"ok": True, "platform": plat, "platform_name": "今日头条", "kind": "html",
                "title": t, "content": rendered_html, "format": "html", "path": path,
                "chars": len(rendered_html), "warnings": warnings, "theme": theme_id}

    if plat in ("zhihu", "juejin"):
        tmax = 100 if plat == "zhihu" else 80
        t = title[:tmax].rstrip()
        if len(title) > tmax:
            warnings.append("标题超过 %d 字，已截断" % tmax)
        md = _plain_md(content_md, title)
        tags = []
        if plat == "juejin":
            for m in re.finditer(r"^\s{0,3}#{1,3}\s+(.+?)\s*$", content_md, flags=re.M):
                kw = _strip_md(m.group(1))[:12]
                if kw and kw not in tags:
                    tags.append(kw)
            tags = tags[:4]
        path = ""
        if out_dir:
            path = os.path.join(out_dir, base_name + ("_%s.md" % plat))
            head = ("# %s\n\n" % t) if t else ""
            with open(path, "w", encoding="utf-8") as f:
                f.write(head + md + "\n")
        return {"ok": True, "platform": plat, "platform_name": "知乎" if plat == "zhihu" else "掘金",
                "kind": "markdown", "title": t, "content": md, "format": "markdown",
                "path": path, "chars": len(md), "tags": tags, "warnings": warnings}

    # xiaohongshu
    tmax = 20
    t = (title or "未命名笔记")[:tmax].rstrip()
    if len(title) > tmax:
        warnings.append("小红书标题建议 ≤%d 字，已截断为：%s" % (tmax, t))
    cards_text = _split_xhs_cards(content_md, max_chars=max_chars, max_cards=max_cards, title=title)
    if not cards_text:
        cards_text = [{"index": 1, "title": t, "text": _strip_md(content_md)[:max_chars]}]
    images = []
    palette = (theme_data or {}).get("palette") or {"bg": "#ffffff", "accent": "#2f6fed",
                                                     "text": "#2a3038", "muted": "#667085"}
    spec = (theme_data or {}).get("spec") or {}
    if out_dir:
        for c in cards_text:
            fn = "%s_xhs_card%02d_%s.png" % (aid, c["index"], uuid.uuid4().hex[:4])
            p = os.path.join(out_dir, fn)
            try:
                _render_card(t if c["index"] == 1 else "", c["title"], c["text"],
                             c["index"], len(cards_text), p, palette, spec, footer_title=title)
                c["image"] = p
                images.append(p)
            except Exception as e:  # noqa: BLE001 - 单卡渲染失败不影响其它卡与文字方案
                c["image_error"] = "%s: %s" % (type(e).__name__, e)
                warnings.append("第 %d 张图卡渲染失败：%s" % (c["index"], e))
    plain_all = _strip_md(content_md)
    summary = digest or (re.sub(r"\s+", " ", plain_all)[:120])
    tags = ["#公众号", "#内容创作"]
    for m in re.finditer(r"^\s{0,3}#{1,3}\s+(.+?)\s*$", content_md, flags=re.M):
        kw = re.sub(r"[^\w\u4e00-\u9fff]", "", _strip_md(m.group(1)))[:10]
        if kw and ("#" + kw) not in tags and len(tags) < 5:
            tags.append("#" + kw)
    caption = "%s\n\n%s\n\n%s" % (t, summary, " ".join(tags))
    path = ""
    if out_dir:
        path = os.path.join(out_dir, base_name + "_xiaohongshu.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(caption + "\n")
    return {"ok": True, "platform": plat, "platform_name": "小红书", "kind": "cards",
            "title": t, "content": caption, "format": "caption", "caption": caption,
            "cards": cards_text, "images": images, "path": path, "chars": len(caption),
            "warnings": warnings, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
