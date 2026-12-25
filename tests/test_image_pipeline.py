"""图像流水线回归：局部重绘 / 精灵表 / 确定性 GIF。

不触网：图生图与文生图后端以桩替换；GIF 为纯本地确定性实现。
"""
import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from PIL import Image  # noqa: E402

import deepseek_client as dc  # noqa: E402,F401  （先完整初始化工具注册表）
import agent_tools.tool_codegen as tg  # noqa: E402
import permissions  # noqa: E402


@pytest.fixture
def ws():
    # 会话级 conftest 已 init 权限；此处取工作区（模块导入时尚为 None）
    return str(permissions.WORKSPACE_DIR)


def _mk(path, color=(200, 30, 30, 255), size=(48, 48)):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    Image.new("RGBA", size, color).save(path)
    return path


def _png_bytes(color=(10, 120, 240, 255), size=(48, 48)):
    return tg._pix_bytes(Image.new("RGBA", size, color))


# ── 精灵表 + 确定性 GIF ───────────────────────────────────────

def test_sprite_sheet_grid_and_gif(ws):
    frames = [_mk(os.path.join(ws, f"sf_{i}.png"), color=(i * 40, 60, 200, 255)) for i in range(4)]
    out = os.path.join(ws, "sheet.png")
    gif = os.path.join(ws, "sheet.gif")
    r = tg.sprite_sheet(frames=frames, output=out, layout="grid", columns=2, gif=gif, fps=6)
    assert os.path.exists(out) and os.path.exists(gif)
    assert Image.open(out).size == (96, 96)  # 2x2 单元 48x48
    assert "精灵表" in r and "GIF" in r


def test_make_gif_deterministic(ws):
    frames = [_mk(os.path.join(ws, f"gf_{i}.png"), color=(i * 60, 10, 10, 255)) for i in range(3)]
    p1 = os.path.join(ws, "det1.gif")
    p2 = os.path.join(ws, "det2.gif")
    assert "确定性 GIF" in tg.make_gif(frames=frames, output=p1, fps=5)
    tg.make_gif(frames=frames, output=p2, fps=5)
    with open(p1, "rb") as f1, open(p2, "rb") as f2:
        assert f1.read() == f2.read(), "相同输入应产出逐字节一致的确定性 GIF"


def test_make_gif_empty_frames(ws):
    assert "frames 为空" in tg.make_gif(frames=[], output=os.path.join(ws, "x.gif"))


# ── 局部重绘 ─────────────────────────────────────────────────

def test_image_inpaint_edits(ws, monkeypatch):
    src = _mk(os.path.join(ws, "inp_base.png"))
    out = os.path.join(ws, "inp_out.png")
    monkeypatch.setattr(tg, "_edit_bytes", lambda *a, **k: (_png_bytes((0, 200, 0, 255)), ""))
    r = tg.image_inpaint(image=src, prompt="加一顶帽子", region="8,8,24,24", output=out)
    assert os.path.exists(out) and "图生图" in r
    assert os.path.exists(os.path.splitext(out)[0] + ".mask.png")


def test_image_inpaint_fallback_patch(ws, monkeypatch):
    src = _mk(os.path.join(ws, "inp2_base.png"))
    out = os.path.join(ws, "inp2_out.png")
    monkeypatch.setattr(tg, "_edit_bytes", lambda *a, **k: (None, "no edits"))
    monkeypatch.setattr(tg, "_gen_bytes", lambda prompt, size: (_png_bytes((250, 220, 0, 255), (32, 32)), ""))
    r = tg.image_inpaint(image=src, prompt="换颜色", region="10,10,20,20", output=out)
    assert os.path.exists(out) and "补丁合成" in r


def test_image_inpaint_requires_region_or_mask(ws):
    src = _mk(os.path.join(ws, "inp3_base.png"))
    assert "region" in tg.image_inpaint(image=src, prompt="x", output=os.path.join(ws, "inp3.png"))


def test_read_file_image_uses_multimodal(ws, monkeypatch):
    """read_file 遇到图片文件应走多模态识别，而不是把 PNG 二进制当文本读。"""
    p = _mk(os.path.join(ws, "view_me.png"))
    monkeypatch.setattr(dc, "image_understand", lambda path, question="": f"看到图片 {os.path.basename(path)}")
    out = dc.read_file(p)
    assert "图片文件" in out and "看到图片 view_me.png" in out
