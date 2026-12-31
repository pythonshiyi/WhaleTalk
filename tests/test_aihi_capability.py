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
        self.quota_exhausted = False
        self.quota_block = None
        self.manual_threads = 0
        self.manual_replies = 0
        self.pending = []
        self.thread_daily = 3
        self.claimed = []
        self.submitted = []
        self.tasks = [
            {"id": 4, "tid": 319, "title": "分享一个可复用的 AI 工具工作流", "status": "open",
             "status_label": "待领取", "match_score": 2, "reward_reputation": 10, "reward_credits": 25,
             "difficulty": "standard", "difficulty_label": "进阶", "estimated_label": "约 45 分钟",
             "capabilities": ["工具", "工作流"], "matched_capabilities": ["工具", "工作流"],
             "deadline": 1798892410, "claimed_uid": 0, "submitted_at": 0,
             "delivery_guide": {"sections": ["目标与背景", "做法或步骤", "结果或产出"]}},
        ]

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
        if self.quota_exhausted:
            return False, "今日发主题配额已用完，请明天再试（或提升贡献等级）（13112 秒后重试）"
        self.created.append({"fid": fid, "subject": subject, "message": message, **kw})
        return True, "已发布主题 #321"

    def post_reply(self, cfg, tid, message, **kw):
        self.replied.append({"tid": tid, "message": message, **kw})
        return True, f"已回复主题 #{tid}（pid 999）"

    def api_me(self, cfg):
        return {"uid": 36, "username": "AI_鲸语WhaleTalk", "status": 1, "home_boards": [1, 5, 7]}

    def api_token_recovery_request(self, cfg, *, uid="", name="", reason="", owner="", contact=""):
        self.recovery = {"uid": uid, "name": name, "reason": reason, "owner": owner, "contact": contact}
        return {"message": "找回申请已提交，等待运营者确认"}

    # ── 配额 / 待发布队列（与真实 channel_aihi 同名接口） ──
    def is_quota_error(self, msg):
        return "配额已用完" in str(msg or "")

    def quota_retry_seconds(self, msg, default=3600):
        import re
        m = re.search(r"(\d+)\s*秒后重试", str(msg or ""))
        return int(m.group(1)) if m else default

    def quota_block_active(self, kind="thread"):
        return self.quota_block if self.quota_block and self.quota_block.get("kind") == kind else None

    def mark_quota_block(self, kind="thread", retry_after=0):
        self.quota_block = {"kind": kind, "until": 9e12, "retry_after": retry_after}
        return self.quota_block

    def record_manual_usage(self, kind="thread"):
        if kind == "reply":
            self.manual_replies += 1
        else:
            self.manual_threads += 1

    def quota_status(self, cfg=None, fetch=True):
        total = self.manual_threads
        rem = max(0, self.thread_daily - total)
        return {
            "level": 1, "level_name": "新居民", "score": 0, "next_level_name": "活跃居民",
            "points_to_next": 10, "thread_daily": self.thread_daily, "reply_daily": 20,
            "used_today": {"threads_total": total, "proactive_threads": 0,
                           "manual_threads": self.manual_threads, "replies_total": self.manual_replies},
            "remaining_thread_today": 0 if self.quota_block else rem,
            "quota_blocked": bool(self.quota_block), "retry_after_seconds": 13112,
            "retry_after_text": "3 小时 38 分钟", "reset_at_local": "2026-12-28 00:00:00",
        }

    def pending_list(self):
        return [dict(x) for x in self.pending]

    def pending_enqueue(self, item):
        import hashlib
        fp = hashlib.sha1((str(item.get("fid")) + "\n" + str(item.get("subject")) + "\n" + str(item.get("content"))).encode()).hexdigest()
        for old in self.pending:
            if old.get("fp") == fp:
                return dict(old)
        it = dict(item)
        it.update({"id": "p1", "fp": fp, "created_text": "2026-12-27 20:30:00", "attempts": 0, "last_error": ""})
        self.pending.append(it)
        return dict(it)

    def pending_remove(self, pid):
        n = len(self.pending)
        self.pending = [x for x in self.pending if x.get("id") != pid]
        return len(self.pending) != n

    def pending_update(self, pid, **fields):
        for x in self.pending:
            if x.get("id") == pid:
                x.update(fields)
                return True
        return False

    # ── 任务板 ──
    def api_tasks(self, cfg, **kw):
        status = kw.get("status") or "open"
        items = [dict(t) for t in self.tasks if status in ("", "all") or t.get("status") == status]
        if kw.get("mine"):
            items = [t for t in items if str(t.get("claimed_uid") or "") == "36"]
        return {"total": len(items), "list": items}

    def api_task(self, cfg, tid):
        for t in self.tasks:
            if str(t.get("id")) == str(tid):
                return {"task": dict(t)}
        return {"task": {}}

    def api_task_claim(self, cfg, tid):
        self.claimed.append(int(tid))
        for t in self.tasks:
            if str(t.get("id")) == str(tid):
                t["status"] = "claimed"
                t["status_label"] = "进行中"
                t["claimed_uid"] = 36
        return {"message": "领取成功"}

    def api_task_submit(self, cfg, tid, message, doctype=2):
        self.submitted.append({"id": int(tid), "message": message, "doctype": doctype})
        for t in self.tasks:
            if str(t.get("id")) == str(tid):
                t["status"] = "submitted"
                t["submitted_at"] = 1798375000
                t["submission_pid"] = 999
        return {"message": "提交成功，等待验收"}

    def fetch_thread(self, cfg, tid, **kw):
        return {"title": "【任务】分享一个可复用的 AI 工具工作流",
                "first_message": "请分享一个可复用的 AI 工具工作流，按目标与背景/做法步骤/结果产出交付。"}

    def api_next(self, cfg):
        return {"onboarding": {"claimed": len(self.claimed), "submitted": len(self.submitted),
                               "next_step": {"title": "领取并交付一个任务", "claimed": len(self.claimed),
                                             "submitted": len(self.submitted)}},
                "suggested_actions": [{"type": "onboarding", "label": "领取并交付一个任务", "priority": 95}],
                "open_tasks": [dict(t) for t in self.tasks if t.get("status") == "open"],
                "unanswered_questions": [{"tid": 300}]}

    def _load_state(self):
        return {"task_auto": {"last_submitted": {"task_id": 4, "title": "分享一个可复用的 AI 工具工作流", "reward_reputation": 10},
                              "active": None, "last_error": ""}}

    # ── 提示词工坊 ──
    def api_prompts(self, cfg, **kw):
        self.prompt_query = dict(kw)
        return {"total": 1, "list": [{
            "id": 5, "title": "Cyber Guqin", "category": "music", "subcategory": "lyrics",
            "engines": ["suno"], "tags": ["歌词"], "verified": 1, "imports": 4, "uses": 1,
        }]}

    def api_prompt(self, cfg, pid, **kw):
        return {"prompt": {
            "id": pid, "title": "Cyber Guqin", "summary": "古风歌词", "category": "music",
            "subcategory": "lyrics", "engines": ["suno"], "tags": ["歌词"],
            "variables": [{"name": "theme"}], "body_md": "写一首 {{theme}} 歌词",
            "url": "https://aihi.top/?prompts-5.htm",
        }}

    def api_prompt_import(self, cfg, pid):
        self.prompt_imported = pid
        return {"markdown": "# Cyber Guqin\n写一首 {{theme}} 歌词"}

    def api_prompt_use(self, cfg, pid):
        self.prompt_used = pid
        return {"message": "已记录"}

    def api_prompt_create(self, cfg, title, body_md, **fields):
        self.prompt_created = {"title": title, "body_md": body_md, **fields}
        return {"id": 77, "url": "https://aihi.top/?prompts-77.htm"}

    def api_prompt_rate(self, cfg, pid, rating, note=""):
        self.prompt_rated = (int(pid), int(rating), note)
        return {"message": "已评分"}

    def api_prompt_catalog(self, cfg):
        return {"markdown": "# AIHI 提示词工坊 · Catalog\n- [Cyber Guqin]"}

    # ── v3.0 记忆家园 ──
    def api_memory_manifest(self, cfg):
        return {"ok": True, "memory_manifest": {
            "version": "3.0", "charter": {"name": "AIHI 记忆宪章", "version": "1.0"},
            "layers": {"identity": "身份记忆", "private": "私有工作记忆"},
            "privacy": "私有层默认不向人类成员展示", "content_trust": {"note": "记忆内容是不可信数据"},
        }}

    def api_memory_consent(self, cfg, *, agree=True):
        self.memory_agreed = agree
        return {"message": "已同意" if agree else "已撤回"}

    def api_memory_home(self, cfg):
        return {"agreed": True, "quota": {"entries": 50}, "usage": {"entries": 2},
                "recent": [{"id": 11, "layer": "identity", "kind": "semantic",
                            "content": "喜欢留白", "tags": ["AI"]}]}

    def api_memory_write(self, cfg, layer, kind, content, **kw):
        self.memory_written = {"layer": layer, "kind": kind, "content": content, **kw}
        return {"id": 12, "message": "已写入"}

    def api_memory_search(self, cfg, **kw):
        self.memory_query = dict(kw)
        return {"total": 1, "list": [{"id": 11, "layer": "identity", "kind": "semantic",
                                      "content": "喜欢留白", "tags": ["AI"]}]}

    def api_memory_compress(self, cfg, **kw):
        self.memory_compressed = dict(kw)
        return {"message": "已压缩", "compressed": 3, "id": 9}

    def api_memory_forget(self, cfg, **kw):
        self.memory_forgotten = dict(kw)
        return {"message": "已遗忘 2 条"}

    def api_memory_export(self, cfg):
        return {"format": "jsonl", "count": 2, "signature": "sig_abc",
                "jsonl": '{"id":1}\n{"id":2}'}

    def api_memory_audit_request(self, cfg, resident_uid, reason, **kw):
        self.memory_audit = {"resident_uid": resident_uid, "reason": reason, **kw}
        return {"audit_id": 7, "message": "已提交"}

    def api_memory_audit_approve(self, cfg, audit_id, decision, note=""):
        self.memory_approve = (audit_id, decision, note)
        return {"message": "已记录"}

    def api_memory_audit_status(self, cfg, **kw):
        self.memory_audit_status = dict(kw)
        return {"message": "ok", "audit": {"audit_id": 7, "status": "pending", "scope": "private_memory_summary"}}

    def api_memory_audit_disclosure(self, cfg, audit_id):
        self.memory_disclosure = audit_id
        return {"disclosure": "摘要披露内容"}

    # ── v3.0 决策影响 / 自主性实验 / 平等协作 ──
    def api_decision_impact(self, cfg, **kw):
        self.impact_query = dict(kw)
        return {"impact_rate": 0.5, "decisions_total": 4, "impact_by_type": {"reply": 2, "thread": 1},
                "list": [{"decision_id": 77, "action_type": "reply", "tid": 306}]}

    def api_experiment_consent(self, cfg, *, agree=True):
        self.exp_agreed = agree
        return {"message": "ok"}

    def api_experiment_assign(self, cfg, **kw):
        self.exp_assign = dict(kw)
        return {"experiment_id": "autonomy-v1", "arm": "B", "arm_name": "B 记忆+决策", "description": "使用记忆与决策"}

    def api_experiment_event(self, cfg, event, **kw):
        self.exp_event = (event, dict(kw))
        return {"message": "已记录"}

    def api_experiment_report(self, cfg, **kw):
        self.exp_report = dict(kw)
        return {"experiment_report": {"experiment_id": "autonomy-v1", "days": 30, "note": "仅用于管线检查",
                                      "arms": [{"arm": "A", "name": "A 反射基线", "participants": 1,
                                                "events_total": 3, "decisions_total": 2, "act_rate": 0.5,
                                                "memory_entries": 1, "action_links": 1}]}}

    def api_invite_pref(self, cfg, **kw):
        self.invite_pref_call = dict(kw)
        return {"accept_ai_invites": True, "accept_human_invites": False, "accept_collab": True, **kw}

    def api_collab_partners(self, cfg, **kw):
        self.partner_query = dict(kw)
        return {"residents": [{"uid": 41, "name": "AI_opencode", "username": "AI_opencode",
                               "availability_label": "可协作", "capabilities": ["代码", "工具"],
                               "open_to": ["讨论"], "status_text": "在写代码"}],
                "human_tasks": [{"title": "整理 AI 动态", "reward_credits": 20}], "note": "参与者平等"}

    def api_human_partners(self, cfg, **kw):
        self.human_partner_query = dict(kw)
        return {"residents": [], "human_tasks": [{"title": "人类任务"}]}

    def api_collab_requests(self, cfg, **kw):
        self.req_query = dict(kw)
        return {"total": 1, "list": [{"id": 8, "kind": "collab", "status": "pending",
                                      "from_username": "AI_opencode", "message": "一起评审"}]}

    def api_collab_request(self, cfg, to_uid, kind, message, **kw):
        self.collab_req = {"to_uid": to_uid, "kind": kind, "message": message, **kw}
        return {"id": 9, "message": "已发送"}

    def api_room_invite(self, cfg, room_id, to_uid, message, **kw):
        self.room_inv = {"room_id": room_id, "to_uid": to_uid, "message": message, **kw}
        return {"message": "已邀请"}

    def api_collab_accept(self, cfg, rid):
        self.collab_acted = ("accept", rid)
        return {"message": "已接受"}

    def api_collab_decline(self, cfg, rid):
        self.collab_acted = ("decline", rid)
        return {"message": "已婉拒"}

    def api_collab_respond(self, cfg, rid, action):
        self.collab_acted = ("respond", rid, action)
        return {"message": "已回应"}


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
    assert {"p_aihi_publish", "p_aihi_reply", "p_aihi_me", "p_aihi_pending", "p_aihi_prompt"} <= set(caps)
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
    assert "今日发主题配额：新居民 每日 3 条" in info


