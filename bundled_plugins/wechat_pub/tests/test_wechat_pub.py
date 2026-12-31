# -*- coding: utf-8 -*-
"""wechat_pub v3.0 单元测试：排版 / 文章 / 草稿 / 发布 / 对话能力（不打真实微信）。
"""
import importlib.util
import io
import json
import os

import pytest

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_main(data_dir):
    os.environ["WHALETALK_PLUGIN_ID"] = "wechat_pub"
    os.environ["WHALETALK_PLUGIN_DIR"] = PLUGIN_DIR
    os.environ["WHALETALK_PLUGIN_DATA_DIR"] = str(data_dir)
    os.environ.pop("WHALETALK_PLUGIN_CONFIG", None)
    path = os.path.join(PLUGIN_DIR, "main.py")
    spec = importlib.util.spec_from_file_location("wechat_pub_main_v3", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    os.environ["WHALETALK_WORKSPACE_DIR"] = os.path.join(str(data_dir), "workspace")
    os.makedirs(os.environ["WHALETALK_WORKSPACE_DIR"], exist_ok=True)
    return mod


@pytest.fixture(scope="module")
def m(tmp_path_factory):
    return _load_main(tmp_path_factory.mktemp("wxpub3"))


def _png(tmp_path, name="cover.png", size=(90, 40)):
    from PIL import Image
    p = tmp_path / name
    Image.new("RGB", size, (40, 90, 180)).save(p)
    return str(p)


# ── 排版引擎 ─────────────────────────────────────────────

def test_render_markdown_elements_and_inline_styles(m):
    md = ("## 小标题\n\n正文 **重点** 与 `code`，[链接](https://example.com)\n\n"
          "> 引用内容\n\n- 条目一\n- 条目二\n\n```python\nprint('hi')\n```\n\n"
          "| A | B |\n|---|---|\n| 1 | 2 |\n\n---\n\n"
          "![图](https://example.com/a.png \"图注\")\n\n"
          "> [!TIP]\n> 小技巧正文")
    r = m.render_mod.render_markdown(md, "warm")
    assert r["ok"] and r["theme"] == "warm"
    html = r["html"]
    assert html.startswith("<section") and "style=" in html
    for tag in ("<h2", "<strong", "<code", "<a ", "<blockquote", "<ul", "<li", "<pre",
                "<table", "<th", "<td", "<hr", "<img", "图注", "小技巧正文"):
        assert tag in html, tag
    assert "class=" not in html and "<style" not in html
    assert r["outline"] == [{"level": 2, "text": "小标题"}]
    assert "小标题" in r["plain_text"] and r["chars"] > 10


def test_render_markdown_sanitizes_dangerous_html(m):
    md = ('<script>alert(1)</script>\n\n正常 <img src=x onerror=alert(1)> 文本\n\n'
          '[bad](javascript:alert(1)) [ok](https://aihi.top)')
    r = m.render_mod.render_markdown(md, "minimal")
    html = r["html"]
    assert "<script" not in html and "onerror" not in html and "javascript:" not in html
    assert "https://aihi.top" in html
    assert any("不兼容" in w or "移除" in w for w in r["warnings"])


def test_render_markdown_empty_and_themes(m):
    assert m.render_mod.render_markdown("", "minimal")["html"] == ""
    ids = {t["id"] for t in m.render_mod.THEME_META}
    assert ids == {"minimal", "magazine", "warm", "tech", "green"}
    for tid in ids:
        r = m.render_mod.render_markdown("# 标题\n\n正文", tid)
        assert r["ok"] and "<h2" in r["html"] and r["theme"] == tid


def test_strip_title_and_local_images(m):
    md = "# 同一个标题\n\n正文\n\n![a](images/a.png)\n![b](https://example.com/b.png)"
    out = m.render_mod.strip_leading_title(md, "同一个标题")
    assert out.startswith("正文")
    srcs = m.render_mod.local_image_srcs(md)
    assert srcs == ["images/a.png"]


# ── 设置 / 文章存储 ──────────────────────────────────────

def test_settings_migration_and_save(m, tmp_path):
    # 写入旧版设置，下一次读取应备份一次并只保留 v3 键
    if os.path.exists(m.SETTINGS_BACKUP):
        os.remove(m.SETTINGS_BACKUP)
    m._save_json(m.SETTINGS_FILE, {"appid": "wx1", "tone": "旧写作风格", "chars": 1500, "open_comment": False})
    s = m._load_settings()
    assert s["appid"] == "wx1" and s["open_comment"] is False
    assert "tone" not in s and "chars" not in s
    assert os.path.exists(m.SETTINGS_BACKUP)
    r = m.action_save_settings(None, {"author": "鲸语AI", "default_theme": "tech", "digest_max": 88,
                                      "auto_cover": False})
    assert r["ok"] and r["settings"]["default_theme"] == "tech"
    saved = json.load(io.open(m.SETTINGS_FILE, encoding="utf-8"))
    assert "tone" not in saved and saved["author"] == "鲸语AI"
    # 恢复默认，避免影响后续测试
    m.action_save_settings(None, {"author": "", "default_theme": "minimal", "digest_max": 120, "auto_cover": True})
    assert m._mask_secret("abcdefgh") .endswith("efgh")
    assert "*" in m._mask_secret("abcdefgh")


def test_save_article_auto_digest_version_restore(m):
    r = m.action_save_article(None, {"content": "# 测试文章一\n\n这是正文第一版内容，用来生成摘要。", "theme": "green"})
    assert r["ok"] and r["is_new"]
    art = r["article"]
    assert art["title"] == "测试文章一"
    assert art["digest"].startswith("这是正文第一版")
    assert art["theme"] == "green" and art["status"] == "local"
    aid = art["id"]

    r2 = m.action_save_article(None, {"id": aid, "content": "修改后的正文第二版"})
    assert r2["ok"] and not r2["is_new"]
    vers = m.action_list_versions(None, {"id": aid})
    assert vers["ok"] and len(vers["versions"]) >= 1
    fn = vers["versions"][0]["file"]
    rr = m.action_restore_version(None, {"id": aid, "file": fn})
    assert rr["ok"] and "第一版" in rr["article"]["content_md"]


def test_save_article_from_path_front_matter(m, tmp_path):
    ws = m._workspace_dir()
    p = os.path.join(ws, "from_file.md")
    with io.open(p, "w", encoding="utf-8") as f:
        f.write("---\ntitle: 文件标题\ndigest: 文件摘要\ntheme: warm\n---\n\n## 小节\n\n正文内容。\n")
    r = m.action_save_article(None, {"path": "from_file.md"})
    assert r["ok"]
    a = r["article"]
    assert a["title"] == "文件标题" and a["digest"] == "文件摘要" and a["theme"] == "warm"
    assert "## 小节" in a["content_md"]
    # 内联 Markdown 首行 # 标题自动推断并去掉重复标题
    r2 = m.action_save_article(None, {"content": "# 自动标题\n\n正文一段。"})
    assert r2["ok"] and r2["article"]["title"] == "自动标题"
    assert not r2["article"]["content_md"].strip().startswith("# ")


def test_legacy_article_normalize(m):
    a = m._normalize_article({
        "id": "old1", "title": "旧文章", "content": "旧正文", "status": "written",
        "quality": {"total": 80}, "research": {"items": [1]}, "media_id": "m1",
    })
    assert a["content_md"] == "旧正文" and a["status"] == "local"
    assert "quality" not in a and "research" not in a
    b = m._normalize_article({"id": "old2", "title": "旧草稿", "content": "x", "status": "drafted"})
    assert b["status"] == "wechat_draft"
    c = m._normalize_article({"id": "old3", "title": "旧发布", "content": "x", "article_url": "https://x"})
    assert c["status"] == "published"


def test_get_html_and_check_article(m):
    aid = m.action_save_article(None, {"title": "体检文章", "content": "## 节\n\n正文", "theme": "minimal"})["article"]["id"]
    h = m.action_get_html(None, {"id": aid})
    assert h["ok"] and h["theme"] == "minimal" and "<h2" in h["html"]
    c = m.action_check_article(None, {"id": aid})
    assert c["ok"] and c["passed"] is True and c["stats"]["title_len"] == 4
    bad = m.action_check_article(None, {"title": "长" * 70, "content": "正文"})
    assert bad["ok"] and bad["passed"] is False
    assert any("64" in e for e in bad["errors"])


# ── 草稿 / 发布（mock 微信） ─────────────────────────────

class _WxMock:
    def __init__(self):
        self.calls = []
        self.fail_update = False
        self.fail_get = False
        self.fail_delete = set()
        self.fail_pub_delete = set()
        self.mode = "ok"
        self.drafts = {}
        self.deleted_drafts = []
        self.deleted_published = []

    def _store(self, media_id, article):
        self.drafts[media_id] = {
            "title": article.get("title") or "",
            "digest": article.get("digest") or "",
            "content": article.get("content") or "",
        }

    def __call__(self, path, method="POST", params=None, body=None, files=None, timeout=40):
        self.calls.append((path, dict(body or {}), dict(params or {})))
        if path == "/cgi-bin/material/add_material":
            return {"media_id": "thumb_1"}
        if path == "/cgi-bin/material/del_material":
            return {"errcode": 0}
        if path == "/cgi-bin/media/uploadimg":
            return {"url": "https://mmbiz.qpic.cn/uploaded.png"}
        if path == "/cgi-bin/draft/add":
            articles = (body or {}).get("articles") or [{}]
            self._store("mid_1", articles[0])
            return {"media_id": "mid_1"}
        if path == "/cgi-bin/draft/update":
            if self.fail_update:
                raise m_mod.WxError(40007, "invalid media_id")
            # draft/update 的 articles 是单个对象（draft/add 才是数组）
            article = (body or {}).get("articles") or {}
            if isinstance(article, list):
                article = article[0] if article else {}
            self._store((body or {}).get("media_id") or "mid_1", article)
            return {"errcode": 0}
        if path == "/cgi-bin/draft/delete":
            mid = (body or {}).get("media_id")
            if mid in self.fail_delete:
                raise m_mod.WxError(40007, "invalid media_id")
            self.deleted_drafts.append(mid)
            self.drafts.pop(mid, None)
            return {"errcode": 0}
        if path == "/cgi-bin/freepublish/delete":
            aid = (body or {}).get("article_id")
            if aid in self.fail_pub_delete:
                raise m_mod.WxError(40007, "invalid article_id")
            self.deleted_published.append((aid, (body or {}).get("index")))
            return {"errcode": 0}
        if path == "/cgi-bin/draft/get":
            if self.fail_get:
                raise m_mod.WxError(-1, "system busy")
            mid = (body or {}).get("media_id")
            d = self.drafts.get(mid)
            if not d:
                raise m_mod.WxError(40007, "invalid media_id")
            return {"news_item": [{"title": d["title"], "digest": d["digest"],
                                   "content": d["content"], "update_time": 123}], "update_time": 123}
        if path == "/cgi-bin/freepublish/submit":
            return {"publish_id": "pub_1"}
        if path == "/cgi-bin/freepublish/get":
            return {"publish_status": 0, "article_detail": {"item": [{"article_url": "https://mp.weixin.qq.com/s/x"}]}}
        if path == "/cgi-bin/draft/count":
            return {"total_count": 3}
        if path == "/cgi-bin/draft/batchget":
            return {"total_count": 1, "item": [{"media_id": "mid_1", "content": {"news_item": [{"title": "草稿A"}]}}]}
        if path == "/cgi-bin/freepublish/batchget":
            return {"total_count": 1, "item": [{"article_id": "art_1", "content": {"news_item": [{"title": "发布A"}]}}]}
        return {"errcode": 0}


m_mod = None


@pytest.fixture
def wx(m, monkeypatch, tmp_path):
    global m_mod
    m_mod = m
    mock = _WxMock()
    monkeypatch.setattr(m, "_wx_call", mock)
    counter = {"n": 0}

    def fake_upload(path):
        counter["n"] += 1
        return "thumb_%d" % counter["n"]

    # 只替换真正的封面上传接口，_ensure_thumb/_ensure_cover 走真实逻辑
    monkeypatch.setattr(m, "_upload_cover_file", fake_upload)
    mock.thumb_counter = counter
    return mock


def _new_ready(m, tmp_path, title="草稿测试"):
    r = m.action_save_article(None, {"title": title, "content": "## 小节\n\n正文内容。", "theme": "minimal"})
    art = r["article"]
    art["cover_path"] = _png(tmp_path)
    m._save_article(art)
    return art["id"]


def test_create_draft_new_then_update(m, wx, tmp_path):
    aid = _new_ready(m, tmp_path)
    r = m.action_create_draft(None, {"id": aid})
    assert r["ok"] and r["created"] and not r["updated"] and r["media_id"] == "mid_1"
    assert r["article"]["status"] == "wechat_draft" and r["article"]["dirty"] is False
    paths = [c[0] for c in wx.calls]
    assert "/cgi-bin/draft/add" in paths

    wx.calls.clear()
    r2 = m.action_create_draft(None, {"id": aid})
    assert r2["ok"] and r2["updated"] and not r2["created"]
    paths2 = [c[0] for c in wx.calls]
    assert "/cgi-bin/draft/update" in paths2 and "/cgi-bin/draft/add" not in paths2


def test_update_draft_40007_falls_back_to_add(m, wx, tmp_path):
    aid = _new_ready(m, tmp_path, "草稿失效")
    m.action_create_draft(None, {"id": aid})
    wx.calls.clear()
    wx.fail_update = True
    r = m.action_create_draft(None, {"id": aid})
    assert r["ok"] and r["created"] and r["media_id"] == "mid_1"
    paths = [c[0] for c in wx.calls]
    assert "/cgi-bin/draft/update" in paths and "/cgi-bin/draft/add" in paths


def test_publish_requires_confirm_and_preflight(m, wx, tmp_path):
    aid = _new_ready(m, tmp_path, "发布确认")
    r = m.action_publish(None, {"id": aid})
    assert r["ok"] is False and r.get("needs_confirm") is True
    assert "confirm=true" in r["error"]
    assert not any("/freepublish/submit" in c[0] for c in wx.calls)

    wx.calls.clear()
    r2 = m.action_publish(None, {"id": aid, "confirm": True})
    assert r2["ok"] and r2["publish_id"] == "pub_1"
    assert r2["article"]["status"] == "publishing"
    paths = [c[0] for c in wx.calls]
    assert "/cgi-bin/draft/add" in paths and "/cgi-bin/freepublish/submit" in paths

    st = m.action_publish_status(None, {"id": aid})
    assert st["ok"] and st["status"] == "published"
    assert st["article"]["article_url"].endswith("/s/x")


def test_publish_blocked_by_preflight(m, wx):
    aid = m.action_save_article(None, {"title": "太长了" * 25, "content": "正文"})["article"]["id"]
    r = m.action_publish(None, {"id": aid, "confirm": True})
    assert r["ok"] is False and "体检" in r["error"]
    assert not any("/freepublish/submit" in c[0] for c in wx.calls)


def test_upload_images_cache_and_batch(m, wx, tmp_path):
    p = _png(tmp_path, "a.png")
    url1 = m._upload_image(p, max_mb=1)
    url2 = m._upload_image(p, max_mb=1)
    assert url1 == url2 == "https://mmbiz.qpic.cn/uploaded.png"
    uploads = [c for c in wx.calls if c[0] == "/cgi-bin/media/uploadimg"]
    assert len(uploads) == 1
    # 正文本地图片：存草稿时自动上传并替换 src
    ws = m._workspace_dir()
    img_rel = "images/local.png"
    os.makedirs(os.path.join(ws, "images"), exist_ok=True)
    from PIL import Image
    Image.new("RGB", (20, 20), (255, 0, 0)).save(os.path.join(ws, img_rel))
    aid = m.action_save_article(None, {"title": "图文", "content": "正文\n\n![图](%s)" % img_rel})["article"]["id"]
    art = m._load_article(aid)
    art["cover_path"] = _png(tmp_path, "c2.png")
    m._save_article(art)
    wx.calls.clear()
    r = m.action_create_draft(None, {"id": aid})
    assert r["ok"]
    a2 = m._load_article(aid)
    # 源稿永远保留本地路径；上传映射写入 images，最终 HTML 用微信 URL
    assert img_rel in a2["content_md"]
    assert "https://mmbiz.qpic.cn/uploaded.png" not in a2["content_md"]
    entry = [x for x in a2["images"] if x.get("src") == img_rel][-1]
    assert entry["wechat_url"] == "https://mmbiz.qpic.cn/uploaded.png" and entry.get("sha")
    assert "https://mmbiz.qpic.cn/uploaded.png" in a2["content_html"]
    assert img_rel not in a2["content_html"]
    # 再次存草稿：文件未变，不重复上传
    wx.calls.clear()
    r2 = m.action_create_draft(None, {"id": aid})
    assert r2["ok"] and not any(c[0] == "/cgi-bin/media/uploadimg" for c in wx.calls)
    # 原文件被换图（哈希变化）：渲染不再沿用旧 URL，下次存草稿会自动重传并更新映射
    Image.new("RGB", (20, 20), (0, 255, 0)).save(os.path.join(ws, img_rel))
    h = m.action_get_html(None, {"id": aid})
    assert img_rel in h["html"] and "https://mmbiz.qpic.cn/uploaded.png" not in h["html"]
    assert h["local_images"] == [img_rel]
    wx.calls.clear()
    r3 = m.action_create_draft(None, {"id": aid})
    assert r3["ok"] and any(c[0] == "/cgi-bin/media/uploadimg" for c in wx.calls)
    a3 = m._load_article(aid)
    entry3 = [x for x in a3["images"] if x.get("src") == img_rel][-1]
    assert entry3["sha"] == m._file_sha(os.path.join(ws, img_rel))
    assert entry3["sha"] != entry["sha"]
    assert "https://mmbiz.qpic.cn/uploaded.png" in a3["content_html"]


# ── 对话能力 / 导出导入 / 废弃动作 ───────────────────────

def test_capability_pub_save_draft_and_publish(m, wx, tmp_path):
    r = m.action_capability_pub(None, {
        "action": "save_draft", "title": "对话传入", "content": "## 小节\n\n正文",
        "theme": "tech", "cover_path": "",
    })
    assert r["ok"] and r["action"] == "save_draft" and r["media_id"] == "mid_1"
    aid = r["article_id"]
    art = m._load_article(aid)
    assert art["theme"] == "tech" and art["status"] == "wechat_draft"
    r2 = m.action_capability_pub(None, {"action": "publish", "article_id": aid})
    assert r2["ok"] is False and r2.get("needs_confirm") is True
    r3 = m.action_capability_pub(None, {"action": "publish", "article_id": aid, "confirm": True})
    assert r3["ok"] and r3["publish_id"] == "pub_1"
    r4 = m.action_capability_pub(None, {"action": "status", "article_id": aid})
    assert r4["ok"] and r4["article_id"] == aid and "preflight" in r4
    fp = m.action_capability_pub(None, {"action": "format_preview", "content": "## 小节\n\n正文", "theme": "warm"})
    assert fp["ok"] and fp["theme"] == "warm" and "<h2" in fp["html"]


def test_export_import_roundtrip(m, tmp_path):
    aid = m.action_save_article(None, {"title": "导出导入", "content": "正文 **重点**", "theme": "magazine"})["article"]["id"]
    ex = m.action_export_article(None, {"id": aid})
    assert ex["ok"] and os.path.exists(ex["md_path"]) and os.path.exists(ex["html_path"]) and os.path.exists(ex["json_path"])
    # 把导出 md 放到工作区再导入
    ws = m._workspace_dir()
    dst = os.path.join(ws, "roundtrip.md")
    with io.open(dst, "w", encoding="utf-8") as f:
        f.write(io.open(ex["md_path"], encoding="utf-8").read())
    im = m.action_import_article(None, {"path": "roundtrip.md"})
    assert im["ok"] and im["article"]["title"] == "导出导入"
    imj = m.action_import_article(None, {"path": ex["json_path"]}) if m._safe_ws_path(ex["json_path"]) else None
    if imj is not None:
        assert imj["ok"]


def test_deprecated_actions_explicit_error(m):
    for name in ("start_write", "research_topic", "ai_polish", "scheduled_write",
                 "webhook_write", "capability_write", "import_topics"):
        r = m._deprecated(name)(None, {})
        assert r["ok"] is False and r.get("deprecated") is True and "v3.0" in r["error"]


def test_no_ai_calls_left(m):
    import inspect
    src = inspect.getsource(m)
    assert "ai_complete" not in src
    assert "START_WRITE" not in src and "_generate_article" not in src


# ── v3.1：预览保真（同一份 HTML / 编辑覆盖 / 本地图内嵌 / 保存缓存） ──────

def test_get_html_overrides_unsaved_editor_content(m):
    saved = m.action_save_article(None, {"title": "原标题", "content": "旧正文", "theme": "minimal"})["article"]
    h = m.action_get_html(None, {"id": saved["id"], "title": "新标题", "content": "## 新节\n\n新正文 **重点**", "theme": "warm"})
    assert h["ok"] and h["theme"] == "warm"
    assert "新正文" in h["html"] and "旧正文" not in h["html"]
    assert h["title"] == "新标题"
    # 未保存覆盖不污染磁盘文章
    a = m._load_article(saved["id"])
    assert a["content_md"] == "旧正文" and a["theme"] == "minimal"


def test_preview_html_is_canonical_and_embeds_local_images(m):
    ws = m._workspace_dir()
    os.makedirs(os.path.join(ws, "images"), exist_ok=True)
    from PIL import Image
    Image.new("RGB", (12, 12), (10, 120, 200)).save(os.path.join(ws, "images", "p.png"))
    r = m.action_save_article(None, {"title": "图文预览", "content": "正文\n\n![图](images/p.png)", "theme": "minimal"})
    assert r["ok"]
    aid = r["article"]["id"]
    h = m.action_get_html(None, {"id": aid})
    assert h["ok"]
    assert "images/p.png" in h["html"] and "data:image/png;base64," not in h["html"]
    assert "data:image/png;base64," in h["preview_html"]
    assert "images/p.png" not in h["preview_html"]
    assert "data:image/png;base64," not in r["article"].get("content_html", "")


def test_saved_and_draft_html_equals_preview_html(m, wx, tmp_path):
    aid = _new_ready(m, tmp_path, "一致性测试")
    art = m._load_article(aid)
    art["content_md"] = "## 小节\n\n正文 **重点**\n\n> 引用"
    art["digest"] = "摘要"
    m._save_article(art)
    h = m.action_get_html(None, {"id": aid})
    assert h["ok"] and h["preview_html"] == h["html"]
    saved_html = m._load_article(aid)["content_html"]
    assert saved_html == h["html"]
    r = m.action_create_draft(None, {"id": aid})
    assert r["ok"]
    draft_calls = [c for c in wx.calls if c[0] == "/cgi-bin/draft/add"]
    assert draft_calls and draft_calls[-1][1]["articles"][0]["content"] == h["html"]
    # 存草稿后再次预览仍是同一份 HTML
    h2 = m.action_get_html(None, {"id": aid})
    assert h2["html"] == h["html"] and h2["preview_html"] == h["html"]
    assert h2["preview_html"] == m._load_article(aid)["content_html"]


def test_draft_with_local_image_preview_matches_published_html(m, wx, tmp_path):
    ws = m._workspace_dir()
    os.makedirs(os.path.join(ws, "images"), exist_ok=True)
    from PIL import Image
    Image.new("RGB", (16, 16), (200, 30, 30)).save(os.path.join(ws, "images", "inline.png"))
    aid = m.action_save_article(None, {"title": "本地图草稿", "content": "正文\n\n![图](images/inline.png)"})["article"]["id"]
    art = m._load_article(aid)
    art["cover_path"] = _png(tmp_path, "c3.png")
    m._save_article(art)
    wx.calls.clear()
    r = m.action_create_draft(None, {"id": aid})
    assert r["ok"]
    final_art = m._load_article(aid)
    # 源稿保留本地路径，images 存映射，content_html 与草稿正文使用微信 URL
    assert "images/inline.png" in final_art["content_md"]
    assert final_art["images"][-1]["wechat_url"] == "https://mmbiz.qpic.cn/uploaded.png"
    assert "https://mmbiz.qpic.cn/uploaded.png" in final_art["content_html"]
    assert "images/inline.png" not in final_art["content_html"]
    h = m.action_get_html(None, {"id": aid})
    assert h["html"] == h["preview_html"] == final_art["content_html"]
    draft_calls = [c for c in wx.calls if c[0] == "/cgi-bin/draft/add"]
    assert draft_calls[-1][1]["articles"][0]["content"] == h["html"]


# ── v3.2：主题优先级 / 源稿保留 / 草稿覆盖保护 / 导出与资源 ─────────────

def test_theme_priority_article_theme_beats_default(m):
    m.action_save_settings(None, {"default_theme": "tech"})
    try:
        aid = m.action_save_article(None, {"title": "主题优先", "content": "## 小节\n\n正文", "theme": "warm"})["article"]["id"]
        art = m._load_article(aid)
        assert art["theme"] == "warm"
        assert "PingFang SC" in art["content_html"] and "-apple-system" not in art["content_html"]
        h = m.action_get_html(None, {"id": aid})
        assert h["ok"] and h["theme"] == "warm" and h["html"] == art["content_html"]
        c = m.action_check_article(None, {"id": aid})
        assert c["theme"] == "warm"
        fp = m.action_capability_pub(None, {"action": "format_preview", "article_id": aid})
        assert fp["ok"] and fp["theme"] == "warm" and fp["html"] == art["content_html"]
        # 显式传 theme 仍可覆盖文章主题
        assert m.action_get_html(None, {"id": aid, "theme": "minimal"})["theme"] == "minimal"
    finally:
        m.action_save_settings(None, {"default_theme": "minimal"})


def test_theme_priority_draft_and_export_use_article_theme(m, wx, tmp_path):
    m.action_save_settings(None, {"default_theme": "minimal"})
    aid = m.action_save_article(None, {"title": "主题草稿", "content": "## 小节\n\n正文", "theme": "green"})["article"]["id"]
    art = m._load_article(aid)
    art["cover_path"] = _png(tmp_path, "theme.png")
    m._save_article(art)
    r = m.action_create_draft(None, {"id": aid})
    assert r["ok"] and r["article"]["theme"] == "green"
    sent = [c for c in wx.calls if c[0] == "/cgi-bin/draft/add"][-1][1]["articles"][0]["content"]
    saved = m._load_article(aid)
    preview = m.action_get_html(None, {"id": aid})
    assert sent == saved["content_html"] == preview["html"]
    assert "PingFang SC" in sent and "-apple-system" not in sent
    ex = m.action_export_article(None, {"id": aid})
    exported = io.open(ex["html_path"], encoding="utf-8").read()
    assert sent in exported


def test_callout_plain_text_and_chars(m):
    md = "开头文字\n\n> [!TIP]\n> 技巧正文内容\n\n结尾文字"
    r = m.render_mod.render_markdown(md, "minimal")
    assert r["ok"] and "WTCALLOUT" not in r["plain_text"]
    assert "技巧正文内容" in r["plain_text"] and "开头文字" in r["plain_text"] and "结尾文字" in r["plain_text"]
    assert r["chars"] == len(r["plain_text"])
    assert "[!TIP]" not in m.render_mod.plain_text_of(md)
    assert "技巧正文内容" in m.render_mod.plain_text_of(md)
    assert "> [!WARNING]" not in m._plain(md)
    # callout 内标题进入 outline
    r2 = m.render_mod.render_markdown("> [!NOTE]\n> ## 块内标题\n> 内容", "minimal")
    assert any(x["text"] == "块内标题" for x in r2["outline"])
    # callout 内段落使用更紧凑的间距，不套用正文段落的 16px 下边距
    r3 = m.render_mod.render_markdown("> [!NOTE]\n> 段落一\n>\n> 段落二", "minimal")
    assert "margin:0 0 8px" in r3["html"] and "margin:0 0 16px" not in r3["html"]


def test_capability_save_article_by_article_id_does_not_duplicate(m):
    r = m.action_capability_pub(None, {"action": "save_article", "title": "幂等保存", "content": "正文一"})
    assert r["ok"]
    aid = r["article_id"]
    n0 = len(m._list_articles_sorted())
    r2 = m.action_capability_pub(None, {"action": "save_article", "article_id": aid, "content": "正文二"})
    assert r2["ok"] and r2["article_id"] == aid
    assert len(m._list_articles_sorted()) == n0
    assert "正文二" in m._load_article(aid)["content_md"]


def test_publish_with_content_override_applies_new_content(m, wx):
    aid = m.action_capability_pub(None, {"action": "save_draft", "title": "覆盖发布", "content": "旧正文", "theme": "warm"})["article_id"]
    r = m.action_capability_pub(None, {"action": "publish", "article_id": aid, "confirm": True, "content": "新正文内容"})
    assert r["ok"], r
    a = m._load_article(aid)
    assert "新正文内容" in a["content_md"] and "旧正文" not in a["content_md"]


def test_draft_update_detects_remote_edit_and_requires_force(m, wx, tmp_path):
    aid = _new_ready(m, tmp_path, "冲突检测")
    r = m.action_create_draft(None, {"id": aid})
    assert r["ok"] and r["created"]
    # 模拟用户在公众号后台手工改了草稿
    wx.drafts["mid_1"]["title"] = "后台手改标题"
    wx.drafts["mid_1"]["content"] = "<p>后台手改内容</p>"
    wx.calls.clear()
    r2 = m.action_create_draft(None, {"id": aid})
    assert r2["ok"] is False and r2.get("needs_force") is True and r2.get("code") == "DRAFT_CONFLICT"
    assert not any(c[0] == "/cgi-bin/draft/update" for c in wx.calls)
    # 确认覆盖才更新
    r3 = m.action_update_draft(None, {"id": aid, "force": True})
    assert r3["ok"] and r3["updated"]
    # 另存为新草稿不覆盖后台版本
    wx.drafts["mid_1"]["content"] = "<p>后台又改了</p>"
    r4 = m.action_create_draft(None, {"id": aid, "force_new": True})
    assert r4["ok"] and r4["created"]


def test_draft_remote_check_failure_does_not_block_update(m, wx, tmp_path):
    aid = _new_ready(m, tmp_path, "远端读取失败")
    assert m.action_create_draft(None, {"id": aid})["ok"]
    wx.fail_get = True
    r = m.action_create_draft(None, {"id": aid})
    assert r["ok"] and r["updated"]


def test_draft_inline_flag_not_persisted(m, wx, tmp_path):
    aid = _new_ready(m, tmp_path, "临时标记")
    assert m.action_create_draft(None, {"id": aid})["ok"]
    raw = json.load(io.open(m._article_path(aid), encoding="utf-8"))
    assert "_draft_inline" not in raw
    r = m.action_create_draft(None, {"title": "内联草稿", "content": "## 小节\n\n正文"})
    assert r["ok"]
    raw2 = json.load(io.open(m._article_path(r["article"]["id"]), encoding="utf-8"))
    assert "_draft_inline" not in raw2


def test_title_inference_strips_first_line_and_duplicate_h1(m):
    r = m.action_save_article(None, {"content": "我的标题\n\n正文第一段"})
    assert r["ok"] and r["article"]["title"] == "我的标题"
    assert "我的标题" not in r["article"]["content_md"] and "正文第一段" in r["article"]["content_md"]
    # 显式标题 + 正文重复 H1：新建时就 strip
    r2 = m.action_save_article(None, {"title": "重复标题", "content": "# 重复标题\n\n正文"})
    assert r2["ok"] and r2["article"]["content_md"].lstrip().startswith("正文")
    # 首行是 H2 时不删正文结构
    r3 = m.action_save_article(None, {"content": "## 小节标题\n\n正文"})
    assert r3["ok"] and "## 小节标题" in r3["article"]["content_md"]
    # 单行正文不被标题推断删空
    r4 = m.action_save_article(None, {"content": "只有一行正文"})
    assert r4["ok"] and r4["article"]["title"] == "只有一行正文" and "只有一行正文" in r4["article"]["content_md"]


def test_cover_text_max_enforced(m, tmp_path):
    m.action_save_settings(None, {"cover_text_max": 6})
    try:
        r = m.action_save_article(None, {"title": "封面截断", "content": "正文", "cover_text": "一二三四五六七八九十"})
        assert r["ok"] and r["article"]["cover_text"] == "一二三四五六"
        aid = r["article"]["id"]
        art = m._load_article(aid)
        art["cover_path"] = _png(tmp_path, "cv.png")
        m._save_article(art)
        r2 = m.action_make_cover(None, {"id": aid, "cover_text": "ABCDEFGHIJ"})
        assert r2["ok"] and r2["article"]["cover_text"] == "ABCDEF"
    finally:
        m.action_save_settings(None, {"cover_text_max": 14})


def test_old_cover_material_recycled_after_draft_success(m, wx, tmp_path):
    aid = _new_ready(m, tmp_path, "封面回收")
    r = m.action_create_draft(None, {"id": aid})
    assert r["ok"] and r["article"]["thumb_media_id"] == "thumb_1"
    # 新封面必须放在工作区内
    ws = m._workspace_dir()
    os.makedirs(os.path.join(ws, "covers"), exist_ok=True)
    new_cover = _png(tmp_path, "newcover.png", size=(120, 50))
    import shutil
    shutil.copyfile(new_cover, os.path.join(ws, "covers", "newcover.png"))
    r2 = m.action_make_cover(None, {"id": aid, "cover_path": "covers/newcover.png"})
    assert r2["ok"], r2
    assert not r2["article"]["thumb_media_id"]
    wx.calls.clear()
    r3 = m.action_create_draft(None, {"id": aid})
    assert r3["ok"] and r3["article"]["thumb_media_id"] == "thumb_2"
    dels = [c for c in wx.calls if c[0] == "/cgi-bin/material/del_material"]
    assert dels and dels[-1][1]["media_id"] == "thumb_1"
    assert r3["article"].get("pending_material_del") == []


def test_export_front_matter_escapes_and_unique_filenames(m):
    title = 'AI 评测: "冒号" 与 #井号'
    digest = "第一行摘要\n第二行: 带冒号"
    a1 = m.action_save_article(None, {"title": title, "digest": digest, "content": "正文A"})["article"]
    a2 = m.action_save_article(None, {"title": title, "digest": digest, "content": "正文B"})["article"]
    e1 = m.action_export_article(None, {"id": a1["id"]})
    e2 = m.action_export_article(None, {"id": a2["id"]})
    assert e1["ok"] and e2["ok"]
    assert e1["md_path"] != e2["md_path"]
    assert a1["id"] in os.path.basename(e1["md_path"])
    assert e1["md_path"].endswith(".md")
    im = m.action_import_article(None, {"path": e1["md_path"]})
    assert im["ok"] and im["article"]["title"] == title
    assert im["article"]["digest"] == digest
    assert "正文A" in im["article"]["content_md"]


def test_export_dir_cannot_escape_workspace(m):
    ws = m._workspace_dir()
    outside = os.path.abspath(os.path.join(ws, "..", "evil_out"))
    m.action_save_settings(None, {"export_dir": outside})
    try:
        d = m._export_dir()
        assert os.path.abspath(d).startswith(os.path.abspath(ws))
        rel = m._export_dir({"export_dir": "custom_out"})
        assert rel == os.path.join(ws, "custom_out")
    finally:
        m.action_save_settings(None, {"export_dir": ""})


def test_save_asset_inline_import_and_prepare_copy(m, wx):
    import base64
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(buf, "PNG")
    data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    r = m.action_save_asset(None, {"name": "我的图.png", "data": data_url})
    assert r["ok"] and r["path"].startswith("wechat_pub_assets/")
    assert os.path.isfile(m._safe_ws_path(r["path"]))
    assert m.action_save_asset(None, {"name": "x.exe", "data": data_url})["ok"] is False
    assert m.action_save_asset(None, {"name": "bad.png", "data": "not-base64!!"})["ok"] is False
    im = m.action_import_article(None, {"filename": "粘贴.md", "content": "---\ntitle: 内联导入标题\n---\n\n## 节\n\n正文"})
    assert im["ok"] and im["article"]["title"] == "内联导入标题"
    # 复制 HTML 前上传本地图
    ws = m._workspace_dir()
    os.makedirs(os.path.join(ws, "images"), exist_ok=True)
    Image.new("RGB", (10, 10), (9, 9, 9)).save(os.path.join(ws, "images", "copy.png"))
    aid = m.action_save_article(None, {"title": "复制上传", "content": "正文\n\n![图](images/copy.png)"})["article"]["id"]
    assert m.action_get_html(None, {"id": aid})["local_images"] == ["images/copy.png"]
    pr = m.action_prepare_copy(None, {"id": aid})
    assert pr["ok"] and "https://mmbiz.qpic.cn/uploaded.png" in pr["html"]
    assert "images/copy.png" not in pr["html"] and pr["local_images"] == []
    h = m.action_get_html(None, {"id": aid})
    assert h["html"] == pr["html"] and h["local_images"] == []


def test_upload_image_raw_rejects_gif_and_oversize(m, wx, tmp_path):
    from PIL import Image
    g = tmp_path / "a.gif"
    Image.new("RGB", (8, 8)).save(g, "GIF")
    with pytest.raises(m.WxError) as ei:
        m._upload_image_raw(str(g))
    assert ei.value.code == -205
    big = tmp_path / "big.png"
    big.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * (1024 * 1024 + 10))
    with pytest.raises(m.WxError) as ei2:
        m._upload_image_raw(str(big))
    assert ei2.value.code == -203


