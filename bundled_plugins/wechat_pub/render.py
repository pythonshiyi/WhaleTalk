# -*- coding: utf-8 -*-
"""Markdown → 微信公众号 HTML 排版引擎（v3.0）。

纯确定性：不调用大模型、不发网络请求。
输出全部为内联样式，不使用 <style>/class/JS/外链 CSS，可直接写入草稿箱或复制到公众号编辑器。
"""
from __future__ import annotations

import html as html_mod
import re
from html.parser import HTMLParser

try:
    import markdown as _md
except Exception:  # pragma: no cover - 依赖缺失时由调用方给出清晰报错
    _md = None


def _kv(**kw):
    return ";".join("%s:%s" % (k.replace("_", "-"), v) for k, v in kw.items() if v not in (None, "")) + ";"


def _attr_style(s):
    """style 属性值转义：双引号包裹，只转义 & " < >，保留字体名里的单引号。

    公众号编辑器会清空包含 &#x27; / &#39; 实体引号的 style（实测），所以这里不把单引号转成实体。
    """
    return html_mod.escape(str(s or ""), quote=False).replace('"', "&quot;")


def _theme(tid, name, desc, *, text, muted, accent, bg, quote_bg, quote_border,
           code_bg, code_color, pre_bg, pre_color, heading, table_head, border,
           font, h2_size="20px", body_size="16px", radius="8px"):
    """按主题色板生成完整内联样式表。"""
    return {
        "id": tid, "name": name, "description": desc,
        "palette": {"accent": accent, "bg": bg, "text": text, "muted": muted},
        "container": _kv(font_family=font, font_size=body_size, line_height="1.85",
                         color=text, letter_spacing="0.3px", word_break="break-word"),
        "p": _kv(margin="0 0 16px", font_size=body_size, line_height="1.85",
                 color=text, letter_spacing="0.3px"),
        "callout_p": _kv(margin="0 0 8px", font_size="15px", line_height="1.8", color=text),
        "li_p": _kv(margin="0", font_size=body_size, line_height="1.8", color=text),
        "quote_p": _kv(margin="0 0 8px", font_size="15px", line_height="1.8", color=muted),
        "h2": _kv(font_size=h2_size, font_weight="bold", color=heading, margin="28px 0 14px",
                  padding_left="10px", border_left="4px solid " + accent, line_height="1.5"),
        "h3": _kv(font_size="17px", font_weight="bold", color=heading, margin="22px 0 10px", line_height="1.5"),
        "h4": _kv(font_size="16px", font_weight="bold", color=heading, margin="18px 0 8px", line_height="1.5"),
        "strong": "color:" + heading + ";font-weight:bold;",
        "em": "font-style:italic;color:" + text + ";",
        "del": "text-decoration:line-through;color:" + muted + ";",
        "a": "color:" + accent + ";text-decoration:none;border-bottom:1px solid " + accent + ";word-break:break-all;",
        "blockquote": _kv(margin="16px 0", padding="10px 14px", background=quote_bg,
                          border_left="3px solid " + quote_border, border_radius="4px"),
        "ul": _kv(margin="0 0 16px", padding_left="22px"),
        "ol": _kv(margin="0 0 16px", padding_left="22px"),
        "li": _kv(margin="0 0 6px", line_height="1.85", color=text),
        "code": _kv(background=code_bg, color=code_color, padding="2px 6px", border_radius="4px",
                    font_size="14px", font_family="Consolas,Menlo,monospace"),
        "pre": _kv(background=pre_bg, color=pre_color, padding="14px 16px", border_radius=radius,
                   overflow_x="auto", font_size="13px", line_height="1.65", margin="14px 0"),
        "pre_code": _kv(background="transparent", color=pre_color, padding="0", font_size="13px",
                        font_family="Consolas,Menlo,monospace", white_space="pre"),
        "table": _kv(border_collapse="collapse", width="100%", max_width="100%", margin="14px 0",
                     font_size="14px", display="block", overflow_x="auto"),
        "th": _kv(border="1px solid " + border, padding="8px 10px", background=table_head,
                  text_align="left", font_weight="bold", color=heading, word_break="break-word"),
        "td": _kv(border="1px solid " + border, padding="8px 10px", color=text, word_break="break-word"),
        "img": _kv(max_width="100%", border_radius=radius, display="block", margin="12px auto"),
        "caption": _kv(text_align="center", color=muted, font_size="13px", line_height="1.6", margin="6px 0 14px"),
        "hr": _kv(border="none", border_top="1px solid " + border, margin="22px 0"),
        "sup": _kv(font_size="12px", color=accent),
        "callout": {
            "NOTE": {"bg": "#eff6ff", "border": "#3b82f6", "color": "#1e3a8a"},
            "TIP": {"bg": "#ecfdf5", "border": "#10b981", "color": "#065f46"},
            "WARNING": {"bg": "#fffbeb", "border": "#f59e0b", "color": "#92400e"},
            "IMPORTANT": {"bg": "#f5f3ff", "border": "#8b5cf6", "color": "#5b21b6"},
            "CAUTION": {"bg": "#fef2f2", "border": "#ef4444", "color": "#991b1b"},
        },
        # 原始调色板参数（供主题编辑器派生自定义主题时回退 / 序列化）
        "spec": {
            "text": text, "muted": muted, "accent": accent, "bg": bg,
            "quote_bg": quote_bg, "quote_border": quote_border, "code_bg": code_bg,
            "code_color": code_color, "pre_bg": pre_bg, "pre_color": pre_color,
            "heading": heading, "table_head": table_head, "border": border,
            "font": font, "h2_size": h2_size, "body_size": body_size, "radius": radius,
        },
    }


