"""tool_web —— P0-1 批量拆分（工具域模块）：🌐 浏览器与网页.

共享符号策略：permissions / security / shared / toolkit 为独立模块直接 import；
阈值常量/锁统一从 shared 导入（P1-3 下沉：见 shared.py「工具域阈值与锁」节）；
仅剩余辅助函数仍依赖主文件加载顺序契约（在 `from agent_tools import *` 前已定义）。
"""

import html
import os
import re
import threading
import time
from datetime import datetime, timedelta

import permissions
from deepseek_client import (
    _BROWSER_LOCK,
    _NET_PROBE_REFS,
    _SEARCH_UA,
    _browser_active_page,
    _browser_close_page,
    _browser_goto,
    _browser_match_page,
    _browser_new_page,
    _browser_pages,
    _browser_run,
    _browser_switch_to,
    _browser_thread,
    _ensure_browser_visible,
    _fetch_blocked_impl,
    _fetch_url_raw,
    _get_browser_page,
    _http_client,
    _load_rss_sources,
    _load_watch_state,
    _load_webdav_config,
    _playwright_ready,
    _safe_stream,
    _save_rss_sources,
    _save_watch_state,
    _search_bing,
    _search_bilibili,
    _search_csdn,
    _search_dedup,
    _search_drop_junk,
    _search_duckduckgo,
    _search_github,
    _search_hackernews,
    _search_healthy,
    _search_juejin,
    _search_report,
    _search_safe,
    _search_so360,
    _search_sogou_weixin,
    _search_stackexchange,
    _search_v2ex,
    _search_weibo,
    _search_weibo_hot,
    _search_zhihu,
    _webdav_request,
    _wrap_external,
)
from net_utils import decode_bytes
from security import _safe_url
from shared import (  # P1-3: 阈值常量下沉 shared
    _SEARCH_ENGINES,
    CALL_API_MAX_BYTES,
    CALL_API_MAX_HEADERS,
    CALL_API_METHODS,
    DOWNLOAD_MAX_BYTES,
    RSS_FETCH_TIMEOUT,
    RSS_MAX_ITEMS,
    RSS_PRESET_SOURCES,
    RSS_SUMMARY_MAX,
    SEARCH_MAX_RESULTS,
    SEARCH_SOFT_DEADLINE,
    WEBDAV_MAX_SIZE,
    clamp_int,
    over_limit,
)
from toolkit import tool  # noqa: F401  # 装饰器 + 工具名 re-export

# ---- C1: HTML 正文提取（纯标准库，防 fetch_url 返回整页 HTML 噪音） ----
_HTML_SKIP_BLOCKS = re.compile(
    r"<(?:script|style|noscript|svg|nav|header|footer|aside|form|iframe|template)[^>]*>.*?"
    r"</(?:script|style|noscript|svg|nav|header|footer|aside|form|iframe|template)>",
    re.I | re.S,
)
_HTML_TAG = re.compile(r"<[^>]+>")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HTML_BLOCK_BREAK = re.compile(
    r"</?(?:p|div|h[1-6]|li|tr|br|section|article|blockquote|table|ul|ol|pre|hr)[^>]*>",
    re.I,
)


def _extract_page_text(html_text):
    """把 HTML 页面提取为可读正文：剔除脚本/样式/导航噪音块 + 标签剥离 + 实体解码。"""
    try:
        s = _HTML_COMMENT.sub(" ", html_text)
        s = _HTML_SKIP_BLOCKS.sub(" ", s)
        s = _HTML_BLOCK_BREAK.sub("\n", s)
        s = _HTML_TAG.sub("", s)
        s = html.unescape(s)
        lines = [ln.strip() for ln in s.splitlines()]
        lines = [ln for ln in lines if ln]
        return "\n".join(lines)
    except Exception:
        return ""


def _maybe_extract_article(text):
    """C1: HTML 页面自动提取正文；JSON/纯文本原样返回。提取结果过短视为失败回退原文。"""
    if not text or len(text) < 50:
        return text  # 仅拦截空/极短文本；短 HTML 仍走提取（后面有 is_html 判定 + <10 回退双保险）
    head = text[:2000].lstrip()
    if head.startswith(("{", "[")):  # JSON 接口响应
        return text
    lower = text.lower()
    is_html = "<html" in lower or "<body" in lower or (
        text.count("<") > 30 and text.count(">") > 30
    )
    if not is_html:
        return text
    extracted = _extract_page_text(text)
    if not extracted or len(extracted) < 10:
        return text  # 提取失败/几乎无正文（如纯 JS 渲染页）：回退原始内容
    return f"[HTML 正文提取，共 {len(extracted)} 字符]\n{extracted}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "fetch_url",
                "description": "抓取指定 URL 的文本/JSON 内容（超时 10 秒，最多 500KB；HTML 页面自动提取正文，去导航/脚本噪音）",
                "parameters": {
                    "type": "object",
                    "properties": {"url": {"type": "string", "description": "完整 URL，含 http(s)://"}},
                    "required": ["url"],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='抓取网页/接口的文本或 JSON',
    preactivate=(('搜索', '搜一下', '查一下', '新闻', '资讯', '最新'), ('下载',), ('网页', 'url', '抓取', '爬')),
)
def fetch_url(url):
    """抓取网页/接口的文本或 JSON；HTML 页面自动提取正文（外部内容以分隔标记包裹，防 prompt 注入）。"""
    text = _fetch_url_raw(url)
    if str(text or "").startswith("错误"):
        return text
    return _wrap_external(_maybe_extract_article(text), url)


@tool(
        {
            "type": "function",
            "function": {
                "name": "download_file",
                "description": "下载二进制文件（图片/附件/文档/安装包等任意格式）到工作区或指定目录；流式写盘，单文件 200MB 上限；可选 expected_sha256 下载后校验完整性",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "文件完整 URL（http/https）"},
                        "local_path": {"type": "string", "description": "可选：本地保存路径（留空保存到工作区 downloads/）"},
                        "expected_sha256": {"type": "string", "description": "可选：期望的 SHA-256 校验和（64 位十六进制），提供则下载后校验，不匹配报错并删除文件"},
                    },
                    "required": ["url"],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='下载文件到本地',
    preactivate=(('下载',),),
)
def download_file(url, local_path="", expected_sha256=""):
    """下载二进制文件（图片/附件/文档/安装包等）到工作区或指定目录。

    黑名单模式默认放行任意 URL（network.blocklist 除外）；流式写盘，超过
    200MB 自动中止并删除半成品；提供 expected_sha256 时下载后校验完整性。
    """
    if not str(url or "").startswith(("http://", "https://")):
        return "错误：url 必须以 http:// 或 https:// 开头"
    err = _safe_url(url)
    if err:
        return f"错误：{err}"
    exp = str(expected_sha256 or "").strip().lower()
    if exp and not re.match(r"^[0-9a-f]{64}$", exp):
        return "错误：expected_sha256 必须是 64 位十六进制字符串"
    try:
        from urllib.parse import unquote, urlparse
        fn = os.path.basename(unquote(urlparse(str(url)).path)) or f"download_{datetime.now():%Y%m%d_%H%M%S}.bin"
        fn = re.sub(r"[\\/:*?\"<>|]", "_", fn)[:120]
    except Exception:
        fn = f"download_{datetime.now():%Y%m%d_%H%M%S}.bin"
    if str(local_path or "").strip():
        p = permissions.resolve(local_path)
    else:
        base = os.path.join(permissions.WORKSPACE_DIR or "", "downloads")
        p = permissions.resolve(os.path.join(base, fn))
    if not p:
        return "错误：本地路径无效"
    ok, reason = permissions.check_filesystem(p, write=True)
    if not ok:
        return reason
    tmp = p + ".part"
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        total = 0
        too_large = False
        import hashlib
        h = hashlib.sha256()
        with _safe_stream("GET", url, timeout=60) as resp:
            resp.raise_for_status()
            # 先写临时文件：任何失败都不动目标文件（此前会截断并删除已存在的同名文件）
            with open(tmp, "wb") as f:
                for chunk in resp.iter_bytes(64 * 1024):
                    total += len(chunk)
                    if over_limit(total, DOWNLOAD_MAX_BYTES):
                        too_large = True
                        break
                    f.write(chunk)
                    h.update(chunk)
        if too_large:
            return f"错误：文件超过 {DOWNLOAD_MAX_BYTES // 1024 // 1024}MB 上限，已中止（原文件未改动）"
        digest = h.hexdigest()
        if exp and digest != exp:
            return (f"错误：SHA-256 校验失败（期望 {exp[:16]}…，实际 {digest[:16]}…），"
                    "已放弃（原文件未改动）")
        os.replace(tmp, p)  # 原子替换：写完整 + 校验通过后才落地
        if exp:
            permissions.audit("download_file", url, f"{p} {total} 字节 sha256={digest[:16]}…")
            return f"已下载 {url} → {p}（{total} 字节，SHA-256 校验通过 {digest[:16]}…）"
        permissions.audit("download_file", url, f"{p} {total} 字节")
        return f"已下载 {url} → {p}（{total} 字节）"
    except Exception as e:
        return f"错误：下载失败: {e}（原文件未改动）"
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