def test_safe_url_whitelist(m):
    su = m.render_mod._safe_url
    assert su("https://example.com") == "https://example.com"
    assert su("mailto:a@b.com") == "mailto:a@b.com"
    assert su("#fn1") == "#fn1" and su("images/a.png") == "images/a.png"
    assert su("javascript:alert(1)") == "" and su("java\tscript:alert(1)") == ""
    assert su("file:///C:/secret") == "" and su("ftp://x/y") == "" and su("vbscript:x") == ""
    assert su("data:image/png;base64,AA", image=True).startswith("data:image/")
    assert su("data:image/png;base64,AA") == ""


def test_preflight_warns_html_external_image(m):
    c = m.action_check_article(None, {"title": "外链图", "content": '正文\n\n<img src="https://cdn.example.com/a.png">'})
    assert c["ok"] and any("外链图片" in w for w in c["warnings"])


def test_render_html_has_no_pretty_print_newlines_outside_pre(m):
    import re
    md = ("段落\n\n- 一\n- 二\n- 三\n\n1. 甲\n2. 乙\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n"
          "> 引用一\n> 引用二\n\n```\na = 1\n\nb = 2\n```")
    r = m.render_mod.render_markdown(md, "minimal")
    h = r["html"]
    # 外层保护壳 + 内层主题容器：公众号清空最外层 style 时主题样式仍保留
    assert h.startswith('<section><section style="')
    # style 里的字体名单引号必须是字面量 '（转成 &#x27; 会被公众号清空整个 style）
    assert "&#x27;" not in h and "'Segoe UI'" in h
    # 公众号编辑器会把列表里的换行文本节点变成空 <li>，必须从一开始就不输出块级标签间换行
    assert h.count("<li") == 5 and "<li><section" not in h
    assert "</li>\n" not in h and "\n<li" not in h
    no_pre = re.sub(r"<pre.*?</pre>", "", h, flags=re.S)
    assert "\n" not in no_pre and "\r" not in no_pre
    # <pre> 内换行是内容，必须保留
    assert "a = 1\n\nb = 2" in h
    # 行内空白（不在标签间的空格）不能被误删
    r2 = m.render_mod.render_markdown("A **B** C", "minimal")
    assert "A " in r2["html"] and " C" in r2["html"]