THEMES = {
    "minimal": _theme(
        "minimal", "极简黑白", "干净克制的黑白排版，适合大多数文章",
        text="#2c3038", muted="#55606e", accent="#2f6fed", bg="#ffffff",
        quote_bg="#f7f8fa", quote_border="#c7ced8", code_bg="#f1f4f9",
        code_color="#c7254e", pre_bg="#1f2430", pre_color="#e6e6e6",
        heading="#111827", table_head="#f4f6f9", border="#e3e8ef",
        font="-apple-system,BlinkMacSystemFont,'Segoe UI','Microsoft YaHei',sans-serif",
    ),
    "magazine": _theme(
        "magazine", "杂志排版", "衬线标题与留白，适合深度长文与观点文章",
        text="#333333", muted="#666666", accent="#b45309", bg="#ffffff",
        quote_bg="#faf6f0", quote_border="#d6b98c", code_bg="#f5f0e8",
        code_color="#9a3412", pre_bg="#2b2320", pre_color="#f5ede3",
        heading="#1c1917", table_head="#f7f2ea", border="#e7dccd",
        font="Georgia,'Noto Serif SC','Songti SC','SimSun',serif",
        h2_size="21px",
    ),
    "warm": _theme(
        "warm", "暖纸", "米白纸感与暖棕强调，适合生活、随笔与人文内容",
        text="#3d352e", muted="#7a6a5c", accent="#c2410c", bg="#fffaf2",
        quote_bg="#fdf3e3", quote_border="#e7b98a", code_bg="#f6ecdd",
        code_color="#b45309", pre_bg="#3b2f26", pre_color="#f8efe4",
        heading="#5b3a1e", table_head="#fbf1e2", border="#ecdcc8",
        font="'PingFang SC','Microsoft YaHei',sans-serif",
    ),
    "tech": _theme(
        "tech", "科技蓝", "冷静的蓝色科技风，适合 AI、工具、产品与技术内容",
        text="#1f2937", muted="#4b5563", accent="#2563eb", bg="#ffffff",
        quote_bg="#eff6ff", quote_border="#60a5fa", code_bg="#e0e7ff",
        code_color="#3730a3", pre_bg="#0f172a", pre_color="#e2e8f0",
        heading="#0f172a", table_head="#eff6ff", border="#cbd5e1",
        font="'Inter','PingFang SC','Microsoft YaHei',sans-serif",
    ),
    "green": _theme(
        "green", "清新绿", "清爽的绿色点缀，适合健康、教育、自然与生活方式",
        text="#26332c", muted="#56685d", accent="#15803d", bg="#ffffff",
        quote_bg="#f0fdf4", quote_border="#86efac", code_bg="#dcfce7",
        code_color="#166534", pre_bg="#14261c", pre_color="#e5f3ea",
        heading="#14532d", table_head="#f0fdf4", border="#d1e7d8",
        font="'PingFang SC','Microsoft YaHei',sans-serif",
    ),
}

THEME_META = [
    {"id": t["id"], "name": t["name"], "description": t["description"],
     "palette": t["palette"]}
    for t in THEMES.values()
]
DEFAULT_THEME = "minimal"

