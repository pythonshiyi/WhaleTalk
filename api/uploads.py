"""上传与图片压缩域：Markdown/数据 URI 处理、上传落盘、自动压缩

P1-1 迁出：原 api_server.py 第 1877-2083 行；api_server 端显式 re-export，
外部仍可经 api_server.<name> / api_server._Handler 访问。本模块内对 api_server 模块级
全局（路径、开关、日志器、其它 helper）一律经 `_s.<NAME>` 在调用期读取——测试
monkeypatch api_server.X 依然生效；区域内部互相引用的名保持本地。
"""
from __future__ import annotations

import api_server as _s


# ── 图片自动压缩（上传层兜底：超限图片程序级压缩，用户无需手动处理）──────────
_IMAGE_UPLOAD_MAX = 32 * 1024 * 1024       # 上传压缩触发线（≥ 此值自动压缩）
_IMAGE_COMPRESS_TARGET = 8 * 1024 * 1024   # 压缩目标 ≤8MB：远小于内联层 32MB 单张 / 40MB base64 总量上限
_IMAGE_COMPRESS_MAX_SIDE = 2048            # 最大边长：视觉模型内部还会缩放，2048 足够阅读/浏览
_IMAGE_COMPRESS_MIN_SIDE = 512             # 最小边长兜底（保证极端图也能收敛）
_IMAGE_COMPRESS_QUALITY = (85, 70, 55, 40)  # JPEG 质量阶梯：尺寸不变逐级降质，再缩小重试


def _auto_compress_image(raw, target=_IMAGE_COMPRESS_TARGET, max_side=_IMAGE_COMPRESS_MAX_SIDE,
                         min_side=_IMAGE_COMPRESS_MIN_SIDE, quality_steps=_IMAGE_COMPRESS_QUALITY):
    """超限图片自动压缩（Pillow 等比缩放 + 降质）。返回 (data, new_ext, note)。

    - note 非空 = 已尝试压缩（成功给出压缩说明 / 失败给出原因）；空串 = 未压缩。
    - 成功保证 len(data) <= target：尺寸从 max_side 逐级降到 min_side，每级质量从高到低，
      命中即停；兜底输出最小尺寸 + 最低质量（必然达标，循环必收敛）。
    - 保留 alpha 的 PNG 输出 PNG（透明不丢）；其余统一转 JPEG（压缩率最高），
      透明图转 JPEG 时先合成白底（避免黑底）。
    - GIF 动图超限时取首帧转静态图（note 注明）。
    - Pillow 缺失 / 图片解析失败：返回原数据 + note 说明，调用方按原逻辑拒绝。
    """
    try:
        from PIL import Image
    except Exception:
        return raw, ".jpg", "Pillow 未安装，无法自动压缩（pip install pillow）"
    import io
    try:
        src = Image.open(io.BytesIO(raw))
        src.load()
    except Exception:
        return raw, ".jpg", "图片解析失败，无法自动压缩"
    fmt = (src.format or "").upper()
    animated = fmt == "GIF" and getattr(src, "n_frames", 1) > 1
    if animated:
        try:
            src.seek(0)
            src.load()
        except Exception:
            pass
    has_alpha = src.mode in ("RGBA", "LA") or (src.mode == "P" and "transparency" in src.info)
    ow, oh = src.size
    parts = []
    if animated:
        parts.append("动图已转为静态首帧")
    out_is_png = has_alpha and fmt != "JPEG"

    def _to_rgb(im):
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            return bg
        return im.convert("RGB")

    if out_is_png:
        base = src
    else:
        base = _to_rgb(src)
        if has_alpha:
            parts.append("透明背景已转为白底")

    def _save(im, side, kind, quality=None):
        w, h = im.size
        m = max(w, h)
        if m > side:
            k = side / m
            w, h = max(1, int(w * k)), max(1, int(h * k))
            im = im.resize((w, h), Image.LANCZOS)
        b = io.BytesIO()
        if kind == "PNG":
            im.save(b, format="PNG", optimize=True)
        else:
            im.save(b, format="JPEG", quality=quality)
        return b.getvalue(), w, h

    data = None
    out_w = out_h = 0
    if out_is_png:
        data, out_w, out_h = _save(base, max_side, "PNG")
        if len(data) > target:
            # 透明 PNG 缩放后仍超限（极端）：转 JPEG 白底继续压
            base = _to_rgb(src)
            if "透明背景已转为白底" not in parts:
                parts.append("透明背景已转为白底")
            out_is_png = False
            data = None
    if not out_is_png:
        side = max_side
        while side >= min_side:
            for q in quality_steps:
                cand, w, h = _save(base, side, "JPEG", q)
                if len(cand) <= target:
                    data, out_w, out_h = cand, w, h
                    break
            if data is not None:
                break
            nxt = max(min_side, int(side * 0.8))
            if nxt == side:
                break
            side = nxt
        if data is None:
            data, out_w, out_h = _save(base, min_side, "JPEG", quality_steps[-1])
    new_ext = ".png" if out_is_png else ".jpg"
    size_note = "%.1fMB → %.1fMB" % (len(raw) / 1048576.0, len(data) / 1048576.0)
    geo_note = "%dx%d → %dx%d" % (ow, oh, out_w, out_h)
    extra = "，" + "，".join(parts) if parts else ""
    return data, new_ext, "已自动压缩（%s，%s%s）" % (size_note, geo_note, extra)


