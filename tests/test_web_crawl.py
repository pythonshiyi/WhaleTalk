"""web_crawl 回归：解析 / 去重 / 存储检索 / 增量闭环 / 健康处置 / 能力包契约。

端到端用例起本地 HTTP 服务（127.0.0.1 回环放行），走真实 _fetch_url_raw 出口；
不触外网、不写真实 data/（WHALETALK_WEB_CRAWL_DIR 指向 tmp_path）。
"""
from __future__ import annotations

import copy
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from web_crawl import fetcher
from web_crawl.config import DEFAULT_CONFIG, DEFAULT_SOURCES, db_path, load_config
from web_crawl.extract import (
    canonical_url,
    chunk_text,
    clean_text,
    detect_lang,
    extract_jsonld_article,
    extract_links,
    extract_texts,
    hamming,
    parse_epoch,
    parse_feed,
    quality_gate,
    simhash,
)
from web_crawl.store import Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── 1. 解析 / 归一化单元用例 ──────────────────────────────────────────────

def test_canonical_url_strips_tracking_and_fragment():
    raw = "HTTPS://Example.COM:443/posts/1/?utm_source=x&b=2&a=1&spm=abc#sec"
    assert canonical_url(raw) == "https://example.com/posts/1/?a=1&b=2"
    assert canonical_url("../2.html", base="https://example.com/posts/1/") == "https://example.com/posts/2.html"
    assert canonical_url("javascript:void(0)") is None
    assert canonical_url("mailto:a@b.com") is None
    # 语义参数不能误删
    assert "page=2" in canonical_url("https://example.com/list?page=2&utm_medium=rss")


def test_clean_text_strips_noise_and_keeps_paragraphs():
    html = (
        "<html><head><script>var a=1</script><style>.x{}</style></head><body>"
        "<nav>首页 导航</nav><article><h1>标题</h1><p>第一段&nbsp;正文。</p>"
        "<p>第二段 &amp; 内容。</p></article><footer>版权</footer></body></html>"
    )
    text = clean_text(html)
    assert "var a=1" not in text and "导航" not in text and "版权" not in text
    assert "第一段 正文。" in text and "第二段 & 内容。" in text
    assert "\n" in text


