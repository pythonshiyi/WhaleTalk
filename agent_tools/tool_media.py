"""🎨 媒体与图像 —— P0-1 拆分第二批（工具域模块）。

共享符号策略：permissions / security / shared 为独立模块，顶层直接 import；
引用 deepseek_client 的常量与辅助（VISION_MODEL / _detect_image_mime 等）
时依赖加载顺序契约——主文件在共享基建全部定义后才执行
`from agent_tools import *`，此处 from-import 可安全解析
（见 deepseek_client.py 对应注释）。
"""

import os
import subprocess
from datetime import datetime

import permissions
from deepseek_client import (
    VISION_MODEL,
    _detect_image_mime,
    _safe_stream,
    gateway_request_kwargs,
    get_active_client,
    get_output_budget,
    get_thinking_extra,
    is_vision_model,
)
from security import _safe_url
from shared import OCR_IMAGE_PS, clamp_int
from toolkit import tool  # noqa: F401  # 装饰器 + 工具名 re-export


def _decode_ps_output(raw):
    """Windows PowerShell 重定向输出的多编码回退解码。

    Windows PowerShell 5.1 重定向 stdout 时按控制台代码页（中文=GBK）输出，
    硬按 UTF-8 解码会把中文全变成 U+FFFD。"""
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    import locale
    cands = ["utf-8"]
    try:
        _pref = locale.getpreferredencoding(False)
        if _pref:
            cands.append(_pref)
    except Exception:
        pass
    cands += ["gbk", "latin-1"]
    for enc in cands:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