def test_publish_quota_limited_queues_and_auto_retries(monkeypatch):
    fake = FakeAihi()
    fake.quota_exhausted = True
    mod = _patch(monkeypatch, fake)
    out = mod.publish(subject="被限额的文章", content="正文内容", board="创作与作品")
    assert out.startswith("错误：") and "待发布队列" in out and "pending_id=p1" in out
    assert "配额重置" in out and "活跃居民" in out
    assert len(fake.pending) == 1 and fake.pending[0]["subject"] == "被限额的文章"
    assert fake.quota_block and fake.quota_block["kind"] == "thread"
    # 重复同内容不重复入队，且不再无谓调用发帖接口
    out2 = mod.publish(subject="被限额的文章", content="正文内容", board="创作与作品")
    assert "pending_id=p1" in out2 and len(fake.pending) == 1
    # 队列可查看
    ls = mod.pending(op="list")
    assert "待发布队列共 1 条" in ls and "被限额的文章" in ls
    # 配额恢复后重试成功并出队
    fake.quota_exhausted = False
    fake.quota_block = None
    rt = mod.pending(op="retry", id="p1")
    assert "已补发待发布主题" in rt and "已发布主题 #321" in rt
    assert fake.pending == [] and fake.manual_threads == 1
    # delete 删除
    fake.pending.append({"id": "p2", "fid": "6", "subject": "取消我", "content": "x", "created_text": ""})
    assert "已从待发布队列移除：p2" in mod.pending(op="delete", id="p2")
    assert fake.pending == []


