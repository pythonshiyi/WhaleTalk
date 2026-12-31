"""从品牌 SVG 母版生成全套桌面 / 任务栏 / Web 图标。

用法（开发机，需要 Pillow + playwright 且已安装 Chromium）：
    python tools/generate_brand_icons.py

母版单一事实源：
    assets/brand/whale-logo.svg            桌面/任务栏大尺寸（圆角深蓝卡片 + 发光鲸鱼）
    assets/brand/whale-logo-small.svg      16–96px 简化版（加粗轮廓，小尺寸更清晰）
    assets/brand/whale-logo-maskable.svg   PWA maskable 全出血版（安全区 86%）

产物：
    app.ico                                Windows 应用/快捷方式/安装包/托盘（多尺寸混排）
    assets/brand/app-icon-256.png          品牌预览图
    assets/brand/app-icon-512.png
    webui/public/favicon.svg               浏览器标签页 / PWA（与 small 母版一致）
    webui/public/favicon.ico
    webui/public/favicon-16.png / favicon-32.png
    webui/public/apple-touch-icon.png
    webui/public/icons/icon-192.png / icon-512.png
    webui/public/icons/icon-maskable-192.png / icon-maskable-512.png
"""
from __future__ import annotations

import shutil
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRAND = ROOT / "assets" / "brand"
PUBLIC = ROOT / "webui" / "public"
ICONS_DIR = PUBLIC / "icons"

FULL_SVG = BRAND / "whale-logo.svg"
SMALL_SVG = BRAND / "whale-logo-small.svg"
MASKABLE_SVG = BRAND / "whale-logo-maskable.svg"

ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def _write_ico(path: Path, frames: list[tuple[int, bytes]]) -> None:
    """写多帧 PNG-compressed ICO（Vista+ 原生支持，可为每个尺寸嵌入不同母版）。"""
    count = len(frames)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries: list[bytes] = []
    blobs: list[bytes] = []
    for size, data in frames:
        dim = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset))
        blobs.append(data)
        offset += len(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + b"".join(entries) + b"".join(blobs))


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        print(f"缺少 playwright，无法渲染 SVG 母版：{exc}")
        print("请先安装：pip install playwright && playwright install chromium")
        return 1

    for svg in (FULL_SVG, SMALL_SVG, MASKABLE_SVG):
        if not svg.is_file():
            print(f"缺少品牌母版：{svg}")
            return 1

    svgs = {
        "full": FULL_SVG.read_text(encoding="utf-8"),
        "small": SMALL_SVG.read_text(encoding="utf-8"),
        "maskable": MASKABLE_SVG.read_text(encoding="utf-8"),
    }
    rendered: dict[tuple[str, int], bytes] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 64, "height": 64}, device_scale_factor=1)

        def render(kind: str, size: int) -> bytes:
            key = (kind, size)
            if key in rendered:
                return rendered[key]
            page.set_viewport_size({"width": size, "height": size})
            html = (
                "<!doctype html><html><head><meta charset='utf-8'><style>"
                "html,body{margin:0;padding:0;background:transparent;overflow:hidden}"
                f"svg{{display:block;width:{size}px;height:{size}px}}"
                f"</style></head><body>{svgs[kind]}</body></html>"
            )
            page.set_content(html)
            data = page.screenshot(omit_background=True, type="png")
            rendered[key] = data
            return data

        # 1) Windows 应用图标：小尺寸用简化母版，大尺寸用完整母版
        app_frames = [(s, render("small" if s <= 96 else "full", s)) for s in ICO_SIZES]
        _write_ico(ROOT / "app.ico", app_frames)

        # 2) 品牌预览图
        (BRAND / "app-icon-256.png").write_bytes(render("full", 256))
        (BRAND / "app-icon-512.png").write_bytes(render("full", 512))

        # 3) Web / PWA 图标
        PUBLIC.mkdir(parents=True, exist_ok=True)
        ICONS_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SMALL_SVG, PUBLIC / "favicon.svg")
        _write_ico(PUBLIC / "favicon.ico",
                   [(s, render("small", s)) for s in (16, 32, 48)])
        (PUBLIC / "favicon-16.png").write_bytes(render("small", 16))
        (PUBLIC / "favicon-32.png").write_bytes(render("small", 32))
        (PUBLIC / "apple-touch-icon.png").write_bytes(render("full", 180))
        (ICONS_DIR / "icon-192.png").write_bytes(render("full", 192))
        (ICONS_DIR / "icon-512.png").write_bytes(render("full", 512))
        (ICONS_DIR / "icon-maskable-192.png").write_bytes(render("maskable", 192))
        (ICONS_DIR / "icon-maskable-512.png").write_bytes(render("maskable", 512))
        browser.close()

    print("图标生成完成：")
    for rel in (
        "app.ico",
        "assets/brand/app-icon-256.png",
        "assets/brand/app-icon-512.png",
        "webui/public/favicon.svg",
        "webui/public/favicon.ico",
        "webui/public/favicon-16.png",
        "webui/public/favicon-32.png",
        "webui/public/apple-touch-icon.png",
        "webui/public/icons/icon-192.png",
        "webui/public/icons/icon-512.png",
        "webui/public/icons/icon-maskable-192.png",
        "webui/public/icons/icon-maskable-512.png",
    ):
        print(f"  - {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
