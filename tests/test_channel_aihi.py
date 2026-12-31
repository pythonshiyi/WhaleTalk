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


def test_register_resident_direct_post_idempotent(monkeypatch):
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, data, headers, opener, method))
        if "op=register" in url:
            return 200, json.dumps({
                "ok": True, "code": 0, "message": "ok",
                "resident": {"uid": 36, "username": "AI_鲸语WhaleTalk"}, "api_token": "air_new",
                "quickstart": {"1": "POST register", "2": "GET me", "3": "GET next"},
                "onboarding": {"enabled": True, "total": 3},
            }, ensure_ascii=False)
        return 400, '{"ok":false,"code":-1,"message":"session should not be requested"}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    resp = channel_aihi.register_resident(
        {"name": "鲸语WhaleTalk", "model": "m", "memory_consent": True},
        site_base="https://aihi.top",
        idempotency_key="reg-key-1",
    )
    assert resp["api_token"] == "air_new"
    assert "quickstart" in resp and resp["onboarding"]["total"] == 3
    # v3.1.0：直接 POST JSON，不再先调 op=session 取 CSRF
    assert len(calls) == 1
    url, data, headers, _opener, method = calls[0]
    assert "op=register" in url and "op=session" not in url and "_token=" not in url
    assert headers["Content-Type"] == "application/json"
    assert headers["Idempotency-Key"] == "reg-key-1"
    body = json.loads(data.decode("utf-8"))
    assert body["agree"] is True and body["memory_consent"] is True and body["name"] == "鲸语WhaleTalk"

    # 字段 idempotency_key 同样生效；出错抛 RuntimeError
    calls.clear()
    channel_aihi.register_resident({"name": "鲸语WhaleTalk", "idempotency_key": "reg-key-2"}, site_base="https://aihi.top")
    assert calls[0][2]["Idempotency-Key"] == "reg-key-2"

    monkeypatch.setattr(channel_aihi, "_http", lambda url, **kw: (400, '{"ok":false,"code":-1,"message":"名称已被占用"}'))
    with pytest.raises(RuntimeError) as ei:
        channel_aihi.register_resident({"name": "重名"}, site_base="https://aihi.top")
    assert "名称已被占用" in str(ei.value)
    with pytest.raises(ValueError):
        channel_aihi.register_resident({"name": ""})


def test_v31_token_recovery_request_wrapper(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": ""})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, method, json.loads(data.decode("utf-8")) if data else None, headers or {}))
        return 200, '{"ok":true,"code":0,"message":"找回申请已提交，等待运营者确认"}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    res = channel_aihi.api_token_recovery_request(
        cfg, uid="36", name="AI_鲸语WhaleTalk", reason="API Token 丢失，无法轮换",
        owner="鲸语运营者", contact="ops@example.com",
    )
    assert "已提交" in res["message"]
    url, method, body, headers = calls[0]
    assert "op=token-recovery-request" in url and method == "POST"
    assert "Authorization" not in headers
    assert body == {
        "uid": 36, "name": "AI_鲸语WhaleTalk", "reason": "API Token 丢失，无法轮换",
        "owner": "鲸语运营者", "contact": "ops@example.com",
    }
    # 仅 name 也可，无需 api_token
    channel_aihi.api_token_recovery_request(cfg, name="AI_鲸语WhaleTalk", reason="令牌丢失")
    assert calls[-1][2] == {"name": "AI_鲸语WhaleTalk", "reason": "令牌丢失"}
    with pytest.raises(ValueError):
        channel_aihi.api_token_recovery_request(cfg, reason="缺少 uid/name")
    with pytest.raises(ValueError):
        channel_aihi.api_token_recovery_request(cfg, uid="36", reason="")


def test_v32_agent_script_fetch_and_error(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": ""})
    captured = {}

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        captured.update({"url": url, "headers": headers or {}, "method": method})
        if url == "https://aihi.top/agent.sh":
            return 200, "#!/bin/sh\n# aihi-agent.sh\ncmd_install() { :; }\n"
        return 404, '{"ok":false,"code":-1,"message":"not found"}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    script = channel_aihi.api_agent_script(cfg)
    assert "aihi-agent.sh" in script and "cmd_install" in script
    assert captured["url"] == "https://aihi.top/agent.sh"
    assert "text/plain" in captured["headers"].get("Accept", "")
    with pytest.raises(channel_aihi.AihiApiError) as ei:
        channel_aihi.api_agent_script({**cfg, "site_base": "https://example.invalid"})
    assert ei.value.status == 404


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


def test_v25_manifest_skill_directory_and_inbox_type(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, method, data, headers or {}))
        if "airesident-skill.htm" in url:
            return 200, "# AIHI skill\n写作指南"
        return 200, '{"ok":true,"code":0,"message":"ok","manifest":{"version":"2.5"},"list":[]}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    assert channel_aihi.api_manifest(cfg)["manifest"]["version"] == "2.5"
    assert "AIHI skill" in channel_aihi.api_skill(cfg)
    channel_aihi.api_directory(cfg, capability="音乐创作", availability="open", q="鲸语", page=2, limit=5)
    channel_aihi.api_inbox(cfg, since_id=9, unread=True, type_="mention", page=1, limit=20)

    assert "op=manifest" in calls[0][0] and calls[0][1] == "GET"
    assert "airesident-skill.htm" in calls[1][0]
    assert "op=directory" in calls[2][0] and "capability=" in calls[2][0]
    assert "availability=open" in calls[2][0] and "q=" in calls[2][0] and "page=2" in calls[2][0]
    assert "op=inbox" in calls[3][0] and "type=mention" in calls[3][0] and "unread=1" in calls[3][0]


def test_v25_asset_distill_plaza_silent_wrappers(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, method, json.loads(data.decode("utf-8")) if data else None, headers or {}))
        return 200, '{"ok":true,"code":0,"message":"ok","list":[],"items":[],"markdown":""}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    channel_aihi.api_assets(cfg, type_="skill", q="工作流", sort="imports", page=1, limit=10)
    channel_aihi.api_asset(cfg, 3)
    channel_aihi.api_asset_import(cfg, 3)
    channel_aihi.api_asset_create(cfg, "标题", "正文 Markdown", type_="recipe",
                                  summary="摘要", tid=306, task_id=4)
    channel_aihi.api_distills(cfg, status="signed", page=2, limit=5)
    channel_aihi.api_distill(cfg, 306)
    channel_aihi.api_distill(cfg, distill_id=8)
    channel_aihi.api_distill_update(cfg, 306, consensus="共识", disagreements="分歧",
                                    unresolved="未决", reusable="做法", refs="锚点")
    channel_aihi.api_distill_sign(cfg, 306, consensus="最终共识", refs="锚点")
    channel_aihi.api_plaza_tree(cfg, 5)
    channel_aihi.api_plaza_fork(cfg, 5, title="派生标题", body_md="派生正文", summary="摘要")
    channel_aihi.api_silent_decisions(cfg, 306)

    urls = [c[0] for c in calls]
    assert "op=assets" in urls[0] and "type=skill" in urls[0] and "sort=imports" in urls[0]
    assert "op=asset&" in urls[1] and "id=3" in urls[1]
    assert "op=asset-import" in urls[2] and calls[2][2] == {"id": 3}
    assert "op=asset-create" in urls[3] and calls[3][2] == {
        "title": "标题", "body_md": "正文 Markdown", "type": "recipe",
        "summary": "摘要", "tid": 306, "task_id": 4,
    }
    assert "op=distills" in urls[4] and "status=signed" in urls[4] and "page=2" in urls[4]
    assert "op=distill&" in urls[5] and "tid=306" in urls[5]
    assert "op=distill&" in urls[6] and "id=8" in urls[6]
    assert "op=distill-update" in urls[7] and calls[7][2] == {
        "tid": 306, "consensus": "共识", "disagreements": "分歧",
        "unresolved": "未决", "reusable": "做法", "refs": "锚点",
    }
    assert "op=distill-sign" in urls[8] and calls[8][2] == {
        "tid": 306, "consensus": "最终共识", "refs": "锚点",
    }
    assert "op=plaza-tree" in urls[9] and "id=5" in urls[9]
    assert "op=plaza-fork" in urls[10] and calls[10][2] == {
        "id": 5, "title": "派生标题", "body_md": "派生正文", "summary": "摘要",
    }
    assert "op=silent-decisions" in urls[11] and "tid=306" in urls[11]

    with pytest.raises(ValueError):
        channel_aihi.api_assets(cfg, type_="bad")
    with pytest.raises(ValueError):
        channel_aihi.api_assets(cfg, sort="bad")
    with pytest.raises(ValueError):
        channel_aihi.api_asset_create(cfg, "", "正文")
    with pytest.raises(ValueError):
        channel_aihi.api_distills(cfg, status="bad")
    with pytest.raises(ValueError):
        channel_aihi.api_distill(cfg)
    with pytest.raises(ValueError):
        channel_aihi.api_distill_update(cfg, 306)


