"""解析层：RSS/Atom、JSON API、HTML 列表 + 详情页模板、JSON-LD；清洗 / 质量门 / 去重指纹 / 分块。

设计取舍：
- 只用标准库（html.parser / xml.etree），不让核心采集依赖第三方解析器；
- 结构化数据优先（JSON-LD），模板选择器只作兜底；模板失效由「字段非空率」观测；
- HTML 选择器只支持单段复合选择器（tag / #id / .class / tag.class.class），够覆盖常见模板，
  复杂站点走 JSON API / RSS 入口而不是把选择器引擎做成半个浏览器。
"""
from __future__ import annotations

import email.utils
import hashlib
import html as html_mod
import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

logger = logging.getLogger("web_crawl.extract")

# 追踪参数：只删明确无内容语义的，含语义词（page/id/p）一个不碰
_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "fbclid", "gclid", "msclkid", "yclid", "mc_cid", "mc_eid", "_hsenc", "_hsmi",
    "spm", "scm", "igshid", "share_token", "from_source", "share_source",
}
_BLOCK_TAGS = {
    "p", "div", "section", "article", "li", "ul", "ol", "blockquote", "pre",
    "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "table", "br", "hr",
}
_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "nav", "footer", "header", "aside", "form", "iframe"}
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_SENTENCE_RE = re.compile(r"[.。!！?？;；]")


# ── URL 归一化 ────────────────────────────────────────────────────────────

def canonical_url(url: str, base: str = "") -> str | None:
    """归一化 URL：绝对化、去 fragment、去追踪参数、参数排序、host 小写。非 http(s) 返回 None。"""
    raw = str(url or "").strip()
    if not raw:
        return None
    if base:
        raw = urljoin(base, raw)
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")]
    pairs.sort()
    return urlunsplit((scheme, host, path, urlencode(pairs), ""))


# ── HTML → 文本 ──────────────────────────────────────────────────────────