@tool(
        {
            "type": "function",
            "function": {
                "name": "search_web",
                "description": "联网搜索，标题/链接/摘要多源聚合去重（默认 5 条最多 20 条）。覆盖通用网页（Bing/360），并混入专用源：GitHub 仓库（⭐star/语言）、Stack Overflow 问答（答案数/是否解决）、CSDN/掘金/V2EX 中文技术文章与讨论、Hacker News 技术讨论（分数/评论）、B 站视频（播放量）、微信公众号文章、微博热搜、知乎热搜词。每条结果标注来源引擎，可按出处判断可信度。site/offset 保证生效，since/until 依赖引擎支持。适合找库、查报错、找中文教程与视频、看技术圈与社媒热点；网页全文再配合 fetch_url。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "搜索关键词（建议简洁明确）"},
                        "num": {"type": "integer", "description": "可选：返回条数（1-20，默认 5）"},
                        "offset": {"type": "integer", "description": "可选：翻页偏移（0 起，如 5 表示跳过前 5 条看第 6-10 条）"},
                        "since": {"type": "string", "description": "可选：起始日期过滤（YYYY-MM-DD，依赖引擎支持，可能不严格）"},
                        "until": {"type": "string", "description": "可选：截止日期过滤（YYYY-MM-DD，依赖引擎支持，可能不严格）"},
                        "site": {"type": "string", "description": "可选：限定站点域名（如 openai.com），只返回该站结果（保证生效）"},
                    },
                    "required": ["query"],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='联网搜索（多引擎聚合）',
    preactivate=(('搜索', '搜一下', '查一下', '新闻', '资讯', '最新'),),
)
def search_web(query, num=SEARCH_MAX_RESULTS, offset=0, since="", until="", site=""):
    """联网搜索：多源并行聚合，支持条数/翻页/时间/站点过滤。

    源分两类（见 shared._SEARCH_ENGINES）：通用网页（bing / so360）与专用数据源
    （github / stackexchange / hackernews / bilibili / sogou_weixin，走公开 API）。
    聚合用**轮转**而非分段拼接——否则高产的通用引擎会占满配额，专用源永远轮不到。
    每条结果带 source 标签，模型据此判断出处与可信度。

    引擎健康度：连续失败 3 次的引擎自动暂停（普通 10 分钟 / 超时 30 分钟），
    可用引擎互补。duckduckgo 国内长期不可达，权重最低、熔断后自动让位。

    Args:
        query: 搜索关键词
        num: 返回条数（1-20，默认 5）
        offset: 翻页偏移（0 起；请求时各源已多取，聚合后统一切片）
        since/until: 时间范围过滤（YYYY-MM-DD，可只给一端；仅 Bing 完整支持）
        site: 限定站点域名（如 "openai.com"，自动追加 site: 并按域名硬过滤）
    """
    if not query or not str(query).strip():
        return "错误：搜索词为空"
    # 默认条数：SEARCH_MAX_RESULTS<=0（不限上限）时给合理默认 20——不能把 0 交给
    # clamp_int(lo=1) 否则会被钳成 1（只返回一条）。
    _default_num = SEARCH_MAX_RESULTS if (SEARCH_MAX_RESULTS and SEARCH_MAX_RESULTS > 0) else 20
    try:
        requested_num = max(1, int(num))
    except (TypeError, ValueError):
        requested_num = _default_num
    try:
        _n = int(num)
    except (TypeError, ValueError):
        _n = _default_num
    if _n <= 0:
        _n = _default_num
    try:
        # SEARCH_MAX_RESULTS<=0 = 不限条数（不设 hi 上限）；否则沿用至少 20 的上限
        _hi = max(20, int(SEARCH_MAX_RESULTS)) if (SEARCH_MAX_RESULTS and SEARCH_MAX_RESULTS > 0) else None
        num = clamp_int(_n, _default_num, lo=1, hi=_hi)
        offset = clamp_int(offset, 0, lo=0, hi=200)
    except (TypeError, ValueError):
        num, offset = _default_num, 0
    for tag, val in (("since", since), ("until", until)):
        if val and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(val)):
            return f"错误：{tag} 日期格式应为 YYYY-MM-DD"
    q = str(query).strip()
    if len(q) > 200:
        return "错误：搜索词过长（上限 200 字符）"
    site = str(site or "").strip()
    if site:
        if len(site) > 100 or not re.match(r"^[A-Za-z0-9.\-]+$", site):
            return "错误：site 参数应为域名（如 openai.com）"
        q = f"{q} site:{site}"
    since = str(since or "").strip()
    until = str(until or "").strip()

    # 并行调用所有健康引擎；每引擎请求 num+offset 条供聚合后手动翻页
    import concurrent.futures as _cf

    def _run(entry):
        name, _weight = entry
        fn = globals().get("_search_" + name)  # 动态查找：支持测试 mock 替换
        if fn is None:
            # 引擎函数在 tool_web 命名空间缺失 = 代码级 Bug（拆分漏 import / 注册表漂移），
            # 绝非"源不可用"。必须显式抛错而非静默当作失败——否则会重复触发健康电路
            # 冷却，最终误报"可用搜索源均不可用"，掩盖真实根因（历史教训：P0-1 拆分漏 import）。
            raise RuntimeError(
                f"[search_web] 引擎 {name} 无实现：tool_web 命名空间缺 _search_{name}。"
                f"请在 agent_tools/tool_web.py 顶部 from deepseek_client import _search_{name}"
            )
        try:
            kw = {"num": max(num + offset, 10)}
            if name == "bing":
                kw.update(offset=offset, since=since, until=until)
            elif name == "duckduckgo":
                kw["since"] = since
            results = fn(q, **kw)
            return name, results, None
        except Exception as e:
            return name, [], e

    engines = [e for e in _SEARCH_ENGINES if _search_healthy(e[0])]
    # 软超时聚合：慢引擎不拖垮整次搜索（as_completed 到点即停，未返回的记超时）
    outcomes = {}
    ex = _cf.ThreadPoolExecutor(max_workers=len(engines) or 1)
    try:
        futs = {ex.submit(_run, e): e[0] for e in engines}
        deadline = time.time() + SEARCH_SOFT_DEADLINE
        for fut in _cf.as_completed(futs, timeout=max(0.05, deadline - time.time())):
            outcomes[futs[fut]] = fut.result()
    except _cf.TimeoutError:
        pass  # 软超时：慢引擎（如 DDG 挂起）不等待，用已返回的引擎结果
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    for name, _w in engines:
        if name not in outcomes:
            outcomes[name] = (name, [], _cf.TimeoutError("软超时"))

    # ── 配额式聚合（v3.16.21）───────────────────────────────────────
    # 问题：8 个源各返回 6–20 条，若简单按权重拼接，排 first 的通用网页搜索
    # （bing/so360 动辄 10 条）会占满整个 num 配额，新增的专用源（GitHub 仓库、
    # Stack Overflow 问答、B 站视频、公众号文章）永远轮不到展示——加了等于没加。
    # 解法：**轮转（round-robin）**而非分段拼接。每轮从每个源各取 1 条，
    # 权重高的排在同一轮前面。这样任何可用的源都保证进入视野，且顺序仍由权重主导。
    # 未命中（返回 0 条）或失败的源自动跳过，不占名额。
    _weight_of = {name: w for name, w in _SEARCH_ENGINES}
    _ordered = sorted(
        outcomes.values(),
        key=lambda o: -_weight_of.get(o[0], 0),
    )

    last_err = None
    buckets = []  # [(engine_name, [results...])]，已安全过滤 + 打来源标签
    for name, results, err in _ordered:
        if err is not None:
            # 仅「抛错/超时」计为引擎失败；正常返回 0 条是有效结果，不能计入失败电路
            # （否则冷门查询连做 3 次就会把全部引擎判为不可用、暂停 10 分钟）。
            reason = "timeout" if "timeout" in type(err).__name__.lower() else "error"
            _search_report(name, False, reason=reason)
            last_err = err
            continue
        _search_report(name, True)
        if results:
            # 打上来源标签：模型据此判断「这条来自 Stack Overflow 还是公众号」，
            # 对可信度/引用判断有直接价值（此前结果看不出出处）。
            tagged = [{**r, "source": name} for r in results]
            buckets.append((name, _search_safe(tagged)))

    merged = []
    for _round in range(max((len(b) for _, b in buckets), default=0)):
        for _name, bucket in buckets:
            if _round < len(bucket):
                merged.append(bucket[_round])
    merged = _search_drop_junk(merged)
    merged = _search_dedup(merged)
    total_avail = len(merged)
    # site 硬过滤：搜索引擎可能忽略 site: 语法，聚合后按域名兜底保证生效
    pre_site = merged
    if site:
        merged = [
            r for r in merged
            if str(r.get("url") or "").split("/")[2].lower() in (site, "www." + site)
            or str(r.get("url") or "").split("/")[2].lower().endswith("." + site)
        ]
    # offset 手动翻页：请求时已多取，这里直接切片（引擎不支持 first= 也生效）
    merged = merged[offset:offset + num]
    if merged:
        lines = [f"搜索结果（{len(merged)} 条）:"]
        # 相关性自检：Bing 对部分中文组合词（实测"定价"）会退化为只匹配首个词——
        # 回显的查询词是对的，但结果与该词之外的关键词完全无关。这是服务端召回行为，
        # 代码层无法通用纠正（强加同义词表既脆弱又不可维护）。改为显式告知调用方，
        # 使其能判断"这批结果不可用、该换词重搜"，而不是把无关结果当事实依据。
        # 判定：标题命中关键词比例 < 60% 时提示（9 组样本标定，8 组符合预期；
        # 唯一"误报"样本标题确实不含任何查询词，判为合理告警）。故措辞克制为"提示"。
        _heads = " ".join(str(r.get("title") or "") for r in merged[:3]).lower()
        _toks = [t for t in re.split(r"[\s\-]+", str(q)) if len(t) >= 2][:4]
        if _heads and _toks:
            _hit = sum(1 for t in _toks if t.lower() in _heads)
            if _hit / len(_toks) < 0.6:
                # 启发式提示而非硬判定：标题未覆盖关键词也可能是正常情况（关键词在正文/
                # 站点名而非标题）。因此只提醒调用方"自己看一眼是否切题"，绝不改写结果。
                lines.append(
                    f"ℹ️ 相关性提示（启发式，非错误）：查询关键词只有 {_hit}/{len(_toks)} "
                    "个出现在前几条标题中。若内容明显不切题，可换用更短、更通用的关键词重搜；"
                    "若切题则忽略本条提示。"
                )
        if requested_num > len(merged):
            hint = f"（注：期望 {requested_num} 条，实返 {len(merged)} 条"
            hint += "——num 上限 20" if requested_num > 20 else ""
            hint += "；聚合去重/站点过滤后不足）"
            lines.append(hint)
        for i, r in enumerate(merged, 1):
            _src = str(r.get("source") or "").strip()
            _tag = f"[{_src}] " if _src else ""
            lines.append(f"{i}. {_tag}{r['title']}\n   {r['url']}\n   {r['snippet']}".rstrip())
        return "\n\n".join(lines)
    # 结果为空：区分「site 过滤后无结果」vs「翻页越界」vs「引擎真失败」
    if site:
        if pre_site:
            return (f"未找到限定站点 {site} 的结果。\n"
                    f"（说明：搜索引擎对 site: 语法支持有限，聚合结果里没有该站点的条目——"
                    f"这不代表该站无相关内容，可去掉 site 参数或改用 search_realtime）")
        return (f"未找到限定站点 {site} 的结果（本次搜索引擎无任何命中，可尝试去掉 site 参数）")
    if offset and total_avail:
        return (f"错误：翻页超出范围——本次共搜到 {total_avail} 条去重结果，"
                f"offset={offset} 已超出可用范围（可用 offset ≤ {max(0, total_avail - num)}）")
    if last_err is None:
        # 引擎都正常但确实没有命中：如实说明「无结果」，不是搜索失败
        return (f"未找到与「{q}」相关的结果（已查询可用搜索源）。"
                "可换用更通用的关键词，或改用 search_realtime 查询实时热点。")
    detail = f": {last_err}"
    return f"错误：搜索失败（可用搜索源均不可用{detail}）"