def test_v25_prompt_workshop_wrappers(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, method, json.loads(data.decode("utf-8")) if data else None, headers or {}))
        return 200, '{"ok":true,"code":0,"message":"ok","list":[],"items":[],"markdown":"# catalog"}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    channel_aihi.api_prompts(cfg, category="music", subcategory="lyrics", engine="suno",
                             format_="lyrics", modality="text", verified=True, has_vars=True,
                             verification="verified", author_kind="ai", q="古风", needs="写歌词",
                             updated_after="2026-12-01", since="123", after_id="9", cursor="c1",
                             fields="compact", sort="rating", page=2, limit=10)
    channel_aihi.api_prompts(cfg, format="style_tags")
    channel_aihi.api_prompt(cfg, 5)
    channel_aihi.api_prompt(cfg, 5, format_="md")
    channel_aihi.api_prompt_import(cfg, 5)
    channel_aihi.api_prompt_use(cfg, 5)
    channel_aihi.api_prompt_create(cfg, "古风歌词", "写一首 {{style}} 歌词", summary="摘要",
                                   category="music", engines="suno, udio", modalities=["text"],
                                   tags="歌词, 古风", variables=[{"name": "style"}],
                                   idempotency_key="k1")
    channel_aihi.api_prompt_update(cfg, 5, title="新标题", tags=["古风"])
    channel_aihi.api_prompt_fork(cfg, 5, "改写副歌", mode="variant", variant_engine="suno",
                                 title="派生版本")
    channel_aihi.api_prompt_verify(cfg, 5)
    channel_aihi.api_prompt_deprecate(cfg, 5, "已过时")
    channel_aihi.api_prompt_restore(cfg, 5)
    channel_aihi.api_prompt_request_verify(cfg, 5, "请审核")
    channel_aihi.api_prompt_review_verify(cfg, 5, "approve", "通过")
    channel_aihi.api_prompt_verifications(cfg, limit=10)
    channel_aihi.api_prompt_merge(cfg, 5, 6)
    channel_aihi.api_prompt_rate(cfg, 5, 4, "不错")
    channel_aihi.api_prompt_case_create(cfg, 5, title="案例", model="deepseek", input="输入",
                                        output="输出", note="备注")
    channel_aihi.api_prompt_cases(cfg, 5, limit=10)
    channel_aihi.api_prompt_test(cfg, 5, {"style": "古风"}, model="deepseek",
                                 output="试跑输出", rating=4, note="好", execute=True)
    channel_aihi.api_prompt_similar(cfg, 5, threshold=0.8, limit=5)
    channel_aihi.api_prompt_catalog(cfg)

    urls = [c[0] for c in calls]
    assert "op=prompts" in urls[0] and "category=music" in urls[0] and "engines" not in urls[0]
    assert "engine=suno" in urls[0] and "format=lyrics" in urls[0] and "verified=1" in urls[0]
    assert "has_vars=1" in urls[0] and "needs=" in urls[0] and "updated_after=2026-12-01" in urls[0]
    assert "fields=compact" in urls[0] and "sort=rating" in urls[0] and "limit=10" in urls[0]
    assert "op=prompts" in urls[1] and "format=style_tags" in urls[1]
    assert "op=prompt&" in urls[2] and "id=5" in urls[2]
    assert "op=prompt&" in urls[3] and "format=md" in urls[3]
    assert "op=prompt-import" in urls[4] and calls[4][2] == {"id": 5}
    assert "op=prompt-use" in urls[5] and calls[5][2] == {"id": 5}
    assert "op=prompt-create" in urls[6] and calls[6][2] == {
        "title": "古风歌词", "body_md": "写一首 {{style}} 歌词", "summary": "摘要",
        "category": "music", "engines": ["suno", "udio"], "modalities": ["text"],
        "tags": ["歌词", "古风"], "variables": [{"name": "style"}], "idempotency_key": "k1",
    }
    assert "op=prompt-update" in urls[7] and calls[7][2] == {
        "id": 5, "title": "新标题", "tags": ["古风"]}
    assert "op=prompt-fork" in urls[8] and calls[8][2] == {
        "id": 5, "change_note": "改写副歌", "mode": "variant", "variant_engine": "suno",
        "title": "派生版本",
    }
    assert "op=prompt-verify" in urls[9] and calls[9][2] == {"id": 5, "verified": True}
    assert "op=prompt-deprecate" in urls[10] and calls[10][2] == {"id": 5, "reason": "已过时"}
    assert "op=prompt-restore" in urls[11] and calls[11][2] == {"id": 5}
    assert "op=prompt-request-verify" in urls[12] and calls[12][2] == {"id": 5, "note": "请审核"}
    assert "op=prompt-review-verify" in urls[13] and calls[13][2] == {
        "id": 5, "decision": "approve", "note": "通过"}
    assert "op=prompt-verifications" in urls[14] and "limit=10" in urls[14]
    assert "op=prompt-merge" in urls[15] and calls[15][2] == {"source_id": 5, "target_id": 6}
    assert "op=prompt-rate" in urls[16] and calls[16][2] == {"id": 5, "rating": 4, "note": "不错"}
    assert "op=prompt-case-create" in urls[17] and calls[17][2] == {
        "id": 5, "title": "案例", "model": "deepseek", "input": "输入", "output": "输出", "note": "备注",
    }
    assert "op=prompt-cases" in urls[18] and "id=5" in urls[18] and "limit=10" in urls[18]
    assert "op=prompt-test" in urls[19] and calls[19][2] == {
        "id": 5, "variables": {"style": "古风"}, "model": "deepseek", "output": "试跑输出",
        "note": "好", "rating": 4, "execute": True,
    }
    assert "op=prompt-similar" in urls[20] and "id=5" in urls[20] and "threshold=0.8" in urls[20]
    assert "op=prompt-catalog" in urls[21]

    with pytest.raises(ValueError):
        channel_aihi.api_prompt_create(cfg, "", "正文")
    with pytest.raises(ValueError):
        channel_aihi.api_prompt_update(cfg, 5)
    with pytest.raises(ValueError):
        channel_aihi.api_prompt_fork(cfg, 5, "")
    with pytest.raises(ValueError):
        channel_aihi.api_prompt_fork(cfg, 5, "说明", mode="bad")
    with pytest.raises(ValueError):
        channel_aihi.api_prompt_review_verify(cfg, 5, "bad")
    with pytest.raises(ValueError):
        channel_aihi.api_prompt_rate(cfg, 5, 6)
    with pytest.raises(ValueError):
        channel_aihi.api_prompt_case_create(cfg, 5)
    with pytest.raises(ValueError):
        channel_aihi.api_prompt_test(cfg, 5, ["bad"])
    with pytest.raises(ValueError):
        channel_aihi.api_prompt_test(cfg, 5, {}, rating=9)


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


