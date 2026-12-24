"""代码生图域：局部重绘 / 精灵表 / 确定性 GIF（共享统一图像后端）。

挂载于 agent_tools/tool_codegen.py，保留历史模块名以兼容既有导入路径。
"""
import os
import re
import time

import deepseek_client as _dc
import permissions
from deepseek_client import (
    DEFAULT_BASE_URL,
    _http_client,
    _safe_stream,
)
from security import _safe_url
from shared import clamp_int
from toolkit import tool
from agent_tools.image_backend import build_gen_payload, gen_timeout, is_moss, normalize_moss_size

# ══════════════════════════════════════════════════════════════
# 图像后端（OpenAI 兼容）+ 帧 / 掩膜 / 控制图 基础能力
# ══════════════════════════════════════════════════════════════
def _img_backend():
    key = str(getattr(_dc, "IMAGE_GEN_KEY", "") or "").strip()
    base = str(getattr(_dc, "IMAGE_GEN_BASE", "") or "").strip().rstrip("/") or DEFAULT_BASE_URL
    model = str(getattr(_dc, "IMAGE_GEN_MODEL", "") or "gpt-image-1")
    return key, base, model


def _bytes_from_resp(data):
    import base64
    items = (data or {}).get("data") or []
    if not items:
        return None, "接口未返回图片"
    it = items[0]
    if it.get("b64_json"):
        return base64.b64decode(it["b64_json"]), ""
    if it.get("url"):
        err = _safe_url(it["url"])
        if err:
            return None, f"返回的下载地址不安全：{err}"
        try:
            with _safe_stream("GET", it["url"], timeout=60) as r:
                r.raise_for_status()
                buf = b""
                for chunk in r.iter_bytes(64 * 1024):
                    buf += chunk
                    if len(buf) > 20 * 1024 * 1024:
                        return None, "图片超过 20MB 上限"
            return buf, ""
        except Exception as e:  # noqa: BLE001
            return None, f"下载返回图片失败：{e}"
    return None, "接口返回格式无法解析"


def _gen_bytes(prompt, size):
    """文生图后端（OpenAI 兼容 / MOSS /images/generations）→ (png 字节, err)。"""
    key, base, model = _img_backend()
    if not key:
        return None, "未配置图片生成（config.json 的 image_api_key / image_base_url / image_model）"
    if is_moss(base, model):
        size = normalize_moss_size(size) or "1024x1024"
    payload = build_gen_payload(model, base, prompt, n=1, size=str(size))
    try:
        resp = _http_client().post(
            f"{base}/images/generations",
            json=payload,
            headers={"Authorization": f"Bearer {key}"}, timeout=gen_timeout(base, model),
        )
        resp.raise_for_status()
        return _bytes_from_resp(resp.json())
    except Exception as e:  # noqa: BLE001
        return None, f"图片生成失败：{e}"


def _edit_bytes(image_bytes, prompt, size, mask_bytes=None):
    """图生图 / 局部重绘后端（OpenAI 兼容 /images/edits，multipart）→ (png 字节, err)。"""
    key, base, model = _img_backend()
    if not key:
        return None, "未配置图片生成（config.json 的 image_api_key / image_base_url / image_model）"
    if is_moss(base, model):
        return None, "MOSS 文生图后端不支持图生图/编辑（需另配 OpenAI 兼容后端）"
    files = {"image": ("image.png", image_bytes, "image/png")}
    if mask_bytes:
        files["mask"] = ("mask.png", mask_bytes, "image/png")
    try:
        resp = _http_client().post(
            f"{base}/images/edits",
            files=files,
            data={"model": model, "prompt": str(prompt), "n": "1", "size": str(size), "response_format": "b64_json"},
            headers={"Authorization": f"Bearer {key}"}, timeout=120.0,
        )
        resp.raise_for_status()
        return _bytes_from_resp(resp.json())
    except Exception as e:  # noqa: BLE001
        return None, f"图生图/局部重绘接口不可用：{e}"