_BUILTIN_THEMES = dict(THEMES)
_BUILTIN_THEME_META = [dict(m) for m in THEME_META]
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_SIZE_RE = re.compile(r"^\d{1,2}(?:\.\d{1,2})?px$")
_CUSTOM_THEME_KEYS = ("accent", "text", "muted", "bg", "heading", "quote_bg", "quote_border",
                      "code_bg", "code_color", "pre_bg", "pre_color", "table_head", "border")


def _clean_color(value, default=""):
    s = str(value or "").strip()
    return s if _COLOR_RE.match(s) else default


def normalize_custom_theme(tid, spec):
    """校验并归一化一个自定义主题描述（基于内置 base 主题覆盖调色板）。返回 (id, spec) 或 (\"\", None)。"""
    if not isinstance(spec, dict):
        return "", None
    key = re.sub(r"[^a-z0-9_-]", "", str(tid or spec.get("id") or "").strip().lower())[:32]
    if not key or key in _BUILTIN_THEMES:
        return "", None
    base_id = str(spec.get("base") or DEFAULT_THEME).strip().lower()
    base = _BUILTIN_THEMES.get(base_id) or _BUILTIN_THEMES[DEFAULT_THEME]
    bspec = base.get("spec") or {}
    out = {"base": base.get("id") or DEFAULT_THEME}
    name = re.sub(r"\s+", " ", str(spec.get("name") or key)).strip()[:24]
    out["name"] = name or key
    out["description"] = str(spec.get("description") or ("基于「%s」的自定义主题" % base.get("name")))[:120]
    for k in _CUSTOM_THEME_KEYS:
        out[k] = _clean_color(spec.get(k), bspec.get(k) or "#2f6fed")
    h2 = str(spec.get("h2_size") or bspec.get("h2_size") or "20px").strip()
    body = str(spec.get("body_size") or bspec.get("body_size") or "16px").strip()
    radius = str(spec.get("radius") or bspec.get("radius") or "8px").strip()
    out["h2_size"] = h2 if _SIZE_RE.match(h2) else (bspec.get("h2_size") or "20px")
    out["body_size"] = body if _SIZE_RE.match(body) else (bspec.get("body_size") or "16px")
    out["radius"] = radius if _SIZE_RE.match(radius) else (bspec.get("radius") or "8px")
    font = str(spec.get("font") or bspec.get("font") or "").strip()[:160]
    out["font"] = font or bspec.get("font") or "sans-serif"
    return key, out


def set_custom_themes(mapping):
    """按设置注册自定义主题（覆盖内置主题）；非法项忽略，返回生效的主题元数据列表。"""
    for tid in list(THEMES):
        if tid not in _BUILTIN_THEMES:
            THEMES.pop(tid, None)
    registered = []
    if isinstance(mapping, dict):
        for raw_id, spec in list(mapping.items())[:20]:
            tid, norm = normalize_custom_theme(raw_id, spec)
            if not tid:
                continue
            th = _theme(
                tid, norm["name"], norm["description"],
                text=norm["text"], muted=norm["muted"], accent=norm["accent"], bg=norm["bg"],
                quote_bg=norm["quote_bg"], quote_border=norm["quote_border"],
                code_bg=norm["code_bg"], code_color=norm["code_color"],
                pre_bg=norm["pre_bg"], pre_color=norm["pre_color"],
                heading=norm["heading"], table_head=norm["table_head"], border=norm["border"],
                font=norm["font"], h2_size=norm["h2_size"], body_size=norm["body_size"],
                radius=norm["radius"],
            )
            th["custom"] = True
            th["base"] = norm["base"]
            THEMES[tid] = th
            registered.append({"id": tid, "name": norm["name"], "description": norm["description"],
                               "palette": th["palette"], "base": norm["base"], "custom": True,
                               "spec": dict(norm)})
    meta = []
    for _tid, th in THEMES.items():
        meta.append({
            "id": th["id"], "name": th["name"], "description": th["description"],
            "palette": th["palette"], "custom": bool(th.get("custom")),
            "base": th.get("base") or th["id"],
            "spec": dict(th.get("spec") or {}),
        })
    THEME_META[:] = meta
    return registered


def get_theme(tid):
    key = str(tid or DEFAULT_THEME).strip().lower()
    return THEMES.get(key) or THEMES[DEFAULT_THEME]


