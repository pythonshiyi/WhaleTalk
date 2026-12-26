# -*- coding: utf-8 -*-
"""织网者抽取层：候选求值/转换管道/发现/自愈/质量评分/校验/diff/JSON API 抽取。"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from urllib.parse import urljoin, urlparse

from weaver_util import _SAFE_SCHEMES, norm_text


MIN_HEAL_ROWS = 3


MIN_HEAL_RATE = 0.8


def make_soup(html):
    from bs4 import BeautifulSoup
    try:
        return BeautifulSoup(str(html or ""), "lxml")
    except Exception:  # noqa: BLE001 - lxml 缺失时退回内置解析器
        return BeautifulSoup(str(html or ""), "html.parser")


def extract_main_text(html):
    """提取正文：去脚本/导航/页脚/侧栏，优先 article/main 容器。"""
    soup = make_soup(html)
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "form",
                     "nav", "footer", "header", "aside"]):
        try:
            tag.decompose()
        except Exception:  # noqa: BLE001 - 单个节点销毁失败不阻断正文提取
            continue
    candidates = []
    try:
        nodes = soup.select("article, main, [role=main]")
    except Exception:  # noqa: BLE001 - 选择器异常时回退 body
        nodes = []
    for n in nodes:
        t = norm_text(n.get_text(" ", strip=True))
        if len(t) >= 100:
            candidates.append((len(t), t))
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    node = soup.body or soup
    return norm_text(node.get_text(" ", strip=True))


def _node_value(node, attr):
    attr = str(attr or "text").lower()
    if attr == "text":
        return norm_text(node.get_text(" ", strip=True))
    v = node.get(attr)
    if isinstance(v, (list, tuple)):
        v = " ".join(str(x) for x in v)
    return norm_text(v)


def _strip_label(text, label):
    t = norm_text(text)
    i = t.find(label)
    if i < 0:
        return t
    t = t[:i] + t[i + len(label):]
    return norm_text(t).lstrip("：: -—|").strip()


def _find_anchor(scope, text):
    """找包含锚点文本的最深（文本最短）元素。"""
    hits = []
    for el in scope.find_all(True):
        own = norm_text(el.get_text(" ", strip=True))
        if text in own:
            hits.append((len(own), el))
    if not hits:
        own = norm_text(scope.get_text(" ", strip=True)) if hasattr(scope, "get_text") else ""
        return scope if text in own else None
    hits.sort(key=lambda t: t[0])
    return hits[0][1]


def _eval_css(scope, cand):
    attr = str(cand.get("attr") or "text")
    sel = str(cand.get("selector") or "").strip()
    if not sel:
        return _node_value(scope, attr) if cand.get("self") else ""
    try:
        node = scope.select_one(sel)
    except Exception:  # noqa: BLE001 - 非法选择器视为未命中
        return ""
    if node is None:
        return ""
    return _node_value(node, attr)


def _eval_anchor(scope, cand):
    text = str(cand.get("text") or "").strip()
    if not text:
        return ""
    pick = str(cand.get("pick") or "next").lower()
    el = _find_anchor(scope, text)
    if el is None:
        return ""
    own = norm_text(el.get_text(" ", strip=True))
    if pick == "self":
        val = _strip_label(own, text)
        if val:
            return val
        pick = "next"
    elif pick == "parent":
        p = el.parent
        if p is None:
            return ""
        return _strip_label(norm_text(p.get_text(" ", strip=True)), text)
    elif pick == "prev":
        sib = el.find_previous_sibling()
        if sib is not None:
            return norm_text(sib.get_text(" ", strip=True))
        return _strip_label(own, text)
    # next
    for sib in el.next_siblings:
        if getattr(sib, "name", None):
            v = norm_text(sib.get_text(" ", strip=True))
        else:
            v = norm_text(str(sib))
        if v and v not in ("：", ":", "-", "—", "|", "/"):
            return v
    p = el.parent
    if p is not None:
        nxt = p.find_next_sibling()
        if nxt is not None:
            v = norm_text(nxt.get_text(" ", strip=True))
            if v:
                return v
    return _strip_label(own, text)


def _tokenize_attr(text):
    raw = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text or ""))
    raw = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", raw)
    return [t.lower() for t in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", raw) if t]


def _element_attr_blob(el):
    classes = el.get("class") or []
    if isinstance(classes, str):
        classes = [classes]
    parts = [str(c) for c in classes]
    for key in ("id", "name", "itemprop", "data-testid", "data-test", "aria-label"):
        v = el.get(key)
        if v:
            parts.append(str(v))
    return " ".join(parts)


def _eval_semantic(scope, cand):
    kws = [str(k).strip().lower() for k in (cand.get("keywords") or []) if str(k).strip()]
    if not kws:
        return ""
    attr = str(cand.get("attr") or "text")
    best = None
    for order, el in enumerate(scope.find_all(True)):
        blob_raw = _element_attr_blob(el)
        if not blob_raw:
            continue
        blob = blob_raw.lower()
        tokens = set(_tokenize_attr(blob_raw))
        score_kw = 0
        for k in kws:
            if k.isascii():
                if k in tokens:
                    score_kw = max(score_kw, 3)
                elif k in blob:
                    score_kw = max(score_kw, 1)
            elif k in blob:
                score_kw = max(score_kw, 2)
        if not score_kw:
            continue
        v = _node_value(el, attr)
        if not v:
            continue
        key = (score_kw, -len(v), -order)
        if best is None or key > best[0]:
            best = (key, v)
    return best[1] if best else ""


def _regex_search(pattern, text):
    """安全正则搜索：优先 regex 模块（带超时），否则校验嵌套量词后走 re。"""
    pat = str(pattern or "")
    s = str(text or "")
    if not pat:
        return None
    try:
        import regex as _regex
    except ImportError:
        _regex = None
    if _regex is not None:
        try:
            return _regex.search(pat, s, _regex.S | _regex.I, timeout=0.5)
        except TimeoutError:
            return None
        except _regex.error:
            return None
    if not _regex_safe(pat):
        return None
    try:
        return re.search(pat, s[:100000], re.S | re.I)
    except re.error:
        return None


def _regex_safe(pattern):
    """在无 regex 模块时拒绝嵌套量词（灾难性回溯风险）。"""
    if not isinstance(pattern, str) or not pattern or len(pattern) > 500:
        return False
    try:
        from re import _parser as sre_parse
    except ImportError:  # pragma: no cover - 旧 Python 兜底
        return not re.search(r"\)[+*?{]", pattern)
    try:
        parsed = sre_parse.parse(pattern)
    except Exception:  # noqa: BLE001 - 无法解析视为不安全
        return False

    def walk(node, in_repeat):
        for op, av in node:
            if op in (sre_parse.MAX_REPEAT, sre_parse.MIN_REPEAT):
                if in_repeat:
                    return False
                if not walk(av[2], True):
                    return False
            elif op == sre_parse.SUBPATTERN:
                if not walk(av[3], in_repeat):
                    return False
            elif op == sre_parse.BRANCH:
                for b in av[1]:
                    if not walk(b, in_repeat):
                        return False
            elif op in (sre_parse.ASSERT, sre_parse.ASSERT_NOT):
                if not walk(av[1], in_repeat):
                    return False
        return True

    try:
        return bool(walk(parsed, False))
    except Exception:  # noqa: BLE001 - 解析树异常按不安全处理
        return False


def _eval_regex(scope, cand):
    pat = str(cand.get("pattern") or "")
    if not pat:
        return ""
    if isinstance(scope, dict):
        try:
            text = norm_text(json.dumps(scope, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            text = norm_text(str(scope))
    elif hasattr(scope, "get_text"):
        text = norm_text(scope.get_text(" ", strip=True))
    else:
        text = norm_text(str(scope))
    m = _regex_search(pat, text[:100000])
    if not m:
        return ""
    try:
        return norm_text(m.group(int(cand.get("group", 0))))
    except (IndexError, ValueError):
        return norm_text(m.group(0))


def _json_scalar(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        return norm_text(v)
    try:
        return norm_text(json.dumps(v, ensure_ascii=False, default=str))[:2000]
    except (TypeError, ValueError):
        return norm_text(str(v))


def _eval_json(scope, cand):
    if not isinstance(scope, dict):
        return ""
    path = str(cand.get("path") or cand.get("key") or "").strip()
    return _json_scalar(json_get_path(scope, path))


_EVAL = {
    "css": _eval_css,
    "anchor": _eval_anchor,
    "semantic": _eval_semantic,
    "regex": _eval_regex,
    "json": _eval_json,
}


def eval_candidate(scope, cand):
    if not isinstance(cand, dict):
        return ""
    fn = _EVAL.get(str(cand.get("kind") or "css").lower())
    if fn is None:
        return ""
    try:
        return fn(scope, cand)
    except Exception:  # noqa: BLE001 - 单个候选求值失败不阻断其它候选
        return ""


_TRANSFORM_OPS = (
    "trim", "lower", "upper", "strip_prefix", "strip_suffix", "replace",
    "extract", "number", "date", "slice", "prefix", "suffix", "default",
)


_DATE_FORMATS = (
    "%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S", "%Y年%m月%d日", "%Y-%m-%dT%H:%M:%S",
)


def _regex_sub(pattern, repl, text):
    if not pattern or len(pattern) > 500:
        return text
    try:
        import regex as _regex
        try:
            return _regex.sub(pattern, repl, text, flags=_regex.S | _regex.I, timeout=0.5)
        except (TimeoutError, _regex.error):
            return text
    except ImportError:
        if not _regex_safe(pattern):
            return text
        try:
            return re.sub(pattern, repl, text, flags=re.S | re.I)
        except re.error:
            return text


def _apply_transforms(v, fspec):
    """按字段 transform 管道逐项处理值；空值也执行（用于 default/prefix/suffix）。"""
    val = str(v if v is not None else "")
    if not isinstance(fspec, dict):
        return norm_text(val)
    ops = fspec.get("transform")
    if ops is None:
        ops = fspec.get("transforms")
    if not isinstance(ops, list):
        return norm_text(val)
    for op in ops[:20]:
        if not isinstance(op, dict):
            continue
        name = str(op.get("op") or "").strip().lower()
        if name == "trim":
            val = norm_text(val)
        elif name == "lower":
            val = val.lower()
        elif name == "upper":
            val = val.upper()
        elif name == "strip_prefix":
            p = str(op.get("value") or "")
            if p and val.startswith(p):
                val = val[len(p):]
        elif name == "strip_suffix":
            p = str(op.get("value") or "")
            if p and val.endswith(p):
                val = val[: -len(p)]
        elif name == "replace":
            val = _regex_sub(str(op.get("pattern") or ""), str(op.get("repl") or op.get("value") or ""), val)
        elif name == "extract":
            m = _regex_search(str(op.get("pattern") or ""), val[:10000])
            if m:
                try:
                    val = m.group(int(op.get("group", 1)))
                except (IndexError, ValueError):
                    val = m.group(0)
            else:
                val = ""
        elif name == "number":
            m = re.search(r"-?\d[\d,]*(?:\.\d+)?", val)
            if not m:
                val = ""
            else:
                try:
                    num = float(m.group(0).replace(",", ""))
                    if op.get("decimals") is not None:
                        val = ("%." + str(max(0, min(int(op.get("decimals")), 6))) + "f") % num
                    else:
                        val = str(int(num)) if num.is_integer() else str(num)
                except (ValueError, TypeError):
                    val = ""
        elif name == "date":
            parsed = None
            for fmt in _DATE_FORMATS:
                try:
                    parsed = datetime.strptime(norm_text(val), fmt)
                    break
                except ValueError:
                    continue
            if parsed is not None:
                try:
                    val = parsed.strftime(str(op.get("format") or "%Y-%m-%d"))
                except ValueError:
                    val = parsed.strftime("%Y-%m-%d")
            else:
                val = norm_text(val)
        elif name == "slice":
            try:
                start = int(op.get("start")) if op.get("start") is not None else None
                end = int(op.get("end")) if op.get("end") is not None else None
                val = val[start:end]
            except (TypeError, ValueError):  # silent-except: 非法 slice 参数忽略，保留原值
                pass
        elif name == "prefix":
            if val:
                val = str(op.get("value") or "") + val
        elif name == "suffix":
            if val:
                val = val + str(op.get("value") or "")
        elif name == "default":
            if not norm_text(val):
                val = str(op.get("value") or "")
    return norm_text(val)


def _post_value(v, fspec, base_url):
    v = norm_text(v)
    if not v:
        return ""
    if str((fspec or {}).get("type") or "").lower() == "url" and base_url:
        v = urljoin(base_url, v)
    pat = (fspec or {}).get("regex")
    if pat:
        m = _regex_search(pat, v[:10000])
        if not m:
            return ""
        v = m.group(1) if m.groups() else m.group(0)
    v = _apply_transforms(v, fspec or {})
    return norm_text(v)


def _field_value(block, fspec, base_url):
    """按候选顺序尝试，第一个非空值胜出。返回 (value, 命中候选序号 或 -1)。"""
    fspec = fspec if isinstance(fspec, dict) else {}
    for idx, cand in enumerate(fspec.get("candidates") or []):
        v = eval_candidate(block, cand)
        if not v:
            continue
        v = _post_value(v, fspec, base_url)
        if v:
            return v, idx
    fallback = _apply_transforms("", fspec)
    if fallback:
        return fallback, -1
    return "", -1


def default_fields():
    """通用字段候选（title / link / text），作为配方草稿。"""
    return {
        "title": {"type": "text", "candidates": [
            {"kind": "css", "selector": "h1, h2, h3, h4", "attr": "text"},
            {"kind": "css", "selector": "a[href]", "attr": "text"},
            {"kind": "anchor", "text": "标题", "pick": "next"},
            {"kind": "semantic", "keywords": ["title", "name", "标题", "名称"], "attr": "text"},
        ]},
        "link": {"type": "url", "candidates": [
            {"kind": "css", "selector": "a[href]", "attr": "href"},
        ]},
        "text": {"type": "text", "candidates": [
            {"kind": "css", "self": True, "attr": "text"},
        ]},
    }


def _css_path(el):
    parts = []
    cur = el
    while cur is not None and getattr(cur, "name", None) and cur.name != "html":
        parent = cur.parent
        if parent is None or getattr(parent, "name", None) in (None, "[document]"):
            break
        sibs = parent.find_all(cur.name, recursive=False)
        idx = 1
        for i, c in enumerate(sibs):
            if c is cur:
                idx = i + 1
                break
        parts.append(f"{cur.name}:nth-of-type({idx})")
        cur = parent
    return " > ".join(reversed(parts))


def _css_ident(token):
    s = str(token or "")
    if not s:
        return ""
    if re.match(r"^[A-Za-z_][A-Za-z0-9_-]*$", s):
        return s
    out = []
    for i, ch in enumerate(s):
        if re.match(r"[A-Za-z0-9_-]", ch) and not (i == 0 and ch.isdigit()):
            out.append(ch)
        else:
            out.append("\\" + ch)
    return "".join(out)


def _looks_generated_class(cls):
    s = str(cls or "").strip()
    if not s:
        return True
    if len(s) > 40:
        return True
    if re.search(r"\d{4,}", s):
        return True
    if re.match(r"^(css|sc|jsx|emotion|styled)-", s, re.I):
        return True
    if re.match(r"^[a-z0-9]{12,}$", s):
        return True
    return False


def _selector_matches(soup, sel, blocks):
    try:
        got = soup.select(sel)
    except Exception:  # noqa: BLE001 - 非法选择器
        return False
    return len(got) == len(blocks) and all(a is b for a, b in zip(got, blocks))


def auto_selector(soup, parent, tag, blocks):
    """把启发式发现的列表转成可复用 css 选择器（优先 id/class，最后退回 nth 路径）。"""
    cands = []
    pid = str(parent.get("id") or "").strip()
    if pid and not _looks_generated_class(pid):
        cands.append(f"#{_css_ident(pid)} > {tag}")
    classes = parent.get("class") or []
    if isinstance(classes, str):
        classes = [classes]
    for cls in classes:
        cls = str(cls).strip()
        if cls and not _looks_generated_class(cls):
            cands.append(f".{_css_ident(cls)} > {tag}")
    for attr in ("data-testid", "data-test"):
        val = str(parent.get(attr) or "").strip()
        if val and not re.search(r'["\\\\]', val):
            cands.append(f'{parent.name}[{attr}="{val}"] > {tag}')
    try:
        p = _css_path(parent)
    except Exception:  # noqa: BLE001 - 路径构造失败则只试语义选择器
        p = ""
    if p:
        cands.append(f"{p} > {tag}")
    seen = set()
    for sel in cands:
        if sel in seen:
            continue
        seen.add(sel)
        if _selector_matches(soup, sel, blocks):
            return sel
    return ""


def _is_boilerplate_parent(el, soup):
    names = ("nav", "header", "footer", "aside")
    bad_hint = ("nav", "navbar", "menu", "footer", "header", "sidebar", "breadcrumb", "toolbar", "login")
    cur = el
    depth = 0
    while cur is not None and getattr(cur, "name", None) and cur.name != "[document]" and depth < 6:
        if cur.name in names:
            return True
        classes = cur.get("class") or []
        if isinstance(classes, str):
            classes = [classes]
        attrs = " ".join([str(cur.get("id") or "")] + [str(c) for c in classes])
        tokens = _tokenize_attr(attrs)
        for tok in tokens:
            if any(tok == h or tok.startswith(h) or tok.endswith(h) for h in bad_hint):
                return True
        cur = cur.parent
        depth += 1
    return False


def auto_discover(soup):
    """找页面里重复的兄弟块（列表）。返回 (blocks, 描述, info)。"""
    best = None
    for parent in soup.find_all(True):
        if parent.name in ("html", "head", "body"):
            continue
        if _is_boilerplate_parent(parent, soup):
            continue
        kids = parent.find_all(True, recursive=False)
        if len(kids) < 3:
            continue
        groups = {}
        for k in kids:
            groups.setdefault(k.name, []).append(k)
        for tag, items in groups.items():
            if len(items) < 3:
                continue
            texts = [norm_text(it.get_text(" ", strip=True)) for it in items]
            nonempty = [t for t in texts if len(t) >= 6]
            if len(nonempty) < 3:
                continue
            avg = sum(len(t) for t in nonempty) / float(len(nonempty))
            links = sum(1 for it in items if it.find("a", href=True))
            score = len(items) * min(avg, 160.0) + links * 40.0
            if best is None or score > best[0]:
                best = (score, parent, tag, items)
    if best is None:
        return [], "", {}
    _, parent, tag, items = best
    sel = auto_selector(soup, parent, tag, items)
    desc = f"{parent.name} > {tag}"
    return items, desc, {"parent": parent, "tag": tag, "selector": sel, "score": best[0]}


_JSONLD_SYNONYMS = {
    "title": ("title", "name", "headline"),
    "link": ("link", "url", "href"),
    "text": ("text", "description", "summary"),
    "price": ("price", "lowprice"),
    "author": ("author",),
    "date": ("date", "datepublished"),
    "image": ("image", "imageurl"),
}


def _jsonld_row(item):
    def _s(v):
        if isinstance(v, dict):
            return norm_text(v.get("name") or v.get("@id") or v.get("url") or "")
        if isinstance(v, list):
            return _s(v[0]) if v else ""
        return norm_text(v)

    title = _s(item.get("name") or item.get("headline") or item.get("title"))
    link = _s(item.get("url") or item.get("sameAs"))
    desc = _s(item.get("description") or item.get("summary"))
    price = ""
    offers = item.get("offers")
    if isinstance(offers, dict):
        price = _s(offers.get("price") or offers.get("lowPrice"))
    elif isinstance(offers, list) and offers:
        price = _s(offers[0].get("price") if isinstance(offers[0], dict) else offers[0])
    row = {"title": title, "link": link, "text": desc or title}
    if price:
        row["price"] = price
    for key, src in (("author", "author"), ("date", "datePublished"), ("image", "image")):
        val = _s(item.get(src))
        if val:
            row[key] = val
    for k, v in item.items():
        if not str(k).startswith("@") and isinstance(v, (str, int, float)):
            lk = str(k).lower()
            if lk not in row:
                row[lk] = norm_text(v)
    return row


def _walk_jsonld(obj, out):
    if isinstance(obj, list):
        for x in obj:
            _walk_jsonld(x, out)
        return
    if not isinstance(obj, dict):
        return
    typ = obj.get("@type")
    types = typ if isinstance(typ, list) else [typ]
    if any(str(t or "").lower() == "itemlist" for t in types):
        for el in obj.get("itemListElement") or []:
            item = el.get("item") if isinstance(el, dict) and isinstance(el.get("item"), dict) else el
            if isinstance(item, dict):
                row = _jsonld_row(item)
                if any(row.values()):
                    out.append(row)
        return
    if "@graph" in obj:
        _walk_jsonld(obj["@graph"], out)
    if "mainEntity" in obj:
        _walk_jsonld(obj["mainEntity"], out)


def extract_jsonld(soup):
    rows = []
    try:
        scripts = soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)})
    except Exception:  # noqa: BLE001
        scripts = []
    for tag in scripts:
        raw = tag.string or tag.get_text() or ""
        raw = str(raw).strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        _walk_jsonld(data, rows)
    return rows


def _extract_balanced_json(text, start):
    """从 text[start] 的 { 或 [ 起截取配对 JSON 并解析；失败返回 None。"""
    if start < 0 or start >= len(text) or text[start] not in "[{":
        return None
    open_ch = text[start]
    close_ch = "}" if open_ch == "{" else "]"
    depth = 0
    in_str = False
    esc = False
    limit = min(len(text), start + 2_000_000)
    for i in range(start, limit):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except ValueError:
                    return None
    return None


def _parse_script_json(raw, typ="", sid=""):
    t = str(typ or "").lower()
    if not t or "json" in t:
        try:
            return json.loads(raw)
        except ValueError:  # silent-except: 非纯 JSON 时继续按脚本赋值/JSONP 提取
            pass
    # JS 赋值形式：window.__INITIAL_STATE__ = {...};
    m = re.search(r"__[A-Za-z0-9_]+__\s*=\s*([\[{])", raw)
    if not m:
        return None
    return _extract_balanced_json(raw, m.start(1))


def _embedded_list_rows(obj, depth=0, budget=None):
    """在嵌入 JSON 中寻找最像列表的数组（≥3 条对象且含常见条目字段）。"""
    best = []
    if budget is None:
        budget = [4000]
    if depth > 8 or budget[0] <= 0:
        return best
    budget[0] -= 1
    if isinstance(obj, list):
        dicts = [x for x in obj if isinstance(x, dict)]
        if len(dicts) >= 3 and len(dicts) >= int(len(obj) * 0.6):
            rows = [_jsonld_row(x) for x in dicts[:500]]
            good = sum(1 for r in rows if r.get("title") or r.get("link") or r.get("text"))
            if good >= 3:
                return rows
        for x in obj[:200]:
            if isinstance(x, (dict, list)):
                cand = _embedded_list_rows(x, depth + 1, budget)
                if len(cand) > len(best):
                    best = cand
    elif isinstance(obj, dict):
        for v in list(obj.values())[:300]:
            if isinstance(v, (dict, list)):
                cand = _embedded_list_rows(v, depth + 1, budget)
                if len(cand) > len(best):
                    best = cand
    return best


def extract_embedded_json(soup):
    """兜底读取页面脚本里的嵌入 JSON（__NEXT_DATA__ / window.__INITIAL_STATE__ 等）。"""
    best = []
    try:
        scripts = soup.find_all("script")
    except Exception:  # noqa: BLE001
        scripts = []
    for tag in scripts[:200]:
        typ = str(tag.get("type") or "").lower()
        if "ld+json" in typ:
            continue
        sid = str(tag.get("id") or "")
        raw = tag.string or tag.get_text() or ""
        raw = str(raw).strip()
        if not raw or len(raw) > 2_000_000:
            continue
        data = _parse_script_json(raw, typ, sid)
        if data is None:
            continue
        rows = _embedded_list_rows(data)
        if len(rows) > len(best):
            best = rows
        if len(best) >= 100:
            break
    return best


def _map_structured_rows(rows, fields, base_url):
    items = []
    for r in rows:
        row = {}
        for fname in fields:
            val = _jsonld_field(r, fname)
            if val and str((fields[fname] or {}).get("type") or "").lower() == "url" and base_url:
                val = urljoin(base_url, val)
            row[fname] = val
        items.append(row)
    return items


def _jsonld_field(row, fname):
    name = str(fname or "").strip().lower()
    for cand in _JSONLD_SYNONYMS.get(name, (name,)):
        v = row.get(cand)
        if v not in (None, ""):
            return norm_text(v)
    for k, v in row.items():
        if str(k).lower() == name and v not in (None, ""):
            return norm_text(v)
    return ""


_PATH_TOKEN_RE = re.compile(r"[^.\[\]]+|\[\d+\]")


_JSON_FIELD_ALIASES = {
    "title": ("title", "name", "headline", "subject", "goods_name", "product_name"),
    "link": ("link", "url", "href", "detail_url", "detailurl"),
    "price": ("price", "saleprice", "current_price", "amount"),
    "text": ("text", "description", "summary", "desc", "content", "intro"),
    "image": ("image", "img", "cover", "pic", "picurl", "thumbnail"),
    "date": ("date", "time", "created_at", "createdat", "publish_time", "published_at", "pubdate"),
}


def json_get_path(obj, path):
    """按点号/数组下标路径取值：data.items / data.list[0].name。"""
    if path is None:
        return obj
    s = str(path).strip()
    if not s:
        return obj
    cur = obj
    for tok in _PATH_TOKEN_RE.findall(s):
        if tok.startswith("[") and tok.endswith("]"):
            try:
                idx = int(tok[1:-1])
            except ValueError:
                return None
            if not isinstance(cur, list) or idx < 0 or idx >= len(cur):
                return None
            cur = cur[idx]
        else:
            if not isinstance(cur, dict) or tok not in cur:
                return None
            cur = cur[tok]
    return cur


def _normalize_extract_fields(recipe):
    recipe = recipe if isinstance(recipe, dict) else {}
    source = str(recipe.get("source") or "dom").strip().lower()
    raw_fields = recipe.get("fields") if isinstance(recipe.get("fields"), dict) else {}
    fields = {}
    for fname, fspec in raw_fields.items():
        if isinstance(fspec, str):
            if source == "json_api":
                fields[fname] = {"type": "text", "candidates": [{"kind": "json", "path": fspec}]}
            else:
                fields[fname] = {"type": "text", "candidates": [
                    {"kind": "css", "selector": fspec, "attr": "text"}]}
        elif isinstance(fspec, dict):
            spec = dict(fspec)
            cands = spec.get("candidates")
            if isinstance(cands, list):
                norm = []
                for cand in cands:
                    if isinstance(cand, dict):
                        c = dict(cand)
                        if source == "json_api" and not c.get("kind"):
                            c["kind"] = "json"
                        norm.append(c)
                    elif isinstance(cand, str) and source == "json_api":
                        norm.append({"kind": "json", "path": cand})
                    else:
                        norm.append(cand)
                spec["candidates"] = norm
            elif source == "json_api":
                spec["candidates"] = []
            fields[fname] = spec
        else:
            fields[fname] = {}
    return fields, source


def infer_json_fields(rows):
    """从接口返回的条目样本推断字段（常见别名归一 + 其余标量字段）。"""
    keys = []
    samples = [r for r in (rows or [])[:3] if isinstance(r, dict)]
    for r in samples:
        for k in r.keys():
            ks = str(k)
            if "." in ks or "[" in ks or "]" in ks:
                continue
            if ks not in keys:
                keys.append(ks)
    lower_map = {}
    for k in keys:
        lower_map.setdefault(k.lower(), k)
    fields = {}
    used = set()
    for canon, aliases in _JSON_FIELD_ALIASES.items():
        for alias in aliases:
            key = lower_map.get(alias.lower())
            if key is None or key in used:
                continue
            used.add(key)
            fields[canon] = {"type": "url" if canon == "link" else "text",
                             "candidates": [{"kind": "json", "path": key}]}
            break
    for k in keys:
        if k in used or len(fields) >= 16:
            continue
        scalar = any(isinstance(r, dict) and k in r and not isinstance(r[k], (dict, list))
                     for r in samples)
        if not scalar:
            continue
        typ = "url" if k.lower() in ("url", "link", "href") else "text"
        fields[k[:64]] = {"type": typ, "candidates": [{"kind": "json", "path": k}]}
    return fields


def map_json_rows(rows, fields, base_url=""):
    fields = fields if isinstance(fields, dict) else {}
    items = []
    for blk in rows or []:
        blk = blk if isinstance(blk, dict) else {"value": blk}
        row = {}
        for fname, fspec in fields.items():
            val, _idx = _field_value(blk, fspec or {}, base_url)
            row[fname] = val
        items.append(row)
    return items


def _find_json_candidates(payload):
    """在 JSON 响应中找最像条目列表的数组，返回 [{path,count,score,rows}] 按分数降序。"""
    found = []
    budget = [4000]

    def walk(obj, path, depth):
        if depth > 8 or budget[0] <= 0:
            return
        budget[0] -= 1
        if isinstance(obj, list):
            dicts = [x for x in obj if isinstance(x, dict)]
            if dicts and len(dicts) >= int(len(obj) * 0.6):
                sample = dicts[:50]
                good = 0
                has_url = 0
                for it in sample[:10]:
                    ks = {str(k).lower() for k in it.keys()}
                    if ks & {"name", "title", "headline"}:
                        good += 1
                    if ks & {"url", "link", "href"}:
                        has_url += 1
                if len(dicts) >= 1 and (good or has_url or len(dicts) >= 3):
                    score = min(len(dicts), 200) * 2 + good * 10 + has_url * 6
                    if len(dicts) >= 3:
                        score += 10
                    found.append({"path": path, "count": len(obj), "score": score,
                                  "rows": sample[:50]})
            for i, x in enumerate(obj[:5]):
                if isinstance(x, (dict, list)):
                    sub_path = (path + f"[{i}]") if path else f"[{i}]"
                    walk(x, sub_path, depth + 1)
        elif isinstance(obj, dict):
            for k, v in list(obj.items())[:200]:
                if not isinstance(v, (dict, list)):
                    continue
                ks = str(k)
                if "." in ks or "[" in ks or "]" in ks:
                    continue
                sub_path = (path + "." + ks) if path else ks
                walk(v, sub_path, depth + 1)

    walk(payload, "", 0)
    found.sort(key=lambda c: c.get("score", 0), reverse=True)
    out = []
    seen = set()
    for c in found:
        if c["path"] in seen:
            continue
        seen.add(c["path"])
        out.append(c)
    return out


def build_json_recipe_draft(page_url, api_url, path, rows):
    fields = infer_json_fields(rows)
    if not fields:
        fields = {"value": {"type": "text", "candidates": [{"kind": "json", "path": "value"}]}}
    return {
        "id": "", "name": "", "url": str(api_url or page_url), "source": "json_api",
        "list": {"selector": ""}, "json": {"path": str(path or "")}, "fields": fields,
    }


def extract_json_blocks(payload, recipe, base_url="", max_blocks=None):
    """按 json_api 配方从接口 JSON 抽取条目（结果结构与 extract_blocks 一致）。"""
    recipe = recipe if isinstance(recipe, dict) else {}
    events = []
    if isinstance(payload, (str, bytes)):
        try:
            if isinstance(payload, bytes):
                payload = payload.decode("utf-8", errors="replace")
            payload = json.loads(payload)
        except ValueError:
            return {
                "ok": True, "count": 0, "items": [], "used_list": "json",
                "used_fields": {}, "missing": {}, "events": [{"type": "json_parse_error"}],
                "row_count": 0, "field_counts": {}, "quality": compute_quality([], {}),
            }
    json_spec = recipe.get("json")
    if isinstance(json_spec, str):
        json_spec = {"path": json_spec}
    elif not isinstance(json_spec, dict):
        json_spec = {}
    path = str(json_spec.get("path") or "").strip()
    raw = json_get_path(payload, path) if path else payload
    if not isinstance(raw, list):
        return {
            "ok": True, "count": 0, "items": [], "used_list": "json",
            "used_fields": {}, "missing": {},
            "events": events + [{"type": "json_miss", "path": path}],
            "row_count": 0, "field_counts": {}, "quality": compute_quality([], {}),
        }
    blocks = [x if isinstance(x, dict) else {"value": x} for x in raw if x is not None]
    if max_blocks is not None:
        try:
            cap = max(1, int(max_blocks))
        except (TypeError, ValueError):
            cap = None
        if cap is not None and len(blocks) > cap:
            events.append({"type": "blocks_truncated", "total": len(blocks), "kept": cap})
            blocks = blocks[:cap]
    fields, source = _normalize_extract_fields(recipe)
    if not fields:
        fields = infer_json_fields(blocks[:3]) or {
            "value": {"type": "text", "candidates": [{"kind": "json", "path": "value"}]}}
    items = []
    counts = {f: {} for f in fields}
    samples = {f: {} for f in fields}
    for blk in blocks:
        row = {}
        for fname, fspec in fields.items():
            val, idx = _field_value(blk, fspec or {}, base_url)
            row[fname] = val
            counts[fname][idx] = counts[fname].get(idx, 0) + 1
            if val:
                bucket = samples[fname].setdefault(idx, [])
                if len(bucket) < 3 and val[:100] not in bucket:
                    bucket.append(val[:100])
        items.append(row)
    used_fields = {}
    for fname, cnt in counts.items():
        best_idx, best_n = -1, -1
        for idx in sorted(cnt):
            if cnt[idx] > best_n:
                best_idx, best_n = idx, cnt[idx]
        used_fields[fname] = best_idx
    validation = apply_field_validation(items, fields)
    missing = {f: sum(1 for it in items if not it.get(f)) for f in fields}
    return {
        "ok": True, "count": len(items), "items": items, "used_list": "json",
        "used_fields": used_fields, "missing": missing, "events": events,
        "row_count": len(items), "field_counts": counts, "validation": validation,
        "diagnostics": _build_diagnostics(counts, samples, len(items)),
        "quality": compute_quality(items, fields),
    }


def _parse_date_value(s):
    text = norm_text(s)
    if not text:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def validate_field_value(value, fspec):
    """按字段 validate 规则校验值；返回 (ok, reason)。"""
    spec = fspec.get("validate") if isinstance(fspec, dict) else None
    val = norm_text(value)
    if not val:
        if isinstance(spec, dict) and spec.get("required"):
            return False, "required"
        return True, ""
    if not isinstance(spec, dict) or not spec:
        return True, ""
    t = str(spec.get("type") or "").strip().lower()
    if t == "number":
        try:
            num = float(val.replace(",", ""))
        except ValueError:
            return False, "number"
        if spec.get("min") is not None and num < float(spec["min"]):
            return False, "min"
        if spec.get("max") is not None and num > float(spec["max"]):
            return False, "max"
    elif t == "date":
        if _parse_date_value(val) is None:
            return False, "date"
    elif t == "url":
        if not val.startswith(("http://", "https://")):
            return False, "url"
    elif t == "regex":
        pat = str(spec.get("pattern") or "")
        if pat and not _regex_search(r"\A(?:" + pat + r")\Z", val[:10000]):
            return False, "regex"
    elif t == "enum":
        opts = [str(x) for x in (spec.get("enum") or [])]
        if opts and val not in opts:
            return False, "enum"
    if t != "regex" and spec.get("pattern"):
        pat = str(spec.get("pattern"))
        if not _regex_search(r"\A(?:" + pat + r")\Z", val[:10000]):
            return False, "pattern"
    return True, ""


def apply_field_validation(items, fields):
    """执行字段校验：返回 {字段:{invalid,samples}}；on_fail=clear 时清空无效值。"""
    validation = {}
    if not isinstance(fields, dict):
        return validation
    for fname, fspec in fields.items():
        if not isinstance(fspec, dict) or not isinstance(fspec.get("validate"), dict):
            continue
        spec = fspec.get("validate") or {}
        on_fail = str(spec.get("on_fail") or "keep").lower()
        bucket = None
        for row in items or []:
            if not isinstance(row, dict):
                continue
            ok, _reason = validate_field_value(row.get(fname), fspec)
            if ok:
                continue
            if bucket is None:
                bucket = validation.setdefault(fname, {"invalid": 0, "samples": []})
            bucket["invalid"] += 1
            val = norm_text(row.get(fname))
            if val and len(bucket["samples"]) < 3:
                bucket["samples"].append(val[:100])
            if on_fail == "clear":
                row[fname] = ""
    return validation


def _build_diagnostics(counts, samples, row_count):
    """按字段/候选输出命中诊断：命中数、命中率、示例值。"""
    out = {}
    total = max(1, int(row_count or 0))
    for fname, cnt in (counts or {}).items():
        fout = {}
        for idx, hits in (cnt or {}).items():
            vals = ((samples or {}).get(fname) or {}).get(idx) or []
            fout[str(idx)] = {
                "hits": int(hits or 0),
                "hit_rate": round(int(hits or 0) / float(total), 3),
                "samples": list(vals)[:3],
            }
        out[fname] = fout
    return out


def compute_quality(items, fields, types=None):
    """抽取质量评估：填充率/字段区分度/URL 合法率 + 可疑信号，返回 0-1 score。"""
    rows = [it for it in (items or []) if isinstance(it, dict)]
    n = len(rows)
    report = {"rows": n, "score": 0.0, "fill_rate": 0.0, "fields": {}, "suspicious": []}
    if n == 0:
        report["suspicious"].append("未抽取到条目")
        return report
    fspecs = fields if isinstance(fields, dict) else {}
    fnames = [str(f) for f in fspecs.keys()]
    if not fnames:
        fnames = sorted({str(k) for r in rows[:5] for k in r.keys()})
    types_map = types if isinstance(types, dict) else {}
    fill_rates = []
    for fname in fnames:
        values = [norm_text(r.get(fname)) for r in rows]
        nonempty = [v for v in values if v]
        fill = (len(nonempty) / float(n)) if n else 0.0
        fill_rates.append(fill)
        distinct = len(set(nonempty))
        distinct_ratio = (distinct / float(len(nonempty))) if nonempty else 0.0
        spec = fspecs.get(fname) if isinstance(fspecs.get(fname), dict) else {}
        ftype = str(spec.get("type") or types_map.get(fname) or "").lower()
        valid_rate = 1.0
        if nonempty and ftype == "url":
            good = sum(1 for v in nonempty if v.startswith(("http://", "https://")))
            valid_rate = good / float(len(nonempty))
        report["fields"][fname] = {
            "fill_rate": round(fill, 3), "distinct": distinct,
            "distinct_ratio": round(distinct_ratio, 3), "valid_rate": round(valid_rate, 3),
        }
        if isinstance(spec.get("validate"), dict):
            invalid = sum(1 for v in values if not validate_field_value(v, spec)[0])
            report["fields"][fname]["invalid"] = invalid
            if invalid > 0:
                report["suspicious"].append(f"字段 {fname} 有 {invalid} 行未通过校验")
        if n >= 3 and nonempty and distinct == 1:
            report["suspicious"].append(f"字段 {fname} 所有行值相同")
        if ftype == "url" and nonempty and valid_rate < 0.5:
            report["suspicious"].append(f"字段 {fname} 仅 {int(valid_rate * 100)}% 是合法 URL")
        if n >= 3 and fill < 0.5:
            report["suspicious"].append(f"字段 {fname} 命中率偏低（{int(fill * 100)}%）")
    fill_rate = (sum(fill_rates) / float(len(fill_rates))) if fill_rates else 0.0
    count_factor = 1.0 if n >= 3 else (0.8 if n == 2 else 0.6)
    penalty = 0.1 * len(report["suspicious"])
    score = max(0.0, min(1.0, fill_rate * count_factor - penalty))
    report["fill_rate"] = round(fill_rate, 3)
    report["score"] = round(score, 3)
    return report


def extract_table_draft(soup):
    """识别 HTML 数据表格并生成按表头列名映射的配方草稿。返回 {selector, fields, desc, count} 或 None。"""
    best = None
    for table in soup.find_all("table"):
        try:
            tbody_rows = table.select("tbody > tr")
        except Exception:  # noqa: BLE001
            tbody_rows = []
        has_tbody = bool(tbody_rows)
        if has_tbody:
            rows = tbody_rows
        else:
            all_tr = table.find_all("tr")
            if not all_tr:
                continue
            if all_tr[0].find("th"):
                rows = all_tr[1:]
            else:
                rows = all_tr
        if len(rows) < 2:
            continue
        header_cells = []
        try:
            thead_cells = table.select("thead th, thead td")
        except Exception:  # noqa: BLE001
            thead_cells = []
        if thead_cells:
            header_cells = [norm_text(c.get_text(" ", strip=True)) for c in thead_cells]
        else:
            first_tr = table.find("tr")
            if first_tr is not None and first_tr not in rows and first_tr.find(["th", "td"]):
                header_cells = [norm_text(c.get_text(" ", strip=True))
                                for c in first_tr.find_all(["th", "td"])]
        ncols = 0
        for r in rows:
            ncols = max(ncols, len(r.find_all(["td", "th"], recursive=False)))
        if ncols < 1:
            continue
        while len(header_cells) < ncols:
            header_cells.append(f"col{len(header_cells) + 1}")
        tsels = []
        tid = str(table.get("id") or "").strip()
        if tid and not _looks_generated_class(tid):
            tsels.append("#" + _css_ident(tid))
        classes = table.get("class") or []
        if isinstance(classes, str):
            classes = [classes]
        for cls in classes:
            cls = str(cls).strip()
            if cls and not _looks_generated_class(cls):
                tsels.append("." + _css_ident(cls))
        try:
            tsels.append(_css_path(table))
        except Exception:  # noqa: BLE001  # silent-except: 元素路径生成失败则跳过该候选选择器
            pass
        chosen = ""
        for tsel in tsels:
            cands = []
            if has_tbody:
                cands.append(f"{tsel} > tbody > tr")
            cands.append(f"{tsel} > tr")
            if not has_tbody:
                cands.append(f"{tsel} > tr:not(:first-child)")
            for cand in cands:
                try:
                    got = soup.select(cand)
                except Exception:  # noqa: BLE001
                    continue
                if len(got) == len(rows) and all(a is b for a, b in zip(got, rows)):
                    chosen = cand
                    break
            if chosen:
                break
        if not chosen:
            continue
        fields = {}
        used = set()
        for idx in range(ncols):
            name = header_cells[idx] if idx < len(header_cells) else ""
            name = re.sub(r"\s+", "_", name.strip())[:32] or f"col{idx + 1}"
            base = name
            k = 2
            while name in used:
                name = f"{base}_{k}"
                k += 1
            used.add(name)
            cell_sel = f"td:nth-of-type({idx + 1})"
            is_link = bool(re.search(r"url|link|链接|地址", name, re.I))
            cands = [{"kind": "css", "selector": cell_sel, "attr": "text"}]
            sample_cell = None
            for r in rows[:3]:
                cells = r.find_all(["td", "th"], recursive=False)
                if idx < len(cells):
                    sample_cell = cells[idx]
                    break
            if sample_cell is not None and sample_cell.find("a", href=True):
                cands = [
                    {"kind": "css", "selector": f"td:nth-of-type({idx + 1}) a[href]", "attr": "href"},
                    {"kind": "css", "selector": cell_sel, "attr": "text"},
                ]
            fields[name] = {"type": "url" if is_link else "text", "candidates": cands}
        score = len(rows) * (ncols + 1)
        if best is None or score > best[0]:
            best = (score, {
                "selector": chosen, "fields": fields,
                "desc": f"table（{len(rows)} 行 × {ncols} 列）", "count": len(rows),
            })
    return best[1] if best else None


def extract_blocks(soup, recipe, base_url="", max_blocks=None):
    """按配方抽取列表。多候选回退 + 自愈事件上报。

    返回：
      {ok, count, items, used_list, used_fields, missing, events, row_count, field_counts}
      used_fields: {字段: 本轮多数行命中的候选序号}；-1 表示全空
      field_counts: {字段: {候选序号: 命中行数}}（供自愈护栏合并统计）
    max_blocks: 单页最多处理的条目块数（防超大页面拖垮抽取）；None=不限制
    """
    recipe = recipe if isinstance(recipe, dict) else {}
    events = []
    list_spec = recipe.get("list")
    if isinstance(list_spec, str):
        list_spec = {"selector": list_spec}
    elif not isinstance(list_spec, dict):
        list_spec = {}
    sel = str(list_spec.get("selector") or "").strip()
    blocks = []
    used_list = ""
    if sel:
        try:
            blocks = soup.select(sel)
        except Exception:  # noqa: BLE001
            blocks = []
        if blocks:
            used_list = "selector"
        else:
            events.append({"type": "list_miss", "selector": sel})
    if not blocks:
        blocks, desc, info = auto_discover(soup)
        if blocks:
            used_list = "auto"
            new_sel = info.get("selector") or ""
            events.append({"type": "list_heal", "old": sel, "new": new_sel, "desc": desc})

    fields, source = _normalize_extract_fields(recipe)
    if not fields and source != "json_api":
        fields = default_fields()

    if not blocks:
        for source, extractor in (("jsonld", extract_jsonld),
                                  ("embedded_json", extract_embedded_json)):
            rows = extractor(soup)
            if not rows:
                continue
            items = _map_structured_rows(rows, fields, base_url)
            if any(any(v for v in it.values()) for it in items):
                validation = apply_field_validation(items, fields)
                return {
                    "ok": True, "count": len(items), "items": items,
                    "used_list": source, "used_fields": {f: -1 for f in fields},
                    "missing": {f: sum(1 for it in items if not it.get(f)) for f in fields},
                    "events": events + [{"type": source, "count": len(items)}],
                    "row_count": len(items), "field_counts": {}, "validation": validation,
                    "quality": compute_quality(items, fields),
                }
        return {
            "ok": True, "count": 0, "items": [], "used_list": used_list,
            "used_fields": {f: -1 for f in fields},
            "missing": {f: 0 for f in fields}, "events": events,
            "row_count": 0, "field_counts": {f: {} for f in fields}, "validation": {},
            "quality": compute_quality([], fields),
        }

    total_blocks = len(blocks)
    if max_blocks is not None:
        try:
            cap = max(1, int(max_blocks))
        except (TypeError, ValueError):
            cap = None
        if cap is not None and total_blocks > cap:
            blocks = blocks[:cap]
            events.append({"type": "blocks_truncated", "total": total_blocks, "kept": cap})

    items = []
    counts = {f: {} for f in fields}
    samples = {f: {} for f in fields}
    for blk in blocks:
        row = {}
        for fname, fspec in fields.items():
            val, idx = _field_value(blk, fspec or {}, base_url)
            row[fname] = val
            counts[fname][idx] = counts[fname].get(idx, 0) + 1
            if val:
                bucket = samples[fname].setdefault(idx, [])
                if len(bucket) < 3 and val[:100] not in bucket:
                    bucket.append(val[:100])
        items.append(row)

    used_fields = {}
    for fname, cnt in counts.items():
        best_idx, best_n = -1, -1
        for idx in sorted(cnt):
            if cnt[idx] > best_n:
                best_idx, best_n = idx, cnt[idx]
        used_fields[fname] = best_idx

    validation = apply_field_validation(items, fields)
    missing = {f: sum(1 for it in items if not it.get(f)) for f in fields}
    return {
        "ok": True, "count": len(items), "items": items,
        "used_list": used_list, "used_fields": used_fields,
        "missing": missing, "events": events,
        "row_count": len(items), "field_counts": counts, "validation": validation,
        "diagnostics": _build_diagnostics(counts, samples, len(items)),
        "quality": compute_quality(items, fields),
    }


def merge_extract_results(results):
    """合并多页抽取统计，供跨页统一决策自愈（避免逐页摇摆）。"""
    res = [r for r in (results or []) if isinstance(r, dict)]
    if not res:
        return {"items": [], "count": 0, "row_count": 0, "used_list": "",
                "used_fields": {}, "missing": {}, "events": [], "field_counts": {}}
    row_count = 0
    field_counts = {}
    events = []
    all_miss_list = True
    list_heal = None
    for r in res:
        rows = int(r.get("row_count") or r.get("count") or 0)
        row_count += rows
        if r.get("used_list") == "selector":
            all_miss_list = False
        for fname, cnt in (r.get("field_counts") or {}).items():
            bucket = field_counts.setdefault(fname, {})
            for k, v in (cnt or {}).items():
                try:
                    ik = int(k)
                except (TypeError, ValueError):
                    ik = -1
                bucket[ik] = bucket.get(ik, 0) + int(v or 0)
        for ev in r.get("events") or []:
            if ev.get("type") == "list_heal" and ev.get("new") and list_heal is None:
                list_heal = ev
    if all_miss_list and list_heal is not None:
        events.append(list_heal)
    elif any(r.get("used_list") == "selector" and any(e.get("type") == "list_miss" for e in (r.get("events") or [])) for r in res):
        # 部分页命中、部分页 miss：保留 miss 记录但不自动改列表选择器
        for r in res:
            events.extend(e for e in (r.get("events") or []) if e.get("type") == "list_miss")
    return {
        "items": [], "count": row_count, "row_count": row_count,
        "used_list": "", "used_fields": {}, "missing": {},
        "events": events, "field_counts": field_counts,
    }


def learn_from_result(recipe, result):
    """把本轮成功命中的候选前移（配方自愈），带命中率护栏，返回变化说明列表。"""
    changes = []
    if not isinstance(recipe, dict) or not isinstance(result, dict):
        return changes
    for ev in result.get("events") or []:
        if ev.get("type") == "list_heal" and ev.get("new"):
            lst = recipe.get("list")
            if isinstance(lst, str):
                lst = {"selector": lst}
                recipe["list"] = lst
            elif not isinstance(lst, dict):
                lst = {}
                recipe["list"] = lst
            old = str(lst.get("selector") or "")
            if old != ev["new"]:
                lst["selector"] = ev["new"]
                changes.append(f"列表选择器改为 {ev['new']}（旧：{old or '空'}）")
    rows = int(result.get("row_count") or result.get("count") or 0)
    if rows < MIN_HEAL_ROWS:
        return changes
    fields = recipe.get("fields") if isinstance(recipe.get("fields"), dict) else {}
    counts_all = result.get("field_counts") if isinstance(result.get("field_counts"), dict) else None
    if counts_all is None:
        # 兼容仅提供 used_fields 的旧结构
        counts_all = {}
        for fname, idx in (result.get("used_fields") or {}).items():
            try:
                counts_all[fname] = {int(idx): rows}
            except (TypeError, ValueError):
                continue
    for fname, spec in fields.items():
        if not isinstance(spec, dict):
            continue
        cnt_raw = counts_all.get(fname)
        if not isinstance(cnt_raw, dict):
            continue
        cnt = {}
        for k, v in cnt_raw.items():
            try:
                cnt[int(k)] = int(v or 0)
            except (TypeError, ValueError):
                continue
        if not cnt:
            continue
        total = sum(v for k, v in cnt.items() if k >= 0)
        if total <= 0:
            continue
        hits0 = cnt.get(0, 0)
        promote_idx = None
        for idx in sorted(k for k in cnt if k > 0):
            hits = cnt[idx]
            if hits >= max(MIN_HEAL_ROWS, int(MIN_HEAL_RATE * total + 0.999)) and hits0 == 0:
                promote_idx = idx
                break
        if promote_idx is None:
            continue
        cands = spec.get("candidates") or []
        if promote_idx < len(cands):
            cands.insert(0, cands.pop(promote_idx))
            spec["candidates"] = cands
            changes.append(f"字段 {fname} 首选候选改为原第 {promote_idx} 个（原首选已失效）")
    return changes


_PAGINATION_MODES = ("page", "next", "cursor", "none")


def pagination_mode(recipe):
    recipe = recipe if isinstance(recipe, dict) else {}
    pag = recipe.get("pagination")
    if isinstance(pag, str):
        pag = {"mode": pag}
    if not isinstance(pag, dict):
        return "page"
    mode = str(pag.get("mode") or "page").strip().lower()
    return mode if mode in _PAGINATION_MODES else "page"


def find_next_link(soup, recipe, current_url=""):
    """在页面中找下一页链接（selector / rel=next / 常见下一页文本），返回绝对 URL。"""
    recipe = recipe if isinstance(recipe, dict) else {}
    pag = recipe.get("pagination") if isinstance(recipe.get("pagination"), dict) else {}
    sel = str(pag.get("selector") or "").strip()
    href = ""
    if sel:
        try:
            node = soup.select_one(sel)
        except Exception:  # noqa: BLE001
            node = None
        if node is not None:
            if getattr(node, "name", "") == "a":
                href = node.get("href") or ""
            else:
                a = node.find("a", href=True) if hasattr(node, "find") else None
                href = (a.get("href") or "") if a is not None else ""
    if not href:
        try:
            node = soup.select_one('a[rel="next"], link[rel="next"]')
        except Exception:  # noqa: BLE001
            node = None
        if node is not None:
            href = node.get("href") or ""
    if not href:
        for a in soup.find_all("a", href=True):
            txt = norm_text(a.get_text(" ", strip=True)).lower()
            aria = str(a.get("aria-label") or "").strip().lower()
            rel = " ".join(a.get("rel") or []).lower() if isinstance(a.get("rel"), (list, tuple)) else str(a.get("rel") or "").lower()
            if txt in ("下一页", "下页", "next", "next page", "›", "»", ">") or \
                    aria in ("next", "下一页") or "next" in rel.split():
                href = a.get("href") or ""
                if href:
                    break
    if not href:
        return ""
    return urljoin(current_url, str(href).strip())


def suggest_pagination(soup):
    """discover 时根据页面线索推荐翻页配置；没有明显线索返回 None。"""
    try:
        if soup.select_one('a[rel="next"], link[rel="next"]'):
            return {"mode": "next"}
    except Exception:  # noqa: BLE001  # silent-except: 解析器不支持 select_one 时走链接扫描兜底
        pass
    for a in soup.find_all("a", href=True):
        txt = norm_text(a.get_text(" ", strip=True)).lower()
        aria = str(a.get("aria-label") or "").strip().lower()
        if txt in ("下一页", "下页", "next", "next page", "›", "»") or aria in ("next", "下一页"):
            return {"mode": "next"}
    return None


_CANDIDATE_KINDS = ("css", "anchor", "semantic", "regex", "json")


def validate_recipe(recipe):
    """校验并规范化配方。返回 (normalized_recipe, errors)。"""
    errors = []
    if not isinstance(recipe, dict):
        return {}, ["recipe 必须是对象"]
    r = dict(recipe)
    source = str(r.get("source") or "dom").strip().lower()
    if source not in ("dom", "json_api"):
        errors.append("source 只支持 dom / json_api")
        source = "dom"
    r["source"] = source
    url = str(r.get("url") or "").strip()
    if not url:
        errors.append("缺少 url")
    else:
        try:
            u = urlparse(url.replace("{page}", "1"))
        except ValueError:
            u = None
        if not u or str(u.scheme or "").lower() not in _SAFE_SCHEMES or not u.hostname:
            errors.append("url 必须是 http/https 地址（可用 {page} 占位）")
        elif len(url) > 2000:
            errors.append("url 过长（≤2000）")
    r["url"] = url[:2000]
    name = str(r.get("name") or "").strip()
    r["name"] = (name or url)[:120]
    r["auth"] = str(r.get("auth") or "").strip()[:64]
    if r.get("pages") is not None:
        r["pages"] = str(r.get("pages"))[:200]
    pag = r.get("pagination")
    if isinstance(pag, str):
        pag = {"mode": pag}
    if pag is not None:
        if not isinstance(pag, dict):
            errors.append("pagination 必须是对象或模式字符串")
        else:
            mode = str(pag.get("mode") or "page").strip().lower()
            if mode not in _PAGINATION_MODES:
                errors.append(f"pagination.mode 非法：{mode}（支持 {'/'.join(_PAGINATION_MODES)}）")
                mode = "page"
            npag = {"mode": mode}
            psel = str(pag.get("selector") or "").strip()
            if len(psel) > 500:
                errors.append("pagination.selector 过长（≤500）")
            npag["selector"] = psel[:500]
            for k in ("cursor_path", "has_more_path", "cursor_param", "start_cursor"):
                v = str(pag.get(k) or "").strip()
                if v:
                    if len(v) > 300:
                        errors.append(f"pagination.{k} 过长（≤300）")
                    npag[k] = v[:300]
            r["pagination"] = npag
    req = r.get("request")
    if isinstance(req, str):
        req = {"method": req}
    if req is not None:
        if not isinstance(req, dict):
            errors.append("request 必须是对象或方法字符串")
            req = {}
        method = str(req.get("method") or "GET").strip().upper()
        if method not in ("GET", "POST"):
            errors.append(f"request.method 非法：{method}（支持 GET/POST）")
            method = "GET"
        ct = str(req.get("content_type") or "json").strip().lower()
        if ct not in ("json", "form"):
            errors.append(f"request.content_type 非法：{ct}（支持 json/form）")
            ct = "json"
        nreq = {"method": method, "content_type": ct}
        req_headers = req.get("headers")
        if req_headers is not None:
            nh = {}
            if not isinstance(req_headers, dict):
                errors.append("request.headers 必须是对象")
            else:
                for hk, hv in list(req_headers.items())[:40]:
                    k = str(hk or "").strip()
                    v = str(hv if hv is not None else "")
                    if not k:
                        continue
                    if k.lower() in ("cookie", "host", "content-length"):
                        errors.append(f"request.headers 不允许设置 {k}（Cookie 请用登录态档案）")
                        continue
                    if any(ch in k or ch in v for ch in ("\r", "\n")):
                        errors.append(f"request.headers 的 {k} 含非法换行")
                        continue
                    if len(k) > 100 or len(v) > 2000:
                        errors.append(f"request.headers 的 {k} 过长")
                        continue
                    nh[k[:100]] = v[:2000]
                if len(req_headers) > 40:
                    errors.append("request.headers 过多（≤40）")
            if nh:
                nreq["headers"] = nh
        body = req.get("body")
        if method == "POST" and body is not None:
            if not isinstance(body, (dict, list, str, int, float, bool)):
                errors.append("request.body 必须是对象/数组/标量/字符串")
            else:
                try:
                    dump = json.dumps(body, ensure_ascii=False)
                except (TypeError, ValueError):
                    dump = ""
                    errors.append("request.body 不是可序列化 JSON")
                if len(dump) > 200000:
                    errors.append("request.body 过大（序列化后 ≤200KB）")
                else:
                    nreq["body"] = body
        elif method == "POST":
            nreq["body"] = {}
        r["request"] = nreq
    acts = r.get("actions")
    if acts is not None:
        if not isinstance(acts, list):
            errors.append("actions 必须是数组")
            r.pop("actions", None)
        else:
            if len(acts) > 20:
                errors.append("actions 过多（≤20）")
            na = []
            allowed_actions = ("click", "wait_selector", "wait_ms", "scroll", "fill", "select")
            for ai, act in enumerate(acts[:20]):
                if not isinstance(act, dict):
                    errors.append(f"actions 第 {ai + 1} 项必须是对象")
                    continue
                at = str(act.get("type") or "").strip().lower()
                if at not in allowed_actions:
                    errors.append(f"actions 第 {ai + 1} 项 type 非法：{at or '（空）'}")
                    continue
                o = {"type": at}
                if at in ("click", "wait_selector", "fill", "select"):
                    sel = str(act.get("selector") or "").strip()
                    if not sel:
                        errors.append(f"actions 第 {ai + 1} 项缺少 selector")
                        continue
                    if len(sel) > 500:
                        errors.append(f"actions 第 {ai + 1} 项 selector 过长（≤500）")
                        continue
                    o["selector"] = sel[:500]
                if at in ("fill", "select"):
                    o["value"] = str(act.get("value") if act.get("value") is not None else "")[:500]
                if at in ("wait_selector", "click", "fill", "select") and act.get("timeout_ms") is not None:
                    try:
                        o["timeout_ms"] = max(100, min(int(act.get("timeout_ms")), 15000))
                    except (TypeError, ValueError):  # silent-except: 非法 timeout_ms 忽略，沿用默认超时
                        pass
                if at == "wait_ms":
                    try:
                        o["ms"] = max(0, min(int(act.get("ms") or 0), 15000))
                    except (TypeError, ValueError):
                        o["ms"] = 0
                if at == "scroll":
                    try:
                        o["times"] = max(1, min(int(act.get("times") or 1), 10))
                    except (TypeError, ValueError):
                        o["times"] = 1
                    try:
                        o["ms"] = max(0, min(int(act.get("ms") or 400), 3000))
                    except (TypeError, ValueError):
                        o["ms"] = 400
                na.append(o)
            if na:
                r["actions"] = na
            else:
                r.pop("actions", None)
    alert_rules, alert_errs = normalize_alert_rules(r.get("alert"))
    if alert_errs:
        errors.extend(alert_errs)
    if alert_rules:
        r["alert"] = alert_rules
    else:
        r.pop("alert", None)
    if r.get("render_wait_selector") is not None:
        r["render_wait_selector"] = str(r.get("render_wait_selector") or "").strip()[:200]
    rend = r.get("render")
    if isinstance(rend, dict):
        nrend = dict(rend)
        ws = str(nrend.get("wait_selector") or "").strip()
        nrend["wait_selector"] = ws[:200]
        r["render"] = nrend
    if r.get("retention_runs") is not None:
        try:
            r["retention_runs"] = max(1, min(int(r.get("retention_runs")), 500))
        except (TypeError, ValueError):
            errors.append("retention_runs 必须是整数（1-500）")
            r.pop("retention_runs", None)
    tags = r.get("tags")
    if tags is None:
        norms_tags = []
    elif isinstance(tags, str):
        norms_tags = [t.strip() for t in re.split(r"[,;，\s]+", tags) if t.strip()]
    elif isinstance(tags, (list, tuple)):
        norms_tags = [str(t).strip() for t in tags if str(t).strip()]
    else:
        errors.append("tags 必须是数组或字符串")
        norms_tags = []
    if len(norms_tags) > 10:
        errors.append("tags 过多（≤10）")
        norms_tags = norms_tags[:10]
    r["tags"] = [t[:32] for t in norms_tags]
    for key in ("ignore_fields", "ignore_patterns"):
        v = r.get(key) if key in r else None
        if v is None:
            continue
        if isinstance(v, str):
            parts = [x.strip() for x in re.split(r"[,;\s]+", v) if x.strip()]
        elif isinstance(v, (list, tuple)):
            parts = [str(x).strip() for x in v if str(x).strip()]
        else:
            errors.append(f"{key} 必须是数组或字符串")
            parts = []
        if len(parts) > 100:
            errors.append(f"{key} 条目过多（≤100）")
            parts = parts[:100]
        r[key] = [p[:200] for p in parts]
    lst = r.get("list")
    if isinstance(lst, str):
        lst = {"selector": lst}
    elif lst is None:
        lst = {"selector": ""}
    elif not isinstance(lst, dict):
        errors.append("list 必须是对象或字符串")
        lst = {"selector": ""}
    sel = str(lst.get("selector") or "").strip()
    if len(sel) > 1000:
        errors.append("list.selector 过长（≤1000）")
    r["list"] = {"selector": sel[:1000]}
    if source == "json_api":
        js = r.get("json")
        if isinstance(js, str):
            js = {"path": js}
        elif js is None:
            js = {"path": ""}
        elif not isinstance(js, dict):
            errors.append("json 必须是对象或字符串路径")
            js = {"path": ""}
        jpath = str(js.get("path") or "").strip()
        if len(jpath) > 300:
            errors.append("json.path 过长（≤300）")
        r["json"] = {"path": jpath[:300]}
    fields = r.get("fields")
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except ValueError:
            errors.append("fields 不是合法 JSON")
            fields = None
    if fields is None or fields == {}:
        fields = {} if source == "json_api" else default_fields()
    if not isinstance(fields, dict):
        errors.append("fields 必须是对象")
        fields = {} if source == "json_api" else default_fields()
    if len(fields) > 50:
        errors.append("fields 字段过多（≤50）")
        fields = dict(list(fields.items())[:50])
    norm_fields = {}
    for fname, fspec in fields.items():
        fname = str(fname or "").strip()
        if not fname:
            errors.append("存在空字段名")
            continue
        if isinstance(fspec, str):
            if source == "json_api":
                fspec = {"type": "text", "candidates": [{"kind": "json", "path": fspec}]}
            else:
                fspec = {"type": "text", "candidates": [
                    {"kind": "css", "selector": fspec, "attr": "text"}]}
        if not isinstance(fspec, dict):
            errors.append(f"字段 {fname} 定义必须是对象")
            continue
        spec = dict(fspec)
        if "type" in spec and str(spec.get("type") or "").lower() not in ("text", "url"):
            errors.append(f"字段 {fname} 的 type 只支持 text/url")
        spec["type"] = str(spec.get("type") or "text").lower()
        tr = spec.get("transform") if "transform" in spec else spec.get("transforms")
        if tr is not None:
            if not isinstance(tr, list):
                errors.append(f"字段 {fname} 的 transform 必须是数组")
            else:
                if len(tr) > 20:
                    errors.append(f"字段 {fname} 的 transform 过多（≤20）")
                norm_tr = []
                for ti, op in enumerate(tr[:20]):
                    if not isinstance(op, dict):
                        errors.append(f"字段 {fname} 第 {ti + 1} 个 transform 必须是对象")
                        continue
                    name = str(op.get("op") or "").strip().lower()
                    if name not in _TRANSFORM_OPS:
                        errors.append(f"字段 {fname} transform op 非法：{name or '（空）'}")
                        continue
                    o = dict(op)
                    o["op"] = name
                    if name in ("replace", "extract"):
                        pat = str(o.get("pattern") or "")
                        if not pat:
                            errors.append(f"字段 {fname} 的 {name} transform 缺少 pattern")
                            continue
                        if len(pat) > 500:
                            errors.append(f"字段 {fname} 的 {name} pattern 过长（≤500）")
                            continue
                        o["pattern"] = pat[:500]
                    if name in ("strip_prefix", "strip_suffix", "prefix", "suffix", "default"):
                        o["value"] = str(o.get("value") or "")[:500]
                    if name == "slice":
                        for k in ("start", "end"):
                            if k in o and o.get(k) is not None:
                                try:
                                    o[k] = int(o[k])
                                except (TypeError, ValueError):
                                    errors.append(f"字段 {fname} 的 slice {k} 必须是整数")
                                    o.pop(k, None)
                    if name == "number" and op.get("decimals") is not None:
                        try:
                            o["decimals"] = max(0, min(int(op.get("decimals")), 6))
                        except (TypeError, ValueError):
                            o.pop("decimals", None)
                    norm_tr.append(o)
                spec["transform"] = norm_tr
            spec.pop("transforms", None)
        val_spec = spec.get("validate")
        if isinstance(val_spec, str):
            val_spec = {"type": val_spec}
        if val_spec is not None:
            if not isinstance(val_spec, dict):
                errors.append(f"字段 {fname} 的 validate 必须是对象或类型字符串")
            else:
                nv = {}
                if val_spec.get("required"):
                    nv["required"] = True
                vt = str(val_spec.get("type") or "").strip().lower()
                if vt:
                    if vt not in ("number", "date", "url", "regex", "enum"):
                        errors.append(f"字段 {fname} validate.type 非法：{vt}")
                    else:
                        nv["type"] = vt
                pat = str(val_spec.get("pattern") or "")
                if pat:
                    if len(pat) > 300:
                        errors.append(f"字段 {fname} validate.pattern 过长（≤300）")
                        pat = pat[:300]
                    nv["pattern"] = pat
                if nv.get("type") == "regex" and not pat:
                    errors.append(f"字段 {fname} validate.type=regex 需要 pattern")
                if nv.get("type") == "enum":
                    en = val_spec.get("enum")
                    if isinstance(en, str):
                        en = [x.strip() for x in re.split(r"[,;，\s]+", en) if x.strip()]
                    if not isinstance(en, list) or not [x for x in en if str(x).strip()]:
                        errors.append(f"字段 {fname} validate.type=enum 需要非空 enum")
                    else:
                        nv["enum"] = [str(x).strip()[:100] for x in en if str(x).strip()][:50]
                for k in ("min", "max"):
                    if val_spec.get(k) is not None:
                        try:
                            nv[k] = float(val_spec[k])
                        except (TypeError, ValueError):
                            errors.append(f"字段 {fname} validate.{k} 必须是数字")
                of = str(val_spec.get("on_fail") or "keep").strip().lower()
                if of not in ("keep", "clear"):
                    errors.append(f"字段 {fname} validate.on_fail 只支持 keep/clear")
                    of = "keep"
                nv["on_fail"] = of
                spec["validate"] = nv
        cands = spec.get("candidates")
        if cands is None:
            spec["candidates"] = []
        elif not isinstance(cands, list):
            errors.append(f"字段 {fname} 的 candidates 必须是数组")
            spec["candidates"] = []
        else:
            if len(cands) > 20:
                errors.append(f"字段 {fname} 候选过多（≤20）")
            clean = []
            for ci, cand in enumerate(cands[:20]):
                if not isinstance(cand, dict):
                    errors.append(f"字段 {fname} 第 {ci + 1} 个候选必须是对象")
                    continue
                kind = str(cand.get("kind") or ("json" if source == "json_api" else "css")).lower()
                if kind not in _CANDIDATE_KINDS:
                    errors.append(f"字段 {fname} 第 {ci + 1} 个候选 kind 非法：{kind}")
                    continue
                if source == "json_api" and kind in ("css", "anchor", "semantic"):
                    errors.append(f"字段 {fname} 第 {ci + 1} 个候选 kind={kind} 不适用于 json_api（请用 json/regex）")
                    continue
                c = dict(cand)
                c["kind"] = kind
                if kind == "json":
                    jp = str(c.get("path") or c.get("key") or "").strip()
                    if not jp:
                        errors.append(f"字段 {fname} 的 json 候选缺少 path")
                        continue
                    if len(jp) > 300:
                        errors.append(f"字段 {fname} 的 json path 过长（≤300）")
                        continue
                    c["path"] = jp[:300]
                    c.pop("key", None)
                if kind == "regex":
                    pat = str(c.get("pattern") or "")
                    if not pat:
                        errors.append(f"字段 {fname} 的 regex 候选缺少 pattern")
                        continue
                    if len(pat) > 500:
                        errors.append(f"字段 {fname} 的 regex pattern 过长（≤500）")
                        continue
                if kind == "css":
                    sel_c = str(c.get("selector") or "").strip()
                    if not sel_c and not c.get("self"):
                        errors.append(f"字段 {fname} 的 css 候选缺少 selector 或 self=true")
                        continue
                    if len(sel_c) > 1000:
                        errors.append(f"字段 {fname} 的 css selector 过长（≤1000）")
                        continue
                if kind == "anchor" and not str(c.get("text") or "").strip():
                    errors.append(f"字段 {fname} 的 anchor 候选缺少 text")
                    continue
                if kind == "semantic":
                    kws = c.get("keywords")
                    if not isinstance(kws, list) or not [k for k in kws if str(k).strip()]:
                        errors.append(f"字段 {fname} 的 semantic 候选缺少 keywords")
                        continue
                clean.append(c)
            spec["candidates"] = clean
        norm_fields[fname[:64]] = spec
    r["fields"] = norm_fields
    return r, errors


def _cand_brief(cand):
    if not isinstance(cand, dict):
        return str(cand)
    kind = str(cand.get("kind") or "css")
    if kind == "css":
        return f"css:{cand.get('selector') or 'self'}"
    if kind == "json":
        return f"json:{cand.get('path') or ''}"
    if kind == "anchor":
        return f"anchor:{cand.get('text') or ''}/{cand.get('pick') or 'next'}"
    if kind == "semantic":
        return "semantic:" + ",".join(str(k) for k in (cand.get("keywords") or []))
    if kind == "regex":
        return f"regex:{cand.get('pattern') or ''}"
    return kind


def describe_recipe_changes(old, new):
    """对比两个配方，返回可读的变更说明列表（用于历史版本 diff）。"""
    changes = []
    if not isinstance(old, dict) or not isinstance(new, dict):
        return ["配方结构非法"]
    for key in ("url", "source", "pages", "auth"):
        a, b = str(old.get(key) or ""), str(new.get(key) or "")
        if a != b:
            changes.append(f"{key}: {a or '空'} → {b or '空'}")
    for key in ("list", "json", "pagination", "ignore_fields", "ignore_patterns"):
        a = json.dumps(old.get(key) or {}, ensure_ascii=False, sort_keys=True)
        b = json.dumps(new.get(key) or {}, ensure_ascii=False, sort_keys=True)
        if a != b:
            changes.append(f"{key}: {a[:120]} → {b[:120]}")
    old_fields = old.get("fields") if isinstance(old.get("fields"), dict) else {}
    new_fields = new.get("fields") if isinstance(new.get("fields"), dict) else {}
    for fname in sorted(set(old_fields) | set(new_fields)):
        if fname not in old_fields:
            changes.append(f"新增字段 {fname}")
            continue
        if fname not in new_fields:
            changes.append(f"移除字段 {fname}")
            continue
        a = old_fields.get(fname) if isinstance(old_fields.get(fname), dict) else {}
        b = new_fields.get(fname) if isinstance(new_fields.get(fname), dict) else {}
        if str(a.get("type") or "") != str(b.get("type") or ""):
            changes.append(f"字段 {fname} type: {a.get('type') or 'text'} → {b.get('type') or 'text'}")
        ca = [_cand_brief(c) for c in (a.get("candidates") or [])]
        cb = [_cand_brief(c) for c in (b.get("candidates") or [])]
        if ca != cb:
            changes.append(f"字段 {fname} 候选: {ca} → {cb}")
        ta = json.dumps(a.get("transform") or a.get("transforms") or [], ensure_ascii=False, sort_keys=True)
        tb = json.dumps(b.get("transform") or b.get("transforms") or [], ensure_ascii=False, sort_keys=True)
        if ta != tb:
            changes.append(f"字段 {fname} transform: {ta[:100]} → {tb[:100]}")
    return changes


def normalize_alert_rules(raw):
    """校验并规范化告警规则（配方 alert 或 monitor 参数 alert）。返回 (rules, errors)。"""
    if raw is None:
        return None, []
    if not isinstance(raw, dict):
        return None, ["alert 必须是对象"]
    errors = []
    rules = {}
    for k in ("min_added", "min_removed", "min_changed"):
        if raw.get(k) is not None:
            try:
                rules[k] = max(0, min(int(raw[k]), 100000))
            except (TypeError, ValueError):
                errors.append(f"alert.{k} 必须是非负整数")
    fields = raw.get("fields")
    if fields is not None:
        if isinstance(fields, str):
            fields = [x.strip() for x in re.split(r"[,;，\s]+", fields) if x.strip()]
        if not isinstance(fields, list):
            errors.append("alert.fields 必须是数组或字符串")
        else:
            rules["fields"] = [str(x).strip()[:64] for x in fields if str(x).strip()][:50]
    contains = raw.get("contains")
    if contains is not None:
        if isinstance(contains, str):
            contains = {"pattern": contains}
        if not isinstance(contains, dict) or not str(contains.get("pattern") or "").strip():
            errors.append("alert.contains 需要 pattern")
        else:
            pat = str(contains.get("pattern")).strip()
            if len(pat) > 200:
                errors.append("alert.contains.pattern 过长（≤200）")
                pat = pat[:200]
            rules["contains"] = {
                "field": str(contains.get("field") or "").strip()[:64],
                "pattern": pat,
            }
    nc = raw.get("numeric_change")
    if nc is not None:
        if not isinstance(nc, dict) or not str(nc.get("field") or "").strip():
            errors.append("alert.numeric_change 需要 field")
        else:
            try:
                pct = float(nc.get("min_pct") if nc.get("min_pct") is not None else 0)
            except (TypeError, ValueError):
                errors.append("alert.numeric_change.min_pct 必须是数字")
                pct = 0.0
            rules["numeric_change"] = {
                "field": str(nc.get("field")).strip()[:64],
                "min_pct": max(0.0, pct),
            }
    if not rules and not errors:
        return None, []
    return rules, errors


def _to_number(v):
    s = norm_text(v).replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def evaluate_alert(diff, rules):
    """按告警规则评估 diff，返回 {trigger, reasons, failed}。rules 为空时等价于 changed_any。"""
    diff = diff if isinstance(diff, dict) else {}
    if not rules:
        trig = bool(diff.get("changed_any"))
        return {"trigger": trig, "reasons": ["检测到变化"] if trig else [], "failed": []}
    added = list(diff.get("added") or [])
    removed = list(diff.get("removed") or [])
    changed_all = list(diff.get("changed") or [])
    fields = [str(f) for f in (rules.get("fields") or [])]
    changed = changed_all
    if fields:
        changed = [c for c in changed_all
                   if any(norm_text((c.get("old") or {}).get(f))
                          != norm_text((c.get("new") or {}).get(f)) for f in fields)]
    reasons = []
    failed = []
    if "min_added" in rules:
        n, need = len(added), int(rules["min_added"])
        if n >= need:
            reasons.append(f"新增 {n} ≥ {need}")
        else:
            failed.append(f"新增 {n} < {need}")
    if "min_removed" in rules:
        n, need = len(removed), int(rules["min_removed"])
        if n >= need:
            reasons.append(f"删除 {n} ≥ {need}")
        else:
            failed.append(f"删除 {n} < {need}")
    if "min_changed" in rules:
        n, need = len(changed), int(rules["min_changed"])
        if n >= need:
            reasons.append(f"变更 {n} ≥ {need}")
        else:
            failed.append(f"变更 {n} < {need}")
    if "contains" in rules:
        cf = rules["contains"]
        pat = str(cf.get("pattern") or "")
        field = str(cf.get("field") or "")
        rows = added + removed + [c.get("new") or {} for c in changed]
        hit = False
        for row in rows:
            if not isinstance(row, dict):
                continue
            text = str(row.get(field) if field else json.dumps(row, ensure_ascii=False, default=str))
            if pat and _regex_search(pat, text[:20000]):
                hit = True
                break
        if hit:
            reasons.append(f"命中关键字：{pat}")
        else:
            failed.append(f"未命中关键字：{pat}")
    if "numeric_change" in rules:
        nc = rules["numeric_change"]
        field = str(nc.get("field") or "")
        min_pct = float(nc.get("min_pct") or 0)
        max_pct = 0.0
        hit = False
        for c in changed:
            old_v = _to_number((c.get("old") or {}).get(field))
            new_v = _to_number((c.get("new") or {}).get(field))
            if old_v is None or new_v is None or old_v == 0:
                continue
            pct = abs(new_v - old_v) / abs(old_v) * 100.0
            max_pct = max(max_pct, pct)
            if pct >= min_pct:
                hit = True
        if hit:
            reasons.append(f"{field} 变化 {max_pct:.1f}% ≥ {min_pct}%")
        else:
            failed.append(f"{field} 变化未达 {min_pct}%")
    relevant = bool(added or removed or changed)
    has_condition = any(k in rules for k in (
        "min_added", "min_removed", "min_changed", "contains", "numeric_change"))
    trigger = (not failed) and relevant and (bool(reasons) or not has_condition)
    if trigger and not reasons:
        reasons.append("检测到变化")
    return {"trigger": bool(trigger), "reasons": reasons, "failed": failed}


def parse_pages(spec, default=(1,)):
    """'1-3,7' → [1,2,3,7]；过滤非法/非正页码并去重；空/非法 → default。"""
    s = str(spec or "").strip()
    if not s:
        return list(default)
    out = []
    seen = set()

    def add(p):
        if p >= 1 and p not in seen:
            seen.add(p)
            out.append(p)

    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            try:
                a, b = int(a), int(b)
            except ValueError:
                continue
            if b < a:
                a, b = b, a
            for p in range(a, min(b, a + 100) + 1):
                add(p)
        else:
            try:
                add(int(part))
            except ValueError:
                continue
    return out or list(default)


def dedup_key(row):
    if not isinstance(row, dict):
        return ""
    link = str(row.get("link") or row.get("url") or "").strip()
    if link:
        return "u:" + link
    title = str(row.get("title") or "").strip()
    if title:
        return "t:" + title
    txt = str(row.get("text") or "").strip()
    if txt:
        return "x:" + txt[:160]
    try:
        payload = json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)
    except Exception:  # noqa: BLE001
        payload = str(row)
    return "r:" + hashlib.sha1(payload.encode("utf-8", "replace")).hexdigest()[:20]


def _compile_ignore_patterns(patterns):
    out = []
    for p in patterns or []:
        pat = str(p or "").strip()
        if not pat or len(pat) > 200:
            continue
        try:
            out.append(re.compile(pat))
        except re.error:
            continue
    return out


def diff_items(old_items, new_items, limit=50, ignore_fields=None, ignore_patterns=None):
    """按 dedup_key 对比两次抓取结果，返回新增/删除/变更。

    ignore_fields: 不参与比较的字段名集合；ignore_patterns: 比较前从字段值中剔除的匹配文本。
    """
    old_map = {}
    for it in old_items or []:
        if isinstance(it, dict):
            old_map[dedup_key(it)] = it
    new_map = {}
    for it in new_items or []:
        if isinstance(it, dict):
            new_map[dedup_key(it)] = it
    added = [new_map[k] for k in new_map if k not in old_map]
    removed = [old_map[k] for k in old_map if k not in new_map]
    ignored = set(str(f) for f in (ignore_fields or []))
    pats = _compile_ignore_patterns(ignore_patterns)

    def _norm_val(v):
        s = norm_text(v)
        for p in pats:
            s = p.sub("", s)
        return norm_text(s)

    changed = []
    for k in new_map:
        if k not in old_map:
            continue
        a, b = old_map[k], new_map[k]
        fields = (set(a) | set(b)) - ignored
        if any(_norm_val(a.get(f)) != _norm_val(b.get(f)) for f in fields):
            changed.append({"key": k, "old": a, "new": b})
    try:
        limit = max(1, min(int(limit or 50), 500))
    except (TypeError, ValueError):
        limit = 50
    return {
        "added": added[:limit], "removed": removed[:limit], "changed": changed[:limit],
        "counts": {"added": len(added), "removed": len(removed), "changed": len(changed),
                   "unchanged": max(0, len(new_map) - len(added) - len(changed))},
        "changed_any": bool(added or removed or changed),
    }