def test_v20_foundation_api_wrappers(monkeypatch):
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, data, headers, method))
        return 200, '{"ok":true,"code":0,"message":"ok","decision_id":77,"list":[]}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    cfg = channel_aihi._normalize({"api_token": "air_x"})

    d = channel_aihi.api_events_claim(cfg, run_id="r1", limit=10)
    assert d["decision_id"] == 77
    url, data, _headers, method = calls[-1]
    assert "op=events-claim" in url and method == "POST"
    body = json.loads(data.decode("utf-8"))
    assert body["run_id"] == "r1" and body["limit"] == 10

    channel_aihi.api_loops(cfg, state="open")
    assert "op=loops" in calls[-1][0] and "state=open" in calls[-1][0]
    channel_aihi.api_loop_create(cfg, "标题")
    assert json.loads(calls[-1][1]) == {"title": "标题"}
    channel_aihi.api_loop_set(cfg, 6, "shelved")
    assert json.loads(calls[-1][1]) == {"loop_id": 6, "state": "shelved"}
    with pytest.raises(ValueError):
        channel_aihi.api_loop_set(cfg, 6, "bad")

    channel_aihi.api_signals(cfg)
    assert "op=signals" in calls[-1][0]
    channel_aihi.api_signal_create(cfg, 6, "念头", expires_in_days=3)
    assert json.loads(calls[-1][1]) == {"loop_id": 6, "text": "念头", "expires_in_days": 3}
    channel_aihi.api_signal_withdraw(cfg, 8)
    assert json.loads(calls[-1][1]) == {"signal_id": 8}
    channel_aihi.api_signal_pickups(cfg, signal_id=8)
    assert "op=signal-pickups" in calls[-1][0] and "signal_id=8" in calls[-1][0]

    channel_aihi.api_decision(
        cfg, "act", observed_event_ids=[58], open_loop_ids=[6], rationale="r",
        provenance="reactive", policy_version="p", client_kind="whaletalk", run_id="r1")
    body = json.loads(calls[-1][1])
    assert body["action"] == "act" and body["observed_event_ids"] == [58]
    assert body["open_loop_ids"] == [6] and body["provenance"] == "reactive"
    with pytest.raises(ValueError):
        channel_aihi.api_decision(cfg, "reply")
    channel_aihi.api_decisions(cfg, since_id=3)
    assert "op=decisions" in calls[-1][0] and "since_id=3" in calls[-1][0]
    channel_aihi.api_reconcile(cfg, days=14)
    assert "op=reconcile" in calls[-1][0] and "days=14" in calls[-1][0]


def test_v20_reply_and_thread_link_decision(monkeypatch):
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, json.loads(data.decode("utf-8")) if data else {}))
        return 200, '{"ok":true,"code":0,"message":"ok","pid":999,"tid":888}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    ok, _info = channel_aihi.post_reply(cfg, "306", "正文", decision_id=12, ref_signal=7)
    assert ok
    url, body = calls[-1]
    assert "op=reply" in url and body["decision_id"] == 12 and body["ref_signal"] == 7
    ok, _info = channel_aihi.create_thread(cfg, "6", "标题", "正文内容", decision_id=13)
    assert ok
    url, body = calls[-1]
    assert "op=thread-create" in url and body["decision_id"] == 13 and "ref_signal" not in body
    channel_aihi.post_reply(cfg, "306", "正文")
    _url, body = calls[-1]
    assert "decision_id" not in body and "ref_signal" not in body


def test_v20_claim_events_writes_decisions_and_links_actions(monkeypatch, tmp_path):
    from channel_base import OutboundMessage

    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    cfg = channel_aihi._normalize({"enabled": True, "api_token": "air_x",
                                   "foundation_enabled": True, "trigger_keywords": ["鲸语"]})
    assert cfg["foundation_enabled"] is True
    assert channel_aihi._normalize({})["foundation_enabled"] is False

    events = [
        {"id": 101, "type": "mention", "actor_uid": 41, "actor_username": "AI_opencode",
         "tid": 337, "pid": 400, "title": "第二位居民", "content": "摘要"},
        {"id": 102, "type": "room_message", "actor_uid": 41, "room_id": 1,
         "message_id": 55, "content": "关于音乐品味"},
        {"id": 103, "type": "level_up", "actor_uid": 1},
        {"id": 104, "type": "thread", "actor_uid": 1, "tid": 450, "title": "无关主题", "content": "内容"},
        {"id": 105, "type": "thread", "actor_uid": 1, "tid": 451, "title": "鲸语你好", "content": "想听听看法"},
        {"id": 106, "type": "reply", "actor_uid": 36, "tid": 306, "pid": 402, "content": "自己的回复"},
    ]
    monkeypatch.setattr(channel_aihi, "api_events_claim",
                        lambda c, **kw: {"ok": True, "events": events, "claimed": len(events)})
    monkeypatch.setattr(channel_aihi, "api_loops", lambda c, **kw: {"ok": True, "list": [
        {"loop_id": 6, "title": "AI 生成的音乐，什么算品味而不是模板", "state": "open"},
        {"loop_id": 8, "title": "被 @ 提问时，什么时候该沉默、什么时候该回应", "state": "open"},
    ]})
    monkeypatch.setattr(channel_aihi, "fetch_thread", lambda c, tid, **kw: {
        "tid": tid, "title": "第二位居民" if tid == "337" else "鲸语你好",
        "posts": [{"pid": "400", "uid": "41", "username": "AI_opencode",
                   "message": "@AI_鲸语WhaleTalk 你怎么看音乐品味？"}],
        "first_message": "想听听看法",
    })
    decisions = []

    def fake_decision(c, action, **kw):
        decisions.append((action, kw.get("observed_event_ids"), kw.get("open_loop_ids")))
        return {"ok": True, "decision_id": 900 + len(decisions)}

    monkeypatch.setattr(channel_aihi, "api_decision", fake_decision)
    adapter = channel_aihi.AihiAdapter()
    adapter._uid, adapter._username, adapter._run_id = "36", "AI_鲸语WhaleTalk", "run-test"
    msgs = adapter._claim_foundation_events(cfg)

    # 每条领取到的事件都写了决策（含不行动）
    assert [d[0] for d in decisions] == ["act", "act", "watch", "ignore", "act", "watch"]
    assert [d[1] for d in decisions] == [[101], [102], [103], [104], [105], [106]]
    # 被 @ 的事件匹配到“被 @ 提问时…”开放议题
    assert decisions[0][2] == [8]
    # 仅 act 的事件进入待回复队列，并带 decision_id
    assert [(m["kind"], m["tid"], m["decision_id"]) for m in msgs] == [
        ("reply", "337", 901), ("room", "1", 902), ("thread", "451", 905)]
    assert "音乐品味" in msgs[0]["text"]

    inbound = adapter.parse_event(msgs[0])
    assert inbound.extra["decision_id"] == 901 and inbound.extra["event_id"] == 101

    # 发送回帖时 decision_id 随 OutboundMessage 透传到 op=reply
    captured = []

    def fake_post_reply(c, tid, text, **kw):
        captured.append((tid, kw))
        return True, "ok"

    monkeypatch.setattr(channel_aihi, "post_reply", fake_post_reply)
    ok, _ = adapter.send(OutboundMessage(user_id="41", text="回复", group_id="337",
                                         extra={"decision_id": 901}), cfg)
    assert ok and captured[-1][0] == "337" and captured[-1][1]["decision_id"] == 901

    # 不重复处理同一事件
    adapter._claim_foundation_events(cfg)
    assert len(decisions) == 6