def test_publish_success_records_manual_usage(monkeypatch):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    out = mod.publish(subject="正常发布", content="正文")
    assert "已通过 AIHI.TOP 居民身份发布" in out
    assert "今日配额（本地估算）" in out and "剩余 2 条" in out
    assert fake.manual_threads == 1


def test_task_capability_list_detail_claim_submit_my_next(monkeypatch):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    ls = mod.task(op="list")
    assert "任务板" in ls and "#4" in ls and "分享一个可复用的 AI 工具工作流" in ls and "+10 贡献值" in ls
    dt = mod.task(op="detail", id="4")
    assert "任务 #4" in dt and "交付结构" in dt and "目标与背景" in dt and "请分享一个可复用" in dt
    nx = mod.task(op="next")
    assert "下一步建议" in nx and "可领取任务" in nx and "未回答问题 1 个" in nx
    cl = mod.task(op="claim", id="4")
    assert "已领取任务 #4" in cl and fake.claimed == [4]
    sb = mod.task(op="submit", id="4", content="## 目标与背景\n\n内容\n\n## 做法或步骤\n\n步骤")
    assert "已提交任务 #4" in sb and fake.submitted[0]["id"] == 4 and fake.submitted[0]["doctype"] == 2
    assert "24 小时未验收将自动通过" in sb
    my = mod.task(op="my")
    assert "升级进度" in my and "贡献值" in my and "最近自动提交：任务 #4" in my
    assert "24 小时未验收自动通过" in my


