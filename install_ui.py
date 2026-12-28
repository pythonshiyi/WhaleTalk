"""install_ui.py —— 统一安装进度窗 + 失败兜底（P1-4）。

目标：桌面环境下所有「装 Python 依赖 / 装前端依赖并构建」共用一个 tkinter 进度窗；
失败时不甩黑窗堆栈，而是给出**可操作的中文提示** + 「一键复制诊断」按钮：
  - 复用 `bootstrap._collect_report()` 生成完整诊断报告（与 `bootstrap.py doctor` 同源）；
  - 报告写入 `<数据目录>/whaletalk-diagnose-<时间>.txt`，并复制到系统剪贴板；
  - 同时写入安装日志 `<数据目录>/install.log`（P1-3 统一日志路径）。

本模块只依赖标准库；tkinter 仅在 `run_progress_window()` 内按需 import，
无 GUI 环境下调用方会退回控制台（`_can_show_tk=False`）。
"""
from __future__ import annotations

import contextlib
import os
import queue
import re
import subprocess
import sys
import threading
import time

import deps

DIAG_PREFIX = "whaletalk-diagnose-"

# ── 失败分类与中文可操作指引（纯函数，便于测试）──────────────────────────
_GUIDANCE = {
    "disk_full": {
        "title": "磁盘空间不足",
        "reason": "安装文件写入失败：目标磁盘（或临时目录）已满。",
        "steps": [
            "清理 C 盘或程序所在磁盘（至少保留 3 GB 可用空间），清空回收站与临时目录；",
            "若数据目录在空间较小的盘，可把鲸语移到空间充足的目录后重试；",
            "重新启动鲸语，安装会自动续装缺失的组件。",
        ],
    },
    "proxy_dead": {
        "title": "系统代理不可用",
        "reason": "检测到系统/环境变量配置了代理，但代理端口无法连接（常见于 Clash/v2ray 已关闭但代理设置残留）。",
        "steps": [
            "打开代理软件并确认端口可访问，或关闭系统代理（Windows：设置 → 网络和 Internet → 代理 → 关闭「使用代理服务器」）；",
            "检查环境变量 HTTPS_PROXY / HTTP_PROXY 是否指向已失效的代理；",
            "重新启动鲸语；若必须离线安装，请下载「便携版」zip 解压运行。",
        ],
    },
    "offline": {
        "title": "网络不可用或依赖源无法访问",
        "reason": "无法连接软件源（断网 / DNS 解析失败 / 镜像站不可达 / 被防火墙拦截）。",
        "steps": [
            "确认电脑已联网，浏览器能正常打开网页；",
            "关闭残留代理或 VPN 后重试（系统代理不可达时鲸语会自动绕过，但部分网络仍需手动处理）；",
            "换源重试：python bootstrap.py --mirror https://pypi.org/simple；",
            "无法联网的电脑：使用「便携版」zip（自带离线 wheels 与 Python）解压后双击「启动鲸语.cmd」。",
        ],
    },
    "timeout": {
        "title": "下载超时",
        "reason": "依赖下载时间过长（网络较慢或镜像站拥堵），已自动重试仍未完成。",
        "steps": [
            "稍后重试：安装会跳过已装好的包，只补缺失项；",
            "切换到更快的网络或镜像源（python bootstrap.py --mirror https://pypi.org/simple）；",
            "离线电脑请改用「便携版」zip。",
        ],
    },
    "permission": {
        "title": "文件写入被拒绝",
        "reason": "安装目录或数据目录没有写权限（常见于装进 Program Files 或被安全软件拦截）。",
        "steps": [
            "把鲸语解压/安装到当前用户有权限的目录（如 %LOCALAPPDATA%\\Programs\\WhaleTalk 或 D:\\WhaleTalk）；",
            "把鲸语加入杀毒软件/安全软件白名单后重试；",
            "不要直接解压到 C:\\Program Files 下运行便携版。",
        ],
    },
    "build": {
        "title": "前端界面构建失败",
        "reason": "npm 依赖安装或 Vite 构建失败（Node 环境/网络/磁盘问题）。",
        "steps": [
            "使用「安装版 / 便携版」可跳过前端构建（安装包已内置预构建界面）；",
            "源码运行请确认已安装 Node.js 20+，并执行 cd webui && npm install && npm run build；",
            "检查磁盘空间与网络后重新启动鲸语。",
        ],
    },
    "unknown": {
        "title": "安装未完成",
        "reason": "安装/构建过程中出现错误，暂未归入已知类型。",
        "steps": [
            "查看下方日志末尾与 install.log 定位具体失败行；",
            "点击「复制诊断」把报告发给维护者，可快速定位；",
            "检查网络、代理与磁盘空间后重新启动鲸语（已完成的步骤会自动跳过）。",
        ],
    },
}

