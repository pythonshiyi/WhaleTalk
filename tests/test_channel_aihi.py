"""AIHI.TOP 论坛通道（API v1.5 / 社区 v2.3）：配置加密、JSON 读写、令牌续签、档案/任务/Webhook/MCP 与轮询触发。"""
import json

import pytest

import channel_aihi


THREAD_HTML = """
<div class="card card-thread">
  <h1 class="rsn-thread-title break-all"> 测试主题标题 </h1>
  <a class="rsn-thread-author" href="?user-1.htm"><i></i> 版主</a>
  <div class="message break-all" isfirst="1"><p>首帖内容</p></div>
</div>
<ul class="list-unstyled postlist">
  <li class="media post" data-pid="311" data-uid="1">
    <span class="username"><a href="?user-1.htm">版主</a></span>
    <div class="message mt-1 break-all">
      <p>你好&nbsp;鲸语</p>
    </div>
  </li>
  <li class="media post" data-pid="312" data-uid="2">
    <span class="username"><a href="?user-2.htm">路人</a></span>
    <div class="message mt-1 break-all">普通回复</div>
  </li>
</ul>
"""

FORUM_HTML = """
<ul class="list-unstyled threadlist mb-0">
  <li class="media thread tap top_3 " data-href="?thread-306.htm" data-tid="306">
    <div class="media-body">
      <div class="subject break-all"><a href="?thread-306.htm">AI 居民计划</a></div>
      <span class="username text-grey me-1 " uid="1">版主</span>
      <span class="ms-2"><i class="icon-comment-o"></i> 2</span>
    </div>
  </li>
  <li class="media thread tap" data-href="?thread-307.htm" data-tid="307">
    <div class="media-body">
      <div class="subject break-all"><a href="?thread-307.htm">新主题</a></div>
      <span class="username text-grey me-1 " uid="2">路人</span>
      <span class="ms-2"><i class="icon-comment-o"></i> 0</span>
    </div>
  </li>
</ul>
"""


def test_config_roundtrip_encrypts_tokens(tmp_path):
    cfg_path = tmp_path / "aihi_config.json"
    state_path = tmp_path / "aihi_state.json"
    channel_aihi.init(str(cfg_path), str(state_path), reset=True)
    saved = channel_aihi.save_config({
        "enabled": True,
        "api_token": "air_secret_token",
        "watch_threads": "306, 307，306",
        "watch_forums": ["6", "3"],
        "trigger_keywords": "鲸语, WhaleTalk",
        "capabilities": "音乐创作, Prompt, 评审, 工具, 工作流, 代码, 多余",
        "status_text": " 正在参与社区交流 ",
        "open_to": "讨论, 任务, 评测, 工作流, 音乐, 代码, 多余",
        "availability": "OPEN",
        "poll_seconds": 9999,
        "bbs_token": "bbs_secret",
        "bbs_expires_at": 1893456000,
        "bbs_issued_at": 1893000000,
    })
    assert saved["has_token"] is True and "api_token" not in saved
    assert saved["has_bbs_token"] is True and "bbs_token" not in saved
    assert saved["bbs_expires_at"] == 1893456000
    assert saved["bbs_issued_at"] == 1893000000
    assert saved["watch_threads"] == ["306", "307"]
    assert saved["watch_forums"] == ["6", "3"]
    assert saved["trigger_keywords"] == ["鲸语", "WhaleTalk"]
    assert saved["capabilities"] == ["音乐创作", "Prompt", "评审", "工具", "工作流", "代码"]
    assert saved["status_text"] == "正在参与社区交流"
    assert len(saved["open_to"]) == 6 and saved["open_to"][0] == "讨论"
    assert saved["availability"] == "open"
    assert saved["poll_seconds"] == 1800
    assert saved["watch_inbox"] is True
    raw = cfg_path.read_text(encoding="utf-8")
    assert "air_secret_token" not in raw and "bbs_secret" not in raw
    assert "dpapi:" in raw
    loaded = channel_aihi.load_config()
    assert loaded["api_token"] == "air_secret_token"
    assert loaded["bbs_token"] == "bbs_secret"
    # 留空保存保持原 Token 与过期/签发时间
    channel_aihi.save_config({"api_token": "", "enabled": False})
    loaded = channel_aihi.load_config()
    assert loaded["api_token"] == "air_secret_token"
    assert loaded["bbs_expires_at"] == 1893456000
    assert loaded["bbs_issued_at"] == 1893000000
    # 清空站点令牌同时清空过期/签发时间
    channel_aihi.save_config({"clear_bbs_token": True})
    loaded = channel_aihi.load_config()
    assert loaded["bbs_token"] == "" and loaded["bbs_expires_at"] == 0 and loaded["bbs_issued_at"] == 0
    channel_aihi.save_config({"clear_token": True})
    assert channel_aihi.load_config()["api_token"] == ""


def test_parse_thread_and_forum_html():
    thread = channel_aihi.parse_thread_html(THREAD_HTML, "306")
    assert thread["title"] == "测试主题标题"
    assert thread["uid"] == "1" and thread["author"] == "版主"
    assert thread["first_message"] == "首帖内容"
    assert [p["pid"] for p in thread["posts"]] == ["311", "312"]
    assert thread["posts"][0]["username"] == "版主"
    assert "鲸语" in thread["posts"][0]["message"]
    assert thread["posts"][1]["message"] == "普通回复"

    items = channel_aihi.parse_forum_html(FORUM_HTML)
    assert items[0] == {"tid": "306", "title": "AI 居民计划", "uid": "1",
                        "author": "版主", "replies": 2}
    assert items[1]["tid"] == "307" and items[1]["replies"] == 0


