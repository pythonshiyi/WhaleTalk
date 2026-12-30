"""孤立 UTF-16 代理项防护回归。

线上症状：生成中断：'utf-8' codec can't encode character '\\ud83c' in position 3199:
surrogates not allowed。前端 JS slice 截断 emoji 产生孤立代理项 → 后端 json.loads
得到孤立代理 → OpenAI SDK 请求体 UTF-8 编码抛 UnicodeEncodeError，整轮失败。
"""
import json

from chat.prompt import (
    PromptBuilder,
    sanitize_surrogates,
    sanitize_surrogates_obj,
)


def test_sanitize_surrogates_replaces_lone_and_keeps_pair():
    lone = "a\ud83cb"
    fixed = sanitize_surrogates(lone)
    assert fixed == "a?b"
    # 合法增补平面字符（单个码点）不受影响
    emoji = "🎨 正常"
    assert sanitize_surrogates(emoji) is emoji


def test_sanitize_surrogates_obj_nested_and_identity():
    clean = {"role": "user", "content": "ok", "images": ["D:/a.png"]}
    assert sanitize_surrogates_obj(clean) is clean

    dirty = {
        "role": "tool",
        "content": "前缀\ud83c",
        "extra": {"args": ["\ud83c", "正常"]},
    }
    fixed = sanitize_surrogates_obj(dirty)
    assert "\ud83c" not in json.dumps(fixed, ensure_ascii=False)
    # 清洗后可直接按 UTF-8 编码发送
    json.dumps({"messages": [fixed]}, ensure_ascii=False).encode("utf-8")


def test_prompt_builder_prepare_sanitizes_messages_in_place():
    pb = PromptBuilder(
        vision_model="vision",
        is_vision_model=lambda _m: False,
        embed_images=lambda msgs, _model: msgs,
        json_hint="json",
        image_hint="img",
    )
    msgs = [
        {"role": "user", "content": "看看\ud83c"},
        {
            "role": "assistant",
            "content": "回答",
            "reasoning_content": "思考\ud83c",
            "tool_calls": [{
                "id": "call_0",
                "type": "function",
                "function": {"name": "t", "arguments": "{\"x\":\"\ud83c\"}"},
            }],
        },
        {"role": "tool", "tool_call_id": "call_0", "content": "结果\ud83c"},
    ]
    pb.prepare(
        msgs,
        model="m",
        is_official=False,
        json_output=False,
        memory_text=None,
        trailing_text="",
    )
    dumped = json.dumps(msgs, ensure_ascii=False)
    assert "\ud83c" not in dumped
    dumped.encode("utf-8")