_PATTERNS = (
    ("disk_full", (
        r"no space left on device", r"errno\s*28\b", r"\benospc\b", r"disk full",
        r"not enough space", r"磁盘空间不足", r"insufficient disk", r"没有足够的空间",
    )),
    ("proxy_dead", (
        r"winerror\s*10061", r"connection refused", r"proxyerror", r"cannot connect to proxy",
        r"proxy connection failed", r"failed to connect to proxy", r"10061",
    )),
    ("permission", (
        r"permission denied", r"access is denied", r"winerror\s*5\b", r"errno\s*13\b",
        r"拒绝访问", r"权限不足", r"read-only file system",
    )),
    ("timeout", (
        r"read timed out", r"connecttimeout", r"readtimeout", r"timed out", r"timeout",
        r"超时",
    )),
    ("offline", (
        r"failed to establish a new connection", r"nameresolutionerror", r"getaddrinfo",
        r"temporary failure in name resolution", r"network is unreachable",
        r"winerror\s*(10051|10060|11001|10054)", r"connection reset", r"connection aborted",
        r"max retries exceeded", r"could not find a version", r"no matching distribution",
        r"nodename nor servname", r"failed to fetch", r"econnrefused", r"econnreset",
        r"etimedout", r"enotfound", r"unable to access", r"网络", r"无法连接",
    )),
)


def classify_failure(log_text=None, *, stage="", proxy_dead=None):
    """根据安装日志文本/阶段归类失败原因，返回 kind 字符串。

    proxy_dead=True（由调用方探测到系统代理配置了但不可达）且未命中更明确的磁盘满时，
    归为代理问题。
    """
    text = str(log_text or "").lower()
    for kind, pats in _PATTERNS:
        if any(re.search(p, text, flags=re.IGNORECASE) for p in pats):
            return kind
    if proxy_dead:
        return "proxy_dead"
    if "webui" in str(stage or "").lower() or "前端" in str(stage or ""):
        return "build"
    return "unknown"


def failure_guidance(kind):
    """返回某类失败的中文指引（title / reason / steps 副本）。"""
    g = _GUIDANCE.get(kind) or _GUIDANCE["unknown"]
    return {"kind": kind if kind in _GUIDANCE else "unknown",
            "title": g["title"], "reason": g["reason"], "steps": list(g["steps"])}


def format_guidance(kind):
    """把指引渲染成多行中文文本（控制台/窗口共用）。"""
    g = failure_guidance(kind)
    lines = [f"【{g['title']}】{g['reason']}", "建议操作："]
    lines += [f"  {i}. {s}" for i, s in enumerate(g["steps"], 1)]
    return "\n".join(lines)


def _proxy_dead_now():
    """系统/环境变量代理已配置但端口不可达 → True（探测失败按未配置处理）。"""
    try:
        hp = deps._proxy_hostport(deps._effective_proxy_env())
        if not hp:
            return False
        return not deps._socket_reachable(*hp)
    except Exception:  # silent-except: 代理探测失败按无死代理处理
        return False