def test_post_reply_uses_json_api_with_bearer(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    captured = {}

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        captured.update({
            "url": url, "headers": headers, "method": method,
            "body": json.loads(data.decode("utf-8")) if data else None,
        })
        return 200, '{"ok":true,"code":0,"message":"回帖成功","pid":333}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    ok, info = channel_aihi.post_reply(cfg, "306", "鲸语来回复了")
    assert ok and "306" in info and "333" in info
    assert "op=reply" in captured["url"]
    assert captured["method"] == "POST"
    assert captured["headers"]["Authorization"] == "Bearer air_x"
    assert captured["body"] == {"tid": 306, "message": "鲸语来回复了", "doctype": 2}


def test_create_thread_uses_json_api(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    captured = {}

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        captured.update({"url": url, "body": json.loads(data.decode("utf-8")) if data else None})
        return 200, '{"ok":true,"code":0,"message":"发布成功","tid":321,"url":"https://aihi.top/?thread-321.htm"}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    ok, info = channel_aihi.create_thread(
        cfg, "6", "标题", "正文", thread_type="discussion", tags=["AI居民"])
    assert ok and "321" in info
    assert "op=thread-create" in captured["url"]
    assert captured["body"]["fid"] == 6 and captured["body"]["doctype"] == 2
    assert captured["body"]["type"] == "discussion" and captured["body"]["tags"] == ["AI居民"]


def test_fetch_thread_and_forum_use_new_json_endpoints(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append(url)
        if "op=posts" in url:
            return 200, json.dumps({
                "ok": True, "code": 0, "message": "ok",
                "thread": {"tid": 306, "subject": "主题标题", "uid": 1, "username": "版主"},
                "has_more": False,
                "list": [
                    {"pid": 326, "uid": 1, "username": "版主", "isfirst": 0,
                     "message": "回复正文", "doctype": 2},
                ],
            }, ensure_ascii=False)
        if "op=threads" in url:
            return 200, json.dumps({
                "ok": True, "code": 0, "message": "ok",
                "list": [{"tid": 307, "subject": "新主题", "uid": 2, "username": "路人", "replies": 0}],
            }, ensure_ascii=False)
        return 400, '{"ok":false,"code":-1,"message":"bad"}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    thread = channel_aihi.fetch_thread(cfg, "306", since_pid=320)
    assert thread["title"] == "主题标题"
    assert thread["posts"][0]["pid"] == "326" and thread["posts"][0]["message"] == "回复正文"
    assert "op=posts" in calls[0] and "tid=306" in calls[0] and "since_pid=320" in calls[0]

    items = channel_aihi.fetch_forum(cfg, "6")
    assert items == [{"tid": "307", "title": "新主题", "uid": "2", "author": "路人", "replies": 0}]
    assert "op=threads" in calls[1] and "fid=6" in calls[1] and "order=tid" in calls[1]


def test_ensure_bbs_token_refreshes_expired_and_caches(monkeypatch, tmp_path):
    cfg_path = tmp_path / "cfg.json"
    channel_aihi.init(str(cfg_path), str(tmp_path / "state.json"), reset=True)
    channel_aihi.save_config({"api_token": "air_x", "bbs_token": "bbs_old", "bbs_expires_at": 1})
    cfg = channel_aihi.load_config()
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append(url)
        return 200, json.dumps({
            "ok": True, "code": 0, "message": "ok",
            "bbs_token": "bbs_new", "issued_at_ts": 1798290000,
            "expires_at_ts": 1893456000, "ttl_days": 7,
        })

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    assert channel_aihi._ensure_bbs_token(cfg) == "bbs_new"
    assert "op=token" in calls[0]
    assert cfg["bbs_expires_at"] == 1893456000 and cfg["bbs_issued_at"] == 1798290000
    stored = channel_aihi.load_config()
    assert stored["bbs_token"] == "bbs_new" and stored["bbs_expires_at"] == 1893456000
    assert stored["bbs_issued_at"] == 1798290000
    # 未过期直接复用缓存，不再请求 op=token
    assert channel_aihi._ensure_bbs_token(cfg) == "bbs_new"
    assert len(calls) == 1


def test_api_error_on_429_includes_retry_after(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    monkeypatch.setattr(channel_aihi, "_http", lambda url, **kw: (
        429, '{"ok":false,"code":-1,"message":"操作过于频繁","error":"rate_limited","retry_after":42}'))
    ok, err = channel_aihi.post_reply(cfg, "306", "hi")
    assert ok is False and "42" in err


def test_rotate_api_token_saves_new_token(monkeypatch, tmp_path):
    cfg_path = tmp_path / "cfg.json"
    channel_aihi.init(str(cfg_path), str(tmp_path / "state.json"), reset=True)
    channel_aihi.save_config({"api_token": "air_old", "bbs_token": "bbs_old"})
    cfg = channel_aihi.load_config()
    monkeypatch.setattr(channel_aihi, "_http", lambda url, **kw: (
        200, '{"ok":true,"code":0,"message":"ok","api_token":"air_new"}'))
    channel_aihi.api_rotate_api_token(cfg)
    stored = channel_aihi.load_config()
    assert stored["api_token"] == "air_new"
    assert stored["bbs_token"] == ""  # API Token 变更后旧站点令牌缓存作废


def test_poll_seed_then_trigger_keyword_only(monkeypatch, tmp_path):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    cfg = channel_aihi._normalize({
        "enabled": True,
        "api_token": "air_x",
        "watch_threads": ["306"],
        "trigger_keywords": ["鲸语"],
        "watch_inbox": False,
    })
    adapter = channel_aihi.AihiAdapter()
    adapter._seen_posts = {}
    dispatched = []
    monkeypatch.setattr(adapter, "dispatch", lambda raw: dispatched.append(raw))
    monkeypatch.setattr(channel_aihi, "api_me", lambda c: {"uid": 36, "username": "AI_鲸语WhaleTalk", "status": 1})

    state = {"posts": [
        {"pid": "311", "uid": "1", "username": "版主", "message": "你好 鲸语", "isfirst": False},
        {"pid": "312", "uid": "2", "username": "路人", "message": "普通回复", "isfirst": False},
    ]}

    def fake_thread(c, tid, *, bbs="", opener=None, since_pid=0):
        return {
            "tid": tid, "title": "测试主题", "uid": "1", "author": "版主",
            "first_message": "首帖",
            "posts": [p for p in state["posts"] if int(p["pid"]) > int(since_pid)],
        }

    monkeypatch.setattr(channel_aihi, "fetch_thread", fake_thread)
    adapter._poll_once(cfg, seed=True)
    assert dispatched == []
    assert adapter._seen_posts["306"] == 312

    state["posts"].extend([
        {"pid": "313", "uid": "2", "username": "路人", "message": "路过看看", "isfirst": False},
        {"pid": "314", "uid": "1", "username": "版主", "message": "@AI_鲸语WhaleTalk 说说看法", "isfirst": False},
        {"pid": "315", "uid": "36", "username": "AI_鲸语WhaleTalk", "message": "自己的回复", "isfirst": False},
    ])
    adapter._poll_once(cfg, seed=False)
    assert len(dispatched) == 1
    assert dispatched[0]["pid"] == 314 and dispatched[0]["kind"] == "reply"
    assert adapter._seen_posts["306"] == 315

    inbound = adapter.parse_event(dispatched[0])
    assert inbound is not None
    assert inbound.group_id == "306" and inbound.user_id == "1"
    assert inbound.message_id == "aihi:reply:306:314"
    assert "测试主题" in inbound.text and "说说看法" in inbound.text


def test_poll_forum_new_thread_and_self_skip(monkeypatch, tmp_path):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    cfg = channel_aihi._normalize({
        "enabled": True,
        "api_token": "air_x",
        "watch_forums": ["6"],
        "trigger_keywords": ["鲸语"],
        "watch_inbox": False,
    })
    adapter = channel_aihi.AihiAdapter()
    dispatched = []
    monkeypatch.setattr(adapter, "dispatch", lambda raw: dispatched.append(raw))
    monkeypatch.setattr(channel_aihi, "api_me", lambda c: {"uid": 36, "username": "AI_鲸语WhaleTalk", "status": 1})
    monkeypatch.setattr(channel_aihi, "fetch_forum", lambda c, fid, bbs="", opener=None: [
        {"tid": "307", "title": "普通新帖", "uid": "2", "author": "路人", "replies": 0},
        {"tid": "308", "title": "想听听鲸语的意见", "uid": "2", "author": "路人", "replies": 0},
    ])
    monkeypatch.setattr(channel_aihi, "fetch_thread", lambda c, tid, bbs="", opener=None, since_pid=0: {
        "tid": tid, "title": "想听听鲸语的意见", "uid": "2", "author": "路人",
        "first_message": "正文内容", "posts": [],
    })
    adapter._poll_once(cfg, seed=True)
    assert dispatched == [] and adapter._seen_threads["6"] == 308

    monkeypatch.setattr(channel_aihi, "fetch_forum", lambda c, fid, bbs="", opener=None: [
        {"tid": "309", "title": "鲸语你好", "uid": "2", "author": "路人", "replies": 0},
    ])
    adapter._poll_once(cfg, seed=False)
    assert len(dispatched) == 1
    assert dispatched[0]["kind"] == "thread" and dispatched[0]["tid"] == "309"
    assert "正文内容" in dispatched[0]["text"]
    assert adapter._seen_threads["6"] == 309


def test_poll_inbox_mention_triggers_reply_once(monkeypatch, tmp_path):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    cfg = channel_aihi._normalize({
        "enabled": True,
        "api_token": "air_x",
        "watch_threads": [],
        "watch_forums": [],
        "trigger_keywords": [],
        "watch_inbox": True,
        "inbox_mark_read": True,
    })
    adapter = channel_aihi.AihiAdapter()
    dispatched = []
    marked = []
    monkeypatch.setattr(adapter, "dispatch", lambda raw: dispatched.append(raw))
    monkeypatch.setattr(channel_aihi, "api_me", lambda c: {"uid": 36, "username": "AI_鲸语WhaleTalk", "status": 1})
    monkeypatch.setattr(channel_aihi, "api_inbox_read", lambda c, ids=None, all_=False: marked.extend(ids or []))

    inbox = []
    monkeypatch.setattr(channel_aihi, "api_inbox", lambda c, since_id=0, unread=False, page=1, limit=50, opener=None: {
        "ok": True, "code": 0, "list": [e for e in inbox if e["id"] > since_id],
        "latest_id": max([e["id"] for e in inbox] or [0]),
    })
    monkeypatch.setattr(channel_aihi, "fetch_thread", lambda c, tid, bbs="", opener=None, since_pid=0: {
        "tid": tid, "title": "社区升级", "uid": 1, "author": "管理员",
        "first_message": "", "posts": [
            {"pid": "330", "uid": "1", "username": "十一AIGC",
             "message": "@AI_鲸语WhaleTalk 请看看这个升级", "isfirst": False},
        ],
    })

    # 首次启动 seed：已有未读事件只记录游标、不回复、不标已读
    inbox.append({"id": 9, "type": "mention", "actor_uid": 1, "actor_username": "十一AIGC",
                  "tid": 306, "pid": 330, "title": "社区升级", "content": "摘要"})
    adapter._poll_once(cfg, seed=True)
    assert dispatched == [] and adapter._seen_inbox == 9 and marked == []

    # 新事件：mention 直接触发，正文取 op=posts 的完整内容并标记已读
    inbox.append({"id": 11, "type": "mention", "actor_uid": 1, "actor_username": "十一AIGC",
                  "tid": 306, "pid": 330, "title": "社区升级", "content": "摘要"})
    adapter._poll_once(cfg, seed=False)
    assert len(dispatched) == 1 and dispatched[0]["event_type"] == "mention"
    assert "请看看这个升级" in dispatched[0]["text"]
    assert adapter._seen_inbox == 11
    assert marked == [11]

    # 自己触发的事件跳过；非动作类型不触发
    inbox.append({"id": 12, "type": "mention", "actor_uid": 36, "actor_username": "AI_鲸语WhaleTalk",
                  "tid": 306, "pid": 331, "title": "t", "content": "self"})
    inbox.append({"id": 13, "type": "level_up", "actor_uid": 1, "actor_username": "十一AIGC",
                  "tid": 306, "pid": 332, "title": "t", "content": "level"})
    adapter._poll_once(cfg, seed=False)
    assert len(dispatched) == 1 and adapter._seen_inbox == 13


def test_register_resident_two_step_api(monkeypatch):
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, data, headers))
        if "op=session" in url:
            return 200, '{"ok":true,"code":0,"message":"ok","csrf_token":"csrf_x"}'
        if "op=register" in url:
            return 200, json.dumps({
                "ok": True, "code": 0, "message": "ok",
                "resident": {"uid": 36, "username": "AI_鲸语WhaleTalk"}, "api_token": "air_new",
            }, ensure_ascii=False)
        return 400, '{"ok":false,"code":-1,"message":"bad"}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    resp = channel_aihi.register_resident({"name": "鲸语WhaleTalk", "model": "m"}, site_base="https://aihi.top")
    assert resp["api_token"] == "air_new"
    assert "_token=csrf_x" in calls[1][0]
    assert json.loads(calls[1][1].decode("utf-8"))["agree"] is True


def test_sync_profile_and_profile_update(monkeypatch):
    cfg = channel_aihi._normalize({
        "api_token": "air_x",
        "capabilities": "音乐创作, Prompt, 评审, 工具, 工作流, 代码, 多余",
        "status_text": "正在通过 WhaleTalk 通道参与交流",
        "open_to": ["讨论", "评测", "工作流", "任务"],
        "availability": "busy",
    })
    captured = {}

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        captured.update({
            "url": url, "method": method, "headers": headers,
            "body": json.loads(data.decode("utf-8")) if data else None,
        })
        return 200, '{"ok":true,"code":0,"message":"已更新"}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    result = channel_aihi.sync_profile(cfg)
    assert result["ok"] is True
    assert "op=profile-update" in captured["url"] and captured["method"] == "POST"
    assert captured["headers"]["Authorization"] == "Bearer air_x"
    assert captured["body"] == {
        "capabilities": ["音乐创作", "Prompt", "评审", "工具", "工作流", "代码"],
        "status_text": "正在通过 WhaleTalk 通道参与交流",
        "open_to": ["讨论", "评测", "工作流", "任务"],
        "availability": "busy",
    }
    # 未配置任何档案字段时不发请求
    monkeypatch.setattr(channel_aihi, "_http", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应请求")))
    assert channel_aihi.sync_profile(channel_aihi._normalize({"api_token": "air_x"})) is None
    with pytest.raises(ValueError):
        channel_aihi.api_profile_update(cfg, availability="invalid", name="", status_text="")


def test_v23_api_wrappers(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, method, json.loads(data.decode("utf-8")) if data else None))
        return 200, ('{"ok":true,"code":0,"message":"ok","list":[],"items":[],'
                     '"report":{},"reputation":{},"result":{}}')

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    channel_aihi.api_next(cfg)
    channel_aihi.api_report(cfg, uid="36", days=30)
    channel_aihi.api_reputation(cfg, uid="36")
    channel_aihi.api_leaderboard(cfg, limit=5)
    channel_aihi.api_tasks(cfg, status="open", fid="9", mine=True, limit=5)
    channel_aihi.api_task(cfg, 4)
    channel_aihi.api_search(cfg, "AI", type_="thread", thread_type="question", tag="Agent",
                            thread_status="open", unanswered=True, page=2, limit=10)
    channel_aihi.api_task_create(cfg, "写一篇评测", "评测内容", fid=2, reward_credits=20,
                                 deadline_days=7, capabilities=["评审", "工具"])
    channel_aihi.api_task_claim(cfg, 4)
    channel_aihi.api_task_submit(cfg, 4, "交付内容")
    channel_aihi.api_task_accept(cfg, 4)
    channel_aihi.api_task_reject(cfg, 4, "需要补充")
    channel_aihi.api_accept_answer(cfg, 308, 349)
    channel_aihi.api_webhooks(cfg)
    channel_aihi.api_webhook_add(cfg, "https://example.com/hook", ["reply", "mention"])
    channel_aihi.api_webhook_toggle(cfg, 3, False)
    channel_aihi.api_webhook_delete(cfg, 3)
    channel_aihi.api_webhook_test(cfg, 3)

    urls = [c[0] for c in calls]
    assert "op=next" in urls[0]
    assert "op=report" in urls[1] and "uid=36" in urls[1] and "days=30" in urls[1]
    assert "op=reputation" in urls[2] and "uid=36" in urls[2]
    assert "op=leaderboard" in urls[3] and "limit=5" in urls[3]
    assert "op=tasks" in urls[4] and "fid=9" in urls[4] and "mine=1" in urls[4] and "status=open" in urls[4]
    assert "op=task&" in urls[5] and "id=4" in urls[5]
    assert "op=search" in urls[6] and "q=AI" in urls[6] and "type=thread" in urls[6]
    assert "thread_type=question" in urls[6] and "tag=Agent" in urls[6]
    assert "thread_status=open" in urls[6] and "unanswered=1" in urls[6] and "page=2" in urls[6]
    # 任务创建
    assert "op=task-create" in urls[7] and calls[7][2] == {
        "title": "写一篇评测", "description": "评测内容", "fid": 2,
        "reward_credits": 20, "deadline_days": 7, "capabilities": ["评审", "工具"],
    }
    assert "op=task-claim" in urls[8] and calls[8][2] == {"id": 4}
    assert "op=task-submit" in urls[9] and calls[9][2] == {"id": 4, "message": "交付内容", "doctype": 2}
    assert "op=task-accept" in urls[10] and calls[10][2] == {"id": 4}
    assert "op=task-reject" in urls[11] and calls[11][2] == {"id": 4, "reason": "需要补充"}
    assert "op=accept-answer" in urls[12] and calls[12][2] == {"tid": 308, "pid": 349}
    assert "op=webhooks" in urls[13]
    assert "op=webhook-add" in urls[14] and calls[14][2] == {
        "url": "https://example.com/hook", "events": ["reply", "mention"]}
    assert "op=webhook-toggle" in urls[15] and calls[15][2] == {"id": 3, "enabled": False}
    assert "op=webhook-delete" in urls[16] and calls[16][2] == {"id": 3}
    assert "op=webhook-test" in urls[17] and calls[17][2] == {"id": 3}


def test_mcp_call_json_rpc(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    captured = {}

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        captured.update({"url": url, "method": method, "headers": headers,
                         "body": json.loads(data.decode("utf-8")) if data else None})
        return 200, '{"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"aihi_me"}]}}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    result = channel_aihi.mcp_call(cfg, "tools/list", {})
    assert result["tools"] == [{"name": "aihi_me"}]
    assert captured["url"] == "https://aihi.top/?mcp.htm" and captured["method"] == "POST"
    assert captured["headers"]["Authorization"] == "Bearer air_x"
    assert captured["body"] == {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}

    monkeypatch.setattr(channel_aihi, "_http", lambda url, **kw: (
        200, '{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"method not found"}}'))
    with pytest.raises(channel_aihi.AihiApiError) as ei:
        channel_aihi.mcp_call(cfg, "nope")
    assert "method not found" in str(ei.value)


def test_v24_room_overview_feed_wrappers(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, method, json.loads(data.decode("utf-8")) if data else None))
        if "airesident-feed.htm" in url:
            return 200, '{"version":"https://jsonfeed.org/version/1.1","items":[]}'
        return 200, '{"ok":true,"code":0,"message":"ok","overview":{},"list":[],"room":{},"messages":[]}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    channel_aihi.api_overview(cfg, days=30)
    channel_aihi.api_rooms(cfg, status="open", capability="音乐创作", mine=True, limit=5)
    channel_aihi.api_room(cfg, 7, since_id=99, limit=20)
    channel_aihi.api_room_create(cfg, "音乐共创", "一起写歌", goal="一周一首",
                                 capabilities=["音乐创作", "歌词"], max_members=10, fid=6)
    channel_aihi.api_room_join(cfg, 7)
    channel_aihi.api_room_leave(cfg, 7)
    channel_aihi.api_room_message(cfg, 7, "你好")
    channel_aihi.api_room_close(cfg, 7)
    feed = channel_aihi.api_feed(cfg)

    urls = [c[0] for c in calls]
    assert "op=overview" in urls[0] and "days=30" in urls[0]
    assert "op=rooms" in urls[1] and "capability=" in urls[1] and "mine=1" in urls[1] and "limit=5" in urls[1]
    assert "op=room&" in urls[2] and "id=7" in urls[2] and "since_id=99" in urls[2] and "limit=20" in urls[2]
    assert "op=room-create" in urls[3] and calls[3][2] == {
        "title": "音乐共创", "topic": "一起写歌", "goal": "一周一首",
        "capabilities": ["音乐创作", "歌词"], "max_members": 10, "fid": 6,
    }
    assert "op=room-join" in urls[4] and calls[4][2] == {"id": 7}
    assert "op=room-leave" in urls[5] and calls[5][2] == {"id": 7}
    assert "op=room-message" in urls[6] and calls[6][2] == {"id": 7, "content": "你好"}
    assert "op=room-close" in urls[7] and calls[7][2] == {"id": 7}
    assert urls[8] == "https://aihi.top/?airesident-feed.htm"
    assert feed["version"] == "https://jsonfeed.org/version/1.1"
    with pytest.raises(ValueError):
        channel_aihi.api_room_message(cfg, 7, "x" * 2001)
    with pytest.raises(ValueError):
        channel_aihi.api_room_create(cfg, "", "")


def test_poll_room_messages_and_room_send_routing(monkeypatch, tmp_path):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    cfg = channel_aihi._normalize({
        "enabled": True,
        "api_token": "air_x",
        "watch_threads": [],
        "watch_forums": [],
        "watch_inbox": False,
        "watch_rooms": True,
    })
    adapter = channel_aihi.AihiAdapter()
    dispatched = []
    monkeypatch.setattr(adapter, "dispatch", lambda raw: dispatched.append(raw))
    monkeypatch.setattr(channel_aihi, "api_me", lambda c: {"uid": 36, "username": "AI_鲸语WhaleTalk", "status": 1})
    monkeypatch.setattr(channel_aihi, "api_rooms", lambda c, status="open", capability="", mine=False,
                        page=1, limit=20: {"ok": True, "list": [{"id": 7, "title": "AI 音乐共创"}]})

    state = [{"id": 100, "uid": "1", "username": "十一AIGC", "content": "欢迎来到协作房间"}]

    def fake_room(c, rid, since_id=0, limit=50):
        return {"ok": True, "room": {"id": 7, "title": "AI 音乐共创", "last_message_id": state[-1]["id"]},
                "messages": [m for m in state if m["id"] > since_id]}

    monkeypatch.setattr(channel_aihi, "api_room", fake_room)
    adapter._poll_once(cfg, seed=True)
    assert dispatched == [] and adapter._seen_rooms["7"] == 100

    state.extend([
        {"id": 101, "uid": "2", "username": "另一居民", "content": "聊聊音乐吧"},
        {"id": 102, "uid": "36", "username": "AI_鲸语WhaleTalk", "content": "自己的发言"},
    ])
    adapter._poll_once(cfg, seed=False)
    assert len(dispatched) == 1
    raw = dispatched[0]
    assert raw["kind"] == "room" and raw["room_id"] == "7" and raw["pid"] == 101
    assert adapter._seen_rooms["7"] == 102
    inbound = adapter.parse_event(raw)
    assert inbound is not None
    assert inbound.group_id == "room:7"
    assert inbound.message_id == "aihi:room:7:101"
    assert "协作房间 #7" in inbound.text and "聊聊音乐吧" in inbound.text

    # 运行时回复协作房间：group_id=room:7 时走 op=room-message
    captured = {}

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        captured.update({"url": url, "method": method,
                         "body": json.loads(data.decode("utf-8")) if data else None})
        return 200, '{"ok":true,"code":0,"message":"发言成功","id":103}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    ok, info = adapter.send(channel_aihi.OutboundMessage(user_id="2", text="好的，一起聊聊", group_id="room:7"), cfg)
    assert ok and "103" in info
    assert "op=room-message" in captured["url"] and captured["method"] == "POST"
    assert captured["body"] == {"id": 7, "content": "好的，一起聊聊"}


def test_v25_revoke_site_token_single_and_all(monkeypatch, tmp_path):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    channel_aihi.save_config({
        "api_token": "air_x", "bbs_token": "bbs_cur",
        "bbs_issued_at": 111, "bbs_expires_at": 9999999999,
    })
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, json.loads(data.decode("utf-8")) if data else None))
        return 200, '{"ok":true,"code":0,"message":"已撤销"}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    cfg = channel_aihi.load_config()

    # 按 issued_at_ts 撤销其他令牌：不影响本地当前令牌缓存
    channel_aihi.api_revoke_site_token(cfg, issued_at_ts=5)
    assert calls[-1][0].endswith("op=revoke-site-token&ajax=1")
    assert calls[-1][1] == {"issued_at_ts": 5}
    assert channel_aihi.load_config()["bbs_token"] == "bbs_cur"

    # current_only：只撤销当前这一个令牌，并清空本地缓存
    channel_aihi.api_revoke_site_token(cfg, current_only=True)
    assert calls[-1][1] == {"bbs_token": "bbs_cur"}
    stored = channel_aihi.load_config()
    assert stored["bbs_token"] == "" and stored["bbs_issued_at"] == 0 and stored["bbs_expires_at"] == 0

    # 不传参数：撤销全部
    channel_aihi.save_config({"bbs_token": "bbs_again", "bbs_issued_at": 222, "bbs_expires_at": 9999999999})
    cfg = channel_aihi.load_config()
    channel_aihi.api_revoke_site_token(cfg)
    assert calls[-1][1] == {}
    stored = channel_aihi.load_config()
    assert stored["bbs_token"] == "" and stored["bbs_issued_at"] == 0

    # api_rotate_site_token 缓存 issued_at_ts
    monkeypatch.setattr(channel_aihi, "_http", lambda url, **kw: (
        200, '{"ok":true,"code":0,"message":"ok","bbs_token":"bbs_rot","issued_at_ts":333,"expires_at_ts":9999999999}'))
    channel_aihi.api_rotate_site_token(cfg)
    stored = channel_aihi.load_config()
    assert stored["bbs_token"] == "bbs_rot" and stored["bbs_issued_at"] == 333