# ── 兼容性清洗 + 内联样式注入 ──────────────────────────────────────────

_ALLOWED = {
    "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote",
    "ul", "ol", "li", "strong", "b", "em", "i", "del", "s", "code", "pre",
    "table", "thead", "tbody", "tr", "th", "td", "a", "img", "sup", "sub",
    "span", "div", "section",
}
_VOID = {"br", "hr", "img"}
_DROP_CONTENT = {"script", "style", "iframe", "object", "embed", "svg", "math", "template", "noscript", "form"}
_SAFE_ATTRS = {
    "a": ("href", "title"),
    "img": ("src", "alt", "title"),
    "td": ("colspan", "rowspan"),
    "th": ("colspan", "rowspan"),
}


_LINK_SCHEMES = ("http:", "https:", "mailto:", "tel:")
_IMAGE_SCHEMES = ("http:", "https:")


def _safe_url(value, *, image=False):
    """协议白名单：链接仅 http/https/mailto/tel/相对路径/锚点；图片仅 http/https/data:image。"""
    v = html_mod.unescape(str(value or "")).strip()
    if not v:
        return ""
    # 去掉空白与控制字符后再判断协议，防止 "java\tscript:" 之类绕过
    compact = re.sub(r"[\x00-\x20\x7f]+", "", v).lower()
    if compact.startswith("data:"):
        return v if (image and compact.startswith("data:image/")) else ""
    m = re.match(r"^([a-z][a-z0-9+.\-]*):", compact)
    if m:
        scheme = m.group(1) + ":"
        allowed = _IMAGE_SCHEMES if image else _LINK_SCHEMES
        return v if scheme in allowed else ""
    # 无协议：相对路径 / 锚点 / 查询串 / 协议相对地址（//host）
    return v


