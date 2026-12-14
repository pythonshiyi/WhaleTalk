"""tool_rpa —— RPA 增强层：窗口锚点 / Win32 控件 / UIA / 视觉回执 / 状态机。

在原有 9 个坐标原语（rpa_click/rpa_type/...）之上补齐「看清界面 → 定向操作 →
确认状态」的闭环，解决三类卡点：
  1. 不知道前台是哪个软件、窗口在哪 → rpa_windows（L0）；
  2. 不知道界面元素在哪、叫什么、能不能点 → rpa_controls / rpa_uia（L1/L2）；
  3. 点击后状态变了没有 → rpa_verify / rpa_flow 的 expect_change（L3/L4）。

不要求新依赖即可覆盖原生 Win32 软件；Chrome/微信/Electron 等自绘界面需要
`uiautomation`（可选依赖），缺失时明确提示安装，不静默降级。
"""

import os
import time

import permissions
from shared import clamp_int
from toolkit import fail, tool

from agent_tools import rpa_core as _core


def _fmt_rect(rc):
    return _core.format_rect(rc)


def _fmt_client(client):
    if not client:
        return "?"
    return f"({client[0]},{client[1]}) {client[4]}x{client[5]}"


def _dpi_line():
    info = _core.dpi_info()
    if not info.get("ok"):
        return f"DPI 感知未确认（{info.get('error') or '未知'}）；坐标可能偏移，请重启程序后重试"
    scale = info.get("scale")
    dpi = info.get("dpi")
    if scale:
        return f"DPI {int(round(scale * 100))}%（{dpi}dpi，{info.get('mode')}）"
    return f"DPI 感知已开启（{info.get('mode')}）"


def _fmt_window(w):
    return (
        f"hwnd={w['hwnd']} 「{str(w.get('title') or '')[:60]}」 "
        f"class={w.get('class') or '?'} pid={w.get('pid')} proc={w.get('process') or '?'} "
        f"窗口={_fmt_rect(w.get('rect'))} 客户区={_fmt_client(w.get('client'))}"
    )


@tool(
    {
        "type": "function",
        "function": {
            "name": "rpa_windows",
            "description": "列出当前可见桌面窗口的句柄/标题/类名/进程/窗口矩形/客户区（RPA 窗口锚点）。先用它确认操作对象，再把 hwnd 传给 rpa_click/rpa_controls/rpa_uia；也支持传标题关键词定位窗口",
            "parameters": {
                "type": "object",
                "properties": {
                    "include_empty": {"type": "boolean", "description": "可选：是否包含无标题窗口（默认 false）"},
                    "max_items": {"type": "integer", "description": "可选：最多返回窗口数（1-200，默认 40）"},
                },
                "required": [],
            },
        },
    },
    groups=['🖱 桌面自动化'],
    phrases='枚举窗口（句柄/标题/矩形，RPA 窗口锚点）',
    preactivate=(('窗口', '控件', '界面元素', 'UI自动化', 'uia', '读取界面', '点击控件', '电脑操作', '自动电脑操作', '操作电脑', '桌面应用', 'cua'),),
)
def rpa_windows(include_empty=False, max_items=40):
    """列出可见顶层窗口，返回可传给其它 RPA 工具的 hwnd。"""
    items, err = _core.list_windows(include_empty=bool(include_empty),
                                   max_items=max_items)
    if err:
        return err
    if not items:
        return "未发现可见窗口（可用 include_empty=true 再看无标题窗口）"
    lines = [f"可见窗口 {len(items)} 个；{_dpi_line()}："]
    for w in items:
        lines.append("- " + _fmt_window(w))
    lines.append("提示：window 参数可传 hwnd（如 123456）、标题或类名关键词；空=前台窗口。")
    return "\n".join(lines)


