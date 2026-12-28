"""可选依赖清单（依赖状态对话框）。

从 main.py 中拆出，供依赖检测/UI 展示使用。
格式：(导入名, 显示名, 影响功能, 安装命令)
"""

OPTIONAL_DEPS = [
    ("PIL", "Pillow", "图片处理/应用内图片预览/OCR/图表/图标", "pip install pillow"),
    ("pyautogui", "pyautogui", "桌面 RPA（鼠标/键盘/屏幕坐标）", "pip install pyautogui"),
    ("uiautomation", "uiautomation", "RPA 语义层（Chrome/微信/Electron 控件定位与 Invoke）", "pip install uiautomation"),
    ("pystray", "pystray", "系统托盘常驻", "pip install pystray"),
    ("playwright", "playwright", "浏览器内核(chromium)供 browser_navigate 访问任意站；pip 已随核心自动装，html 渲染工具走系统 Edge 无需内核", "playwright install chromium"),
    ("faster_whisper", "faster-whisper", "语音转文字", "pip install faster-whisper"),
    ("sounddevice", "sounddevice", "实时语音对话录音（voice_chat_loop）", "pip install sounddevice numpy"),
    ("edge_tts", "edge-tts", "在线神经网络音色/更自然朗读（缺失自动回退 SAPI）", "pip install edge-tts"),
    ("fitz", "PyMuPDF", "PDF 提取", "pip install PyMuPDF"),
    ("reportlab", "reportlab", "PDF 生成", "pip install reportlab"),
    ("docx", "python-docx", "Word 读写", "pip install python-docx"),
    ("olefile", "olefile", "旧版 .doc 原生解析", "pip install olefile"),
    ("pptx", "python-pptx", "PPT 读取", "pip install python-pptx"),
    ("feedparser", "feedparser", "RSS 聚合/网页采集", "pip install feedparser"),
    ("qrcode", "qrcode", "二维码生成", "pip install qrcode"),
    ("pyzbar", "pyzbar", "二维码识别", "pip install pyzbar（另需系统 zbar）"),
    ("diskcache", "diskcache", "KV 存储", "pip install diskcache"),
    ("imageio_ffmpeg", "imageio-ffmpeg", "音视频处理（内置 ffmpeg）", "pip install imageio-ffmpeg"),
    ("markdown", "markdown", "Markdown→HTML（公众号写作插件）", "pip install markdown"),
    ("win32com", "pywin32", "语音朗读/语音合成", "pip install pywin32"),
    ("tiktoken", "tiktoken", "精确 token 估算（缺省回退字符估算）", "pip install tiktoken"),
    ("pygments", "Pygments", "代码块语法高亮", "pip install pygments"),
    ("ebooklib", "ebooklib", "EPUB 电子书阅读", "pip install ebooklib"),
    ("mobi", "mobi", "MOBI 电子书阅读", "pip install mobi"),
    ("extract_msg", "extract-msg", "Outlook .msg 邮件阅读", "pip install extract-msg"),
    ("py7zr", "py7zr", "7z 压缩包", "pip install py7zr"),
    ("rarfile", "rarfile", "RAR 压缩包（另需 unrar/unar）", "pip install rarfile"),
    ("pyopencl", "pyopencl", "GPU 计算加速（渲染/逐帧合成；缺失自动回退 CPU）", "pip install pyopencl"),
]