def diagnose(log_text=None, stage=""):
    """综合日志与当前代理状态，返回失败指引 dict（含 kind/title/reason/steps）。"""
    kind = classify_failure(log_text, stage=stage, proxy_dead=_proxy_dead_now())
    return failure_guidance(kind)


# ── 诊断报告：复用 bootstrap._collect_report，写入文件 + 复制剪贴板 ────────
def collect_report(target=None):
    """调用 bootstrap._collect_report() 生成诊断文本；任何异常都降级为最小报告。"""
    py = target or sys.executable
    try:
        import bootstrap
        return bootstrap._collect_report(py)
    except Exception as e:  # noqa: BLE001 - 诊断自身失败不得影响失败页
        return (
            "鲸语 WhaleTalk 诊断报告（降级）\n"
            f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"Python：{sys.executable} ({sys.version.split()[0]})\n"
            f"采集完整报告失败：{type(e).__name__}: {e}\n"
        )


def _diagnose_dir(base_dir=None):
    return os.path.dirname(deps.install_log_path(base_dir=base_dir))


def write_diagnostic_report(report_text, out_dir=None, base_dir=None):
    """把诊断报告写入 whaletalk-diagnose-<时间>.txt，返回文件路径（失败返回 None）。"""
    try:
        folder = out_dir or _diagnose_dir(base_dir)
        os.makedirs(folder, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = os.path.join(folder, f"{DIAG_PREFIX}{stamp}.txt")
        seq = 1
        while os.path.exists(path):
            path = os.path.join(folder, f"{DIAG_PREFIX}{stamp}-{seq}.txt")
            seq += 1
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(report_text).rstrip() + "\n")
        return path
    except Exception:  # silent-except: 写报告失败不影响失败页继续展示指引
        return None


def _win_set_clipboard(text):
    """Windows 原生剪贴板（CF_UNICODETEXT，中文不乱码）；失败返回 False。"""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = wintypes.LPVOID
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalFree.restype = wintypes.HGLOBAL
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user32.SetClipboardData.restype = wintypes.HANDLE
        user32.CloseClipboard.restype = wintypes.BOOL

        data = str(text).encode("utf-16-le") + b"\x00\x00"
        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
            if not handle:
                return False
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                kernel32.GlobalFree(handle)
                return False
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(handle)
            if not user32.SetClipboardData(13, handle):  # CF_UNICODETEXT
                kernel32.GlobalFree(handle)
                return False
            return True
        finally:
            user32.CloseClipboard()
    except Exception:  # silent-except: 剪贴板 API 不可用时回退其它方式
        return False


def copy_to_clipboard(text, root=None):
    """把文本复制到系统剪贴板；优先使用传入 tk 窗口（root），其次系统原生实现。"""
    if root is not None:
        try:
            root.clipboard_clear()
            root.clipboard_append(str(text))
            root.update()
            return True
        except Exception:  # silent-except: tk 剪贴板失败时回退系统原生方式
            pass
    if os.name == "nt":
        if _win_set_clipboard(text):
            return True
        try:
            subprocess.run(["clip"], input=str(text).encode("utf-16-le"),
                           timeout=5, check=False)
            return True
        except Exception:  # silent-except: 剪贴板全部失败时由调用方提示用户手动保存文件
            return False
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        try:
            r = subprocess.run(cmd, input=str(text).encode("utf-8"), timeout=5)
            if r.returncode == 0:
                return True
        except Exception:  # silent-except: 逐个尝试平台剪贴板命令，全部失败返回 False
            continue
    return False


def make_diagnostic_bundle(target=None, out_dir=None, base_dir=None, root=None):
    """生成报告 → 写文件 → 复制到剪贴板。返回 {report, path, copied}（永不抛异常）。"""
    report = collect_report(target)
    path = write_diagnostic_report(report, out_dir=out_dir, base_dir=base_dir)
    copied = copy_to_clipboard(report, root=root)
    return {"report": report, "path": path, "copied": copied}