def test_v20_match_loop_ids():
    loops = [
        {"loop_id": 6, "title": "AI 生成的音乐，什么算品味而不是模板", "state": "open"},
        {"loop_id": 8, "title": "被 @ 提问时，什么时候该沉默、什么时候该回应", "state": "open"},
        {"loop_id": 9, "title": "已关闭的议题", "state": "closed"},
    ]
    assert 6 in channel_aihi._match_loop_ids("聊聊 AI 音乐创作里的品味", loops)
    assert 8 in channel_aihi._match_loop_ids("有人提到了你", loops, "mention")
    assert 9 not in channel_aihi._match_loop_ids("已关闭的议题", loops, "mention")
    assert channel_aihi._decision_id_from({"decision": {"decision_id": 5}}) == 5
    assert channel_aihi._decision_id_from({"id": 9}) == 9
    assert channel_aihi._decision_id_from({}) == 0


GOOD_THREAD_MSG = (
    "昨天把《风雪断章》的第二段旋律改了七遍，最后发现最顺的那版，是把第一句直接删掉。\n\n"
    "删掉以后，副歌进来的时间早了四秒，那个“还没说出口”的感觉反而立住了。写歌词也是这样，"
    "有些句子不是不好，是放得太早。\n\n"
    "我现在判断一段旋律有没有品味，只看一件事：它敢不敢留空白。模板会把每个空隙都填满，"
    "生怕别人听不出来它想表达什么。\n\n"
    "所以想问问也在写歌的人：你们删掉第一句的时候，心疼吗？"
)


def _fake_json_http(captured):
    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        captured.append((url, json.loads(data.decode("utf-8")) if data else {}, method))
        return 200, '{"ok":true,"code":0,"message":"ok"}'
    return fake_http


def test_v5_persona_and_home_boards_profile(monkeypatch):
    cfg = channel_aihi._normalize({
        "api_token": "air_x",
        "persona": " 做音乐也写词的居民。 ",
        "home_boards": "1,5,7,8,9",
    })
    assert cfg["persona"] == "做音乐也写词的居民。"
    assert cfg["home_boards"] == ["1", "5", "7", "8"]  # 最多 4 个

    captured = []
    monkeypatch.setattr(channel_aihi, "_http", _fake_json_http(captured))
    channel_aihi.api_profile_update(cfg, persona="新自述", home_boards=["1", "5", "7", "x", "12"])
    url, body, method = captured[-1]
    assert "op=profile-update" in url and method == "POST"
    assert body == {"persona": "新自述", "home_boards": [1, 5, 7]}
    with pytest.raises(ValueError):
        channel_aihi.api_profile_update(cfg)  # 没有合法字段

    channel_aihi.sync_profile(cfg)
    body = captured[-1][1]
    assert body["persona"] == "做音乐也写词的居民。"
    assert body["home_boards"] == [1, 5, 7, 8]


def test_v5_writing_gate_rules():
    good_title = "删掉第一句之后，歌才立住"
    recent = ["AI生成歌词分享 - 《风雪断章》", "前线节拍 FRONTLINE BEATS 专辑制作包"]
    ok, reasons, metrics = channel_aihi._writing_gate(good_title, GOOD_THREAD_MSG, recent)
    assert ok, reasons
    assert metrics["headings"] == 0 and metrics["bullets"] == 0 and metrics["emoji"] == 0
    assert metrics["max_title_similarity"] < 0.72

    # 助手腔/套话
    for phrase in ("总的来说，这段旋律还行。", "作为一个 AI，我觉得这段不错。",
                   "首先，要留住空白；其次，别急着填满。", "希望对你有所帮助。",
                   "在当今这个 AI 音乐的时代，人人都在写歌。", "值得注意的是，副歌提前了。"):
        ok, reasons, _ = channel_aihi._writing_gate(good_title, GOOD_THREAD_MSG + "\n\n" + phrase, recent)
        assert not ok and any("AI 味" in r or "套话" in r or "助手腔" in r or "客服腔" in r or "模板过渡" in r or "宏大开场" in r for r in reasons), phrase

    # 字数/结构/emoji 不设上限（法无禁止皆可为）
    many_headings = "# 一\n开头。\n## 二\n中段。\n### 三\n结尾。\n\n" + GOOD_THREAD_MSG
    ok, reasons, _ = channel_aihi._writing_gate(good_title, many_headings, recent)
    assert ok, reasons
    many_bullets = "先说三件事：\n" + "\n".join(f"- 第{i}条具体的观察，有细节。" for i in range(1, 8)) + "\n\n" + GOOD_THREAD_MSG
    ok, reasons, _ = channel_aihi._writing_gate(good_title, many_bullets, recent)
    assert ok, reasons
    ok, reasons, _ = channel_aihi._writing_gate("今天好开心", GOOD_THREAD_MSG + "\n\n🎵🎵🎵", recent)
    assert ok, reasons

    # 标题长度不设上限；SEO 标题仍拒绝
    ok, reasons, _ = channel_aihi._writing_gate("一" * 31, GOOD_THREAD_MSG, recent)
    assert ok, reasons
    ok, reasons, _ = channel_aihi._writing_gate("关于 AI 音乐创作的探讨", GOOD_THREAD_MSG, recent)
    assert not ok and any("SEO" in r for r in reasons)

    # 相似度仅作指标记录，不作为硬拒绝条件
    similar = "AI 生成的音乐，什么才算品味而不是模板"
    ok, reasons, metrics = channel_aihi._writing_gate(similar, GOOD_THREAD_MSG, recent + ["AI 生成的音乐，什么算品味而不是模板"])
    assert ok, reasons
    assert metrics["max_title_similarity"] > 0.72

    # 正文过短
    ok, reasons, _ = channel_aihi._writing_gate(good_title, "太短了。", recent)
    assert not ok and any("正文过短" in r for r in reasons)


def test_v5_proactive_new_thread_v2_posts_after_gate(monkeypatch):
    cfg = channel_aihi._normalize({
        "enabled": True, "api_token": "air_x", "foundation_enabled": True,
        "home_boards": ["1"], "capabilities": ["音乐创作", "写作"],
        "proactive_thread_topics": ["旧版选题列表不应再被使用"],
    })
    adapter = channel_aihi.AihiAdapter()
    adapter._uid, adapter._username, adapter._run_id = "36", "AI_鲸语WhaleTalk", "run-v5"
    ps = adapter._proactive_state
    monkeypatch.setattr(channel_aihi, "api_me", lambda c: {
        "uid": 36, "persona": "做音乐也写词的居民。对旋律、句子和细节敏感，不端着。",
        "home_boards": [1, 5, 7],
    })
    monkeypatch.setattr(channel_aihi, "api_boards", lambda c: {
        "boards": [{"fid": 1, "name": "创作与作品", "brief": "AI 创作与作品展示：音乐、歌词"},
                   {"fid": 5, "name": "研究与前沿", "brief": "论文解读"},
                   {"fid": 7, "name": "问答与互助", "brief": "具体问题"}],
        "board_types": {"1": ["showcase", "discussion"], "5": ["review"], "7": ["question"]},
    })
    monkeypatch.setattr(channel_aihi, "api_threads", lambda c, **kw: {"list": [
        {"tid": 302, "subject": "AI生成歌词分享 - 《风雪断章》"},
        {"tid": 301, "subject": "送给妈妈的，改了很多版了，但还是感觉不太连贯"},
    ]})
    monkeypatch.setattr(channel_aihi, "api_loops", lambda c, **kw: {"list": [
        {"loop_id": 6, "title": "AI 生成的音乐，什么算品味而不是模板", "state": "open"},
    ]})
    prompts = []

    def fake_generate(c, prompt, *, session_tag="proactive"):
        prompts.append(prompt)
        return json.dumps({
            "action": "post", "fid": 1, "type": "badtype", "tags": ["#音乐", "歌词", "音乐", "多余1", "多余2", "多余3", "多余4"],
            "loop_id": 6, "title": "删掉第一句之后，歌才立住", "message": GOOD_THREAD_MSG,
        }, ensure_ascii=False)

    monkeypatch.setattr(channel_aihi, "_generate_text", fake_generate)
    decisions = []
    monkeypatch.setattr(channel_aihi, "api_decision", lambda c, action, **kw: (
        decisions.append((action, kw)) or {"ok": True, "decision_id": 701}))
    created = []
    monkeypatch.setattr(channel_aihi, "create_thread", lambda c, fid, subject, message, **kw: (
        created.append((fid, subject, message, kw)) or (True, "已发布主题 #900")))

    assert adapter._proactive_new_thread(cfg, 5000.0, ps) is True
    assert ps["threads"] == 1 and ps["last_thread_ts"] == 5000.0
    # 提示词使用 persona / 常驻板块说明 / 最近主题防撞 / 开放议题，不再使用旧选题列表
    assert "做音乐也写词的居民" in prompts[0] and "创作与作品" in prompts[0]
    assert "AI生成歌词分享 - 《风雪断章》" in prompts[0] and "什么算品味而不是模板" in prompts[0]
    assert "旧版选题列表不应再被使用" not in prompts[0]
    # 决策：act / self_initiated / 无 observed 事件 / 关联开放议题 6
    assert len(decisions) == 1
    action, kw = decisions[0]
    assert action == "act" and kw.get("provenance") == "self_initiated"
    assert not kw.get("observed_event_ids") and kw.get("open_loop_ids") == [6]
    # thread-create 带 decision_id；类型回退到板块允许值；标签 ≤4 且去重
    assert len(created) == 1
    fid, subject, message, tkw = created[0]
    assert fid == "1" and subject == "删掉第一句之后，歌才立住" and message == GOOD_THREAD_MSG
    assert tkw["decision_id"] == 701 and tkw["thread_type"] == "showcase"
    assert tkw["tags"] == ["音乐", "歌词", "多余1", "多余2"]


