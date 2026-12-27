"""提示词相关修复回归（压缩保留系统提示）。"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import api_server  # noqa: E402,F401  （先于 agent_tools 导入，遵守导入顺序契约；本身不被直接引用）


def test_compress_keeps_system_prompt(monkeypatch, tmp_path):
    """压缩按 user 切轮时，基础 system 提示词必须固定保留（长会话不丢人格/指令）。"""
    monkeypatch.setattr(api_server, "ARCHIVES_DIR", str(tmp_path))
    monkeypatch.setattr(api_server, "_context_size", lambda msgs: (10**9, 10**9))

    class _BadClient:
        def chat(self, *a, **k):
            raise RuntimeError("no llm")

    cfg = {"max_context_tokens": 10, "max_context_chars": 10,
           "min_kept_turns": 2, "privacy_mode": True}
    msgs = [{"role": "system", "content": "BASE PROMPT"}]
    for i in range(6):
        msgs.append({"role": "user", "content": f"u{i}"})
        msgs.append({"role": "assistant", "content": f"a{i}"})
    out, info = api_server._compress_messages(msgs, cfg, _BadClient())
    assert info is not None
    assert out[0] == {"role": "system", "content": "BASE PROMPT"}, "系统提示词被压缩丢弃"
    assert any(m.get("role") == "system" for m in out)