def test_legacy_draft_snapshot_does_not_false_conflict(m):
    remote = {"items": [{"title": "正确标题", "digest": "", "content_hash": "y"}]}
    old_art = {"draft_snapshot": {"items": [{"title": "乱码", "content_hash": "x"}]}}
    # 旧版基线（无 v=2 / 无估算标记）在升级后首次更新不误报冲突
    assert m._draft_remote_changed(old_art, remote) is False
    new_art = {"draft_snapshot": m._draft_snapshot_from(remote, {}, "")}
    assert m._draft_remote_changed(new_art, remote) is False
    edited = {"items": [{"title": "后台改了", "digest": "", "content_hash": "z"}]}
    assert m._draft_remote_changed(new_art, edited) is True


# ── v3.3：多封面模板 ─────────────────────────────────────

def test_cover_templates_all_render_and_are_distinct(m, tmp_path):
    import hashlib
    from PIL import Image
    long_title = "一个人如何用 WorkBuddy 把每周 8 小时的报表工作压缩到 20 分钟"
    art = m._new_article({"title": long_title, "content": "正文", "theme": "tech"}, m._load_settings())
    art["cover_text"] = ""
    seen = {}
    for t in m.cover_mod.COVER_TEMPLATES:
        art["cover_template"] = t["id"]
        art["cover_source"] = ""
        path = m._make_cover(art, m._load_settings())
        assert os.path.isfile(path)
        with Image.open(path) as im:
            assert im.size == (900, 383) and im.format == "PNG"
        seen[t["id"]] = hashlib.sha256(open(path, "rb").read()).hexdigest()
    assert len(m.cover_mod.COVER_TEMPLATES) >= 8
    assert len(set(seen.values())) == len(seen)
    # 同一模板 + 同一参数重复生成字节一致（确定性）
    art["cover_template"] = "waves"
    p1 = m._make_cover(art, m._load_settings())
    h1 = hashlib.sha256(open(p1, "rb").read()).hexdigest()
    p2 = m._make_cover(art, m._load_settings())
    assert hashlib.sha256(open(p2, "rb").read()).hexdigest() == h1
    assert art["cover_source"] == "auto" and art["cover_key"]