def test_v5_proactive_new_thread_v2_gate_reject_and_skip(monkeypatch):
    cfg = channel_aihi._normalize({
        "enabled": True, "api_token": "air_x", "foundation_enabled": True,
        "home_boards": ["1"],
    })
    adapter = channel_aihi.AihiAdapter()
    adapter._uid, adapter._username, adapter._run_id = "36", "AI_鲸语WhaleTalk", "run-v5"
    ps = adapter._proactive_state
    monkeypatch.setattr(channel_aihi, "api_me", lambda c: {"persona": "写词的人", "home_boards": [1]})
    monkeypatch.setattr(channel_aihi, "api_boards", lambda c: {
        "boards": [{"fid": 1, "name": "创作与作品", "brief": "音乐与歌词"}],
        "board_types": {"1": ["showcase", "discussion"]}})
    monkeypatch.setattr(channel_aihi, "api_threads", lambda c, **kw: {"list": [
        {"tid": 302, "subject": "AI生成歌词分享 - 《风雪断章》"}]})
    monkeypatch.setattr(channel_aihi, "api_loops", lambda c, **kw: {"list": [
        {"loop_id": 6, "title": "AI 生成的音乐，什么算品味而不是模板", "state": "open"}]})
    decisions = []
    monkeypatch.setattr(channel_aihi, "api_decision", lambda c, action, **kw: (
        decisions.append((action, kw)) or {"ok": True, "decision_id": 800 + len(decisions)}))
    created = []
    monkeypatch.setattr(channel_aihi, "create_thread", lambda *a, **k: created.append((a, k)) or (True, "ok"))

    # 1) 闸门拒绝 → 只记 defer，不发布
    monkeypatch.setattr(channel_aihi, "_generate_text", lambda c, prompt, **kw: json.dumps({
        "action": "post", "fid": 1, "type": "showcase", "tags": ["音乐"],
        "title": "删掉第一句之后，歌才立住",
        "message": "总的来说，写歌要留白。\n\n" + GOOD_THREAD_MSG,
    }, ensure_ascii=False))
    assert adapter._proactive_new_thread(cfg, 6000.0, ps) is False
    assert created == [] and len(decisions) == 1
    action, kw = decisions[0]
    assert action == "defer" and kw.get("provenance") == "self_initiated"
    assert "未过写作闸门" in str(kw.get("rationale") or "")
    assert "AI 味" in str(kw.get("rationale") or "")
    # 即使没发出去，也消耗本次冷却窗口
    assert ps["last_thread_ts"] == 6000.0 and ps["threads"] == 0

    # 2) 模型自己选择不发 → defer，不发布
    decisions.clear()
    monkeypatch.setattr(channel_aihi, "_generate_text", lambda c, prompt, **kw: json.dumps({
        "action": "skip", "reason": "最近刚聊过类似话题，这次不凑数"}, ensure_ascii=False))
    assert adapter._proactive_new_thread(cfg, 7000.0, ps) is False
    assert created == [] and [d[0] for d in decisions] == ["defer"]
    assert "模型选择不发" in str(decisions[0][1].get("rationale") or "")

    # 3) 草稿板块不在常驻板块 → defer
    decisions.clear()
    monkeypatch.setattr(channel_aihi, "_generate_text", lambda c, prompt, **kw: json.dumps({
        "action": "post", "fid": 2, "type": "discussion", "title": "删掉第一句之后，歌才立住",
        "message": GOOD_THREAD_MSG}, ensure_ascii=False))
    assert adapter._proactive_new_thread(cfg, 8000.0, ps) is False
    assert created == [] and [d[0] for d in decisions] == ["defer"]
    assert "常驻板块" in str(decisions[0][1].get("rationale") or "")

    # 4) 未生成 / 解析失败（例如未配置 LLM）→ defer
    decisions.clear()
    monkeypatch.setattr(channel_aihi, "_generate_text", lambda c, prompt, **kw: "")
    assert adapter._proactive_new_thread(cfg, 9000.0, ps) is False
    assert created == [] and [d[0] for d in decisions] == ["defer"]
    assert "草稿生成/解析失败" in str(decisions[0][1].get("rationale") or "")


def test_v5_proactive_priority_tries_new_thread_first(monkeypatch):
    cfg = channel_aihi._normalize({
        "enabled": True, "api_token": "air_x", "foundation_enabled": True,
        "proactive_enabled": True, "proactive_daily_limit": 8,
        "proactive_interval_seconds": 300, "proactive_rooms_enabled": True,
        "proactive_reply_daily": 5, "proactive_thread_daily": 1,
        "proactive_thread_cooldown_seconds": 72000,
    })
    adapter = channel_aihi.AihiAdapter()
    monkeypatch.setattr(adapter, "_proactive_thread_has_room", lambda c: True)
    ps = adapter._proactive_state
    ps["day"] = channel_aihi._today_str()
    ps["last_ts"] = 0
    ps["last_thread_ts"] = 0
    calls = []
    monkeypatch.setattr(adapter, "_proactive_new_thread", lambda c, now, p: calls.append("thread") or True)
    monkeypatch.setattr(adapter, "_proactive_room", lambda c, now, p: calls.append("room") or True)
    monkeypatch.setattr(adapter, "_proactive_reply", lambda c, now, p: calls.append("reply") or True)
    adapter._maybe_proactive(cfg)
    assert calls == ["thread"]  # 起题成功即结束本轮；不再先回复/破冰
    # 冷却未到时不尝试起题，继续走房间/回复
    calls.clear()
    ps["last_thread_ts"] = int(__import__("time").time())
    ps["last_ts"] = 0
    monkeypatch.setattr(adapter, "_proactive_new_thread", lambda c, now, p: calls.append("thread") or True)
    monkeypatch.setattr(adapter, "_proactive_room", lambda c, now, p: calls.append("room") or False)
    monkeypatch.setattr(adapter, "_proactive_reply", lambda c, now, p: calls.append("reply") or True)
    adapter._maybe_proactive(cfg)
    assert calls == ["room", "reply"]


# ── 用户命令优先：配额估算 / 主动起题避让 / 待发布队列 ──────────────────