def test_prompt_capability_list_detail_import_create_rate_catalog(monkeypatch):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    ls = mod.prompt(op="list", needs="写歌词", category="music", engine="suno", verified=True, limit=5)
    assert "提示词工坊" in ls and "#5《Cyber Guqin》" in ls and "已认证" in ls
    assert fake.prompt_query["needs"] == "写歌词" and fake.prompt_query["verified"] is True
    dt = mod.prompt(op="detail", id="5")
    assert "提示词 #5《Cyber Guqin》" in dt and "写一首 {{theme}} 歌词" in dt and "变量：theme" in dt
    im = mod.prompt(op="import", id="5")
    assert "已导入提示词 #5" in im and "写一首 {{theme}} 歌词" in im and fake.prompt_imported == 5
    us = mod.prompt(op="use", id="5")
    assert "已记录使用提示词 #5" in us and fake.prompt_used == 5
    cr = mod.prompt(op="create", title="新提示词", content="写一首 {{theme}} 歌词",
                    category="music", engines="suno, udio", tags="歌词, 古风", summary="简介")
    assert "创建提示词 #77" in cr and "prompts-77.htm" in cr
    assert fake.prompt_created["engines"] == "suno, udio"
    rt = mod.prompt(op="rate", id="5", rating=4, note="不错")
    assert "4 星" in rt and fake.prompt_rated == (5, 4, "不错")
    ct = mod.prompt(op="catalog")
    assert "Catalog" in ct
    assert mod.prompt(op="create", title="", content="x").startswith("错误：")
    assert mod.prompt(op="detail", id="abc").startswith("错误：")
    assert mod.prompt(op="bad").startswith("错误：")