# ── 启动自检：自动安装清单（缺了影响基础体验，首启用清华源自动装）────
# 格式：(导入名, pip 包名, 显示名)
AUTO_INSTALL_DEPS = [
    ("openai", "openai", "核心 API 网关"),
    ("httpx", "httpx", "网络请求"),
    ("aiohttp", "aiohttp", "QQ 官方 Bot WebSocket"),
    ("pystray", "pystray", "系统托盘图标"),
    ("win32com", "pywin32", "托盘 / 语音"),
    ("PIL", "Pillow", "图片处理 / 图标"),
    ("cryptography", "cryptography", "大脑免密快照"),
    ("tiktoken", "tiktoken", "token 精确估算"),
    ("pygments", "pygments", "代码高亮"),
    ("markdown", "markdown", "Markdown→HTML（公众号写作插件）"),
    ("diskcache", "diskcache", "KV 存储"),
    ("psutil", "psutil", "系统自检"),
    ("pyautogui", "pyautogui", "桌面 RPA"),
    ("fitz", "PyMuPDF", "PDF 提取"),
    ("reportlab", "reportlab", "PDF 生成"),
    ("docx", "python-docx", "Word 读写"),
    ("olefile", "olefile", "旧版 .doc 原生解析（olefile piece table）"),
    ("pptx", "python-pptx", "PPT 读取"),
    ("feedparser", "feedparser", "RSS 聚合"),
    ("qrcode", "qrcode", "二维码生成"),
    ("imageio_ffmpeg", "imageio-ffmpeg", "音视频处理"),
    ("openpyxl", "openpyxl", "Excel 读写"),
    ("matplotlib", "matplotlib", "数据图表"),
    ("curl_cffi", "curl_cffi", "被墙站点抓取"),
    ("sounddevice", "sounddevice", "实时语音录音"),
    ("edge_tts", "edge-tts", "在线神经音色"),
    ("ebooklib", "ebooklib", "EPUB 电子书阅读"),
    ("mobi", "mobi", "MOBI 电子书阅读"),
    ("extract_msg", "extract-msg", "Outlook .msg 邮件阅读"),
    ("py7zr", "py7zr", "7z 压缩包"),
    ("numpy", "numpy", "数值计算 / 语音分析"),
    ("pymysql", "pymysql", "MySQL 数据库"),
    ("psycopg2", "psycopg2-binary", "PostgreSQL 数据库"),
    ("playwright", "playwright", "浏览器渲染 / HTML 转图"),  # html_render/web_screenshot 依赖；chromium 内核另按需装
]

# ── 依赖分层（P1-4）────────────────────────────────────────────────────
# 真正硬核心 = 「启动 + 对话 + 配置 + 安全底线」必需：只有这两个包在主模块顶层被 import，
# 缺任一则应用无法启动；对应 requirements-core.txt（tools/check_deps.py 校验子集关系）。
# AUTO_INSTALL_DEPS 其余 32 项为按能力域分层的能力依赖：bootstrap 默认一并安装，
# 缺失时对应工具显式报错/引导安装，不影响基础对话；HEAVY_DEPS 则为重型可选（设置页按需装）。
CORE_IMPORT_NAMES = ("openai", "httpx")
CORE_DEPS = [d for d in AUTO_INSTALL_DEPS if d[0] in CORE_IMPORT_NAMES]
CAPABILITY_DEPS = [d for d in AUTO_INSTALL_DEPS if d[0] not in CORE_IMPORT_NAMES]

# ── 重型 / 需系统组件：可选安装（首启弹窗勾选，用户取舍）──────────────────
# 字段：import(导入名) label(能力名) desc(能力说明) pip(pip包名, 可空)
#       post_cmd(装后额外命令, 可空) note(补充提示)
HEAVY_DEPS = [
    {
        "import": "playwright",
        "label": "浏览器自动化 / 网页截图（含内核）",
        "desc": "控制浏览器、抓取网页、页面截图（完整 chromium 内核，可访问任意站点）",
        "pip": "playwright",
        "post_cmd": ["playwright", "install", "chromium"],
        "note": "playwright pip 已随核心自动安装；此处仅额外下载 Chromium（约 150MB）供 browser_navigate 访问任意站。html_render/html_to_ppt/html_to_pdf 走系统 Edge，无需此项",
    },
    {
        "import": "piper",
        "label": "Piper 本地语音",
        "desc": "完全本地离线神经 TTS：中文模型 20-60MB、断网可用、CPU 实时（VITS+ONNX）",
        "pip": "piper-tts[zh] g2pW sentence_stream unicode_rbnf",
        "post_cmd": None,
        "note": "安装完成后自动下载中文语音模型（约 220MB，含 g2pW 音素模型，官方源超时自动回退镜像）",
    },
    {
        "import": "faster_whisper",
        "label": "本地语音转写",
        "desc": "离线把语音转成文字（不联网）",
        "pip": "faster-whisper",
        "post_cmd": None,
        "note": "首次转写时下载模型（约 300 MB）",
    },
    {
        "import": "pyzbar",
        "label": "二维码识别",
        "desc": "识别图片中的二维码 / 条码",
        "pip": "pyzbar",
        "post_cmd": None,
        "note": "另需系统 zbar 库（pip 不含 DLL，可能仍需手动装）",
    },
    {
        "import": "rarfile",
        "label": "RAR 解压",
        "desc": "解压 RAR 压缩包",
        "pip": "rarfile",
        "post_cmd": None,
        "note": "另需 unrar 命令（可下载 UnRAR.exe 放 PATH）",
    },
]