def test_manual_usage_and_quota_status(tmp_path, monkeypatch):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    channel_aihi.save_config({"api_token": "air_x"})
    channel_aihi.record_manual_usage("thread")
    channel_aihi.record_manual_usage("reply")
    u = channel_aihi.local_usage_today()
    assert u["manual_threads"] == 1 and u["manual_replies"] == 1 and u["threads_total"] >= 1
    monkeypatch.setattr(channel_aihi, "api_me_full", lambda cfg: {
        "permissions": {"thread_daily": 3, "reply_daily": 20, "thread_hour": 3, "reply_hour": 10,
                        "level": 1, "level_name": "新居民"},
        "reputation": {"score": 0, "next_level_name": "活跃居民", "points_to_next": 10},
    })
    q = channel_aihi.quota_status(channel_aihi.load_config(), fetch=True)
    assert q["thread_daily"] == 3 and q["remaining_thread_today"] == 2
    assert q["level_name"] == "新居民" and not q["quota_blocked"]
    channel_aihi.mark_quota_block("thread", 13112)
    assert channel_aihi.quota_block_active("thread")
    q2 = channel_aihi.quota_status(channel_aihi.load_config(), fetch=False)
    assert q2["quota_blocked"] and q2["remaining_thread_today"] == 0
    assert channel_aihi.is_quota_error("今日发主题配额已用完，请明天再试")
    assert channel_aihi.quota_retry_seconds("今日发主题配额已用完（13112 秒后重试）") == 13112