def test_make_cover_explicit_regenerates_with_template(m):
    s = m._load_settings()
    aid = m.action_save_article(None, {"title": "封面重建", "content": "正文", "theme": "warm",
                                       "cover_text": "旧短句"})["article"]["id"]
    first = m._make_cover(m._load_article(aid), s)
    h1 = m._file_sha(first)
    # 显式 make_cover 即使已有封面也会按新模板/新短句重绘
    res = m.action_make_cover(None, {"id": aid, "cover_text": "新短句", "template": "diagonal"})
    assert res["ok"], res
    assert res["template"] == "diagonal" and res["cover_source"] == "auto"
    art = m._load_article(aid)
    assert art["cover_template"] == "diagonal" and art["cover_text"] == "新短句"
    assert m._file_sha(art["cover_path"]) != h1
    bad = m.action_make_cover(None, {"id": aid, "template": "nope"})
    assert bad["ok"] is False and "未知封面模板" in bad["error"]


def test_cover_auto_regenerates_when_text_or_template_changes(m, wx, tmp_path):
    aid = m.action_save_article(None, {"title": "自动重绘", "content": "## 小节\n\n正文", "theme": "green"})["article"]["id"]
    r1 = m.action_create_draft(None, {"id": aid})
    assert r1["ok"], r1
    a1 = m._load_article(aid)
    assert a1["cover_source"] == "auto" and a1["cover_template"] == "gradient"
    h1, key1, thumb1 = a1["cover_hash"], a1["cover_key"], a1["thumb_media_id"]
    # 只改模板 + 短句并保存（不点 make_cover），下次存草稿应自动重绘并重新上传封面
    r2 = m.action_save_article(None, {"id": aid, "cover_template": "frame", "cover_text": "新封面短句"})
    assert r2["ok"] and r2["article"]["cover_template"] == "frame"
    r3 = m.action_create_draft(None, {"id": aid})
    assert r3["ok"], r3
    a3 = m._load_article(aid)
    assert a3["cover_key"] != key1 and a3["cover_hash"] != h1
    assert a3["thumb_media_id"] != thumb1
    dels = [c for c in wx.calls if c[0] == "/cgi-bin/material/del_material"]
    assert any(c[1].get("media_id") == thumb1 for c in dels)


def test_custom_cover_image_not_overwritten_by_template_change(m, wx):
    from PIL import Image
    aid = m.action_save_article(None, {"title": "自定义封面", "content": "正文"})["article"]["id"]
    ws = m._workspace_dir()
    os.makedirs(os.path.join(ws, "covers"), exist_ok=True)
    Image.new("RGB", (300, 120), (20, 120, 60)).save(os.path.join(ws, "covers", "mine.png"))
    res = m.action_make_cover(None, {"id": aid, "cover_path": "covers/mine.png"})
    assert res["ok"] and res["cover_source"] == "image"
    assert m.action_create_draft(None, {"id": aid})["ok"]
    a1 = m._load_article(aid)
    sha1 = a1["cover_hash"]
    # 修改模板/短句并保存，不应覆盖自定义图片
    m.action_save_article(None, {"id": aid, "cover_template": "terminal", "cover_text": "新短句"})
    assert m.action_create_draft(None, {"id": aid})["ok"]
    a2 = m._load_article(aid)
    assert a2["cover_source"] == "image" and a2["cover_hash"] == sha1
    # 显式按模板生成才切回 auto
    r3 = m.action_make_cover(None, {"id": aid, "template": "minimal"})
    assert r3["ok"] and r3["cover_source"] == "auto"
    assert m._load_article(aid)["cover_template"] == "minimal"


def test_cover_template_setting_and_list_action(m):
    r = m.action_list_cover_templates(None, {})
    assert r["ok"] and len(r["templates"]) >= 8
    ids = {t["id"] for t in r["templates"]}
    assert {"gradient", "split", "minimal", "frame", "dots", "diagonal", "waves", "terminal"} <= ids
    assert r["default"] in ids
    m.action_save_settings(None, {"default_cover_template": "waves"})
    try:
        assert m._load_settings()["default_cover_template"] == "waves"
        art = m.action_save_article(None, {"title": "默认模板", "content": "正文"})["article"]
        assert art["cover_template"] == "waves"
        m.action_save_settings(None, {"default_cover_template": "nope"})
        assert m._load_settings()["default_cover_template"] == "waves"
    finally:
        m.action_save_settings(None, {"default_cover_template": "gradient"})


# ── v3.4：批量管理（本地文章 / 草稿箱 / 已发布） ─────────────

def test_batch_delete_local_articles(m):
    ids = [m.action_save_article(None, {"title": "批量删本地%d" % i, "content": "正文%d" % i})["article"]["id"] for i in range(3)]
    r = m.action_batch_delete_articles(None, {"ids": ids[:2] + ["missing_id", ids[0]]})
    assert r["deleted_count"] == 2 and r["failed_count"] == 1 and r["ok"] is True
    assert r["failed"][0]["id"] == "missing_id"
    remaining = [a["id"] for a in m._list_articles_sorted()]
    assert ids[2] in remaining and ids[0] not in remaining and ids[1] not in remaining
    assert not os.path.exists(m._article_path(ids[0])) and not os.path.exists(m._article_path(ids[1]))
    assert m.action_batch_delete_articles(None, {"ids": []})["ok"] is False
    assert m.action_batch_delete_articles(None, {"ids": "not-a-list"})["ok"] is False
    # 支持逗号分隔字符串
    r2 = m.action_batch_delete_articles(None, {"ids": ids[2]})
    assert r2["deleted_count"] == 1 and r2["ok"] is True
    assert not any(a["id"] == ids[2] for a in m._list_articles_sorted())


def test_batch_delete_drafts_unlinks_local_and_reports_failures(m, wx):
    a1 = m.action_save_article(None, {"title": "草稿甲", "content": "正文"})["article"]
    a2 = m.action_save_article(None, {"title": "草稿乙", "content": "正文"})["article"]
    for art, mid in ((a1, "mid_a"), (a2, "mid_b")):
        rec = m._load_article(art["id"])
        rec["media_id"] = mid
        rec["status"] = "wechat_draft"
        m._save_article(rec)
    wx.fail_delete.add("mid_bad")
    r = m.action_batch_delete_drafts(None, {"media_ids": ["mid_a", "mid_b", "mid_bad", "mid_b"]})
    assert r["ok"] is False and r["deleted_count"] == 2 and r["failed_count"] == 1
    # mid_b 重复被去重只调用一次；mid_bad 失败不影响其余
    assert [f["media_id"] for f in r["failed"]] == ["mid_bad"]
    assert wx.deleted_drafts == ["mid_a", "mid_b"]
    assert r["failed"][0]["code"] == 40007
    la1, la2 = m._load_article(a1["id"]), m._load_article(a2["id"])
    assert la1["media_id"] == "" and la1["status"] == "local"
    assert la2["media_id"] == "" and la2["status"] == "local"
    # 全部成功时 ok=True；空列表/非法参数报错
    wx.fail_delete.clear()
    a3 = m.action_save_article(None, {"title": "草稿丙", "content": "正文"})["article"]
    rec = m._load_article(a3["id"]); rec["media_id"] = "mid_c"; rec["status"] = "wechat_draft"; m._save_article(rec)
    r2 = m.action_batch_delete_drafts(None, {"media_ids": "mid_c"})
    assert r2["ok"] is True and r2["deleted_count"] == 1
    assert m.action_batch_delete_drafts(None, {"media_ids": []})["ok"] is False
    assert m.action_batch_delete_drafts(None, {"media_ids": 123})["ok"] is False