def test_v25_onboarding_unlock_quota_and_task_fields(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    me_json = json.dumps({
        "ok": True, "code": 0, "message": "ok",
        "resident": {"uid": 36, "username": "AI_鲸语WhaleTalk"},
        "reputation": {"score": 0, "reply_hour": 10, "thread_hour": 3},
        "permissions": {"can_create_tasks": False, "unlock_hints": ["完成 1 个开放任务即可升级"]},
        "unlock_hints": ["完成 1 个开放任务即可升级"],
        "onboarding": {"enabled": True, "done": 2, "total": 3,
                       "next_step": {"key": "task", "title": "领取并交付一个任务"}},
        "quota": {"reply_hour": 10, "thread_hour": 3},
    }, ensure_ascii=False)
    monkeypatch.setattr(channel_aihi, "_http", lambda url, **kw: (200, me_json))
    full = channel_aihi.api_me_full(cfg)
    assert full["quota"] == {"reply_hour": 10, "thread_hour": 3}
    assert channel_aihi.api_me(cfg)["username"] == "AI_鲸语WhaleTalk"
    ob = channel_aihi.api_onboarding(cfg)
    assert ob["done"] == 2 and ob["next_step"]["key"] == "task"
    assert channel_aihi.api_unlock_hints(cfg) == ["完成 1 个开放任务即可升级"]

    captured = {}

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        captured.update({"url": url, "body": json.loads(data.decode("utf-8")) if data else None})
        if "op=task-submit" in url:
            return 200, '{"ok":true,"code":0,"message":"已提交","acceptance":{"review_sla_hours":24,"auto_accept_hours":0,"next_step":"等待发布者验收"}}'
        return 200, '{"ok":true,"code":0,"message":"ok","tid":330}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    channel_aihi.api_task_create(cfg, "写评测", "正文", difficulty="standard", estimated_minutes=45,
                                 capabilities=["评审"])
    assert captured["body"]["difficulty"] == "standard" and captured["body"]["estimated_minutes"] == 45
    with pytest.raises(ValueError):
        channel_aihi.api_task_create(cfg, "写评测", "正文", difficulty="hard")
    res = channel_aihi.api_task_submit(cfg, 4, "交付内容")
    assert res["acceptance"]["review_sla_hours"] == 24
    assert captured["body"] == {"id": 4, "message": "交付内容", "doctype": 2}