def _gh_rate_hint(resp):
    """读取 GitHub 搜索 API 额度，低额度时返回预警串（否则空串）。

    未认证搜索 API 限流 10 次/分钟（非 60/小时——那是 core API），额度极紧张，
    几次调用即耗尽，必须给调用方预警。
    """
    try:
        remaining = int(resp.headers.get("x-ratelimit-remaining", ""))
    except (TypeError, ValueError):
        return ""
    if remaining > 2:
        return ""
    reset = ""
    try:
        from datetime import datetime as _dt
        reset = _dt.fromtimestamp(int(resp.headers.get("x-ratelimit-reset", "0"))).strftime("%H:%M:%S")
    except Exception:
        pass
    return f"⚠️ GitHub 搜索额度告急：剩余 {remaining} 次（未认证 10 次/分钟" + (f"，{reset} 重置" if reset else "") + "）"


@tool(
        {
            "type": "function",
            "function": {
                "name": "search_github",
                "description": "搜索 GitHub 开源仓库（按 Star 排序）。支持 GitHub 原生搜索语法（写在 query 字符串里）：org:（组织）、topic:、stars:、in:readme 等，例如 query 传 \"org:deepseek-ai\"。另有独立参数 language 限定语言。注意：未认证搜索 API 限流 10 次/分钟，额度告急时结果会附带预警",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "搜索关键词；org:/topic:/stars:/in:readme 等原生语法需写在此字符串内（language 另有独立参数）"},
                        "num": {"type": "integer", "description": "可选：返回条数（1-20，默认 5）"},
                        "language": {"type": "string", "description": "可选：限定编程语言（如 python、javascript）"},
                    },
                    "required": ["query"],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='搜索 GitHub 仓库',
    preactivate=(('github搜索', '搜开源项目', '找仓库', '搜代码库'),),
)
def search_github(query, num=5, language=""):
    """GitHub 仓库搜索（代码/开源项目垂直源，实测国内可达）。

    GitHub 未认证搜索 API 限流 10 次/分钟（很紧张），低额度时结果附预警。
    """
    if not query or not str(query).strip():
        return "错误：搜索词为空"
    try:
        num = clamp_int(num, 1, lo=1, hi=20)
    except (TypeError, ValueError):
        num = 5
    q = str(query).strip()
    if len(q) > 200:
        return "错误：搜索词过长（上限 200 字符）"
    language = str(language or "").strip()
    if language:
        if len(language) > 40 or not re.match(r"^[A-Za-z0-9+#.\-]+$", language):
            return "错误：language 参数不合法"
        q = f"{q} language:{language}"
    try:
        resp = _http_client().get(
            "https://api.github.com/search/repositories",
            params={"q": q, "per_page": num, "sort": "stars"},
            headers={"Accept": "application/vnd.github+json", "User-Agent": _SEARCH_UA},
            timeout=10,
        )
        rate_hint = _gh_rate_hint(resp)
        if resp.status_code == 403:
            return "错误：GitHub 搜索 API 限流（未认证 10 次/分钟），请稍后再试"
        resp.raise_for_status()
        items = (resp.json() or {}).get("items") or []
    except Exception as e:
        return f"错误：GitHub 搜索失败: {e}"
    if not items:
        return "未找到相关仓库"
    lines = [f"GitHub 仓库（{len(items)} 个，按 Star 排序）:"]
    if rate_hint:
        lines.append(rate_hint)
    for i, it in enumerate(items, 1):
        desc = (it.get("description") or "").strip()[:120]
        stars = it.get("stargazers_count", 0)
        lines.append(f"{i}. {it.get('full_name', '?')} ⭐{stars}\n   {it.get('html_url', '')}\n   {desc}".rstrip())
    return "\n\n".join(lines)


def _search_hn(query, num):
    """C4: HN 源——无 query 返回实时热点榜；有 query 走 Algolia 全文搜索。"""
    q = str(query or "").strip()
    if q:
        if len(q) > 120:
            return "错误：搜索词过长（上限 120 字符）"
        resp = _http_client().get(
            "https://hn.algolia.com/api/v1/search",
            params={"query": q, "hitsPerPage": num},
            headers={"User-Agent": _SEARCH_UA},
            timeout=10,
        )
        resp.raise_for_status()
        hits = (resp.json() or {}).get("hits") or []
        if not hits:
            return f"Hacker News 未找到与「{q}」相关的结果"
        lines = [f"Hacker News 搜索结果（{len(hits)} 条）:"]
        for i, h in enumerate(hits, 1):
            title = str(h.get("title") or "").strip()[:120]
            url = str(h.get("url") or "").strip() or (
                f"https://news.ycombinator.com/item?id={h.get('objectID')}"
            )
            pts = h.get("points") or 0
            cmts = h.get("num_comments") or 0
            lines.append(f"{i}. {title}（👍{pts} 💬{cmts}）\n   {url}")
        return "\n\n".join(lines)
    resp = _http_client().get(
        "https://hacker-news.firebaseio.com/v0/topstories.json",
        headers={"User-Agent": _SEARCH_UA},
        timeout=10,
    )
    resp.raise_for_status()
    ids = (resp.json() or [])[:num]
    if not ids:
        return "Hacker News 热点暂时为空"
    items = []
    for sid in ids:
        try:
            r = _http_client().get(
                f"https://hacker-news.firebaseio.com/v0/item/{sid}.json",
                headers={"User-Agent": _SEARCH_UA},
                timeout=8,
            )
            it = r.json()
            if it and it.get("title"):
                items.append(it)
        except Exception:
            continue
        if len(items) >= num:
            break
    if not items:
        return "Hacker News 热点获取失败"
    lines = [f"Hacker News 实时热点（{len(items)} 条）:"]
    for i, it in enumerate(items, 1):
        title = str(it.get("title") or "").strip()[:120]
        url = str(it.get("url") or "").strip() or (
            f"https://news.ycombinator.com/item?id={it.get('id')}"
        )
        pts = it.get("score") or 0
        lines.append(f"{i}. {title}（👍{pts}）\n   {url}")
    return "\n\n".join(lines)


def _search_github_hot(query, num):
    """C4: GitHub 源——无 query 返回近 7 天创建的热门仓库（按 Star）；有 query 走仓库搜索。"""
    q = str(query or "").strip()
    if len(q) > 200:
        return "错误：搜索词过长（上限 200 字符）"
    params = {"per_page": num, "sort": "stars", "order": "desc"}
    if q:
        params["q"] = q
    else:
        since = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
        params["q"] = f"created:>{since}"
    try:
        resp = _http_client().get(
            "https://api.github.com/search/repositories",
            params=params,
            headers={"Accept": "application/vnd.github+json", "User-Agent": _SEARCH_UA},
            timeout=10,
        )
        if resp.status_code == 403:
            return "错误：GitHub API 限流（每小时 60 次），请稍后再试"
        resp.raise_for_status()
        items = (resp.json() or {}).get("items") or []
    except Exception as e:
        return f"错误：GitHub 搜索失败: {e}"
    if not items:
        return "GitHub 近期热门仓库为空" if not q else "未找到相关仓库"
    head = "GitHub 近期热门仓库（近 7 天创建，按 Star）" if not q else f"GitHub 仓库搜索（{len(items)} 个）"
    lines = [f"{head}:"]
    for i, it in enumerate(items, 1):
        desc = (it.get("description") or "").strip()[:120]
        stars = it.get("stargazers_count", 0)
        lines.append(f"{i}. {it.get('full_name', '?')} ⭐{stars}\n   {it.get('html_url', '')}\n   {desc}".rstrip())
    return "\n\n".join(lines)


def _search_bilibili_hot(num):
    """C4: B站热门视频源——中文内容实时热点（免 key API，国内实测可达）。无搜索 API，仅热门榜。"""
    try:
        resp = _http_client().get(
            "https://api.bilibili.com/x/web-interface/popular",
            params={"ps": num},
            headers={"User-Agent": _SEARCH_UA},
            timeout=10,
        )
        resp.raise_for_status()
        data = (resp.json() or {}).get("data") or {}
        items = (data.get("list") or [])[:num]
    except Exception as e:
        return f"错误：B站热门获取失败: {e}"
    if not items:
        return "B站热门视频暂时为空"
    lines = [f"B站热门视频（{len(items)} 条）:"]
    for i, it in enumerate(items, 1):
        title = str(it.get("title") or "").strip()[:120]
        bvid = str(it.get("bvid") or "")
        owner = (it.get("owner") or {}).get("name") or ""
        views = (it.get("stat") or {}).get("view") or 0
        lines.append(f"{i}. {title}（👤{owner} ▶{views}）\n   https://www.bilibili.com/video/{bvid}")
    return "\n\n".join(lines)


