"""角色卡：存储 / 提示词拼装 / 会话绑定。

覆盖：
- 首次读取写入内置角色，且内置角色不可删除；
- 新建、更新、复制、删除；
- 角色提示词包含人设、示例、边界与安全规则；
- 对话模式用角色提示词替换基础提示，quiet_mode 下不注入；
- 会话元数据保留 persona_id。
"""
import context_providers as cp
import personas


def _init(tmp_path):
    personas.init(str(tmp_path / "personas.json"), reset=True)


def test_seed_builtin_personas(tmp_path):
    _init(tmp_path)
    items = personas.list_personas()
    assert len(items) >= 4
    assert any(p["id"] == "p_xiaojing" and p["builtin"] for p in items)
    assert any(p["id"] == "p_lyricist" and p["builtin"] and p["name"] == "专业作词人" for p in items)
    assert all(p["name"] for p in items)


def test_existing_file_gets_new_builtin_merged_without_touching_user_edits(tmp_path):
    """老用户的 personas.json 只有旧内置角色：升级后新增内置角色按 id 补缺并回写，不覆盖已有内容。"""
    import json

    p = tmp_path / "personas.json"
    old = {
        "version": 1,
        "personas": [
            {"id": "p_xiaojing", "name": "小鲸（我的改名）", "builtin": True, "tagline": "改过的设定"},
            {"id": "p_custom", "name": "自定义角色", "builtin": False},
        ],
    }
    p.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    personas.init(str(p), reset=True)

    items = personas.list_personas()
    ids = {x["id"] for x in items}
    assert "p_lyricist" in ids and "p_alan" in ids and "p_custom" in ids
    assert next(x for x in items if x["id"] == "p_xiaojing")["name"] == "小鲸（我的改名）"
    assert next(x for x in items if x["id"] == "p_lyricist")["name"] == "专业作词人"
    # 回写后文件里也包含新内置角色，且不会重复追加
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert sum(1 for x in saved["personas"] if x.get("id") == "p_lyricist") == 1
    assert len(saved["personas"]) == len(items)

    prompt = personas.build_prompt(personas.get_persona("p_lyricist"))
    assert "专业作词人" in prompt and "不冒充真人" in prompt and "原创" in prompt


def test_create_update_duplicate_delete(tmp_path):
    _init(tmp_path)
    created = personas.save_persona({
        "name": "测试角色",
        "avatar": "🧪",
        "tagline": "用于测试",
        "personality": "冷静",
    })
    assert created["id"].startswith("p_")
    assert personas.get_persona(created["id"])["name"] == "测试角色"

    updated = personas.save_persona({**created, "name": "测试角色改"})
    assert updated["id"] == created["id"]
    assert updated["created_at"] == created["created_at"]
    assert personas.get_persona(created["id"])["name"] == "测试角色改"

    dup = personas.duplicate_persona(created["id"])
    assert dup["id"] != created["id"]
    assert dup["name"].endswith("副本")
    assert dup["builtin"] is False

    assert personas.delete_persona(created["id"]) is True
    assert personas.get_persona(created["id"]) is None

    try:
        personas.delete_persona("p_xiaojing")
    except ValueError as e:
        assert "内置角色" in str(e)
    else:
        raise AssertionError("内置角色不应被删除")


def test_build_prompt_contains_card_and_guardrails(tmp_path):
    _init(tmp_path)
    p = personas.get_persona("p_xiaojing")
    prompt = personas.build_prompt(p)
    assert "小鲸" in prompt
    assert "温柔" in prompt
    assert "对话示例" in prompt
    assert "不冒充真人" in prompt
    assert "退出角色" in prompt
    assert personas.build_prompt(None) == ""


def test_persona_prompt_replaces_dialog_prompt():
    deps = {"dialog_prompt": "DIALOG", "persona_prompt": "PERSONA"}
    ctx = cp.Context(messages=[{"role": "user", "content": "hi"}], cfg={}, pure_chat=True, deps=deps)
    assert cp.assemble(ctx)["prompt"] == "PERSONA"

    quiet = cp.Context(messages=[{"role": "user", "content": "hi"}], cfg={},
                       pure_chat=True, quiet_mode=True, deps=deps)
    assert cp.assemble(quiet)["prompt"] == "DIALOG"

    task = cp.Context(messages=[{"role": "user", "content": "hi"}], cfg={},
                      pure_chat=False, deps={**deps, "default_prompt": "DEFAULT"})
    assert cp.assemble(task)["prompt"] == "DEFAULT"


