"""回归：工具目录 system 提示的 content 不得带孤立一元加号。

事故（2026-11-29 09:05）：任务模式访问网页时报
  TypeError: bad operand type for unary +: 'str'
堆栈指向 deepseek_client.chat 里 index_msg 的构造：
  "content": ( ... + build_tool_index(...) )
历史残留的字符串前缀被删掉后，留下孤立的 `+` 直接作用于 build_tool_index 返回的
str，导致所有 smart_tools（智能/任务）模式对话必崩。纯对话模式不走该分支所以此前未暴露。

用源码静态检查钉死：build_tool_index 作为 content 必须是直接表达式，前面不能有一元 +。
"""
import os


def _chat_src():
    import glob
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    paths = [os.path.join(root, "deepseek_client.py")] + sorted(glob.glob(os.path.join(root, "chat", "*.py")))
    with_ = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            with_.append(f.read())
    return "\n".join(with_)


def test_build_tool_index_content_has_no_unary_plus():
    src = _chat_src()
    assert "+ build_tool_index(" not in src, (
        "build_tool_index 前出现孤立一元 +：对 str 用 unary + 会抛 TypeError，任务模式必崩"
    )
    assert "build_tool_index(all_tools" in src, "工具目录注入逻辑应仍在"


def test_smart_tools_index_branch_is_callable():
    """真实走一遍 smart_tools 分支，确保不发网络也能构造出工具目录 system 消息。"""
    import types
    import deepseek_client as dc

    def fake_stream():
        c1 = types.SimpleNamespace(
            choices=[types.SimpleNamespace(
                delta=types.SimpleNamespace(content="ok", reasoning_content=None, tool_calls=None),
                finish_reason=None)],
            usage=None)
        c2 = types.SimpleNamespace(
            choices=[types.SimpleNamespace(
                delta=types.SimpleNamespace(content=None, reasoning_content=None, tool_calls=None),
                finish_reason="stop")],
            usage=None)
        yield c1
        yield c2

    client = dc.DeepSeekClient(api_key="sk-test", base_url="https://example.invalid")
    captured = {}
    client._create_with_retry = types.MethodType(
        lambda self, kw, attempts=3, stop_event=None: (captured.update(kw), fake_stream())[1],
        client,
    )
    out = []
    client.chat(
        [{"role": "user", "content": "访问 https://tieba.baidu.com/"}],
        pure_chat=False, tools_enabled=True, smart_tools=True,
        on_content=out.append, max_tokens=32, thinking="none",
    )
    assert "".join(out) == "ok"
    system_contents = [
        m.get("content") for m in captured.get("messages", [])
        if m.get("role") == "system" and m.get("content")
    ]
    assert system_contents, "smart_tools 分支应注入工具目录 system 消息"