def _search_stackoverflow(query, num):
    """C4: Stack Overflow 源——技术问答搜索（Stack Exchange API，免 key 限流 300 次/日）。"""
    q = str(query or "").strip()
    if not q:
        return "错误：stackoverflow 源需要 query 关键词"
    if len(q) > 120:
        return "错误：搜索词过长（上限 120 字符）"
    try:
        resp = _http_client().get(
            "https://api.stackexchange.com/2.3/search/advanced",
            params={
                "q": q, "site": "stackoverflow", "pagesize": num,
                "order": "desc", "sort": "relevance", "filter": "default",
            },
            headers={"User-Agent": _SEARCH_UA},
            timeout=10,
        )
        resp.raise_for_status()
        items = (resp.json() or {}).get("items") or []
    except Exception as e:
        return f"错误：Stack Overflow 搜索失败: {e}"
    if not items:
        return f"Stack Overflow 未找到与「{q}」相关的问题"
    lines = [f"Stack Overflow 搜索结果（{len(items)} 条）:"]
    for i, it in enumerate(items, 1):
        title = str(it.get("title") or "").strip()[:120]
        link = str(it.get("link") or "")
        votes = it.get("score") or 0
        ans = it.get("answer_count") or 0
        tags = ",".join((it.get("tags") or [])[:3])
        lines.append(f"{i}. {title}（👍{votes} 答{ans} [#{tags}]）\n   {link}")
    return "\n\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "search_realtime",
                "description": "实时信息通道（多源）：hn=Hacker News 热点/搜索（默认）/ github=近期热门仓库或仓库搜索 / bilibili=B站热门视频 / stackoverflow=技术问答搜索。不传 query 返回对应源热点榜",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "可选：搜索关键词；留空返回实时热点榜"},
                        "num": {"type": "integer", "description": "可选：返回条数（1-20，默认 5）"},
                        "source": {"type": "string", "description": "可选：数据源 hn/github/bilibili/stackoverflow（默认 hn）"},
                    },
                    "required": [],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='实时热点/社区讨论搜索',
    preactivate=(('搜索', '搜一下', '查一下', '新闻', '资讯', '最新'),
                 ('热门仓库', 'B站热门', 'bilibili', '技术问答', 'stackoverflow')),
)
def search_realtime(query="", num=5, source="hn"):
    """实时信息通道（多源）：hn / github / bilibili / stackoverflow。
    各源无 query 时返回热点榜，有 query 时按源能力做搜索（bilibili 无搜索 API）。"""
    try:
        num = clamp_int(num, 1, lo=1, hi=20)
    except (TypeError, ValueError):
        num = 5
    src = str(source or "hn").strip().lower()
    if src == "hn":
        return _search_hn(query, num)
    if src == "github":
        return _search_github_hot(query, num)
    if src == "bilibili":
        return _search_bilibili_hot(num)
    if src == "stackoverflow":
        return _search_stackoverflow(query, num)
    return f"错误：暂不支持数据源 {src}（支持 hn / github / bilibili / stackoverflow）"