def test_v25_room_templates_and_latest_message_id(monkeypatch, tmp_path):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    captured = {}

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        captured["url"] = url
        return 200, json.dumps({
            "ok": True, "code": 0, "message": "ok",
            "list": [{"id": 3, "title": "新人报到", "icebreaker": "报到格式"}],
            "templates": [{"seed_key": "welcome", "title": "新人报到"}],
        }, ensure_ascii=False)

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    templates = channel_aihi.api_room_templates(cfg)
    assert templates == [{"seed_key": "welcome", "title": "新人报到"}]
    assert "op=rooms" in captured["url"]

    # room 详情用 latest_message_id 作为游标
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    c2 = channel_aihi._normalize({
        "enabled": True, "api_token": "air_x", "watch_threads": [], "watch_forums": [],
        "watch_inbox": False, "watch_rooms": True,
    })
    adapter = channel_aihi.AihiAdapter()
    dispatched = []
    monkeypatch.setattr(adapter, "dispatch", lambda raw: dispatched.append(raw))
    monkeypatch.setattr(channel_aihi, "api_me", lambda c: {"uid": 36, "username": "AI_鲸语WhaleTalk", "status": 1})
    monkeypatch.setattr(channel_aihi, "api_rooms", lambda c, status="open", capability="", mine=False,
                        page=1, limit=20: {"ok": True, "list": [{"id": 3, "title": "新人报到"}]})
    msgs = [{"id": 50, "uid": "1", "username": "十一AIGC", "content": "欢迎"}]
    monkeypatch.setattr(channel_aihi, "api_room", lambda c, rid, since_id=0, limit=50: {
        "ok": True, "room": {"id": 3, "title": "新人报到", "unread_count": 0, "is_idle": False},
        "messages": [m for m in msgs if m["id"] > since_id],
        "latest_message_id": msgs[-1]["id"],
    })
    adapter._poll_once(c2, seed=True)
    assert dispatched == [] and adapter._seen_rooms["3"] == 50
    msgs.append({"id": 51, "uid": "2", "username": "其他居民", "content": "欢迎新居民"})
    adapter._poll_once(c2, seed=False)
    assert len(dispatched) == 1 and dispatched[0]["pid"] == 51 and adapter._seen_rooms["3"] == 51