def _resolve_out(path, ext=".png", subdir="codegen"):
    """输出路径解析 + 权限校验；未给则落到工作区子目录。返回 (path, err)。

    强制输出扩展名与目标格式一致（旧实现见 .png 就保留 → GIF 数据被写进 .png 文件）。
    """
    p = str(path or "").strip()
    if p:
        out = permissions.resolve(p) or ""
        if not out:
            return "", "错误：输出路径无效"
        if ext:
            cur = os.path.splitext(out)[1].lower()
            if not cur:
                out += ext
            elif cur != ext.lower():
                out = os.path.splitext(out)[0] + ext
    else:
        base_dir = os.path.join(getattr(_dc, "WORKING_DIR", None) or permissions.WORKSPACE_DIR or os.getcwd(), subdir)
        out = os.path.join(base_dir, f"out_{time.strftime('%Y%m%d-%H%M%S')}{ext}")
    ok, reason = permissions.check_filesystem(out, write=True)
    if not ok:
        return "", reason
    return out, ""


def _load_pil(path):
    from PIL import Image
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return None, f"错误：图片不存在：{path}"
    ok, reason = permissions.check_filesystem(p, write=False)
    if not ok:
        return None, reason
    try:
        return Image.open(p).convert("RGBA"), ""
    except Exception as e:  # noqa: BLE001
        return None, f"错误：读取图片失败：{e}"


def _pix_bytes(im):
    import io
    b = io.BytesIO()
    im.convert("RGBA").save(b, format="PNG")
    return b.getvalue()


def _mask_png_bytes(m):
    """把掩膜（L，非黑=重绘区）转成 OpenAI edits 需要的格式：
    **重绘区 alpha=0（透明）**，其余 alpha=255。旧实现直接送 RGB→RGBA（alpha 全 255），
    后端无法识别重绘范围，局部约束失效。"""
    from PIL import Image as _I
    mm = m.convert("L")
    w, h = mm.size
    alpha = mm.point(lambda v: 0 if v > 127 else 255)
    rgba = _I.new("RGBA", (w, h), (0, 0, 0, 255))
    rgba.putalpha(alpha)
    return _pix_bytes(rgba)


