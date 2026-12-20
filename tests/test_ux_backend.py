"""UX 后端口径回归：能力页「工具 vs 能力包」分开计数；状态接口暴露谨慎模式。"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import api_server  # noqa: E402
import config_utils  # noqa: E402
import deepseek_client as dc  # noqa: E402
import permissions  # noqa: E402


def test_abilities_separates_capability_pack_tools(monkeypatch):
    fake_tools = [
        {"function": {"name": "read_file", "description": "读取文件"}},
        {"function": {"name": "run_python", "description": "执行 Python"}},
        {"function": {"name": "p_demo_pack", "description": "能力包工具"}},
    ]
    monkeypatch.setattr(dc, "TOOLS", fake_tools)
    monkeypatch.setattr(config_utils, "load_config", lambda *a, **k: {"full_auto": True})
    res = api_server._abilities()
    assert res["total"] == 3 and res["core_total"] == 2 and res["pack_total"] == 1
    pack_domains = [d for d in res["domains"] if d["name"] == "能力包"]
    assert pack_domains and [t["name"] for t in pack_domains[0]["tools"]] == ["p_demo_pack"]
    assert all(d["name"] != "其他" for d in res["domains"])


def test_status_exposes_cautious_mode(monkeypatch):
    old = permissions._data
    try:
        permissions._data = dict(permissions.DEFAULT_PERMISSIONS, cautious_mode=True)
        assert api_server._status()["cautious_mode"] is True
        permissions._data = dict(permissions.DEFAULT_PERMISSIONS, cautious_mode=False)
        assert api_server._status()["cautious_mode"] is False
    finally:
        permissions._data = old
