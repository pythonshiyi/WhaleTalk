"""鲸语 WhaleTalk · 唯一启动入口（纯 Web + 托盘常驻）。

产品形态（v3.1 定版）：
- 浏览器是唯一界面：本地 API（127.0.0.1:8745）同源服务前端，优先用 Edge/Chrome
  应用窗口（--app）打开，任务栏显示品牌 favicon 与页面标题；找不到时退回默认浏览器。
- 本地 API 进程常驻后台：关浏览器标签页/浏览器不关服务；系统托盘提供状态角标、
  快捷控制菜单与「打开界面/复制地址/退出」。
- 托盘退出 = 停止服务 + 退出进程（不再有 pywebview 原生窗口，desktop.py 已废弃）。

原生软件体验：
- 品牌图标：app.ico / favicon.svg / PWA 图标同源母版（assets/brand/ 与
  tools/generate_brand_icons.py），桌面/任务栏/标签页/托盘视觉统一
- 桌面图标 + 开始菜单快捷方式（首次运行自动创建，--install-shortcuts 强制重建）
- 托盘图标状态角标（ok / busy / attention）+ 菜单：打开界面 / 复制访问地址 /
  开机自启 / 提示音 / 通知 / 桌面快捷方式 / 检查更新 / 退出
- 单实例：重复启动（exe/脚本）只打开浏览器，不重复起服务
- minimize_to_tray 开启时静默进托盘（不自动弹浏览器），托盘「打开界面」随时进入
- 开机自启：注册 HKCU Run（源码=pythonw 无窗 / 打包=exe 自身）

用法：
    python web_app.py             → 启动本地服务 + 打开浏览器 + 托盘常驻（推荐）
    python web_app.py --server    → 只启动 API 服务（终端常驻，供调试）
    python web_app.py --no-tray   → 常驻但不启用系统托盘（无 pystray 环境）
    python web_app.py --no-browser → 常驻但不自动打开浏览器（手动访问）
    python web_app.py --install-shortcuts → 强制重建桌面/开始菜单快捷方式
    python web_app.py --no-webui-build → 跳过自动构建前端（默认：未构建/源码更新时自动 npm run build）

退出方式：
- 系统托盘菜单「退出」（停止服务并退出）
- 终端 Ctrl+C（--server 模式）
"""
import argparse
import contextlib
import glob
import json
import os
import shutil
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

# 冻结（PyInstaller）模式下宿主用 `WhaleTalk.exe --plugin-worker <entry>` 启动插件子进程；
# 该分支必须在任何窗口/托盘/服务初始化之前执行并退出。
if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--plugin-worker":
    import plugin_worker
    raise SystemExit(plugin_worker.main(sys.argv[2:]))

APP_NAME = "鲸语 WhaleTalk"
API_PORT = 8745
WEBUI_DIR = os.path.join(BASE_DIR, "webui")

# 依赖清单单一来源：deps.py（硬核心 = 主模块顶层 import 的 CORE_DEPS）。
import deps as _deps_manifest  # noqa: E402


def _declare_dpi_aware():
    """尽早声明 DPI 感知：RPA 坐标在 125% 缩放下才不会被系统虚拟化偏 25%。

    必须在托盘/任何窗口创建前调用；工具模块内还会幂等补调一次（双保险）。
    """
    try:
        import ctypes
        try:
            # PROCESS_PER_MONITOR_DPI_AWARE = 2（Win8.1+）
            if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
                return
        except Exception:  # silent-except: 老系统无 shcore，继续降级
            pass
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # silent-except: 已由进程清单声明时调用会失败，属可接受
            pass
    except Exception:  # silent-except: 非 Windows / ctypes 不可用时不影响主流程
        pass


_declare_dpi_aware()


def _start_api(port):
    """确保本地 API 服务运行（幂等：已运行则复用）。"""
    import api_server
    try:
        import config_utils
        tok = str(config_utils.load_config().get("inbound_token") or "").strip()
    except Exception:
        tok = ""
    return api_server.start_server(port=port, token=tok)


def _probe_existing(port, timeout=1.5):
    """探测端口是否已是鲸语 API（/v1/token 可访问）。timeout 可缩短单次探测耗时。"""
    try:
        import socket
        t = max(0.2, float(timeout))
        with socket.create_connection(("127.0.0.1", int(port)), timeout=t):
            import urllib.request
            with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/v1/token",
                                        timeout=max(0.5, t)) as r:
                return r.status == 200
    except Exception:
        return False


# ── 单实例信息（P2-4）：把已启动实例的端口写到共享文件，新启动器据此定位既有实例 ──
def _instance_info_path():
    """单实例信息文件：%LOCALAPPDATA%\\WhaleTalk\\instance.json（跨便携/安装版共享）。"""
    import runtime
    return os.path.join(runtime.installed_root(), "instance.json")


def _write_instance_info(port, pid=None):
    """原子写入当前实例信息 {pid, port, started_at, base_dir}；写失败不影响启动。"""
    path = _instance_info_path()
    info = {
        "pid": int(pid if pid is not None else os.getpid()),
        "port": int(port),
        "started_at": time.time(),
        "base_dir": BASE_DIR,
    }
    with contextlib.suppress(Exception):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)
        os.replace(tmp, path)
    return info


def _read_instance_info():
    """读取单实例信息；文件缺失/损坏/端口非法返回 None。"""
    try:
        with open(_instance_info_path(), encoding="utf-8") as f:
            info = json.load(f)
        port = int(info.get("port"))
        if not (1 <= port <= 65535):
            return None
        info["port"] = port
        return info
    except Exception:  # silent-except: 信息文件缺失/损坏按无记录处理
        return None