@tool(
    {
        "type": "function",
        "function": {
            "name": "rpa_controls",
            "description": "枚举指定窗口的 Win32 控件树（零依赖）：返回控件 hwnd、类名、文本、矩形、启用/可见状态、对话框控件 id。用于读内容、定向输入、判断按钮是否可用；Chrome/微信/Electron 自绘界面控件树可能为空，此时改用 rpa_uia",
            "parameters": {
                "type": "object",
                "properties": {
                    "window": {"type": "string", "description": "窗口 hwnd/标题/类名关键词；留空=前台窗口"},
                    "max_items": {"type": "integer", "description": "可选：最多控件数（1-500，默认 120）"},
                    "max_text": {"type": "integer", "description": "可选：单个控件文本最多读取字符数（16-4096，默认 200）"},
                    "depth": {"type": "integer", "description": "可选：控件树深度（0-12，默认 3）"},
                    "include_invisible": {"type": "boolean", "description": "可选：包含隐藏控件（默认 false）"},
                },
                "required": [],
            },
        },
    },
    groups=['🖱 桌面自动化'],
    phrases='枚举窗口控件（句柄/类名/文本/矩形）',
    preactivate=(('窗口', '控件', '界面元素', 'UI自动化', 'uia', '读取界面', '点击控件', '电脑操作', '自动电脑操作', '操作电脑', '桌面应用', 'cua'),),
)
def rpa_controls(window="", max_items=120, max_text=200, depth=3,
                 include_invisible=False):
    """枚举 Win32 控件树，供定向读/写/点击。"""
    data, err = _core.list_controls(window, max_items=max_items,
                                    max_text=max_text, depth=depth,
                                    include_invisible=bool(include_invisible))
    if err:
        return err
    if not data:
        return "错误：未取到控件树"
    win = data["window"]
    controls = data["controls"]
    if not controls:
        return (
            f"窗口 {_fmt_window(win)}\n控件 0 个：该窗口可能是 Chrome/微信/Electron 自绘界面，"
            "Win32 控件树为空。请改用 rpa_uia（需安装 uiautomation：pip install uiautomation），"
            "或用 rpa_verify 做视觉回执。"
        )
    lines = [f"窗口 {_fmt_window(win)}", f"控件 {len(controls)} 个："]
    for i, c in enumerate(controls, 1):
        indent = "  " * min(4, int(c.get("depth") or 0))
        text = str(c.get("text") or "").replace("\r", " ").replace("\n", " ").replace('"', "'")
        checked = c.get("checked")
        check_txt = f" checked={checked}" if checked is not None else ""
        lines.append(
            f"{indent}{i}. hwnd={c['hwnd']} class={c.get('class') or '?'} "
            f"id={c.get('id')} depth={c.get('depth')} enabled={int(bool(c.get('enabled')))} "
            f"visible={int(bool(c.get('visible')))}{check_txt} rect={_fmt_rect(c.get('rect'))} "
            f"text=\"{text}\""
        )
    lines.append("提示：rpa_control 可直接用 hwnd；也可传 window+text/class_name 让工具自己找。")
    return "\n".join(lines)


