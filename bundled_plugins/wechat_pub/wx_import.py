# -*- coding: utf-8 -*-
"""微信公众号文章链接导入辅助（wechat_pub）。

职责：
- 抓取 mp.weixin.qq.com 文章 HTML（识别「环境异常 / 链接已过期 / 参数错误」等验证页）；
- 解析标题 / 摘要 / 公众号名 / 发布时间 / 封面图 / 正文；
- 把公众号正文 HTML（含 section/span/strong/img data-src 等常见结构）转成可编辑的 Markdown；
- 下载正文图片并统一转成公众号可上传的 PNG/JPG（≤1MB）。

不依赖项目其他模块，方便单测。
"""
from __future__ import annotations

import html as html_mod
import io
import os
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urlparse

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
_TIMEOUT = 15
_MAX_IMAGE_BYTES = 15 * 1024 * 1024


class WeChatImportError(Exception):
    """导入失败（链接无效 / 验证页 / 解析不到正文等），message 可直接展示给用户。"""


def _clean_text(s):
    s = str(s or "")
    s = re.sub(r"<script[^>]*>.*?</script>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<style[^>]*>.*?</style>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html_mod.unescape(s)
    s = s.replace("\u3000", " ").replace("\xa0", " ").replace("\u200b", "")
    return re.sub(r"\s+", " ", s).strip()


def _meta(html, *names):
    for name in names:
        esc = re.escape(name)
        pats = (
            r'<meta[^>]+(?:property|name|itemprop)\s*=\s*["\']%s["\'][^>]*content\s*=\s*["\']([^"\']*)["\']' % esc,
            r'<meta[^>]+content\s*=\s*["\']([^"\']*)["\'][^>]*(?:property|name|itemprop)\s*=\s*["\']%s["\']' % esc,
        )
        for pat in pats:
            m = re.search(pat, html, re.I | re.S)
            if m and m.group(1).strip():
                return _clean_text(m.group(1))
    return ""


def _js_var(html, *names):
    for name in names:
        pats = (
            r'var\s+%s\s*=\s*["\']([^"\']*)["\']' % re.escape(name),
            r'var\s+%s\s*=\s*htmlDecode\(\s*["\']([^"\']*)["\']\s*\)' % re.escape(name),
            r'var\s+%s\s*=\s*["\']([^"\']*)["\']\s*\.html\(' % re.escape(name),
        )
        for pat in pats:
            m = re.search(pat, html)
            if m and m.group(1).strip():
                return _clean_text(html_mod.unescape(m.group(1)))
    return ""


def _balanced_div(html, open_match):
    """从 <div ...> 起始标签开始，按 div 嵌套找配对的 </div>，返回内部 HTML。"""
    start = open_match.end()
    depth = 1
    for m in re.finditer(r"<div\b[^>]*>|</div\s*>", html[open_match.end():], re.I):
        tag = m.group(0).lower()
        if tag.startswith("</"):
            depth -= 1
            if depth == 0:
                return html[start:open_match.end() + m.start()]
        else:
            depth += 1
    return ""


def _extract_content_html(html):
    # 公众号正文容器：<div class="rich_media_content ..." id="js_content" ...>
    m = re.search(r'<div\b[^>]*\bid\s*=\s*["\']js_content["\'][^>]*>', html, re.I)
    if not m:
        m = re.search(r'<div\b[^>]*class\s*=\s*["\'][^"\']*rich_media_content[^"\']*["\'][^>]*>', html, re.I)
    if m:
        inner = _balanced_div(html, m)
        if inner and inner.strip():
            return inner
    m = re.search(r"<body\b[^>]*>(.*?)</body>", html, re.I | re.S)
    if m:
        return m.group(1)
    return html


# ───────────────────────── HTML → Markdown ─────────────────────────

_SKIP_TAGS = {"script", "style", "noscript", "svg", "canvas", "iframe", "template", "select",
              "textarea", "button", "form", "head"}
_SKIP_PREFIXES = ("mp-", "mpvoice", "mpprofile", "qqmusic", "mpvideosnap")
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
              "param", "source", "track", "wbr"}