@tool(
        {
            "type": "function",
            "function": {
                "name": "browser_navigate",
                "description": "浏览器多标签可视操作：open/click/type/fill/submit/select/get_text（当前页签），tabs/new_tab/switch_tab/close_tab多标签管理，back/forward/reload导航；共享登录态",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "目标网址（tabs/new_tab/switch_tab/close_tab/back/forward 等动作可按需省略）"},
                        "action": {"type": "string", "description": "open / tabs / new_tab / switch_tab / close_tab / back / forward / reload / click / type / fill / submit / select / get_text"},
                        "selector": {"type": "string", "description": "CSS 选择器（click/type/fill/select/get_text 需要）"},
                        "text": {"type": "string", "description": "要输入的文本（type/fill）或要选择的选项（select）"},
                        "handle": {"type": "string", "description": "页签/窗口句柄（switch_tab/close_tab 用）：tabs 列表中的 #编号，或 URL/标题关键字"},
                    },
                    "required": [],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='控制浏览器（多标签页：打开/点击/输入/填表/提交/切换/关闭，共享登录态）',
    preactivate=(('网页', 'url', '抓取', '爬'),),
)
@_browser_thread
def browser_navigate(url="", action="open", selector="", text="", handle=""):
    """浏览器可视操作（依赖 playwright，复用共享浏览器；缺失时返回安装指引）。

    多窗口/多标签模型：所有页签（含 window.open 弹窗）在同一共享上下文内，
    tabs 可枚举全部句柄；switch_tab/close_tab 用 #编号 或 URL/标题关键字定位。
    open/click/type/fill/submit/select/get_text 等作用于当前激活页签；
    click/type/submit 不重新导航，保留页面状态与登录态。
    有头/无头跟随全局开关 BROWSER_HEADLESS。
    """
    ok, hint = _playwright_ready()
    if not ok:
        return hint
    action = (action or "open").lower()
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except Exception as e:
        return f"错误：playwright 初始化失败: {e}"
    if url:
        err = _safe_url(url)
        if err:
            return f"错误：{err}"
    try:
        with _BROWSER_LOCK:  # playwright 非线程安全：浏览器操作串行化
            # ---------- 页签/窗口句柄管理 ----------
            if action in ("tabs", "list_tabs"):
                pages = _browser_pages()
                if not pages:
                    return "浏览器尚未打开任何页签（可用 action=new_tab 打开）"
                active = _browser_active_page()
                lines = []
                for i, p in enumerate(pages):
                    try:
                        title = (p.title() or "")[:60]
                    except Exception:
                        title = ""
                    try:
                        u = p.url or ""
                    except Exception:
                        u = ""
                    mark = "▶" if p is active else " "
                    lines.append(f"{mark} #{i} {title}\n    {u}" if title else f"{mark} #{i} {u}")
                return f"共 {len(pages)} 个页签/窗口（▶ 当前激活；switch_tab/close_tab 用 #编号 或 URL/标题）：\n" + "\n".join(lines)

            if action in ("new_tab", "new"):
                if not url:
                    return "错误：new_tab 需要 url"
                page = _browser_new_page(url)
                _ensure_browser_visible()
                return f"已新开页签并激活：{page.title() or url}\n当前 URL: {page.url}"

            if action in ("switch_tab", "switch"):
                page, err = _browser_switch_to(handle or text or selector or "")
                if page is None:
                    return err
                return f"已切换到页签：{page.title() or page.url}\n当前 URL: {page.url}"

            if action in ("close_tab", "close"):
                ok_close, msg = _browser_close_page(handle or "")
                return msg

            # ---------- 导航类（作用于当前激活页签）----------
            page = _browser_active_page()
            if action == "open":
                if not url:
                    return "错误：open 需要 url（列表页签用 action=tabs）"
                _browser_goto(page, url)
                _ensure_browser_visible()  # 有头模式把窗口带回可见区(人工介入如扫码能看见)
                return f"已打开：{page.title() or url}\n当前 URL: {page.url}"
            if action in ("back", "forward", "reload"):
                if action == "back":
                    page.go_back()
                    note = "后退"
                elif action == "forward":
                    page.go_forward()
                    note = "前进"
                else:
                    page.reload()
                    note = "刷新"
                page.wait_for_timeout(800)
                return f"已{note}，当前 URL: {page.url}"
            # 非导航动作：确保在目标页（已在此页则保持状态，不重复导航）
            if url:
                _browser_goto(page, url)
            if action == "get_text":
                if not selector:
                    return "错误：get_text 需要 selector"
                els = page.query_selector_all(selector)
                if not els:
                    return f"未找到匹配 {selector} 的元素"
                texts = [e.inner_text()[:500] for e in els[:10]]
                return "\n".join(f"· {t}" for t in texts)
            if action == "click":
                if not selector:
                    return "错误：click 需要 selector"
                page.click(selector, timeout=5000)
                page.wait_for_timeout(1000)
                return f"已点击 {selector}，当前 URL: {page.url}"
            if action in ("type", "fill"):
                if not selector:
                    return "错误：type/fill 需要 selector"
                page.fill(selector, text or "", timeout=5000)
                return f"已在 {selector} 输入文本"
            if action == "submit":
                if selector:
                    page.click(selector, timeout=5000)
                else:
                    page.keyboard.press("Enter")
                page.wait_for_timeout(1500)
                return f"已提交表单，当前 URL: {page.url}"
            if action == "select":
                if not selector:
                    return "错误：select 需要 selector"
                page.select_option(selector, text or "")
                return f"已在 {selector} 选择 {text}"
            return f"错误：未知动作 {action}（支持 open/tabs/new_tab/switch_tab/close_tab/back/forward/reload/click/type/fill/submit/select/get_text）"
    except Exception as e:
        return f"错误：浏览器操作失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "web_screenshot",
                "description": "网页截图并保存到工作区（依赖 playwright，复用共享浏览器）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "目标网址"},
                        "width": {"type": "integer", "description": "视口宽度，默认 1280"},
                        "height": {"type": "integer", "description": "视口高度，默认 800"},
                    },
                    "required": ["url"],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='网页截图保存',
    preactivate=(('网页', 'url', '抓取', '爬'),),
)
@_browser_thread
def web_screenshot(url, width=1280, height=800):
    """网页截图并保存到工作区（依赖 playwright，复用共享浏览器）。"""
    ok, hint = _playwright_ready()
    if not ok:
        return hint
    if not permissions.WORKSPACE_DIR:
        return "错误：工作区未初始化"
    try:
        w = clamp_int(width or 1280, 1280, lo=320, hi=2560)
        h = clamp_int(height or 800, 800, lo=240, hi=1920)
    except (TypeError, ValueError):
        w, h = 1280, 800
    err = _safe_url(url)
    if err:
        return f"错误：{err}"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = re.sub(r"[\\/:*?\"<>|]", "_", str(url))[:30]
    path = os.path.join(permissions.WORKSPACE_DIR, f"screenshot_{safe}_{ts}.png")
    try:
        with _BROWSER_LOCK:
            page = _get_browser_page()
            _browser_goto(page, url)  # 逐跳 SSRF 守卫 + 落点校验（page.goto 自动跟随重定向，不能直接裸调）
            page.set_viewport_size({"width": w, "height": h})
            page.wait_for_timeout(1200)
            page.screenshot(path=path, full_page=False)
        permissions.audit("web_screenshot", url, path)
        return f"截图已保存：{path}"
    except Exception as e:
        return f"错误：截图失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "net_diagnose",
                "description": "网络诊断：对网址/主机做 全局连通→DNS→TCP→HTTP 分层探测，判定故障类别（断网/DNS 故障/端口不通/反爬 403/限流/超时被墙/TLS 问题），并给出自动降级建议策略",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "网址或主机名（留空则探测全局连通性）"},
                    },
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='网络诊断（分层探测+降级建议）',
    preactivate=(('网络诊断', '断网', '连不上', '网络问题', '上不去网'),),
)
def net_diagnose(target=""):
    """网络诊断：对一个网址/主机做 DNS→TCP→TLS→HTTP 分层探测并给出结论与降级建议。

    target 支持 URL（https://example.com/a）或纯域名/IP；省略时探测全局连通性。
    """
    t = str(target or "").strip() or "https://www.baidu.com"
    from urllib.parse import urlparse
    if "//" not in t:
        t = "https://" + t
    try:
        up = urlparse(t)
        host = (up.hostname or "").strip()
        port = up.port or (443 if up.scheme == "https" else 80)
    except Exception:
        return f"错误：无法解析目标：{target}"
    if not host:
        return f"错误：无法解析主机名：{target}"
    import socket as _socket

    def _timed(fn, seconds):
        box = {}

        def _run():
            try:
                box["val"] = fn()
            except Exception as e:
                box["err"] = e

        th = threading.Thread(target=_run, daemon=True)
        th.start()
        th.join(seconds)
        if th.is_alive():
            return None, f"超时（>{seconds}s）"
        if "err" in box:
            return None, str(box["err"])
        return box.get("val"), None

    def _http_status(u):
        with _safe_stream("GET", u, timeout=8) as resp:
            return resp.status_code

    lines = [f"🔎 网络诊断：{t}", ""]
    # 0) 全局连通性参照
    ref_ok, ref_note = False, ""
    for ref in _NET_PROBE_REFS:
        val, err = _timed(lambda r=ref: _http_status(r), 10)
        if val is not None:
            ref_ok = True
            ref_note = f"参照站点可达（{ref.split('/')[2]} 返回 {val}）"
            break
        ref_note = f"参照站点也不可达：{err}"
    lines.append(f"① 全局连通性：{'✅ ' if ref_ok else '❌ '}{ref_note}")
    # 1) DNS
    t0 = time.monotonic()
    addrs, dns_err = _timed(lambda: [ai[4][0] for ai in _socket.getaddrinfo(host, port)], 6)
    if addrs:
        lines.append(f"② DNS 解析：✅ {host} → {'、'.join(addrs[:3])}（{(time.monotonic() - t0) * 1000:.0f}ms）")
    else:
        lines.append(f"② DNS 解析：❌ {dns_err}")
        lines.extend([
            "",
            "**结论**：DNS 故障（本机无法解析该域名）。",
            "**建议策略**：① 换公共 DNS（223.5.5.5 / 119.29.29.29）后在 hosts 加映射或重试；② 若为被墙站点，直接走 fetch_blocked 代理通道；③ 断定与目标服务器无关（全局网也可能正常）。",
        ])
        return "\n".join(lines)
    # 2) TCP
    t0 = time.monotonic()

    def _tcp_probe():
        with _socket.create_connection((addrs[0], port), timeout=6) as s:
            return s.getpeername()

    sock_info, tcp_err = _timed(_tcp_probe, 8)
    if sock_info:
        lines.append(f"③ TCP 连接：✅ {sock_info[0]}:{port}（{(time.monotonic() - t0) * 1000:.0f}ms）")
    else:
        lines.append(f"③ TCP 连接：❌ {tcp_err}")
        verdict = ("本机/本地网络问题" if not ref_ok else "目标主机端口不通（服务下线/防火墙拦截）")
        lines.extend([
            "",
            f"**结论**：{verdict}。",
            "**建议策略**：" + ("检查 Wi-Fi/代理设置后重试。" if not ref_ok else "改用镜像站点或稍后重试；该端口确实不可达，换端点无效时可走 fetch_blocked 代理。"),
        ])
        return "\n".join(lines)
    # 3) HTTP(S)
    status, http_err = None, ""
    t0 = time.monotonic()
    try:
        with _safe_stream("GET", t, timeout=(6, 12)) as resp:
            status = resp.status_code
    except Exception as e:
        http_err = str(e)
    ms = f"（{(time.monotonic() - t0) * 1000:.0f}ms）"
    if status is not None:
        lines.append(f"④ HTTP 响应：✅ 状态码 {status}{ms}")
    else:
        lines.append(f"④ HTTP 响应：❌ {http_err}{ms}")
    category, advice = "连通正常", []
    if status == 403 or status == 451:
        category = "反爬/WAF 拦截（HTTP 403/451）"
        advice = ["自动切换 fetch_blocked 代理通道抓取（Agent 已可直接调用）", "降低频率、补齐 User-Agent/Cookie 后直连重试", "换官方 API 或公开镜像获取同等数据"]
    elif status == 429:
        category = "限流（HTTP 429 Too Many Requests）"
        advice = ["等待 30-60 秒再试", "拉长请求间隔/减少并发", "换镜像源"]
    elif status and status >= 500:
        category = f"服务端故障（HTTP {status}）"
        advice = ["稍后自动重试即可（非本机问题）", "查状态页 https://www.githubstatus.com 等（如是第三方服务）", "换备用端点"]
    elif status is None:
        if "certificat" in http_err.lower() or "ssl" in http_err.lower():
            category = "TLS/证书问题"
            advice = ["更新系统根证书", "确认系统时间正确", "临时换 HTTP 端点（仅内网信任环境）"]
        elif "timeout" in http_err.lower() or "timed out" in http_err.lower():
            category = "响应超时/TCP RESET（疑似被墙或链路差）"
            advice = ["走 fetch_blocked 代理通道（被墙站点专用）", "增大超时重试一次", "换 CDN 友好的镜像域名"]
        else:
            category = f"HTTP 层失败：{http_err[:80]}"
            advice = ["重试一次并观察是否稳定复现", "用 web_screenshot 打开看看实际页面表现"]
    elif status and 200 <= status < 400:
        advice = ["无需处理：目标可达，若仍解析失败多为内容层问题，可重试"]
    lines.extend(["", f"**结论**：{category}。"])
    if advice:
        lines.append("**建议策略**：")
        lines.extend(f"- {a}" for a in advice)
    if not ref_ok:
        lines.append("\n⚠ 参照站点也不可达：优先排查本机网络（Wi-Fi/VPN/代理）后再操作目标。")
    permissions.audit("net_diagnose", str(t)[:80], category[:60])
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "fetch_url_smart",
                "description": "智能抓取网页：直连失败时自动做网络诊断并用内置代理通道降级重试（被墙站点/限流场景自愈），返回内容并注明走了哪条路径",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "http(s):// 页面地址"},
                    },
                    "required": ["url"],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='智能抓取（失败自动走代理通道）',
    preactivate=(('被墙', '爬墙', '代理抓取', '绕过封锁', '抓不了'),),
)
def fetch_url_smart(url):
    """智能抓取：直连优先，失败自动诊断并降级（被墙代理通道），返回内容 + 抓取路径说明。

    用于替代 fetch_url 的“一击即溃”场景：被墙站点、限流、区域性封锁等自动兜底。
    """
    direct = fetch_url(url)
    if not str(direct or "").startswith("错误"):
        return direct  # 直连成功：原样返回（不做包装，保持下游兼容）
    url_s = str(url or "").strip()
    diag = net_diagnose(url_s)
    category = ""
    for ln in diag.splitlines():
        if ln.startswith("**结论**"):
            category = ln.replace("**结论**", "").strip("* ").strip()
            break
    attempts = [f"① 直连失败：{str(direct)[:160]}"]
    if _fetch_blocked_impl is not None:
        blocked = _run_fetch_blocked(url_s)
        if not str(blocked or "").startswith("错误"):
            attempts.append("② 自动降级：经内置代理通道抓取成功 ✅")
            return "".join([*attempts, f"\n诊断：{category}\n", f"\n--- 以下为代理通道返回的内容 ---\n{_wrap_external(blocked, url_s)}"])
        attempts.append(f"② 代理通道也失败：{str(blocked)[:160]}")
    else:
        attempts.append("② 代理通道不可用（fetch_blocked.py 未启用）")
    attempts.append(f"\n诊断：{category}\n\n以上两种途径均失败。可依据诊断建议稍后重试、换镜像源，或让用户提供该页面的其他入口。")
    return "\n".join(attempts)