@tool(
    {
        "type": "function",
        "function": {
            "name": "rpa_control",
            "description": "定向操作 Win32 控件：读文本、WM_SETTEXT 写输入框（不抢焦点）、Invoke/BM_CLICK 按钮、聚焦或点击控件。比坐标盲点准，适合原生 Win32 软件；自绘界面请用 rpa_uia",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["get_text", "set_text", "invoke", "click", "focus", "enabled", "toggle"],
                               "description": "操作类型（toggle=切换复选框勾选态）"},
                    "hwnd": {"type": "integer", "description": "可选：控件句柄（rpa_controls 返回）；有 hwnd 时优先使用"},
                    "window": {"type": "string", "description": "可选：窗口 hwnd/标题/类名；无控件 hwnd 时在此窗口找控件；留空=前台窗口"},
                    "text": {"type": "string", "description": "控件文本匹配关键词（用于查找控件；不用于写入）"},
                    "class_name": {"type": "string", "description": "可选：控件类名关键词（如 Edit/Button）"},
                    "index": {"type": "integer", "description": "可选：匹配多个控件时取第几个（1 起，默认 1）"},
                    "value": {"type": "string", "description": "set_text 时要写入的文本"},
                    "verify": {"type": "boolean", "description": "可选：set_text 后回读校验（默认 true）"},
                },
                "required": ["action"],
            },
        },
    },
    groups=['🖱 桌面自动化'],
    phrases='定向操作控件（读写文本/Invoke/点击）',
    preactivate=(('窗口', '控件', '界面元素', 'UI自动化', 'uia', '读取界面', '点击控件', '电脑操作', '自动电脑操作', '操作电脑', '桌面应用', 'cua'),),
)
def rpa_control(action, hwnd=0, window="", text="", class_name="", index=1,
                value="", verify=True):
    """Win32 控件定向操作；写文本/点按钮不依赖屏幕坐标。"""
    act = str(action or "").strip().lower()
    if act not in ("get_text", "set_text", "invoke", "click", "focus", "enabled", "toggle"):
        return fail(f"action 仅支持 get_text/set_text/invoke/click/focus/enabled/toggle，收到 {action!r}")
    hwnd_i, info, err = _core.resolve_control(hwnd=hwnd, window=window, text=text,
                                             class_name=class_name, index=index)
    if err:
        return err
    label = f"hwnd={hwnd_i} class={info.get('class') or '?'} text={str(info.get('text') or '')[:80]!r}"
    try:
        if act == "get_text":
            out = _core.get_control_text(hwnd_i, max_len=4096, mask_password=True)
            permissions.audit("rpa_control", label, "读取控件文本")
            return f"控件文本（{label}）：\n{out}"
        if act == "set_text":
            ok, err2, readback = _core.set_control_text(hwnd_i, value)
            permissions.audit("rpa_control", label, f"WM_SETTEXT {str(value)[:60]!r}")
            if not ok:
                return f"错误：写入失败：{err2}；回读={readback[:200]!r}"
            if info.get("password"):
                return f"已写入密码框 {label}（内容已隐藏，长度 {len(str(value or ''))}）"
            if verify and str(readback) != str(value or ""):
                return f"错误：写入后回读不一致；回读={readback[:200]!r}"
            return f"已写入控件 {label}（回读一致，{len(str(value or ''))} 字符）"
        if act == "invoke":
            # 优先 UIA 语义 Invoke（对自绘/自定义控件更稳），失败再退 Win32 点击
            uia_ctrl, uia_err = _core.uia_from_handle(hwnd_i)
            if uia_ctrl is not None:
                ok2, msg = _core.uia_action(uia_ctrl, "invoke")
                if ok2:
                    permissions.audit("rpa_control", label, "UIA Invoke")
                    return f"已触发控件 {label}：{msg}"
            ok2, msg = _core.click_control(hwnd_i)
            permissions.audit("rpa_control", label, "invoke/click")
            if ok2:
                return f"已触发控件 {label}：{msg}"
            return f"错误：触发控件失败：{msg}（UIA：{uia_err}）"
        if act == "click":
            ok2, msg = _core.click_control(hwnd_i)
            permissions.audit("rpa_control", label, "click")
            return f"已点击控件 {label}：{msg}" if ok2 else msg
        if act == "focus":
            ok2, msg = _core.focus_control(hwnd_i)
            permissions.audit("rpa_control", label, "focus")
            return msg
        if act == "toggle":
            before = info.get("checked")
            if before is None:
                ok2, msg = _core.click_control(hwnd_i)
                permissions.audit("rpa_control", label, "toggle(click)")
                if not ok2:
                    return msg
                return f"已点击控件 {label}（无 BM_GETCHECK 回执）：{msg}"
            ok2, msg = _core.set_control_checked(hwnd_i, not bool(before))
            after = _core._control_checked(hwnd_i)
            permissions.audit("rpa_control", label, "toggle")
            if not ok2:
                return f"错误：切换勾选失败：{msg}"
            return f"已切换控件 {label}：checked {before}→{after}"
        # enabled
        checked = info.get("checked")
        check_txt = f" checked={checked}" if checked is not None else ""
        return (f"控件 {label} enabled={bool(info.get('enabled'))} "
                f"visible={bool(info.get('visible'))}{check_txt}")
    except Exception as e:  # noqa: BLE001
        return f"错误：rpa_control 失败: {e}"