# ── 安装执行（单一来源：bootstrap / 启动器 / 应用内向导 / 设置页共用）──────
# P1-3：选解释器 / 装包 / 重试 / 换源 / 校验 / 进度回调 / 日志落盘全部收口在本模块；
# bootstrap.py、web_app.py、api_server.py 只保留薄封装，不再各自维护 pip/uv 命令拼装。
import contextlib
import importlib.util
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from urllib.parse import urlparse

PIP_MIRROR = os.environ.get("WHALETALK_PIP_MIRROR", "https://pypi.tuna.tsinghua.edu.cn/simple")
OFFICIAL_PYPI = "https://pypi.org/simple"
INSTALL_LOG_NAME = "install.log"


def _base_dir(base_dir=None):
    return os.path.abspath(base_dir or os.path.dirname(os.path.abspath(__file__)))


def install_log_path(base_dir=None, log_path=None):
    """安装日志统一落盘路径：显式 path > WHALETALK_INSTALL_LOG > <运行时数据目录>/install.log。

    解析口径与 runtime 一致但不触发旧数据迁移（bootstrap 进程早于 web_app 打印迁移提示）：
    env WHALETALK_DATA_DIR → 安装版 %LOCALAPPDATA%\\WhaleTalk\\data → 便携/源码 <base>/data。
    """
    if log_path:
        return os.path.abspath(log_path)
    env_log = os.environ.get("WHALETALK_INSTALL_LOG", "").strip()
    if env_log:
        return os.path.abspath(env_log)
    base = _base_dir(base_dir)
    try:
        import runtime
        env_dir = os.environ.get("WHALETALK_DATA_DIR", "").strip()
        if env_dir:
            data = env_dir
        elif runtime.is_installed(base):
            data = os.path.join(runtime.installed_root(), "data")
        else:
            data = os.path.join(base, "data")
    except Exception:  # silent-except: runtime 不可用时回退程序目录 data/
        data = os.path.join(base, "data")
    return os.path.join(data, INSTALL_LOG_NAME)


def append_install_log(line, log_path=None, base_dir=None):
    """向统一安装日志追加一行；写失败不得影响安装流程。返回实际路径。"""
    path = install_log_path(base_dir=base_dir, log_path=log_path)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(str(line) + "\n")
            f.flush()
    except Exception:  # silent-except: 日志写入失败不影响安装主流程
        pass
    return path


def _emit(line, on_line=None, log_path=None):
    """统一输出：同时落盘 install.log 并转发给调用方回调（进度窗 / NDJSON / print）。"""
    if line is None:
        return
    append_install_log(line, log_path=log_path)
    if on_line:
        on_line(line)

# 每包安装超时与重试（防单个包卡死拖停全部依赖）；可由 WHALETALK_PIP_INSTALL_TIMEOUT /
# WHALETALK_PIP_RETRIES 覆盖；超时 <=0 = 不限。
try:
    PIP_INSTALL_TIMEOUT = int(os.environ.get("WHALETALK_PIP_INSTALL_TIMEOUT", "300") or 300)
except Exception:
    PIP_INSTALL_TIMEOUT = 300
try:
    PIP_RETRIES = int(os.environ.get("WHALETALK_PIP_RETRIES", "1") or 0)
except Exception:
    PIP_RETRIES = 1

# ── pip 代理预检：系统代理已配置但不可达时自动绕过 ─────────────────────
# 真实故障：Windows 系统代理（如 Clash 127.0.0.1:7890）残留为「已启用」但进程
# 未运行，pip 经 requests 继承该代理 → 所有安装请求 WinError 10061，整批失败，
# 而用户往往以为「脚本坏了」。此处先探测，不可达则设 NO_PROXY=* 让本进程后续
# pip 直连（代理存活时不干预）；WHALETALK_SKIP_PROXY_CHECK=1 可禁用。
_PROXY_GUARDED = False
_PROXY_ENV_KEYS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")


def _pick_proxy(server):
    """从 Windows ProxyServer 取值：'host:port' 或 'http=h:p;https=h:p'。"""
    server = str(server or "").strip()
    if not server:
        return None
    if "=" in server:
        parts = dict(p.split("=", 1) for p in server.split(";") if "=" in p)
        return parts.get("https") or parts.get("http") or next(iter(parts.values()), None)
    return server