@tool(
        {
            "type": "function",
            "function": {
                "name": "rss_fetch",
                "description": "RSS 订阅管理：list/preset 精选源/add/remove/fetch 抓最新条目（标题/链接/时间/摘要）。可配合 schedule_task 定时抓取",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "list / preset / add / remove / fetch"},
                        "url": {"type": "string", "description": "add / fetch 时必填：RSS 源地址（http(s)）"},
                        "limit": {"type": "integer", "description": "可选：返回条数上限（默认 10，最大 20）"},
                        "since_hours": {"type": "integer", "description": "可选：只返回最近 N 小时的新条目（默认 24，0=全部）"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='RSS 订阅/聚合阅读',
    preactivate=(('rss', '订阅源', '聚合阅读', '订阅列表'),),
)
def rss_fetch(action="list", url="", limit=10, since_hours=24):
    """RSS 订阅管理（list/add/remove/preset）+ 抓取最新条目（标题/链接/时间/摘要）。

    action=preset 一键添加精选科技/AI 源（机器之心/量子位/少数派/IT之家/开源中国/HN）。
    """
    act = str(action or "list").strip().lower()
    if act not in ("list", "add", "remove", "fetch", "preset"):
        return "错误：action 仅支持 list / add / remove / fetch / preset"
    if act in ("add", "fetch") and not str(url or "").strip():
        return f"错误：{act} 需要 url（RSS 源地址）"
    try:
        _req = int(limit or 10)
        # RSS_MAX_ITEMS<=0 = 不限（按请求条数）
        lim = max(1, min(RSS_MAX_ITEMS, _req)) if (RSS_MAX_ITEMS and RSS_MAX_ITEMS > 0) else max(1, _req)
    except (TypeError, ValueError):
        lim = 10
    try:
        hours = max(0, min(24 * 30, int(since_hours) if since_hours not in (None, "") else 24))
    except (TypeError, ValueError):
        hours = 24
    if act == "list":
        sources = _load_rss_sources()
        if not sources:
            return "当前没有 RSS 订阅（用 action=preset 一键添加精选源，或 action=add url=... 手动添加）"
        lines = [f"共 {len(sources)} 个订阅源："]
        for i, s in enumerate(sources, 1):
            lines.append(f"{i}. {s.get('name') or s.get('url')} | {s.get('url')}")
        return "\n".join(lines)
    if act == "preset":
        sources = _load_rss_sources()
        existing = {s.get("url") for s in sources}
        added = [s for s in RSS_PRESET_SOURCES if s["url"] not in existing]
        if not added:
            return "精选源均已订阅"
        _save_rss_sources(sources + added)
        return f"已添加 {len(added)} 个精选源：" + "、".join(s["name"] for s in added)
    if act == "add":
        u = str(url).strip()
        if len(u) > 2048 or not u.startswith(("http://", "https://")):
            return "错误：url 必须是 http(s) 开头的 RSS 源地址"
        err = _safe_url(u)
        if err:
            return f"错误：{err}"
        sources = _load_rss_sources()
        if any(s.get("url") == u for s in sources):
            return "该源已订阅"
        sources.append({"url": u, "name": "", "added": datetime.now().isoformat(timespec="seconds")})
        if _save_rss_sources(sources):
            return f"已添加订阅源（当前共 {len(sources)} 个）：{u}"
        return "错误：订阅保存失败"
    if act == "remove":
        u = str(url).strip()
        sources = _load_rss_sources()
        kept = [s for s in sources if s.get("url") != u]
        if len(kept) == len(sources):
            return f"未找到订阅源：{u}"
        if _save_rss_sources(kept):
            return f"已移除订阅源（剩余 {len(kept)} 个）：{u}"
        return "错误：订阅保存失败"
    # fetch
    try:
        import feedparser
    except ImportError:
        return "未安装 feedparser，请先执行 pip_install feedparser 后重试"
    u = str(url).strip()
    if not u.startswith(("http://", "https://")):
        return "错误：url 必须是 http(s) 开头的 RSS 源地址"
    err = _safe_url(u)
    if err:
        return f"错误：{err}"
    # feedparser 6.x 的 parse() 不再支持 timeout 关键字（旧版支持）：
    # 统一用内部线程 + join 超时实现可靠超时，兼容所有版本
    box = {}

    def _parse():
        try:
            # 走 _safe_stream 逐跳 SSRF 校验后抓取，再交给 feedparser 解析字节——
            # 直接 feedparser.parse(url) 会让其内部 urllib 自动跟随 302（绕过硬底线）。
            with _safe_stream("GET", u, timeout=(RSS_FETCH_TIMEOUT or None),
                              headers={"User-Agent": _SEARCH_UA}) as resp:
                resp.raise_for_status()
                content = resp.read()
            box["parsed"] = feedparser.parse(content)
        except Exception as e:
            box["err"] = e

    t = threading.Thread(target=_parse, daemon=True)
    t.start()
    t.join(RSS_FETCH_TIMEOUT if (RSS_FETCH_TIMEOUT and RSS_FETCH_TIMEOUT > 0) else None)
    if t.is_alive():
        return f"错误：RSS 抓取超时（>{RSS_FETCH_TIMEOUT} 秒），请稍后重试或检查源地址"
    if "err" in box:
        return f"错误：RSS 抓取失败: {box['err']}"
    parsed = box["parsed"]
    # getattr 兼容 FeedParserDict 与普通对象
    if getattr(parsed, "bozo", 0) and not getattr(parsed, "entries", []):
        return f"错误：无效的 RSS 源（{getattr(parsed, 'bozo_exception', None) or '解析失败'}）"
    import calendar
    from datetime import datetime as _dt

    cutoff_ts = None
    if hours > 0:
        cutoff_ts = time.time() - hours * 3600
    picked = []
    seen = set()
    for e in parsed.entries:
        title = str(getattr(e, "title", "") or "").strip()
        link = str(getattr(e, "link", "") or "").strip()
        if not title and not link:
            continue
        fp = (link or title)
        if fp in seen:
            continue
        seen.add(fp)
        published = getattr(e, "published_parsed", None) or getattr(e, "updated_parsed", None)
        if published:
            try:
                ts = calendar.timegm(published)
            except Exception:
                ts = None
            if cutoff_ts is not None and ts is not None and ts < cutoff_ts:
                continue  # feed 不一定按时间排序：用 continue 而非 break，防乱序源丢条目
        picked.append(e)
        if len(picked) >= lim:
            break
    if not picked:
        return f"来源 {u} 最近 {hours} 小时没有新条目" if hours else f"来源 {u} 没有可显示的条目"
    feed_title = str(getattr(getattr(parsed, "feed", None), "title", "") or "") or u
    lines = [f"来源: {feed_title}（{len(picked)} 条，最近 {hours}h）"]
    for i, e in enumerate(picked, 1):
        title = str(getattr(e, "title", "") or "（无标题）")[:100]
        link = str(getattr(e, "link", "") or "").strip()
        pub = ""
        published = getattr(e, "published_parsed", None) or getattr(e, "updated_parsed", None)
        if published:
            try:
                pub = _dt.fromtimestamp(calendar.timegm(published), _dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
            except Exception:
                pub = ""
        summary = re.sub(r"<[^>]+>", " ", str(getattr(e, "summary", "") or getattr(e, "description", "")))
        summary = re.sub(r"\s+", " ", summary).strip()
        if RSS_SUMMARY_MAX and RSS_SUMMARY_MAX > 0:
            summary = summary[:RSS_SUMMARY_MAX]
        lines.append(f"{i}. {title} | {pub} | {link}")
        if summary:
            lines.append(f"   {summary}")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "webdav",
                "description": "WebDAV 云盘同步（坚果云/Nextcloud/群晖等）：list 列目录 / upload 上传 / download 下载 / delete 删除。连接在 webdav_config.json 配置（密码可加密）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "list / upload / download / delete"},
                        "remote_path": {"type": "string", "description": "远端路径，如 /Documents/report.pdf（默认 /）"},
                        "local_path": {"type": "string", "description": "upload/download 必填：本地文件绝对路径"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='WebDAV 云盘（坚果云/Nextcloud）上传下载',
    preactivate=(('坚果云', 'nextcloud', 'webdav', '云盘同步'),),
    hooks=('egress',),  # P1-A 出网账本：带内容的出网自动留痕（钩子见 tool_hooks.py）
)
def webdav(action="list", remote_path="/", local_path=""):
    """WebDAV 云盘操作：list / upload / download / delete。"""
    act = str(action or "list").strip().lower()
    if act not in ("list", "upload", "download", "delete"):
        return "错误：action 仅支持 list / upload / download / delete"
    cfg, err = _load_webdav_config()
    if cfg is None:
        return err
    remote = str(remote_path or "/").strip()
    if not remote.startswith("/"):
        remote = "/" + remote
    if ".." in remote.split("/") or any(ord(ch) < 32 for ch in remote):
        return "错误：remote_path 非法（禁止 .. 与控制字符）"
    if act == "list":
        body = (
            '<?xml version="1.0"?><d:propfind xmlns:d="DAV:">'
            "<d:prop><d:displayname/><d:getcontentlength/><d:getlastmodified/>"
            "<d:resourcetype/></d:prop></d:propfind>"
        )
        try:
            resp = _webdav_request(
                cfg, "PROPFIND", remote,
                headers={"Depth": "1", "Content-Type": "application/xml"},
                content=body,
            )
        except Exception as e:
            return f"错误：WebDAV 请求失败: {e}"
        if resp.status_code not in (200, 207):
            return f"错误：WebDAV 列表失败（HTTP {resp.status_code}）"
        import xml.etree.ElementTree as ET

        try:
            root = ET.fromstring(resp.text)
        except Exception:
            return "错误：WebDAV 响应解析失败"
        ns = {"d": "DAV:"}
        items = []
        for resp_el in root.findall(".//d:response", ns):
            href_el = resp_el.find("d:href", ns)
            href = (href_el.text if href_el is not None else "") or ""
            props = resp_el.find("d:propstat/d:prop", ns)
            if props is None:
                continue
            dn = props.find("d:displayname", ns)
            sz = props.find("d:getcontentlength", ns)
            mod = props.find("d:getlastmodified", ns)
            rt = props.find("d:resourcetype/d:collection", ns)
            name = (dn.text if dn is not None and dn.text else None) or href.rstrip("/").split("/")[-1] or "/"
            items.append((
                rt is not None,
                name,
                (sz.text if sz is not None else "") or "",
                (mod.text if mod is not None else "") or "",
            ))
        if not items:
            return f"远端目录为空：{remote}"
        lines = [f"远端目录 {remote}："]
        for is_dir, name, size, mod in sorted(items, key=lambda x: (not x[0], x[1].lower())):
            lines.append(f"{'DIR ' if is_dir else 'FILE'} {name} | {size}B | {mod}")
        return "\n".join(lines)
    if act in ("upload", "download"):
        if not str(local_path or "").strip():
            return f"错误：{act} 需要 local_path"
        if act == "download":
            ok, reason = permissions.check_filesystem(local_path, write=True)
            if not ok:
                return reason
            out = permissions.resolve(local_path)
            if not out:
                return "错误：本地路径无效"
            total = 0
            tmp = out + ".part"
            try:
                os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
                client = _http_client()
                if hasattr(client, "stream"):
                    with _safe_stream(
                        "GET", cfg["url"] + remote, timeout=30,
                        auth=(cfg["username"], cfg["password"]),
                    ) as resp:
                        if resp.status_code != 200:
                            return f"错误：下载失败（HTTP {resp.status_code}）"
                        with open(tmp, "wb") as f:
                            for chunk in resp.iter_bytes(64 * 1024):
                                total += len(chunk)
                                if over_limit(total, WEBDAV_MAX_SIZE):
                                    return (f"错误：远端文件超过 {WEBDAV_MAX_SIZE // 1024 // 1024}MB 上限，"
                                            "请分段下载（原文件未改动）")
                                f.write(chunk)
                else:
                    resp = _webdav_request(cfg, "GET", remote)
                    if resp.status_code != 200:
                        return f"错误：下载失败（HTTP {resp.status_code}）"
                    if over_limit(len(resp.content), WEBDAV_MAX_SIZE):
                        return (f"错误：远端文件超过 {WEBDAV_MAX_SIZE // 1024 // 1024}MB 上限，"
                                "请分段下载（原文件未改动）")
                    total = len(resp.content)
                    with open(tmp, "wb") as f:
                        f.write(resp.content)
                os.replace(tmp, out)  # 原子替换：成功前不动目标文件
            except Exception as e:
                return f"错误：WebDAV 下载失败: {e}（原文件未改动）"
            finally:
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass
            return f"已下载 {remote} → {out}（{total} 字节）"
        # upload
        ok, reason = permissions.check_filesystem(local_path, write=False)
        if not ok:
            return reason
        src = permissions.resolve(local_path)
        if not src or not os.path.isfile(src):
            return f"错误：本地文件不存在：{local_path}"
        try:
            if over_limit(os.path.getsize(src), WEBDAV_MAX_SIZE):
                return f"错误：本地文件超过 {WEBDAV_MAX_SIZE // 1024 // 1024}MB 上限，请压缩后上传"
        except Exception as e:
            return f"错误：读取本地文件信息失败: {e}"
        total = 0
        try:
            client = _http_client()
            if hasattr(client, "stream"):
                def _chunks():
                    nonlocal total
                    with open(src, "rb") as f:
                        while True:
                            chunk = f.read(64 * 1024)
                            if not chunk:
                                break
                            total += len(chunk)
                            yield chunk
                # 流式上传：大文件不再一次性读入内存
                with _safe_stream(
                    "PUT", cfg["url"] + remote,
                    auth=(cfg["username"], cfg["password"]),
                    timeout=30,
                    content=_chunks(),
                ) as resp:
                    status_code = resp.status_code
            else:
                # 兼容旧测试/自定义 mock：无 stream 时退化为普通请求
                with open(src, "rb") as f:
                    data = f.read()
                total = len(data)
                resp = _webdav_request(cfg, "PUT", remote, content=data)
                status_code = resp.status_code
        except Exception as e:
            return f"错误：WebDAV 上传失败: {e}"
        if status_code not in (200, 201, 204):
            return f"错误：上传失败（HTTP {status_code}）"
        permissions.audit("webdav_upload", remote, f"{total} 字节")
        return f"已上传 {src} → {remote}（{total} 字节）"
    # delete
    try:
        resp = _webdav_request(cfg, "DELETE", remote)
    except Exception as e:
        return f"错误：WebDAV 删除失败: {e}"
    if resp.status_code not in (200, 204, 404):
        return f"错误：删除失败（HTTP {resp.status_code}）"
    permissions.audit("webdav_delete", remote, "ok")
    return f"已删除远端路径：{remote}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "call_api",
                "description": "通用 HTTP API 调用（万能接口）：GET/POST/PUT/DELETE/PATCH，支持查询参数/JSON/表单/请求头。公网与回环地址（localhost/127.0.0.1）可用；私网/链路本地/保留段默认被 SSRF 硬底线拦截（确需访问可在权限页 network 配置放行）。响应 ≤500KB，超时 ≤180s",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "完整 API 地址（http/https）"},
                        "method": {"type": "string", "description": "请求方法：GET/POST/PUT/DELETE/PATCH/HEAD（默认 GET）"},
                        "params": {"type": "object", "description": "可选：查询参数对象（如 {\"limit\": 10}）"},
                        "json_body": {"type": "object", "description": "可选：JSON 请求体对象"},
                        "data": {"type": "string", "description": "可选：表单/原始请求体"},
                        "headers": {"type": "object", "description": "可选：自定义请求头（≤16 个，如 {\"Authorization\": \"Bearer xxx\"}）"},
                        "timeout": {"type": "integer", "description": "可选：超时秒数（1-180，默认 15）"},
                    },
                    "required": ["url"],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='调用任意 HTTP API',
    preactivate=(('调用接口', 'api请求', '调接口', 'http请求'),),
    hooks=('egress',),  # P1-A 出网账本：带内容的出网自动留痕（钩子见 tool_hooks.py）
)
def call_api(url, method="GET", params=None, json_body=None, data=None,
             headers=None, timeout=15):
    """通用外部 API 调用（自主 AI 的"万能接口"）。

    支持 GET/POST/PUT/DELETE/PATCH/HEAD，自定义查询参数/JSON 体/表单体/请求头。
    安全约束：仅 http(s) 公网地址（SSRF 防护，与 fetch_url 同规则）；请求头
    禁止 CRLF 注入；响应体 ≤200KB 截断；超时上限 60s。

    Args:
        url: 完整 API 地址（http/https）
        method: 请求方法（默认 GET）
        params: 可选，查询参数 dict（如 {"limit": 10}）
        json_body: 可选，JSON 请求体 dict
        data: 可选，表单/原始请求体
        headers: 可选，自定义请求头 dict（≤8 个）
        timeout: 可选，超时秒数（1-60，默认 15）
    """
    if not url or not str(url).startswith(("http://", "https://")):
        return "错误：url 必须以 http:// 或 https:// 开头"
    method = str(method or "GET").strip().upper()
    if method not in CALL_API_METHODS:
        return f"错误：method 仅支持 {'/'.join(CALL_API_METHODS)}"
    try:
        timeout = clamp_int(timeout or 15, 15, lo=1, hi=180)
    except (TypeError, ValueError):
        timeout = 15
    hdrs = {}
    if headers:
        if not isinstance(headers, dict):
            return "错误：headers 必须是键值对象"
        if over_limit(len(headers), CALL_API_MAX_HEADERS):
            return f"错误：headers 最多 {CALL_API_MAX_HEADERS} 个"
        for k, v in headers.items():
            k, v = str(k).strip(), str(v or "").strip()
            if not k or not re.match(r"^[A-Za-z0-9\-]+$", k):
                return f"错误：请求头名称不合法：{k}"
            if "\r" in v or "\n" in v:
                return "错误：请求头值禁止包含换行（防 CRLF 注入）"
            hdrs[k] = v
    try:
        kw = {"params": params} if params else {}
        if json_body is not None:
            kw["json"] = json_body
        if data is not None:
            kw["data"] = data
        raw = b""
        truncated = False
        status_code = 0
        content_type = ""
        # 流式读取：大响应不再全量进内存，超过上限立即断开连接。
        # 走默认 SSRF 校验（此前传 None-validator 直接放开首跳，可打 169.254.169.254，
        # 击穿 security 的「不可绕过硬底线」；如需访问内网请在安全设置里放行回环）。
        with _safe_stream(
            method, url,
            headers=hdrs or None, timeout=timeout, **kw
        ) as resp:
            resp.raise_for_status()
            status_code = resp.status_code
            content_type = (resp.headers or {}).get("content-type", "") if hasattr(resp.headers, "get") else ""
            if hasattr(resp, "iter_bytes"):
                for chunk in resp.iter_bytes(64 * 1024):
                    raw += chunk
                    if CALL_API_MAX_BYTES and CALL_API_MAX_BYTES > 0 and len(raw) >= CALL_API_MAX_BYTES:
                        truncated = True
                        break
            else:
                # 兼容旧测试/自定义 mock 的普通响应对象（无流式接口）
                raw = getattr(resp, "content", b"") or b""
                truncated = over_limit(len(raw), CALL_API_MAX_BYTES)
                if truncated:
                    raw = raw[:CALL_API_MAX_BYTES]
        body = raw
        # 统一编码口径：BOM → 声明 charset（含多参数头）→ <meta charset> → utf-8 → gb18030 → latin-1
        _slice = body[:CALL_API_MAX_BYTES] if (CALL_API_MAX_BYTES and CALL_API_MAX_BYTES > 0) else body
        text = decode_bytes(_slice, content_type)
        # JSON 美化输出（若可解析），便于阅读
        try:
            if content_type.startswith("application/json"):
                import json as _json
                text = _json.dumps(_json.loads(text), ensure_ascii=False, indent=2)
        except Exception:
            pass
        head = f"HTTP {status_code} · {method} {url.split('?')[0][:80]}"
        if truncated:
            head += f" · 响应已截断（>{CALL_API_MAX_BYTES // 1024}KB，显示前 {CALL_API_MAX_BYTES // 1024}KB）"
        return f"{head}\n\n{text}" if text.strip() else head
    except Exception as e:
        return f"错误：API 调用失败（{type(e).__name__}: {str(e)[:120]}）"