@tool(
    {
        "type": "function",
        "function": {
            "name": "rpa_uia",
            "description": "UIA 语义层（uiautomation 包）：按名称/控件类型/AutomationId 查看或操作界面元素。适合 Chrome/微信/Electron 等自绘界面——直接 Invoke/SetValue，不模拟鼠标；缺包时返回安装命令",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["tree", "find", "invoke", "set_value", "get_value", "click", "focus", "toggle", "select"],
                               "description": "tree=查看控件树；find=查找；其余为语义动作"},
                    "window": {"type": "string", "description": "窗口 hwnd/标题/类名关键词；留空=前台窗口"},
                    "hwnd": {"type": "integer", "description": "可选：直接指定窗口/控件句柄"},
                    "name": {"type": "string", "description": "可选：控件名称（模糊匹配）"},
                    "control_type": {"type": "string", "description": "可选：控件类型（Button/Edit/ListItem/MenuItem 等）"},
                    "automation_id": {"type": "string", "description": "可选：AutomationId（模糊匹配）"},
                    "value": {"type": "string", "description": "set_value 时要写入的值"},
                    "depth": {"type": "integer", "description": "可选：tree/find 遍历深度（0-12，默认 5）"},
                    "max_items": {"type": "integer", "description": "可选：最多遍历控件数（1-800，默认 120）"},
                    "index": {"type": "integer", "description": "可选：匹配多个时取第几个（1 起，默认 1）"},
                },
                "required": ["action"],
            },
        },
    },
    groups=['🖱 桌面自动化'],
    phrases='UIA 语义操作（按名称查找/Invoke/写值）',
    preactivate=(('窗口', '控件', '界面元素', 'UI自动化', 'uia', '读取界面', '点击控件', '电脑操作', '自动电脑操作', '操作电脑', '桌面应用', 'cua'),),
)
def rpa_uia(action, window="", hwnd=0, name="", control_type="",
            automation_id="", value="", depth=5, max_items=120, index=1):
    """UIA 控件树查询与语义动作；依赖缺失时返回明确安装指引。"""
    auto, uia_err = _core.uia_module()
    if auto is None:
        return f"错误：{uia_err}"
    act = str(action or "").strip().lower()
    if act not in ("tree", "find", "invoke", "set_value", "get_value",
                   "click", "focus", "toggle", "select"):
        return fail(f"action 不支持：{action!r}")
    hwnd_i = int(hwnd or 0)
    if not hwnd_i:
        hwnd_i, _info, err = _core.resolve_window(window)
        if err:
            return err
    root, err = _core.uia_from_handle(hwnd_i)
    if err:
        return err
    try:
        if act == "tree":
            nodes = _core.uia_walk(root, max_depth=depth, max_items=max_items)
            if not nodes:
                return "错误：UIA 控件树为空（可能不是 UIA 元素）"
            lines = [f"UIA 控件树 {len(nodes)} 项（窗口 hwnd={hwnd_i}）："]
            for n in nodes:
                indent = "  " * min(8, int(n.get("depth") or 0))
                nm = str(n.get("name") or "").replace("\n", " ")[:80]
                lines.append(
                    f"{indent}- {n.get('type') or '?'} 「{nm}」 "
                    f"id={n.get('automation_id') or '-'} class={n.get('class') or '-'} "
                    f"rect={_fmt_rect(n.get('rect'))} enabled={int(bool(n.get('enabled')))} "
                    f"offscreen={int(bool(n.get('offscreen')))}"
                )
            return "\n".join(lines)
        ctrl, matches, err2 = _core.uia_find(
            root, name=name, control_type=control_type,
            automation_id=automation_id, max_depth=depth,
            max_items=max(400, int(max_items or 120)), index=index,
        )
        if act == "find":
            if err2:
                return err2
            if not matches:
                return "未找到匹配控件"
            lines = [f"匹配 {len(matches)} 个 UIA 控件（取第 {index} 个执行）："]
            for m in matches[:30]:
                lines.append(
                    f"- {m.get('type') or '?'} 「{str(m.get('name') or '')[:80]}」 "
                    f"id={m.get('automation_id') or '-'} rect={_fmt_rect(m.get('rect'))}"
                )
            return "\n".join(lines)
        if err2:
            return err2
        ok, msg = _core.uia_action(ctrl, act, value=value)
        if not ok:
            return f"错误：{msg}"
        permissions.audit("rpa_uia", f"hwnd={hwnd_i} {name or automation_id}", act)
        suffix = ""
        if act == "set_value":
            try:
                readback = str(ctrl.GetValuePattern().Value or "")
                suffix = f"；回读={readback[:120]!r}"
            except Exception:  # noqa: BLE001 - 控件无 ValuePattern 时只报动作成功
                suffix = ""
        return f"UIA {act} 成功：{msg}{suffix}"
    except Exception as e:  # noqa: BLE001
        return f"错误：rpa_uia 失败: {e}"