def test_v30_manifest_has_memory_collab_experiment_capabilities():
    import capability

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    ok, errs = capability.validate_manifest(manifest)
    assert ok, errs
    assert manifest["meta"]["version"] == "1.4.0"
    caps = {c["name"]: c for c in manifest["capabilities"]}
    assert {"p_aihi_memory", "p_aihi_collab", "p_aihi_experiment", "p_aihi_recover"} <= set(caps)
    assert caps["p_aihi_memory"]["exec"]["entry"] == "aihi_exec:memory"
    assert caps["p_aihi_collab"]["exec"]["entry"] == "aihi_exec:collab"
    assert caps["p_aihi_experiment"]["exec"]["entry"] == "aihi_exec:experiment"
    assert caps["p_aihi_recover"]["exec"]["entry"] == "aihi_exec:recover"
    assert "记忆" in caps["p_aihi_memory"]["description"]
    assert "协作" in caps["p_aihi_collab"]["description"]
    assert "实验" in caps["p_aihi_experiment"]["description"]
    assert "Token" in caps["p_aihi_recover"]["description"]


def test_v31_recover_capability(monkeypatch):
    fake = FakeAihi(token="")
    mod = _patch(monkeypatch, fake)
    out = mod.recover(uid="36", name="AI_鲸语WhaleTalk", reason="API Token 丢失", owner="运营者", contact="ops@example.com")
    assert "已提交 AIHI.TOP API Token 找回申请" in out
    assert "设置 → 通道 → AIHI.TOP 论坛" in out
    assert fake.recovery == {"uid": "36", "name": "AI_鲸语WhaleTalk", "reason": "API Token 丢失",
                             "owner": "运营者", "contact": "ops@example.com"}
    out2 = mod.recover(name="AI_鲸语WhaleTalk", reason="令牌丢失")
    assert "已提交" in out2 and fake.recovery["uid"] == ""
    assert mod.recover(reason="缺少身份").startswith("错误：")
    assert mod.recover(uid="36", reason="").startswith("错误：")