def _clear_instance_info(port=None):
    """退出时清理当前实例信息（仅当记录端口匹配或未指定端口时删除）。"""
    try:
        path = _instance_info_path()
        if port is not None:
            info = _read_instance_info()
            if info and int(info.get("port")) != int(port):
                return
        os.remove(path)
    except Exception:  # silent-except: 文件已不在/无权限时忽略
        pass


def _candidate_instance_ports(requested_port=None):
    """定位既有实例时依次尝试的端口：请求端口 → 信息文件端口 → 默认端口（去重）。"""
    cands = []
    for p in (requested_port,
              (_read_instance_info() or {}).get("port"),
              API_PORT):
        try:
            p = int(p)
        except (TypeError, ValueError):
            continue
        if 1 <= p <= 65535 and p not in cands:
            cands.append(p)
    return cands


def _find_running_instance(requested_port=None):
    """返回已在运行的鲸语实例端口（请求端口 / 信息文件端口 / 默认端口），没有则 None。"""
    for p in _candidate_instance_ports(requested_port):
        if _probe_existing(p, timeout=1.0):
            return p
    return None


def _instance_wait_timeout():
    """等待另一启动器就绪的最长时间（默认 10s；WHALETALK_INSTANCE_WAIT 可覆盖）。"""
    try:
        v = float(os.environ.get("WHALETALK_INSTANCE_WAIT", "10") or 10)
        return max(0.0, v)
    except Exception:  # silent-except: 非法环境变量回退默认值
        return 10.0


def _wait_for_other_instance(requested_port, timeout=None, interval=0.4):
    """另一启动器持有单实例锁时，有限等待其服务就绪并返回端口；超时返回 None。

    旧实现固定 40×2s≈80s 空等；现改为有界等待（默认 10s）+ 每轮先查信息文件/默认端口，
    既能在同端口正常等待首个启动器，也不会因「已有实例占着别的端口」空等 80s。
    """
    limit = _instance_wait_timeout() if timeout is None else max(0.0, float(timeout))
    deadline = time.monotonic() + limit
    while True:
        for p in _candidate_instance_ports(requested_port):
            if _probe_existing(p, timeout=0.6):
                return p
        if time.monotonic() >= deadline:
            return None
        time.sleep(interval)


def _hide_console():
    """Windows：隐藏自身控制台窗口（python.exe / bat / 任意入口启动都不黑窗）。
    --server 调试模式保持可见；WHALETALK_NO_HIDE=1 可显式恢复。"""
    if os.environ.get("WHALETALK_NO_HIDE") == "1":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:
        pass


def _find_app_browser():
    """查找支持 --app 应用窗口模式的 Chromium 浏览器（Edge 优先，其次 Chrome）。

    WHALETALK_BROWSER_MODE=tab 时强制退回默认浏览器标签页。
    """
    try:
        if os.environ.get("WHALETALK_BROWSER_MODE", "").strip().lower() in ("tab", "browser", "default"):
            return ""
        import shutil
        candidates = []
        if os.name == "nt":
            pf = os.environ.get("ProgramFiles", r"C:\Program Files")
            pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
            local = os.environ.get("LOCALAPPDATA", "")
            candidates += [
                os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(local, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(local, "Google", "Chrome", "Application", "chrome.exe"),
            ]
            for name in ("msedge", "chrome"):
                found = shutil.which(name)
                if found:
                    candidates.append(found)
        for path in candidates:
            if path and os.path.isfile(path):
                return path
    # silent-except: 浏览器路径探测失败时返回空串，由 _open_browser 回退默认浏览器
    except Exception:
        pass
    return ""


def _open_browser(port):
    """打开鲸语界面：优先 Edge/Chrome 应用窗口（独立任务栏图标），失败退回默认浏览器。"""
    url = f"http://127.0.0.1:{port}/"
    try:
        exe = _find_app_browser()
        if exe:
            import subprocess
            flags = 0
            if os.name == "nt":
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                [exe, f"--app={url}", "--window-size=1440,920", "--no-first-run",
                 "--disable-features=Translate"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
            return
    # silent-except: 应用窗口启动失败（路径/权限变化）时退回默认浏览器标签页
    except Exception:
        pass
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def _target_and_args():
    """快捷方式目标：打包=exe 自身；源码=pythonw 无窗起 webui/start.py。"""
    if getattr(sys, "frozen", False):
        return sys.executable, []
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pyw if os.path.exists(pyw) else sys.executable
    return exe, [os.path.join(BASE_DIR, "webui", "start.py")]


def _create_shortcuts():
    """创建桌面 + 开始菜单快捷方式（幂等覆盖）；清理旧版 WhaleTalk.exe.lnk。返回 True/False。"""
    try:
        import subprocess
        import tempfile
        target, args = _target_and_args()
        ico = os.path.join(BASE_DIR, "app.ico")
        arg = " ".join(f'"{a}"' for a in args)
        # IconLocation 逗号必须放在引号内（"path,0"），放外面会变成 PowerShell 数组赋值被忽略 → 图标不生效
        icon_line = f'$s.IconLocation = "{ico},0"\r\n' if os.path.exists(ico) else ""
        make = (
            f"$s.TargetPath = '{target}'\r\n"
            f"$s.Arguments = '{arg}'\r\n"
            f"$s.WorkingDirectory = '{BASE_DIR}'\r\n"
            + icon_line
            + f"$s.Description = '{APP_NAME}（本地 AI 智能体）'\r\n"
            + "$s.Save()\r\n"
        )
        script = (
            "$ws = New-Object -ComObject WScript.Shell\r\n"
            # 清理旧版入口（老 pywebview/带黑窗的 WhaleTalk.exe 快捷方式），避免点错
            "Remove-Item ([Environment]::GetFolderPath('Desktop') + '\\WhaleTalk.exe.lnk') -ErrorAction SilentlyContinue\r\n"
            "Remove-Item ([Environment]::GetFolderPath('Programs') + '\\WhaleTalk.exe.lnk') -ErrorAction SilentlyContinue\r\n"
            f"$s = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\\{APP_NAME}.lnk')\r\n"
            + make
            + f"$s = $ws.CreateShortcut([Environment]::GetFolderPath('Programs') + '\\{APP_NAME}.lnk')\r\n"
            + make
        )
        fd, ps_path = tempfile.mkstemp(suffix=".ps1")
        os.close(fd)
        try:
            with open(ps_path, "w", encoding="utf-8-sig") as f:
                f.write(script)
            r = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path],
                capture_output=True, timeout=30,
            )
            return r.returncode == 0
        finally:
            try:
                os.remove(ps_path)
            except OSError:
                pass
    except Exception:
        return False