def report_failure_console(log_text=None, stage="", target=None, out_dir=None, base_dir=None):
    """无 GUI 环境的失败兜底：打印中文指引 + 落盘诊断报告（尽力复制），返回指引 dict。"""
    guide = diagnose(log_text, stage=stage)
    print(format_guidance(guide["kind"]))
    bundle = make_diagnostic_bundle(target=target, out_dir=out_dir, base_dir=base_dir)
    if bundle["path"]:
        print(f"诊断报告已保存：{bundle['path']}" + ("（已复制到剪贴板）" if bundle["copied"] else ""))
    else:
        print("诊断报告保存失败；可运行 python bootstrap.py doctor 手动生成。")
    return guide


# ── 统一进度窗（唯一 tkinter 安装窗口）────────────────────────────────────
def _tail_text(path, max_lines=40):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return "".join(lines[-max_lines:])
    except Exception:  # silent-except: 日志尚不存在/不可读时返回空尾
        return ""


def run_progress_window(title, subtitle, run_steps, *, progress_fn=None,
                        base_dir=None, target=None):
    """展示唯一安装进度窗，工作线程执行 run_steps(on_stage, on_log, on_idle)。

    run_steps 返回 True=成功 / False=失败。成功 1.2s 后自动关闭；
    失败时停留显示中文指引 + 「复制诊断」按钮（写入 report 文件并复制剪贴板）。
    tkinter 不可用/初始化失败返回 None，由调用方退回控制台。
    """
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title(title)
    root.geometry("640x470")
    root.resizable(False, False)
    with contextlib.suppress(Exception):
        root.attributes("-topmost", True)

    tk.Label(root, text=subtitle, font=("Microsoft YaHei", 12, "bold")).pack(pady=(12, 2))
    stage = tk.StringVar(value="正在准备…")
    tk.Label(root, textvariable=stage, font=("Microsoft YaHei", 10), fg="#1a4e8a").pack(pady=(6, 2))
    bar = ttk.Progressbar(root, length=580, mode="indeterminate")
    bar.pack(pady=(4, 6))
    bar.start(12)

    log = tk.Text(root, height=10, width=76, font=("Consolas", 9), state="disabled",
                  relief="solid", borderwidth=1, wrap="word")
    log.pack(padx=18, pady=(2, 6), fill="both", expand=True)
    sc = ttk.Scrollbar(log, command=log.yview)
    log.configure(yscrollcommand=sc.set)
    sc.pack(side="right", fill="y")

    tip = tk.StringVar(value="首次准备可能需要几分钟，请耐心等待；完成后将自动进入")
    tk.Label(root, textvariable=tip, font=("Microsoft YaHei", 8), fg="#777").pack(pady=(0, 4))

    # 失败页：中文指引 + 一键复制诊断（默认隐藏，失败时显示）
    fail_frame = tk.Frame(root)
    guide_title = tk.StringVar(value="")
    guide_detail = tk.StringVar(value="")
    diag_status = tk.StringVar(value="")
    diag_cache = {"bundle": None}

    def _append_log_widget(text):
        log.configure(state="normal")
        log.insert("end", text + "\n")
        log.configure(state="disabled")
        log.see("end")

    def _on_copy_diag():
        bundle = diag_cache["bundle"]
        if bundle is None:
            bundle = make_diagnostic_bundle(target=target, base_dir=base_dir, root=root)
            diag_cache["bundle"] = bundle
        else:
            copied = copy_to_clipboard(bundle["report"], root=root)
            bundle["copied"] = copied
        if bundle["copied"] and bundle["path"]:
            diag_status.set(f"✅ 诊断报告已复制到剪贴板，并保存到：{bundle['path']}")
        elif bundle["path"]:
            diag_status.set(f"⚠ 剪贴板复制失败，报告已保存到：{bundle['path']}（请手动打开复制）")
        else:
            diag_status.set("⚠ 诊断报告生成/保存失败；可在命令行运行 python bootstrap.py doctor")

    def _show_failure():
        bar.stop()
        kind = classify_failure(_tail_text(deps.install_log_path(base_dir=base_dir)),
                                stage=stage.get(), proxy_dead=_proxy_dead_now())
        guide = failure_guidance(kind)
        stage.set(f"⚠ 安装未完成：{guide['title']}")
        guide_title.set(f"【{guide['title']}】{guide['reason']}")
        steps = "\n".join(f"{i}. {s}" for i, s in enumerate(guide["steps"], 1))
        guide_detail.set("建议操作：\n" + steps)
        tip.set(f"安装日志：{deps.install_log_path(base_dir=base_dir)}")
        fail_frame.pack(padx=18, pady=(2, 8), fill="x")
        tk.Label(fail_frame, textvariable=guide_title, font=("Microsoft YaHei", 9, "bold"),
                 fg="#b42318", justify="left", wraplength=590, anchor="w").pack(fill="x")
        tk.Label(fail_frame, textvariable=guide_detail, font=("Microsoft YaHei", 9),
                 fg="#333", justify="left", wraplength=590, anchor="w").pack(fill="x", pady=(2, 4))
        btns = tk.Frame(fail_frame)
        btns.pack(fill="x", pady=(2, 2))
        tk.Button(btns, text="📋 复制诊断", command=_on_copy_diag,
                  font=("Microsoft YaHei", 9)).pack(side="left")
        tk.Button(btns, text="关闭", command=root.destroy,
                  font=("Microsoft YaHei", 9)).pack(side="left", padx=(8, 0))
        tk.Label(fail_frame, textvariable=diag_status, font=("Microsoft YaHei", 8),
                 fg="#1a4e8a", justify="left", wraplength=590, anchor="w").pack(fill="x", pady=(2, 0))

    q = queue.Queue()
    result = {"ok": None}

    def _write(txt):
        deps.append_install_log(txt, base_dir=base_dir)

    def worker():
        _write(f"=== {title} 开始 ===")
        _write(f"[阶段] {subtitle}")

        def _idle(secs):
            cur = stage.get()
            q.put(("idle", f"{cur}（仍在进行，已等待 {secs}s）"))

        try:
            result["ok"] = bool(run_steps(
                lambda s: (q.put(("stage", s)), _write("[阶段] " + s)),
                lambda line: (q.put(("log", line)), _write(line)),
                _idle,
            ))
        except Exception as e:  # noqa: BLE001 - 异常转为失败页，不向用户抛黑窗堆栈
            import traceback as _tb
            result["ok"] = False
            q.put(("log", f"[错误] {e}"))
            _write("[异常]\n" + _tb.format_exc())
        finally:
            _write(f"=== {title} 结束：{'成功' if result['ok'] else '失败'} ===")
            q.put(("done", None))

    threading.Thread(target=worker, daemon=True).start()

    def poll():
        try:
            while True:
                kind, payload = q.get_nowait()
                if kind == "stage":
                    stage.set(payload)
                    _append_log_widget(f"\n── {payload}")
                elif kind == "idle":
                    stage.set(payload)
                elif kind == "log":
                    _append_log_widget(payload)
                elif kind == "done":
                    if result["ok"]:
                        bar.stop()
                        stage.set("✅ 准备完成！正在启动鲸语…")
                        tip.set("即将自动打开主界面")
                        root.after(1200, root.destroy)
                    else:
                        _show_failure()
                    return
        except queue.Empty:  # silent-except: 轮询队列暂空属正常，下一轮 after 继续
            pass
        if progress_fn is not None:
            try:
                st = progress_fn() or {}
                total = max(int(st.get("total") or 0), 1)
                bar.configure(mode="determinate", maximum=total)
                bar["value"] = int(st.get("done") or 0)
                cur = st.get("current")
                if st.get("running") and cur:
                    stage.set(f"({st.get('done', 0)}/{st.get('total', 0)}) 正在安装 {cur}…")
            except Exception:  # silent-except: 进度刷新失败不影响安装线程
                pass
        root.after(100, poll)

    root.after(100, poll)
    root.mainloop()
    return result["ok"]