def _effective_proxy_env():
    """返回 pip 将使用的代理 URL（环境变量优先，其次 Windows 注册表系统代理），无则 None。"""
    for name in _PROXY_ENV_KEYS:
        val = os.environ.get(name)
        if val:
            return val
    if os.name != "nt":
        return None
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except Exception:
        return None
    return _pick_proxy(server) if enabled else None


def _proxy_hostport(proxy):
    """'host:port' / 'scheme://host:port' → (host, port)；无法解析返回 None。"""
    if not proxy:
        return None
    raw = proxy if "://" in proxy else "http://" + proxy
    try:
        u = urlparse(raw)
    except Exception:
        return None
    if not u.hostname:
        return None
    return u.hostname, (u.port or (443 if u.scheme == "https" else 80))


def _socket_reachable(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def bypass_dead_system_proxy(on_line=None):
    """系统代理已配置但不可达 → 设 NO_PROXY=* 让本进程后续直连（幂等，只探测一次）。

    通用版（pip 安装 / LLM 客户端 / 联网工具共用）。真实故障：Windows 系统代理
    （如 Clash 127.0.0.1:7890）残留为「已启用」但进程未运行，httpx/requests 继承该
    代理 → 所有请求 WinError 10061，而用户看到的是「AI 不回复且无报错」。

    代理存活或未配置时不做任何改动；WHALETALK_SKIP_PROXY_CHECK=1 可禁用。
    返回提示文本（未触发为 None）。
    """
    global _PROXY_GUARDED
    if _PROXY_GUARDED:
        return None
    _PROXY_GUARDED = True
    if os.environ.get("WHALETALK_SKIP_PROXY_CHECK") == "1":
        return None
    proxy = _effective_proxy_env()
    hp = _proxy_hostport(proxy)
    if not hp:
        return None
    if _socket_reachable(*hp):
        return None
    for name in ("NO_PROXY", "no_proxy"):
        os.environ[name] = "*"
    msg = f"[代理] 检测到系统代理 {hp[0]}:{hp[1]} 不可达 → 本次运行自动绕过（直连）"
    if on_line:
        on_line(msg)
    return msg


def guard_pip_proxy(on_line=None):
    """pip 安装前调用：系统代理不可达则绕过直连（guard 共用）。"""
    return bypass_dead_system_proxy(on_line)

# ── 安装状态（供前端轮询展示进度：启动后台安装时实时可见）────────────────
_INSTALL_LOCK = threading.Lock()
_INSTALL = {"running": False, "done": 0, "total": 0, "current": "", "failed": []}


def install_state():
    """当前安装状态副本：{running, done, total, current, failed}。"""
    with _INSTALL_LOCK:
        return dict(_INSTALL)


def install_many(miss, on_line=None, python=None, installer="auto", offline=False,
                 wheel_dir=None, uv_cmd=None, log_path=None):
    """批量安装并实时更新全局状态（应用内向导 / 后台补装 / 设置页共用）。

    miss: [(pip 包名/规格, 显示名)]；on_line: 每行输出回调；python: 目标解释器（默认当前）。
    单包超时/失败**不中断**后续包——逐个隔离执行，全部尝试完才返回；重试/换源/超时/日志
    全部走 install_spec 单一实现。
    返回 (全部成功?, 失败显示名列表)。
    """
    with _INSTALL_LOCK:
        _INSTALL.update({"running": True, "done": 0, "total": len(miss),
                         "current": miss[0][1] if miss else "", "failed": []})
    failed = []
    try:
        for i, (pkg, label) in enumerate(miss, 1):
            with _INSTALL_LOCK:
                _INSTALL["done"] = i - 1
                _INSTALL["current"] = label
            try:
                ok = install_spec(pkg, on_line=on_line, python=python, installer=installer,
                                  offline=offline, wheel_dir=wheel_dir, uv_cmd=uv_cmd,
                                  log_path=log_path)
            except Exception as e:  # noqa: BLE001 - 单包异常不得中断其余包
                _emit(f"[{label}] 安装异常: {e}", on_line, log_path)
                ok = False
            if not ok:
                failed.append(label)
            with _INSTALL_LOCK:
                _INSTALL["done"] = i
        return len(failed) == 0, failed
    finally:
        with _INSTALL_LOCK:
            _INSTALL.update({"running": False, "current": "", "failed": failed})


def run_verbose(cmd, on_line=None, timeout=None):
    """逐行执行命令，实时回调每行输出；超时强制终止（防卡死拖停全部依赖）。

    用独立 reader 线程逐行读 stdout（阻塞读不影响超时检测），
    主循环轮询 poll() + 超时 kill。返回 returncode。timeout<=0 = 不限。
    """
    if timeout is None:
        timeout = PIP_INSTALL_TIMEOUT
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, errors="replace")
    except Exception as e:  # noqa: BLE001
        if on_line:
            on_line(f"无法启动: {e}")
        return 1
    q = queue.Queue()

    def _reader():
        try:
            for line in proc.stdout or []:
                q.put(line.rstrip("\n").rstrip("\r"))
        except Exception:
            pass
        q.put(None)

    threading.Thread(target=_reader, daemon=True).start()
    start = time.monotonic()
    while True:
        try:
            line = q.get(timeout=0.5)
            if line is None:
                break
            if on_line and line:
                on_line(line)
        except queue.Empty:
            if proc.poll() is not None:
                continue  # 进程已退，等 reader 收尾（EOF → None）
            if timeout and timeout > 0 and time.monotonic() - start > timeout:
                try:
                    proc.kill()
                except Exception:
                    pass
                if on_line:
                    on_line(f"[超时] 命令超过 {int(timeout)}s 已强制终止")
                return 1
    try:
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    return proc.returncode