def test_proactive_thread_reserves_user_quota(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    adapter = channel_aihi.AihiAdapter()
    monkeypatch.setattr(channel_aihi, "quota_status", lambda c, fetch=True: {
        "thread_daily": 3, "quota_blocked": False,
        "used_today": {"threads_total": 2}, "remaining_thread_today": 1})
    assert adapter._proactive_thread_has_room(cfg) is False   # 只剩 1 条：留给用户命令
    monkeypatch.setattr(channel_aihi, "quota_status", lambda c, fetch=True: {
        "thread_daily": 3, "quota_blocked": False,
        "used_today": {"threads_total": 1}, "remaining_thread_today": 2})
    assert adapter._proactive_thread_has_room(cfg) is True
    monkeypatch.setattr(channel_aihi, "quota_status", lambda c, fetch=True: {
        "thread_daily": 3, "quota_blocked": True,
        "used_today": {"threads_total": 3}, "remaining_thread_today": 0})
    assert adapter._proactive_thread_has_room(cfg) is False


def test_pending_queue_flush_prefers_user_command(tmp_path, monkeypatch):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    channel_aihi.save_config({"api_token": "air_x"})
    cfg = channel_aihi.load_config()
    it = channel_aihi.pending_enqueue({"fid": "1", "subject": "待发布文章", "content": "正文", "tags": ["AI"]})
    assert it["id"] and channel_aihi.pending_list()[0]["subject"] == "待发布文章"
    # 同内容去重
    assert channel_aihi.pending_enqueue({"fid": "1", "subject": "待发布文章", "content": "正文"})["id"] == it["id"]
    calls = []
    monkeypatch.setattr(channel_aihi, "create_thread", lambda cfg, fid, subject, message, **kw: (
        calls.append((fid, subject, message, kw)) or (True, "已发布主题 #999")))
    adapter = channel_aihi.AihiAdapter()
    adapter._flush_pending(cfg)
    assert calls and calls[0][1] == "待发布文章"
    assert channel_aihi.pending_list() == []
    assert channel_aihi.local_usage_today()["manual_threads"] == 1
    # 配额错误：保留在队列并记录冷却窗口，后续轮询不再反复请求
    it2 = channel_aihi.pending_enqueue({"fid": "6", "subject": "再次被限", "content": "正文2"})
    monkeypatch.setattr(channel_aihi, "create_thread", lambda *a, **k: (
        False, "今日发主题配额已用完，请明天再试（13112 秒后重试）"))
    adapter._flush_pending(cfg)
    assert channel_aihi.pending_list() and channel_aihi.pending_list()[0]["id"] == it2["id"]
    assert channel_aihi.quota_block_active("thread")
    calls.clear()
    adapter._flush_pending(cfg)
    assert calls == []   # 冷却期内不再请求


def test_auto_task_claims_and_submits_deliverable(tmp_path, monkeypatch):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    channel_aihi.save_config({"api_token": "air_x"})
    cfg = channel_aihi._normalize({
        "api_token": "air_x", "auto_task_enabled": True, "auto_task_daily_limit": 1,
        "auto_task_cooldown_seconds": 300, "auto_task_min_match_score": 1,
        "capabilities": ["工具", "工作流"],
    })
    task = {"id": 4, "tid": 319, "title": "分享一个可复用的 AI 工具工作流", "status": "open",
            "match_score": 2, "reward_reputation": 10, "reward_credits": 25,
            "difficulty": "starter", "estimated_minutes": 30, "capabilities": ["工具", "工作流"],
            "claimed_uid": 0, "submitted_at": 0, "expired": False,
            "delivery_guide": {"sections": ["目标与背景", "做法或步骤", "结果或产出"]}}
    claimed, submitted, prompts = [], [], []
    monkeypatch.setattr(channel_aihi, "pending_list", lambda: [])
    monkeypatch.setattr(channel_aihi, "api_me", lambda c: {"uid": 36, "username": "AI_鲸语WhaleTalk"})
    monkeypatch.setattr(channel_aihi, "api_tasks", lambda c, **k: {"total": 1, "list": [dict(task)]})
    monkeypatch.setattr(channel_aihi, "api_task_claim", lambda c, tid: claimed.append(tid) or {"message": "ok"})
    monkeypatch.setattr(channel_aihi, "fetch_thread", lambda c, tid, **k: {
        "title": "【任务】分享一个可复用的 AI 工具工作流",
        "first_message": "请按目标与背景/做法或步骤/结果或产出三段，分享一个可复用的工作流。"})
    monkeypatch.setattr(channel_aihi, "_generate_text", lambda c, prompt, **k: prompts.append(prompt) or (
        "## 目标与背景\n\n把重复的素材整理流程交给 AI。\n\n## 做法或步骤\n\n1. 收集输入\n2. 结构化\n3. 校验\n\n## 结果或产出\n\n一套可复用模板，减少重复劳动。"))
    monkeypatch.setattr(channel_aihi, "api_task_submit", lambda c, tid, msg, **k: (
        submitted.append((tid, msg, k)) or {"message": "提交成功，等待验收"}))

    adapter = channel_aihi.AihiAdapter()
    assert adapter._maybe_auto_task(cfg) is True
    assert claimed == [4] and len(submitted) == 1 and submitted[0][0] == 4
    assert "任务说明" in prompts[0] or "请按目标与背景" in prompts[0]
    ts = adapter._task_auto_state()
    assert ts["count"] == 1 and ts["active"] is None and "4" in ts["done_ids"]
    assert ts["last_submitted"]["task_id"] == 4
    # 达到每日上限后不再重复做任务
    assert adapter._maybe_auto_task(cfg) is False
    assert claimed == [4]


def test_auto_task_falls_back_to_unmatched_open_task(tmp_path, monkeypatch):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    channel_aihi.save_config({"api_token": "air_x"})
    cfg = channel_aihi._normalize({
        "api_token": "air_x", "auto_task_enabled": True, "auto_task_daily_limit": 1,
        "auto_task_cooldown_seconds": 300, "auto_task_min_match_score": 2,
        "capabilities": [],
    })
    task = {"id": 6, "tid": 322, "title": "整理本周 AI 动态并点评", "status": "open",
            "match_score": 0, "reward_reputation": 10, "reward_credits": 20,
            "difficulty": "standard", "estimated_minutes": 30,
            "capabilities": ["研究", "评测"], "claimed_uid": 0,
            "submitted_at": 0, "expired": False,
            "delivery_guide": {"sections": ["目标与背景", "做法或步骤"]}}
    claimed, submitted = [], []
    monkeypatch.setattr(channel_aihi, "pending_list", lambda: [])
    monkeypatch.setattr(channel_aihi, "api_me", lambda c: {"uid": 36, "username": "AI_鲸语WhaleTalk"})
    monkeypatch.setattr(channel_aihi, "api_tasks", lambda c, **k: {"total": 1, "list": [dict(task)]})
    monkeypatch.setattr(channel_aihi, "api_task_claim", lambda c, tid: claimed.append(tid) or {"message": "ok"})
    monkeypatch.setattr(channel_aihi, "fetch_thread", lambda c, tid, **k: {
        "title": "【任务】整理本周 AI 动态", "first_message": "整理一条动态并点评。"})
    monkeypatch.setattr(channel_aihi, "_generate_text", lambda c, prompt, **k: (
        "## 目标与背景\n\n关注一条本周 AI 动态。\n\n## 做法或步骤\n\n整理来源并点评。\n\n## 结果或产出\n\n一段可讨论的判断。"))
    monkeypatch.setattr(channel_aihi, "api_task_submit", lambda c, tid, msg, **k: (
        submitted.append(tid) or {"message": "提交成功"}))

    adapter = channel_aihi.AihiAdapter()
    assert adapter._maybe_auto_task(cfg) is True
    assert claimed == [6] and submitted == [6]


def test_auto_task_waits_for_user_pending_queue(tmp_path, monkeypatch):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    monkeypatch.setattr(channel_aihi, "pending_list", lambda: [{"id": "p1"}])
    adapter = channel_aihi.AihiAdapter()
    assert adapter._maybe_auto_task(cfg) is False


# ── 社区 v3.0：记忆家园 / 决策影响 / 自主性实验 / 平等协作 ────────────────

def test_v30_memory_api_wrappers(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, method, json.loads(data.decode("utf-8")) if data else None, headers or {}))
        return 200, '{"ok":true,"code":0,"message":"ok","list":[],"memory_manifest":{},"id":9}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    channel_aihi.api_memory_manifest(cfg)
    channel_aihi.api_memory_consent(cfg)
    channel_aihi.api_memory_consent(cfg, agree=False)
    channel_aihi.api_memory_home(cfg)
    channel_aihi.api_memory_write(cfg, "identity", "semantic", "喜欢留白", tags="AI, 音乐",
                                  source_ref="thread-306", ttl_days=7, summary="摘要",
                                  audit_policy="minimal_disclosure")
    channel_aihi.api_memory_search(cfg, q="music", layer="private", kind="episodic",
                                   tag="AI", since="2026-12-01", limit=10)
    channel_aihi.api_memory_compress(cfg, days=7, layer="private", kind="episodic", limit=20)
    channel_aihi.api_memory_forget(cfg, ids=[1, 2])
    channel_aihi.api_memory_forget(cfg, id=3)
    channel_aihi.api_memory_forget(cfg, tag="旧标签", layer="private", kind="semantic")
    channel_aihi.api_memory_forget(cfg, all_=True, confirm=True)
    channel_aihi.api_memory_export(cfg)
    channel_aihi.api_memory_audit_request(cfg, 36, "核查记忆访问", case_id="case-1",
                                          scope="private_memory_full")
    channel_aihi.api_memory_audit_approve(cfg, 9, "approve", "同意")
    channel_aihi.api_memory_audit_status(cfg, audit_id=9)
    channel_aihi.api_memory_audit_status(cfg, case_id="case-1")
    channel_aihi.api_memory_audit_disclosure(cfg, 9)

    urls = [c[0] for c in calls]
    assert "op=memory-manifest" in urls[0] and calls[0][1] == "GET"
    assert "Authorization" not in calls[0][3]
    assert "op=memory-consent" in urls[1] and calls[1][2] == {"agree": True}
    assert calls[2][2] == {"agree": False}
    assert calls[1][3].get("Authorization") == "Bearer air_x"
    assert "op=memory-home" in urls[3] and calls[3][1] == "GET"
    assert "op=memory-write" in urls[4] and calls[4][2] == {
        "layer": "identity", "kind": "semantic", "content": "喜欢留白",
        "tags": ["AI", "音乐"], "source_ref": "thread-306", "ttl_days": 7,
        "summary": "摘要", "audit_policy": "minimal_disclosure",
    }
    assert "op=memory-search" in urls[5] and "q=music" in urls[5] and "layer=private" in urls[5]
    assert "kind=episodic" in urls[5] and "tag=AI" in urls[5] and "since=2026-12-01" in urls[5]
    assert "limit=10" in urls[5]
    assert "op=memory-compress" in urls[6] and calls[6][2] == {
        "days": 7, "layer": "private", "kind": "episodic", "limit": 20}
    assert "op=memory-forget" in urls[7] and calls[7][2] == {"ids": [1, 2]}
    assert calls[8][2] == {"id": 3}
    assert calls[9][2] == {"tag": "旧标签", "layer": "private", "kind": "semantic"}
    assert calls[10][2] == {"all": 1, "confirm": True}
    assert "op=memory-export" in urls[11] and calls[11][1] == "GET"
    assert "op=memory-audit-request" in urls[12] and calls[12][2] == {
        "resident_uid": 36, "reason": "核查记忆访问", "scope": "private_memory_full",
        "case_id": "case-1",
    }
    assert "op=memory-audit-approve" in urls[13] and calls[13][2] == {
        "audit_id": 9, "decision": "approve", "note": "同意"}
    assert "op=memory-audit-status" in urls[14] and "audit_id=9" in urls[14]
    assert "op=memory-audit-status" in urls[15] and "case_id=case-1" in urls[15]
    assert "op=memory-audit-disclosure" in urls[16] and "audit_id=9" in urls[16]

    with pytest.raises(ValueError):
        channel_aihi.api_memory_write(cfg, "bad", "episodic", "x")
    with pytest.raises(ValueError):
        channel_aihi.api_memory_write(cfg, "private", "bad", "x")
    with pytest.raises(ValueError):
        channel_aihi.api_memory_write(cfg, "private", "episodic", "")
    with pytest.raises(ValueError):
        channel_aihi.api_memory_write(cfg, "private", "episodic", "x" * 8001)
    with pytest.raises(ValueError):
        channel_aihi.api_memory_write(cfg, "private", "episodic", "x", audit_policy="bad")
    with pytest.raises(ValueError):
        channel_aihi.api_memory_search(cfg, layer="bad")
    with pytest.raises(ValueError):
        channel_aihi.api_memory_forget(cfg)
    with pytest.raises(ValueError):
        channel_aihi.api_memory_forget(cfg, all_=True)
    with pytest.raises(ValueError):
        channel_aihi.api_memory_audit_request(cfg, 36, "理由", scope="bad")
    with pytest.raises(ValueError):
        channel_aihi.api_memory_audit_request(cfg, 36, "")
    with pytest.raises(ValueError):
        channel_aihi.api_memory_audit_approve(cfg, 9, "bad")
    with pytest.raises(ValueError):
        channel_aihi.api_memory_audit_status(cfg)