@tool(
    {
        "type": "function",
        "function": {
            "name": "rpa_verify",
            "description": "RPA 视觉回执（L3）：截图保存基线 / 对比前后差异 / 等待界面变化。用于回答「点击后状态到底变了没有」——不依赖视觉模型，numpy 图像差分毫秒级完成。截图取屏幕像素，目标窗口需可见（被遮挡时画面不会变化）",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["capture", "diff", "wait_change"],
                               "description": "capture=保存基线；diff=对比基线/指定截图；wait_change=轮询等待变化"},
                    "path_before": {"type": "string", "description": "diff/wait_change 的基线截图路径（capture 返回）"},
                    "path_after": {"type": "string", "description": "可选：diff 时指定 after 截图；留空则现场截屏"},
                    "window": {"type": "string", "description": "可选：只比较该窗口；与 area 二选一"},
                    "area": {"type": "string", "description": "可选：比较区域 left,top,right,bottom"},
                    "threshold": {"type": "number", "description": "可选：变化面积比例阈值 0-1（默认 0.02=2%）"},
                    "timeout": {"type": "number", "description": "可选：wait_change 超时秒数（默认 5）"},
                    "interval": {"type": "number", "description": "可选：轮询间隔秒数（默认 0.5）"},
                    "expect_changed": {"type": "boolean", "description": "可选：true=断言应有变化（默认）；false=断言应无变化"},
                    "save_after": {"type": "boolean", "description": "可选：diff 后把当前截图另存到工作区（默认 false）"},
                },
                "required": ["action"],
            },
        },
    },
    groups=['🖱 桌面自动化'],
    phrases='视觉回执（截图基线/图像差分/等待变化）',
    preactivate=(('窗口', '控件', '界面元素', 'UI自动化', 'uia', '读取界面', '点击控件', '电脑操作', '自动电脑操作', '操作电脑', '桌面应用', 'cua'),),
)
def rpa_verify(action="diff", path_before="", path_after="", window="", area="",
               threshold=0.02, timeout=5, interval=0.5, expect_changed=True,
               save_after=False):
    """视觉回执：先 capture 基线，操作后 diff 或 wait_change 验证状态。"""
    act = str(action or "diff").strip().lower()
    if act not in ("capture", "diff", "wait_change"):
        return fail(f"action 仅支持 capture/diff/wait_change，收到 {action!r}")
    try:
        th = max(0.0, min(1.0, float(threshold if threshold is not None else 0.02)))
    except (TypeError, ValueError):
        th = 0.02
    try:
        tout = max(0.2, min(120.0, float(timeout if timeout is not None else 5)))
        tick = max(0.05, min(5.0, float(interval if interval is not None else 0.5)))
    except (TypeError, ValueError):
        tout, tick = 5.0, 0.5

    if act == "capture":
        img, bbox, err = _core.screenshot_region(window=window, area=area)
        if err:
            return err
        path, err2 = _core.save_image(img, prefix="rpa_baseline")
        if err2:
            return err2
        permissions.audit("rpa_verify", path, "保存视觉基线")
        fg_note = ""
        if str(window or "").strip():
            hwnd, _winfo, _err = _core.resolve_window(window)
            if hwnd and not _core.is_foreground(hwnd):
                fg_note = "\n注意：目标窗口不在前台，被其它窗口遮挡时截图不会反映其内容；请先把目标窗口切到前台。"
        return (
            f"已保存基线截图：{path}\n区域={_fmt_rect(bbox)}，尺寸={img.width}x{img.height}；"
            "操作后调用 rpa_verify(action=diff, path_before=该路径) 验证是否变化。" + fg_note
        )

    before_path = str(path_before or "").strip()
    if not before_path:
        return fail("diff/wait_change 需要 path_before（先执行 action=capture 保存基线）")
    bp = permissions.resolve(before_path)
    if not bp or not os.path.isfile(bp):
        return f"错误：基线截图不存在：{before_path}"
    before, err = _core.load_image(bp)
    if before is None:
        return err or "错误：读取基线失败"

    if act == "wait_change":
        # 用当前现场作为 before 的对比对象；区域优先 window/area，其次原图尺寸。
        bbox, err2 = _core.region_for(window=window, area=area)
        if err2:
            return err2
        diff, err3 = _core.wait_change(before, bbox=bbox, threshold=th,
                                       timeout=tout, interval=tick)
        if err3:
            detail = f"（最后变化 {diff.get('ratio', 0) * 100:.2f}%）" if diff else ""
            return f"错误：{err3}{detail}"
        ratio = diff.get("ratio", 0.0)
        changed = ratio >= th
        ok = changed if expect_changed else not changed
        if not ok:
            return (
                f"错误：界面变化未达预期（变化 {ratio * 100:.2f}%，阈值 {th * 100:.2f}%，"
                f"expect_changed={bool(expect_changed)}）"
            )
        return (
            f"界面变化验证通过：变化 {ratio * 100:.2f}%（阈值 {th * 100:.2f}%），"
            f"区域={_fmt_rect(diff.get('bbox') or bbox)}"
        )

    # diff
    after_path = str(path_after or "").strip()
    if after_path:
        ap = permissions.resolve(after_path)
        if not ap or not os.path.isfile(ap):
            return f"错误：对比截图不存在：{after_path}"
        after, err = _core.load_image(ap)
        if after is None:
            return err or "错误：读取对比截图失败"
    else:
        after, _bbox, err = _core.screenshot_region(window=window, area=area)
        if err:
            return err
    diff = _core.image_diff(before, after)
    if diff.get("error"):
        return f"错误：图像差分失败: {diff['error']}"
    ratio = float(diff.get("ratio") or 0.0)
    changed = ratio >= th
    ok = changed if expect_changed else not changed
    note = ""
    if save_after:
        saved, err2 = _core.save_image(after, prefix="rpa_after")
        note = f"\n当前截图已保存：{saved}" if saved else f"\n（另存失败：{err2}）"
    if not ok:
        return (
            f"错误：界面变化未达预期（变化 {ratio * 100:.2f}%，阈值 {th * 100:.2f}%，"
            f"expect_changed={bool(expect_changed)}）\n"
            f"差异区域={_fmt_rect(diff.get('bbox'))}{note}"
        )
    return (
        f"界面变化验证通过：变化 {ratio * 100:.2f}%（阈值 {th * 100:.2f}%），"
        f"差异区域={_fmt_rect(diff.get('bbox'))}，比较尺寸={diff.get('width')}x{diff.get('height')}"
        f"{note}"
    )