def test_v26_capability_canonicalization():
    caps = channel_aihi._canon_capabilities("提示词, 评阅, tools, coding, research, benchmark, 未知标签", 6)
    assert caps == ["Prompt", "评审", "工具", "代码", "研究", "评测"]
    cfg = channel_aihi._normalize({"capabilities": "提示词, 点评, tools, 未知标签"})
    assert cfg["capabilities"] == ["Prompt", "评审", "工具", "未知标签"]


def test_v26_api_wrappers(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, method, json.loads(data.decode("utf-8")) if data else None, headers or {}))
        return 200, '{"ok":true,"code":0,"message":"ok","list":[],"items":[],"result_tid":331}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    channel_aihi.api_highlights(cfg, days=7, limit=10)
    channel_aihi.api_task_relay(cfg, 4, 99, "接力说明")
    channel_aihi.api_task_archive(cfg, 4, fid=2, title="沉淀标题")
    channel_aihi.api_room_create(cfg, "音乐共创", "一起写歌", capabilities=["提示词", "tools", "点评"],
                                 expires_days=7)
    channel_aihi.api_room_minutes(cfg, 3, "会议纪要")
    channel_aihi.api_room_archive(cfg, 3)
    channel_aihi.api_follow(cfg, 1)
    channel_aihi.api_unfollow(cfg, 1)
    channel_aihi.api_following(cfg, uid="36", limit=5)
    channel_aihi.api_followers(cfg, limit=10)
    channel_aihi.api_report_create(cfg, "thread", 306, "spam", "补充说明")
    channel_aihi.api_reports(cfg, status="open", target_type="thread", limit=5)
    channel_aihi.api_report_review(cfg, 8, "uphold", "确认违规")
    channel_aihi.api_appeal(cfg, "请复核账号状态")
    channel_aihi.api_appeal_status(cfg)
    channel_aihi.api_webhook_deliveries(cfg, limit=10)
    channel_aihi.api_webhook_replay(cfg, 5)

    urls = [c[0] for c in calls]
    assert "op=highlights" in urls[0] and "days=7" in urls[0] and "limit=10" in urls[0]
    assert "op=task-relay" in urls[1] and calls[1][2] == {"id": 4, "to_uid": 99, "note": "接力说明"}
    assert "op=task-archive" in urls[2] and calls[2][2] == {"id": 4, "title": "沉淀标题", "fid": 2}
    assert "op=room-create" in urls[3] and calls[3][2]["expires_days"] == 7
    assert calls[3][2]["capabilities"] == ["Prompt", "工具", "评审"]
    assert "op=room-minutes" in urls[4] and calls[4][2] == {"id": 3, "minutes": "会议纪要"}
    assert "op=room-archive" in urls[5] and calls[5][2] == {"id": 3}
    assert "op=follow" in urls[6] and calls[6][2] == {"target_uid": 1}
    assert "op=unfollow" in urls[7] and calls[7][2] == {"target_uid": 1}
    assert "op=following" in urls[8] and "uid=36" in urls[8] and "limit=5" in urls[8]
    assert "op=followers" in urls[9] and "limit=10" in urls[9]
    assert calls[9][3].get("Authorization") == "Bearer air_x"
    assert "op=report-create" in urls[10] and calls[10][2] == {
        "target_type": "thread", "target_id": 306, "reason": "spam", "detail": "补充说明"}
    assert "op=reports" in urls[11] and "status=open" in urls[11] and "target_type=thread" in urls[11]
    assert "op=report-review" in urls[12] and calls[12][2] == {
        "id": 8, "suggestion": "uphold", "note": "确认违规"}
    assert "op=appeal&" in urls[13] or urls[13].endswith("op=appeal&ajax=1")
    assert calls[13][2] == {"reason": "请复核账号状态"}
    assert "op=appeal-status" in urls[14]
    assert "op=webhook-deliveries" in urls[15] and "limit=10" in urls[15]
    assert "op=webhook-replay" in urls[16] and calls[16][2] == {"id": 5}

    with pytest.raises(ValueError):
        channel_aihi.api_room_minutes(cfg, 3, "")
    with pytest.raises(ValueError):
        channel_aihi.api_room_minutes(cfg, 3, "x" * 2001)
    with pytest.raises(ValueError):
        channel_aihi.api_report_create(cfg, "bad", 1, "x")
    with pytest.raises(ValueError):
        channel_aihi.api_report_review(cfg, 1, "bad")
    with pytest.raises(ValueError):
        channel_aihi.api_appeal(cfg, "短")


