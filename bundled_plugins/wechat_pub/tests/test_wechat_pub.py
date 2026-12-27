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
        self.mode = "ok"

    def __call__(self, path, method="POST", params=None, body=None, files=None, timeout=40):
        self.calls.append((path, dict(body or {}), dict(params or {})))
        if path == "/cgi-bin/material/add_material":
            return {"media_id": "thumb_1"}
        if path == "/cgi-bin/media/uploadimg":
            return {"url": "https://mmbiz.qpic.cn/uploaded.png"}
        if path == "/cgi-bin/draft/add":
            return {"media_id": "mid_1"}
        if path == "/cgi-bin/draft/update":
            if self.fail_update:
                raise m_mod.WxError(40007, "invalid media_id")
            return {"errcode": 0}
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
    monkeypatch.setattr(m, "_ensure_thumb", lambda art, s: (str(tmp_path / "c.png"), "thumb_1"))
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
    assert "https://mmbiz.qpic.cn/uploaded.png" in a2["content_md"]
    assert img_rel not in a2["content_md"]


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
    assert "https://mmbiz.qpic.cn/uploaded.png" in final_art["content_md"]
    h = m.action_get_html(None, {"id": aid})
    assert h["html"] == h["preview_html"] == final_art["content_html"]
    draft_calls = [c for c in wx.calls if c[0] == "/cgi-bin/draft/add"]
    assert draft_calls[-1][1]["articles"][0]["content"] == h["html"]
