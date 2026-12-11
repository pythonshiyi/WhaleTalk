"""配置迁移回归：旧版默认 thinking=none 必须升级，用户显式选择必须尊重。

背景：v3.16.17 起产品默认思考档从 none 改为 auto，但 `config.json` 是用户本地文件，
老配置里仍存着 none。任务模式的规划/选工具/自检都依赖推理，关闭后表现为「明显变笨」；
而绝大多数用户不会主动去设置页改这一项。这里锁定两条边界：
- 没有 `thinking_explicit` 标记的旧配置：none → auto（一次性迁移）；
- 设置页保存过 thinking（含 none）：写 `thinking_explicit=True`，之后不再迁移。
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import api_server  # noqa: E402
import config_utils  # noqa: E402
import security  # noqa: E402


class _H(api_server._Handler):
    """绕过 __init__ 的轻量 handler：只喂 body、抓响应。"""

    def __init__(self, body):
        self._body = body
        self._resp = None

    def _read_body(self, *a, **k):
        return self._body

    def _json(self, code, payload):
        self._resp = (code, payload)


def _run(monkeypatch, body):
    captured = {}
    monkeypatch.setattr(config_utils, "mutable_config", lambda *a, **k: {})
    monkeypatch.setattr(config_utils, "save_config", lambda cfg, *a, **k: captured.update(cfg) or True)
    monkeypatch.setattr(api_server, "_sync_gateway_key", lambda *a, **k: False)
    monkeypatch.setattr(api_server, "_init_dc_paths", lambda *a, **k: None)
    monkeypatch.setattr(security, "set_ssrf_trusted", lambda *a, **k: None)
    h = _H(body)
    h._p_v1_config()
    assert h._resp and h._resp[0] == 200, h._resp
    return captured


def test_legacy_none_thinking_migrates_to_auto():
    cfg = config_utils.normalize_config({"thinking": "none"})
    assert cfg["thinking"] == "auto"


def test_explicit_none_thinking_is_respected():
    cfg = config_utils.normalize_config({
        "thinking": "none",
        "thinking_explicit": True,
    })
    assert cfg["thinking"] == "none"


def test_saving_thinking_marks_it_explicit(monkeypatch):
    assert _run(monkeypatch, {"thinking": "none"})["thinking_explicit"] is True
    assert _run(monkeypatch, {"thinking": "high"})["thinking_explicit"] is True


def test_thinking_explicit_survives_save_reload(tmp_path):
    """回归：标记必须真正落盘并在重载后保留。

    此前 DEFAULT_CONFIG 没有 thinking_explicit，load_config 只保留默认配置里
    存在的键 → 标记被丢弃 → thinking=none 每次重载都被迁移回 auto，导致设置页
    「关闭思考」永远失效。
    """
    path = str(tmp_path / "config.json")
    assert config_utils.save_config(
        {"thinking": "none", "thinking_explicit": True}, path
    ) is not False
    cfg = config_utils.load_config(path)
    assert cfg["thinking"] == "none"
    assert cfg["thinking_explicit"] is True


def test_config_save_failure_is_not_reported_as_ok(monkeypatch):
    """写盘/加密失败必须回 500，不能假装保存成功。"""
    monkeypatch.setattr(config_utils, "mutable_config", lambda *a, **k: {})
    monkeypatch.setattr(config_utils, "save_config", lambda *a, **k: False)
    h = _H({"thinking": "none"})
    h._p_v1_config()
    assert h._resp and h._resp[0] == 500
    assert "保存失败" in h._resp[1]["error"]