@tool(
        {
            "type": "function",
            "function": {
                "name": "image_process",
                "description": "图像处理：缩放/裁剪/旋转/格式转换/加水印（PIL）。ops 用分号分隔多个操作，如 resize=800x600; water=测试水印",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "源图片绝对路径"},
                        "output": {"type": "string", "description": "输出图片绝对路径"},
                        "ops": {"type": "string", "description": "可选：操作串。resize=宽x高; crop=x1,y1,x2,y2; rotate=度数; convert=PNG/JPEG; quality=1-100; water=水印文本"},
                    },
                    "required": ["path", "output"],
                },
            },
        },
    groups=['🎨 媒体与图像'],
    phrases='图像处理（缩放/裁剪/滤镜/格式转换）',
    preactivate=(('图片', '图像', '截图', '看图', '图表', '视觉执行', '视觉闭环', '屏幕操作'),),
)
def image_process(path, output, ops=""):
    """PIL 图像处理：resize=宽x高; crop=x1,y1,x2,y2; rotate=度数;
    convert=PNG/JPEG; quality=1-100; water=水印文本（右下角）。"""
    if not path or not output:
        return "错误：path 与 output 必填"
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：源图片不存在：{p}"
    out = permissions.resolve(output)
    if not out:
        return "错误：输出路径无效"
    ok, reason = permissions.check_filesystem(out, write=True)
    if not ok:
        return reason
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return "错误：需要 Pillow（pip install pillow）"
    try:
        img = Image.open(p)
        # 按 EXIF 方向自动旋正（手机竖拍图不处理会横/倒）
        try:
            from PIL import ImageOps as _ImageOps
            img = _ImageOps.exif_transpose(img)
        except Exception:
            pass
        # 防 decompression bomb：先检查像素尺寸，拒绝超大图再进入解码/处理
        try:
            if img.width * img.height > 100_000_000:
                return "错误：图片像素过大（超过 1 亿像素），请先压缩后再处理"
        except Exception:
            pass
        applied = 0
        quality = None
        for op in str(ops or "").split(";"):
            op = op.strip()
            if not op:
                continue
            key, _, val = op.partition("=")
            key = key.strip().lower()
            val = val.strip()
            # 每个操作独立容错：单个操作参数错误明确报错，不吞掉整个处理
            try:
                if key == "resize" and val:
                    w, _, h = val.lower().partition("x")
                    if not (w.isdigit() and h.isdigit()):
                        return f"错误：resize 格式应为 宽x高（如 800x600），收到：{op}"
                    img = img.resize((max(1, int(w)), max(1, int(h))))
                elif key == "crop" and val:
                    parts = [v.strip() for v in val.split(",")]
                    if len(parts) != 4:
                        return f"错误：crop 需要 4 个坐标 x1,y1,x2,y2（如 0,0,100,100），收到：{op}"
                    x1, y1, x2, y2 = (int(v) for v in parts)
                    img = img.crop((x1, y1, x2, y2))
                elif key == "rotate" and val:
                    try:
                        deg = float(val)
                    except ValueError:
                        return f"错误：rotate 需要数字角度（如 90），收到：{op}"
                    img = img.rotate(deg, expand=True)
                elif key == "convert" and val:
                    # PIL convert 需要模式名（RGB/RGBA/L），"JPEG" 这类格式名需映射
                    mode_map = {
                        "JPEG": "RGB", "JPG": "RGB", "PNG": "RGBA",
                        "GRAY": "L", "GREY": "L", "BMP": "RGB", "WEBP": "RGB",
                    }
                    target = mode_map.get(val.upper(), val.upper())
                    img = img.convert(target)
                elif key == "water" and val:
                    draw = ImageDraw.Draw(img)
                    try:
                        font = ImageFont.truetype(
                            "C:/Windows/Fonts/msyh.ttc", max(12, img.width // 20)
                        )
                    except Exception:
                        font = ImageFont.load_default()
                    w, h = img.size
                    tw, th = draw.textbbox((0, 0), val, font=font)[2:4]
                    draw.text((w - tw - 10, h - th - 10), val, fill=(255, 255, 255, 200), font=font)
                elif key == "quality" and val:
                    try:
                        quality = clamp_int(val, 1, lo=1, hi=100)
                    except ValueError:
                        return f"错误：quality 应为 1-100 的数字，收到：{op}"
                    applied += 1  # quality 不算图像变换，但记录已生效
                    continue
                else:
                    continue  # 未知操作静默跳过（保持向后兼容）
                applied += 1
            except (ValueError, IndexError) as e:
                return f"错误：操作 {op} 参数非法：{e}"
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        save_kw = {"quality": quality} if quality else {}
        img.save(out, **save_kw)
        size = os.path.getsize(out) if os.path.exists(out) else 0
        if applied == 0:
            return f"已复制图像至 {out}（{size} 字节）未做处理（ops 为空或未识别）。支持：resize/crop/rotate/convert/quality/water"
        return f"已处理图像并保存至 {out}（{size} 字节，{applied} 项操作生效）"
    except Exception as e:
        return f"错误：图像处理失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "ocr_image",
                "description": "从图片文件提取文字（Windows OCR，适合截图/扫描件；依赖系统已安装的 OCR 语言包，缺失时识别范围受限）",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "图片文件绝对路径"}},
                    "required": ["path"],
                },
            },
        },
    groups=['🎨 媒体与图像'],
    phrases='图片文字识别 OCR',
    preactivate=(('图片', '图像', '截图', '看图', '图表', '视觉执行', '视觉闭环', '屏幕操作'),),
)
def ocr_image(path):
    """从图片文件提取文字（Windows OCR，需系统语言包支持）。"""
    if not path or not str(path).strip():
        return "错误：path 必填"
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：图片不存在：{p}"
    ok, reason = permissions.check_filesystem(p, write=False)
    if not ok:
        return reason
    try:
        import tempfile

        fd, ps_path = tempfile.mkstemp(suffix=".ps1")
        os.close(fd)
        try:
            script = OCR_IMAGE_PS.replace("@PATH@", "'" + str(p).replace("'", "''") + "'")
            with open(ps_path, "w", encoding="utf-8-sig") as f:
                f.write(script)
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path],
                capture_output=True, timeout=60,
            )
            out = _decode_ps_output(proc.stdout or b"").strip()
            return out or "未能识别出文字"
        finally:
            try:
                os.remove(ps_path)
            except OSError:
                pass
    except Exception as e:
        return f"错误：OCR 失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "image_understand",
                "description": "分析指定路径/URL 的图片文件（OCR 提取文字、放大细节、回答图片相关问题）。用户消息中已附带的图片（对话中的图片块）你能直接看到并回答；需要 OCR、放大细节或分析本地图片时可用本工具或 read_file（图片文件会自动多模态识别）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "图片文件绝对路径或 http(s) 图片 URL"},
                        "question": {"type": "string", "description": "可选：要问的问题（默认描述图片内容）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['🎨 媒体与图像'],
    phrases='分析图片文件（OCR/细节/回答图片问题）',
    preactivate=(('图片', '图像', '截图', '看图', '图表', '视觉执行', '视觉闭环', '屏幕操作'),),
)
def image_understand(path, question=""):
    """用统一多模态模型理解图片（本地文件或 http(s) 图片 URL）。

    统一模型 DeepSeek V4.1 Flash 原生多模态，默认即可看图，无需切换模式。
    仅当使用自定义 OpenAI 兼容端点且当前模型名明确不支持图片时，才自适应改用
    VISION_MODEL（同一 API Key / 端点）兜底。
    """
    if not str(path or "").strip():
        return "错误：path 必填"
    import base64

    is_url = str(path).strip().lower().startswith(("http://", "https://"))
    if is_url:
        err = _safe_url(path)
        if err:
            return f"错误：{err}"
    else:
        p = permissions.resolve(path)
        if not p or not os.path.isfile(p):
            return f"错误：图片不存在：{path}"
        ok, reason = permissions.check_filesystem(p, write=False)
        if not ok:
            return reason
        try:
            if os.path.getsize(p) > 32 * 1024 * 1024:
                return "错误：图片超过 32MB，请先用 image_process 压缩"
        except OSError:
            pass
    try:
        if is_url:
            try:
                # stream 边读边断：URL 图片大小不可信，防恶意/超大图全量进内存
                with _safe_stream("GET", path, timeout=20) as resp:
                    resp.raise_for_status()
                    img_buf = b""
                    truncated = False
                    for chunk in resp.iter_bytes(64 * 1024):
                        img_buf += chunk
                        if len(img_buf) > 32 * 1024 * 1024:
                            truncated = True
                            break
                if truncated:
                    return "错误：图片下载超过 32MB，请先用 image_process 压缩"
                b64 = base64.b64encode(img_buf).decode("ascii")
                # 格式按文件实际内容（魔数）识别，而非声明的 MIME
                mime = _detect_image_mime(img_buf[:16])
            except Exception as e:
                return f"错误：图片下载失败: {e}"
        else:
            with open(p, "rb") as f:
                raw = f.read()
            b64 = base64.b64encode(raw).decode("ascii")
            # 格式按文件实际内容（魔数）识别，而非文件名/扩展名
            mime = _detect_image_mime(raw[:16])
        client = get_active_client()
        if client is None:
            return "错误：没有可用客户端（请先在设置中配置 API Key）"
        model, switched = client.model, False
        if not is_vision_model(model):
            model = VISION_MODEL
            switched = True
        # 输出预算与思考开关统一走 deepseek_client 公共 helper（跟随设置里的
        # max_tokens / thinking 档）；不再在本处自维护一份逻辑。
        resp = client.client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": str(question or "请描述这张图片的内容")},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ],
                }
            ],
            max_tokens=get_output_budget(16384),
            stream=False,
            timeout=120.0,
            extra_body=get_thinking_extra(),
            **gateway_request_kwargs(client),
        )
        out = (resp.choices[0].message.content or "").strip()
        if not out:
            return "模型未返回有效内容（图片过大或上游暂未响应），请重试或换小图"
        if switched:
            out += f"\n\n（注：当前模型名不支持图片输入，已自动改用统一多模态模型 {VISION_MODEL}）"
        return out
    except Exception as e:
        return f"错误：图片理解失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "screen_capture",
                "description": "截取当前屏幕保存到工作区（隐私操作）。配合 ocr_image/image_understand 描述屏幕内容",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "可选：输出 PNG 绝对路径（默认工作区 screenshots/）"},
                        "area": {"type": "string", "description": "可选：区域 left,top,right,bottom（默认全屏）"},
                    },
                },
            },
        },
    groups=['🎨 媒体与图像'],
    phrases='屏幕截图',
    preactivate=(('截屏', '截个屏', '屏幕截图', '截屏看看'),),
)
def screen_capture(path="", area=""):
    """截取当前屏幕保存到工作区（默认全屏；area 形如 left,top,right,bottom）。"""
    if str(path or "").strip():
        out = permissions.resolve(path)
        if not out:
            return "错误：输出路径无效"
        if not out.lower().endswith(".png"):
            out += ".png"
        ok, reason = permissions.check_filesystem(out, write=True)
        if not ok:
            return reason
    else:
        base = os.path.join(permissions.WORKSPACE_DIR or ".", "screenshots")
        ok, reason = permissions.check_filesystem(base, write=True)
        if not ok:
            return reason
        try:
            os.makedirs(base, exist_ok=True)
        except Exception:
            pass
        out = os.path.join(base, f"screen_{datetime.now():%Y%m%d_%H%M%S}.png")
    try:
        from PIL import ImageGrab

        bbox = None
        if str(area or "").strip():
            try:
                parts = [int(x.strip()) for x in str(area).split(",")]
                if len(parts) == 4:
                    bbox = tuple(parts)
            except (TypeError, ValueError):
                bbox = None
        img = ImageGrab.grab(bbox=bbox)
        img.save(out, "PNG")
        size = os.path.getsize(out)
        permissions.audit("screen_capture", out, f"{size} 字节")
        return f"已截屏保存至 {out}（{size / 1024:.0f} KB）；需取文字时再用 ocr_image / image_understand"
    except Exception as e:
        return f"错误：截屏失败: {e}"


__all__ = ['image_process', 'ocr_image', 'image_understand', 'screen_capture']
