# -*- mode: python ; coding: utf-8 -*-
# 鲸语 WhaleTalk Web 打包配置（PyInstaller）
# 用法：pyinstaller WhaleTalk.spec --noconfirm
# 入口为 Web 版（v3.1）：api_server 同源服务 webui/dist，web_app.py 启动本地 API +
# 打开浏览器 + 系统托盘常驻（不再有 pywebview 原生窗口）。
# 大型可选依赖（playwright / faster-whisper / PyMuPDF 等）未安装时自动禁用，
# 此处显式排除，保持体积可控。

from PyInstaller.utils.hooks import collect_submodules

import os

_root = os.path.dirname(SPEC)
_webui_dist = os.path.join(_root, 'webui', 'dist')
# 只收集实际存在的资源：static/templates/evolutions 为旧 Tk 版遗留（已移除），
# 缺失时跳过；内置能力包 capabilities/ 必须随包分发。
_datas = [(name, dest) for name, dest in (
    ('static', 'static'),
    ('templates', 'templates'),
    ('capabilities', 'capabilities'),
    ('bundled_plugins', 'bundled_plugins'),
    ('evolutions', 'evolutions'),
    ('app.ico', '.'),
) if os.path.exists(os.path.join(_root, name))]
if os.path.isdir(_webui_dist):
    _datas.append((_webui_dist, 'webui/dist'))

a = Analysis(
    ['web_app.py'],
    pathex=[],
    binaries=[],
    datas=_datas,
    hiddenimports=[
        'tiktoken_ext.openai_public',
        'pystray',
        'plugin_system',
        'whale_plugin',
        'plugin_worker',
        # P0-1 巨石拆分：deepseek_client 经 `from agent_tools import *` 聚合导入，
        # 静态分析无法发现子模块，必须显式收集（新增域模块自动纳入）
    ] + collect_submodules('agent_tools') + collect_submodules('chat'),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'playwright',
        'faster_whisper',
        'pyzbar',
        'psycopg2',
        'fitz',
        'reportlab',
        'imageio_ffmpeg',
        'curl_cffi',
        'pptx',
        'PySide6',
        'PyQt5',
        'IPython',
        'pytest',
        'webview',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='WhaleTalk',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['app.ico'],
)