def _shortcuts_exist():
    """新入口快捷方式已就绪 且 不残留旧版 WhaleTalk.exe.lnk 且 目标指向当前项目。

    目标校验：旧项目/旧路径的快捷方式（同名文件已存在但指向别处）会被识别为过期，
    下次启动自动重建为指向当前 BASE_DIR 的入口（含鲸鱼图标）。
    """
    try:
        d = os.path.join(os.path.expanduser("~"), "Desktop", f"{APP_NAME}.lnk")
        old = os.path.join(os.path.expanduser("~"), "Desktop", "WhaleTalk.exe.lnk")
        if not os.path.exists(d) or os.path.exists(old):
            return False
        # 目标校验：lnk 二进制必须包含当前项目路径（UTF-16LE 或 ANSI 编码）
        base = BASE_DIR  # 如 D:\jingyu\WhaleTalk-main（lnk 内为单反斜杠原始形式）
        with open(d, "rb") as f:
            data = f.read()
        return (base.encode("utf-16-le") in data) or (base.encode("utf-8") in data)
    except Exception:
        return False


_MUTEX_HANDLE = None


def _single_instance_held():
    """进程级单实例互斥（Windows 命名 Mutex）。

    返回 True 表示**已有另一个启动器持有**（通常是正在启动服务、尚未就绪）。
    句柄保存在模块级，进程存活期间不释放。非 Windows / 异常一律返回 False（不阻断）。
    """
    global _MUTEX_HANDLE
    if os.environ.get("WHALETALK_ALLOW_MULTI_INSTANCE") == "1":
        # 评测/开发：不同端口 + 不同数据目录的实例必须能并存。
        # 默认仍全局单实例（托盘只应有一个），此开关只由显式环境变量打开。
        return False
    if os.name != "nt":
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.CreateMutexW(None, False, "Local\\WhaleTalk_SingleInstance")
        _MUTEX_HANDLE = h
        return k.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return False


def _start_tray(port, stop_cb):
    """启动系统托盘（委托 tray.TrayController）。返回控制器或 None。"""
    try:
        import threading

        import api_server
        import tray as tray_mod
    except Exception as e:
        print(f"[托盘] 不可用：{e}（--no-tray 可跳过）")
        return None

    def _open_path(p):
        try:
            if p and os.path.exists(p):
                os.startfile(p)  # noqa: S606  # Windows 打开文件/目录
        except Exception:
            pass

    def _cleanup():
        try:
            import deepseek_client as dc
            dc.cleanup_idle_processes()
        except Exception:
            pass

    def _check_update():
        try:
            import webbrowser

            import config_defaults
            url = str(config_defaults.UPDATE_URL or "")
            url = url.replace("api.github.com/repos/", "github.com/").replace("/releases/latest", "/releases")
            if url:
                webbrowser.open(url)
        except Exception:
            pass

    def _about():
        try:
            import config_defaults
            tray_mod.notify(APP_NAME, f"版本 v{config_defaults.VERSION}")
        except Exception:
            pass

    def _make_shortcuts():
        if _create_shortcuts():
            tray_mod.notify(APP_NAME, "已创建/修复桌面与开始菜单快捷方式")
        else:
            tray_mod.notify(APP_NAME, "快捷方式创建失败（请查看启动日志）")

    def _tray_status():
        """托盘状态源：在 _status() 基础上补充正在运行的生成/任务作业数。"""
        st = dict(api_server._status() or {})
        try:
            jobs = list(api_server._CHAT_JOBS.values())
            running = sum(1 for j in jobs if getattr(j, "status", "") == "running")
            st["running_jobs"] = running
            st["job_running"] = running > 0
        # silent-except: 作业表读取失败时托盘退化为仅显示基础状态，不影响菜单
        except Exception:
            pass
        return st

    ctl = tray_mod.TrayController(
        port,
        open_ui=lambda: _open_browser(port),
        open_workspace=lambda: _open_path(api_server.WORKSPACE_DIR),
        open_data=lambda: _open_path(api_server.DATA_DIR),
        open_log=lambda: _open_path(os.path.join(api_server.DATA_DIR, "logs")),
        cleanup=_cleanup,
        check_update=_check_update,
        about=_about,
        quit_cb=stop_cb,
        apply_autostart=lambda v: api_server._apply_autostart(v),
        create_shortcut=_make_shortcuts,
    )
    try:
        tray_mod.set_status_provider(_tray_status)
    # silent-except: 状态提供器接线失败不阻断托盘启动（退化为空状态，菜单仍可用）
    except Exception:
        pass
    threading.Thread(target=ctl.run, daemon=True).start()
    return ctl