def _parse_hex(s, default=(0, 0, 0, 0)):
    m = re.match(r"^#?([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$", str(s or "").strip())
    if not m:
        return default
    r, g, b = (int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    a = int(m.group(2), 16) if m.group(2) else 255
    return (r, g, b, a)


def _fit(img, w, h):
    from PIL import Image
    iw, ih = img.size
    if iw <= 0 or ih <= 0:
        return Image.new("RGBA", (w, h), (0, 0, 0, 0))
    s = min(w / iw, h / ih)
    nw, nh = max(1, int(iw * s)), max(1, int(ih * s))
    r = img.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    canvas.paste(r, ((w - nw) // 2, (h - nh) // 2), r)
    return canvas


def _nearest_size(w, h):
    """映射到 gpt-image-1 支持的尺寸（1024x1024 / 1536x1024 / 1024x1536）。

    旧实现会产出 768x768 / 1536x1536 / 2048x2048 等后端非法尺寸 → /images 接口 400。
    """
    try:
        w, h = int(w), int(h)
    except (TypeError, ValueError):
        return "1024x1024"
    if w > h * 1.2:
        return "1536x1024"
    if h > w * 1.2:
        return "1024x1536"
    return "1024x1024"


def _region_box(region, w, h):
    m = re.match(r"^\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*$", str(region or ""))
    if not m:
        return None
    x, y, rw, rh = (int(g) for g in m.groups())
    x = max(0, min(x, w - 1)); y = max(0, min(y, h - 1))
    rw = max(1, min(rw, w - x)); rh = max(1, min(rh, h - y))
    return (x, y, rw, rh)


def _frames_to_images(frames, cell, out_dir, subdir="frames"):
    """frames 元素可为图片路径或内联 HTML 片段（以 < 开头）。返回 (PIL 列表, err)。

    内联 HTML 渲染的中间帧写入**临时目录**并在结束时清理（旧实现写进工作区
    codegen/frames/ 且从不删除，反复调用持续堆积）。
    """
    import shutil
    import tempfile

    from PIL import Image
    imgs = []
    tmpdir = None
    try:
        for i, f in enumerate(frames or []):
            s = str(f or "").strip()
            if not s:
                continue
            if s.startswith("<"):
                cw, ch = (cell or (512, 512))
                if tmpdir is None:
                    tmpdir = tempfile.mkdtemp(prefix="wt_frames_")
                tmp = os.path.join(tmpdir, f"frame_{i:03d}.png")
                r = _dc.html_render(html=s, output=tmp, width=cw, height=ch, scale=1)
                if isinstance(r, str) and r.startswith("错误"):
                    return [], r
                imgs.append(Image.open(tmp).convert("RGBA").copy())
            else:
                im, e = _load_pil(s)
                if e:
                    return [], e
                imgs.append(im)
        if not imgs:
            return [], "错误：frames 为空"
        return imgs, ""
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


def _save_gif(imgs, path, fps, loop, background=(0, 0, 0, 255)):
    """确定性 GIF：固定时长/循环、固定量化（中位切分、无抖动）、不优化。"""
    from PIL import Image
    durs = max(20, int(round(1000.0 / max(1, int(fps)))))
    quant = []
    for im in imgs:
        canvas = Image.new("RGBA", im.size, background)
        comp = Image.alpha_composite(canvas, im).convert("RGB")
        quant.append(comp.quantize(colors=256, dither=0))
    quant[0].save(path, format="GIF", save_all=True, append_images=quant[1:],
                  duration=durs, loop=int(loop), disposal=2, optimize=False)


# ══════════════════════════════════════════════════════════════
# 局部重绘
# ══════════════════════════════════════════════════════════════
@tool(
    {
        "type": "function",
        "function": {
            "name": "image_inpaint",
            "description": "局部重绘：给图片圈定区域（region=xywh）或提供掩膜，按 prompt 只重画该区域（优先走图生图 /images/edits，后端不支持时自动用「生成补丁+羽化合成」兜底），产出新图与掩膜",
            "parameters": {
                "type": "object",
                "properties": {
                    "image": {"type": "string", "description": "底图绝对路径"},
                    "prompt": {"type": "string", "description": "要把该区域改成什么"},
                    "region": {"type": "string", "description": "重绘区域 x,y,w,h（与 mask 二选一）"},
                    "mask": {"type": "string", "description": "可选：掩膜图路径（白=重绘，黑=保留），与 region 二选一"},
                    "output": {"type": "string", "description": "输出 PNG 绝对路径（默认工作区 codegen/）"},
                    "feather": {"type": "integer", "description": "可选：边缘羽化半径 0-64（默认 12）"},
                },
                "required": ["image", "prompt"],
            },
        },
    },
    groups=['🎨 媒体与图像'],
    phrases='局部重绘',
    preactivate=(('局部重绘', '改这块', '重画这块', '涂抹重绘', 'inpaint'),),
)
def image_inpaint(image="", prompt="", region="", mask="", output="", feather=12):
    """局部重绘：region/mask 圈定 → 图生图优先、补丁合成兜底。"""
    import io

    from PIL import Image, ImageDraw, ImageFilter
    prompt = str(prompt or "").strip()
    if not prompt:
        return "错误：prompt 必填"
    base_img, err = _load_pil(image)
    if err:
        return err
    w, h = base_img.size
    try:
        feather = clamp_int(feather, 12, lo=0, hi=64)
    except (TypeError, ValueError):
        feather = 12

    if str(mask or "").strip():
        m_img, e = _load_pil(mask)
        if e:
            return e
        m = m_img.convert("L").resize((w, h), Image.LANCZOS)
    else:
        box = _region_box(region, w, h)
        if not box:
            return "错误：region 需为 x,y,w,h 或提供 mask"
        m = Image.new("L", (w, h), 0)
        x, y, rw, rh = box
        ImageDraw.Draw(m).rectangle([x, y, x + rw - 1, y + rh - 1], fill=255)
    if feather > 0:
        m = m.filter(ImageFilter.GaussianBlur(feather))

    out, oe = _resolve_out(output, ".png")
    if oe:
        return oe
    mask_path = os.path.splitext(out)[0] + ".mask.png"
    try:
        os.makedirs(os.path.dirname(mask_path) or ".", exist_ok=True)
        with open(mask_path, "wb") as mf:
            mf.write(_mask_png_bytes(m))
    except OSError:
        pass

    size = _nearest_size(w, h)
    data, e = _edit_bytes(_pix_bytes(base_img), prompt, size, _mask_png_bytes(m))
    mode = "edits"
    if e:
        # 兜底：按掩膜包围盒生成补丁，羽化合成
        bbox = m.getbbox()
        if not bbox:
            return "错误：掩膜为空"
        bx0, by0, bx1, by1 = bbox
        pw, ph = bx1 - bx0, by1 - by0
        pdata, e2 = _gen_bytes(prompt, _nearest_size(pw, ph))
        if e2:
            return f"错误：局部重绘失败（图生图不可用：{e}；补丁生成也失败：{e2}）"
        patch = Image.open(io.BytesIO(pdata)).convert("RGBA").resize((pw, ph), Image.LANCZOS)
        layer = base_img.copy()
        layer.paste(patch, (bx0, by0))
        result = Image.composite(layer, base_img, m)
        mode = "patch"
        data = _pix_bytes(result)
    try:
        with open(out, "wb") as f:
            f.write(data)
    except OSError as ex:
        return f"错误：写出失败：{ex}"
    permissions.audit("image_inpaint", out, prompt[:80])
    return (
        f"已局部重绘（{'图生图' if mode == 'edits' else '补丁合成兜底'}）：{out}\n"
        f"掩膜：{mask_path}（重绘已完成；如需核对仅在结果异常时再看）"
    )


# ══════════════════════════════════════════════════════════════
# 多帧精灵表 / 确定性 GIF
# ══════════════════════════════════════════════════════════════
def _cell_size(frame_size, imgs):
    m = re.match(r"^\s*(\d+)\s*[x×]\s*(\d+)\s*$", str(frame_size or ""))
    if m:
        return int(m.group(1)), int(m.group(2))
    w = max(im.size[0] for im in imgs)
    h = max(im.size[1] for im in imgs)
    return w, h


@tool(
    {
        "type": "function",
        "function": {
            "name": "sprite_sheet",
            "description": "多帧精灵表：把多帧（图片路径或内联 HTML 片段）拼成网格精灵表或横向长条，可选同时导出确定性 GIF；每帧自动等比缩放居中",
            "parameters": {
                "type": "object",
                "properties": {
                    "frames": {"type": "array", "items": {"type": "string"}, "description": "帧列表：每项为图片路径，或以 < 开头的内联 HTML 片段（自动渲染成帧）"},
                    "output": {"type": "string", "description": "可选：输出 PNG 绝对路径；不填则自动写入工作区 codegen/"},
                    "layout": {"type": "string", "enum": ["grid", "strip"], "description": "grid 网格（默认）/ strip 横向长条"},
                    "columns": {"type": "integer", "description": "可选：网格列数（默认取平方根向上取整）"},
                    "frame_size": {"type": "string", "description": "可选：单元格尺寸 WxH（默认取各帧最大尺寸）"},
                    "background": {"type": "string", "description": "可选：底色 #RRGGBB[AA]（默认透明）"},
                    "gif": {"type": "string", "description": "可选：同时导出 GIF 的绝对路径"},
                    "fps": {"type": "integer", "description": "可选：GIF 帧率（默认 8）"},
                    "loop": {"type": "integer", "description": "可选：GIF 循环次数，0=无限（默认 0）"},
                },
                "required": ["frames"],
            },
        },
    },
    groups=['🎨 媒体与图像'],
    phrases='合成精灵表',
    preactivate=(('精灵表', '精灵图', '帧序列图', '拼帧', 'sprite sheet'),),
)
def sprite_sheet(frames=None, output="", layout="grid", columns=0, frame_size="", background="", gif="", fps=8, loop=0):
    """多帧 → 网格/长条精灵表（+ 可选确定性 GIF）。"""
    import math

    from PIL import Image
    out, oe = _resolve_out(output, ".png")
    if oe:
        return oe
    out_dir = os.path.dirname(out) or "."
    imgs, err = _frames_to_images(frames, None, out_dir)
    if err:
        return err
    cw, ch = _cell_size(frame_size, imgs)
    n = len(imgs)
    if str(layout).lower() == "strip":
        cols = n
    else:
        cols = int(columns) if int(columns or 0) > 0 else max(1, math.ceil(math.sqrt(n)))
    rows = max(1, math.ceil(n / cols))
    bg = _parse_hex(background, (0, 0, 0, 0))
    sheet = Image.new("RGBA", (cols * cw, rows * ch), bg)
    for i, im in enumerate(imgs):
        r, c = divmod(i, cols)
        sheet.paste(_fit(im, cw, ch), (c * cw, r * ch), _fit(im, cw, ch))
    try:
        os.makedirs(out_dir, exist_ok=True)
        sheet.save(out, format="PNG")
    except OSError as ex:
        return f"错误：写出精灵表失败：{ex}"
    msg = f"已合成精灵表：{out}（{n} 帧 · {cols}×{rows} 网格 · 单元 {cw}x{ch}）"
    if str(gif or "").strip():
        g, ge = _resolve_out(gif, ".gif")
        if ge:
            return msg + "\n" + ge
        try:
            _save_gif(imgs, g, fps, loop, _parse_hex(background, (0, 0, 0, 255)))
            msg += f"\nGIF：{g}（{fps}fps · loop={loop} · 确定性）"
        except Exception as ex:  # noqa: BLE001
            msg += f"\n错误：GIF 导出失败：{ex}"
    permissions.audit("sprite_sheet", out, f"{n} frames {cols}x{rows}")
    return msg


@tool(
    {
        "type": "function",
        "function": {
            "name": "make_gif",
            "description": "确定性 GIF：把多帧（图片路径或内联 HTML 片段）合成动画 GIF——固定帧率/循环、固定调色板量化、无抖动、不优化，结果可复现",
            "parameters": {
                "type": "object",
                "properties": {
                    "frames": {"type": "array", "items": {"type": "string"}, "description": "帧列表：图片路径或内联 HTML 片段"},
                    "output": {"type": "string", "description": "可选：输出 GIF 绝对路径；不填则自动写入工作区 codegen/"},
                    "fps": {"type": "integer", "description": "可选：帧率（默认 8，1-60）"},
                    "loop": {"type": "integer", "description": "可选：循环次数，0=无限（默认 0）"},
                    "frame_size": {"type": "string", "description": "可选：统一帧尺寸 WxH（默认取各帧最大尺寸）"},
                    "background": {"type": "string", "description": "可选：不透明底色 #RRGGBB（默认黑；GIF 无 alpha）"},
                },
                "required": ["frames"],
            },
        },
    },
    groups=['🎨 媒体与图像'],
    phrases='合成确定性 GIF',
    preactivate=(('做个gif', '生成gif', '动图', '逐帧动画'),),
)
def make_gif(frames=None, output="", fps=8, loop=0, frame_size="", background="#000000"):
    """多帧 → 确定性 GIF。"""
    out, oe = _resolve_out(output, ".gif")
    if oe:
        return oe
    out_dir = os.path.dirname(out) or "."
    imgs, err = _frames_to_images(frames, None, out_dir)
    if err:
        return err
    cw, ch = _cell_size(frame_size, imgs)
    imgs = [_fit(im, cw, ch) for im in imgs]
    try:
        fps_i = clamp_int(fps, 8, lo=1, hi=60)
        loop_i = max(0, int(loop))
    except (TypeError, ValueError):
        fps_i, loop_i = 8, 0
    try:
        os.makedirs(out_dir, exist_ok=True)
        _save_gif(imgs, out, fps_i, loop_i, _parse_hex(background, (0, 0, 0, 255)))
    except Exception as ex:  # noqa: BLE001
        return f"错误：GIF 导出失败：{ex}"
    try:
        size = os.path.getsize(out)
    except OSError:
        size = 0
    permissions.audit("make_gif", out, f"{len(imgs)} frames")
    return f"已生成确定性 GIF：{out}（{len(imgs)} 帧 · {fps_i}fps · loop={loop_i} · {size / 1024:.0f} KB）"


__all__ = ["image_inpaint", "sprite_sheet", "make_gif"]
