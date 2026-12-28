# -*- coding: utf-8 -*-
"""ai_activity_finder 单元测试：分类 / 日期 / 搜索解析 / 搜集去重 / 标记查询 / 对话能力（不打真实网络）。"""
import importlib.util
import io
import json
import os
import time
from types import SimpleNamespace

import pytest

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_main(data_dir):
    os.environ["WHALETALK_PLUGIN_ID"] = "ai_activity_finder"
    os.environ["WHALETALK_PLUGIN_DIR"] = PLUGIN_DIR
    os.environ["WHALETALK_PLUGIN_DATA_DIR"] = str(data_dir)
    os.environ.pop("WHALETALK_PLUGIN_CONFIG", None)
    path = os.path.join(PLUGIN_DIR, "main.py")
    spec = importlib.util.spec_from_file_location("ai_activity_finder_main", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Ctx:
    action = "test"

    def __init__(self):
        self.logs = []

    def log(self, msg, level="info"):
        self.logs.append((level, msg))

    def cfg(self, k, default=None):
        return default


class _Job:
    def __init__(self, jid="job1"):
        self.id = jid
        self.updates = []
        self.cancelled = False

    def update(self, **kw):
        self.updates.append(kw)

    def check_cancelled(self):
        if self.cancelled:
            raise RuntimeError("cancelled")


class _AsyncCtx(_Ctx):
    def __init__(self):
        super().__init__()
        self.job = None
        self.work = None

    def start_job(self, kind, fn, meta=None):
        self.job = _Job("job_async")
        self.work = fn
        return self.job


@pytest.fixture(scope="module")
def m(tmp_path_factory):
    return _load_main(tmp_path_factory.mktemp("ai_finder"))


@pytest.fixture
def ctx():
    return _Ctx()


@pytest.fixture
def store_tmp(m, tmp_path, monkeypatch):
    """每个测试独立的数据目录，避免相互污染。"""
    monkeypatch.setattr(m, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(m, "STORE_FILE", str(tmp_path / "activities.json"))
    monkeypatch.setattr(m, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(m, "LOG_FILE", str(tmp_path / "run_log.json"))
    m._RUN_LOG.clear()
    # 重置搜索引擎熔断状态，避免测试间互相影响
    m.searcher._BAIDU_BLOCKED_UNTIL = 0
    m.searcher._SOGOU_BLOCKED_UNTIL = 0
    m.searcher._SOGOU_SESSION = None
    return tmp_path


# ── 基础工具 / 分类 / 日期 ───────────────────────────────

def test_ai_hits_and_classification(store_tmp, m):
    cls = m._classify("2026 全国 AI 应用创新大赛报名开启，一等奖奖金 10 万",
                      "面向高校学生与开发者，报名截止 1 月 15 日", "contest")
    assert cls and cls["primary"] == "contest" and "AI" in cls["ai_hits"]
    cls2 = m._classify("大模型福利：注册即领鸡蛋，免费送 100 万 tokens",
                       "邀请好友注册各得 20 元返现", "")
    assert cls2 and "benefit" in cls2["categories"] and "invite" in cls2["categories"]
    assert cls2["primary"] in ("benefit", "invite")
    cls3 = m._classify("AI 绘画作品征集活动正式启动", "面向全社会征稿，投稿截止 12 月 31 日", "call")
    assert cls3 and cls3["primary"] == "call"
    # 过滤：非 AI 内容、标题排除词
    assert m._classify("今天天气不错，适合出门散步", "周末活动推荐", "") is None
    assert m._classify("AI 大赛志愿者招聘公告", "招聘 10 人", "contest") is None
    assert m._classify("2026 AI 内测招募体验官", "申请即可抢先体验新模型", "trial")["primary"] == "trial"


def test_parse_publish_date_ignores_deadline_dates(m):
    now = time.mktime((2026, 12, 28, 12, 0, 0, 0, 0, -1))
    p = m.searcher.parse_publish_date
    # 摘要正文里的报名截止日期 / 活动日期不能当发布时间
    assert p("面向开发者与高校学生，报名截止 1 月 15 日，一等奖 10 万", now=now) == (0, "")
    assert p("活动时间：2026年12月30日，地点北京", now=now) == (0, "")
    ts, _ = p("2026年12月20日 · 报名开启", now=now)
    assert ts and time.strftime("%Y-%m-%d", time.localtime(ts)) == "2026-12-20"
    ts2, _ = p("3天前 · 免费领取会员", now=now)
    assert abs((now - ts2) - 3 * 86400) < 120
    assert p("没有任何日期", now=now) == (0, "")
    assert p("发布于 2026-12-18 的公告", now=now)[0] > 0


def test_url_key_and_parse_date(m):
    u1 = "https://mp.weixin.qq.com/s?__biz=AAA&mid=100&idx=1&sn=abc&chksm=zzz&scene=21#wechat_redirect"
    u2 = "https://mp.weixin.qq.com/s?__biz=AAA&mid=100&idx=1&sn=abc&chksm=other"
    assert m._url_key(u1) == m._url_key(u2) == "wx:AAA|100|1|abc"
    w1 = "https://www.example.com/a/b?utm_source=x&id=2&spm=1"
    w2 = "http://example.com/a/b?id=2&utm_medium=y"
    assert m._url_key(w1) == m._url_key(w2)
    now = time.mktime((2026, 12, 28, 12, 0, 0, 0, 0, -1))
    ts, txt = m.searcher.parse_date("2026年12月20日 · 报名开启", now=now)
    assert ts and txt == "2026年12月20日" and time.strftime("%Y-%m-%d", time.localtime(ts)) == "2026-12-20"
    ts2, _ = m.searcher.parse_date("3天前 · 免费领取会员", now=now)
    assert abs((now - ts2) - 3 * 86400) < 120
    ts3, _ = m.searcher.parse_date("昨天 · 新模型发布", now=now)
    assert ts3 > 0
    ts4, txt4 = m.searcher.parse_date("12月25日 开启报名", now=now)
    assert ts4 and time.strftime("%Y-%m-%d", time.localtime(ts4)) == "2026-12-25"
    assert m.searcher.parse_date("没有任何日期", now=now) == (0, "")


# ── 搜索引擎 HTML 解析（mock requests，不打真实网络） ─────

class _Resp:
    def __init__(self, text, url="", status=200, headers=None):
        self.text = text
        self.url = url
        self.status_code = status
        self.headers = headers or {}


def test_engine_parsers(monkeypatch, m):
    s = m.searcher
    baidu_html = (
        '<h3 class="t"><a href="http://www.baidu.com/link?url=abc">2026 大学生 <em>AI</em> 大赛 报名开启</a></h3>'
        '<div class="summary-text">2026年12月20日 · 面向高校学生，一等奖奖金 2 万元</div>'
        '<span class="cos-line-clamp">2026年12月20日</span>'
        '<h3 class="t"><a href="http://www.baidu.com/link?url=def">AI 免费领取会员福利</a></h3>'
        '<div class="summary-text">3天前 · 注册即送会员</div>'
    )

    def fake_get(url, params=None, headers=None, timeout=None, allow_redirects=True):
        if "m.baidu.com/s" in url:
            mob = ('<div data-ivk="{&quot;dataUrl&quot;:&quot;https://mp.weixin.qq.com/s?__biz=M1&amp;mid=2&amp;idx=1&amp;sn=x&quot;}">'
                   '<h3><span><!--s-text-->AI 大赛报名开始<!--/s-text--></span></h3>'
                   '<div><!--s-data:{"text":"2026-12-20 奖金 10 万，面向开发者"}</div></div>')
            return _Resp(mob.ljust(60000), url)
        if "baidu.com/s" in url:
            return _Resp(baidu_html, url)
        if "so.com/s" in url:
            return _Resp(
                '<li class="res-list x"><h3><a href="https://www.so.com/link?m=1" data-mdurl="https://mp.weixin.qq.com/s?__biz=Z&mid=1&idx=1&sn=z">'
                '2026 AI 大赛报名开始</a></h3><p class="res-desc"><span>4天前</span> 今日起开启报名</p></li>', url)
        if "bing.com/search" in url:
            return _Resp('<li class="b_algo"><h2><a href="https://example.com/news/1">AI 征集活动开启</a></h2>'
                         '<p>2026年12月18日 · 面向全社会征集作品</p></li>', url)
        raise AssertionError("unexpected url " + url)

    def fake_sogou_get(url, params, timeout=10):
        assert "sogou.com/iweixin" in url and params.get("tab") == "weixin_vertical"
        return _Resp(
            '<article class="result-card"><a href="http://mp.weixin.qq.com/s?src=11&amp;timestamp=1&amp;signature=xyz&amp;new=1" '
            'data-log="{&quot;linkid&quot;:&quot;title&quot;}">AI 内测招募体验官</a>'
            '<a href="http://mp.weixin.qq.com/s?src=11&amp;timestamp=1&amp;signature=xyz&amp;new=1" '
            'data-log="{&quot;linkid&quot;:&quot;summary&quot;}"><p>2天前 抢先体验新模型</p></a>'
            '<a href="http://mp.weixin.qq.com/s?src=11&amp;timestamp=1&amp;signature=xyz&amp;new=1" '
            'data-log="{&quot;linkid&quot;:&quot;metainfo&quot;}"><div><span class="text-yb-caption">模型内测站</span>'
            '<span class="text-yb-caption">2026-12-26</span></div></a></article>',
            url="https://www.sogou.com/iweixin?x")

    monkeypatch.setattr(s.requests, "get", fake_get)
    monkeypatch.setattr(s, "_sogou_get", fake_sogou_get)
    b = s.search_baidu("AI 大赛")
    assert len(b) == 2 and "大学生" in b[0]["title"] and b[0]["url"].startswith("http://www.baidu.com/link")
    assert b[0]["published_ts"] > 0 and "奖金" in b[0]["snippet"]
    assert b[1]["published_ts"] > 0
    r360 = s.search_so360("AI 大赛")
    assert len(r360) == 1 and r360[0]["url"].startswith("https://mp.weixin.qq.com/")
    assert r360[0]["published_ts"] > 0
    bing = s.search_bing("AI 征集")
    assert len(bing) == 1 and bing[0]["url"] == "https://example.com/news/1" and bing[0]["published_ts"] > 0
    sg = s.search_sogou_weixin("AI 内测")
    assert len(sg) == 1 and sg[0]["url"].startswith("https://mp.weixin.qq.com/s?src=11")
    assert sg[0]["account"] == "模型内测站" and sg[0]["need_canonical"] is True
    assert sg[0]["published_ts"] > 0 and "抢先体验" in sg[0]["snippet"]
    bm = s.search_baidu_mobile("site:mp.weixin.qq.com AI 大赛")
    assert len(bm) == 1
    assert bm[0]["url"] == "https://mp.weixin.qq.com/s?__biz=M1&mid=2&idx=1&sn=x"
    assert "AI 大赛报名开始" == bm[0]["title"] and bm[0]["published_ts"] > 0 and "奖金" in bm[0]["snippet"]


def test_engine_errors_raise(monkeypatch, m):
    s = m.searcher
    s._BAIDU_BLOCKED_UNTIL = 0
    monkeypatch.setattr(s, "_sogou_get", lambda *a, **k: _Resp("", url="https://www.sogou.com/captcha/?x"))
    with pytest.raises(RuntimeError):
        s.search_sogou_weixin("AI 大赛")
    monkeypatch.setattr(s.requests, "get", lambda *a, **k: _Resp("百度安全验证", url="https://www.baidu.com/s"))
    with pytest.raises(RuntimeError):
        s.search_baidu("AI 大赛")
    assert s.baidu_blocked() is True
    # 验证码后熔断：短时间内不再发请求，直接报错
    monkeypatch.setattr(s.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应再请求百度")))
    with pytest.raises(RuntimeError):
        s.search_baidu("AI 大赛")
    s._BAIDU_BLOCKED_UNTIL = 0


def test_resolve_wechat_canonical(monkeypatch, m):
    s = m.searcher
    s._BAIDU_BLOCKED_UNTIL = 0
    baidu_html = ('<h3 class="t"><a href="http://www.baidu.com/link?url=abc">'
                  '天津食品集团举办2026年AI数智先锋技能大赛</a></h3>')
    monkeypatch.setattr(s.requests, "get", lambda *a, **k: _Resp(baidu_html, url="https://www.baidu.com/s"))
    monkeypatch.setattr(s, "resolve_url",
                        lambda url, timeout=8: "https://mp.weixin.qq.com/s?__biz=MzU3&mid=1&idx=2&sn=a90")
    s._CANON_CACHE.clear()
    u = s.resolve_wechat_canonical("天津食品集团举办2026年AI数智先锋技能大赛")
    assert u.startswith("https://mp.weixin.qq.com/s?__biz=MzU3")
    # 标题不匹配不返回
    s._CANON_CACHE.clear()
    assert s.resolve_wechat_canonical("完全无关的另一篇文章标题") == ""


def test_fetch_article_meta_wechat(monkeypatch, m):
    s = m.searcher
    html_text = ('<html><head><meta property="og:title" content="AI 大赛开启"><meta property="og:description" content="报名从速"></head>'
                 '<body><script>var ct = "1766800000"; var nickname = "AI活动情报站";</script></body></html>')
    monkeypatch.setattr(s.requests, "get", lambda *a, **k: _Resp(html_text, url="https://mp.weixin.qq.com/s?__biz=A"))
    info = s.fetch_article_meta("https://mp.weixin.qq.com/s?__biz=A")
    assert info["ts"] == 1766800000 and info["account"] == "AI活动情报站"
    assert info["title"] == "AI 大赛开启" and info["description"] == "报名从速"


# ── 搜集流程（mock 引擎 / 链接还原 / 详情抓取） ─────────────

def _install_fake_search(monkeypatch, m, now=None):
    now = now or time.time()
    calls = []

    def fake_baidu(q, num=10, timeout=12, category_hint=""):
        if "site:mp.weixin.qq.com" in q and "大赛" in q:
            return [{
                "title": "2026 全国 AI 应用创新大赛报名开启 奖金 10 万",
                "url": "http://www.baidu.com/link?url=wx1", "snippet": "面向开发者与高校学生，报名截止 1 月 15 日",
                "engine": "baidu", "published_ts": 0, "published_text": "", "category_hint": category_hint,
            }, {
                "title": "AI 大赛志愿者招聘公告", "url": "http://www.baidu.com/link?url=job",
                "snippet": "招聘 10 名志愿者", "engine": "baidu", "published_ts": 0,
                "published_text": "", "category_hint": category_hint,
            }]
        if "大赛" in q:
            return [{
                "title": "2026 全国 AI 应用创新大赛报名开启 奖金 10 万",
                "url": "http://www.baidu.com/link?url=wx1", "snippet": "面向开发者与高校学生，报名截止 1 月 15 日，一等奖 10 万",
                "engine": "baidu", "published_ts": 0, "published_text": "", "category_hint": category_hint,
            }, {
                "title": "2026 大学生 AI 大赛圆满落幕", "url": "http://www.baidu.com/link?url=old",
                "snippet": "2026年9月1日 · 大赛已结束", "engine": "baidu", "published_ts": 0,
                "published_text": "", "category_hint": category_hint,
            }]
        return []

    def fake_so360(q, num=10, timeout=12, category_hint=""):
        if "福利" in q or "领鸡蛋" in q:
            return [{
                "title": "大模型福利：注册即领鸡蛋，免费送 100 万 tokens",
                "url": "https://mp.weixin.qq.com/s?__biz=BBB&mid=2&idx=1&sn=def",
                "snippet": "3天前 · 注册并邀请好友，各得 20 元返现",
                "engine": "so360", "published_ts": 0, "published_text": "", "category_hint": category_hint,
            }]
        if "邀请" in q or "注册" in q:
            return [{
                "title": "AI 邀请有礼：邀请好友注册各得 20 元返现",
                "url": "https://www.sohu.com/a/123456",
                "snippet": "2天前 · 新人注册即送体验金",
                "engine": "so360", "published_ts": 0, "published_text": "", "category_hint": category_hint,
            }]
        return []

    def fake_sogou(q, num=10, timeout=10, category_hint=""):
        calls.append(("sogou", q))
        if "大赛" in q:
            return [{
                "title": "2026 腾讯云 AI 开发者大赛微信专场报名开启",
                "url": "https://mp.weixin.qq.com/s?src=11&timestamp=1&signature=sig2&new=1",
                "snippet": "2026-12-25 · 报名开启，奖金 5 万元",
                "engine": "sogou_weixin", "published_ts": int(now - 3 * 86400),
                "published_text": "2026-12-25", "category_hint": category_hint,
                "account": "腾讯云开发者", "need_canonical": True,
            }]
        return []

    def fake_bing(q, num=10, timeout=12, category_hint=""):
        return []

    def fake_baidu_mobile(q, num=10, timeout=12, category_hint=""):
        if "site:mp.weixin.qq.com" in q and "大赛" in q:
            return [{
                "title": "2026 全国 AI 应用创新大赛报名开启 奖金 10 万",
                "url": "https://mp.weixin.qq.com/s?__biz=AAA&mid=1&idx=1&sn=abc&chksm=zzz",
                "snippet": "面向开发者与高校学生，报名截止 1 月 15 日",
                "engine": "baidu_mobile", "published_ts": 0, "published_text": "",
                "category_hint": category_hint, "account": "AI活动情报站",
            }, {
                "title": "2026 大学生 AI 大赛圆满落幕",
                "url": "https://old.example.com/2026/09/01/ai-contest",
                "snippet": "2026年9月1日 · 大赛已结束",
                "engine": "baidu_mobile", "published_ts": 0, "published_text": "",
                "category_hint": category_hint,
            }]
        return []

    engines = {"baidu": fake_baidu, "baidu_mobile": fake_baidu_mobile, "so360": fake_so360,
               "bing": fake_bing, "sogou_weixin": fake_sogou}
    monkeypatch.setattr(m.searcher, "ENGINES", engines)
    resolve_map = {
        "http://www.baidu.com/link?url=wx1": "https://mp.weixin.qq.com/s?__biz=AAA&mid=1&idx=1&sn=abc&chksm=zzz",
        "http://www.baidu.com/link?url=job": "https://weibo.com/2/detail/999",
        "http://www.baidu.com/link?url=old": "https://old.example.com/2026/09/01/ai-contest",
    }
    resolved = []

    def fake_resolve(url, timeout=8):
        resolved.append(url)
        return resolve_map.get(url, url)

    monkeypatch.setattr(m.searcher, "resolve_url", fake_resolve)

    def fake_canon(title, timeout=8):
        if "腾讯云" in title:
            return "https://mp.weixin.qq.com/s?__biz=WX2&mid=9&idx=1&sn=xyz"
        return ""

    monkeypatch.setattr(m.searcher, "resolve_wechat_canonical", fake_canon)

    def fake_meta(url, timeout=10):
        if "__biz=AAA" in url:
            return {"ts": int(now - 2 * 86400), "account": "AI活动情报站", "title": "", "description": "", "final_url": url}
        if "__biz=BBB" in url:
            return {"ts": 0, "account": "薅羊毛研究所", "title": "", "description": "", "final_url": url}
        return {"ts": 0, "account": "", "title": "", "description": "", "final_url": ""}

    monkeypatch.setattr(m.searcher, "fetch_article_meta", fake_meta)
    return {"calls": calls, "resolved": resolved}


def test_collect_dedupe_filter_mark_and_query(store_tmp, monkeypatch, m, ctx):
    fake = _install_fake_search(monkeypatch, m)
    r = m.action_collect(ctx, {"category": ["contest", "benefit", "invite"], "depth": "quick", "limit": 20})
    assert r["ok"], r
    # 招聘被过滤、9月旧赛被 30 天时间窗过滤
    titles = [it["title"] for it in r["items"]]
    assert not any("招聘" in t for t in titles)
    assert not any("圆满落幕" in t for t in titles)
    # 同一篇微信大赛文章被去重为一条；原文链接已还原为 mp.weixin.qq.com
    contest = [it for it in r["items"] if "应用创新大赛" in it["title"]]
    assert len(contest) == 1
    assert contest[0]["url"].startswith("https://mp.weixin.qq.com/s?__biz=AAA")
    assert contest[0]["source"] == "wechat" and contest[0]["source_label"] == "微信公众号"
    assert contest[0]["account"] == "AI活动情报站"
    assert contest[0]["published_ts"] > 0 and contest[0]["category"] == "contest"
    # 搜狗微信结果：签名链接已回查成永久原文链接，带公众号名与日期
    wx2 = [it for it in r["items"] if "微信专场" in it["title"]]
    assert len(wx2) == 1 and wx2[0]["url"] == "https://mp.weixin.qq.com/s?__biz=WX2&mid=9&idx=1&sn=xyz"
    assert wx2[0]["source"] == "wechat" and wx2[0]["account"] == "腾讯云开发者" and wx2[0]["published_ts"] > 0
    # 福利/邀请
    benefit = [it for it in r["items"] if "领鸡蛋" in it["title"]]
    assert benefit and benefit[0]["category"] in ("benefit", "invite")
    assert any("邀请有礼" in it["title"] and it["source"] == "web" and it["domain"] == "sohu.com" for it in r["items"])
    assert r["new"] == len(r["items"]) and r["found"] >= 3 and r["total"] == len(r["items"])
    assert r["raw_count"] >= 4
    assert any(c[0] == "sogou" for c in fake["calls"])
    # 本地库已落盘
    raw = json.load(io.open(m.STORE_FILE, encoding="utf-8"))
    assert len(raw["items"]) == r["total"] and raw["runs"]

    # 列表：分类 / 来源 / 关键词 / 排序
    lst = m.action_list(ctx, {"category": "contest", "source": "wechat", "limit": 10})
    assert lst["ok"] and lst["total"] >= 1 and all(it["category"] == "contest" and it["source"] == "wechat" for it in lst["items"])
    assert lst["facets"]["contest"] >= 1 and lst["stats"]["wechat"] >= 1
    kw = m.action_list(ctx, {"keyword": "领鸡蛋"})
    assert kw["ok"] and kw["total"] >= 1 and any("领鸡蛋" in it["title"] for it in kw["items"])
    score_sorted = m.action_list(ctx, {"sort": "score", "limit": 20})["items"]
    assert [it["score"] for it in score_sorted] == sorted([it["score"] for it in score_sorted], reverse=True)
    latest = m.action_list(ctx, {"sort": "latest", "limit": 20})["items"]
    dated = [it["published_ts"] for it in latest if it["published_ts"]]
    assert dated == sorted(dated, reverse=True)

    # 标记：收藏 / 已参与 / 忽略
    cid = contest[0]["id"]
    mk = m.action_mark(ctx, {"id": cid, "flag": "favorite"})
    assert mk["ok"] and mk["item"]["favorite"] is True
    assert m.action_mark(ctx, {"id": cid, "flag": "joined"})["item"]["joined"] is True
    assert m.action_list(ctx, {"status": "favorite"})["total"] >= 1
    assert m.action_list(ctx, {"status": "joined"})["total"] >= 1
    wid = benefit[0]["id"]
    assert m.action_mark(ctx, {"id": wid, "flag": "ignored"})["ok"]
    assert all(it["id"] != wid for it in m.action_list(ctx, {"limit": 200})["items"])
    assert any(it["id"] == wid for it in m.action_list(ctx, {"status": "ignored"})["items"])
    assert m.action_list(ctx, {"status": "ignored"})["stats"]["ignored"] == 1
    # 非法标记 / 不存在 id
    assert m.action_mark(ctx, {"id": cid, "flag": "nope"})["ok"] is False
    assert m.action_mark(ctx, {"id": "missing", "flag": "favorite"})["ok"] is False
    # 取消忽略后恢复显示
    assert m.action_mark(ctx, {"id": wid, "flag": "unignore"})["ok"]
    assert any(it["id"] == wid for it in m.action_list(ctx, {"limit": 200})["items"])

    # 第二次搜集：不重复新增，保留收藏/已参与状态，seen_count 递增
    r2 = m.action_collect(ctx, {"category": ["contest", "benefit", "invite"], "depth": "quick", "limit": 20})
    assert r2["ok"] and r2["new"] == 0 and r2["updated"] >= 3
    saved = m._load_store()["items"][cid]
    assert saved["favorite"] is True and saved["joined"] is True and saved["seen_count"] >= 2
    assert len(m._load_store()["items"]) == r["total"]


def test_lookback_window_and_unknown_date(store_tmp, monkeypatch, m, ctx):
    now = time.time()
    _install_fake_search(monkeypatch, m, now=now)
    # 时间窗 7 天：2 天前的公众号文章保留，3 天前因 meta 未提供时间但 snippet 有「3天前」也保留
    m.action_save_settings(ctx, {"lookback_days": 7, "fetch_detail_limit": 16})
    r = m.action_collect(ctx, {"category": ["contest", "benefit", "invite"], "depth": "quick"})
    assert r["ok"] and r["lookback_days"] == 7
    assert all(it["published_ts"] == 0 or it["published_ts"] >= now - 8 * 86400 for it in r["items"])
    # days 过滤参数：只保留最近 1 天的
    fresh = m.action_list(ctx, {"days": 1, "limit": 50})
    assert fresh["ok"] and all(it["published_ts"] >= now - 2 * 86400 for it in fresh["items"])
    assert all(it["published_ts"] > 0 for it in fresh["items"])


def test_query_plan_and_async_collect(store_tmp, monkeypatch, m, ctx):
    plan = m.build_query_plan(m._load_settings(), ["contest", "benefit"], "", "standard")
    engines = {t["engine"] for t in plan}
    assert {"baidu_mobile", "so360", "bing", "sogou_weixin"} <= engines
    assert any("site:mp.weixin.qq.com" in t["q"] and t["engine"] == "baidu_mobile" for t in plan)
    assert len(plan) <= m.DEPTH_CAP["standard"]
    all_engines = {t["engine"] for t in m.build_query_plan(m._load_settings(), ["contest"], "", "deep")}
    assert {"baidu", "baidu_mobile", "sogou_weixin"} <= all_engines
    # 自定义关键词优先进入计划
    plan2 = m.build_query_plan(m._load_settings(), "all", "领鸡蛋", "quick")
    assert plan2[0]["q"] == "领鸡蛋" and len(plan2) <= m.DEPTH_CAP["quick"]
    deep = m.build_query_plan(m._load_settings(), ["contest"], "", "deep")
    std = m.build_query_plan(m._load_settings(), ["contest"], "", "standard")
    assert len(deep) > len(std)
    # 非法深度报错
    assert m.action_collect(ctx, {"depth": "nope"})["ok"] is False

    _install_fake_search(monkeypatch, m)
    actx = _AsyncCtx()
    r = m.action_collect(actx, {"category": ["contest", "benefit"], "depth": "quick", "async": True})
    assert r["ok"] and r["async"] is True and r["job_id"] == "job_async"
    res = actx.work(actx.job)
    assert res["ok"] and res["new"] >= 1 and actx.job.updates
    assert any(u.get("phase") == "done" for u in actx.job.updates)


# ── 设置 / 对话能力 / 观测 ───────────────────────────────

def test_settings_validation_and_overview(store_tmp, m, ctx):
    g = m.action_get_settings(ctx, {})
    assert g["ok"] and g["settings"]["lookback_days"] == 30 and g["settings"]["search_depth"] == "standard"
    s = m.action_save_settings(ctx, {"lookback_days": 999, "search_depth": "deep", "fetch_detail": False,
                                     "fetch_detail_limit": 0, "max_store": 1, "exclude_keywords": "招聘,广告"})
    assert s["ok"]
    assert s["settings"]["lookback_days"] == 365 and s["settings"]["max_store"] == 100
    assert s["settings"]["search_depth"] == "deep" and s["settings"]["fetch_detail"] is False
    assert s["settings"]["exclude_keywords"] == "招聘,广告"
    # 非法深度被忽略保持原值
    s2 = m.action_save_settings(ctx, {"search_depth": "nope"})
    assert s2["settings"]["search_depth"] == "deep"
    m.action_save_settings(ctx, {"search_depth": "standard", "lookback_days": 30, "fetch_detail": True,
                                 "fetch_detail_limit": 16, "max_store": 1000})
    ov = m.action_overview(ctx, {})
    assert ov["ok"] and ov["version"] == m.VERSION and "service" in ov


def test_capability_message_has_original_links(store_tmp, monkeypatch, m, ctx):
    _install_fake_search(monkeypatch, m)
    r = m.action_capability(ctx, {"action": "collect", "category": ["contest", "benefit"], "depth": "quick", "limit": 5})
    assert r["ok"] and r["count"] >= 1 and "原文：" in r["message"]
    assert any("https://mp.weixin.qq.com" in it["url"] for it in r["items"])
    assert "AI 活动" in r["message"] or "搜集结果" in r["message"]
    cid = r["items"][0]["id"]
    lst = m.action_capability(ctx, {"action": "list", "limit": 5})
    assert lst["ok"] and lst["count"] >= 1 and "原文：" in lst["message"]
    det = m.action_capability(ctx, {"action": "detail", "id": cid})
    assert det["ok"] and det["item"]["id"] == cid
    assert m.action_capability(ctx, {"action": "detail", "id": "missing"})["ok"] is False
    mk = m.action_capability(ctx, {"action": "mark", "id": cid, "flag": "favorite"})
    assert mk["ok"] and mk["item"]["favorite"] is True
    st = m.action_capability(ctx, {"action": "status"})
    assert st["ok"] and "本地共收录" in st["message"] and st["recent_runs"]
    bad = m.action_capability(ctx, {"action": "nope"})
    assert bad["ok"] is False and "未知 action" in bad["error"]
    # 命令行动作
    cmd = m.cmd_list(ctx, {"limit": 5})
    assert cmd["ok"] and cmd["count"] >= 1 and "原文：" in cmd["message"]


def test_commands_and_lifecycle(store_tmp, monkeypatch, m, ctx):
    _install_fake_search(monkeypatch, m)
    r = m.cmd_collect(ctx, {"category": ["contest"], "depth": "quick", "limit": 5})
    assert r["ok"] and r["count"] >= 1 and "原文：" in r["message"]
    m._on_start(ctx)
    m._on_stop(ctx)
    assert len(ctx.logs) >= 2
    logs = m.action_logs(ctx, {"limit": 10})
    assert logs["ok"] and len(logs["logs"]) >= 1


def test_no_ai_or_login_calls(m):
    import inspect
    src = inspect.getsource(m)
    assert "ai_complete" not in src and "host.ai" not in src
