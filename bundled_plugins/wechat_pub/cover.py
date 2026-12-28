# -*- coding: utf-8 -*-
"""公众号封面生成（900×383）：多套模板，纯 PIL 确定性绘制，不联网、不调用大模型。

每个模板只依赖文章 id / title / cover_text / theme 与设置里的 author，同一输入输出完全一致。
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from functools import lru_cache

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:  # pragma: no cover - 依赖缺失由调用方给出清晰报错
    Image = None
    ImageDraw = None
    ImageFont = None

W, H = 900, 383

COVER_TEMPLATES = [
    {"id": "gradient", "name": "渐变光晕", "desc": "深色渐变 + 柔和光晕，居中大字，百搭稳妥"},
    {"id": "split", "name": "撞色分栏", "desc": "左右撞色分栏 + 同心圆装饰，标题左对齐"},
    {"id": "minimal", "name": "极简留白", "desc": "浅色纸感留白 + 细线与色块，适合观点/随笔"},
    {"id": "frame", "name": "描边杂志", "desc": "双线描边画框 + 上下色条，居中排版有仪式感"},
    {"id": "dots", "name": "点阵网格", "desc": "深色点阵纹理 + 亮色竖条，适合工具/科技内容"},
    {"id": "diagonal", "name": "斜切色块", "desc": "斜向分割 + 亮色斜带，动感现代"},
    {"id": "waves", "name": "层叠波浪", "desc": "底部流体波浪曲线，清爽文艺"},
    {"id": "terminal", "name": "终端窗口", "desc": "代码窗口 + 三色按钮 + 提示符，适合技术/教程"},
]
TEMPLATE_IDS = [t["id"] for t in COVER_TEMPLATES]
TEMPLATE_META = [dict(t) for t in COVER_TEMPLATES]
DEFAULT_TEMPLATE = "gradient"

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


@lru_cache(maxsize=64)
def _font(size):
    if ImageFont is None:
        return None
    for p in _FONT_CANDIDATES:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, int(size))
            except Exception:  # noqa: BLE001
                continue
    try:
        return ImageFont.load_default()
    except Exception:  # noqa: BLE001
        return None


def _hex(c, default):
    s = str(c or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return tuple(default)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return tuple(default)


def _mix(a, b, t):
    t = max(0.0, min(1.0, float(t)))
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _luma(c):
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def _rgba(c, a):
    return (int(c[0]), int(c[1]), int(c[2]), int(max(0, min(255, a))))


def _overlay(img, draw_fn):
    """在 RGBA 透明层上绘制并合成，返回新的 RGB 图。"""
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(ov))
    return Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")


def _vgrad(img, top, bottom, x0=0, x1=W, y0=0, y1=H):
    d = ImageDraw.Draw(img)
    span = max(1, y1 - y0 - 1)
    for y in range(y0, y1):
        t = (y - y0) / float(span)
        d.line([(x0, y), (x1, y)], fill=_mix(top, bottom, t))


_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-'’.]*|\s+|.")


def _token_len(draw, s, font):
    try:
        return draw.textlength(s, font=font)
    except Exception:  # noqa: BLE001
        return len(s) * 20


def _greedy_wrap(draw, para, font, max_w):
    """按 token 折行：中文逐字、英文单词/数字整体保留（放不下时才拆词），避免 WorkBuddy 被腰斩。"""
    lines, cur = [], ""
    for tok in _TOKEN_RE.findall(para):
        if tok.isspace():
            if cur:
                cur += " "
            continue
        cand = cur + tok
        if _token_len(draw, cand, font) <= max_w:
            cur = cand
            continue
        if cur.strip():
            lines.append(cur.rstrip())
            cur = ""
        if _token_len(draw, tok, font) <= max_w:
            cur = tok
        else:
            # 超长 token（长英文词 / URL）：退化为逐字拆分
            part = ""
            for ch in tok:
                if part and _token_len(draw, part + ch, font) > max_w:
                    lines.append(part)
                    part = ch
                else:
                    part += ch
            cur = part
    if cur.strip() or not lines:
        lines.append(cur.rstrip())
    return lines


def _wrap(draw, text, font, max_w):
    """按像素宽度逐字换行（中文友好），保留手动换行；多行时尽量均衡，避免末行只剩一两个字。"""
    text = str(text or "").strip()
    lines = []
    for para in text.splitlines() or [text]:
        para = para.strip()
        if not para:
            continue
        try:
            total = draw.textlength(para, font=font)
        except Exception:  # noqa: BLE001
            total = len(para) * 20
        avg = total / float(max(1, len(para))) or 20
        greedy = _greedy_wrap(draw, para, font, max_w)
        if len(greedy) > 1 and total > max_w:
            n = len(greedy)
            # 以均分宽度为目标重新折行，允许略宽于均分值，让各行长度接近
            target = min(max_w, total / float(n) + avg * 1.1)
            cand = _greedy_wrap(draw, para, font, target)
            if len(cand) == n:
                greedy = cand
        lines.extend(greedy)
    return lines or [""]


def _fit_text(draw, text, max_w, max_lines=2, sizes=(66, 60, 54, 48, 44, 40, 36, 32, 28), max_h=None):
    """在给定行数与高度内尽量用最大字号完整排下全部文字；实在放不下才截断加省略号。"""
    font = _font(sizes[-1])
    lines = []
    for size in sizes:
        font = _font(size)
        lines = _wrap(draw, text, font, max_w)
        lh = int(size * 1.3)
        if len(lines) <= max_lines and (max_h is None or len(lines) * lh <= max_h):
            return font, size, lines
    # 所有字号都放不下：取最小字号，受行数与高度共同约束后截断
    font = _font(sizes[-1])
    lh = int(sizes[-1] * 1.3)
    limit = max(1, min(max_lines, int((max_h or lh * max_lines) // lh)))
    lines = _wrap(draw, text, font, max_w)[:limit]
    last = lines[-1]
    while last:
        if _token_len(draw, last + "…", font) <= max_w:
            break
        last = last[:-1]
    lines[-1] = last + "…"
    return font, sizes[-1], lines


def _line_w(draw, ln, font):
    try:
        return draw.textlength(ln, font=font)
    except Exception:  # noqa: BLE001
        return len(ln) * 20


def _text_block(draw, lines, font, size, x, y, line_h, fill, align="left", shadow=None, max_w=0):
    if shadow is not None:
        for i, ln in enumerate(lines):
            w = _line_w(draw, ln, font)
            xx = x - w / 2 if align == "center" else (x - w if align == "right" else x)
            if max_w and align == "left" and xx + w > x + max_w:
                pass
            draw.text((xx + 2, y + i * line_h + 3), ln, font=font, fill=shadow)
    for i, ln in enumerate(lines):
        w = _line_w(draw, ln, font)
        xx = x - w / 2 if align == "center" else (x - w if align == "right" else x)
        draw.text((xx, y + i * line_h), ln, font=font, fill=fill)


def _text_block_height(n, size):
    return int(size * 1.3) * n


def _dark_pair(accent, h):
    base = (8, 12, 22)
    d1 = _mix(base, accent, 0.16 + (h % 5) * 0.012)
    d2 = _mix((2, 4, 10), accent, 0.34 + (h % 3) * 0.03)
    return d1, d2


def _light_bg(pal, h):
    bg = _hex(pal.get("bg"), (255, 255, 255))
    white = (255, 255, 255)
    tint = _mix(bg, white, 0.35) if _luma(bg) > 200 else _mix(bg, white, 0.82)
    accent = _hex(pal.get("accent"), (47, 111, 237))
    return _mix(tint, accent, 0.03 + (h % 3) * 0.012)


def _tpl_gradient(img, ctx):
    d = ImageDraw.Draw(img)
    _vgrad(img, ctx["d1"], ctx["d2"])
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.ellipse([W - 300, -150, W + 140, 290], fill=(255, 255, 255, 26))
    od.ellipse([-160, H - 240, 230, H + 80], fill=(255, 255, 255, 18))
    od.ellipse([W * 0.58, H * 0.42, W * 0.98, H * 1.15], fill=_rgba(ctx["accent"], 70))
    img2 = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    d = ImageDraw.Draw(img2)
    font, size, lines = _fit_text(d, ctx["text"], W - 150, 2, max_h=215)
    lh = int(size * 1.3)
    y0 = (H - lh * len(lines)) // 2 - 16
    _text_block(d, lines, font, size, W / 2, y0, lh, (255, 255, 255), "center", shadow=(6, 10, 24))
    # 底部短横线 + 作者
    d.rounded_rectangle([W / 2 - 26, H - 86, W / 2 + 26, H - 82], radius=2, fill=ctx["accent_light"])
    ff = _font(22)
    fw = _line_w(d, ctx["foot"], ff)
    d.text(((W - fw) / 2, H - 66), ctx["foot"], font=ff, fill=(222, 230, 248))
    return img2


def _tpl_split(img, ctx):
    d = ImageDraw.Draw(img)
    split_x = 618
    # 左侧深色渐变
    _vgrad(img, ctx["d1"], ctx["d2"], 0, split_x)
    # 右侧强调色渐变
    right_top = _mix(ctx["accent"], (255, 255, 255), 0.08)
    right_bottom = _mix(ctx["accent"], (8, 12, 22), 0.45)
    _vgrad(img, right_top, right_bottom, split_x, W)
    # 右侧同心圆
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    cx, cy = split_x + (W - split_x) * 0.5, H * 0.5
    for r, a in ((150, 30), (112, 44), (74, 64)):
        od.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 255, 255, a), width=3)
    od.ellipse([cx - 34, cy - 34, cx + 34, cy + 34], fill=(255, 255, 255, 225))
    img2 = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    d = ImageDraw.Draw(img2)
    # 分界竖条
    d.rectangle([split_x - 5, 0, split_x + 3, H], fill=ctx["accent_light"])
    font, size, lines = _fit_text(d, ctx["text"], split_x - 112, 3, max_h=230)
    lh = int(size * 1.28)
    total = lh * len(lines)
    y0 = max(56, (H - 44 - total) // 2)
    _text_block(d, lines, font, size, 56, y0, lh, (255, 255, 255), "left", shadow=(4, 8, 18))
    ff = _font(22)
    d.text((56, H - 58), ctx["foot"], font=ff, fill=(214, 222, 240))
    return img2


def _tpl_minimal(img, ctx):
    d = ImageDraw.Draw(img)
    _vgrad(img, ctx["bg_light"], _mix(ctx["bg_light"], (255, 255, 255), 0.6))
    # 右上角淡色大圆
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.ellipse([W - 210, -150, W + 120, 180], fill=_rgba(ctx["accent"], 18))
    od.ellipse([W - 130, H - 120, W + 40, H + 60], outline=_rgba(ctx["accent"], 46), width=2)
    img2 = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    d = ImageDraw.Draw(img2)
    # 左上角小色块 + 顶部细线
    d.rectangle([64, 58, 112, 66], fill=ctx["accent"])
    d.line([(64, 82), (W - 64, 82)], fill=_mix(ctx["ink"], ctx["bg_light"], 0.78), width=1)
    font, size, lines = _fit_text(d, ctx["text"], W - 130, 3, max_h=190)
    lh = int(size * 1.3)
    y0 = max(110, (H - 30 - lh * len(lines)) // 2)
    _text_block(d, lines, font, size, 64, y0, lh, ctx["ink"], "left")
    # 底部：作者 + 右侧小短线
    ff = _font(22)
    d.text((64, H - 58), ctx["foot"], font=ff, fill=ctx["muted"])
    d.line([(W - 150, H - 48), (W - 64, H - 48)], fill=ctx["accent"], width=3)
    return img2


def _tpl_frame(img, ctx):
    d = ImageDraw.Draw(img)
    _vgrad(img, ctx["bg_light"], _mix(ctx["bg_light"], (255, 255, 255), 0.55))
    ink = ctx["ink"]
    border = _mix(ink, ctx["bg_light"], 0.28)
    accent = ctx["accent"]
    # 双线画框
    d.rectangle([26, 26, W - 27, H - 27], outline=border, width=3)
    d.rectangle([40, 40, W - 41, H - 41], outline=_mix(border, ctx["bg_light"], 0.55), width=1)
    # 四角强调色角标（横竖短条）
    for (x, y, dx, dy) in ((26, 26, 1, 1), (W - 27, 26, -1, 1), (26, H - 27, 1, -1), (W - 27, H - 27, -1, -1)):
        hx0, hx1 = (x, x + 46) if dx > 0 else (x - 46, x)
        vy0, vy1 = (y, y + 46) if dy > 0 else (y - 46, y)
        d.rectangle([hx0, y - 2, hx1, y + 2], fill=accent)
        d.rectangle([x - 2, vy0, x + 2, vy1], fill=accent)
    # 顶部小标签线
    d.rectangle([W / 2 - 30, 62, W / 2 + 30, 66], fill=accent)
    font, size, lines = _fit_text(d, ctx["text"], W - 190, 2, max_h=195)
    lh = int(size * 1.32)
    y0 = (H - lh * len(lines)) // 2 - 10
    _text_block(d, lines, font, size, W / 2, y0, lh, ink, "center")
    d.rectangle([W / 2 - 18, y0 + lh * len(lines) + 14, W / 2 + 18, y0 + lh * len(lines) + 17], fill=accent)
    ff = _font(22)
    fw = _line_w(d, ctx["foot"], ff)
    d.text(((W - fw) / 2, H - 76), ctx["foot"], font=ff, fill=ctx["muted"])
    return img


def _tpl_dots(img, ctx):
    d = ImageDraw.Draw(img)
    _vgrad(img, ctx["d1"], _mix(ctx["d2"], (0, 0, 0), 0.25))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    step = 26
    for gx in range(0, W + step, step):
        for gy in range(0, H + step, step):
            # 右侧点更亮、左侧渐隐，避免干扰文字
            t = gx / float(W)
            a = int(16 + 58 * (t ** 1.4) + 14 * (0.5 + 0.5 * math.sin((gx + gy) * 0.045)))
            r = 1.6 + 1.6 * t
            od.ellipse([gx - r, gy - r, gx + r, gy + r], fill=_rgba(ctx["accent_light"], a))
    # 左下大光斑
    od.ellipse([-180, H - 190, 250, H + 120], fill=_rgba(ctx["accent"], 46))
    img2 = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    d = ImageDraw.Draw(img2)
    # 左侧强调竖条
    d.rectangle([64, 66, 71, H - 110], fill=ctx["accent_light"])
    font, size, lines = _fit_text(d, ctx["text"], W - 230, 3, max_h=220)
    lh = int(size * 1.3)
    y0 = max(62, (H - 50 - lh * len(lines)) // 2)
    _text_block(d, lines, font, size, 98, y0, lh, (255, 255, 255), "left", shadow=(4, 8, 20))
    ff = _font(22)
    d.text((98, H - 58), ctx["foot"], font=ff, fill=(206, 216, 240))
    return img2


def _tpl_diagonal(img, ctx):
    d = ImageDraw.Draw(img)
    _vgrad(img, ctx["d1"], ctx["d2"])
    accent = ctx["accent"]
    bright = _mix(accent, (255, 255, 255), 0.22)
    # 右侧斜切色块
    d.polygon([(W * 0.66, 0), (W, 0), (W, H), (W * 0.44, H)], fill=_mix(accent, (8, 12, 22), 0.22))
    # 亮色斜带
    d.polygon([(W * 0.64, 0), (W * 0.68, 0), (W * 0.46, H), (W * 0.42, H)], fill=bright)
    d.polygon([(W * 0.40, 0), (W * 0.412, 0), (W * 0.192, H), (W * 0.18, H)], fill=_rgba(ctx["accent_light"], 110)[:3])
    # 斜带右侧小圆装饰
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.ellipse([W * 0.78, 70, W * 0.78 + 74, 144], outline=(255, 255, 255, 90), width=3)
    od.ellipse([W * 0.84, H - 148, W * 0.84 + 44, H - 104], fill=(255, 255, 255, 60))
    img2 = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    d = ImageDraw.Draw(img2)
    font, size, lines = _fit_text(d, ctx["text"], 365, 3, max_h=220)
    lh = int(size * 1.3)
    y0 = max(58, (H - 46 - lh * len(lines)) // 2)
    _text_block(d, lines, font, size, 64, y0, lh, (255, 255, 255), "left", shadow=(4, 8, 18))
    ff = _font(22)
    d.text((64, H - 58), ctx["foot"], font=ff, fill=(224, 230, 246))
    return img2


def _tpl_waves(img, ctx):
    d = ImageDraw.Draw(img)
    _vgrad(img, ctx["bg_light"], _mix(ctx["bg_light"], ctx["accent"], 0.08))
    accent = ctx["accent"]
    # 底部 3 层波浪
    layers = [
        (_mix(accent, (255, 255, 255), 0.62), 46, 0.0, 30),
        (_mix(accent, (255, 255, 255), 0.32), 68, 1.7, 34),
        (_mix(accent, (20, 28, 40), 0.10), 92, 3.1, 40),
    ]
    for color, base, phase, amp in layers:
        pts = [(0, H)]
        for x in range(0, W + 20, 20):
            y = H - base + int(math.sin(x / 130.0 + phase + ctx["h"] % 7) * amp)
            pts.append((x, y))
        pts.append((W, H))
        d.polygon(pts, fill=color)
    # 右上角空心圆
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.ellipse([W - 172, 34, W - 60, 146], outline=_rgba(accent, 70), width=3)
    od.ellipse([W - 142, 64, W - 90, 116], fill=_rgba(accent, 40))
    img2 = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    d = ImageDraw.Draw(img2)
    font, size, lines = _fit_text(d, ctx["text"], W - 150, 3, sizes=(56, 50, 46, 42, 38, 34, 30), max_h=180)
    lh = int(size * 1.28)
    total = lh * len(lines)
    y0 = max(48, (H - 76 - total) // 2)
    _text_block(d, lines, font, size, 64, y0, lh, ctx["ink"], "left")
    ff = _font(22)
    # 作者落在底部深色波浪上，用浅色保证对比度
    d.text((64, H - 46), ctx["foot"], font=ff, fill=(245, 248, 252))
    return img2


def _tpl_terminal(img, ctx):
    d = ImageDraw.Draw(img)
    bg = (10, 14, 26)
    d.rectangle([0, 0, W, H], fill=bg)
    # 淡淡的网格
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for x in range(0, W, 36):
        od.line([(x, 0), (x, H)], fill=(120, 150, 210, 12), width=1)
    for y in range(0, H, 36):
        od.line([(0, y), (W, y)], fill=(120, 150, 210, 12), width=1)
    img2 = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    d = ImageDraw.Draw(img2)
    # 窗口卡片
    card = (17, 23, 41)
    d.rounded_rectangle([22, 22, W - 22, H - 22], radius=16, fill=card, outline=_mix(ctx["accent"], card, 0.55), width=2)
    # 标题栏
    d.line([(24, 64), (W - 24, 66)], fill=_mix(ctx["accent"], card, 0.62), width=2)
    for i, c in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
        cx = 52 + i * 26
        d.ellipse([cx - 7, 36, cx + 7, 50], fill=c)
    ff = _font(19)
    d.text((132, 33), "article.md", font=ff, fill=(130, 148, 184))
    # 左侧提示符竖线
    d.rectangle([54, 96, 59, 96 + 12], fill=ctx["accent_light"])
    font, size, lines = _fit_text(d, ctx["text"], W - 220, 3, sizes=(58, 52, 46, 42, 38, 34, 30), max_h=205)
    lh = int(size * 1.3)
    total = lh * len(lines)
    y0 = max(88, (H - 30 - total) // 2 + 4)
    # 第一行左侧是亮色提示符 ">"，正文右移留出间距
    prompt_font = _font(size)
    pw = _line_w(d, "> ", prompt_font)
    _text_block(d, lines, font, size, 60 + pw + 10, y0, lh, (232, 238, 250), "left")
    d.text((60, y0), ">", font=prompt_font, fill=ctx["accent_light"])
    ff2 = _font(21)
    foot_text = "$ " + ctx["foot"]
    fw = _line_w(d, foot_text, ff2)
    d.text((W - 56 - fw, H - 58), foot_text, font=ff2, fill=(130, 148, 184))
    return img2


_RENDERERS = {
    "gradient": _tpl_gradient,
    "split": _tpl_split,
    "minimal": _tpl_minimal,
    "frame": _tpl_frame,
    "dots": _tpl_dots,
    "diagonal": _tpl_diagonal,
    "waves": _tpl_waves,
    "terminal": _tpl_terminal,
}


def _context(art, settings, palette):
    art = art or {}
    settings = settings or {}
    pal = palette or {}
    seed = str(art.get("id") or art.get("title") or "")
    h = int(hashlib.md5(seed.encode("utf-8")).hexdigest()[:8], 16)
    accent = _hex(pal.get("accent"), (47, 111, 237))
    dark_text = _hex(pal.get("text"), (31, 41, 55))
    # 浅色模板文字用更深的标题色，保证对比度
    ink = _mix(dark_text, (0, 0, 0), 0.35) if _luma(dark_text) < 150 else dark_text
    muted = _hex(pal.get("muted"), (100, 116, 139))
    d1, d2 = _dark_pair(accent, h)
    return {
        "h": h,
        "text": str(art.get("cover_text") or art.get("title") or "未命名").strip() or "未命名",
        "foot": str(settings.get("author") or "").strip() or "公众号",
        "accent": accent,
        "accent_light": _mix(accent, (255, 255, 255), 0.45),
        "d1": d1, "d2": d2,
        "bg_light": _light_bg(pal, h),
        "ink": ink,
        "muted": _mix(muted, ink, 0.25),
    }


def render_cover(art, settings=None, template=None, palette=None):
    """生成封面 PIL.Image（900×383 RGB）。template 非法/缺失时回退默认模板。"""
    if Image is None:
        raise RuntimeError("缺少 Pillow 依赖，无法生成封面（请安装 Pillow）")
    tid = str(template or DEFAULT_TEMPLATE).strip().lower()
    if tid not in _RENDERERS:
        tid = DEFAULT_TEMPLATE
    ctx = _context(art, settings, palette)
    img = Image.new("RGB", (W, H), ctx["d1"])
    out = _RENDERERS[tid](img, ctx)
    return out.resize((W, H)) if out.size != (W, H) else out


def template_id(value):
    tid = str(value or "").strip().lower()
    return tid if tid in _RENDERERS else DEFAULT_TEMPLATE


def save_cover(art, settings, out_dir, template=None, palette=None):
    """生成并保存到 out_dir/<article_id>.png，返回绝对路径。"""
    if Image is None:
        raise RuntimeError("缺少 Pillow 依赖，无法生成封面（请安装 Pillow）")
    tid = template_id(template)
    img = render_cover(art, settings, tid, palette)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "%s.png" % art["id"])
    img.save(path, "PNG", optimize=True)
    return path