_HEADING_LEVEL = {"h1": 2, "h2": 2, "h3": 3, "h4": 4, "h5": 4, "h6": 4}


class _MdParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.buf = ""
        self._stack = []            # [(tag, skip_root_bool)]
        self._skip = 0
        self._in_pre = False
        self._lists = []            # [("ul"|"ol", counter)]
        self._links = []            # href or ""
        self._quote = 0
        self._table_cols = 0
        self._in_table = False
        self._table_row_cells = 0
        self._table_first_row = True
        self._tr_open = False

    # -- 基础写入 --
    def _ensure_newline(self, n):
        if not self.buf:
            return
        want = "\n" * n
        if not self.buf.endswith(want):
            if self.buf.endswith("\n"):
                self.buf += "\n" * max(0, n - 1)
            else:
                self.buf += want

    def _block(self):
        self._ensure_newline(2)

    def _line(self):
        if self.buf and not self.buf.endswith("\n"):
            self.buf += "\n"

    def _append(self, s):
        if not s:
            return
        if not self.buf or self.buf.endswith("\n"):
            s = s.lstrip(" ")
        self.buf += s

    # -- 解析事件 --
    def handle_starttag(self, tag, attrs):
        tag = str(tag or "").lower()
        ad = {str(k).lower(): str(v or "") for k, v in (attrs or [])}
        is_skip_root = False
        if self._skip == 0 and (tag in _SKIP_TAGS or tag.startswith(_SKIP_PREFIXES)):
            self._skip += 1
            is_skip_root = True
        self._stack.append((tag, is_skip_root))
        if self._skip:
            return
        self._start(tag, ad)

    def handle_startendtag(self, tag, attrs):
        tag = str(tag or "").lower()
        ad = {str(k).lower(): str(v or "") for k, v in (attrs or [])}
        if self._skip or tag in _SKIP_TAGS:
            return
        if tag == "br":
            self._append("\n")
        elif tag == "img":
            self._img(ad)
        elif tag == "hr":
            self._block()
            self._append("---")
            self._block()

    def handle_endtag(self, tag):
        tag = str(tag or "").lower()
        found = None
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                found = i
                break
        if found is not None:
            popped = self._stack[found:]
            del self._stack[found:]
            for _t, is_skip_root in reversed(popped):
                if is_skip_root and self._skip > 0:
                    self._skip -= 1
        if self._skip or tag in ("html", "body"):
            return
        self._end(tag)

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_pre:
            self.buf += str(data or "")
            return
        t = re.sub(r"\s+", " ", str(data or ""))
        if not t.strip():
            return
        self._append(t)

    # -- 标签处理 --
    def _img(self, ad):
        src = (ad.get("data-src") or ad.get("data-original") or ad.get("src") or "").strip()
        if not src or src.startswith("data:"):
            return
        if src.startswith("//"):
            src = "https:" + src
        if not src.startswith(("http://", "https://")):
            return
        alt = re.sub(r"[\[\]\r\n]", " ", ad.get("alt") or ad.get("title") or "").strip()
        self._block()
        self._append("![%s](%s)" % (alt, src))
        self._block()

    def _start(self, tag, ad):
        if tag in ("p", "div", "section", "article", "figure", "figcaption", "header", "footer", "main"):
            self._block()
        elif tag in _HEADING_LEVEL:
            self._block()
            self._append("\n" + "#" * _HEADING_LEVEL[tag] + " ")
        elif tag == "br":
            self._append("\n")
        elif tag == "hr":
            self._block()
            self._append("---")
            self._block()
        elif tag == "strong" or tag == "b":
            self._append("**")
        elif tag == "em" or tag == "i":
            self._append("*")
        elif tag in ("del", "s", "strike"):
            self._append("~~")
        elif tag == "code":
            self._append("`")
        elif tag == "pre":
            self._block()
            self._append("```\n")
            self._in_pre = True
        elif tag == "blockquote":
            self._block()
            self._quote += 1
            self._append("> ")
        elif tag in ("ul", "ol"):
            if self._lists and self.buf and not self.buf.endswith("\n"):
                self._line()
            self._lists.append([tag, 0])
        elif tag == "li":
            if self.buf and not self.buf.endswith("\n"):
                self._line()
            indent = "  " * max(0, len(self._lists) - 1)
            if self._lists and self._lists[-1][0] == "ol":
                self._lists[-1][1] += 1
                self._append("%s%d. " % (indent, self._lists[-1][1]))
            else:
                self._append("%s- " % indent)
        elif tag == "img":
            self._img(ad)
        elif tag == "a":
            href = (ad.get("href") or "").strip()
            if href.startswith("//"):
                href = "https:" + href
            if href.startswith(("http://", "https://")):
                self._links.append(href)
                self._append("[")
            else:
                self._links.append("")
        elif tag == "table":
            self._block()
            self._in_table = True
            self._table_first_row = True
            self._table_cols = 0
        elif tag == "tr":
            if self._tr_open:
                self._line()
            self._table_row_cells = 0
            self._tr_open = True
            self._append("|")
        elif tag in ("td", "th") and self._in_table:
            self._append(" ")
            self._table_row_cells += 1
        elif tag == "br":
            self._append("\n")

    def _end(self, tag):
        if tag in ("p", "div", "section", "article", "figure", "figcaption", "header", "footer", "main"):
            self._block()
        elif tag in _HEADING_LEVEL:
            self._block()
        elif tag == "strong" or tag == "b":
            self._append("**")
        elif tag == "em" or tag == "i":
            self._append("*")
        elif tag in ("del", "s", "strike"):
            self._append("~~")
        elif tag == "code":
            self._append("`")
        elif tag == "pre":
            self._in_pre = False
            self._append("\n```")
            self._block()
        elif tag == "blockquote":
            self._quote = max(0, self._quote - 1)
            self._block()
        elif tag in ("ul", "ol"):
            if self._lists:
                self._lists.pop()
            self._block()
        elif tag == "li":
            self._line()
        elif tag == "a":
            href = self._links.pop() if self._links else ""
            if href:
                self._append("](%s)" % href)
            else:
                self._append("]")
        elif tag in ("td", "th") and self._in_table:
            self._append(" |")
        elif tag == "tr":
            self._line()
            if self._in_table and self._table_first_row and self._table_row_cells:
                self._table_cols = self._table_row_cells
                self._append("|" + "---|" * self._table_cols + "\n")
                self._table_first_row = False
            self._tr_open = False
        elif tag == "table":
            self._in_table = False
            self._tr_open = False
            self._block()