# ── WebUI 构建保障 ──────────────────────────────
def _harden_stdio():
    """stdout/stderr 非 UTF 编码（如管道/重定向到 GBK 文件）时改为 replace，
    避免日志里的 ✓/✅ 等字符触发 UnicodeEncodeError 导致启动崩溃。"""
    for name in ("stdout", "stderr"):
        s = getattr(sys, name, None)
        try:
            s.reconfigure(errors="replace")
        except Exception:
            pass


def _webui_dist_index():
    return os.path.join(WEBUI_DIR, "dist", "index.html")


def _webui_built():
    return os.path.isfile(_webui_dist_index())


def _webui_sources_mtime():
    """构建输入（src/public/index.html/vite.config.js/package.json）的最新修改时间。"""
    mtime = 0.0
    for sub in ("src", "public"):
        root = os.path.join(WEBUI_DIR, sub)
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                try:
                    mtime = max(mtime, os.path.getmtime(os.path.join(dirpath, fn)))
                except OSError:
                    pass
    for fn in ("index.html", "vite.config.js", "package.json", "package-lock.json"):
        p = os.path.join(WEBUI_DIR, fn)
        if os.path.isfile(p):
            try:
                mtime = max(mtime, os.path.getmtime(p))
            except OSError:
                pass
    return mtime


def _webui_deps_stale():
    """依赖是否过期（决定要不要重跑 npm install/ci）。
    判定：node_modules 缺失，或 package.json 顶层声明的新增依赖尚未安装。
    不依赖 mtime 对比（git clone 会重置文件时间导致误判"每次都要重装"）。
    """
    nm = os.path.join(WEBUI_DIR, "node_modules")
    if not os.path.isdir(nm):
        return True
    pkg_path = os.path.join(WEBUI_DIR, "package.json")
    if not os.path.isfile(pkg_path):
        return False
    try:
        import json as _json
        with open(pkg_path, encoding="utf-8") as f:
            pkg = _json.load(f)
        # 同时检查 dependencies 与 devDependencies：构建工具（vite/typescript 等）都在
        # devDependencies 里，若用户曾用 npm ci --omit=dev / --production 安装，dependencies
        # 齐全但 vite 缺失，只查 dependencies 会误判「无需安装」→ 直接 npm run build 必失败。
        deps = dict(pkg.get("dependencies") or {})
        dev = dict(pkg.get("devDependencies") or {})
        # 顶层依赖存在性：npm 会把装好的包放在 node_modules/<name>（scoped 在 node_modules/@scope/name）
        for name in list(deps) + list(dev):
            seg = name.split("/")
            if len(seg) == 2 and name.startswith("@"):
                check = os.path.join(nm, seg[0], seg[1])
            else:
                check = os.path.join(nm, name)
            if not os.path.isdir(check):
                return True
    except Exception:
        return False
    return False


def _webui_needs_build():
    """是否需要构建：产物缺失，或源码比产物新（保证 UI 改动重启后生效）。"""
    idx = _webui_dist_index()
    if not _webui_built():
        return True
    src_mtime = _webui_sources_mtime()
    if src_mtime <= 0:
        return False
    try:
        return src_mtime > os.path.getmtime(idx)
    except OSError:
        return True


def _candidate_node_dirs():
    """候选 Node bin 目录（含 node.exe），按优先级去重。

    覆盖 nvm-windows 场景：其「当前版本」符号链接（默认 C:\\Program Files\\nodejs）
    可能缺失/失效，此时 node 不在 PATH，仅凭 npm.cmd 会报「'node' 不是内部或外部命令」。
    """
    cands = []
    nvm_root = os.path.join(os.environ.get("APPDATA", ""), "nvm")
    # 1) nvm 配置里的 path（正常为符号链接目录）
    try:
        with open(os.path.join(nvm_root, "settings.txt"), encoding="utf-8") as f:
            for line in f:
                if line.lower().startswith("path:"):
                    cands.append(line.split(":", 1)[1].strip())
    except OSError:
        pass
    # 2) nvm 各版本目录（按版本号倒序，优先较新版本）
    if os.path.isdir(nvm_root):
        vers = [d for d in glob.glob(os.path.join(nvm_root, "v*"))
                if os.path.isfile(os.path.join(d, "node.exe"))]
        cands.extend(sorted(vers, reverse=True))
    # 3) 常见安装位置
    cands += [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "nodejs"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "nodejs"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "nodejs"),
    ]
    seen, out = set(), []
    for d in cands:
        if not d:
            continue
        d = os.path.normpath(d)
        if d in seen or not os.path.isfile(os.path.join(d, "node.exe")):
            continue
        seen.add(d)
        out.append(d)
    return out


# npm 镜像源：与 pip 默认清华源同理，国内直连 registry.npmjs.org 经常超时/卡死。
# 用户已显式配置 npm_config_registry 时尊重用户；可用 WHALETALK_NPM_REGISTRY 覆盖默认值。
NPM_REGISTRY = os.environ.get("WHALETALK_NPM_REGISTRY", "https://registry.npmmirror.com")


def _with_npm_registry(env):
    """给 npm 子进程环境补上默认镜像源（不覆盖用户已设置的 npm_config_registry）。"""
    if env is None:
        env = {}
    if not env.get("npm_config_registry") and NPM_REGISTRY:
        env["npm_config_registry"] = NPM_REGISTRY
    return env


def resolve_node_env():
    """定位可用的 npm 并返回 (npm_cmd, env)。

    优先 PATH 上的 node+npm；否则从 nvm/常见目录探测 node.exe，并把其目录加入
    子进程 PATH（npm.cmd 内部依赖同目录/同 PATH 的 node）。
    返回的 env 默认带 npm 国内镜像源（见 NPM_REGISTRY）。
    """
    npm_name = "npm.cmd" if os.name == "nt" else "npm"
    env = _with_npm_registry(dict(os.environ))
    if shutil.which("node") and shutil.which("npm"):
        return shutil.which(npm_name) or npm_name, env
    for d in _candidate_node_dirs():
        env["PATH"] = d + os.pathsep + env.get("PATH", "")
        npm_path = os.path.join(d, npm_name)
        if os.path.isfile(npm_path):
            return npm_path, env
        found = shutil.which(npm_name, path=env["PATH"])
        if found:
            return found, env
        return npm_name, env
    return npm_name, env