@tool(
        {
            "type": "function",
            "function": {
                "name": "track_web",
                "description": "持续感知：追踪网页内容变化（抓取页面计算指纹对比上次）；首次建立基线、之后返回无变化或已更新；适合追踪公告/文档/价格页",
                "parameters": {
                    "type": "object",
                    "properties": {"url": {"type": "string", "description": "要追踪的 http(s) 网页 URL"}},
                    "required": ["url"],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='网页更新追踪',
    preactivate=(('网页更新', '追踪网页', '页面变化', '监控网址', '网页变化'),),
)
def track_web(url):
    """持续感知：追踪网页内容变化。抓取页面内容并计算指纹，与上次对比。
    首次建立基线；之后返回「无变化」或「已更新」。适合追踪公告/文档/价格页。"""
    err = _safe_url(url)
    if err:
        return f"错误：{err}"
    try:
        text = _fetch_url_raw(url)
        if text.startswith("错误"):
            return text
        import hashlib
        digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]
        title = text[:80].replace("\n", " ")
    except Exception as e:
        return f"错误：{e}"
    state = _load_watch_state()
    webs = state.setdefault("web", {})
    prev = webs.get(url)
    if prev is None:
        webs[url] = {"hash": digest, "title": title}
        _save_watch_state(state)
        return f"已建立网页基线：{url}\n内容摘要：{title}…"
    if prev.get("hash") == digest:
        return f"无变化：{url}\n内容与上次一致（摘要：{title}…）"
    webs[url] = {"hash": digest, "title": title}
    _save_watch_state(state)
    return f"🔔 网页已更新：{url}\n旧摘要：{str(prev.get('title', ''))[:60]}…\n新摘要：{title}…"


@tool(
        {
            "type": "function",
            "function": {
                "name": "fetch_blocked",
                "description": "抓取被墙/国际站点（linux.do、Google、archive.org 等）的文本/JSON 内容，自动使用本机机场节点代理 + 浏览器指纹绕过封锁。适用于 fetch_url 超时/失败或被墙的场景",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "目标网址，完整 URL 含 http(s)://"},
                        "proxy": {"type": "string", "description": "可选：代理节点，形如 https://user:pass@server:port，留空自动发现"},
                    },
                    "required": ["url"],
                },
            },
        },
    groups=['🌐 浏览器与网页'],
    phrases='抓取被墙站点（代理+指纹绕过封锁）',
    preactivate=(('被墙', '爬墙', '代理抓取', '绕过封锁', '抓不了'),),
)
def _run_fetch_blocked(url, proxy=None, **kwargs):
    """工具分发：fetch_blocked（按需能力，模块缺失时明确提示）。

    与其他工具一致使用具名参数签名（分发器以 fn(**args) 调用）——
    此前误写成单个 dict 参数导致 unexpected keyword argument 'url'。
    """
    if _fetch_blocked_impl is None:
        return "错误：fetch_blocked 能力未安装（需要将 fetch_blocked.py 放入程序目录并启用后可用）"
    if not str(url or "").startswith(("http://", "https://")):
        return "错误：URL 必须以 http:// 或 https:// 开头"
    # SSRF 校验由 fetch_blocked.py 内部实现执行（含内网/元数据拦截）；
    # 包装层只做协议与参数分发，避免在 DNS 被测试/网络环境临时改写时误伤。
    return _fetch_blocked_impl(url, proxy)