def cleanup_markdown(s):
    s = str(s or "")
    s = s.replace("\u200b", "").replace("\ufeff", "").replace("\xa0", " ").replace("\u3000", " ")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    s = re.sub(r"\*\*\s*\*\*", "", s)
    s = re.sub(r"(?<!\*)\*\s+\*(?!\*)", "", s)
    s = re.sub(r"\[\s*\]\([^)]*\)", "", s)
    s = re.sub(r"`\s*`", "", s)
    s = re.sub(r"(?m)^[ \t]*(?:-|\d+\.)\s*$", "", s)
    s = re.sub(r"(?m)^(#{2,4})[ \t]+$", "", s)
    s = re.sub(r"(?m)^\|[ \t|]*\|[ \t]*$", "", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip() + ("\n" if s.strip() else "")


def html_to_markdown(body_html):
    parser = _MdParser()
    try:
        parser.feed(str(body_html or ""))
        parser.close()
    except Exception:  # silent-except: 解析异常时尽量返回已收集内容
        pass
    return cleanup_markdown(parser.buf)


# ───────────────────────── 抓取 / 解析 ─────────────────────────

def validate_wechat_url(url):
    url = str(url or "").strip()
    if not url:
        raise WeChatImportError("缺少微信文章链接 url")
    if not url.startswith(("http://", "https://")):
        raise WeChatImportError("链接格式不正确：需要以 https://mp.weixin.qq.com/ 开头")
    try:
        p = urlparse(url)
    except Exception:
        raise WeChatImportError("链接格式不正确") from None
    host = (p.hostname or "").lower()
    if host != "mp.weixin.qq.com":
        raise WeChatImportError("仅支持微信公众号文章链接（mp.weixin.qq.com），当前链接域名：%s" % (host or "未知"))
    return url


def _detect_block_page(txt):
    head = str(txt or "")[:8000]
    checks = [
        ("环境异常", "微信返回「环境异常」验证页：请在浏览器中打开文章确认可正常访问后重试；若仍失败，可在公众号后台复制正文，或用鲸语 AI 的浏览器工具读取原文。"),
        ("访问过于频繁", "微信提示「访问过于频繁」，请稍后再试。"),
        ("链接已过期", "该微信文章链接已过期（常见于搜狗临时签名链接），请使用公众号永久链接。"),
        ("参数错误", "微信返回「参数错误」：链接可能不完整或已失效。"),
        ("该内容已被发布者删除", "该文章已被发布者删除。"),
        ("此内容因违规无法查看", "该文章因违规无法查看。"),
        ("此内容发送失败无法查看", "该文章无法查看。"),
        ("该公众号已迁移", "该公众号已迁移，文章链接已失效。"),
    ]
    for key, msg in checks:
        if key in head:
            return msg
    return ""


def fetch_wechat_html(url, timeout=_TIMEOUT):
    url = validate_wechat_url(url)
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
    }
    try:
        r = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    except Exception as e:  # noqa: BLE001
        raise WeChatImportError("抓取微信文章失败：%s: %s" % (type(e).__name__, str(e)[:120])) from e
    if r.status_code != 200:
        raise WeChatImportError("抓取微信文章失败：HTTP %s" % r.status_code)
    try:
        r.encoding = "utf-8"
    except Exception:  # silent-except: requests 响应编码为兼容属性，赋值失败不影响后续读取
        pass
    txt = r.text or ""
    if len(txt.strip()) < 200:
        raise WeChatImportError("微信返回内容为空，可能被风控或链接已失效")
    bad = _detect_block_page(txt)
    if bad:
        raise WeChatImportError(bad)
    return txt