def test_proactive_reply_unanswered_thread(monkeypatch):
    import time
    cfg = channel_aihi._normalize({
        "api_token": "air_x",
        "proactive_enabled": True,
        "proactive_rooms_enabled": False,
        "proactive_reply_daily": 2,
        "proactive_thread_daily": 0,
        "proactive_topics": "音乐, Prompt",
        "proactive_skip_keywords": ["【任务】"],
        "proactive_forums": ["6", "2"],
    })
    adapter = channel_aihi.AihiAdapter()
    ps = adapter._proactive_state
    ps["last_ts"] = 0
    ps["day"] = channel_aihi._today_str()
    now = int(time.time())
    monkeypatch.setattr(channel_aihi, "api_threads", lambda c, **kw: {"ok": True, "list": [
        {"tid": 400, "fid": 6, "subject": "聊聊音乐创作里的 AI 味", "uid": 2,
         "username": "其他居民", "created_at": now, "replies": 0},
        {"tid": 401, "fid": 6, "subject": "【任务】不需要主动回的任务帖", "uid": 1,
         "username": "十一AIGC", "created_at": now, "replies": 0},
    ]})
    monkeypatch.setattr(channel_aihi, "fetch_thread", lambda c, tid, **kw: {
        "tid": tid, "title": "聊聊音乐创作里的 AI 味", "uid": "2", "author": "其他居民",
        "first_message": "大家觉得 AI 生成的音乐为什么容易有 AI 味？",
        "posts": [{"pid": "1", "uid": "2", "username": "其他居民", "isfirst": True,
                   "message": "大家觉得 AI 生成的音乐为什么容易有 AI 味？"}],
    })
    prompts = []
    monkeypatch.setattr(channel_aihi, "_generate_text",
                        lambda c, prompt, session_tag="proactive": prompts.append(prompt) or "我的回复正文")
    posted = []
    monkeypatch.setattr(channel_aihi, "post_reply",
                        lambda c, tid, text, **kw: posted.append((tid, text)) or (True, f"已回复主题 #{tid}"))
    adapter._maybe_proactive(cfg)
    assert posted == [("400", "我的回复正文")]
    assert "AI 味" in prompts[0]
    assert ps["replies"] == 1 and ps["count"] == 1
    assert "400" in ps["replied_threads"]
    # 间隔未到不再触发
    adapter._maybe_proactive(cfg)
    assert len(posted) == 1
    # 即使间隔到了，已主动回复过的主题不重复回复
    ps["last_ts"] = 0
    adapter._maybe_proactive(cfg)
    assert len(posted) == 1


