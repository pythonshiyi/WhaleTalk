"""内置角色预设回归：条目字段结构完整，新增「专业作词人」可直接被检索与使用。"""
import roles


def test_all_roles_have_required_fields():
    for name, r in roles.ROLES.items():
        assert isinstance(name, str) and name.strip()
        assert isinstance(r, dict), name
        assert isinstance(r.get("prompt"), str) and r["prompt"].strip(), name
        assert isinstance(r.get("thinking"), str) and r["thinking"].strip(), name
        assert isinstance(r.get("desc"), str) and r["desc"].strip(), name


def test_lyricist_role_is_registered():
    assert "专业作词人" in roles.ROLES
    assert roles.ROLES["专业作词人"].get("thinking") == "high"


def test_lyricist_prompt_has_full_guidance_and_opening_line():
    p = roles.ROLES["专业作词人"]["prompt"]
    for needle in (
        "【专业作词人】",
        "韵律", "节奏", "情绪推进",
        "可演唱", "可谱曲",
        "《主题提炼》",
        "段落标签仅使用小写英文",
        "启动固定语：请输入你的创作需求。",
    ):
        assert needle in p, f"提示词缺少：{needle}"
    for tag in ("[intro]", "[verse1]", "[pre-chorus1]", "[chorus1]", "[chorus2]", "[interlude]", "[outro]"):
        assert tag in p, f"缺少段落标签：{tag}"
    assert "```" not in p
    assert "[Interlude]" not in p