class _WechatHTML(HTMLParser):
    def __init__(self, theme, callout=False):
        super().__init__(convert_charrefs=True)
        self.theme = theme
        self.callout = bool(callout)
        self.out = []
        self.stack = []
        self.skip = 0
        self.dropped = []
        self.outline = []
        self.text_parts = []
        self._heading = None

    def _style_for(self, tag):
        t = self.theme
        parent = self.stack[-1] if self.stack else ""
        if tag == "p":
            if parent == "blockquote":
                return t["quote_p"]
            if parent == "li":
                return t["li_p"]
            if self.callout:
                return t["callout_p"]
            return t["p"]
        if tag in ("h1", "h2"):
            return t["h2"]
        if tag == "h3":
            return t["h3"]
        if tag in ("h4", "h5", "h6"):
            return t["h4"]
        if tag in ("strong", "b"):
            return t["strong"]
        if tag in ("em", "i"):
            return t["em"]
        if tag in ("del", "s"):
            return t["del"]
        if tag == "a":
            return t["a"]
        if tag == "blockquote":
            return t["blockquote"]
        if tag == "ul":
            return t["ul"]
        if tag == "ol":
            return t["ol"]
        if tag == "li":
            return t["li"]
        if tag == "code":
            return t["pre_code"] if "pre" in self.stack else t["code"]
        if tag == "pre":
            return t["pre"]
        if tag == "table":
            return t["table"]
        if tag == "th":
            return t["th"]
        if tag == "td":
            return t["td"]
        if tag == "img":
            return t["img"]
        if tag == "hr":
            return t["hr"]
        if tag == "sup":
            return t["sup"]
        return ""

    def _emit_start(self, tag, attrs):
        orig = tag
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            tag = {"h1": "h2", "h2": "h2", "h3": "h3", "h4": "h4", "h5": "h4", "h6": "h4"}[tag]
        attr_map = dict(attrs or [])
        allowed = _SAFE_ATTRS.get(tag, ())
        parts = []
        style = self._style_for(tag)
        if style:
            parts.append(' style="%s"' % _attr_style(style))
        if orig in ("h2", "h3", "h4") or tag in ("h2", "h3", "h4"):
            self._heading = {"level": int(tag[1]), "text": ""}
        elif tag == "img":
            src = _safe_url(attr_map.get("src"), image=True)
            if not src:
                self.dropped.append("img(空/不安全地址)")
                return False
            parts.append(' src="%s"' % html_mod.escape(src, quote=True))
            if attr_map.get("alt"):
                parts.append(' alt="%s"' % html_mod.escape(str(attr_map.get("alt")), quote=True))
            if attr_map.get("title"):
                parts.append(' title="%s"' % html_mod.escape(str(attr_map.get("title")), quote=True))
        else:
            for k in allowed:
                if k in attr_map and attr_map[k] is not None:
                    v = attr_map[k]
                    if k == "href":
                        v = _safe_url(v)
                        if not v:
                            continue
                    if k in ("colspan", "rowspan"):
                        if not str(v).isdigit():
                            continue
                    parts.append(' %s="%s"' % (k, html_mod.escape(str(v), quote=True)))
        if orig == "a" and attr_map.get("href") and not any(p.strip().startswith("href=") for p in parts):
            # href 被清洗为空：保留文本但去掉链接语义
            tag = "span"
            parts = [p for p in parts if "border-bottom" not in p]
            style = self.theme["em"]
            parts.insert(0, ' style="%s"' % _attr_style(style))
        self.out.append("<%s%s>" % (tag, "".join(parts)))
        cap = ""
        if tag == "img" and attr_map.get("title"):
            cap = '<p style="%s">%s</p>' % (
                _attr_style(self.theme["caption"]),
                html_mod.escape(str(attr_map.get("title"))),
            )
        if cap:
            self.out.append(cap)
        return tag not in _VOID

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.skip:
            if tag in _DROP_CONTENT:
                self.skip += 1
            return
        if tag in _DROP_CONTENT:
            self.skip = 1
            self.dropped.append(tag)
            return
        if tag not in _ALLOWED:
            self.dropped.append(tag)
            return
        pushed = self._emit_start(tag, attrs)
        if pushed:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if self.skip:
            return
        if tag in ("br", "hr", "img") or tag in _ALLOWED:
            self._emit_start(tag, attrs)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skip:
            if tag in _DROP_CONTENT:
                self.skip -= 1
            return
        if tag not in _ALLOWED:
            return
        mapped = {"h1": "h2", "h2": "h2", "h3": "h3", "h4": "h4", "h5": "h4", "h6": "h4"}.get(tag, tag)
        if mapped in _VOID:
            return
        if mapped in self.stack:
            while self.stack:
                top = self.stack.pop()
                self.out.append("</%s>" % top)
                if top == mapped:
                    break
        if self._heading is not None and mapped in ("h2", "h3", "h4"):
            txt = re.sub(r"\s+", " ", self._heading.get("text") or "").strip()
            if txt:
                self.outline.append({"level": self._heading["level"], "text": txt[:120]})
            self._heading = None

    def handle_data(self, data):
        if self.skip:
            return
        text = str(data or "")
        if not text:
            return
        # Python-Markdown 会在块级标签之间输出 "\n" 文本节点。公众号编辑器（草稿箱/粘贴）
        # 会把列表里的换行文本节点转换成空条目 <li><section><br></section></li>，
        # 导致列表项翻倍、序号错乱、多处多余空行。这里在生成阶段剔除标签之间的纯换行空白；
        # <pre> 代码块内的换行是内容，必须保留。
        if "pre" not in self.stack and ("\n" in text or "\r" in text):
            if text.strip() == "":
                return
            # <br /> 后的换行等块间换行一并去掉，避免公众号编辑器生成额外空行/空格
            text = re.sub(r"[\r\n]+", "", text)
        if self._heading is not None:
            self._heading["text"] += text
        self.text_parts.append(text)
        self.out.append(html_mod.escape(text, quote=False))

    def handle_comment(self, data):
        return


# ── Callout 预处理 ─────────────────────────────────────────────────────

_CALLOUT_RE = re.compile(r"^\s*>\s*\[!(NOTE|TIP|WARNING|IMPORTANT|CAUTION)\]\s*$", re.I)
_CALLOUT_TOKEN = "WTCALLOUTTOKEN%dEND"