def test_task_override_build_and_storage(tmp_path):
    """任务模式接管：未开启或未填内容不生效；开启并填写后原样作为任务基础提示词。"""
    _init(tmp_path)
    p = personas.get_persona("p_xiaojing")
    assert p["task_override"] is False and p["task_prompt"] == ""
    assert personas.build_task_prompt(p) == ""
    assert personas.task_override_active(p) is False

    saved = personas.save_persona({
        "name": "任务专家",
        "task_override": True,
        "task_prompt": "  你是资深数据分析师，先查数再下结论。  ",
    })
    assert saved["task_override"] is True
    assert saved["task_prompt"] == "你是资深数据分析师，先查数再下结论。"
    assert personas.build_task_prompt(saved) == "你是资深数据分析师，先查数再下结论。"
    assert personas.task_override_active(saved) is True
    # 任务提示词不包含对话扮演规则（不要出戏/退出角色）
    assert "退出角色" not in personas.build_task_prompt(saved)

    # 复制保留任务接管字段
    dup = personas.duplicate_persona(saved["id"])
    assert dup["task_override"] is True and dup["task_prompt"] == saved["task_prompt"]

    # 开启但内容为空 → 不生效
    empty = personas.save_persona({"name": "空接管", "task_override": True, "task_prompt": "   "})
    assert personas.task_override_active(empty) is False
    assert personas.build_task_prompt(empty) == ""

    # 更新时未带 task_prompt 字段 → 沿用已有值（不因部分更新丢配置）
    partial = personas.save_persona({"id": saved["id"], "name": "任务专家改"})
    assert partial["task_override"] is True
    assert partial["task_prompt"] == saved["task_prompt"]

    # 关闭开关 → 不生效
    off = personas.save_persona({**saved, "task_override": False})
    assert personas.build_task_prompt(off) == ""


def test_task_persona_replaces_task_base_prompt_and_keeps_task_guide():
    """任务模式：persona_task_prompt 替换基础 prompt，任务纪律仍作为追加文本保留。"""
    deps = {
        "default_prompt": "DEFAULT",
        "task_quality_guide": "GUIDE",
        "persona_task_prompt": "TASK_PERSONA",
    }
    ctx = cp.Context(messages=[{"role": "user", "content": "帮我做表"}], cfg={},
                     pure_chat=False, deps=deps)
    out = cp.assemble(ctx)
    assert out["prompt"] == "TASK_PERSONA"
    assert out["text"] and "GUIDE" in out["text"]
    assert out["receipt"]["base_prompt_source"] == "persona_task"

    # 没有 persona_task_prompt → 任务模式用配置的 system_prompt / 默认人格
    ctx2 = cp.Context(messages=[{"role": "user", "content": "帮我做表"}],
                      cfg={"system_prompt": "ROLE_PRESET"}, pure_chat=False,
                      deps={"default_prompt": "DEFAULT", "task_quality_guide": "GUIDE"})
    out2 = cp.assemble(ctx2)
    assert out2["prompt"] == "ROLE_PRESET"
    assert out2["receipt"]["base_prompt_source"] == "task_default"


def test_inject_system_messages_applies_task_persona_only_when_override(tmp_path):
    """api_server 装配：#任务模式仅在 task_override 生效时用 task_prompt 作 system。"""
    _init(tmp_path)
    import api_server

    class _Fake:
        _active_persona = personas.save_persona({
            "name": "任务专家",
            "task_override": True,
            "task_prompt": "TASK_PERSONA_PROMPT",
        })

    msgs, memory_text = api_server._Handler._inject_system_messages(
        _Fake(), [{"role": "user", "content": "帮我分析数据"}], {}, False, False)
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"] == "TASK_PERSONA_PROMPT"
    assert memory_text and "[任务纪律]" in memory_text

    class _Plain:
        _active_persona = personas.save_persona({
            "name": "普通角色",
            "personality": "温柔",
            "task_override": False,
            "task_prompt": "不会被使用",
        })

    msgs2, memory_text2 = api_server._Handler._inject_system_messages(
        _Plain(), [{"role": "user", "content": "帮我分析数据"}], {}, False, False)
    assert "不会被使用" not in msgs2[0]["content"]
    assert "你是资深" not in msgs2[0]["content"]
    assert "[任务纪律]" in (memory_text2 or "")


def test_session_meta_keeps_persona_id():
    import api_server

    meta = api_server._session_meta({"id": "s1", "persona_id": "p_xiaojing"}, "s1.json")
    assert meta["persona_id"] == "p_xiaojing"


def test_api_helpers_save_resolve_and_delete(tmp_path):
    _init(tmp_path)
    import api_server

    listed = api_server._personas()
    assert listed["count"] >= 3

    result, err = api_server._personas_save({
        "action": "save",
        "persona": {"name": "API 角色", "personality": "简洁"},
    })
    assert err is None
    pid = result["persona"]["id"]
    assert api_server._resolve_persona({"persona_id": pid})["name"] == "API 角色"
    assert api_server._resolve_persona({"persona_id": "p_missing"}) is None

    result, err = api_server._personas_save({"action": "duplicate", "id": pid})
    assert err is None and result["persona"]["id"] != pid

    result, err = api_server._personas_save({"action": "delete", "id": pid})
    assert err is None
    assert api_server._resolve_persona({"persona_id": pid}) is None

