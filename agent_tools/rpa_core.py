"""RPA 底座：DPI 感知 / 窗口锚点 / Win32 控件 / UIA 可选层 / 图像差分回执。

对应「点不准、走不完」的三个被动读取缺口：
  L0 坐标与窗口基底：先声明 DPI 感知，再用 WindowRect/ClientToScreen 把
     全屏绝对坐标换算成窗口内相对坐标；窗口移动后脚本仍可用。
  L1 Win32 控件层：EnumChildWindows 取控件句柄树，WM_GETTEXT / WM_SETTEXT
     定向读写（不抢焦点），并给出类名/矩形/启用状态。
  L2 UIA 语义层：uiautomation 可选依赖（缺失时明确返回安装指引，不静默降级），
     提供名称/类型/AutomationId/边界/启用状态与 Invoke/SetValue 语义动作。
  L3 视觉回执：PIL + numpy 图像差分，回答「点完状态变了没有」。

本模块只放纯 helper，不注册工具；工具定义见 tool_rpa.py。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
import time
from datetime import datetime

import permissions

_IS_WIN = sys.platform == "win32"


def format_rect(rc) -> str:
    """把 (left, top, right, bottom) 格式化为可读区间；空值返回 ?。"""
    if not rc:
        return "?"
    try:
        return f"({int(rc[0])},{int(rc[1])})-({int(rc[2])},{int(rc[3])})"
    except (TypeError, ValueError, IndexError):
        return "?"


# ── DPI ────────────────────────────────────────────────────────────
# 125% 缩放下不声明 DPI 感知，pyautogui 坐标会被系统按逻辑像素虚拟化，
# 表现为「所有坐标系统性偏 25%」。必须在任何窗口创建前尽早调用。
_DPI_STATE = {"done": False, "ok": False, "mode": "", "error": ""}
_DPI_CONTEXT_PER_MONITOR_V2 = -4
_DPI_CONTEXT_PER_MONITOR = -3
_DPI_CONTEXT_SYSTEM = -2


def ensure_dpi_aware() -> dict:
    """声明进程 DPI 感知（幂等）。返回 {ok, mode, error} 供诊断。"""
    if _DPI_STATE["done"]:
        return {k: _DPI_STATE[k] for k in ("ok", "mode", "error")}
    _DPI_STATE["done"] = True
    if not _IS_WIN:
        _DPI_STATE.update(ok=True, mode="non-windows")
        return {k: _DPI_STATE[k] for k in ("ok", "mode", "error")}
    try:
        user32 = ctypes.windll.user32
        set_ctx = getattr(user32, "SetProcessDpiAwarenessContext", None)
        if set_ctx is not None:
            # PER_MONITOR_AWARE_V2（Win10 1703+）：多显示器混合缩放也准确
            if set_ctx(ctypes.c_void_p(_DPI_CONTEXT_PER_MONITOR_V2)):
                _DPI_STATE.update(ok=True, mode="per-monitor-v2")
                return {k: _DPI_STATE[k] for k in ("ok", "mode", "error")}
        try:
            shcore = ctypes.windll.shcore
            # PROCESS_PER_MONITOR_DPI_AWARE = 2（用户明确要求的档位）
            if shcore.SetProcessDpiAwareness(2) == 0:
                _DPI_STATE.update(ok=True, mode="per-monitor")
                return {k: _DPI_STATE[k] for k in ("ok", "mode", "error")}
        except Exception as e:  # noqa: BLE001 - 旧系统无 shcore，继续降级
            _DPI_STATE["error"] = f"shcore: {e}"
        if user32.SetProcessDPIAware():
            _DPI_STATE.update(ok=True, mode="system")
            return {k: _DPI_STATE[k] for k in ("ok", "mode", "error")}
    except Exception as e:  # noqa: BLE001 - DPI 已由清单声明时也会失败，属可接受
        _DPI_STATE["error"] = str(e)
    # 已由进程清单声明过时，设置调用失败但实际已是感知状态；用 GetDpiForSystem 兜底确认。
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        if dpi:
            _DPI_STATE.update(ok=True, mode="already-aware")
    except Exception:  # noqa: BLE001  # silent-except: 老系统无 GetDpiForSystem，退回未知
        pass
    return {k: _DPI_STATE[k] for k in ("ok", "mode", "error")}


def dpi_info() -> dict:
    """当前 DPI/缩放信息（用于 rpa_screen_size 与错误提示）。"""
    info = ensure_dpi_aware()
    dpi = scale = None
    if _IS_WIN:
        try:
            dpi = int(_user32.GetDpiForSystem())
            scale = round(dpi / 96.0, 3)
        except Exception:  # noqa: BLE001 - 老系统无 GetDpiForSystem
            try:
                hdc = _user32.GetDC(0)
                dpi = int(_gdi32.GetDeviceCaps(hdc, 88))  # LOGPIXELSX
                _user32.ReleaseDC(0, hdc)
                scale = round(dpi / 96.0, 3)
            except Exception:  # noqa: BLE001  # silent-except: GetDeviceCaps 兜底也失败时保持 dpi=None
                pass
    info.update(dpi=dpi, scale=scale)
    return info


# ── Win32 基础声明 ─────────────────────────────────────────────────
if _IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
    _user32.EnumWindows.restype = wt.BOOL
    _user32.EnumChildWindows.argtypes = [wt.HWND, _WNDENUMPROC, wt.LPARAM]
    _user32.EnumChildWindows.restype = wt.BOOL
    _user32.IsWindow.argtypes = [wt.HWND]
    _user32.IsWindow.restype = wt.BOOL
    _user32.SetFocus.argtypes = [wt.HWND]
    _user32.SetFocus.restype = wt.HWND
    _user32.IsWindowVisible.argtypes = [wt.HWND]
    _user32.IsWindowVisible.restype = wt.BOOL
    _user32.IsWindowEnabled.argtypes = [wt.HWND]
    _user32.IsWindowEnabled.restype = wt.BOOL
    _user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _user32.GetWindowRect.restype = wt.BOOL
    _user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _user32.GetClientRect.restype = wt.BOOL
    _user32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
    _user32.ClientToScreen.restype = wt.BOOL
    _user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wt.DWORD
    _user32.GetForegroundWindow.restype = wt.HWND
    _user32.GetParent.argtypes = [wt.HWND]
    _user32.GetParent.restype = wt.HWND
    _user32.GetDlgCtrlID.argtypes = [wt.HWND]
    _user32.GetDlgCtrlID.restype = ctypes.c_int
    _user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.SetForegroundWindow.argtypes = [wt.HWND]
    _user32.SetForegroundWindow.restype = wt.BOOL
    _user32.IsIconic.argtypes = [wt.HWND]
    _user32.IsIconic.restype = wt.BOOL
    _user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wt.BOOL
    _user32.GetDC.argtypes = [wt.HWND]
    _user32.GetDC.restype = wt.HDC
    _user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int
    _gdi32.GetDeviceCaps.argtypes = [wt.HDC, ctypes.c_int]
    _gdi32.GetDeviceCaps.restype = ctypes.c_int
    _user32.SendMessageTimeoutW.argtypes = [
        wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_void_p,
        wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    _user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t  # LRESULT = LONG_PTR
else:  # pragma: no cover - 项目定位 Windows；非 Windows 只返回可读错误
    _user32 = None

_WM_GETTEXTLENGTH = 0x000E
_WM_GETTEXT = 0x000D
_WM_SETTEXT = 0x000C
_BM_CLICK = 0x00F5
_BM_GETCHECK = 0x00F0
_SMTO_BLOCK = 0x0001
_SMTO_ABORTIFHUNG = 0x0002
_GWL_STYLE = -16
_ES_PASSWORD = 0x0020


def _require_win() -> str | None:
    return None if _IS_WIN else "错误：当前系统不是 Windows，RPA 底座不可用"


def _send_timeout(hwnd, msg, wparam, lparam, timeout_ms=800):
    """SendMessageTimeout，避免向无响应的目标窗口无限阻塞。"""
    result = ctypes.c_size_t()
    ok = _user32.SendMessageTimeoutW(
        hwnd, msg, wparam, lparam,
        _SMTO_BLOCK | _SMTO_ABORTIFHUNG, int(timeout_ms), ctypes.byref(result),
    )
    return bool(ok), int(result.value)


def _send_text(hwnd, msg, text="", timeout_ms=800):
    """发送 WM_GETTEXT / WM_SETTEXT 这类带字符串指针的消息。"""
    if msg == _WM_SETTEXT:
        buf = ctypes.c_wchar_p(str(text))
        return _send_timeout(hwnd, msg, 0, ctypes.cast(buf, ctypes.c_void_p), timeout_ms)
    size = max(2, int(text or 2))
    buf = ctypes.create_unicode_buffer(size)
    ok, _ = _send_timeout(hwnd, msg, size, ctypes.cast(buf, ctypes.c_void_p), timeout_ms)
    return bool(ok), buf.value


def _window_text(hwnd, max_len=512):
    try:
        n = int(_user32.GetWindowTextLengthW(hwnd))
        if n <= 0:
            return ""
        n = min(n + 1, max(2, int(max_len)))
        buf = ctypes.create_unicode_buffer(n)
        _user32.GetWindowTextW(hwnd, buf, n)
        return buf.value
    except Exception:  # noqa: BLE001 - 窗口正在销毁时属正常竞态
        return ""


def _class_name(hwnd, max_len=256):
    try:
        buf = ctypes.create_unicode_buffer(max(2, int(max_len)))
        _user32.GetClassNameW(hwnd, buf, len(buf))
        return buf.value
    except Exception:  # noqa: BLE001
        return ""


def _window_rect(hwnd):
    try:
        rc = wt.RECT()
        if _user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    except Exception:  # noqa: BLE001  # silent-except: 窗口销毁竞态，读不到矩形即返回空
        pass
    return None


def _client_rect(hwnd):
    """返回 (屏幕左, 屏幕上, 屏幕右, 屏幕下, 宽, 高)。"""
    try:
        rc = wt.RECT()
        pt = wt.POINT(0, 0)
        if not _user32.GetClientRect(hwnd, ctypes.byref(rc)):
            return None
        if not _user32.ClientToScreen(hwnd, ctypes.byref(pt)):
            return None
        w = int(rc.right - rc.left)
        h = int(rc.bottom - rc.top)
        return (int(pt.x), int(pt.y), int(pt.x) + w, int(pt.y) + h, w, h)
    except Exception:  # noqa: BLE001
        return None


def _process_name(pid):
    try:
        import psutil
        return psutil.Process(int(pid)).name()
    except Exception:  # noqa: BLE001 - 权限/进程已退出都只需空字符串
        return ""


def _control_checked(hwnd):
    """标准按钮/复选框的勾选态：0=未选 1=已选 2=半选；非按钮返回 None。"""
    try:
        cls = _class_name(hwnd).lower()
        if "button" not in cls and "check" not in cls:
            return None
        ok, state = _send_timeout(hwnd, _BM_GETCHECK, 0, None, 200)
        state = int(state)
        return state if ok and state in (0, 1, 2) else None
    except Exception:  # noqa: BLE001
        return None


def window_info(hwnd) -> dict:
    """单个窗口/控件的稳定信息（hwnd、标题、类名、矩形、进程）。"""
    hwnd = int(hwnd)
    pid = wt.DWORD()
    try:
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    except Exception:  # noqa: BLE001
        pid = wt.DWORD(0)
    return {
        "hwnd": hwnd,
        "title": _window_text(hwnd),
        "class": _class_name(hwnd),
        "pid": int(pid.value),
        "process": _process_name(pid.value),
        "rect": _window_rect(hwnd),
        "client": _client_rect(hwnd),
        "visible": bool(_user32.IsWindowVisible(hwnd)) if _user32 else False,
        "enabled": bool(_user32.IsWindowEnabled(hwnd)) if _user32 else False,
        "id": int(_user32.GetDlgCtrlID(hwnd)) if _user32 else 0,
        "password": bool(_is_password(hwnd)),
        "checked": _control_checked(hwnd),
    }


def _is_password(hwnd):
    try:
        style = int(_user32.GetWindowLongW(hwnd, _GWL_STYLE))
        cls = _class_name(hwnd).lower()
        return "edit" in cls and bool(style & _ES_PASSWORD)
    except Exception:  # noqa: BLE001
        return False


def _parse_hwnd(value):
    """接受 123 / '123' / '0x7b' / 'hwnd=123'，失败返回 0。"""
    s = str(value or "").strip().lower()
    if s.startswith("hwnd="):
        s = s.split("=", 1)[1].strip()
    try:
        return int(s, 0) if s else 0
    except (TypeError, ValueError):
        return 0


def _matches(info: dict, needle: str) -> bool:
    n = str(needle or "").strip().lower()
    if not n:
        return True
    return n in str(info.get("title") or "").lower() or n in str(info.get("class") or "").lower()


def list_windows(include_empty=False, max_items=40) -> tuple[list[dict] | None, str | None]:
    """枚举可见顶层窗口（窗口锚点）。"""
    err = _require_win()
    if err:
        return None, err
    ensure_dpi_aware()
    limit = max(1, min(200, int(max_items or 40)))
    out: list[dict] = []

    def _cb(hwnd, _lparam):
        if len(out) >= limit:
            return False
        try:
            if not _user32.IsWindowVisible(hwnd):
                return True
            info = window_info(hwnd)
            if not include_empty and not str(info.get("title") or "").strip():
                return True
            out.append(info)
        except Exception:  # noqa: BLE001 - 枚举中窗口销毁属正常竞态  # silent-except: EnumWindows 过程中窗口销毁属正常竞态
            pass
        return True

    try:
        _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    except Exception as e:  # noqa: BLE001
        return None, f"错误：枚举窗口失败: {e}"
    return out, None


def find_windows(needle, max_items=10) -> list[dict]:
    items, _err = list_windows(include_empty=True, max_items=300)
    if not items:
        return []
    return [w for w in items if _matches(w, needle)][:max(1, int(max_items or 10))]


def resolve_window(window="") -> tuple[int, dict | None, str | None]:
    """把 hwnd / 标题 / 类名解析为唯一窗口；空值用前台窗口。"""
    err = _require_win()
    if err:
        return 0, None, err
    ensure_dpi_aware()
    hwnd = _parse_hwnd(window)
    if hwnd:
        if not _user32.IsWindow(hwnd):
            return 0, None, f"错误：窗口句柄不存在：{window}"
        return hwnd, window_info(hwnd), None
    if not str(window or "").strip():
        fg = _user32.GetForegroundWindow()
        if fg:
            return int(fg), window_info(fg), None
        return 0, None, "错误：当前没有前台窗口，请先传 window（hwnd/标题）"
    matches = find_windows(window, max_items=6)
    if len(matches) == 1:
        return int(matches[0]["hwnd"]), matches[0], None
    if not matches:
        return 0, None, f"错误：找不到匹配「{window}」的可见窗口；先用 rpa_windows 查看"
    lines = [f"hwnd={m['hwnd']} 「{m['title'][:60]}」 class={m['class']}" for m in matches[:6]]
    return 0, None, (
        f"错误：匹配「{window}」的窗口有 {len(matches)} 个，请用 hwnd 指定：\n" + "\n".join(lines)
    )


def window_bbox(window="") -> tuple[tuple[int, int, int, int] | None, str | None]:
    hwnd, _info, err = resolve_window(window)
    if err:
        return None, err
    rc = _window_rect(hwnd)
    if not rc:
        return None, "错误：读取窗口矩形失败"
    return rc, None


def focus_window(window="") -> tuple[bool, str]:
    """把目标窗口置前（最小化则还原），供点击/截图前建立可见基线。"""
    hwnd, info, err = resolve_window(window)
    if err:
        return False, err
    try:
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        _user32.SetForegroundWindow(hwnd)
        time.sleep(0.08)
        return True, f"已置前窗口 hwnd={hwnd}「{str((info or {}).get('title') or '')[:40]}」"
    except Exception as e:  # noqa: BLE001
        return False, f"错误：置前窗口失败: {e}"


def is_foreground(hwnd) -> bool:
    try:
        return int(_user32.GetForegroundWindow()) == int(hwnd)
    except Exception:  # noqa: BLE001
        return False


def _control_depth(child, root):
    try:
        d = 0
        cur = child
        while cur and cur != root and d < 32:
            cur = _user32.GetParent(cur)
            d += 1
        return d
    except Exception:  # noqa: BLE001
        return 0


def _control_text(hwnd, max_len=200, mask_password=True):
    if mask_password and _is_password(hwnd):
        return "（密码框，已隐藏）"
    limit = max(16, min(4096, int(max_len or 200)))
    try:
        ok, n = _send_timeout(hwnd, _WM_GETTEXTLENGTH, 0, None, 300)
        n = int(n) if ok else 0
        if n > 0:
            # 只分配读取上限（避免大文本框/浏览器控件一次拉几十万字符进内存）
            ok, text = _send_text(hwnd, _WM_GETTEXT, min(n, limit) + 1, 800)
            if ok and text:
                text = str(text)
                return text[:limit] + ("…" if len(text) > limit else "")
    except Exception:  # noqa: BLE001  # silent-except: 控件无响应/销毁时不阻塞，回退 GetWindowText
        pass
    return _window_text(hwnd, max_len=limit)


def list_controls(window="", max_items=120, max_text=200, depth=3,
                 include_invisible=False) -> tuple[dict | None, str | None]:
    """枚举窗口控件树（Win32 层：句柄/类名/文本/矩形/可用状态）。"""
    hwnd, info, err = resolve_window(window)
    if err:
        return None, err
    limit = max(1, min(500, int(max_items or 120)))
    max_depth = max(0, min(12, int(depth or 3)))
    controls: list[dict] = []

    def _cb(child, _lparam):
        if len(controls) >= limit:
            return False
        try:
            d = _control_depth(child, hwnd)
            if d > max_depth:
                return True
            if not include_invisible and not _user32.IsWindowVisible(child):
                return True
            child_info = window_info(child)
            child_info["depth"] = d
            child_info["text"] = _control_text(child, max_text, mask_password=True)
            controls.append(child_info)
        except Exception:  # noqa: BLE001 - 控件树变化中的竞态  # silent-except: EnumChildWindows 过程中控件销毁属正常竞态
            pass
        return True

    try:
        _user32.EnumChildWindows(hwnd, _WNDENUMPROC(_cb), 0)
    except Exception as e:  # noqa: BLE001
        return None, f"错误：枚举控件失败: {e}"
    return {"window": info, "controls": controls}, None


def resolve_control(hwnd=0, window="", text="", class_name="", index=1):
    """定位控件：优先 hwnd；否则在 window 的控件树里按 text/class 匹配。"""
    hwnd_i = _parse_hwnd(hwnd)
    if hwnd_i:
        if not _user32.IsWindow(hwnd_i):
            return 0, None, f"错误：控件句柄不存在：{hwnd}"
        info = window_info(hwnd_i)
        info["text"] = _control_text(hwnd_i, 400, mask_password=True)
        return hwnd_i, info, None
    data, err = list_controls(window, max_items=500, max_text=400, depth=12,
                              include_invisible=False)
    if err:
        return 0, None, err
    assert data is not None
    needle = str(text or "").strip().lower()
    cls_needle = str(class_name or "").strip().lower()
    matches = [
        c for c in data["controls"]
        if (not needle or needle in str(c.get("text") or "").lower()
            or needle in str(c.get("title") or "").lower())
        and (not cls_needle or cls_needle in str(c.get("class") or "").lower())
    ]
    if not matches:
        return 0, None, (
            f"错误：窗口内找不到匹配控件 text={text!r} class={class_name!r}；"
            "先用 rpa_controls 查看控件清单"
        )
    try:
        idx = max(1, int(index or 1))
    except (TypeError, ValueError):
        idx = 1
    if idx > len(matches):
        return 0, None, f"错误：匹配到 {len(matches)} 个控件，index={idx} 越界"
    info = matches[idx - 1]
    return int(info["hwnd"]), info, None


def get_control_text(hwnd, max_len=4096, mask_password=True) -> str:
    return str(_control_text(int(hwnd), max_len=max_len, mask_password=mask_password) or "")


def set_control_text(hwnd, text) -> tuple[bool, str, str]:
    """WM_SETTEXT 定向写入并回读校验（不抢焦点）。返回 (ok, err, 回读文本)。"""
    hwnd = int(hwnd)
    wanted = str(text or "")
    try:
        ok, _ = _send_text(hwnd, _WM_SETTEXT, wanted, 1500)
    except Exception as e:  # noqa: BLE001
        return False, f"错误：WM_SETTEXT 失败: {e}", ""
    if _is_password(hwnd):
        # 密码框回读本来就被系统打码，无法逐字校验；以 WM_SETTEXT 送达为准。
        return bool(ok), ("" if ok else "错误：密码框未接受 WM_SETTEXT"), "（密码框内容已隐藏）"
    readback = get_control_text(hwnd, max_len=max(4096, len(wanted) + 16))
    if ok and readback == wanted:
        return True, "", readback
    if ok and not readback and not wanted:
        return True, "", readback
    return False, "错误：控件未接受 WM_SETTEXT（可能是自绘/受保护控件）", readback


def set_control_checked(hwnd, checked=True) -> tuple[bool, str]:
    """对标准按钮/复选框发送 BM_CLICK 切换，并读 BM_GETCHECK 回执。"""
    hwnd = int(hwnd)
    try:
        ok, _ = _send_timeout(hwnd, _BM_CLICK, 0, None, 800)
        if not ok:
            return False, "错误：BM_CLICK 未送达"
        _ok, state = _send_timeout(hwnd, _BM_GETCHECK, 0, None, 500)
        want = 1 if checked else 0
        if state in (0, 1) and state != want:
            _send_timeout(hwnd, _BM_CLICK, 0, None, 800)
            _ok, state = _send_timeout(hwnd, _BM_GETCHECK, 0, None, 500)
        if state in (0, 1) and state == want:
            return True, ""
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, f"错误：BM_CLICK 失败: {e}"


def _click_screen(x, y, button="left", clicks=1):
    try:
        import pyautogui
        from shared import RPA_FAILSAFE
        pyautogui.FAILSAFE = RPA_FAILSAFE
        pyautogui.click(int(x), int(y), button=str(button or "left"),
                        clicks=max(1, min(5, int(clicks or 1))))
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, f"错误：鼠标点击失败: {e}"


def click_control(hwnd, button="left", clicks=1) -> tuple[bool, str]:
    """优先 BM_CLICK（标准按钮，不抢焦点），否则点击控件中心。"""
    hwnd = int(hwnd)
    info = window_info(hwnd)
    cls = str(info.get("class") or "").lower()
    rc = info.get("rect")
    if not rc:
        return False, "错误：控件没有可用矩形"
    if not info.get("enabled"):
        return False, "错误：控件已禁用（enabled=0），先确认前置条件"
    # 标准按钮/复选框/单选框：BM_CLICK 最稳，且不需要前台
    if "button" in cls or "btn" in cls:
        try:
            ok, _ = _send_timeout(hwnd, _BM_CLICK, 0, None, 800)
            if ok:
                return True, "已通过 BM_CLICK 触发（不抢焦点）"
        except Exception:  # noqa: BLE001 - 继续走坐标点击  # silent-except: 目标不是标准按钮时继续走坐标点击
            pass
    # 通用控件：先让所属顶层窗口前台，再点控件中心（窗口可能被遮挡）
    root = hwnd
    try:
        for _ in range(32):
            parent = _user32.GetParent(root)
            if not parent:
                break
            root = parent
        _user32.SetForegroundWindow(root)
        time.sleep(0.05)
    except Exception:  # noqa: BLE001  # silent-except: 前台锁定失败不阻断后续坐标点击
        pass
    x = (int(rc[0]) + int(rc[2])) // 2
    y = (int(rc[1]) + int(rc[3])) // 2
    ok, err = _click_screen(x, y, button=button, clicks=clicks)
    return (True, f"已点击控件中心 ({x}, {y})") if ok else (False, err)


def focus_control(hwnd) -> tuple[bool, str]:
    hwnd = int(hwnd)
    try:
        root = hwnd
        for _ in range(32):
            parent = _user32.GetParent(root)
            if not parent:
                break
            root = parent
        _user32.SetForegroundWindow(root)
        try:
            _user32.SetFocus(hwnd)
        except Exception:  # noqa: BLE001 - 跨线程 SetFocus 会失败，前台已足够  # silent-except: 跨线程 SetFocus 会失败，前台已置前即可
            pass
        return True, f"已置前并聚焦控件 hwnd={hwnd}"
    except Exception as e:  # noqa: BLE001
        return False, f"错误：聚焦控件失败: {e}"


# ── UIA 语义层（L2，可选依赖）──────────────────────────────────────
_UIA_STATE = {"loaded": False, "module": None, "error": ""}


def uia_module():
    """惰性加载 uiautomation；缺失/导入失败返回 (None, 安装指引)。"""
    if _UIA_STATE["loaded"]:
        return _UIA_STATE["module"], _UIA_STATE["error"]
    _UIA_STATE["loaded"] = True
    try:
        import uiautomation as auto  # noqa: WPS433 - 可选依赖必须惰性导入
        _UIA_STATE["module"] = auto
    except Exception as e:  # noqa: BLE001 - 缺 comtypes/安装损坏都归为不可用
        _UIA_STATE["error"] = (
            f"UIA 语义层不可用（{e}）：请安装 uiautomation（pip install uiautomation，"
            "纯 Python，会自动带 comtypes）"
        )
    return _UIA_STATE["module"], _UIA_STATE["error"]


def uia_from_handle(hwnd):
    auto, err = uia_module()
    if auto is None:
        return None, f"错误：{err}"
    try:
        ctrl = auto.ControlFromHandle(int(hwnd))
        if ctrl is None:
            return None, f"错误：UIA 无法从句柄 {hwnd} 取控件（可能不是标准 UIA 元素）"
        return ctrl, None
    except Exception as e:  # noqa: BLE001
        return None, f"错误：UIA 取控件失败: {e}"


def _uia_rect(ctrl):
    try:
        r = ctrl.BoundingRectangle
        if r is None:
            return None
        # uiautomation 的 Rect 是 (left, top, right, bottom)；部分版本 has left/top 属性
        if hasattr(r, "left"):
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
        vals = list(r)
        if len(vals) >= 4:
            return (int(vals[0]), int(vals[1]), int(vals[2]), int(vals[3]))
    except Exception:  # noqa: BLE001  # silent-except: 控件无 BoundingRectangle 时返回 None
        pass
    return None


def _uia_node(ctrl, depth=0):
    def _get(name, default=""):
        try:
            v = getattr(ctrl, name)
            return v
        except Exception:  # noqa: BLE001
            return default

    try:
        name = str(_get("Name", "") or "")
        ctype = str(_get("ControlTypeName", "") or "")
        aid = str(_get("AutomationId", "") or "")
        cls = str(_get("ClassName", "") or "")
        enabled = bool(_get("IsEnabled", False))
        offscreen = bool(_get("IsOffscreen", False))
    except Exception:  # noqa: BLE001
        name, ctype, aid, cls, enabled, offscreen = "", "", "", "", False, False
    return {
        "depth": int(depth),
        "name": name[:120],
        "type": ctype,
        "automation_id": aid[:120],
        "class": cls[:120],
        "rect": _uia_rect(ctrl),
        "enabled": enabled,
        "offscreen": offscreen,
    }


def _uia_walk_pairs(root, max_depth=4, max_items=120):
    """DFS 遍历 UIA 控件树，返回 [(节点字典, 控件对象)]（控制深度与数量）。

    节点字典与控件对象同序返回：后续按名称查找时可直接取到**同一个**匹配对象，
    避免「字典过滤后的下标」与「全树对象下标」错位（会把动作发到别的控件）。
    """
    out = []
    depth_limit = max(0, min(12, int(max_depth or 4)))
    limit = max(1, min(800, int(max_items or 120)))
    stack = [(root, 0)]
    while stack and len(out) < limit:
        ctrl, d = stack.pop()
        try:
            out.append((_uia_node(ctrl, d), ctrl))
        except Exception:  # noqa: BLE001  # silent-except: 遍历中控件失效属正常竞态，跳过该节点
            pass
        if d >= depth_limit:
            continue
        try:
            children = list(ctrl.GetChildren() or [])
        except Exception:  # noqa: BLE001
            children = []
        # 逆序入栈，保证输出的兄弟顺序与界面一致
        for child in reversed(children):
            stack.append((child, d + 1))
    return out


def uia_walk(root, max_depth=4, max_items=120):
    """DFS 遍历 UIA 控件树，返回节点字典列表（控制深度与数量）。"""
    return [node for node, _ctrl in _uia_walk_pairs(root, max_depth, max_items)]


def _uia_type_matches(node_type, wanted):
    w = str(wanted or "").strip().lower()
    if not w:
        return True
    t = str(node_type or "").strip().lower()
    if w == t:
        return True
    return w + "control" == t or t.startswith(w + "control") or t.startswith(w)


def uia_find(root, name="", control_type="", automation_id="", max_depth=6,
             max_items=400, index=1):
    """按名称/类型/AutomationId 查找 UIA 控件。返回 (控件|None, 候选节点|None, 错误)。"""
    pairs = _uia_walk_pairs(root, max_depth=max_depth, max_items=max_items)
    wanted_name = str(name or "").strip().lower()
    wanted_aid = str(automation_id or "").strip().lower()
    matches = []
    for node, ctrl in pairs:
        if not _uia_type_matches(node.get("type"), control_type):
            continue
        if wanted_name and wanted_name not in str(node.get("name") or "").lower():
            continue
        if wanted_aid and wanted_aid not in str(node.get("automation_id") or "").lower():
            continue
        matches.append((node, ctrl))
    if not matches:
        return None, None, (
            f"错误：UIA 找不到匹配控件 name={name!r} type={control_type!r} "
            f"automation_id={automation_id!r}；可先用 rpa_uia action=tree 查看"
        )
    try:
        idx = max(1, int(index or 1))
    except (TypeError, ValueError):
        idx = 1
    if idx > len(matches):
        return None, [n for n, _ in matches], f"错误：匹配到 {len(matches)} 个控件，index={idx} 越界"
    return matches[idx - 1][1], [n for n, _ in matches], None


def uia_action(ctrl, action, value="") -> tuple[bool, str]:
    """执行 UIA 语义动作。返回 (ok, 消息)。"""
    act = str(action or "").strip().lower()
    try:
        if act == "invoke":
            try:
                ctrl.GetInvokePattern().Invoke()
                return True, "已通过 UIA Invoke 触发"
            except Exception:  # noqa: BLE001 - 无 InvokePattern 时退化为 Click
                ctrl.Click()
                return True, "控件不支持 Invoke，已退化为 UIA Click"
        if act == "click":
            ctrl.Click()
            return True, "已通过 UIA Click 触发"
        if act == "focus":
            ctrl.SetFocus()
            return True, "已通过 UIA SetFocus 聚焦"
        if act == "set_value":
            ctrl.GetValuePattern().SetValue(str(value or ""))
            return True, "已通过 UIA ValuePattern 写入"
        if act == "get_value":
            try:
                return True, str(ctrl.GetValuePattern().Value or "")
            except Exception:  # noqa: BLE001
                return True, str(ctrl.Name or "")
        if act == "toggle":
            ctrl.GetTogglePattern().Toggle()
            return True, "已通过 UIA Toggle 切换"
        if act == "select":
            ctrl.GetSelectionItemPattern().Select()
            return True, "已通过 UIA SelectionItem.Select 选中"
        return False, f"错误：不支持的 UIA 动作 {action!r}"
    except Exception as e:  # noqa: BLE001
        return False, f"错误：UIA {act} 失败: {e}"


# ── 视觉回执（L3）─────────────────────────────────────────────────
def parse_area(area="") -> tuple[int, int, int, int] | None:
    """解析 'left,top,right,bottom'；非法返回 None。"""
    try:
        parts = [int(str(p).strip()) for p in str(area or "").split(",")]
        if len(parts) == 4 and parts[2] > parts[0] and parts[3] > parts[1]:
            return tuple(parts)  # type: ignore[return-value]
    except (TypeError, ValueError):  # silent-except: 区域格式非法时返回 None，由调用方报错
        pass
    return None


def region_for(window="", area="") -> tuple[tuple[int, int, int, int] | None, str | None]:
    bbox = parse_area(area)
    if bbox:
        return bbox, None
    if str(window or "").strip():
        return window_bbox(window)
    return None, None


def capture_image(bbox=None):
    """截取屏幕/区域，返回 PIL.Image；失败返回 (None, 错误)。"""
    try:
        from PIL import ImageGrab
    except ImportError:
        return None, "错误：屏幕截图需要 Pillow：pip install pillow"
    try:
        img = ImageGrab.grab(bbox=tuple(bbox) if bbox else None)
        return img, None
    except Exception as e:  # noqa: BLE001
        return None, f"错误：屏幕截图失败: {e}"


def image_diff(img_before, img_after, max_width=800, pixel_threshold=8):
    """图像差分：返回 {ratio, changed, bbox, width, height, threshold}。

    先把两图缩到同一尺寸（默认最大宽 800）再算逐像素差，避免 4K 全量比较拖慢。
    numpy 缺失时用 PIL 直方图兜底（只有比例，没有 bbox）。
    """
    if img_before is None or img_after is None:
        return {"ratio": 0.0, "changed": False, "bbox": None, "error": "缺少对比图"}
    try:
        a = img_before.convert("RGB")
        b = img_after.convert("RGB")
        if b.size != a.size:
            b = b.resize(a.size)
        if a.width > int(max_width or 800):
            h = max(1, int(a.height * int(max_width) / a.width))
            a = a.resize((int(max_width), h))
            b = b.resize((int(max_width), h))
        try:
            import numpy as np
            aa = np.asarray(a, dtype=np.int16)
            bb = np.asarray(b, dtype=np.int16)
            mask = (abs(aa - bb).max(axis=2) > int(pixel_threshold))
            ratio = float(mask.mean()) if mask.size else 0.0
            bbox = None
            if mask.any():
                ys, xs = np.where(mask)
                bbox = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
            return {
                "ratio": round(ratio, 6),
                "changed": ratio > 0,
                "bbox": bbox,
                "width": a.width,
                "height": a.height,
                "threshold": int(pixel_threshold),
            }
        except ImportError:
            from PIL import ImageChops
            diff = ImageChops.difference(a, b).convert("L")
            hist = diff.histogram()
            total = max(1, a.width * a.height)
            changed_px = sum(hist[int(pixel_threshold) + 1:])
            ratio = changed_px / total
            # 无 numpy 时仍给 bbox：阈值化后 getbbox（右/下边界是排他的，转成闭区间）
            bbox = None
            th = int(pixel_threshold)
            mask = diff.point(lambda p: 255 if p > th else 0)
            raw = mask.getbbox()
            if raw:
                bbox = (int(raw[0]), int(raw[1]), int(raw[2]) - 1, int(raw[3]) - 1)
            return {
                "ratio": round(ratio, 6),
                "changed": ratio > 0,
                "bbox": bbox,
                "width": a.width,
                "height": a.height,
                "threshold": th,
            }
    except Exception as e:  # noqa: BLE001
        return {"ratio": 0.0, "changed": False, "bbox": None, "error": str(e)}


def save_image(img, path="", prefix="rpa_baseline"):
    """保存截图；path 为空时落到工作区 rpa_baselines/。返回 (路径, 错误)。"""
    if img is None:
        return "", "错误：没有可保存的截图"
    if not str(path or "").strip():
        base = os.path.join(permissions.WORKSPACE_DIR or ".", "rpa_baselines")
        try:
            os.makedirs(base, exist_ok=True)
        except OSError as e:
            return "", f"错误：创建基线目录失败: {e}"
        path = os.path.join(base, f"{prefix}_{datetime.now():%Y%m%d_%H%M%S_%f}.png")
    try:
        os.makedirs(os.path.dirname(str(path)) or ".", exist_ok=True)
        img.save(str(path), "PNG")
        return str(path), ""
    except Exception as e:  # noqa: BLE001
        return "", f"错误：保存截图失败: {e}"


def load_image(path):
    """读取图片；统一返回 (PIL.Image|None, 错误字符串)。"""
    try:
        from PIL import Image
        with Image.open(str(path)) as im:
            return im.convert("RGB").copy(), ""
    except Exception as e:  # noqa: BLE001
        return None, f"错误：读取截图失败: {e}"


def wait_window(needle, timeout=5, interval=0.4):
    """等待匹配标题/类名的可见窗口出现。返回 (窗口信息|None, 最后错误|None)。"""
    deadline = time.time() + max(0.2, min(120.0, float(timeout or 5)))
    last = None
    while time.time() < deadline:
        matches = find_windows(needle, max_items=1)
        if matches:
            return matches[0], None
        last = f"未找到窗口「{needle}」"
        time.sleep(max(0.05, min(2.0, float(interval or 0.4))))
    return None, last or f"等待窗口「{needle}」超时"


def wait_control(window="", text="", class_name="", timeout=5, interval=0.4):
    """等待控件出现。返回 (控件信息|None, 最后错误|None)。"""
    deadline = time.time() + max(0.2, min(120.0, float(timeout or 5)))
    last = None
    while time.time() < deadline:
        hwnd, info, err = resolve_control(0, window, text, class_name, 1)
        if hwnd and info:
            return info, None
        last = err
        time.sleep(max(0.05, min(2.0, float(interval or 0.4))))
    return None, last or "等待控件超时"


def wait_change(baseline_img, bbox=None, threshold=0.02, timeout=5,
                interval=0.4, pixel_threshold=8):
    """轮询截图直到与基线差异达到阈值。返回 (差分结果, 错误)。"""
    deadline = time.time() + max(0.2, min(120.0, float(timeout or 5)))
    last = None
    while time.time() < deadline:
        img, err = capture_image(bbox)
        if err:
            return None, err
        last = image_diff(baseline_img, img, pixel_threshold=pixel_threshold)
        if last.get("error"):
            return None, f"错误：图像差分失败: {last['error']}"
        if last.get("ratio", 0.0) >= float(threshold or 0.02):
            return last, None
        time.sleep(max(0.05, min(2.0, float(interval or 0.4))))
    return last or {"ratio": 0.0, "changed": False, "bbox": None}, (
        f"等待界面变化超时（{timeout}s，阈值 {threshold}）"
    )


def screenshot_region(window="", area=""):
    """按窗口/区域截图；返回 (PIL.Image|None, bbox|None, 错误)。"""
    bbox, err = region_for(window, area)
    if err:
        return None, None, err
    img, err = capture_image(bbox)
    return img, bbox, err


# 模块导入时就声明 DPI 感知：越早越好，避免首个 RPA 调用前系统已建窗口。
ensure_dpi_aware()