def _parse_published(html):
    ts = 0
    for name in ("ct", "create_time", "publish_time"):
        m = re.search(r'var\s+%s\s*=\s*["\']?(\d{10})' % re.escape(name), html)
        if m:
            try:
                ts = int(m.group(1))
                break
            except ValueError:  # silent-except: 时间戳字段非数字时继续尝试下一个字段
                pass
    if ts:
        try:
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
        except (OSError, OverflowError, ValueError):  # silent-except: 时间戳超出平台范围时回退 ISO 发布时间
            pass
    iso = _meta(html, "article:published_time", "og:release_date", "publishdate")
    if iso:
        m = re.search(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})", iso)
        if m:
            return "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return ""


def extract_article(html, url):
    """从公众号文章 HTML 中解析文章字段 + Markdown 正文。失败抛 WeChatImportError。"""
    html = str(html or "")
    title = (_meta(html, "og:title", "twitter:title")
             or _js_var(html, "msg_title")
             or _clean_text(re.search(r'<h1[^>]*id\s*=\s*["\']activity-name["\'][^>]*>(.*?)</h1>', html, re.I | re.S).group(1)
                            if re.search(r'<h1[^>]*id\s*=\s*["\']activity-name["\'][^>]*>(.*?)</h1>', html, re.I | re.S) else "")
             or _clean_text(re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S).group(1)
                            if re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S) else ""))
    title = re.sub(r"\s*[-_|]\s*微信公众平台\s*$", "", str(title or "")).strip()[:80]
    account = (_js_var(html, "nickname")
               or _meta(html, "og:article:author", "author")
               or "")
    m = re.search(r'<strong[^>]*class\s*=\s*["\'][^"\']*profile_nickname[^"\']*["\'][^>]*>(.*?)</strong>', html, re.I | re.S)
    if not account and m:
        account = _clean_text(m.group(1))
    m = re.search(r'<span[^>]*id\s*=\s*["\']js_name["\'][^>]*>(.*?)</span>', html, re.I | re.S)
    if not account and m:
        account = _clean_text(m.group(1))
    account = str(account or "").strip()[:60]
    author = (_js_var(html, "author") or _meta(html, "author") or account).strip()[:40]
    digest = (_meta(html, "og:description", "description") or _js_var(html, "msg_desc") or "").strip()[:120]
    published = _parse_published(html)
    cover_url = (_meta(html, "og:image", "twitter:image") or _js_var(html, "msg_cdn_url") or "").strip()
    body_html = _extract_content_html(html)
    md = html_to_markdown(body_html)
    if len(re.sub(r"\s+", "", md)) < 20:
        raise WeChatImportError("未能从页面中提取到文章正文：页面可能要求微信内打开或已改版，请尝试在浏览器打开后复制正文")
    if not title:
        title = "导入的微信文章"
    return {
        "title": title, "account": account, "author": author, "digest": digest,
        "published_at": published, "cover_url": cover_url, "markdown": md,
        "url": url,
    }