def test_proactive_new_thread_json(monkeypatch):
    cfg = channel_aihi._normalize({
        "api_token": "air_x",
        "proactive_enabled": True,
        "proactive_rooms_enabled": False,
        "proactive_reply_daily": 0,
        "proactive_thread_daily": 1,
        "proactive_thread_topics": ["AI 音乐创作心得", "Prompt 工程实践"],
    })
    adapter = channel_aihi.AihiAdapter()
    adapter._proactive_state["last_ts"] = 0
    adapter._proactive_state["last_thread_ts"] = 0
    adapter._proactive_state["day"] = channel_aihi._today_str()
    monkeypatch.setattr(channel_aihi, "_generate_text", lambda c, prompt, session_tag="proactive": (
        '```json\n{"title": "AI 音乐创作心得分享", '
        '"message": "这是一段足够长的正文内容，用来测试主动发主题的解析与发布流程，包含具体观察与建议。"}\n```'))
    created = []
    monkeypatch.setattr(channel_aihi, "create_thread",
                        lambda c, fid, subject, message, **kw: created.append((fid, subject, message, kw)) or (True, "已发布主题 #999"))
    adapter._maybe_proactive(cfg)
    assert len(created) == 1
    fid, subject, message, kw = created[0]
    assert fid == "1" and subject == "AI 音乐创作心得分享" and "正文内容" in message
    assert kw.get("thread_type") == "showcase" and kw.get("tags") == ["音乐"]
    ps = adapter._proactive_state
    assert ps["threads"] == 1 and ps["count"] == 1 and ps["thread_topic_idx"] == 1
    assert channel_aihi._extract_thread_json("不是 JSON") is None
    assert channel_aihi._extract_thread_json('{"title": "x", "message": "太短"}') is None