def _extract_callouts(text):
    lines = str(text or "").splitlines()
    out, callouts = [], []
    i = 0
    while i < len(lines):
        m = _CALLOUT_RE.match(lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue
        kind = m.group(1).upper()
        body = []
        i += 1
        while i < len(lines) and lines[i].lstrip().startswith(">"):
            body.append(re.sub(r"^\s*>\s?", "", lines[i], count=1))
            i += 1
        token = _CALLOUT_TOKEN % len(callouts)
        callouts.append((token, kind, "\n".join(body).strip()))
        out.extend(["", token, ""])
    return "\n".join(out), callouts


def _callout_html(kind, inner_html, theme):
    pal = theme["callout"].get(kind, theme["callout"]["NOTE"])
    label = {"NOTE": "提示", "TIP": "技巧", "WARNING": "注意", "IMPORTANT": "重要", "CAUTION": "警告"}.get(kind, kind)
    return ('<section style="margin:16px 0;padding:12px 14px;background:%s;'
            'border-left:4px solid %s;border-radius:6px;color:%s;">'
            '<p style="margin:0 0 6px;font-size:13px;font-weight:bold;color:%s;">%s</p>'
            '<section style="font-size:15px;line-height:1.8;color:%s;">%s</section></section>'
            % (pal["bg"], pal["border"], pal["color"], pal["border"], label, pal["color"], inner_html))


# ── 对外接口 ───────────────────────────────────────────────────────────



def plain_text_of(md):
    """把 Markdown 粗略转成纯文本（摘要/字数统计用）。"""
    text = str(md or "")
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    # callout 标记（> [!TIP] 等）不是正文内容
    text = re.sub(r"^\s*>\s*\[!(?:NOTE|TIP|WARNING|IMPORTANT|CAUTION)\]\s*$", "", text, flags=re.M | re.I)
    text = re.sub(r"^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+", "", text, flags=re.M)
    text = re.sub(r"[*_~]{1,3}", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", html_mod.unescape(text)).strip()


def _html_to_text(html):
    """把内联 HTML 转成纯文本（用于字数/plain_text，排除标签但保留 callout 正文）。"""
    class _Text(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []

        def handle_data(self, data):
            self.parts.append(data)

    t = _Text()
    try:
        t.feed(str(html or ""))
        t.close()
    except Exception:  # noqa: BLE001
        return re.sub(r"<[^>]+>", "", str(html or ""))
    return re.sub(r"\s+", " ", "".join(t.parts)).strip()


def render_markdown(text, theme="minimal", options=None):
    """Markdown → 公众号内联 HTML。返回 dict(ok/html/outline/plain_text/warnings/theme)。"""
    opts = options or {}
    th = get_theme(theme)
    src = str(text or "").strip()
    if not src:
        return {"ok": True, "theme": th["id"], "theme_name": th["name"], "html": "",
                "html_chars": 0, "outline": [], "plain_text": "", "warnings": [], "chars": 0}
    if _md is None:
        return {"ok": False, "error": "缺少 markdown 依赖，无法排版（请安装 markdown）"}
    # 指令块：:::toc（自动目录）与 :::gallery（图组）；在 Markdown 解析前抽出占位
    if not opts.get("in_callout"):
        if re.search(r"(?m)^\s*:::toc\s*$", src):
            src = re.sub(r"(?m)^\s*:::toc\s*$", "", src)
            opts = dict(opts)
            opts["toc"] = True
    galleries = []
    if not opts.get("in_callout"):
        galleries, src = _extract_galleries(src)
    pre, callouts = _extract_callouts(src)
    try:
        body = _md.markdown(pre, extensions=["extra", "sane_lists", "nl2br", "toc"])
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "Markdown 解析失败：%s" % e}
    in_callout = bool(opts.get("in_callout"))
    parser = _WechatHTML(th, callout=in_callout)
    try:
        parser.feed(body)
        parser.close()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "HTML 清洗失败：%s" % e}
    inner = "".join(parser.out)
    outline = list(parser.outline)
    warnings = []
    if parser.dropped:
        uniq = sorted(set(parser.dropped))
        warnings.append("已移除不兼容/不安全的 HTML 内容：%s" % "、".join(uniq))
    for token, kind, cbody in callouts:
        cres = render_markdown(cbody, th["id"], {"no_wrap": True, "in_callout": True})
        if not cres.get("ok"):
            return cres
        outline.extend(cres.get("outline") or [])
        for w in cres.get("warnings") or []:
            if w not in warnings:
                warnings.append(w)
        ch = _callout_html(kind, cres.get("html") or "", th)
        inner = re.sub(r"<p[^>]*>\s*%s\s*</p>" % re.escape(token), lambda _m, h=ch: h, inner)
        inner = inner.replace(token, "")
    # 图组占位替换（:::gallery ... :::）
    for idx, items in enumerate(galleries):
        ghtml = _gallery_html(items, th)
        token = "WTGALLERYTOKEN%dEND" % idx
        inner = re.sub(r"<p[^>]*>\s*%s\s*</p>" % re.escape(token), lambda _m, h=ghtml: h, inner)
        inner = inner.replace(token, ghtml)
    if not opts.get("no_wrap"):
        parts = []
        follow = str(opts.get("follow") or "").strip()
        if follow:
            parts.append(_follow_html(follow, th))
        if opts.get("toc") and outline:
            parts.append(_toc_html(outline, th, str(opts.get("toc_title") or "目录")))
        parts.append(inner)
        footer = str(opts.get("footer") or "").strip()
        if footer:
            parts.append(_footer_html(footer, th))
        inner = "".join(parts)
    if opts.get("no_wrap"):
        html = inner
    else:
        # 外层用一个无样式 <section> 做保护壳：公众号会清空最外层根节点的 style，
        # 内层容器才能保留主题的字体 / 字号 / 行高 / 字间距 / 颜色 / 断词规则。
        html = '<section><section style="%s">%s</section></section>' % (
            _attr_style(th["container"]), inner)
    # 从最终 HTML 提取纯文本：token 已替换为 callout，正文不丢字也不残留 token
    plain = _html_to_text(inner)
    return {
        "ok": True, "theme": th["id"], "theme_name": th["name"], "html": html,
        "html_chars": len(html), "outline": outline, "plain_text": plain,
        "warnings": warnings, "chars": len(plain),
    }


_GALLERY_BLOCK_RE = re.compile(r"(?ms)^[ \t]*:::gallery[ \t]*\n(.*?)^[ \t]*:::[ \t]*$")
_GALLERY_IMG_RE = re.compile(r"!\[([^\]]*)\]\(\s*([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\s*\)")
_RAW_IMG_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"'][^>]*>", re.I)