def _strip_b64_data_uri(value):
    """去掉 FileReader.readAsDataURL 生成的 `data:<mime>;base64,` 前缀。

    MIME 可能很长（.docx/.xlsx 的完整 MIME 超过 80 字符，逗号远在 64 字符之后），
    不能只检查前 64 字符，否则带前缀的 base64 会校验失败。
    """
    text = str(value or "")
    if text[:5].lower() == "data:" and "," in text:
        return text.split(",", 1)[1]
    return text


def _upload(body):
    """图片上传：base64 → 超限自动压缩 → DATA_DIR/uploads/<ts>.<ext>，返回本地路径。"""
    import base64
    b64 = str(body.get("image") or "")
    name = str(body.get("name") or "image.png")
    if not b64:
        return None, "缺少 image（base64，data: 前缀可省略）"
    b64 = _s._strip_b64_data_uri(b64)
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception:
        return None, "base64 解码失败"
    if not raw:
        return None, "图片为空"
    ext = _s.os.path.splitext(name)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        ext = ".png"
    orig_len = len(raw)
    note = ""
    if orig_len > _s._IMAGE_UPLOAD_MAX:
        # 超限：程序级自动压缩兜底（Pillow 等比缩放 + 降质），压缩失败才拒绝
        data, ext, note = _s._auto_compress_image(raw)
        if data is raw:
            return None, f"图片超过 {_s._IMAGE_UPLOAD_MAX // (1024 * 1024)}MB，且{note}，请先压缩后重试"
        raw = data
    uploads = _s.os.path.join(_s.DATA_DIR, "uploads")
    _s.os.makedirs(uploads, exist_ok=True)
    fn = f"{int(_s.time.time() * 1000)}_{_s.secrets_token(3)}{ext}"
    path = _s.os.path.join(uploads, fn)
    try:
        with open(path, "wb") as f:
            f.write(raw)
    except Exception as e:
        return None, f"写入失败：{e}"
    result = {"path": path, "name": name, "size": len(raw)}
    if note:
        result.update({"original_size": orig_len, "compressed": True, "note": note})
    return result, None


def _safe_upload_name(name, fallback="file"):
    """上传文件名消毒：只留基名、去路径分隔与控制字符、限长；空则用 fallback。

    与 `_valid_name`（路径片段白名单）不同：这里允许中文/空格/`.`，只拒绝可能被
    用于目录穿越或写盘异常的危险字符，保证「拖进来的文件名」尽量原样保留。
    """
    import re as _re
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    base = _re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", base)
    base = _re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", base)
    base = _re.sub(r"\s+", " ", base).strip(" .")
    if not base:
        base = fallback
    return base[:120]


def _upload_file(body):
    """通用文件上传：base64 → DATA_DIR/uploads/files/<ts>_<rand>_<原名>，返回本地路径。

    与 `/v1/upload`（图片，超限自动压缩）互补：这里不做格式转换，任意类型原样落盘，
    供「拖拽/粘贴任意文件到对话区」使用；读取/解析交给 AI 工具层按路径处理。
    """
    import base64
    raw_b64 = str(body.get("data") or body.get("file") or "")
    name = str(body.get("name") or "file")
    if not raw_b64:
        return None, "缺少 data（base64，data: 前缀可省略）"
    raw_b64 = _s._strip_b64_data_uri(raw_b64)
    try:
        raw = base64.b64decode(raw_b64, validate=True)
    except Exception:
        return None, "base64 解码失败"
    if not raw:
        return None, "文件为空"
    safe = _s._safe_upload_name(name, "file")
    stem, ext = _s.os.path.splitext(safe)
    stem = (stem or "file")[:80]
    ext = ext[:16]
    files_dir = _s.os.path.join(_s.DATA_DIR, "uploads", "files")
    _s.os.makedirs(files_dir, exist_ok=True)
    # 上传去重：同内容（sha256 + 大小）复用已有文件，避免同一份文档被重复上传多份
    try:
        import hashlib as _hashlib
        digest = _hashlib.sha256(raw).hexdigest()
        for entry in _s.os.scandir(files_dir):
            if not entry.is_file() or entry.name.startswith("."):
                continue
            try:
                if entry.stat().st_size != len(raw):
                    continue
                with open(entry.path, "rb") as _f:
                    if _hashlib.sha256(_f.read()).hexdigest() == digest:
                        return {
                            "path": entry.path, "name": safe, "size": len(raw),
                            "deduped": True, "sha256": digest[:16],
                        }, None
            except OSError:
                continue
    # silent-except: 去重扫描异常（目录权限/IO）只影响去重，不阻断正常上传
    except Exception:
        pass
    fn = f"{int(_s.time.time() * 1000)}_{_s.secrets_token(3)}_{stem}{ext}"
    path = _s.os.path.join(files_dir, fn)
    try:
        with open(path, "wb") as f:
            f.write(raw)
    except Exception as e:
        return None, f"写入失败：{e}"
    return {"path": path, "name": safe, "size": len(raw)}, None