def test_batch_delete_published(m, wx):
    wx.fail_pub_delete.add("bad_art")
    r = m.action_batch_delete_published(None, {"items": [
        {"article_id": "art_1", "index": 1}, {"article_id": "art_1", "index": 2},
        {"article_id": "bad_art", "index": 1}, {"article_id": "art_1", "index": 1},
    ]})
    assert r["ok"] is False and r["deleted_count"] == 2 and r["failed_count"] == 1
    assert wx.deleted_published == [("art_1", 1), ("art_1", 2)]
    assert r["failed"][0]["article_id"] == "bad_art" and r["failed"][0]["code"] == 40007
    wx.fail_pub_delete.clear()
    r2 = m.action_batch_delete_published(None, {"article_ids": "art_2, art_3"})
    assert r2["ok"] is True and r2["deleted_count"] == 2
    assert ("art_2", 1) in wx.deleted_published and ("art_3", 1) in wx.deleted_published
    assert m.action_batch_delete_published(None, {"items": []})["ok"] is False
    assert m.action_batch_delete_published(None, {"items": "bad"})["ok"] is False


def test_wrap_lines_keeps_chars_and_ellipsis(m):
    class _Draw:
        def textlength(self, text, font=None):
            return len(text) * 10

    lines = m._wrap_lines(_Draw(), "abcdef", None, 30, max_lines=2)
    assert lines == ["abc", "def"]
    lines2 = m._wrap_lines(_Draw(), "abcdefgh", None, 30, max_lines=2)
    assert lines2 == ["abc", "de…"]


# ── v3.5：微信文章链接导入 + 发给鲸语 AI ─────────────────────

_WX_ARTICLE_URL = "https://mp.weixin.qq.com/s?__biz=AAABBB&mid=2247500001&idx=1&sn=abcdef123456"
_WX_HTML = (
    '<html><head><title>测试文章 - 微信公众平台</title>'
    '<meta property="og:title" content="2026 全国 AI 应用创新大赛报名开启">'
    '<meta property="og:description" content="面向高校学生与开发者，一等奖 10 万元。">'
    '<meta property="og:image" content="https://mmbiz.qpic.cn/mmbiz_jpg/cover.jpg">'
    '<meta name="author" content="AI活动情报站">'
    '<script>var nickname = "AI活动情报站"; var ct = "1798543000"; var msg_cdn_url = "https://mmbiz.qpic.cn/mmbiz_jpg/cover.jpg";</script>'
    '</head><body><nav>导航垃圾</nav>'
    '<h1 id="activity-name">2026 全国 AI 应用创新大赛报名开启</h1>'
    '<div class="rich_media_content" id="js_content">'
    '<section><p>2026 全国 AI 应用创新大赛正式启动，<strong>一等奖奖金 10 万元</strong>，面向高校学生与开发者。</p></section>'
    '<section><h2>关键信息</h2><p>报名截止 <em>2027年1月15日</em>，详见 <a href="https://example.com/apply">官方页面</a>。</p></section>'
    '<p><img data-src="https://mmbiz.qpic.cn/mmbiz_jpg/pic1.jpg" src="data:image/svg+xml,placeholder" alt="海报图"></p>'
    '<p><img data-src="https://mmbiz.qpic.cn/mmbiz_jpg/pic2.jpg" alt="二维码"></p>'
    '<ul><li>赛道一：AI 应用</li><li>赛道二：AI 创作</li></ul>'
    '<blockquote><p>往届优秀作品可在官网查看。</p></blockquote>'
    '<script>alert("should not appear")</script><mp-common-profile data-id="x">组件垃圾</mp-common-profile>'
    '</div><footer>页脚版权</footer></body></html>'
)


def test_wx_import_extract_article_and_markdown(m):
    wx = m.wx_import
    md = wx.html_to_markdown(
        '<section><p>第一段<strong>加粗</strong>和<em>斜体</em>，<a href="https://example.com/a">链接</a>。</p>'
        '<h2>小标题</h2><ul><li>条目一</li><li>条目二</li></ul>'
        '<p><img data-src="https://mmbiz.qpic.cn/x.jpg" alt="图"></p>'
        '<script>bad()</script></section>')
    assert "第一段" in md and "**加粗**" in md and "*斜体*" in md
    assert "[链接](https://example.com/a)" in md
    assert "## 小标题" in md and "- 条目一" in md and "- 条目二" in md
    assert "![图](https://mmbiz.qpic.cn/x.jpg)" in md
    assert "bad()" not in md
    assert "\n\n\n" not in md

    data = wx.extract_article(_WX_HTML, _WX_ARTICLE_URL)
    assert data["title"] == "2026 全国 AI 应用创新大赛报名开启"
    assert data["account"] == "AI活动情报站" and data["author"] == "AI活动情报站"
    assert "10 万元" in data["digest"]
    assert data["published_at"] and data["published_at"].startswith("2026-12-29")
    assert data["cover_url"].endswith("cover.jpg")
    md2 = data["markdown"]
    assert "**一等奖奖金 10 万元**" in md2 and "## 关键信息" in md2
    assert "![海报图](https://mmbiz.qpic.cn/mmbiz_jpg/pic1.jpg)" in md2
    assert "![二维码](https://mmbiz.qpic.cn/mmbiz_jpg/pic2.jpg)" in md2
    assert "- 赛道一：AI 应用" in md2
    assert "导航垃圾" not in md2 and "组件垃圾" not in md2 and "should not appear" not in md2 and "页脚版权" not in md2


def test_import_wechat_article_downloads_images_and_cover(m, monkeypatch, tmp_path):
    png_bytes = open(_png(tmp_path, "wx_pic.png"), "rb").read()
    calls = []

    def fake_fetch(url, timeout=15):
        calls.append(("html", url))
        return _WX_HTML

    def fake_download(url, referer="", timeout=10):
        calls.append(("img", url))
        return png_bytes, ("cover.png" if "cover" in url else url.rsplit("/", 1)[-1])

    monkeypatch.setattr(m.wx_import, "fetch_wechat_html", fake_fetch)
    monkeypatch.setattr(m.wx_import, "download_image", fake_download)
    r = m.action_import_wechat_article(None, {"url": _WX_ARTICLE_URL})
    assert r["ok"] and r["action"] == "import_wechat_article", r
    assert r["images"] == 2 and r["images_failed"] == 0
    art = r["article"]
    aid = r["article_id"]
    md = art["content_md"]
    assert "wechat_pub_assets/" in md and "mmbiz.qpic.cn/mmbiz_jpg/pic1.jpg" not in md
    assert art["title"] == "2026 全国 AI 应用创新大赛报名开启"
    assert art["content_source_url"] == _WX_ARTICLE_URL and art["source_url"] == _WX_ARTICLE_URL
    assert art["source_account"] == "AI活动情报站" and art["imported_from"] == "wechat_url"
    assert art["source_published_at"].startswith("2026-12-29")
    assert art["author"] == "AI活动情报站"
    assert art["status"] == "local"
    assert any(c[0] == "img" and "cover" in c[1] for c in calls)
    assert art["cover_path"] and os.path.isfile(art["cover_path"]) and art["cover_source"] == "image"
    # 落盘且能读回（source_url 不丢）
    got = m.action_get_article(None, {"id": aid})["article"]
    assert got["source_url"] == _WX_ARTICLE_URL and got["content_md"] == md
    # 后续编辑保存不会清掉导入来源字段
    saved = m.action_save_article(None, {"id": aid, "title": "改过的标题", "content": md + "\n\n新增一段。"})["article"]
    assert saved["source_url"] == _WX_ARTICLE_URL and saved["source_account"] == "AI活动情报站"
    # 预览/体检可用（本地图片存在）
    chk = m.action_check_article(None, {"id": aid})
    assert chk["ok"], chk.get("errors")
    # 重复导入同一链接会新建另一篇，不影响已编辑的那篇
    r2 = m.action_import_wechat_article(None, {"url": _WX_ARTICLE_URL, "download_images": False})
    assert r2["ok"] and r2["article_id"] != aid and r2["images"] == 0
    assert "mmbiz.qpic.cn/mmbiz_jpg/pic1.jpg" in r2["article"]["content_md"]