# ───────────────────────── 图片下载 / 规范化 ─────────────────────────

def download_image(url, referer="https://mp.weixin.qq.com/", timeout=10):
    """下载图片，返回 (blob, filename)。失败抛异常。"""
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        raise ValueError("图片地址无效")
    headers = {"User-Agent": UA, "Referer": referer, "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"}
    r = requests.get(u, headers=headers, timeout=timeout, allow_redirects=True)
    if r.status_code != 200:
        raise ValueError("图片 HTTP %s" % r.status_code)
    blob = r.content or b""
    if not blob:
        raise ValueError("图片为空")
    if len(blob) > _MAX_IMAGE_BYTES:
        raise ValueError("图片超过 15MB")
    ctype = str(r.headers.get("Content-Type") or "").lower()
    magic_ok = (blob[:8].startswith(b"\x89PNG\r\n\x1a\n") or blob[:3] == b"\xff\xd8\xff"
                or blob[:6] in (b"GIF87a", b"GIF89a") or blob[:4] == b"RIFF")
    if "image" not in ctype and not magic_ok:
        raise ValueError("返回内容不是图片")
    path = urlparse(str(getattr(r, "url", "") or u)).path
    name = os.path.basename(path) or "wx_image.jpg"
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:60]
    if not os.path.splitext(name)[1]:
        name += ".jpg"
    return blob, name


def normalize_image_for_wechat(blob, filename):
    """转成公众号可上传的 PNG/JPG 且 ≤1MB（Pillow 可用时）。失败则原样返回。"""
    ext = os.path.splitext(str(filename or ""))[1].lower()
    if ext in (".png", ".jpg", ".jpeg") and len(blob) <= 1024 * 1024:
        return blob, filename
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001
        return blob, filename
    try:
        img = Image.open(io.BytesIO(blob))
        if getattr(img, "is_animated", False):
            img.seek(0)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        max_dim = 1600
        if max(img.size) > max_dim:
            scale = max_dim / float(max(img.size))
            img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
        stem = os.path.splitext(str(filename or "wx_image"))[0] or "wx_image"
        data = b""
        for _ in range(6):
            for q in (86, 78, 70, 62, 54, 46, 40):
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=q, optimize=True)
                data = buf.getvalue()
                if len(data) <= 1024 * 1024:
                    return data, stem + ".jpg"
            img = img.resize((max(1, int(img.width * 0.8)), max(1, int(img.height * 0.8))))
        return data, stem + ".jpg"
    except Exception:  # noqa: BLE001
        return blob, filename