def _step_num(step, key, default=0.0):
    try:
        return float(step.get(key, default))
    except (TypeError, ValueError):
        return float(default)


def _step_int(step, key, default=0):
    try:
        return int(step.get(key, default))
    except (TypeError, ValueError):
        return int(default)


def _step_area(step):
    return str(step.get("area") or "")


def _run_flow_step(step):
    """执行单步；返回 (ok, 描述, 验证说明)。"""
    import agent_tools.tool_desktop as _td

    act = str(step.get("action") or "").strip().lower()
    if not act:
        return False, "错误：步骤缺少 action", ""
    if act in ("click", "type", "hotkey", "scroll"):
        import deepseek_client as _dc
        ok_rpa, hint = _dc._rpa_ready()
        if not ok_rpa:
            return False, f"错误：{hint}", ""
    area = _step_area(step)
    window = str(step.get("window") or "")
    baseline, bbox, baseline_err = (None, None, "")
    need_change = bool(step.get("expect_change"))
    if need_change:
        baseline, bbox, baseline_err = _core.screenshot_region(window=window, area=area)
        if baseline_err:
            return False, f"错误：步骤前基线截图失败：{baseline_err}", ""

    try:
        if act == "click":
            r = _td.rpa_click(
                _step_int(step, "x"), _step_int(step, "y"),
                button=str(step.get("button") or "left"),
                clicks=clamp_int(_step_int(step, "clicks", 1), 1, lo=1, hi=5),
                window=window,
            )
        elif act == "type":
            r = _td.rpa_type(str(step.get("text") or ""))
        elif act == "hotkey":
            r = _td.rpa_hotkey(str(step.get("keys") or ""))
        elif act == "scroll":
            r = _td.rpa_scroll(_step_int(step, "clicks", 3),
                               x=(_step_int(step, "x") if step.get("x") is not None else None),
                               y=(_step_int(step, "y") if step.get("y") is not None else None))
        elif act == "control":
            r = rpa_control(
                str(step.get("control_action") or "invoke"),
                hwnd=_step_int(step, "hwnd", 0), window=window,
                text=str(step.get("text") or ""),
                class_name=str(step.get("class_name") or ""),
                index=_step_int(step, "index", 1),
                value=str(step.get("value") or ""),
            )
        elif act == "uia":
            r = rpa_uia(
                str(step.get("uia_action") or "invoke"),
                window=window, hwnd=_step_int(step, "hwnd", 0),
                name=str(step.get("name") or ""),
                control_type=str(step.get("control_type") or ""),
                automation_id=str(step.get("automation_id") or ""),
                value=str(step.get("value") or ""),
                depth=_step_int(step, "depth", 5),
                max_items=_step_int(step, "max_items", 120),
                index=_step_int(step, "index", 1),
            )
        elif act == "wait_window":
            info, err = _core.wait_window(str(step.get("text") or ""),
                                          timeout=_step_num(step, "timeout", 5),
                                          interval=_step_num(step, "interval", 0.4))
            r = ("已出现窗口：" + _fmt_window(info)) if info else (err or "错误：等待窗口超时")
        elif act == "wait_control":
            info, err = _core.wait_control(
                window=window, text=str(step.get("text") or ""),
                class_name=str(step.get("class_name") or ""),
                timeout=_step_num(step, "timeout", 5),
                interval=_step_num(step, "interval", 0.4),
            )
            r = (f"已出现控件 hwnd={info['hwnd']} class={info.get('class')}" if info
                 else (err or "错误：等待控件超时"))
        elif act == "sleep":
            secs = max(0.0, min(60.0, _step_num(step, "seconds", 0.5)))
            time.sleep(secs)
            r = f"已等待 {secs:.1f}s"
        elif act == "assert_window":
            info, err = _core.wait_window(str(step.get("text") or ""),
                                          timeout=min(1.0, _step_num(step, "timeout", 1)),
                                          interval=0.2)
            r = ("断言通过，当前窗口：" + _fmt_window(info)) if info else (
                "错误：断言失败，未找到窗口「%s」" % step.get("text"))
        else:
            return False, f"错误：不支持的步骤 action={act!r}", ""
    except Exception as e:  # noqa: BLE001
        return False, f"错误：步骤执行异常: {e}", ""

    if str(r).startswith("错误"):
        return False, str(r), ""

    verify_notes = []
    if need_change:
        diff, verr = _core.wait_change(
            baseline, bbox=bbox,
            threshold=max(0.0, min(1.0, _step_num(step, "threshold", 0.02))),
            timeout=_step_num(step, "verify_timeout", 5),
            interval=_step_num(step, "interval", 0.4),
        )
        if verr:
            return False, str(r), f"验证失败：{verr}（最后变化 {diff.get('ratio', 0) * 100:.2f}%）"
        verify_notes.append(f"界面变化 {diff['ratio'] * 100:.2f}% ≥ 阈值")
    expect_window = str(step.get("expect_window") or "").strip()
    if expect_window:
        info, werr = _core.wait_window(expect_window,
                                       timeout=_step_num(step, "verify_timeout", 5),
                                       interval=_step_num(step, "interval", 0.4))
        if not info:
            return False, str(r), f"验证失败：{werr or '等待目标窗口超时'}"
        verify_notes.append(f"目标窗口已出现：{info.get('title')[:40]}")
    expect_text = str(step.get("expect_text") or "").strip()
    if expect_text:
        chwnd, _cinfo, cerr = _core.resolve_control(
            hwnd=_step_int(step, "hwnd", 0), window=window,
            text=str(step.get("text") or ""),
            class_name=str(step.get("class_name") or ""),
            index=_step_int(step, "index", 1),
        )
        if cerr:
            return False, str(r), f"验证失败：找不到用于 expect_text 的控件（{cerr}）"
        actual = _core.get_control_text(chwnd, max_len=4096, mask_password=True)
        if expect_text.lower() not in str(actual).lower():
            return False, str(r), f"验证失败：控件回读不含「{expect_text}」（实际={str(actual)[:120]!r}）"
        verify_notes.append(f"控件回读命中「{expect_text[:40]}」")
    return True, str(r), "；".join(verify_notes)