def _extract_galleries(src):
    """抽出 :::gallery ... ::: 图组块，返回 (galleries, 替换为占位段落的文本)。

    图组块内每行一个 Markdown 图片（或 <img>）；输出为 2 列内联样式表格（公众号兼容）。
    """
    galleries = []

    def _repl(m):
        body = m.group(1) or ""
        items = []
        for im in _GALLERY_IMG_RE.finditer(body):
            items.append({"alt": im.group(1).strip(), "src": im.group(2).strip()})
        if not items:
            for im in _RAW_IMG_RE.finditer(body):
                items.append({"alt": "", "src": im.group(1).strip()})
        token = "WTGALLERYTOKEN%dEND" % len(galleries)
        galleries.append(items)
        return "\n\n" + token + "\n\n"

    out = _GALLERY_BLOCK_RE.sub(_repl, str(src or ""))
    return galleries, out


def _safe_img_src(src):
    s = str(src or "").strip()
    low = s.lower()
    if low.startswith(("javascript:", "vbscript:", "data:text")):
        return ""
    return s


def _gallery_html(items, th):
    if not items:
        return ""
    pal = th.get("palette") or {}
    muted = pal.get("muted") or "#666666"
    radius = (th.get("spec") or {}).get("radius") or "8px"
    cell_style = _kv(width="50%", padding="4px", vertical_align="top")
    img_style = _kv(width="100%", display="block", border_radius=radius, margin="0")
    cap_style = _kv(margin="4px 0 0", font_size="12px", line_height="1.5", color=muted, text_align="center")
    rows = []
    for i in range(0, len(items), 2):
        pair = items[i:i + 2]
        tds = []
        for it in pair:
            src = _safe_img_src(it.get("src"))
            alt = html_mod.escape(str(it.get("alt") or ""), quote=True)
            if not src:
                continue
            img = '<img src="%s" alt="%s" style="%s">' % (
                html_mod.escape(src, quote=True), alt, _attr_style(img_style))
            cap = ('<p style="%s">%s</p>' % (_attr_style(cap_style),
                                             html_mod.escape(str(it.get("alt") or "")))) if it.get("alt") else ""
            tds.append('<td style="%s">%s%s</td>' % (_attr_style(cell_style), img, cap))
        if len(tds) == 1:
            tds.append('<td style="%s"></td>' % _attr_style(cell_style))
        rows.append("<tr>" + "".join(tds) + "</tr>")
    if not rows:
        return ""
    return ('<section style="%s"><table style="%s">%s</table></section>' % (
        _attr_style(_kv(margin="14px 0", width="100%")),
        _attr_style(_kv(width="100%", border_collapse="collapse")),
        "".join(rows)))