def _split_spec(spec):
    return [p for p in str(spec).split() if p.strip()]


def _pip_cmd(python, pkgs, mirror=None, offline=False, wheel_dir=None):
    cmd = [python, "-m", "pip", "install"] + pkgs
    if offline:
        cmd += ["--no-index", "--find-links", wheel_dir]
    else:
        cmd += ["-i", mirror or PIP_MIRROR, "--timeout", "20", "--retries", "2"]
    cmd += ["--disable-pip-version-check", "--no-warn-script-location"]
    return cmd


def _uv_install_cmd(uv_cmd, python, pkgs, mirror=None, offline=False, wheel_dir=None):
    cmd = list(uv_cmd) + ["pip", "install", "--python", python]
    if offline:
        cmd += ["--no-index", "--find-links", wheel_dir]
    else:
        cmd += ["-i", mirror or PIP_MIRROR]
    return cmd + pkgs


def install_spec(spec, on_line=None, python=None, installer="auto", offline=False,
                 wheel_dir=None, mirrors=None, uv_cmd=None, retries=None,
                 timeout=None, log_path=None):
    """统一安装引擎：单个规格（可空格分隔多包）走 pip 或 uv，带超时/重试/换源/日志。

    installer: auto（有 uv 用 uv，否则 pip）/ pip / uv。
    mirrors: 依次尝试的源（默认 [PIP_MIRROR]）；自愈传 [OFFICIAL_PYPI]。
    retries: 总重试次数（默认 PIP_RETRIES）；尝试次数 = retries + 1，源按 mirrors 轮换。
    每行输出同时落盘 install.log 并转发 on_line（进度窗 / NDJSON / 终端）。
    """
    pkgs = _split_spec(spec)
    if not pkgs:
        _emit("[pip] 包名为空，跳过", on_line, log_path)
        return False
    msg = guard_pip_proxy()
    if msg:
        _emit(msg, on_line, log_path)
    exe = python or sys.executable
    if installer == "auto":
        resolved_uv = uv_cmd if uv_cmd is not None else find_uv_cmd()
        installer = resolve_installer("auto", bool(resolved_uv))
        uv_cmd = resolved_uv
    elif installer == "uv" and not uv_cmd:
        uv_cmd = find_uv_cmd()
        if not uv_cmd:
            _emit("[引导] ⚠ 未找到 uv，回退 pip", on_line, log_path)
            installer = "pip"
    base_retries = PIP_RETRIES if retries is None else max(0, int(retries))
    chain = list(mirrors) if mirrors else [PIP_MIRROR]
    if not chain:
        chain = [PIP_MIRROR]
    _timeout = PIP_INSTALL_TIMEOUT if timeout is None else timeout
    tail = deque(maxlen=8)
    last_err = ""
    for attempt in range(base_retries + 1):
        mirror = chain[min(attempt, len(chain) - 1)]
        if installer == "uv" and uv_cmd:
            cmd = _uv_install_cmd(uv_cmd, exe, pkgs, mirror=mirror,
                                  offline=offline, wheel_dir=wheel_dir)
        else:
            cmd = _pip_cmd(exe, pkgs, mirror=mirror, offline=offline, wheel_dir=wheel_dir)
        tail.clear()

        def _sink(line, _tail=tail, _on_line=on_line, _log_path=log_path):
            if line:
                _tail.append(str(line))
                _emit(line, _on_line, _log_path)

        try:
            rc = run_verbose(cmd, _sink, timeout=_timeout)
        except Exception as e:  # noqa: BLE001 - 引擎不向调用方抛异常
            rc = 1
            last_err = str(e)
        if rc == 0:
            return True
        last_err = " | ".join(list(tail)[-3:])[-300:] or last_err or f"退出码 {rc}"
        if attempt < base_retries:
            _emit(f"[{spec}] 第 {attempt + 1} 次失败（{last_err[:120]}），重试…", on_line, log_path)
    _emit(f"[{spec}] 安装失败：{last_err[:200]}", on_line, log_path)
    return False