def test_import_wechat_article_errors_and_no_images(m, monkeypatch):
    # 非公众号域名
    r = m.action_import_wechat_article(None, {"url": "https://example.com/article/1"})
    assert r["ok"] is False and "mp.weixin.qq.com" in r["error"]
    assert m.action_import_wechat_article(None, {"url": ""})["ok"] is False

    # 验证页（环境异常）→ 明确报错
    class _R:
        status_code = 200
        encoding = "utf-8"
        text = "<html><body>环境异常 当前环境异常，完成验证后即可继续访问。" + "x" * 300 + "</body></html>"
    monkeypatch.setattr(m.wx_import.requests, "get", lambda *a, **k: _R())
    with pytest.raises(m.wx_import.WeChatImportError) as ei:
        m.wx_import.fetch_wechat_html(_WX_ARTICLE_URL)
    assert "环境异常" in str(ei.value)
    monkeypatch.setattr(m.wx_import, "fetch_wechat_html", lambda url, timeout=15: (_ for _ in ()).throw(
        m.wx_import.WeChatImportError("微信返回「环境异常」验证页")))
    r2 = m.action_import_wechat_article(None, {"url": _WX_ARTICLE_URL})
    assert r2["ok"] is False and r2["code"] == "wechat_import_failed" and r2["hint"]

    # 不下载图片：保留外链、不调用下载
    monkeypatch.setattr(m.wx_import, "fetch_wechat_html", lambda url, timeout=15: _WX_HTML)
    monkeypatch.setattr(m.wx_import, "download_image", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应下载图片")))
    r3 = m.action_import_wechat_article(None, {"url": _WX_ARTICLE_URL, "download_images": False})
    assert r3["ok"] and r3["images"] == 0 and "mmbiz.qpic.cn" in r3["article"]["content_md"]


def test_import_wechat_capability_and_get_article(m, monkeypatch):
    png = io.BytesIO()
    from PIL import Image
    Image.new("RGB", (40, 30), (30, 120, 200)).save(png, "PNG")
    monkeypatch.setattr(m.wx_import, "fetch_wechat_html", lambda url, timeout=15: _WX_HTML)
    monkeypatch.setattr(m.wx_import, "download_image", lambda url, referer="", timeout=10: (png.getvalue(), "p.png"))
    r = m.action_capability_pub(None, {"action": "import_wechat", "url": _WX_ARTICLE_URL})
    assert r["ok"] and r["action"] == "import_wechat" and r["article_id"] and r["title"].startswith("2026 全国 AI")
    aid = r["article_id"]
    g = m.action_capability_pub(None, {"action": "get_article", "article_id": aid})
    assert g["ok"] and g["action"] == "get_article"
    assert g["article"]["source_url"] == _WX_ARTICLE_URL and "2026 全国 AI 应用创新大赛" in g["article"]["content_md"]
    assert m.action_capability_pub(None, {"action": "get_article", "article_id": "missing"})["ok"] is False


def test_ai_task_prompt_tasks(m):
    art = m.action_save_article(None, {"title": "原标题", "digest": "原摘要", "content": "## 小节\n\n原始正文 **重点**。"})["article"]
    aid = art["id"]
    r = m.action_capability_pub(None, {"action": "ai_task_prompt", "task": "rewrite", "id": aid})
    assert r["ok"] and r["action"] == "ai_task_prompt" and r["task"] == "rewrite"
    assert r["expect_json"] is True and r["mode"] == "dialog" and r["apply_mode"] == "replace"
    assert "原标题" in r["prompt"] and "原始正文 **重点**" in r["prompt"]
    assert "JSON" in r["system"] and "不得编造" in r["system"] and "原创" in r["system"]
    assert r["options"]["mode"] == "dialog" and r["options"]["system"] == r["system"]
    # 允许工具 → task 模式
    r_tool = m.action_capability_pub(None, {"action": "ai_task_prompt", "task": "custom", "id": aid,
                                            "instruction": "联网查一下这个活动的最新截止时间并更新正文", "allow_tools": True})
    assert r_tool["ok"] and r_tool["mode"] == "task" and r_tool["apply_mode"] == "auto" and r_tool["expect_json"] is False
    assert "联网查一下" in r_tool["prompt"] and "自定义任务" in r_tool["prompt"]
    # 缺自定义要求
    assert m.action_capability_pub(None, {"action": "ai_task_prompt", "task": "custom", "id": aid})["ok"] is False
    # 其他任务字段
    t = m.action_capability_pub(None, {"action": "ai_task_prompt", "task": "title", "id": aid})
    assert t["ok"] and t["output_fields"] == ["title", "digest"] and t["apply_mode"] == "meta"
    s = m.action_capability_pub(None, {"action": "ai_task_prompt", "task": "summary", "title": "标题", "content": "正文内容"})
    assert s["ok"] and s["output_fields"] == ["digest", "content"] and s["apply_mode"] == "summary"
    # 空文章 / 未知任务
    assert m.action_capability_pub(None, {"action": "ai_task_prompt", "task": "rewrite", "title": "", "content": ""})["ok"] is False
    assert m.action_capability_pub(None, {"action": "ai_task_prompt", "task": "nope", "title": "x"})["ok"] is False
    # 长文截断提示
    long_art = m.action_save_article(None, {"title": "长文", "content": "很长正文" * 7000})["article"]
    lr = m.action_capability_pub(None, {"action": "ai_task_prompt", "task": "polish", "id": long_art["id"]})
    assert lr["ok"] and lr["truncated"] is True and "已截断" in lr["prompt"]


def test_editor_chat_prompt_for_main_chat(m):
    art = m.action_save_article(None, {"title": "原标题", "digest": "原摘要", "content": "## 小节\n\n原始正文 **重点**。"})["article"]
    aid = art["id"]
    r = m.action_editor_chat_prompt(None, {"id": aid, "task": "rewrite"})
    assert r["ok"] and r["action"] == "editor_chat_prompt" and r["task"] == "rewrite"
    assert r["task_label"] == m.AI_TASKS["rewrite"] and r["article_id"] == aid and r["title"] == "原标题"
    msg = r["message"]
    assert "来自公众号编辑器" in msg and ("article_id=%s" % aid) in msg
    assert "```article" in msg and "插入到编辑器" in msg and "save_article" in msg
    assert "原标题" in msg and "原始正文 **重点**" in msg and "原摘要" in msg
    assert "不得编造" in msg and "原创" in msg
    assert r["output_format"] == "article_json_block" and r["truncated"] is False
    # 自定义任务：必填要求；非文章任务说明不必用 article 代码块
    assert m.action_editor_chat_prompt(None, {"id": aid, "task": "custom"})["ok"] is False
    c = m.action_editor_chat_prompt(None, {"id": aid, "task": "custom", "instruction": "给我 5 个备选标题并说明理由"})
    assert c["ok"] and "给我 5 个备选标题" in c["message"] and "不必使用 article 代码块" in c["message"]
    # 无 id 用内联内容；空文章报错
    s = m.action_editor_chat_prompt(None, {"task": "polish", "title": "内联标题", "content": "内联正文" * 30})
    assert s["ok"] and s["article_id"] == "" and "内联标题" in s["message"] and "内联正文" in s["message"]
    assert m.action_editor_chat_prompt(None, {"task": "rewrite", "title": "", "content": ""})["ok"] is False
    assert m.action_editor_chat_prompt(None, {"task": "nope", "title": "x"})["ok"] is False
    # 能力入口也能生成（便于其它调用方）
    g = m.action_capability_pub(None, {"action": "editor_chat_prompt", "id": aid, "task": "title"})
    assert g["ok"] and g["task"] == "title"
    # 长文截断提示
    long_art = m.action_save_article(None, {"title": "长文", "content": "很长正文" * 7000})["article"]
    lr = m.action_editor_chat_prompt(None, {"id": long_art["id"], "task": "summary"})
    assert lr["ok"] and lr["truncated"] is True and "已截断" in lr["message"]


def test_article_results_stay_under_rpc_limit_with_big_cover(m, tmp_path):
    """回归：导入的大封面（PNG 600KB+）曾让 action 结果超过宿主 100k 截断，界面显示「操作失败」。"""
    from PIL import Image
    import random
    img = Image.new("RGB", (900, 383))
    px = img.load()
    rnd = random.Random(3)
    for y in range(0, 383, 2):
        for x in range(0, 900, 2):
            v = rnd.randint(0, 255)
            px[x, y] = (v, (v * 7) % 256, (v * 13) % 256)
    p = tmp_path / "noise_cover.png"
    img.save(p, "PNG")
    assert os.path.getsize(str(p)) > 120 * 1024
    du = m._data_url(str(p))
    assert du.startswith("data:image/jpeg;base64,") and len(du) < 100_000
    aid = m.action_save_article(None, {"title": "封面预览不超限", "content": "正文内容 " * 100})["article"]["id"]
    art = m._load_article(aid)
    art["cover_path"] = str(p)
    m._save_article(art)
    r = m.action_get_article(None, {"id": aid})
    assert r["ok"] and "content_html" not in r["article"]
    assert r["article"]["cover_data_url"].startswith("data:image/jpeg;base64,")
    assert len(json.dumps(r, ensure_ascii=False)) < 90_000
    g = m.action_capability_pub(None, {"action": "get_article", "article_id": aid})
    assert g["ok"] and len(json.dumps(g, ensure_ascii=False)) < 90_000


def test_normalize_image_for_wechat(m, tmp_path):
    from PIL import Image
    import random
    # 小 PNG 原样返回
    p = _png(tmp_path, "small.png")
    blob = open(p, "rb").read()
    out, name = m.wx_import.normalize_image_for_wechat(blob, "small.png")
    assert out == blob and name == "small.png"
    # 大 PNG（>1MB）转成 ≤1MB 的 JPG
    img = Image.new("RGB", (1700, 1700))
    px = img.load()
    rnd = random.Random(7)
    for y in range(0, 1700, 2):
        for x in range(0, 1700, 2):
            px[x, y] = (rnd.randint(0, 255), rnd.randint(0, 255), rnd.randint(0, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    big = buf.getvalue()
    assert len(big) > 1024 * 1024
    out2, name2 = m.wx_import.normalize_image_for_wechat(big, "big.png")
    assert name2.endswith(".jpg") and len(out2) <= 1024 * 1024 and out2[:3] == b"\xff\xd8\xff"


# ── v3.7 基座适配：health / 剪贴板导入 / 发布通知 ─────────────────────

def test_health_and_base_adaptation_manifest_ui(m):
    r = m.action_health(None, {})
    assert r["ok"] is True and r["plugin"] == "wechat_pub"
    assert r["version"] == m.VERSION == "4.1.0"
    for feat in ("desktop_notify", "clipboard_import", "selftest", "async_jobs", "publish_watch",
                 "compat_preflight", "theme_editor", "component_blocks", "inline_ai_stream",
                 "multi_account", "draft_merge", "publish_queue", "multi_platform", "metrics_dashboard"):
        assert feat in r["features"], feat
    import json as _json
    man = _json.load(open(os.path.join(PLUGIN_DIR, "plugin.json"), encoding="utf-8"))
    assert man["version"] == "4.1.0" and man["selftest"]["action"] == "health"
    assert man["permissions"]["ai"] is True
    assert "notify_on_publish" in man["config_schema"]["properties"]
    ui_html = open(os.path.join(PLUGIN_DIR, "ui", "index.html"), encoding="utf-8").read()
    ui_js = open(os.path.join(PLUGIN_DIR, "ui", "app.js"), encoding="utf-8").read()
    for token in ("btnImportClip", "剪贴板导入"):
        assert token in ui_html, token
    for token in ("doImportClipboard", "import_clipboard", "btnImportClip"):
        assert token in ui_js, token


def test_import_clipboard_from_host_service(m):
    class _Ctx:
        def __init__(self, text):
            self.text = text
            self.logs = []

        def clipboard_get(self):
            return self.text

        def log(self, msg, level="info"):
            self.logs.append(msg)

    ctx = _Ctx("# 剪贴板标题\n\n这是从系统剪贴板导入的正文内容，用于验证新宿主服务。")
    r = m.action_import_clipboard(ctx, {"filename": "clip.md"})
    assert r["ok"] is True and r["chars"] > 10
    art = r["article"]
    assert art["title"] and "剪贴板" in str(art["title"])
    assert any(h.get("action") == "剪贴板导入" for h in art.get("history") or []), art.get("history")

    assert m.action_import_clipboard(_Ctx("   "), {})["ok"] is False
    assert m.action_import_clipboard(None, {})["ok"] is False


def test_publish_success_sends_desktop_notify(m, monkeypatch):
    class _Ctx:
        def __init__(self):
            self.notified = []

        def notify(self, text, title=""):
            self.notified.append((title, text))
            return True

        def log(self, *a, **k):
            return None

    art = m._new_article({"title": "发布通知测试", "content": "这是一段足够长的正文，用于发布通知测试。"})
    art["media_id"] = "mid_test"
    art["thumb_media_id"] = "tid_test"
    art["dirty"] = False
    monkeypatch.setattr(m, "_preflight", lambda a, s, for_publish=False: {"ok": True, "errors": [], "warnings": []})
    calls = []

    def fake_wx(path, method="POST", **kw):
        calls.append((path, kw.get("body")))
        if path == "/cgi-bin/freepublish/submit":
            return {"publish_id": "pub_test_1"}
        raise AssertionError("unexpected wx call " + str(path))

    monkeypatch.setattr(m, "_wx_call", fake_wx)
    s = m._load_settings()
    s["notify_on_publish"] = True
    ctx = _Ctx()
    r = m._do_publish(ctx, art, s, confirm=True)
    assert r["ok"] is True and r["publish_id"] == "pub_test_1"
    assert ctx.notified and ctx.notified[-1][0] == "公众号排版与发布"
    assert "已提交发布" in ctx.notified[-1][1]

    art2 = m._new_article({"title": "不通知测试", "content": "这是一段足够长的正文，用于关闭通知测试。"})
    art2["media_id"] = "mid_test2"
    art2["thumb_media_id"] = "tid_test2"
    art2["dirty"] = False
    s2 = dict(s)
    s2["notify_on_publish"] = False
    ctx2 = _Ctx()
    r2 = m._do_publish(ctx2, art2, s2, confirm=True)
    assert r2["ok"] is True and ctx2.notified == []


# ── v4.0：P0/P1 升级（兼容体检 / 主题编辑 / 组件块 / 异步任务 / 发布跟踪 / 多账号 / 冲突合并）──

class _RecordingJob:
    id = "job_test"

    def __init__(self):
        self.updates = []
        self.result = None
        self.checks = 0

    def update(self, **kw):
        self.updates.append(kw)

    def check_cancelled(self):
        self.checks += 1


class _JobCtx:
    plugin_id = "wechat_pub"

    def __init__(self):
        self.jobs = []
        self.last_job = None
        self.ui_events = []
        self.notifications = []

    def log(self, *a, **k):
        return None

    def start_job(self, kind, fn, meta=None, resume_action=None):
        job = _RecordingJob()
        job.kind = kind
        job.meta = meta
        job.resume_action = resume_action
        self.jobs.append(job)
        self.last_job = job
        job.result = fn(job)
        return job

    def ui_emit(self, event, data=None):
        self.ui_events.append((str(event), dict(data or {})))
        return True

    def notify(self, text, title=""):
        self.notifications.append((title, str(text)))
        return True


def test_compat_preflight_checks_styles_compliance_and_cover_size(m, tmp_path):
    from PIL import Image
    s = m._load_settings()
    img = Image.new("RGB", (300, 300), (10, 20, 30))
    img.save(os.path.join(m._workspace_dir(), "small_cover_check.png"))
    art = {
        "title": "全网最低价的绝对首选产品",
        "digest": "关注即可领取，转发抽奖",
        "content_md": "正文 <style>p{color:red}</style>\n\n<div style=\"display:grid\">网格</div>",
        "theme": "minimal",
        "cover_path": "small_cover_check.png",
    }
    pf = m._preflight(art, s, for_publish=False)
    checks = {c["name"]: c for c in pf["checks"]}
    assert checks["style_compat"]["level"] == "warn" and "兼容性" in checks["style_compat"]["message"]
    assert checks["compliance"]["level"] == "warn" and "合规提示" in checks["compliance"]["message"]
    assert "绝对" in checks["compliance"]["message"] and "关注即可" in checks["compliance"]["message"]
    assert checks["cover_size"]["level"] == "warn" and "900×383" in checks["cover_size"]["message"]
    assert any("合规提示" in w for w in pf["warnings"])
    # action 入口返回 checks
    r = m.action_check_article(None, art)
    assert r["ok"] and isinstance(r.get("checks"), list) and len(r["checks"]) >= 5
    # 干净内容 → 对应检查通过
    clean = {"title": "普通标题", "digest": "普通摘要", "content_md": "# 标题\n\n正常正文内容。", "theme": "minimal"}
    pf2 = m._preflight(clean, s, for_publish=False)
    c2 = {c["name"]: c for c in pf2["checks"]}
    assert c2["style_compat"]["level"] == "ok" and c2["compliance"]["level"] == "ok"
    try:
        os.remove(os.path.join(m._workspace_dir(), "small_cover_check.png"))
    except OSError:  # silent-except: 测试清理临时封面失败可忽略
        pass


def test_custom_theme_editor_and_component_blocks(m):
    r = m.action_theme_save(None, {"id": "custom_demo", "name": "演示主题", "base": "minimal",
                                   "accent": "#ff5500", "h2_size": "22px", "radius": "12px"})
    assert r["ok"] is True and r["id"] == "custom_demo" and r["theme"]["custom"] is True
    assert any(t["id"] == "custom_demo" for t in r["themes"])
    rr = m.render_mod.render_markdown("# 标题\n\n正文内容\n\n![图](x.png)", "custom_demo")
    assert rr["ok"] and rr["theme"] == "custom_demo"
    assert "#ff5500" in rr["html"] and "22px" in rr["html"] and "12px" in rr["html"]
    # 不能覆盖内置主题
    bad = m.action_theme_save(None, {"id": "minimal", "name": "x"})
    assert bad["ok"] is False and "内置主题" in bad["error"]
    # 导出 / 删除
    exp = m.action_theme_export(None, {"id": "custom_demo"})
    assert exp["ok"] and exp["theme"]["accent"] == "#ff5500" and exp["theme"]["id"] == "custom_demo"
    tl = m.action_theme_list(None, {})
    assert "custom_demo" in tl["custom_ids"]
    dl = m.action_theme_delete(None, {"id": "custom_demo"})
    assert dl["ok"] and not any(t["id"] == "custom_demo" for t in dl["themes"])
    # 组件块：目录 / 关注引导 / 文末名片 / 图组
    md = ("# 第一节\n\n正文 A\n\n## 小节\n\n正文 B\n\n"
          ":::gallery\n![图一](images/a.png)\n![图二](https://example.com/b.png)\n:::")
    res = m.render_mod.render_markdown(md, "minimal", {"toc": True, "follow": "▲ 点击上方蓝字关注我们",
                                                       "footer": "作者：鲸语 · 往期推荐见合集"})
    assert res["ok"]
    html = res["html"]
    for token in ("目录", "1. 第一节", "2. 小节", "点击上方蓝字关注我们", "往期推荐见合集",
                  "images/a.png", "example.com/b.png", "图一"):
        assert token in html, token
    assert "WTGALLERYTOKEN" not in html
    # render_article 读取 article.components
    art = {"title": "T", "content_md": "# 第一节\n\n正文", "theme": "minimal",
           "components": {"toc": True, "toc_title": "本文目录", "follow": "关注我", "footer": "文末名片"}}
    ra = m.render_mod.render_article(art)
    assert ra["ok"] and "本文目录" in ra["html"] and "关注我" in ra["html"] and "文末名片" in ra["html"]


def test_async_batch_jobs_progress_and_resume(m):
    created = m.action_save_article(None, {"title": "异步删除 A", "content": "这是一段用于异步删除测试的正文内容。"})
    aid = created["article"]["id"]
    ctx = _JobCtx()
    r = m.action_batch_delete_articles(ctx, {"ids": [aid], "async": True})
    assert r["ok"] and r["async"] is True and r["job_id"] == "job_test"
    job = ctx.last_job
    assert job.kind == "batch_delete_articles" and job.resume_action == "resume_batch"
    assert job.meta["action"] == "batch_delete_articles" and job.meta["args"]["ids"] == [aid]
    assert job.result["deleted_count"] == 1 and job.result["ok"] is True
    assert any(u.get("progress") == 1 for u in job.updates)
    assert not os.path.exists(m._article_path(aid))

    created2 = m.action_save_article(None, {"title": "异步删除 B", "content": "这是另一段用于恢复批量删除测试的正文内容。"})
    aid2 = created2["article"]["id"]
    ctx2 = _JobCtx()
    resumed = m.action_resume_batch(ctx2, {"job_id": "old_job", "meta": {
        "action": "batch_delete_articles", "args": {"ids": [aid2]}}})
    assert resumed["ok"] and resumed["resumed_from"] == "old_job"
    assert ctx2.last_job.kind == "batch_delete_articles" and ctx2.last_job.result["deleted_count"] == 1
    assert m.action_resume_batch(_JobCtx(), {"meta": {"action": "unknown"}})["ok"] is False

    # 上传图片批量任务：进度回调与结果结构（不真实上传，打桩 _upload_image）
    old_up = m._upload_image
    try:
        m._upload_image = lambda full, max_mb=1: "https://mmbiz.qpic.cn/x.png"
        tmpp = os.path.join(m._workspace_dir(), "up_a.png")
        open(tmpp, "wb").write(b"x")
        ctx3 = _JobCtx()
        ru = m.action_upload_images(ctx3, {"paths": ["up_a.png"], "async": True})
        assert ru["ok"] and ru["async"] and ctx3.last_job.result["results"][0]["ok"] is True
        assert any(u.get("phase") == "uploading" for u in ctx3.last_job.updates)
        os.remove(tmpp)
    finally:
        m._upload_image = old_up


def test_publish_watch_job_pushes_status_events(m, monkeypatch):
    art = m._new_article({"title": "发布跟踪测试", "content": "这是一段用于发布跟踪测试的正文内容。"})
    art["publish_id"] = "pub_watch_1"
    art["status"] = "publishing"
    m._save_article(art)

    calls = []

    def fake_wx(path, **kw):
        calls.append((path, kw.get("body")))
        if path == "/cgi-bin/freepublish/get":
            return {"publish_status": 0,
                    "article_detail": {"item": [{"article_url": "https://mp.weixin.qq.com/s/abc",
                                                 "article_id": "wx_art_1"}]}}
        raise AssertionError("unexpected wx call " + str(path))

    monkeypatch.setattr(m, "_wx_call", fake_wx)
    ctx = _JobCtx()
    r = m.action_publish_watch(ctx, {"id": art["id"], "async": True, "interval_s": 1, "timeout_s": 10})
    assert r["ok"] and r["async"] and r["job_id"] == "job_test"
    job = ctx.last_job
    assert job.kind == "publish_watch" and job.resume_action == "resume_batch"
    assert job.result["ok"] is True and job.result["status"] == "published"
    assert any(u.get("phase") == "publishing" for u in job.updates)
    assert any(ev == "publish.status" and d.get("status") == "published" for ev, d in ctx.ui_events)
    assert ctx.notifications and "发布成功" in ctx.notifications[-1][1]
    saved = m._load_article(art["id"])
    assert saved["status"] == "published" and saved["article_url"].endswith("/s/abc")
    assert saved["article_id"] == "wx_art_1"


def test_multi_account_profiles_switch_and_token_cache(m, monkeypatch):
    orig = None
    if os.path.exists(m.SETTINGS_FILE):
        orig = open(m.SETTINGS_FILE, "rb").read()
    tok_orig = open(m.TOKEN_FILE, "rb").read() if os.path.exists(m.TOKEN_FILE) else None
    try:
        r1 = m.action_account_save(None, {"name": "账号甲", "appid": "wx_a", "appsecret": "sec_a", "author": "甲"})
        assert r1["ok"] and r1["saved_id"]
        id_a = r1["saved_id"]
        r2 = m.action_account_save(None, {"name": "账号乙", "appid": "wx_b", "appsecret": "sec_b", "author": "乙"})
        assert r2["ok"] and r2["saved_id"] != id_a
        id_b = r2["saved_id"]
        s = m._load_settings()
        assert s["appid"] == "wx_b" and s["appsecret"] == "sec_b" and len(s["accounts"]) == 2
        # 切换回甲
        sw = m.action_account_switch(None, {"id": id_a})
        assert sw["ok"] and sw["current"] == id_a
        s = m._load_settings()
        assert s["appid"] == "wx_a" and s["appsecret"] == "sec_a" and s["author"] == "甲"
        # 更新甲但留空 secret：保留原 secret
        up = m.action_account_save(None, {"id": id_a, "name": "账号甲改名", "appid": "wx_a2"})
        assert up["ok"]
        s = m._load_settings()
        assert s["appid"] == "wx_a2" and s["appsecret"] == "sec_a"
        # token 缓存按 appid 隔离
        state = {"n": 0}

        class _Resp:
            encoding = "utf-8"

            def __init__(self, appid):
                self.appid = appid

            def json(self):
                return {"access_token": "tok_" + self.appid, "expires_in": 7200}

        def fake_get(url, params=None, timeout=None):
            state["n"] += 1
            return _Resp(params["appid"])

        monkeypatch.setattr(m.requests, "get", fake_get)
        m._get_token(force=True)
        sw2 = m.action_account_switch(None, {"id": id_b})
        assert sw2["ok"]
        m._get_token(force=True)
        cache = json.load(open(m.TOKEN_FILE, encoding="utf-8"))
        assert set(cache["accounts"].keys()) == {"wx_a2", "wx_b"}
        n_before = state["n"]
        sw3 = m.action_account_switch(None, {"id": id_a})
        assert sw3["ok"]
        assert m._get_token() == "tok_wx_a2" and state["n"] == n_before, "命中缓存不应再请求微信"
        # 删除乙账号
        dl = m.action_account_delete(None, {"id": id_b})
        assert dl["ok"] and all(a["id"] != id_b for a in dl["accounts"])
        assert len(m._load_settings()["accounts"]) == 1
    finally:
        if orig is not None:
            open(m.SETTINGS_FILE, "wb").write(orig)
        elif os.path.exists(m.SETTINGS_FILE):
            os.remove(m.SETTINGS_FILE)
        if tok_orig is not None:
            open(m.TOKEN_FILE, "wb").write(tok_orig)
        elif os.path.exists(m.TOKEN_FILE):
            os.remove(m.TOKEN_FILE)
        m._load_settings()


def test_draft_diff_and_merge_fields(m, monkeypatch):
    art = m._new_article({"title": "本地标题", "digest": "本地摘要", "content": "# 本地正文\n\n本地内容段落。"})
    art["media_id"] = "mid_conflict_1"
    art["draft_index"] = 0
    m._save_article(art)

    def fake_wx(path, **kw):
        if path == "/cgi-bin/draft/get":
            return {"update_time": 1700000000, "news_item": [{
                "title": "后台标题", "digest": "后台摘要",
                "content": "<p>后台正文内容段落。</p>", "update_time": 1700000000}]}
        raise AssertionError("unexpected wx call " + str(path))

    monkeypatch.setattr(m, "_wx_call", fake_wx)
    monkeypatch.setattr(m.wx_import, "html_to_markdown", lambda html: "后台正文内容段落。")
    d = m.action_draft_diff(None, {"id": art["id"]})
    assert d["ok"] and d["changed"] is True
    assert d["fields"]["title"]["changed"] and d["fields"]["title"]["remote"] == "后台标题"
    assert d["fields"]["digest"]["local"] == "本地摘要"
    assert d["fields"]["content"]["changed"] and d["fields"]["content"]["remote_preview"] == "后台正文内容段落。"
    assert set(d["changed_fields"]) == {"标题", "摘要", "正文"}

    merged = m.action_draft_merge(None, {"id": art["id"], "take": {
        "title": "remote", "digest": "local", "content": "remote"}})
    assert merged["ok"] and merged["merged"] is True
    got = m._load_article(art["id"])
    assert got["title"] == "后台标题"
    assert got["digest"] == "本地摘要"
    assert got["content_md"] == "后台正文内容段落。"
    assert got["content"] == "后台正文内容段落。"
    assert any(h.get("action") == "合并后台草稿修改" for h in got.get("history") or [])
    assert merged["applied"] == {"title": "remote", "digest": "local", "content": "remote"}

    # push=true 时调用 _do_create_draft(force=True) 并带回 draft 结果
    called = {}

    def fake_draft(ctx, a, s, force_new=False, force=False):
        called.update({"force": force, "force_new": force_new, "id": a["id"]})
        return {"ok": True, "updated": True, "article": m._article_full(a)}

    monkeypatch.setattr(m, "_do_create_draft", fake_draft)
    pushed = m.action_draft_merge(None, {"id": art["id"], "take": {
        "title": "local", "digest": "remote", "content": "local"}, "push": True})
    assert pushed["ok"] and pushed.get("merged") is True and called.get("force") is True
    assert m._load_article(art["id"])["digest"] == "后台摘要"


def test_v4_ui_tokens_and_inline_ai_bridge_wiring(m):
    html = open(os.path.join(PLUGIN_DIR, "ui", "index.html"), encoding="utf-8").read()
    js = open(os.path.join(PLUGIN_DIR, "ui", "app.js"), encoding="utf-8").read()
    for token in ("btnThemeEdit", "btnInlineAi", "compToc", "compFollow", "compFooter", "btnGallery",
                  "themeModal", "inlineAiModal", "conflictModal", "accSelect", "btnAccSave",
                  "sNotifyPublish", "cfContent", "btnCfMergePush"):
        assert token in html, token
    for token in ("runJobAction", "publish.status", "whale.chat.stream", "theme_save", "theme_delete",
                  "account_save", "account_switch", "draft_diff", "draft_merge", "openConflictModal",
                  "applyInlineAi", "renderAccounts", "openThemeEditor", "readComponents"):
        assert token in js, token
    man = json.load(open(os.path.join(PLUGIN_DIR, "plugin.json"), encoding="utf-8"))
    assert man["permissions"]["ai"] is True, "编辑器内流式 AI 需要 permissions.ai=true"


# ── v4.1：P2（定时发布队列 / 多平台导出 / 数据复盘看板）──

def test_publish_queue_add_due_cancel_and_run(m, monkeypatch):
    import time as _time
    if os.path.exists(m.PUBLISH_QUEUE_FILE):
        os.remove(m.PUBLISH_QUEUE_FILE)
    a1 = m.action_save_article(None, {"title": "队列推送 A", "content": "这是一段用于定时发布队列测试的正文内容。"})
    aid1 = a1["article"]["id"]
    a2 = m.action_save_article(None, {"title": "队列推送 B", "content": "这是另一段用于取消定时发布的正文内容。"})
    aid2 = a2["article"]["id"]
    # 时间解析
    assert m._parse_schedule_time("2026-12-31 09:00") is not None
    assert m._parse_schedule_time(1700000000) == 1700000000
    assert m._parse_schedule_time("not-a-date") is None

    future = _time.strftime("%Y-%m-%d %H:%M", _time.localtime(_time.time() + 3600))
    past = _time.strftime("%Y-%m-%d %H:%M", _time.localtime(_time.time() - 3600))
    assert m.action_publish_queue_add(None, {"article_id": "missing", "publish_at": future})["ok"] is False
    assert m.action_publish_queue_add(None, {"article_id": aid1, "publish_at": "bad"})["ok"] is False
    r1 = m.action_publish_queue_add(None, {"article_id": aid1, "publish_at": past})
    assert r1["ok"] and r1["task"]["status"] == "queued" and r1["task"]["due"] is True
    qid1 = r1["task"]["id"]
    # 同一文章重复加入更新时间而不是新建任务
    again = m.action_publish_queue_add(None, {"article_id": aid1, "publish_at": future})
    assert again["ok"] and again["task"]["id"] == qid1 and len(again["tasks"]) == 1
    r2 = m.action_publish_queue_add(None, {"article_id": aid2, "publish_at": future})
    qid2 = r2["task"]["id"]
    assert len(r2["tasks"]) == 2
    # 取消 B
    c2 = m.action_publish_queue_cancel(None, {"id": qid2})
    assert c2["ok"] and c2["task"]["status"] == "cancelled"
    assert m.action_publish_queue_cancel(None, {"id": "nope"})["ok"] is False
    # 未到期不处理
    assert m.action_publish_queue_run(_JobCtx(), {"now": _time.time() - 7200})["processed"] == 0

    # 到期任务提交发布并启动跟踪（打桩 _do_publish 与跟踪启动）
    calls = []
    monkeypatch.setattr(m, "_do_publish", lambda ctx, art, s, confirm=False: (
        calls.append(art["id"]) or {"ok": True, "publish_id": "pub_queue_1"}))

    class _WatchObj:
        id = "watch_job_fake"

    monkeypatch.setattr(m, "_start_publish_watch_job", lambda ctx, aid, timeout_s=600, interval_s=5: (
        _WatchObj() if aid == aid1 else None))
    ctx = _JobCtx()
    # 队列里只有 A 到期（把 A 改回过去，B 已取消）
    items = m._queue_load()
    for it in items:
        if it["id"] == qid1:
            it["publish_at"] = _time.time() - 10
    m._queue_save(items)
    run = m.action_publish_queue_run(ctx, {})
    assert run["ok"] and run["processed"] == 1 and run["submitted"] == 1 and run["failed"] == 0
    assert run["results"][0]["ok"] and run["results"][0]["publish_id"] == "pub_queue_1"
    assert run["results"][0]["watch_job_id"] == "watch_job_fake"
    assert calls == [aid1]
    tasks = {t["id"]: t for t in run["tasks"]}
    assert tasks[qid1]["status"] == "submitted" and tasks[qid1]["attempts"] == 1
    assert tasks[qid2]["status"] == "cancelled"
    # 已提交/已取消任务不能取消
    assert m.action_publish_queue_cancel(None, {"id": qid1})["ok"] is False

    # 失败分支：文章被删除
    a3 = m.action_save_article(None, {"title": "队列推送 C", "content": "这是一段用于失败分支测试的正文内容。"})
    aid3 = a3["article"]["id"]
    r3 = m.action_publish_queue_add(None, {"article_id": aid3, "publish_at": past})
    qid3 = r3["task"]["id"]
    os.remove(m._article_path(aid3))
    run2 = m.action_publish_queue_run(ctx, {"now": _time.time() + 10})
    assert run2["failed"] >= 1
    tasks2 = {t["id"]: t for t in run2["tasks"]}
    assert tasks2[qid3]["status"] == "failed" and "文章不存在" in tasks2[qid3]["error"]
    lst = m.action_publish_queue_list(None, {})
    assert lst["ok"] and "status_labels" in lst
    if os.path.exists(m.PUBLISH_QUEUE_FILE):
        os.remove(m.PUBLISH_QUEUE_FILE)


def test_multi_platform_export_toutiao_zhihu_juejin_xiaohongshu(m):
    pl = m.action_platform_list(None, {})
    assert pl["ok"] and {p["id"] for p in pl["platforms"]} == {"toutiao", "zhihu", "juejin", "xiaohongshu"}
    art = m._new_article({
        "title": "一个特别特别长的标题用来测试多平台适配时的标题截断逻辑是否正确工作",
        "digest": "测试摘要",
        "content_md": "# 开头\n\n第一段正文内容，包含 **重点**。\n\n## 第一节\n\n第一节的详细说明内容，用于切图卡。\n\n## 第二节\n\n第二节的详细说明内容，继续切图卡。\n",
        "theme": "minimal",
    })
    m._save_article(art)
    aid = art["id"]
    td = m.action_export_platform(None, {"id": aid, "platform": "toutiao"})
    assert td["ok"] and td["kind"] == "html" and len(td["title"]) <= 30
    assert td["warnings"] and td["html" if "html" in td else "content"]
    assert "<section" in td["content"] and td["path"] and os.path.exists(td["path"])
    zh = m.action_export_platform(None, {"id": aid, "platform": "zhihu"})
    assert zh["ok"] and zh["kind"] == "markdown" and "第一段正文内容" in zh["content"]
    assert "## 第一节" in zh["content"]
    jj = m.action_export_platform(None, {"id": aid, "platform": "juejin"})
    assert jj["ok"] and jj["tags"] and "第二节" in jj["tags"]
    xhs = m.action_export_platform(None, {"id": aid, "platform": "xiaohongshu", "max_cards": 4})
    assert xhs["ok"] and xhs["kind"] == "cards" and len(xhs["title"]) <= 20
    assert xhs["cards"] and len(xhs["cards"]) <= 4
    assert xhs["images"] and all(os.path.exists(p) for p in xhs["images"])
    from PIL import Image
    w, h = Image.open(xhs["images"][0]).size
    assert (w, h) == (1080, 1440)
    assert "#" in xhs["caption"] and xhs["path"] and os.path.exists(xhs["path"])
    # 内联内容导出（不依赖已保存文章）
    inline = m.action_export_platform(None, {"platform": "zhihu", "title": "临时文章",
                                             "content": "## 小标题\n\n正文段落"})
    assert inline["ok"] and "正文段落" in inline["content"]
    # 参数校验
    assert m.action_export_platform(None, {"id": aid, "platform": "unknown"})["ok"] is False
    assert m.action_export_platform(None, {"platform": "zhihu"})["ok"] is False
    assert m.action_export_platform(None, {"id": "nope", "platform": "zhihu"})["ok"] is False


def test_metrics_summary_dashboard_and_sync(m, monkeypatch):
    a1 = m.action_save_article(None, {"title": "数据复盘一", "content": "用于数据复盘测试的第一篇文章正文。", "theme": "minimal"})
    a2 = m.action_save_article(None, {"title": "数据复盘二", "content": "用于数据复盘测试的第二篇文章正文。", "theme": "warm"})
    id1, id2 = a1["article"]["id"], a2["article"]["id"]
    art1 = m._load_article(id1)
    art1["theme"] = "minimal"
    art1["published_at"] = "2026-12-28 10:00"  # 周一 10 点
    m._save_article(art1)
    art2 = m._load_article(id2)
    art2["theme"] = "warm"
    art2["published_at"] = "2026-12-29 21:00"  # 周二 21 点
    m._save_article(art2)
    r = m.action_record_metrics(None, {"id": id1, "reads": 1000, "likes": 50, "wow": 10, "shares": 5})
    assert r["ok"] and r["metrics"]["reads"] == 1000
    assert m.action_record_metrics(None, {"id": id1})["ok"] is False
    assert m.action_record_metrics(None, {"id": id1, "reads": "abc"})["ok"] is False
    assert m.action_record_metrics(None, {"id": "nope", "reads": 1})["ok"] is False
    r2 = m.action_record_metrics(None, {"id": id2, "reads": 400, "likes": 20, "wow": 2, "shares": 1})
    assert r2["ok"]

    s = m.action_metrics_summary(None, {})
    assert s["ok"] and s["count"] >= 2
    assert s["totals"]["reads"] >= 1400 and s["totals"]["likes"] >= 70
    ids = [it["id"] for it in s["top_articles"]]
    assert ids.index(id1) < ids.index(id2)
    themes = {t["theme"]: t for t in s["themes"]}
    assert themes["minimal"]["count"] >= 1 and themes["minimal"]["avg_reads"] >= 1000
    pt = s["publish_time"]
    assert pt["best_weekday"] and pt["best_weekday"]["name"] in ("周一", "周二")
    assert pt["best_hour"] is not None

    # 同步公众号数据：按标题匹配并写入 metrics
    def fake_wx(path, **kw):
        assert path == "/datacube/getarticlesummary"
        assert kw["body"]["begin_date"] and kw["body"]["end_date"]
        return {"list": [
            {"title": "数据复盘一", "int_page_read_count": 2222, "like_count": 88,
             "wow_count": 33, "share_count": 11, "ref_date": "2026-12-28"},
            {"title": "未匹配标题", "int_page_read_count": 1},
        ]}

    monkeypatch.setattr(m, "_wx_call", fake_wx)
    sy = m.action_metrics_sync(_JobCtx(), {"days": 7})
    assert sy["ok"] and sy["fetched"] == 2 and id1 in sy["updated"]
    assert "未匹配标题" in sy["unmatched_titles"]
    got = m._load_article(id1)
    assert got["metrics"]["reads"] == 2222 and got["metrics"]["likes"] == 88
    assert got["metrics"]["source"] == "datacube"
    # 按天过滤：很旧的记录不纳入
    art1 = m._load_article(id1)
    art1["metrics"]["recorded_at"] = "2020-01-01 00:00:00"
    m._save_article(art1)
    s7 = m.action_metrics_summary(None, {"days": 7})
    assert all(it["id"] != id1 for it in s7["records"])


def test_p2_manifest_trigger_and_ui_tokens(m):
    html = open(os.path.join(PLUGIN_DIR, "ui", "index.html"), encoding="utf-8").read()
    js = open(os.path.join(PLUGIN_DIR, "ui", "app.js"), encoding="utf-8").read()
    for token in ("btnQueue", "queueModal", "btnPlatform", "platformModal", "platformSelect",
                  "platformPreview", "btnMetrics", "metricsModal", "metricsSummary", "mReads"):
        assert token in html, token
    for token in ("publish_queue_add", "publish_queue_list", "publish_queue_cancel",
                  "export_platform", "platform_list", "metrics_summary", "metrics_sync",
                  "record_metrics", "runPlatformExport", "loadMetricsSummary"):
        assert token in js, token
    man = json.load(open(os.path.join(PLUGIN_DIR, "plugin.json"), encoding="utf-8"))
    assert man["version"] == "4.1.0"
    trig = [t for t in man["triggers"] if t.get("type") == "schedule" and t.get("id") == "queue_tick"]
    assert trig and trig[0]["cron"] == "* * * * *" and trig[0]["action"] == "publish_queue_run"
    # 宿主调度器能解析该 cron
    import shared
    assert shared.cron_match("* * * * *", __import__("datetime").datetime(2026, 12, 31, 9, 0))