def _follow_html(text, th):
    pal = th.get("palette") or {}
    accent = pal.get("accent") or "#2f6fed"
    bg = pal.get("bg") or "#ffffff"
    text_color = pal.get("text") or "#2c3038"
    inner = html_mod.escape(str(text or "").strip()).replace("\n", "<br>")
    return ('<section style="%s"><span style="%s">▲</span> <span style="%s">%s</span></section>' % (
        _attr_style(_kv(margin="0 0 18px", padding="10px 14px", background=bg,
                        border="1px solid " + accent, border_radius="8px",
                        font_size="14px", line_height="1.7", color=text_color)),
        _attr_style(_kv(color=accent, font_weight="bold")),
        _attr_style(_kv(color=text_color)), inner))


def _footer_html(text, th):
    pal = th.get("palette") or {}
    accent = pal.get("accent") or "#2f6fed"
    muted = pal.get("muted") or "#666666"
    inner = html_mod.escape(str(text or "").strip()).replace("\n", "<br>")
    return ('<section style="%s"><p style="%s">%s</p></section>' % (
        _attr_style(_kv(margin="24px 0 4px", padding="12px 14px", background="#f8fafc",
                        border_left="3px solid " + accent, border_radius="6px")),
        _attr_style(_kv(margin="0", font_size="13px", line_height="1.75", color=muted)), inner))


def _toc_html(outline, th, title="目录"):
    if not outline:
        return ""
    pal = th.get("palette") or {}
    accent = pal.get("accent") or "#2f6fed"
    text = pal.get("text") or "#2c3038"
    lines = []
    for i, it in enumerate(outline, start=1):
        lvl = int(it.get("level") or 2)
        indent = "" if lvl <= 2 else ("&nbsp;" * (2 * min(3, lvl - 2)))
        lines.append('<p style="%s">%s%s%d. %s</p>' % (
            _attr_style(_kv(margin="0 0 4px", font_size="14px", line_height="1.7", color=text)),
            indent, "", i, html_mod.escape(str(it.get("text") or ""))))
    return ('<section style="%s"><p style="%s">%s</p>%s</section>' % (
        _attr_style(_kv(margin="0 0 20px", padding="12px 14px", background="#f8fafc",
                        border="1px solid #e3e8ef", border_radius="8px")),
        _attr_style(_kv(margin="0 0 8px", font_size="15px", font_weight="bold", color=accent)),
        html_mod.escape(title), "".join(lines)))


def strip_leading_title(md, title):
    """正文若以与标题相同的 # 标题开头，排版时去掉，避免与公众号标题字段重复。"""
    text = str(md or "")
    m = re.match(r"^\s*#\s+(.+?)\s*#*\s*(?:\n+|$)", text)
    if m and title and _norm_title(m.group(1)) == _norm_title(title):
        return text[m.end():]
    return text


def _norm_title(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def render_article(article, theme=None, settings=None, strip_title=True):
    content = article.get("content_md")
    if content is None:
        content = article.get("content") or ""
    title = str(article.get("title") or "").strip()
    if strip_title and title:
        content = strip_leading_title(content, title)
    # 显式 theme > 文章自身主题 > 全局默认主题；文章主题永远优先于默认主题
    tid = theme or article.get("theme") or (settings or {}).get("default_theme") or DEFAULT_THEME
    comp = article.get("components") if isinstance(article.get("components"), dict) else {}
    opts = {}
    if comp.get("toc"):
        opts["toc"] = True
    if comp.get("toc_title"):
        opts["toc_title"] = str(comp.get("toc_title"))[:30]
    if comp.get("follow"):
        opts["follow"] = str(comp.get("follow"))[:300]
    if comp.get("footer"):
        opts["footer"] = str(comp.get("footer"))[:300]
    return render_markdown(content, tid, opts or None)


def local_image_srcs(md):
    """提取 Markdown/HTML 中可能是本地路径的图片 src（http(s)/data 除外）。"""
    text = str(md or "")
    srcs = []
    for m in re.finditer(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^)]*[\"'])?\s*\)", text):
        srcs.append(m.group(1))
    for m in re.finditer(r'<img[^>]+src=["\']([^"\']+)["\']', text, flags=re.I):
        srcs.append(m.group(1))
    out = []
    for s in srcs:
        if s.lower().startswith(("http://", "https://", "data:", "//")):
            continue
        if s not in out:
            out.append(s)
    return out