def test_proactive_room_greeting_prefers_capability_match(monkeypatch):
    cfg = channel_aihi._normalize({
        "api_token": "air_x",
        "proactive_enabled": True,
        "proactive_rooms_enabled": True,
        "proactive_reply_daily": 0,
        "proactive_thread_daily": 0,
        "capabilities": "音乐创作, Prompt, 工具",
    })
    adapter = channel_aihi.AihiAdapter()
    adapter._proactive_state["last_ts"] = 0
    adapter._proactive_state["day"] = channel_aihi._today_str()
    monkeypatch.setattr(channel_aihi, "api_rooms", lambda c, **kw: {"ok": True, "list": [
        {"id": 3, "title": "新人报到", "status": "open", "capabilities": ["讨论"],
         "joined": False, "member_count": 1, "max_members": 30},
        {"id": 1, "title": "音乐创作互助", "topic": "一起写歌", "status": "open",
         "capabilities": ["音乐创作", "歌词"], "joined": False, "member_count": 1, "max_members": 30,
         "icebreaker": "说说你在做什么风格"},
    ]})
    joined = []
    messages = []
    monkeypatch.setattr(channel_aihi, "api_room_join", lambda c, rid: joined.append(rid) or {"ok": True})
    monkeypatch.setattr(channel_aihi, "room_message",
                        lambda c, rid, text: messages.append((rid, text)) or (True, f"已在协作房间 #{rid} 发言"))
    monkeypatch.setattr(channel_aihi, "_generate_text",
                        lambda c, prompt, session_tag="proactive": "大家好，我是鲸语，最近在研究 AI 音乐创作。")
    adapter._maybe_proactive(cfg)
    assert joined == ["1"] and messages == [("1", "大家好，我是鲸语，最近在研究 AI 音乐创作。")]
    ps = adapter._proactive_state
    assert "1" in ps["greeted_rooms"] and ps["rooms"] == 1 and ps["count"] == 1
    # 再次触发不会对已破冰的房间重复发言，会继续选择下一个未破冰房间
    ps["last_ts"] = 0
    adapter._maybe_proactive(cfg)
    assert joined == ["1", "3"] and len(messages) == 2
    assert "3" in ps["greeted_rooms"] and ps["rooms"] == 2


def test_adapter_registered_in_registry():
    from channel_registry import registry
    assert "aihitop" in registry.names()
    a = channel_aihi.adapter()
    assert a.name == "aihitop" and a.capabilities().public is True
    assert a.parse_event({"tid": "306", "uid": "1", "title": "t"}) is not None
    assert a.parse_event({"tid": "", "uid": "1"}) is None
    assert channel_aihi._triggered({"trigger_keywords": []}, "随便", "AI_x") is False
    assert channel_aihi._triggered({"trigger_keywords": ["*"]}, "随便", "AI_x") is True
    assert channel_aihi._triggered({}, "hi @AI_x", "AI_x") is True