# P2-4：schema 名别名 —— fetch_blocked 与模块名保留字冲突，实现函数用 _run_fetch_blocked；
# 显式别名让「按工具名访问」路径（dc.fetch_blocked / agent_tools.fetch_blocked）恢复成立，
# 与其余 134 个工具 dc.<tool_name> 形态一致；TOOL_CALL_MAP 仍指向同一函数对象。
fetch_blocked = _run_fetch_blocked


@tool(
    {
        "type": "function",
        "function": {
            "name": "tencent_drive",
            "description": (
                "腾讯网盘（tdrive CLI）文件通道：查看授权状态、列云端目录、上传本地文件/目录到腾讯网盘、"
                "从网盘下载、新建云端目录、删除云端文件、发起授权登录。用户说「传到网盘 / 保存到腾讯网盘 / "
                "备份到网盘 / 看看网盘里有什么 / 从网盘下载」时使用。上传/建目录/删除等云端写操作自动带当前 Agent 名；"
                "删除必须显式 confirm=true；授权登录返回腾讯官方授权链接，需用户亲自点击完成。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "ls", "upload", "download", "mkdir", "delete", "login", "version"],
                        "description": "操作：status 查授权与账户；ls 列目录；upload 上传本地文件/目录；download 下载云端文件；mkdir 新建云端目录；delete 删除（需 confirm=true）；login 发起授权；version 查版本",
                    },
                    "local_path": {"type": "string", "description": "upload/download 时的本地路径（工作区相对或绝对路径）"},
                    "remote_path": {"type": "string", "description": "云端路径，如 tdrive:/鲸语AI/插件 或 tdrive:/；ls 不传则列出配置的默认云端目录"},
                    "overwrite": {"type": "boolean", "description": "upload 同名是否覆盖（默认 false 自动改名保留旧文件）；download 本地已存在时是否覆盖（默认 false）"},
                    "confirm": {"type": "boolean", "description": "delete 删除云端文件时必须显式传 true"},
                },
                "required": ["action"],
            },
        },
    },
    groups=['🌐 浏览器与网页'],
    phrases='腾讯网盘 tdrive 上传网盘 下载网盘文件 网盘目录 备份到网盘 云端文件 发起网盘授权',
    preactivate=(('网盘', '腾讯网盘', 'tdrive', '微云', '云端目录', '上传到网盘', '传到网盘', '存到网盘', '保存到网盘', '备份到网盘', '网盘里有什么', '网盘下载'),),
)
def tencent_drive(action="status", local_path="", remote_path="", overwrite=False, confirm=False):
    import os
    import json
    import deepseek_client as _dc
    import permissions
    import tencent_drive_cli as tdc

    act = str(action or "status").strip().lower()
    data_dir = str(getattr(_dc, "DATA_DIR", "") or "")
    cfg = tdc.load_config(data_dir)
    exe = tdc.find_cli(cfg)
    if not exe:
        return "错误：未找到腾讯网盘 tdrive CLI，请先安装并授权腾讯网盘 Skill（tdrive.exe 默认在 %LOCALAPPDATA%\\Programs\\tdrive）"
    if act == "status":
        res = tdc.account(data_dir)
        if res.get("connected"):
            return "腾讯网盘已连接：%s（Agent：%s，云端默认目录：%s）" % (
                res.get("agent_display") or res.get("agent_name"), res.get("agent_name"), cfg.get("default_remote_dir"))
        return "腾讯网盘尚未完成授权（Agent：%s）：%s。可调用 tencent_drive(action='login') 获取授权链接。" % (
            res.get("agent_name"), res.get("message") or res.get("error") or "请先登录")
    if act == "login":
        res = tdc.login_start(data_dir)
        if not res.get("ok"):
            return "错误：发起腾讯网盘授权失败：%s" % res.get("error")
        return "请在浏览器打开以下链接完成腾讯网盘授权（授权完成后无需其它操作，本机会在后台自动完成登录）：\n%s\n完成后告诉我，我再用 tencent_drive(action='status') 确认。" % res.get("link")
    if act == "version":
        res = tdc.run_cli(data_dir, ["version"], timeout=20)
        return res.get("raw") or res.get("error") or ("exit %s" % res.get("code"))

    def _remote(p):
        s = str(p or "").strip() or cfg.get("default_remote_dir") or "tdrive:/"
        if s.startswith("/"):
            return "tdrive:" + s
        if not s.startswith("tdrive:") and not __import__("re").match(r"^[A-Za-z0-9_-]+:/", s):
            return "tdrive:/" + s
        return s

    agent = cfg.get("agent_name") or tdc.DEFAULT_AGENT
    if act == "ls":
        remote = _remote(remote_path)
        res = tdc.run_cli(data_dir, ["ls", remote], agent_name=agent)
        if not res.get("ok"):
            return "错误：列腾讯网盘目录失败：%s%s" % (res.get("error") or res.get("message"),
                                                ("（" + res["hint"] + "）") if res.get("hint") else "")
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        files = data.get("files") if isinstance(data.get("files"), list) else []
        if not files:
            return "云端目录 %s 为空。" % remote
        lines = ["云端目录 %s 共 %d 项：" % (remote, len(files))]
        for it in files[:50]:
            if not isinstance(it, dict):
                continue
            kind = "目录" if str(it.get("file_type")) in ("1", "2", "folder", "dir") else "文件"
            lines.append("- [%s] %s  (id=%s%s)" % (
                kind, it.get("name") or it.get("title") or "未命名", it.get("file_id") or "",
                (", " + str(it.get("size")) + " 字节") if it.get("size") else ""))
        if data.get("has_next") and data.get("next_command"):
            lines.append("还有下一页，可继续调用 ls。")
        return "\n".join(lines)
    if act == "mkdir":
        if not str(remote_path or "").strip():
            return "错误：mkdir 需要 remote_path（如 tdrive:/鲸语AI/插件）"
        remote = _remote(remote_path)
        res = tdc.run_cli(data_dir, ["mkdir", remote, "--agent-name", agent], agent_name=agent)
        if not res.get("ok"):
            return "错误：新建云端目录失败：%s" % (res.get("error") or res.get("message"))
        return "已创建云端目录：%s" % remote
    if act == "upload":
        src = permissions.resolve(str(local_path or "").strip())
        if not src or not os.path.exists(src):
            return "错误：本地路径不存在或不在工作区：%s" % local_path
        ok, reason = permissions.check_filesystem(src, write=False)
        if not ok:
            return reason
        remote = _remote(remote_path)
        args = ["cp", src, remote, "--agent-name", agent, "--conflict",
                "replace" if overwrite else "rename", "--sync"]
        res = tdc.run_cli(data_dir, args, agent_name=agent, timeout=180)
        if not res.get("ok"):
            return "错误：上传到腾讯网盘失败：%s%s" % (res.get("error") or res.get("message"),
                                              ("（" + res["hint"] + "）") if res.get("hint") else "")
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        return "已上传到腾讯网盘：%s（mode=%s, file_id=%s, source_agent=%s）" % (
            data.get("dst") or remote, data.get("mode") or "", data.get("file_id") or "",
            data.get("source_agent") if data.get("source_agent") is not None else agent)
    if act == "download":
        remote = _remote(remote_path)
        dst = permissions.resolve(str(local_path or "").strip()) if str(local_path or "").strip() else ""
        if not dst:
            name = str(remote).rstrip("/").rsplit("/", 1)[-1] or "tdrive_download"
            dst = os.path.join(getattr(permissions, "WORKSPACE_DIR", "") or "", name)
        if os.path.exists(dst) and not overwrite:
            return "错误：本地已存在同名路径 %s；确认覆盖请传 overwrite=true" % dst
        ok, reason = permissions.check_filesystem(os.path.dirname(dst) or dst, write=True)
        if not ok:
            return reason
        res = tdc.run_cli(data_dir, ["cp", remote, dst, "--agent-name", agent], agent_name=agent, timeout=180)
        if not res.get("ok"):
            return "错误：从腾讯网盘下载失败：%s%s" % (res.get("error") or res.get("message"),
                                                ("（" + res["hint"] + "）") if res.get("hint") else "")
        return "已从腾讯网盘下载到本地：%s" % dst
    if act == "delete":
        if not confirm:
            return "需要确认：删除云端文件不可撤销，请先与用户确认，再传 confirm=true 重试"
        if not str(remote_path or "").strip():
            return "错误：delete 需要 remote_path"
        remote = _remote(remote_path)
        res = tdc.run_cli(data_dir, ["rm", remote, "--agent-name", agent, "-y"], agent_name=agent)
        if not res.get("ok"):
            return "错误：删除云端文件失败：%s" % (res.get("error") or res.get("message"))
        return "已删除云端路径：%s" % remote
    return "错误：未知 action：%s（可用：status / ls / upload / download / mkdir / delete / login / version）" % act


__all__ = ['fetch_blocked', '_run_fetch_blocked', 'fetch_url', 'download_file', 'search_web', 'search_github', 'search_realtime', 'browser_navigate', 'web_screenshot', 'net_diagnose', 'fetch_url_smart', 'rss_fetch', 'webdav', 'call_api', 'track_web', 'tencent_drive']