def pip_install(pkg, on_line=None, python=None, log_path=None):
    """用清华源安装包：带超时 + 失败重试，防单包卡死拖停全部依赖（install_spec 的 pip 薄封装）。"""
    return install_spec(pkg, on_line=on_line, python=python, installer="pip",
                        mirrors=[PIP_MIRROR], retries=PIP_RETRIES, log_path=log_path)


def pip_install_from(spec, mirror=None, on_line=None, python=None, log_path=None):
    """用指定镜像源安装单个规格（供自愈换源重试）。mirror=None 用默认源。"""
    return install_spec(spec, on_line=on_line, python=python, installer="pip",
                        mirrors=[mirror or PIP_MIRROR], retries=0, log_path=log_path)


def install_optional(dep, on_line=None, python=None, log_path=None, installer="auto"):
    """安装一个可选（重型）依赖：pip/uv 装 + 可选后续命令（如下载 Chromium）。"""
    exe = python or sys.executable
    ok = True
    if dep.get("pip"):
        ok = install_spec(dep["pip"], on_line=on_line, python=exe,
                          installer=installer, log_path=log_path) and ok
    if ok and dep.get("post_cmd"):
        post = list(dep["post_cmd"])
        _emit("$ " + " ".join(post), on_line, log_path)

        def _post_sink(line, _on_line=on_line, _log_path=log_path):
            if line:
                _emit(line, _on_line, _log_path)

        ok = (run_verbose([exe, "-m"] + post, _post_sink, timeout=PIP_INSTALL_TIMEOUT) == 0) and ok
    return ok


def find_dep(key):
    """按 import 名或能力名匹配依赖条目（重型优先，其次自动安装清单），未命中 None。"""
    for d in HEAVY_DEPS:
        if str(key) in (d.get("import"), d.get("label")):
            return d
    for imp, pkg, label in AUTO_INSTALL_DEPS:
        if str(key) in (imp, label):
            return {"import": imp, "label": label, "pip": pkg, "post_cmd": None, "note": ""}
    return None


def install_by_key(key, on_line=None):
    """按 import 名或能力名从 HEAVY_DEPS / AUTO_INSTALL_DEPS 找到并安装，返回 (ok, dep)。"""
    d = find_dep(key)
    if d is None:
        return False, None
    return install_optional(d, on_line), d


# ── 解释器 / 虚拟环境 / 安装器决策（bootstrap 与启动器共用）────────────────
def uv_candidates(base_dir=None):
    """uv 可执行文件候选路径：WHALETALK_UV → PATH → 启动器下载目录 → 仓库 .tools → 便携包。"""
    base = _base_dir(base_dir)
    cands = []
    env_uv = os.environ.get("WHALETALK_UV")
    if env_uv:
        cands.append(env_uv)
    found = shutil.which("uv")
    if found:
        cands.append(found)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(os.path.join(local, "WhaleTalk", "bin", "uv.exe"))
    cands.append(os.path.join(base, ".tools", "bin", "uv.exe"))
    cands.append(os.path.join(base, "portable", "uv.exe"))
    return cands


def find_uv_cmd(candidates=None, python=None):
    """返回 uv 命令前缀（['<path>/uv'] 或 [python, '-m', 'uv']），没有则 None。"""
    exe_py = python or sys.executable
    for exe in (candidates if candidates is not None else uv_candidates()):
        if exe and os.path.isfile(exe):
            return [exe]
    with contextlib.suppress(Exception):
        r = subprocess.run([exe_py, "-m", "uv", "--version"],
                           capture_output=True, text=True, timeout=15, errors="replace")
        if r.returncode == 0:
            return [exe_py, "-m", "uv"]
    return None