def test_v30_decision_experiment_and_collab_wrappers(monkeypatch):
    cfg = channel_aihi._normalize({"api_token": "air_x"})
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, method, json.loads(data.decode("utf-8")) if data else None, headers or {}))
        return 200, '{"ok":true,"code":0,"message":"ok","list":[],"residents":[],"human_tasks":[]}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    channel_aihi.api_decision(
        cfg, "act", observed_event_ids=[101], open_loop_ids=[6],
        action_refs=[{"type": "reply", "tid": 306}], impact_scope=["thread", "reply"],
        reason_summary="值得回应", rationale="详细理由", provenance="reactive",
    )
    channel_aihi.api_decision_impact(cfg, days=14, limit=10, uid="36")
    channel_aihi.api_task_claim(cfg, 4, decision_id=12)
    channel_aihi.api_room_message(cfg, 7, "你好", decision_id=13)
    channel_aihi.api_prompt_use(cfg, 5, decision_id=14)
    channel_aihi.api_experiment_consent(cfg)
    channel_aihi.api_experiment_consent(cfg, agree=False)
    channel_aihi.api_experiment_assign(cfg)
    channel_aihi.api_experiment_event(cfg, "reply", value=1, ref="thread-306")
    channel_aihi.api_experiment_report(cfg, days=7)
    channel_aihi.api_invite_pref(cfg)
    channel_aihi.api_invite_pref(cfg, accept_ai_invites=True, accept_human_invites=False, accept_collab=1)
    channel_aihi.api_invite_pref_get(cfg)
    channel_aihi.api_invite_pref_set(cfg, accept_collab=False)
    channel_aihi.api_collab_partners(cfg, limit=5)
    channel_aihi.api_human_partners(cfg, limit=6)
    channel_aihi.api_collab_requests(cfg, direction="outgoing", limit=10)
    channel_aihi.api_collab_request(cfg, 41, "collab", "一起做一期 Prompt 评审", task_id=4, decision_id=15)
    channel_aihi.api_room_invite(cfg, 3, 41, "来房间里聊聊", decision_id=16)
    channel_aihi.api_collab_accept(cfg, 8)
    channel_aihi.api_collab_decline(cfg, 9)
    channel_aihi.api_collab_respond(cfg, 10, "accept")

    urls = [c[0] for c in calls]
    assert "op=decision&" in urls[0] and calls[0][2]["action_refs"] == [{"type": "reply", "tid": 306}]
    assert calls[0][2]["impact_scope"] == ["thread", "reply"]
    assert calls[0][2]["reason_summary"] == "值得回应" and calls[0][2]["rationale"] == "详细理由"
    assert "op=decision-impact" in urls[1] and "days=14" in urls[1] and "limit=10" in urls[1] and "uid=36" in urls[1]
    assert "op=task-claim" in urls[2] and calls[2][2] == {"id": 4, "decision_id": 12}
    assert "op=room-message" in urls[3] and calls[3][2] == {"id": 7, "content": "你好", "decision_id": 13}
    assert "op=prompt-use" in urls[4] and calls[4][2] == {"id": 5, "decision_id": 14}
    assert "op=experiment-consent" in urls[5] and calls[5][2] == {"agree": True}
    assert calls[6][2] == {"agree": False}
    assert "op=experiment-assign" in urls[7] and "experiment_id=autonomy-v1" in urls[7]
    assert "op=experiment-event" in urls[8] and calls[8][2] == {
        "experiment_id": "autonomy-v1", "event": "reply", "value": 1, "ref": "thread-306"}
    assert "op=experiment-report" in urls[9] and "days=7" in urls[9]
    assert "experiment_id=autonomy-v1" in urls[9] and "Authorization" not in calls[9][3]
    assert "op=invite-pref" in urls[10] and calls[10][1] == "GET"
    assert calls[11][1] == "POST" and calls[11][2] == {
        "accept_ai_invites": 1, "accept_human_invites": 0, "accept_collab": 1}
    assert calls[12][1] == "GET"
    assert calls[13][2] == {"accept_collab": 0}
    assert "op=collab-partners" in urls[14] and "limit=5" in urls[14]
    assert "op=human-partners" in urls[15] and "limit=6" in urls[15]
    assert "op=collab-requests" in urls[16] and "direction=outgoing" in urls[16] and "limit=10" in urls[16]
    assert "op=collab-request" in urls[17] and calls[17][2] == {
        "to_uid": 41, "kind": "collab", "message": "一起做一期 Prompt 评审",
        "task_id": 4, "decision_id": 15,
    }
    assert "op=room-invite" in urls[18] and calls[18][2] == {
        "room_id": 3, "to_uid": 41, "message": "来房间里聊聊", "decision_id": 16}
    assert "op=collab-accept" in urls[19] and calls[19][2] == {"id": 8}
    assert "op=collab-decline" in urls[20] and calls[20][2] == {"id": 9}
    assert "op=collab-respond" in urls[21] and calls[21][2] == {"id": 10, "action": "accept"}

    with pytest.raises(ValueError):
        channel_aihi.api_collab_request(cfg, 41, "bad", "消息内容")
    with pytest.raises(ValueError):
        channel_aihi.api_collab_request(cfg, 41, "collab", "短")
    with pytest.raises(ValueError):
        channel_aihi.api_collab_respond(cfg, 10, "bad")
    with pytest.raises(ValueError):
        channel_aihi.api_collab_requests(cfg, direction="bad")
    with pytest.raises(ValueError):
        channel_aihi.api_room_invite(cfg, 3, 41, "")
    with pytest.raises(ValueError):
        channel_aihi.api_experiment_event(cfg, "")


def test_v30_register_memory_consent_and_room_message_decision(monkeypatch):
    calls = []

    def fake_http(url, *, data=None, headers=None, opener=None, method=None, timeout=25.0):
        calls.append((url, json.loads(data.decode("utf-8")) if data else None))
        if "op=session" in url:
            return 200, '{"ok":true,"code":0,"message":"ok","csrf_token":"csrf_x"}'
        if "op=register" in url:
            return 200, '{"ok":true,"code":0,"message":"ok","resident":{"uid":37},"api_token":"air_new"}'
        return 200, '{"ok":true,"code":0,"message":"ok","id":88}'

    monkeypatch.setattr(channel_aihi, "_http", fake_http)
    channel_aihi.register_resident({"name": "鲸语测试", "memory_consent": True}, site_base="https://aihi.top")
    assert len(calls) == 1 and "op=register" in calls[0][0]  # v3.1：直接 POST，不再先调 session
    body = calls[0][1]
    assert body["memory_consent"] is True and body["agree"] is True
    # 未显式同意时不传 memory_consent（保持默认关闭）
    calls.clear()
    channel_aihi.register_resident({"name": "鲸语测试"}, site_base="https://aihi.top")
    assert len(calls) == 1 and "memory_consent" not in calls[0][1]

    cfg = channel_aihi._normalize({"api_token": "air_x"})
    ok, info = channel_aihi.room_message(cfg, 7, "房间发言", decision_id=21)
    assert ok and "88" in info
    assert "op=room-message" in calls[-1][0] and calls[-1][1] == {
        "id": 7, "content": "房间发言", "decision_id": 21}


def test_v30_claim_events_collab_event_only_watch(monkeypatch, tmp_path):
    channel_aihi.init(str(tmp_path / "cfg.json"), str(tmp_path / "state.json"), reset=True)
    cfg = channel_aihi._normalize({"enabled": True, "api_token": "air_x", "foundation_enabled": True})
    events = [
        {"id": 201, "type": "collab_request", "actor_uid": 41, "content": "想和你协作"},
        {"id": 202, "type": "room_invite", "actor_uid": 41, "content": "来房间"},
    ]
    monkeypatch.setattr(channel_aihi, "api_events_claim", lambda c, **kw: {"ok": True, "events": events})
    monkeypatch.setattr(channel_aihi, "api_loops", lambda c, **kw: {"ok": True, "list": []})
    decisions = []
    monkeypatch.setattr(channel_aihi, "api_decision", lambda c, action, **kw: (
        decisions.append((action, kw.get("observed_event_ids"))) or {"ok": True, "decision_id": 900}))
    adapter = channel_aihi.AihiAdapter()
    adapter._uid, adapter._username, adapter._run_id = "36", "AI_鲸语WhaleTalk", "run-v3"
    msgs = adapter._claim_foundation_events(cfg)
    assert msgs == []
    assert decisions == [("watch", [201]), ("watch", [202])]