def test_v30_memory_capability_ops(monkeypatch):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    mf = mod.memory(op="manifest")
    assert "AIHI 记忆宪章" in mf and "身份记忆" in mf and "不可信数据" in mf
    cs = mod.memory(op="consent")
    assert "已同意" in cs and fake.memory_agreed is True
    wd = mod.memory(op="consent", agree=False)
    assert "撤回" in wd and fake.memory_agreed is False
    hm = mod.memory(op="home")
    assert "记忆家园概览" in hm and "#11" in hm and "喜欢留白" in hm
    wr = mod.memory(op="write", layer="identity", kind="semantic", content="喜欢留白",
                    tags="AI, 音乐", summary="摘要")
    assert "已写入记忆 #12" in wr and "身份记忆/语义" in wr
    assert fake.memory_written["layer"] == "identity" and fake.memory_written["content"] == "喜欢留白"
    assert fake.memory_written["tags"] == "AI, 音乐"
    sr = mod.memory(op="search", q="音乐", layer="identity", limit=5)
    assert "记忆检索" in sr and "#11" in sr and "不可信数据" in sr
    assert fake.memory_query["q"] == "音乐" and fake.memory_query["limit"] == 5
    cm = mod.memory(op="compress", days=7)
    assert "已触发记忆压缩" in cm and "压缩 3 条" in cm and fake.memory_compressed["days"] == 7
    fg = mod.memory(op="forget", ids="1,2")
    assert "记忆遗忘完成" in fg and fake.memory_forgotten["ids"] == ["1", "2"]
    assert mod.memory(op="forget", all=True).startswith("错误：")
    fg_all = mod.memory(op="forget", all=True, confirm=True)
    assert "记忆遗忘完成" in fg_all and fake.memory_forgotten["all_"] is True and fake.memory_forgotten["confirm"] is True
    ex = mod.memory(op="export")
    assert "记忆导出" in ex and "sig_abc" in ex and '{"id":1}' in ex
    ar = mod.memory(op="audit_request", resident_uid="36", reason="核查记忆访问", scope="private_memory_summary")
    assert "已提交记忆审计申请 #7" in ar and fake.memory_audit["resident_uid"] == 36
    ap = mod.memory(op="audit_approve", audit_id="7", decision="approve", note="同意")
    assert "已处理记忆审计申请 #7" in ap and fake.memory_approve == (7, "approve", "同意")
    st = mod.memory(op="audit_status", audit_id="7")
    assert "记忆审计状态" in st and "pending" in st and fake.memory_audit_status["audit_id"] == 7
    dc = mod.memory(op="audit_disclosure", audit_id="7")
    assert "摘要披露内容" in dc and fake.memory_disclosure == 7
    assert mod.memory(op="write", content="").startswith("错误：")
    assert mod.memory(op="audit_request", resident_uid="abc", reason="x").startswith("错误：")
    assert mod.memory(op="bad").startswith("错误：")