def clean_text(raw: str) -> str:
    """HTML/富文本 → 归一化正文文本：去注释/脚本/导航噪音块，块级标签换行，实体解码，压空白。"""
    s = str(raw or "")
    if not s.strip():
        return ""
    s = _COMMENT_RE.sub(" ", s)
    s = re.sub(
        r"<(script|style|noscript|template|svg|nav|footer|header|aside|form|iframe)\b[^>]*>.*?</\1>",
        " ", s, flags=re.S | re.I,
    )
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</?(p|div|section|article|li|ul|ol|blockquote|pre|h[1-6]|tr|table)\b[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_mod.unescape(s)
    s = s.replace("\u00a0", " ").replace("\u200b", "")
    lines = [_WS_RE.sub(" ", ln).strip() for ln in s.splitlines()]
    out = "\n".join(ln for ln in lines if ln)
    return _MULTI_NL_RE.sub("\n\n", out).strip()


# ── 选择器（单段复合：tag / #id / .class / tag.class.class）───────────────

def parse_selector(sel: str) -> dict | None:
    s = str(sel or "").strip()
    if not s:
        return None
    m = re.match(r"^([A-Za-z][A-Za-z0-9-]*)?((?:[.#][A-Za-z0-9_-]+)*)$", s)
    if not m:
        return None
    tag = (m.group(1) or "").lower()
    ident = ""
    classes = []
    for token in re.findall(r"[.#][A-Za-z0-9_-]+", m.group(2) or ""):
        if token.startswith("#"):
            ident = token[1:]
        else:
            classes.append(token[1:])
    if not tag and not ident and not classes:
        return None
    return {"tag": tag, "id": ident, "classes": classes}


def _match(node: dict, sel: dict | None) -> bool:
    if not sel or node is None:
        return False
    if sel["tag"] and node["tag"] != sel["tag"]:
        return False
    if sel["id"] and node.get("id") != sel["id"]:
        return False
    node_classes = set((node.get("class") or "").split())
    return all(c in node_classes for c in sel["classes"])


def _attr_map(attrs) -> dict:
    out = {}
    for k, v in attrs or []:
        out[str(k).lower()] = "" if v is None else str(v)
    return out


class _Capture(HTMLParser):
    """按选择器抽取文本片段与链接、收集 application/ld+json 块。"""

    def __init__(self, selectors, remove_selectors, collect_links=False):
        super().__init__(convert_charrefs=True)
        self.sel_objs = [s for s in (parse_selector(x) for x in selectors or []) if s]
        self.remove_objs = [s for s in (parse_selector(x) for x in remove_selectors or []) if s]
        self.collect_links = collect_links
        self.stack: list[dict] = []
        self.active: list[dict] = []
        self.results: list[str] = []
        self.links: list[dict] = []
        self.jsonld: list[str] = []
        self._ld_buf: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        am = _attr_map(attrs)
        node = {"tag": tag.lower(), "id": am.get("id", ""), "class": am.get("class", "")}
        removing = (self.stack[-1]["removing"] if self.stack else False) or any(
            _match(node, r) for r in self.remove_objs
        ) or (node["tag"] in _SKIP_TAGS and not any(_match(node, s) for s in self.sel_objs))
        frame = {"node": node, "removing": removing, "captures": []}
        self.stack.append(frame)
        if node["tag"] == "script" and "ld+json" in am.get("type", "").lower():
            self._ld_buf = []
            return
        if removing:
            return
        if node["tag"] in _BLOCK_TAGS:
            self._emit("\n")
        if any(_match(node, s) for s in self.sel_objs):
            cap = {
                "depth": len(self.stack),
                "chunks": [],
                "node": node,
                "href": am.get("href", "") if node["tag"] == "a" else "",
            }
            frame["captures"].append(cap)
            self.active.append(cap)

    def handle_startendtag(self, tag, attrs):
        if tag.lower() in ("br", "hr"):
            self._emit("\n")
        elif self.collect_links and tag.lower() == "a":
            am = _attr_map(attrs)
            node = {"tag": "a", "id": am.get("id", ""), "class": am.get("class", "")}
            if any(_match(node, s) for s in self.sel_objs) and am.get("href"):
                self.links.append({"href": am["href"], "text": am.get("title", "")})

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "script" and self._ld_buf is not None:
            self.jsonld.append("".join(self._ld_buf))
            self._ld_buf = None
        # 容错：弹到最近的同名开标签（残缺 HTML 很常见）
        while self.stack and self.stack[-1]["node"]["tag"] != tag:
            self._close_frame()
        if self.stack:
            self._close_frame()
        if tag in _BLOCK_TAGS:
            self._emit("\n")

    def _close_frame(self):
        frame = self.stack.pop()
        for cap in frame["captures"]:
            text = _normalize_fragment("".join(cap["chunks"]))
            if self.collect_links and cap["node"]["tag"] == "a":
                if cap["href"]:
                    self.links.append({"href": cap["href"], "text": text})
            elif text:
                self.results.append(text)
            if cap in self.active:
                self.active.remove(cap)

    def handle_data(self, data):
        if self._ld_buf is not None:
            self._ld_buf.append(data)
            return
        if self.stack and self.stack[-1]["removing"]:
            return
        self._emit(data)

    def _emit(self, text):
        if not text or not self.active:
            return
        for cap in self.active:
            cap["chunks"].append(text)


def _normalize_fragment(text: str) -> str:
    lines = [_WS_RE.sub(" ", ln).strip() for ln in text.splitlines()]
    return _MULTI_NL_RE.sub("\n\n", "\n".join(ln for ln in lines if ln)).strip()


def extract_texts(html_text: str, selectors, remove_selectors=None) -> list[str]:
    """返回所有匹配选择器的元素文本（按出现顺序）。选择器写法不合法时忽略该条。"""
    if not html_text:
        return []
    p = _Capture(selectors, remove_selectors or [])
    try:
        p.feed(html_text)
        p.close()
    except Exception:  # 残缺 HTML 不应拖垮整轮：保留已抽取部分并留痕
        logger.debug("HTML 文本抽取中断（保留已抽取部分）", exc_info=True)
    return p.results


def extract_links(html_text: str, selectors) -> list[dict]:
    """返回匹配选择器的 <a> 链接：[{"href","text"}]。"""
    if not html_text:
        return []
    p = _Capture(selectors, [], collect_links=True)
    try:
        p.feed(html_text)
        p.close()
    except Exception:  # 残缺 HTML：保留已收集的链接并留痕
        logger.debug("HTML 链接抽取中断（保留已收集链接）", exc_info=True)
    return [x for x in p.links if x.get("href")]


def extract_jsonld_blocks(html_text: str) -> list[str]:
    if not html_text:
        return []
    p = _Capture([], [])
    try:
        p.feed(html_text)
        p.close()
    except Exception:  # 残缺 HTML：保留已解析出的 JSON-LD 块并留痕
        logger.debug("JSON-LD 块抽取中断（保留已解析块）", exc_info=True)
    return p.jsonld


_ARTICLE_TYPES = {"article", "newsarticle", "blogposting", "report", "techarticle", "scholarlyarticle"}


def extract_jsonld_article(html_text: str) -> dict:
    """从 JSON-LD 里取文章字段（结构化数据优先于 DOM 模板）。缺失字段留空。"""
    out = {"title": "", "content": "", "published": "", "author": ""}
    for raw in extract_jsonld_blocks(html_text):
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        for node in _walk_jsonld(data):
            types = node.get("@type")
            type_set = {str(t).lower() for t in (types if isinstance(types, list) else [types])}
            if not (type_set & _ARTICLE_TYPES or ("headline" in node and "articleBody" in node)):
                continue
            out["title"] = out["title"] or str(node.get("headline") or node.get("name") or "")
            out["content"] = out["content"] or str(node.get("articleBody") or "")
            out["published"] = out["published"] or str(node.get("datePublished") or "")
            author = node.get("author")
            if isinstance(author, list):
                author = author[0] if author else ""
            if isinstance(author, dict):
                author = author.get("name") or ""
            out["author"] = out["author"] or str(author or "")
            if all(out[k] for k in ("title", "content")):
                return out
    return out


def _walk_jsonld(data):
    if isinstance(data, list):
        for item in data:
            yield from _walk_jsonld(item)
    elif isinstance(data, dict):
        yield data
        graph = data.get("@graph")
        if isinstance(graph, (list, dict)):
            yield from _walk_jsonld(graph)


# ── RSS / Atom ───────────────────────────────────────────────────────────

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _child(el, *names):
    for c in list(el):
        if _local(c.tag) in names:
            return c
    return None


def _child_text(el, *names) -> str:
    for c in list(el):
        if _local(c.tag) in names:
            txt = "".join(c.itertext())
            if txt and txt.strip():
                return txt.strip()
            if (c.text or "").strip():
                return c.text.strip()
            # 自闭合/带属性的链接节点（Atom <link href=.../> 另处理）
    return ""


def parse_feed(text: str) -> tuple[list[dict], str]:
    """解析 RSS 2.0 / Atom 文本。返回 (items, error)；items 字段：title/url/published/author/content_html/summary。"""
    raw = str(text or "").lstrip("\ufeff \t\r\n")
    start = raw.find("<")
    if start > 0:
        raw = raw[start:]
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        return [], f"XML 解析失败：{e}"
    root_name = _local(root.tag)
    if root_name not in ("rss", "feed", "rdf"):
        # 入口地址改版成 HTML 页面（根节点 <html>）时不能当成「空 feed」静默通过——那是模板漂移
        return [], f"入口不是 RSS/Atom 文档（根节点 <{root_name}>）"
    items = []
    entries = [el for el in root.iter() if _local(el.tag) in ("item", "entry")]
    for el in entries:
        link = _child_text(el, "link")
        link_el = _child(el, "link")
        if link_el is not None and not link:
            href = link_el.get("href") or ""
            rel = (link_el.get("rel") or "alternate").lower()
            if href and rel in ("alternate", ""):
                link = href
        if not link:
            # Atom 多 link 场景：再找一遍 rel=alternate
            for c in list(el):
                if _local(c.tag) == "link" and (c.get("rel") or "alternate").lower() in ("alternate", ""):
                    link = c.get("href") or ""
                    if link:
                        break
        content_html = _child_text(el, "encoded", "content")
        summary = _child_text(el, "description", "summary")
        author = _child_text(el, "creator", "author")
        published = _child_text(el, "pubdate", "published", "updated", "date", "created")
        items.append({
            "title": _child_text(el, "title"),
            "url": link,
            "published": published,
            "author": author,
            "content_html": content_html or summary,
            "summary": summary,
            "raw": ET.tostring(el, encoding="unicode"),
        })
    return items, ""


# ── 日期 / 语言 / 指纹 / 分块 ──────────────────────────────────────────────

def parse_epoch(value, unit: str = "auto") -> int | None:
    """各种发布时间 → UTC epoch 秒；无法识别返回 None（不参与时间过滤，但保留正文）。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return _epoch_from_number(float(value), unit)
    s = str(value).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{10,13}", s):
        return _epoch_from_number(float(s), unit)
    iso = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:  # silent-except: 非 ISO 格式 → 交给 RFC822 / 中文日期解析，属预期分支
        pass
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
    except (TypeError, ValueError, IndexError):  # silent-except: 非 RFC822 格式 → 交给正则兜底，无法解析返回 None
        pass
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", s)
    if m:
        try:
            return int(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc).timestamp())
        except ValueError:
            return None
    return None


def _epoch_from_number(n: float, unit: str) -> int | None:
    if n <= 0:
        return None
    if unit == "epoch_ms" or (unit == "auto" and n > 1e11):
        n = n / 1000.0
    return int(n)


def detect_lang(text: str) -> str:
    s = str(text or "")
    if not s:
        return "unknown"
    kana = len(_KANA_RE.findall(s))
    hangul = len(_HANGUL_RE.findall(s))
    cjk = len(_CJK_RE.findall(s))
    letters = len(re.findall(r"[A-Za-z]", s))
    total = kana + hangul + cjk + letters
    if total == 0:
        return "unknown"
    if kana / total > 0.1:
        return "ja"
    if hangul / total > 0.1:
        return "ko"
    if cjk / total > 0.2:
        return "zh"
    return "en"


def _tokens(text: str) -> list[str]:
    """英文/数字按词，中文按二元字组（单字不丢：单字成词时退化为单字）。"""
    s = str(text or "").lower()
    out = re.findall(r"[a-z0-9]+", s)
    for run in re.findall(r"[\u4e00-\u9fff]+", s):
        if len(run) == 1:
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return out


def simhash(text: str) -> int:
    """64 位 SimHash：相同/近似正文（转载、改标题）指纹接近。"""
    toks = _tokens(text)
    if not toks:
        return 0
    weights = [0] * 64
    for tok in toks:
        h = int.from_bytes(hashlib.md5(tok.encode("utf-8")).digest()[:8], "big")
        for bit in range(64):
            weights[bit] += 1 if (h >> bit) & 1 else -1
    out = 0
    for bit in range(64):
        if weights[bit] > 0:
            out |= 1 << bit
    # 有符号 64 位：SQLite INTEGER 上限 2^63-1，指纹按有符号存，比较时统一掩码
    return out - (1 << 64) if out >= (1 << 63) else out


def hamming(a: int, b: int) -> int:
    mask = (1 << 64) - 1
    return ((int(a) & mask) ^ (int(b) & mask)).bit_count()


def chunk_text(text: str, size: int = 600, overlap: int = 80) -> list[str]:
    """按段落打包分块；超长段落按句/硬切，相邻块保留 overlap 字符重叠（避免答案跨块被截断）。"""
    s = str(text or "").strip()
    if not s:
        return []
    paras = [p.strip() for p in re.split(r"\n{1,}", s) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(p) > size:
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.extend(_split_long(p, size, overlap))
            continue
        if not buf:
            buf = p
        elif len(buf) + 1 + len(p) <= size:
            buf += "\n" + p
        else:
            chunks.append(buf)
            tail = buf[-overlap:] if overlap else ""
            buf = (tail + "\n" + p) if tail else p
    if buf:
        chunks.append(buf)
    return [c.strip() for c in chunks if c.strip()]


def _split_long(p: str, size: int, overlap: int) -> list[str]:
    sentences = [x for x in re.split(r"(?<=[.。!！?？;；])", p) if x.strip()]
    if len(sentences) > 1:
        out, buf = [], ""
        for sent in sentences:
            if len(sent) > size:
                if buf:
                    out.append(buf)
                    buf = ""
                out.extend(_hard_split(sent, size, overlap))
            elif not buf or len(buf) + len(sent) <= size:
                buf += sent
            else:
                out.append(buf)
                buf = sent
        if buf:
            out.append(buf)
        return out
    return _hard_split(p, size, overlap)


def _hard_split(s: str, size: int, overlap: int) -> list[str]:
    step = max(1, size - max(0, int(overlap)))
    return [s[i:i + size] for i in range(0, len(s), step)]


def quality_gate(title: str, content: str, min_chars: int = 80) -> tuple[bool, str]:
    """正文质量门：标题/正文非空、正文够长、文字占比像文章（过滤导航/脚本残留）。返回 (ok, reason)。"""
    if not str(title or "").strip():
        return False, "empty_title"
    body = str(content or "").strip()
    if not body:
        return False, "empty_content"
    if len(body) < max(40, int(min_chars or 0)):
        return False, "too_short"
    letters = len(re.findall(r"[\u4e00-\u9fffA-Za-z]", body))
    if letters / len(body) < 0.35:
        return False, "text_ratio_low"
    return True, ""


def is_probably_html(text: str) -> bool:
    head = str(text or "")[:2000].lower()
    return "<html" in head or "<!doctype" in head or "<body" in head or (
        head.count("<") > 5 and head.count(">") > 5
    )