def _run_npm(args, timeout=900):
    """在 webui 目录执行 npm 命令。Windows 用 npm.cmd 并静默建窗，避免黑窗闪现。
    返回 (ok, 输出尾部)。"""
    npm, env = resolve_node_env()
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run(
            [npm] + args,
            cwd=WEBUI_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            **kwargs,
        )
        tail = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()[-2000:]
        return r.returncode == 0, tail
    except FileNotFoundError:
        return False, "找不到 Node.js/npm：请先安装 Node.js（https://nodejs.org）；若用 nvm，请确认 `nvm use <版本>` 已生效"
    except subprocess.TimeoutExpired:
        return False, f"npm {' '.join(args)} 超时（{timeout}s）"
    except Exception as e:
        return False, str(e)


def _run_npm_stream(args, on_line, timeout=1200, on_idle=None):
    """流式执行 npm（供进度窗显示实时输出）。on_line(line) 接收每行文本。
    返回 (ok, 尾部 2000 字符)。on_idle(seconds) 可选：无输出超过 ~4s 时周期性回调，
    供 UI 刷新"仍在进行/已等待 N 秒"，避免下载阶段看似卡死。"""
    npm, env = resolve_node_env()
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    tail_buf = []
    try:
        p = subprocess.Popen(
            [npm] + args, cwd=WEBUI_DIR, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", **kwargs)
    except FileNotFoundError:
        return False, "找不到 Node.js/npm：请先安装 Node.js（https://nodejs.org）；若用 nvm，请确认 `nvm use <版本>` 已生效"
    except Exception as e:
        return False, str(e)
    import threading as _th
    start = time.time()
    deadline = start + timeout
    last_out = [start]
    elapsed = [0.0]

    def _reader():
        for line in p.stdout:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            tail_buf.append(line)
            if len(tail_buf) > 200:
                tail_buf.pop(0)
            last_out[0] = time.time()
            elapsed[0] = 0.0  # 有真实输出则重置空闲计时
            try:
                on_line(line)
            except Exception:
                pass
    _th.Thread(target=_reader, daemon=True).start()
    # 空闲心跳：即使 npm 静默（网络下载）也让 UI 有动静
    idle_step = 5.0
    next_idle = start + idle_step
    while p.poll() is None:
        now = time.time()
        if now > deadline:
            p.kill()
            return False, f"npm {' '.join(args)} 超时（{timeout}s）"
        if on_idle is not None and now >= next_idle:
            elapsed[0] += idle_step
            next_idle = now + idle_step
            try:
                on_idle(int(now - start))
            except Exception:
                pass
        time.sleep(0.2)
    try:
        p.wait(timeout=5)
    except Exception:
        pass
    return p.returncode == 0, "\n".join(tail_buf[-60:])


# ── 首次初始化友好进度窗（tkinter，单一实现在 install_ui.run_progress_window）──
# 服务未起、浏览器尚不可用时，用系统窗口展示安装阶段与实时日志，
# 让用户明确感知"正在自动准备"而非干等黑屏。装完自动进入程序；
# 失败时停留显示中文操作指引 + 「复制诊断」按钮（复用 bootstrap doctor 报告）。
def _setup_progress_window(title, subtitle, run_steps, progress_fn=None):
    """统一安装进度窗薄封装（实现见 install_ui.run_progress_window）。

    run_steps(on_stage, on_log, on_idle) 在工作线程执行，返回 True/False。
    progress_fn: 可选 () -> {running, done, total, current}（core 依赖安装用可显示进度条）。
    tkinter 不可用返回 None，由调用方退回控制台。"""
    import install_ui
    return install_ui.run_progress_window(
        title, subtitle, run_steps, progress_fn=progress_fn, base_dir=BASE_DIR,
    )


def _webui_install_steps(on_stage, on_log, on_idle=None):
    """首次 WebUI 准备的工作线程主体：装依赖 + 构建。返回 (ok, tail)。

    on_idle(seconds)：npm 静默（网络下载中）超 5s 时回调，供窗口把阶段标题刷新成
    "仍在进行 / 已等待 Ns"，避免用户误以为卡死。"""
    def npm_stream(args, stage):
        on_stage(stage)
        return _run_npm_stream(args, on_log, on_idle=on_idle)
    if _webui_deps_stale():
        if os.path.isfile(os.path.join(WEBUI_DIR, "package-lock.json")):
            ok, tail = npm_stream(["ci"], "正在下载前端依赖（npm ci）…")
            if not ok:
                # ci 对 lock/package.json 不一致会失败 → 回退 npm install
                on_log("[npm ci 失败，自动改用 npm install 重试]")
                ok, tail = npm_stream(["install"], "正在下载前端依赖（npm install）…")
        else:
            ok, tail = npm_stream(["install"], "正在下载前端依赖（npm install）…")
        if not ok:
            on_stage("WebUI 前端依赖安装失败")
            return False
    on_stage("正在编译前端界面（npm run build）…")
    ok, tail = _run_npm_stream(["run", "build"], on_log, on_idle=on_idle)
    return ok


def _can_show_tk():
    """探测能否创建 tkinter 窗口（主线程执行，避免 tkinter 线程安全与退出残留问题）。
    无头/服务会话（无 DISPLAY/窗口站）下 tk.Tk() 抛 TclError → 返回 False，
    调用方将退回控制台输出，不会卡进 mainloop。"""
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        r.update_idletasks()
        r.destroy()
        return True
    except Exception:
        return False


def _is_prebuilt_bundle():
    """发行包形态（安装版 / 便携版 / 冻结 exe）：前端应随包分发，不主动 npm 构建。

    判定：冻结 exe；程序目录含 `.installed`（Inno Setup 安装版写入）；
    或含 `portable/python/python.exe`（release 工作流产出的便携 zip）。
    源码/开发目录三者皆无 → 保持「dist 缺失或源码更新时自动 npm 构建」行为。
    """
    if getattr(sys, "frozen", False):
        return True
    try:
        if os.path.isfile(os.path.join(BASE_DIR, ".installed")):
            return True
        if os.path.isfile(os.path.join(BASE_DIR, "portable", "python", "python.exe")):
            return True
    except OSError:  # silent-except: 路径探测失败按非发行包处理
        return False
    return False


def _ensure_webui_build():
    """确保 WebUI 构建产物就绪（开箱即用）：
    - 依赖过期（package.json 顶层依赖缺失，如新增了渲染库）→ 无论 dist 新旧都
      强制 npm ci/install + 重建（mtime 会被 git/部署重置，不能作为唯一依据）；
    - 已构建且源码未更新 → 跳过；
    - 未构建或源码有更新 → 自动 npm run build。
    桌面环境（tkinter 可真正驱动）弹友好进度窗实时展示安装/构建；无 GUI 环境退回
    控制台打印。打包 exe 与 WHALETALK_NO_WEBUI_BUILD=1 时跳过。
    发行包（安装版/便携版/冻结 exe）自带预构建 dist 时直接跳过：用户机器无需 Node，
    也不会因为缺少 node_modules 而误触发 npm 安装。
    返回 (ok, 说明)。"""
    if getattr(sys, "frozen", False):
        return _webui_built(), "打包模式：前端产物随程序分发，跳过构建"
    if _is_prebuilt_bundle() and _webui_built():
        return True, "发行包已内置预构建前端，跳过构建"
    if os.environ.get("WHALETALK_NO_WEBUI_BUILD") == "1":
        return _webui_built(), "WHALETALK_NO_WEBUI_BUILD=1：已跳过自动构建"
    # 依赖过期是独立于 mtime 的强信号：缺顶层包 ⇒ 现 dist 必非最新 ⇒ 强制重装重建，
    # 否则用户增量拉代码后若 dist 时间戳看似够新会误跳、界面缺新功能。
    if not _webui_deps_stale() and not _webui_needs_build():
        return True, "WebUI 已构建，跳过构建步骤"
    # 桌面环境优先用友好进度窗（服务未起、浏览器不可用，需要给用户实时反馈）
    window_ok = None
    try:
        if _can_show_tk():
            window_ok = _setup_progress_window(
                "鲸语 · 正在准备界面", "🐋 首次运行正在自动下载并构建界面（只需一次）",
                _webui_install_steps)
    except Exception as e:  # 无 tkinter/非桌面 → 走控制台
        window_ok = None
        print(f"[提示] 桌面进度窗不可用（{e}），改用控制台输出")
    if window_ok is not None:
        if window_ok:
            return True, "WebUI 自动构建成功（进度窗）"
        return False, "WebUI 自动构建失败（详见进度窗日志）"
    # 控制台/无 GUI 回退：print 逐步输出；失败时给出中文指引 + 落盘诊断报告
    import install_ui
    if _webui_deps_stale():
        if os.path.isfile(os.path.join(WEBUI_DIR, "package-lock.json")):
            print("⏳ WebUI 依赖有更新，正在自动安装（npm ci）…")
            ok, tail = _run_npm(["ci"])
            if not ok:
                print("⏳ npm ci 失败，回退 npm install…")
                ok, tail = _run_npm(["install"])
            if not ok:
                print(f"❌ WebUI 依赖安装失败：\n{tail}")
                install_ui.report_failure_console(tail, stage="WebUI 前端", base_dir=BASE_DIR)
                return False, "WebUI 依赖安装失败"
        else:
            print("⏳ WebUI 依赖缺失，正在自动安装（npm install）…")
            ok, tail = _run_npm(["install"])
            if not ok:
                print(f"❌ WebUI 依赖安装失败：\n{tail}")
                install_ui.report_failure_console(tail, stage="WebUI 前端", base_dir=BASE_DIR)
                return False, "WebUI 依赖安装失败"
    print("⏳ WebUI 未构建，正在自动构建（npm run build）…")
    ok, tail = _run_npm(["run", "build"])
    if ok:
        print("✅ WebUI 自动构建完成")
        return True, "WebUI 自动构建成功"
    print(f"❌ WebUI 自动构建失败：\n{tail}")
    install_ui.report_failure_console(tail, stage="WebUI 前端", base_dir=BASE_DIR)
    return False, "WebUI 自动构建失败"


def _serve_forever(port, open_browser=False, tray=True):
    """启动 API 并常驻（默认带系统托盘；单实例：已有服务时只打开界面）。

    P2-4：先按「请求端口 → instance.json 记录端口 → 默认端口」定位已运行的鲸语实例
    （即便它占着别的端口也直接打开其界面，不再空等）；若另一启动器正持有单实例锁，
    只做有界等待（默认 10s）并在超时后给出明确中文提示，绝不空等约 80s。
    """
    import api_server
    multi = os.environ.get("WHALETALK_ALLOW_MULTI_INSTANCE") == "1"
    started_here = False
    if not api_server.is_running():
        # 多实例模式（评测/开发隔离实例）不接管全局实例信息：既不复用已在运行的
        # 用户实例端口，也不覆盖/清空共享 instance.json，避免污染主程序状态。
        running = None if multi else _find_running_instance(port)
        if running:
            # 已有实例在运行（同端口或其它端口）：本进程只负责打开其界面后退出
            if open_browser:
                _open_browser(running)
            note = "" if running == port else f"（本请求端口 {port}，实际实例端口 {running}）"
            print(f"已有鲸语实例在运行：http://127.0.0.1:{running}{note}（已打开界面，本进程退出）")
            return 0
        if not multi and _single_instance_held():
            # 另一个启动器持有单实例锁（可能正在起服务，尚未写入 instance.json）
            target = _wait_for_other_instance(port)
            if target:
                if open_browser:
                    _open_browser(target)
                print(f"另一实例正在启动，已定位到服务：http://127.0.0.1:{target}")
                return 0
            info = _read_instance_info() or {}
            other = info.get("port")
            if other and int(other) != int(port):
                print(f"已有鲸语实例正在运行或启动中（端口 {other}）。为避免重复启动，本次退出；"
                      f"请直接访问 http://127.0.0.1:{other}/ 或先关闭已有实例。")
            else:
                print(f"检测到另一个鲸语启动器正在启动，{int(_instance_wait_timeout())}s 内尚未就绪。"
                      "为避免重复启动，本次退出；请稍候片刻重试，"
                      "或结束残留的 pythonw.exe / WhaleTalk.exe 后再启动。")
            return 0
        port, _, err = _start_api(port)
        if err:
            print(f"API 启动失败: {err}")
            return 1
        started_here = True
        if not multi:
            _write_instance_info(port)
    if open_browser:
        _open_browser(port)
    print(f"鲸语 Web API 就绪：http://127.0.0.1:{port}（托盘常驻，关闭浏览器不退出）")
    print("提示：左上角/设置页可关闭「自动打开浏览器」改为静默启动")

    stop_cb = api_server.stop_server
    if tray:
        _start_tray(port, stop_cb)

    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        api_server.stop_server()
        if started_here and not multi:
            _clear_instance_info(port)
    return 0


# ── Python 依赖自检（首启自动安装，显式感知） ──────────────
def _missing_auto_deps():
    """返回缺失的自动安装依赖列表 [(pip包名, 显示名)]（探测实现见 deps.missing_packages）。"""
    import deps
    return deps.missing_packages()


def _importable(name):
    """检查模块是否可导入（依赖检测用；实现见 deps.is_importable）。"""
    import deps
    return deps.is_importable(name)


# 硬依赖：缺失时程序完全不可用（API 服务起不来），启动时同步静默安装。
# 清单单一来源：deps.CORE_DEPS（openai / httpx），不再在本文件重复维护。
HARD_DEPS = list(_deps_manifest.CORE_DEPS)


def _hard_deps_window(hard_miss):
    """核心组件（openai/httpx，API 必需）缺失时的初始化安装（复用统一进度窗）。

    与 WebUI 准备共用 install_ui.run_progress_window：同一个窗口样式、同一份中文指引、
    同一个「复制诊断」失败页；进度条通过 deps.install_state() 显示 (done/total)。
    """
    import deps

    def run_steps(on_stage, on_log, on_idle=None):
        on_stage("正在安装核心组件（清华源镜像）…")
        ok, failed = deps.install_many(hard_miss, on_line=on_log)
        ok = ok and not failed
        on_stage("核心组件就绪，正在启动鲸语…" if ok else "核心组件安装失败")
        return ok

    return _setup_progress_window(
        "鲸语 · 正在初始化",
        "🐋 鲸语 · 首次启动初始化（核心组件）",
        run_steps,
        progress_fn=deps.install_state,
    )


def _console_install_many(miss, stage="Python 核心组件"):
    """控制台模式批量安装；失败时打印中文指引并落盘诊断报告（无黑窗堆栈）。"""
    import deps
    import install_ui

    lines = []

    def on_line(s):
        lines.append(str(s))
        print("    " + s, flush=True)

    ok, failed = deps.install_many(miss, on_line=on_line)
    ok = ok and not failed
    if not ok:
        install_ui.report_failure_console("\n".join(lines[-80:]), stage=stage, base_dir=BASE_DIR)
    return ok


def _hard_deps_missing():
    """返回缺失的硬依赖 [(pip包名, 显示名)]（2 元组，供 deps.install_many 直接消费）。

    注意：HARD_DEPS 是 (import名, pip包名, 显示名) 3 元组，但 deps.install_many 只收
    (pip包名, 显示名)——曾误传 3 元组导致解包 ValueError、GUI 初始化窗 worker 静默崩、
    UI 永卡"正在准备…"。抽成纯函数便于回归测试。"""
    return [(pkg, label) for _imp, pkg, label in HARD_DEPS if not _importable(_imp)]


def _ensure_python_deps():
    """启动依赖保障：永不弹窗、永不阻塞用户。

    - 硬依赖（openai/httpx）：缺失时同步安装——GUI 下弹系统进度窗明确感知，
      console 模式逐行打印；失败则明确报错；
    - 软核心（功能依赖）：后台自动安装，不阻塞启动，状态写入 deps 供前端
      轮询展示进度（前端打开即可见「正在初始化组件 x/y」）；
    - 可选能力（重型）：完全静默，去设置页「可选能力」面板按需安装。
    """
    hard_miss = _hard_deps_missing()
    if hard_miss:
        print("⏳ 必需组件缺失，正在自动安装（清华源）…")
        if os.environ.get("WHALETALK_DEPS_CONSOLE") == "1":
            ok = _console_install_many(hard_miss)
        else:
            try:
                ok = _hard_deps_window(hard_miss)
            except Exception as e:  # noqa: BLE001 - 无 GUI 环境退回控制台
                print(f"[提示] 桌面进度窗不可用（{e}），改用控制台安装")
                ok = _console_install_many(hard_miss)
        if not ok:
            print("❌ 核心 API 组件安装失败，请按上方指引处理后重试。")
            return False
    miss = _missing_auto_deps()
    if miss:
        # 首次启动：不自动装，由前端「首次启动向导」统一引导安装（装完才进入程序）。
        # 二次启动：缺失时后台静默补装（不阻塞），用户也可在 设置 → 可选能力 手动管理。
        try:
            import api_server
            first_run = api_server._is_first_run()
        except Exception:  # noqa: BLE001
            first_run = False
        if first_run:
            print(f"ℹ️ 首次启动：{len(miss)} 个功能组件待安装，将由初始化向导引导完成。")
        else:
            import threading
            threading.Thread(target=_install_silent, args=(miss,), daemon=True).start()
            print(f"⏳ {len(miss)} 个功能组件缺失，正在后台自动安装（不影响启动，装好后即可用）。")
    else:
        print("✅ Python 依赖完整")
    return True


def _install_silent(miss):
    """后台静默安装缺失的核心依赖（清华源）。

    状态实时写入 deps.install_state()，前端轮询 /v1/deps 即可显示进度。
    """
    import deps
    ok, failed = deps.install_many(miss, on_line=lambda s: print("    " + s, flush=True))
    if failed:
        print(f"⚠️ 后台安装部分失败：{'、'.join(failed)}（可在 设置 → 可选能力 重试）")
        with contextlib.suppress(Exception):
            import install_ui
            print(install_ui.format_guidance(
                install_ui.diagnose(install_ui._tail_text(deps.install_log_path(BASE_DIR), 80))["kind"]))
    else:
        print("✅ 后台依赖安装完成")


def main():
    _harden_stdio()
    parser = argparse.ArgumentParser(prog="whaletalk", description=APP_NAME + " · 纯 Web + 托盘常驻")
    parser.add_argument("--server", action="store_true", help="仅启动 API 服务（终端常驻，不托盘不开浏览器）")
    parser.add_argument("--no-browser", action="store_true", help="常驻但不自动打开浏览器（手动访问）")
    parser.add_argument("--no-tray", action="store_true", help="常驻但不启用系统托盘")
    parser.add_argument("--no-shortcuts", action="store_true", help="不自动创建桌面/开始菜单快捷方式")
    parser.add_argument("--no-webui-build", action="store_true", help="不自动构建 WebUI（产物缺失时界面不可用）")
    parser.add_argument("--install-shortcuts", action="store_true", help="强制重建桌面/开始菜单快捷方式")
    parser.add_argument("--port", type=int, default=API_PORT, help=f"API 端口（默认 {API_PORT}）")
    parser.add_argument("--no-deps-check", action="store_true", help="跳过 Python 依赖自检/自动安装")
    args = parser.parse_args()

    # 数据/配置目录单一来源（runtime）：安装版（程序目录含 .installed）落
    # %LOCALAPPDATA%\WhaleTalk\，便携/源码版落程序旁；首次启动自动迁移旧数据（复制、不删旧）。
    # 必须在任何读取 config 的动作（如 silent_start）之前接线。
    try:
        import runtime as _runtime_mod
        _rt = _runtime_mod.get_runtime()
        import config_utils as _cu
        _cu.DEFAULT_CONFIG_PATH = _rt.config_path
        _mig = _runtime_mod.last_migration()
        if _mig and _mig.get("migrated"):
            print(f"✅ 已把旧数据迁移到新的用户目录：{_rt.data_dir}（旧数据保留未删除）")
    except Exception as e:  # noqa: BLE001 - 接线失败时接口层仍会自行初始化，不阻断启动
        print(f"[引导] 数据目录预接线失败（不影响启动）：{e}")

    # 硬依赖安装失败 = API 无法启动，明确报错退出，避免带病运行
    if not args.no_deps_check and not _ensure_python_deps():
        print("❌ 必需依赖安装失败，程序未启动。请检查网络后重新运行（或加 --no-deps-check 强制启动调试）。")
        input("按回车退出…") if not args.server else None
        return 1
    if not args.server:
        _hide_console()
    # 快捷方式：强制 / 首次启动自动创建（不指定 --no-shortcuts）
    if args.install_shortcuts or (not args.no_shortcuts and not _shortcuts_exist()):
        if _create_shortcuts():
            print("✅ 已创建 桌面 + 开始菜单 快捷方式")
        else:
            print("[快捷方式] 创建失败（可稍后用托盘菜单「📌 桌面快捷方式」重试）")
    # WebUI 构建保障：已构建则跳过；未构建/源码更新则自动 npm run build
    if not args.no_webui_build:
        ok, note = _ensure_webui_build()
        if not ok:
            print(f"⚠️ {note}：可手动执行 cd webui && npm install && npm run build；API 仍会启动")
    elif not _webui_built():
        print("⚠️ --no-webui-build：WebUI 未构建，界面将无法打开（请手动执行 cd webui && npm run build）")
    if args.server:
        return _serve_forever(args.port, open_browser=False, tray=False)
    # 默认（推荐）：浏览器 + 托盘常驻；静默启动时不自动弹浏览器
    try:
        import config_utils
        silent = bool(config_utils.load_config().get("silent_start", False))
    except Exception:
        silent = False
    open_browser = not args.no_browser and not silent
    if silent:
        print(f"🔕 静默启动模式：服务已常驻 http://127.0.0.1:{args.port}（托盘「🌐 打开界面」随时进入）")
    return _serve_forever(args.port, open_browser=open_browser, tray=not args.no_tray)


if __name__ == "__main__":
    sys.exit(main())