@tool(
    {
        "type": "function",
        "function": {
            "name": "rpa_flow",
            "description": "RPA 状态机（L4）：按步骤执行「动作 → 期望校验」，失败可重试，校验不通过就停而不是盲点下一步。适合把填表/登录/多窗口流程一次走完。每步可选 expect_change（界面必须变化）/ expect_window（目标窗口必须出现）/ expect_text（控件回读必须包含）；用 wait_window/wait_control 做前置状态确认，再用 rpa_windows/rpa_controls/rpa_uia 看清界面后编排",
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "description": "步骤数组；每步至少 action。动作：click/type/hotkey/scroll/control/uia/wait_window/wait_control/assert_window/sleep",
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string"},
                                "x": {"type": "integer", "description": "click 屏幕 X；传 window 时为窗口客户区相对 X"},
                                "y": {"type": "integer", "description": "click 屏幕 Y；传 window 时为窗口客户区相对 Y"},
                                "window": {"type": "string", "description": "窗口 hwnd/标题/类名"},
                                "text": {"type": "string", "description": "type 要输入的文本；control 的查找关键词；wait_window 的标题关键词"},
                                "keys": {"type": "string", "description": "hotkey 组合键"},
                                "clicks": {"type": "integer", "description": "click/scroll 次数"},
                                "button": {"type": "string", "description": "click 鼠标键"},
                                "control_action": {"type": "string", "description": "control 步骤动作：get_text/set_text/invoke/click/focus/enabled/toggle"},
                                "uia_action": {"type": "string", "description": "uia 步骤动作：find/invoke/set_value/get_value/click/focus/toggle/select"},
                                "hwnd": {"type": "integer", "description": "控件/窗口句柄"},
                                "class_name": {"type": "string", "description": "控件类名关键词"},
                                "name": {"type": "string", "description": "UIA 控件名称"},
                                "control_type": {"type": "string", "description": "UIA 控件类型"},
                                "automation_id": {"type": "string", "description": "UIA AutomationId"},
                                "value": {"type": "string", "description": "set_text/set_value 写入值"},
                                "index": {"type": "integer", "description": "匹配多个时取第几个"},
                                "seconds": {"type": "number", "description": "sleep 秒数"},
                                "timeout": {"type": "number", "description": "等待超时"},
                                "interval": {"type": "number", "description": "轮询间隔"},
                                "threshold": {"type": "number", "description": "expect_change 的变化面积阈值 0-1"},
                                "verify_timeout": {"type": "number", "description": "验证等待超时"},
                                "expect_change": {"type": "boolean", "description": "动作后界面必须发生足够变化"},
                                "expect_window": {"type": "string", "description": "动作后目标窗口必须出现（标题/类名关键词）"},
                                "expect_text": {"type": "string", "description": "动作后控件文本必须包含该串（建议同时传 hwnd 精确定位；用于填表回读）"},
                                "area": {"type": "string", "description": "视觉验证区域 left,top,right,bottom"},
                            },
                            "required": ["action"],
                        },
                    },
                    "retries": {"type": "integer", "description": "可选：单步失败重试次数（0-3，默认 1）"},
                    "retry_delay": {"type": "number", "description": "可选：重试间隔秒数（默认 0.5）"},
                    "stop_on_error": {"type": "boolean", "description": "可选：失败即停（默认 true）；false=继续下一步"},
                },
                "required": ["steps"],
            },
        },
    },
    groups=['🖱 桌面自动化'],
    phrases='RPA 状态机（动作→断言→重试，走完整流程）',
    preactivate=(('窗口', '控件', '界面元素', 'UI自动化', 'uia', '读取界面', '点击控件', '电脑操作', '自动电脑操作', '操作电脑', '桌面应用', 'cua'),),
)
def rpa_flow(steps, retries=1, retry_delay=0.5, stop_on_error=True):
    """按步骤执行并验证；断言失败重试，仍失败则如实停止。"""
    if not isinstance(steps, list) or not steps:
        return fail("steps 必填（对象数组，每步至少含 action）")
    try:
        retry_n = max(0, min(3, int(retries if retries is not None else 1)))
    except (TypeError, ValueError):
        retry_n = 1
    try:
        delay = max(0.0, min(10.0, float(retry_delay if retry_delay is not None else 0.5)))
    except (TypeError, ValueError):
        delay = 0.5
    limit = 40
    if len(steps) > limit:
        steps = steps[:limit]
        truncated = True
    else:
        truncated = False
    permissions.audit("rpa_flow", f"steps={len(steps)}", "RPA 状态机")

    log = []
    done = 0
    for i, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            return "错误：RPA 流程第 %d 步不是对象" % i
        ok = False
        detail = ""
        verify = ""
        last = ""
        for attempt in range(retry_n + 1):
            ok, detail, verify = _run_flow_step(step)
            # 失败时 verify 里才是真正的失败原因（动作本身可能已成功），必须带进日志。
            last = detail if ok or not verify else f"{detail}（{verify}）"
            if ok:
                break
            if attempt < retry_n:
                time.sleep(delay)
        act = str(step.get("action") or "?")
        if ok:
            done += 1
            line = f"{i}. {act} ✅ {detail[:220]}"
            if verify:
                line += f"（{verify}）"
            log.append(line)
            continue
        log.append(f"{i}. {act} ❌ {last[:300]}")
        if bool(stop_on_error):
            return (
                f"错误：RPA 流程第 {i} 步失败（已成功 {done}/{len(steps)} 步）\n"
                + "\n".join(log[-20:])
            )
    total = len(steps)
    text = f"RPA 流程完成 {done}/{total} 步（重试上限 {retry_n}）\n" + "\n".join(log[-30:])
    if truncated:
        text += "\n（步骤超过 40，仅执行前 40 步）"
    return text


__all__ = [
    "rpa_windows", "rpa_controls", "rpa_control", "rpa_uia",
    "rpa_verify", "rpa_flow",
]