def venv_python(venv_dir):
    """venv 内解释器路径（跨平台）。"""
    if os.name == "nt":
        return os.path.join(venv_dir, "Scripts", "python.exe")
    return os.path.join(venv_dir, "bin", "python")


def resolve_installer(requested, uv_available):
    """安装器决策：pip / uv / auto（有 uv 就 uv，否则 pip；uv 不可用时回退 pip）。"""
    if requested == "pip":
        return "pip"
    return "uv" if uv_available else "pip"


def offline_flags(offline, wheel_dir):
    """离线安装参数：返回 (pip 环境变量, 命令行参数)。"""
    if not offline:
        return {}, []
    env = {"PIP_NO_INDEX": "1", "PIP_FIND_LINKS": wheel_dir,
           "UV_NO_INDEX": "1", "UV_FIND_LINKS": wheel_dir}
    return env, ["--no-index", "--find-links", wheel_dir]


def ensure_venv(venv_dir, use_uv=False, uv_cmd=None, python=None, on_line=None):
    """确保 venv 存在；返回 (解释器路径, 是否新建, 错误文本)。

    use_uv 时优先 `uv venv --seed`（秒建且带 pip，保证 web_app 自检回退 pip 也能用）。
    """
    py = venv_python(venv_dir)
    if os.path.exists(py):
        return py, False, None
    exe = python or sys.executable
    parent = os.path.dirname(os.path.abspath(venv_dir))
    if parent and not os.path.isdir(parent):
        try:
            os.makedirs(parent, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            return py, False, f"无法创建目录 {parent}：{e}"
    _emit(f"[引导] 创建虚拟环境 {venv_dir} …", on_line)
    if use_uv and uv_cmd:
        rc = 1
        with contextlib.suppress(Exception):
            rc = subprocess.call(list(uv_cmd) + ["venv", "--seed", "--python", exe, venv_dir])
        if rc == 0 and os.path.exists(py):
            return py, True, None
        _emit("[引导] ⚠ uv 创建失败，回退 python -m venv", on_line)
    try:
        rc = subprocess.call([exe, "-m", "venv", venv_dir])
    except Exception as e:  # noqa: BLE001
        return py, False, f"无法调用 venv 模块：{e}"
    if rc != 0 or not os.path.exists(py):
        hint = "（Debian/Ubuntu 可 `apt install python3-venv`）" if os.name != "nt" else ""
        return py, False, f"虚拟环境创建失败{hint}"
    return py, True, None


# ── requirements 解析 / 依赖探测 / 安装编排 / 自愈校验（单一来源）──────────
def parse_requirements(path):
    """解析 requirements 文件为规格列表（去注释/空行/选项，支持反斜杠续行）。"""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", errors="replace") as f:
        raw_lines = f.read().splitlines()
    logical, buf = [], ""
    for line in raw_lines:
        stripped = line.rstrip()
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
            continue
        logical.append(buf + stripped)
        buf = ""
    if buf:
        logical.append(buf)
    specs = []
    for line in logical:
        line = re.sub(r"\s+#.*$", "", line).strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue  # 注释、空行、--index-url/-r/-e 等选项：核心清单不含
        specs.append(line)
    return specs


def is_importable(name):
    """检查模块能否在当前解释器导入（依赖状态检测用）。"""
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:  # noqa: BLE001
        return False


def missing_packages(entries=None, finder=None):
    """当前进程内探测缺失依赖，返回 [(pip包名, 显示名)]（应用内自检/前端清单共用）。"""
    entries = AUTO_INSTALL_DEPS if entries is None else entries
    find = finder or is_importable
    out = []
    for imp, pkg, label in entries:
        try:
            ok = bool(find(imp))
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            out.append((pkg, label))
    return out


def probe_missing(python, entries=None, base_dir=None, timeout=60):
    """用目标解释器探测核心依赖缺失项（返回 pip 包名列表）；探测失败返回 None。"""
    base = _base_dir(base_dir)
    if entries is None:
        code = (
            "import importlib.util, sys\n"
            f"sys.path.insert(0, {base!r})\n"
            "try:\n"
            "    import deps\n"
            "except Exception:\n"
            "    print('__ERR__'); raise SystemExit(0)\n"
            "for imp, pkg, _ in deps.AUTO_INSTALL_DEPS:\n"
            "    try:\n"
            "        if importlib.util.find_spec(imp) is None:\n"
            "            print(pkg)\n"
            "    except Exception:\n"
            "        print(pkg)\n"
        )
    else:
        pairs = [(e[0], e[1]) for e in entries]
        code = (
            "import importlib.util, sys\n"
            f"for imp, pkg in {pairs!r}:\n"
            "    try:\n"
            "        if importlib.util.find_spec(imp) is None:\n"
            "            print(pkg)\n"
            "    except Exception:\n"
            "        print(pkg)\n"
        )
    try:
        r = subprocess.run([python, "-c", code], capture_output=True, text=True,
                           timeout=timeout, errors="replace")
    except Exception:  # noqa: BLE001
        return None
    if r.returncode != 0 or "__ERR__" in (r.stdout or ""):
        return None
    return [x for x in (r.stdout or "").strip().splitlines() if x.strip()]


def install_specs(python, specs, on_line=None, installer="auto", offline=False,
                  wheel_dir=None, uv_cmd=None, log_path=None, base_dir=None):
    """逐包安装规格列表：隔离失败、汇总报告，返回是否全部成功。"""
    specs = list(specs or [])
    if not specs:
        _emit("[引导] 未解析到依赖，跳过安装", on_line, log_path)
        return True
    base = _base_dir(base_dir)
    wheel_dir = wheel_dir or os.path.join(base, "wheels")
    if offline and not os.path.isdir(wheel_dir):
        _emit(f"[引导] ❌ 离线模式需要本地 wheel 目录：{wheel_dir}", on_line, log_path)
        _emit("       可先联网执行：pip install -r requirements.txt -d wheels", on_line, log_path)
        return False
    resolved_uv = uv_cmd if uv_cmd is not None else find_uv_cmd()
    installer = resolve_installer(installer, bool(resolved_uv))
    if installer == "uv" and not resolved_uv:
        _emit("[引导] ⚠ 未找到 uv，回退 pip", on_line, log_path)
        installer = "pip"
    env, _flags = offline_flags(offline, wheel_dir)
    for k, v in env.items():
        os.environ[k] = v
    if installer == "uv":
        _emit(f"[引导] 使用 uv 安装（{len(specs)} 项）…", on_line, log_path)
    else:
        _emit(f"[引导] 安装依赖（{len(specs)} 项 · 源 {PIP_MIRROR}）…", on_line, log_path)
    failed = []
    for i, spec in enumerate(specs, 1):
        _emit(f"[{i}/{len(specs)}] {spec}", on_line, log_path)
        ok = install_spec(spec, on_line=on_line, python=python, installer=installer,
                          offline=offline, wheel_dir=wheel_dir, uv_cmd=resolved_uv,
                          log_path=log_path)
        if not ok:
            failed.append(spec)
    if failed:
        _emit(f"[引导] ⚠ 以下 {len(failed)} 项安装失败：{', '.join(failed)}", on_line, log_path)
        _emit("       可检查网络/代理后重跑，或在程序内『设置 → 可选能力』重试。", on_line, log_path)
    return not failed


def install_requirements(python, req_files, on_line=None, installer="auto", offline=False,
                         wheel_dir=None, uv_cmd=None, base_dir=None, log_path=None):
    """解析 requirements 文件并安装（bootstrap / 启动器入口）。"""
    base = _base_dir(base_dir)
    specs = []
    for req in req_files:
        specs.extend(parse_requirements(req))
    return install_specs(python, specs, on_line=on_line, installer=installer,
                         offline=offline, wheel_dir=wheel_dir or os.path.join(base, "wheels"),
                         uv_cmd=uv_cmd, log_path=log_path, base_dir=base)


def selfheal(python, on_line=None, offline=False, probe=None, log_path=None):
    """安装后校验核心依赖；缺失则换官方源重试。返回仍缺失的包名列表（空=已齐全）。

    probe 默认用 probe_missing(python)；offline 模式不换源，直接返回缺失项；
    探测失败（None）不误报，返回 []。
    """
    probe_fn = probe or probe_missing
    missing = probe_fn(python)
    if not missing:  # None（无法探测）或 []（齐全）都视为"无明确缺失"
        return []
    if offline:
        return missing
    _emit(f"[引导] 校验发现 {len(missing)} 项核心依赖仍缺失，尝试换官方源自愈…", on_line, log_path)
    still = []
    for name in missing:
        _emit(f"[自愈] 换源重试 {name}", on_line, log_path)
        ok = pip_install_from(name, mirror=OFFICIAL_PYPI, on_line=on_line, python=python)
        if not ok:
            still.append(name)
    # 换源后再校验一次（只信实际可导入）
    after = probe_fn(python)
    return after if after is not None else still