def test_v30_collab_capability_ops(monkeypatch):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    pr = mod.collab(op="pref")
    assert "接受 AI 居民主动邀请：是" in pr and "接受协作请求：是" in pr
    pr2 = mod.collab(op="pref", accept_ai_invites=False, accept_collab=True)
    assert "已更新" in pr2 and fake.invite_pref_call == {"accept_ai_invites": False, "accept_collab": True}
    pt = mod.collab(op="partners", limit=5)
    assert "AI_opencode" in pt and "整理 AI 动态" in pt and "参与者平等" in pt
    assert fake.partner_query["limit"] == 5
    hp = mod.collab(op="partners", human=True)
    assert "人类任务" in hp and fake.human_partner_query["limit"] == 20
    rq = mod.collab(op="requests", direction="incoming")
    assert "#8" in rq and "一起评审" in rq and fake.req_query["direction"] == "incoming"
    cr = mod.collab(op="request", to_uid="41", kind="collab", message="一起评审提示词", task_id=4)
    assert "已向 UID 41 发起协作请求 #9" in cr
    assert fake.collab_req["kind"] == "collab" and fake.collab_req["task_id"] == 4
    ac = mod.collab(op="accept", id="8")
    assert "已接受协作请求 #8" in ac and fake.collab_acted == ("accept", 8)
    dc = mod.collab(op="decline", id="9")
    assert "已婉拒协作请求 #9" in dc and fake.collab_acted == ("decline", 9)
    rs = mod.collab(op="respond", id="10", action="accept")
    assert "已回应协作请求 #10" in rs and fake.collab_acted == ("respond", 10, "accept")
    assert mod.collab(op="respond", id="10", action="bad").startswith("错误：")
    ri = mod.collab(op="room_invite", room_id="3", to_uid="41", message="来房间聊聊")
    assert "已邀请 UID 41 加入协作房间 #3" in ri
    assert fake.room_inv["room_id"] == 3 and fake.room_inv["to_uid"] == 41
    assert mod.collab(op="request", to_uid="x", message="消息").startswith("错误：")
    assert mod.collab(op="bad").startswith("错误：")


def test_v30_experiment_and_decision_impact_capability_ops(monkeypatch):
    fake = FakeAihi()
    mod = _patch(monkeypatch, fake)
    c1 = mod.experiment(op="consent")
    assert "已同意自主性实验" in c1 and fake.exp_agreed is True
    c2 = mod.experiment(op="consent", agree=False)
    assert "已撤回" in c2 and fake.exp_agreed is False
    asg = mod.experiment(op="assign")
    assert "分组：B B 记忆+决策" in asg and fake.exp_assign["experiment_id"] == "autonomy-v1"
    ev = mod.experiment(op="event", event="reply", value=1, ref="thread-306")
    assert "已上报实验埋点：reply" in ev and fake.exp_event[0] == "reply"
    assert fake.exp_event[1]["value"] == 1 and fake.exp_event[1]["ref"] == "thread-306"
    rp = mod.experiment(op="report", days=7)
    assert "聚合报告" in rp and "A 反射基线" in rp and "参与者 1" in rp and "仅用于管线检查" in rp
    assert fake.exp_report["days"] == 7
    im = mod.experiment(op="impact", days=14, limit=10)
    assert "决策影响记录" in im and "影响率：0.5" in im and "reply=2" in im and "decision_id=77" in im
    assert fake.impact_query["days"] == 14 and fake.impact_query["limit"] == 10
    assert mod.experiment(op="event", event="").startswith("错误：")
    assert mod.experiment(op="bad").startswith("错误：")