def test_parse_feed_rss_and_atom():
    rss = """<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
    <channel><item><title>RSS 标题</title><link>https://e.com/a</link>
    <pubDate>Mon, 21 Dec 2026 08:00:00 GMT</pubDate><dc:creator xmlns:dc="http://purl.org/dc/elements/1.1/">作者甲</dc:creator>
    <description>摘要</description><content:encoded><![CDATA[<p>正文内容</p>]]></content:encoded></item></channel></rss>"""
    items, err = parse_feed(rss)
    assert err == "" and len(items) == 1
    assert items[0]["title"] == "RSS 标题" and items[0]["url"] == "https://e.com/a"
    assert items[0]["author"] == "作者甲" and "正文内容" in items[0]["content_html"]

    atom = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
    <entry><title>Atom 标题</title><link rel="alternate" href="https://e.com/b"/>
    <published>2026-12-20T10:00:00Z</published><author><name>乙</name></author>
    <content type="html">&lt;p&gt;Atom 正文&lt;/p&gt;</content></entry></feed>"""
    items, err = parse_feed(atom)
    assert err == "" and len(items) == 1
    assert items[0]["url"] == "https://e.com/b" and items[0]["published"].startswith("2026-12-20")
    assert "Atom 正文" in clean_text(items[0]["content_html"])

    bad, err = parse_feed("<rss><channel><item>")
    assert bad == [] and "XML 解析失败" in err
    # 入口改版成 HTML（哪怕恰好是合法 XML）必须判解析失败，而不是静默「空 feed」
    html_items, html_err = parse_feed("<html><body>站点改版，不再提供 feed</body></html>")
    assert html_items == [] and "不是 RSS/Atom" in html_err


def test_parse_epoch_formats():
    assert parse_epoch("Mon, 21 Dec 2026 08:00:00 GMT") == 1797840000
    assert parse_epoch("2026-12-20T10:00:00Z") == 1797760800
    assert parse_epoch("2026年12月20日 10:00") == 1797724800
    assert parse_epoch(1797760800000, "epoch_ms") == 1797760800
    assert parse_epoch(1797760800, "auto") == 1797760800
    assert parse_epoch("不是日期") is None and parse_epoch("") is None and parse_epoch(None) is None


def test_simhash_similarity_and_hamming():
    a = "深度学习模型在自然语言处理任务上取得了显著进展，尤其是大语言模型的推理能力提升明显。"
    b = "深度学习模型在自然语言处理任务上取得了显著进展，尤其是大语言模型的推理能力提升非常明显。"
    c = "今天天气晴朗，适合去公园散步，顺便买一些水果和蔬菜回家做晚饭。"
    assert simhash(a) == simhash(a)
    assert hamming(simhash(a), simhash(b)) <= 6
    assert hamming(simhash(a), simhash(c)) > 10
    assert simhash("") == 0


def test_chunk_text_respects_size_and_overlap():
    para = "。".join(f"第{i}句话讲的是一个关于检索系统分块策略的细节" for i in range(60)) + "。"
    chunks = chunk_text(para, size=300, overlap=40)
    assert len(chunks) >= 3
    assert all(len(c) <= 300 for c in chunks)
    assert chunks[0][-10:] in chunks[1]  # 相邻块有重叠，跨块答案不被切断
    assert chunk_text("") == []


def test_quality_gate_rejects_noise():
    assert quality_gate("", "正文" * 100) == (False, "empty_title")
    assert quality_gate("标题", "") == (False, "empty_content")
    assert quality_gate("标题", "太短") == (False, "too_short")
    noisy = " ".join(["/", "|", "»", "1", "2", "3"] * 20)
    ok, reason = quality_gate("标题", noisy, min_chars=40)
    assert not ok and reason == "text_ratio_low"
    assert quality_gate("标题", "这是一段足够长的正文内容，" * 10, min_chars=80) == (True, "")
    assert detect_lang("这是一段中文正文内容") == "zh"
    assert detect_lang("This is an English article about retrieval systems.") == "en"
    assert detect_lang("12345 !!!") == "unknown"


def test_html_selectors_jsonld_and_links():
    page = (
        "<html><head><script type='application/ld+json'>"
        + json.dumps({"@type": "NewsArticle", "headline": "结构化标题",
                      "articleBody": "结构化正文内容，长度足够用于抽验。", "datePublished": "2026-12-20T10:00:00Z",
                      "author": {"@type": "Person", "name": "结构化作者"}}, ensure_ascii=False)
        + "</script></head><body><article class='post'><h1>模板标题</h1>"
        "<div class='share'>分享按钮</div><div class='body'><p>模板正文一</p><p>模板正文二</p></div>"
        "</article></body></html>"
    )
    jl = extract_jsonld_article(page)
    assert jl["title"] == "结构化标题" and jl["author"] == "结构化作者" and "结构化正文" in jl["content"]
    texts = extract_texts(page, ["div.body"], remove_selectors=["div.share"])
    assert len(texts) == 1 and "模板正文一" in texts[0] and "模板正文二" in texts[0]
    assert extract_texts(page, ["article .post"]) == []  # 不支持后代选择器：返回空而不是乱匹配
    links = extract_links("<ul><li><a class='t' href='/a'>甲</a></li><li><a class='t' href='/b'>乙</a></li></ul>",
                          ["a.t"])
    assert [x["href"] for x in links] == ["/a", "/b"] and links[0]["text"] == "甲"


# ── 2. 配置层 ─────────────────────────────────────────────────────────────

def test_load_config_merges_user_file(tmp_path, monkeypatch):
    d = tmp_path / "wc"
    d.mkdir()
    monkeypatch.setenv("WHALETALK_WEB_CRAWL_DIR", str(d))
    assert load_config() == DEFAULT_CONFIG                        # 无用户文件 = 默认配置
    (d / "sources.json").write_text(json.dumps({
        "request": {"rps": 0.2},
        "health": {"min_success_rate": 0.8},
        "sources": [
            {"id": "ruanyifeng", "enabled": False, "max_items_per_run": 3},
            {"id": "myblog", "name": "我的源", "kind": "rss", "url": "https://example.com/feed"},
        ],
    }), encoding="utf-8")
    cfg = load_config()
    assert cfg["request"]["rps"] == 0.2 and cfg["request"]["max_retries"] == DEFAULT_CONFIG["request"]["max_retries"]
    assert cfg["health"]["min_success_rate"] == 0.8 and cfg["health"]["pause_minutes"] == 180
    by_id = {s["id"]: s for s in cfg["sources"]}
    assert by_id["ruanyifeng"]["enabled"] is False and by_id["ruanyifeng"]["max_items_per_run"] == 3
    assert by_id["ruanyifeng"]["url"] == DEFAULT_SOURCES[0]["url"]   # 未覆盖的字段保留默认
    assert by_id["myblog"]["enabled"] is True                         # 新源默认启用
    # 内置默认不被就地修改
    assert DEFAULT_SOURCES[0]["max_items_per_run"] == 12


# ── 3. 存储与检索 ─────────────────────────────────────────────────────────

def _rec(url, content, sh=None, source="s1", published=1797760800):
    return {
        "source_id": source, "url": url, "canonical_url": canonical_url(url), "external_id": "",
        "title": "标题 " + url, "content": content, "author": "作者", "published_at": published,
        "lang": detect_lang(content), "fetched_at": 1797760800, "first_seen_at": 1797760800,
        "last_checked_at": 1797760800, "raw_hash": "r" + url[-4:], "content_hash": "h" + url[-4:],
        "simhash": simhash(content) if sh is None else sh, "snapshot": "", "status": "active",
    }


def test_store_search_chinese_english_and_filters(tmp_path):
    with Store(str(tmp_path / "i.db")) as st:
        assert st.fts == "trigram"
        body = "检索系统需要处理中文分词与索引更新问题。" * 30 + " key phrase retrieval pipeline " * 20
        doc_id = st.insert_doc(_rec("https://e.com/a", body, published=1000), chunk_text(body, 300, 40))
        other = "另一篇关于烹饪和旅行的文章内容。" * 30 + " completely different topic " * 20
        st.insert_doc(_rec("https://e.com/b", other, source="s2", published=2000), chunk_text(other, 300, 40))
        hits = st.search("检索系统")
        assert len(hits) == 1 and hits[0]["doc_id"] == doc_id and "检索系统" in hits[0]["snippet"]
        en = st.search("retrieval pipeline")
        assert en and en[0]["doc_id"] == doc_id
        assert st.search("检索系统", source="s2") == []
        assert st.search("检索系统", since_epoch=1500) == []          # published_at=1000 早于过滤窗口
        assert st.search("关键词不存在的词") == []
        # 2 字中文词（短于 trigram）必须走 LIKE 兜底仍能命中
        assert st.search("索引") and st.search("索引")[0]["doc_id"] == doc_id
        # 更新文档：旧分块与索引必须被清掉
        new_body = "全新的内容主题：海洋生物学与珊瑚礁保护。" * 30
        rec = _rec("https://e.com/a", new_body, published=1000)
        st.update_doc(doc_id, rec, chunk_text(new_body, 300, 40))
        assert st.search("检索系统") == []
        assert st.search("海洋生物学")[0]["doc_id"] == doc_id
        assert st.counts()["documents"] == 2


def test_store_near_duplicate_bands(tmp_path):
    with Store(str(tmp_path / "i.db")) as st:
        sh = 0xF234_5678_9ABC_DEF0 - (1 << 64)   # 有符号 64 位指纹（最高位为 1，验证不溢出）
        doc_id = st.insert_doc(_rec("https://e.com/1", "正文一" * 100, sh=sh), ["正文一" * 100])
        assert st.find_near_dup(sh ^ 0b11, exclude_id=0) == doc_id        # 距离 2 ≤ 3
        assert st.find_near_dup(sh ^ 0xFF, exclude_id=0) is None          # 距离 8 > 3
        assert st.find_near_dup(sh, exclude_id=doc_id) is None            # 排除自身：同 URL 内容更新不被当重复


# ── 4. 端到端：本地 HTTP 服务上的增量闭环 ────────────────────────────────

ATOM_TMPL = """<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>{title}</title><link rel="alternate" href="{base}/p/{slug}"/>
<published>2026-12-20T10:00:00Z</published><author><name>测试作者</name></author>
<content type="html">&lt;p&gt;{body}&lt;/p&gt;</content></entry></feed>"""


class _Server:
    def __init__(self):
        self.routes: dict[str, tuple[int, str, str]] = {}
        self.hits: list[str] = []

    def start(self):
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer.hits.append(self.path)
                item = outer.routes.get(self.path)
                if item is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                code, ctype, body = item
                data = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def srv():
    s = _Server().start()
    yield s
    s.stop()


@pytest.fixture
def env(tmp_path, monkeypatch):
    d = tmp_path / "wc"
    monkeypatch.setenv("WHALETALK_WEB_CRAWL_DIR", str(d))
    fetcher.reset_limiter_cache()
    return d


def _cfg(sources, **health):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["request"] = {**DEFAULT_CONFIG["request"], "rps": 2000, "max_retries": 0,
                      "backoff_base": 0, "blocked_backoff_base": 0, "respect_robots": True}
    cfg["health"] = {**DEFAULT_CONFIG["health"], **health}
    cfg["sources"] = sources
    return cfg


def _rss_source(base, **kw):
    src = {"id": "t_rss", "name": "测试 RSS", "kind": "rss", "url": f"{base}/feed.xml",
           "enabled": True, "min_interval_minutes": 60, "recrawl_minutes": 1440,
           "max_items_per_run": 10, "detail": False, "min_content_chars": 80,
           "extract": {"content": [], "title": [], "use_jsonld": False}}
    src.update(kw)
    return src


def test_e2e_incremental_dedup_and_search(env, srv):
    from web_crawl import crawl
    long_body = "检索系统的增量更新需要依靠正文哈希与去重策略来避免重复索引。" * 6
    srv.routes["/robots.txt"] = (200, "text/plain", "User-agent: *\nAllow: /\n")
    srv.routes["/feed.xml"] = (200, "application/atom+xml", ATOM_TMPL.format(
        base=srv.base, slug="1", title="第一篇", body=long_body))
    cfg = _cfg([_rss_source(srv.base)])
    t0 = 1_800_000_000
    with Store(db_path()) as st:
        r1 = crawl.run_once(cfg=cfg, now=t0, store=st)
        res = r1["results"][0]
        assert not res["skipped"] and res["status"] == "ok", res
        assert res["counts"]["new"] == 1 and res["counts"]["discovered"] == 1
        assert r1["indexed"]["documents"] == 1 and r1["indexed"]["chunks"] >= 1
        doc = st.get_doc_by_url(f"{srv.base}/p/1")
        assert doc["published_at"] == 1797760800 and doc["lang"] == "zh"
        assert doc["snapshot"] and (env / "snapshots" / doc["snapshot"]).exists()   # 原文快照 gzip 落盘
        hits = crawl.search_index("增量更新", cfg=cfg, now=t0, store=st)
        assert len(hits) == 1 and hits[0]["url"] == f"{srv.base}/p/1" and hits[0]["source_id"] == "t_rss"
        assert crawl.search_index("增量更新", source="测试 RSS", cfg=cfg, now=t0, store=st)

        # 未到重抓间隔 → 增量跳过，不发请求
        hits_before = len(srv.hits)
        r_skip = crawl.run_once(cfg=cfg, now=t0 + 60, store=st)
        assert r_skip["results"][0]["skipped"] and "重抓间隔" in r_skip["results"][0]["reason"]
        assert len(srv.hits) == hits_before

        # 间隔已到但内容未变 → unchanged，不新增分块
        r2 = crawl.run_once(cfg=cfg, now=t0 + 3600, store=st)
        assert r2["results"][0]["counts"]["unchanged"] == 1 and r2["results"][0]["counts"]["new"] == 0
        assert st.counts()["documents"] == 1 and st.counts()["chunks"] == r1["indexed"]["chunks"]

        # 内容变化 → 同 URL 更新（更新而非新增，索引替换）
        changed = "改写后的正文：量子计算与纠错编码的新进展，覆盖硬件与算法两个方向。" * 6
        srv.routes["/feed.xml"] = (200, "application/atom+xml", ATOM_TMPL.format(
            base=srv.base, slug="1", title="第一篇（修订）", body=changed))
        r3 = crawl.run_once(cfg=cfg, now=t0 + 7200, force=True, store=st)
        assert r3["results"][0]["counts"]["updated"] == 1 and r3["results"][0]["counts"]["new"] == 0
        assert st.counts()["documents"] == 1
        assert crawl.search_index("增量更新", cfg=cfg, now=t0, store=st) == []
        assert crawl.search_index("量子计算", cfg=cfg, now=t0, store=st)

        # 另一 URL 转载同样正文 → SimHash 近重复被拦下
        srv.routes["/feed2.xml"] = (200, "application/atom+xml", ATOM_TMPL.format(
            base=srv.base, slug="2", title="转载", body=changed))
        src2 = _rss_source(srv.base, id="t_rss2", name="转载源", url=f"{srv.base}/feed2.xml")
        r4 = crawl.run_once(source_ids="t_rss2", cfg=_cfg([src2]), now=t0 + 7200, store=st)
        assert r4["results"][0]["counts"]["near_dup"] == 1 and r4["results"][0]["counts"]["new"] == 0
        assert st.counts()["documents"] == 1


def test_e2e_html_list_and_json_api_templates(env, srv):
    from web_crawl import crawl
    srv.routes["/robots.txt"] = (200, "text/plain", "User-agent: *\nAllow: /\n")
    srv.routes["/list.html"] = (200, "text/html", (
        "<ul><li><a class='item' href='/post/1.html'>列表标题一</a></li>"
        "<li><a class='item' href='/post/2.html'>列表标题二</a></li></ul>"))
    article_body = "这是详情页正文，覆盖了模板选择器抽取、质量门与入库的完整链路。" * 4
    srv.routes["/post/1.html"] = (200, "text/html", (
        "<html><head><script type='application/ld+json'>"
        + json.dumps({"@type": "BlogPosting", "headline": "JSON-LD 标题一", "articleBody": article_body,
                      "datePublished": "2026-12-19T08:00:00Z", "author": {"name": "甲"}}, ensure_ascii=False)
        + "</script></head><body><article><div class='share'>分享</div>"
          "<div class='entry'>模板正文不应优先于 JSON-LD " + article_body + "</div></article></body></html>"))
    srv.routes["/post/2.html"] = (200, "text/html", (
        "<html><body><article><div class='share'>分享</div>"
        "<div class='entry'><p>第二篇模板正文内容，关于分布式数据库的一致性协议与工程取舍，"
        "覆盖副本同步、故障切换与读写冲突处理等多个方面，正文长度满足质量门下限。</p></div>"
        "</article></body></html>"))
    html_src = {"id": "t_html", "name": "测试列表站", "kind": "html", "url": f"{srv.base}/list.html",
                "enabled": True, "min_interval_minutes": 60, "recrawl_minutes": 1440,
                "max_items_per_run": 5, "min_content_chars": 60, "list_item": "a.item",
                "extract": {"content": ["div.entry", "article"], "remove": ["div.share"],
                            "title": "h1", "use_jsonld": True}}
    srv.routes["/api/list.json"] = (200, "application/json", json.dumps([{"id": 7}, {"id": 8}]))
    srv.routes["/api/item/7.json"] = (200, "application/json", json.dumps({
        "id": 7, "title": "官方 API 标题七", "url": "https://news.example.com/7",
        "text": "官方 API 返回的正文内容，说明结构化入口比 DOM 模板更稳定。" * 4,
        "by": "api_author", "time": 1797760800}, ensure_ascii=False))
    srv.routes["/api/item/8.json"] = (200, "application/json", json.dumps({
        "id": 8, "title": "Ask 帖子无外链", "text": "没有外链的帖子走 url_template 生成讨论链接，正文同样入库。" * 4,
        "by": "ask_author", "time": 1797760900}, ensure_ascii=False))
    api_src = {"id": "t_api", "name": "测试 JSON API", "kind": "json_api", "url": f"{srv.base}/api/list.json",
               "enabled": True, "min_interval_minutes": 30, "recrawl_minutes": 60,
               "max_items_per_run": 5, "min_content_chars": 60, "items_path": "", "id_field": "",
               "detail_url": f"{srv.base}/api/item/{{id}}.json",
               "url_template": "https://news.example.com/item/{id}",
               "fields": {"title": "title", "url": "url", "content": "text", "author": "by", "published": "time"},
               "published_unit": "epoch_s", "extract": {"content": [], "use_jsonld": False}}
    cfg = _cfg([api_src, html_src])
    t0 = 1_800_000_000
    with Store(db_path()) as st:
        r = crawl.run_once(cfg=cfg, now=t0, store=st)
        by = {x["source_id"]: x for x in r["results"]}
        assert by["t_html"]["counts"]["new"] == 2, json.dumps(by["t_html"], ensure_ascii=False)
        assert by["t_api"]["counts"]["new"] == 2, json.dumps(by["t_api"], ensure_ascii=False)
        doc1 = st.get_doc_by_url(f"{srv.base}/post/1.html")
        assert doc1["title"] == "JSON-LD 标题一" and doc1["author"] == "甲"      # JSON-LD 优先于模板
        assert "分享" not in doc1["content"] and "模板正文不应优先" not in doc1["content"]
        doc2 = st.get_doc_by_url(f"{srv.base}/post/2.html")
        assert "分布式数据库" in doc2["content"] and "分享" not in doc2["content"]
        ask = st.get_doc_by_url("https://news.example.com/item/8")
        assert ask["author"] == "ask_author" and ask["published_at"] == 1797760900
        assert crawl.search_index("分布式数据库", cfg=cfg, now=t0, store=st)
        assert crawl.search_index("结构化入口", cfg=cfg, now=t0, store=st)
        # 有详情页的源：重抓周期内跳过（recrawl_minutes=60 的 API 源在 30 分钟后仍算未到周期，不重复抓）
        hits_before = len(srv.hits)
        r2 = crawl.run_once(cfg=_cfg([api_src]), now=t0 + 1800, store=st)
        assert r2["results"][0]["counts"]["unchanged"] == 2
        assert len(srv.hits) - hits_before == 1                 # 只抓了列表入口，没再抓 2 个详情


def test_e2e_robots_disallow_blocks_before_request(env, srv):
    from web_crawl import crawl
    srv.routes["/robots.txt"] = (200, "text/plain", "User-agent: *\nDisallow: /private/\n")
    srv.routes["/feed.xml"] = (200, "application/atom+xml", ATOM_TMPL.format(
        base=srv.base, slug="1", title="t", body="正文" * 100))
    srv.routes["/private/feed.xml"] = (200, "application/atom+xml", ATOM_TMPL.format(
        base=srv.base, slug="1", title="t", body="正文" * 100))
    src_private = _rss_source(srv.base, id="t_private", url=f"{srv.base}/private/feed.xml")
    with Store(db_path()) as st:
        r = crawl.run_once(source_ids="t_private", cfg=_cfg([src_private]), now=1_800_000_000, store=st)
        assert r["results"][0]["status"] == "fetch_failed"
        assert "/private/feed.xml" not in srv.hits        # robots 在发请求前就拦下
        assert r["indexed"]["documents"] == 0


def test_health_auto_pause_and_skip(env, srv):
    from web_crawl import crawl
    from web_crawl.health import health_report
    srv.routes["/robots.txt"] = (200, "text/plain", "User-agent: *\nAllow: /\n")
    srv.routes["/feed.xml"] = (500, "text/plain", "boom")
    src = _rss_source(srv.base)
    cfg = _cfg([src], min_runs_for_action=3, min_success_rate=0.5, pause_minutes=60)
    t0 = 1_800_000_000
    with Store(db_path()) as st:
        for i in range(3):
            r = crawl.run_once(cfg=cfg, now=t0 + i * 60, force=True, store=st)
            assert r["results"][0]["status"] == "fetch_failed"
        state = st.get_state("t_rss")
        assert state["paused_until"] == t0 + 120 + 3600 and state["consecutive_failures"] == 3
        health = health_report(cfg=cfg, now=t0 + 200, store=st)
        assert health[0]["status"] in ("paused", "unhealthy", "observing")
        # 未 force：暂停期内直接跳过，不再发请求
        hits_before = len(srv.hits)
        r_skip = crawl.run_once(cfg=cfg, now=t0 + 200, store=st)
        assert r_skip["results"][0]["skipped"] and "自动暂停" in r_skip["results"][0]["reason"]
        assert len(srv.hits) == hits_before
        # force：忽略暂停仍可跑（人工排查后强制重试）
        r_force = crawl.run_once(cfg=cfg, now=t0 + 300, force=True, store=st)
        assert not r_force["results"][0]["skipped"]


def test_health_template_drift_and_low_yield(env, srv):
    from web_crawl import crawl
    from web_crawl.health import health_report
    srv.routes["/robots.txt"] = (200, "text/plain", "User-agent: *\nAllow: /\n")
    # 1) 模板漂移：feed 正常但 description 为空、正文抽不出来 → parse_failed 占比 100%
    empty_feed = ("<?xml version='1.0'?><rss version='2.0'><channel>"
                  "<item><title>只有标题</title><link>https://e.com/x</link><description></description></item>"
                  "</channel></rss>")
    srv.routes["/empty.xml"] = (200, "application/rss+xml", empty_feed)
    drift_src = _rss_source(srv.base, id="t_drift", name="漂移源", url=f"{srv.base}/empty.xml")
    # 2) 转载源：feed 正常可抓，但内容与索引里已有文档近重复 → 每轮都是 near_dup，新增率 0
    srv.routes["/feed.xml"] = (200, "application/atom+xml", ATOM_TMPL.format(
        base=srv.base, slug="dup", title="稳定文章", body="稳定更新的长正文内容，用于验证低产出判定。" * 6))
    ok_src = _rss_source(srv.base, id="t_ok", name="转载源")
    cfg = _cfg([drift_src, ok_src], min_runs_for_action=3, low_yield_min_runs=5, low_yield_new_rate=0.02)
    t0 = 1_800_000_000
    with Store(db_path()) as st:
        # 预置一篇同样的正文（模拟别的源已经入库），转载源每条都会被 SimHash 拦下
        dup_body = "稳定更新的长正文内容，用于验证低产出判定。" * 6
        st.insert_doc(_rec("https://origin.example.com/stable", dup_body, source="origin"), [dup_body])
        for i in range(5):
            crawl.run_once(cfg=cfg, now=t0 + i * 3600, force=True, store=st)
        rows = {h["source_id"]: h for h in health_report(cfg=cfg, now=t0 + 5 * 3600, store=st)}
        assert rows["t_drift"]["status"] == "template_drift"
        assert "模板" in rows["t_drift"]["action"]
        tpl = st.get_template_stat("t_drift")
        assert tpl["drift_flag"] == 1 and tpl["samples"] and tpl["field_nonempty"]["content"] == 0.0
        assert rows["t_ok"]["status"] == "low_yield"
        assert "停用" in rows["t_ok"]["action"]


# ── 5. 能力包契约 ─────────────────────────────────────────────────────────

def _load_manifest():
    with open(os.path.join(ROOT, "capabilities", "web_crawl.json"), encoding="utf-8") as f:
        return json.load(f)


def test_capability_manifest_is_valid_and_entries_loadable():
    import capability
    m = _load_manifest()
    ok, errs = capability.validate_manifest(m)
    assert ok, errs
    assert m["meta"]["bundled"] is True
    caps = {c["name"]: c for c in m["capabilities"]}
    assert set(caps) == {"p_web_crawl", "p_web_crawl_search", "p_web_crawl_health"}
    mod = capability._load_py_module(os.path.join(ROOT, "capabilities"), "web_crawl_exec")
    for c in m["capabilities"]:
        fn = c["exec"]["entry"].split(":", 1)[1]
        assert callable(getattr(mod, fn, None))
        assert c["groups"] and c["phrases"] and c["preactivate"]
    assert caps["p_web_crawl"]["perms"]["net"] is True
    assert caps["p_web_crawl"]["budget"]["write"] is True


def test_capability_exec_formats_and_error_prefix(env, srv):
    import capability
    mod = capability._load_py_module(os.path.join(ROOT, "capabilities"), "web_crawl_exec")
    assert mod.search(query="").startswith("错误：")
    assert mod.crawl_now(source="不存在的源").startswith("错误：")
    # 用本地源跑通能力层输出（crawl_now / search / health）
    srv.routes["/robots.txt"] = (200, "text/plain", "User-agent: *\nAllow: /\n")
    srv.routes["/feed.xml"] = (200, "application/atom+xml", ATOM_TMPL.format(
        base=srv.base, slug="1", title="能力层测试文章", body="能力层调用网页采集后可在索引中检索到这段内容。" * 6))
    import web_crawl.config as wcfg
    cfg = _cfg([_rss_source(srv.base)], min_runs_for_action=3)
    (env).mkdir(parents=True, exist_ok=True)
    (env / "sources.json").write_text(json.dumps({"sources": cfg["sources"], "health": cfg["health"]}), encoding="utf-8")
    out = mod.crawl_now(source="t_rss", force=True)
    assert out.startswith("## 网页采集完成") and "新增 1" in out and "t_rss" in out
    hit = mod.search(query="能力层调用", limit=5)
    assert hit.startswith("## 检索：能力层调用") and "能力层测试文章" in hit and "http://127.0.0.1" in hit
    miss = mod.search(query="完全不存在的内容zzz")
    assert "未在已采集索引中检索到" in miss
    h = mod.health()
    assert h.startswith("## 信源健康表") and "t_rss" in h
    assert wcfg.db_path().startswith(str(env))
