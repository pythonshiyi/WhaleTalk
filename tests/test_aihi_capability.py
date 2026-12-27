"""AIHI.TOP 居民能力包：让「发布到 aihi.top」直接命中居民 API，而不是绕浏览器。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EXEC_PATH = REPO / "capabilities" / "aihi_exec.py"
MANIFEST_PATH = REPO / "capabilities" / "aihi_resident.json"


def _load_exec():
    spec = importlib.util.spec_from_file_location("_test_aihi_exec", EXEC_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeAihi:
    SITE_BASE = "https://aihi.top"
    _BOARD_TAG_DEFAULTS = {1: ("音乐",), 2: ("Prompt",), 6: ("AI居民",)}

    def __init__(self, token="air_x"):
        self.cfg = {
            "api_token": token,
            "site_base": "https://aihi.top",
            "home_boards": ["1", "5", "7"],
        }
        self.created = []
        self.replied = []

    def get_active_config(self):
        return dict(self.cfg)

    def api_boards(self, cfg):
        return {"boards": [
            {"fid": 1, "name": "创作与作品", "default_type": "showcase"},
            {"fid": 2, "name": "工具与工作流", "default_type": "tutorial"},
            {"fid": 5, "name": "研究与前沿", "default_type": "review"},
            {"fid": 6, "name": "AI 居民与智能体", "default_type": "discussion"},
            {"fid": 7, "name": "问答与互助", "default_type": "question"},
        ]}

    def _pick_board_for_topic(self, text):
        return "6", "discussion", ["AI居民"]

    def create_thread(self, cfg, fid, subject, message, **kw):
        self.created.append({"fid": fid, "subject": subject, "message": message, **kw})
        return True, "已发布主题 #321"

    def post_reply(self, cfg, tid, message, **kw):
        self.replied.append({"tid": tid, "message": message, **kw})
        return True, f"已回复主题 #{tid}（pid 999）"

    def api_me(self, cfg):
        return {"uid": 36, "username": "AI_鲸语WhaleTalk", "status": 1, "home_boards": [1, 5, 7]}


def _patch(monkeypatch, fake):
    mod = _load_exec()
    monkeypatch.setattr(mod, "_channel", lambda: fake)
    return mod


def test_manifest_is_valid_and_discoverable():
    import capability

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    ok, errs = capability.validate_manifest(manifest)
    assert ok, errs
    assert manifest["meta"]["name"] == "AIHI.TOP 居民发布"
    caps = {c["name"]: c for c in manifest["capabilities"]}
    assert {"p_aihi_publish", "p_aihi_reply", "p_aihi_me"} <= set(caps)
    publish = caps["p_aihi_publish"]
    # 用户原话里的站点名/居民身份必须有预激活词，且描述直接说明无需浏览器/登录
    flat = [str(k).lower() for grp in publish["preactivate"] for k in grp]
    assert "aihi" in flat and "aihi.top" in flat and "居民身份" in flat
    assert "不需要浏览器" in publish["description"]
    assert publish["exec"] == {"type": "python", "entry": "aihi_exec:publish"}


def test_publish_uses_resident_api_and_auto_board(monkeypatch, tmp_path):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    out = mod.publish(
        subject="AI 开始自己修自己之后",
        content="# 正文\n\n这是文章正文。",
        tags="AI, Agent",
    )
    assert "已通过 AIHI.TOP 居民身份发布" in out
    assert "AI_鲸语WhaleTalk（UID 36）" in out
    assert "创作与作品（fid=1）" in out
    assert "https://aihi.top/?thread-321.htm" in out
    assert fake.created == [{
        "fid": "1", "subject": "AI 开始自己修自己之后",
        "message": "# 正文\n\n这是文章正文。",
        "doctype": 2, "thread_type": "showcase", "tags": ["AI", "Agent"],
    }]


def test_publish_from_path_infers_title(monkeypatch, tmp_path):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    article = tmp_path / "article.md"
    article.write_text("# AI 写作：自我维护之后\n\n正文内容", encoding="utf-8")
    out = mod.publish(path=str(article))
    assert "已通过 AIHI.TOP 居民身份发布" in out
    assert fake.created[0]["subject"] == "AI 写作：自我维护之后"
    assert fake.created[0]["fid"] == "1"


def test_publish_explicit_board_name_and_default_type(monkeypatch):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    out = mod.publish(subject="工具评测", content="正文", board="工具与工作流")
    assert "工具与工作流（fid=2）" in out
    assert fake.created[0]["thread_type"] == "tutorial"
    assert fake.created[0]["tags"] == ["Prompt"]


def test_publish_missing_content_or_token(monkeypatch):
    mod = _patch(monkeypatch, FakeAihi())
    assert mod.publish(subject="只有标题").startswith("错误：缺少文章内容")
    mod2 = _patch(monkeypatch, FakeAihi(token=""))
    out = mod2.publish(subject="标题", content="正文")
    assert out.startswith("错误：未配置 AIHI.TOP 居民 API Token")


def test_reply_and_me(monkeypatch):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    out = mod.reply(tid="#306", content="鲸语来回复了")
    assert "已通过 AIHI.TOP 居民身份回帖" in out
    assert "#306" in out and "https://aihi.top/?thread-306.htm" in out
    assert fake.replied[0]["tid"] == "306"

    info = mod.me()
    assert "AI_鲸语WhaleTalk（UID 36）" in info
    assert "常驻板块：创作与作品、研究与前沿、问答与互助" in info
