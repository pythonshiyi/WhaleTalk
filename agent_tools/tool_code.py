"""tool_code —— P0-1 批量拆分（工具域模块）：💻 编程与执行.

共享符号策略：permissions / security / shared / toolkit 为独立模块直接 import；
阈值常量/锁统一从 shared 导入（P1-3 下沉：见 shared.py「工具域阈值与锁」节）；
仅剩余辅助函数仍依赖主文件加载顺序契约（在 `from agent_tools import *` 前已定义）。
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import deepseek_client as _dc  # 可变注入配置动态访问（dc.X 注入后立即生效）
import permissions
from deepseek_client import (
    _atomic_write,
    _code_lookup_args,
    _kill_tree,
    _legacy_system_status,
    _mem_tokens,
    _plan_text,
    _subagent_write_code,
    _verify_build,
    get_active_client,
)
from shared import (  # D4: 参数校验辅助
    _SEARCH_SKIP_DIRS,
    RUN_MEM_POLL_SEC,
    RUN_PY_MAX_OUTPUT,
    RUN_PY_MEMORY_MB,
    RUN_PY_TIMEOUT,
    TOOL_RESULT_FAIL_PREFIXES,
    clamp_int,
    find_code_placeholder,
    format_process_result,
)
from toolkit import tool  # noqa: F401  # 装饰器 + 工具名 re-export


class MemoryLimitError(RuntimeError):
    """子进程内存超限（已被终止）。"""

    def __init__(self, limit_mb, seen_mb=None):
        super().__init__(f"内存超限 >{limit_mb}MB")
        self.limit_mb = limit_mb
        self.seen_mb = seen_mb


def _proc_tree_rss_mb(pid):
    """进程树常驻内存合计（MB）；psutil 缺失/进程已退出返回 None。"""
    try:
        import psutil
    except Exception:
        return None
    try:
        root = psutil.Process(pid)
        procs = [root] + root.children(recursive=True)
    except Exception:
        return None
    total = 0
    for x in procs:
        try:
            total += x.memory_info().rss
        except Exception:
            continue
    return total / (1024.0 * 1024.0)


def _decode_output(raw):
    """子进程字节输出多编码回退解码：UTF-8 → 系统首选编码 → GBK → latin-1。"""
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    import locale
    cands = ["utf-8"]
    try:
        pref = locale.getpreferredencoding(False)
        if pref:
            cands.append(pref)
    except Exception:
        pass
    cands += ["gbk", "latin-1"]
    for enc in cands:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def _run_capture(argv, timeout, max_output, cwd=None, shell=False, memory_mb=0):
    """A6: 公共进程执行辅助——spool 输出防刷屏 OOM、超时 kill 进程树、截断读取。

    返回 (returncode, output)。超时抛 TimeoutError(timeout)，调用方按需格式化。
    与旧内联实现的差异：统一 creationflags（Windows 不弹窗）、cwd 可传、错误一致。
    shell=True 时按系统 shell 执行整串命令（Windows=cmd /c，POSIX=/bin/sh -c），
    支持管道 |、重定向 > 等原生 shell 语法。
    memory_mb > 0 时启用内存看门狗（psutil 轮询进程树 RSS，超限杀树并抛
    MemoryLimitError）——防误伤兜底，不是沙箱。
    """
    import tempfile

    # 强制 Python 子进程以 UTF-8 输出（PYTHONIOENCODING）；但 cmd/ipconfig/winget 等
    # 系统程序仍按控制台代码页（中文=GBK）输出，故父进程以**字节**捕获后多编码回退解码，
    # 避免「按 UTF-8 硬解」把中文变成 U+FFFD。
    env = None
    try:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
    except Exception:
        env = None

    with tempfile.SpooledTemporaryFile(max_size=1 << 20, mode="w+b") as out:
        proc = subprocess.Popen(
            argv,
            stdout=out,
            stderr=subprocess.STDOUT,
            cwd=cwd,
            shell=shell,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        stop_watch = threading.Event()
        peak = {"mb": 0.0, "over": False}
        watch = None
        if memory_mb and memory_mb > 0:
            # 轮询间隔须为正：0/负会让 Event.wait(0) 立即返回 → 100% CPU 忙循环
            _poll = RUN_MEM_POLL_SEC if (RUN_MEM_POLL_SEC and RUN_MEM_POLL_SEC > 0) else 0.5
            def _watch():
                while not stop_watch.wait(_poll):
                    mb = _proc_tree_rss_mb(proc.pid)
                    if mb is None:
                        return
                    peak["mb"] = max(peak["mb"], mb)
                    if mb > memory_mb:
                        peak["over"] = True
                        _kill_tree(proc)
                        return
            watch = threading.Thread(target=_watch, name="run-mem-watch", daemon=True)
            watch.start()
        # timeout<=0 表示不限（用户可配 WHALETALK_RUN_PY_TIMEOUT=0）
        try:
            proc.wait(timeout=(timeout if timeout and timeout > 0 else None))
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            try:
                proc.wait(timeout=3)
            except Exception:
                pass
            raise TimeoutError(timeout) from None
        finally:
            stop_watch.set()
            if watch is not None:
                watch.join(timeout=2)
        # 被内存看门狗杀掉时进程正常"退出"（rc 非 0），在这里如实转成明确错误
        if peak["over"]:
            raise MemoryLimitError(memory_mb, round(peak["mb"]))
        out.seek(0)
        if max_output and max_output > 0:  # max_output<=0 表示不限输出
            raw = out.read(max_output)
            out.seek(0, os.SEEK_END)
            if out.tell() > max_output:
                data = _decode_output(raw) + "\n[输出已截断]"
            else:
                data = _decode_output(raw)
        else:
            data = _decode_output(out.read())
    return proc.returncode, data



@tool(
        {
            "type": "function",
            "function": {
                "name": "run_python",
                "description": "在 Python 子进程中执行代码（无隔离：可加载全部已安装第三方库、可访问网络、可调用系统能力）；需要新库时先调用 pip_install。同步执行默认超时 60s、输出默认上限 20000 字符、进程树内存默认上限 2048MB——**均可配置**（环境变量 WHALETALK_RUN_PY_TIMEOUT / WHALETALK_RUN_PY_MAX_OUTPUT / WHALETALK_RUN_PY_MEMORY_MB，设 0 = 不限）；超限即终止并如实报错。含 input() 会阻塞挂起（同步无交互）；长任务/大内存也可改用 start_process 后台。效率约定：仅用于真正需要执行代码/计算的场景；不要用它打印或读取源码（用 read_file 带行范围），不要写一次性补丁脚本（用 edit_file 直接改文件）。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "description": "完整可执行的 Python 代码（长度不设人为上限，一次写全）；用 print 输出结果；只打印必要结果，不要整段打印源码文件；可 import 任何已安装库；含 input() 会阻塞挂起（同步无交互），需交互请用 start_process"},
                    },
                    "required": ["code"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='执行 Python 代码',
    preactivate=(('代码', '编程', 'python', 'bug', '脚本', '函数'),),
)
def run_python(code):
    text = str(code or "")
    if not text.strip():
        return "错误：代码为空"
    # 写入临时文件执行：源码长度不设人为上限，并规避 Windows 命令行 ~32K 的隐性截断。
    tmp_dir = tempfile.mkdtemp(prefix="wt_runpy_")
    script = os.path.join(tmp_dir, "_wt_run.py")
    try:
        with open(script, "w", encoding="utf-8") as f:
            f.write(text)
        # 无限制模式：不隔离、不静态拦截——与直接运行 python <file> 等价
        argv = [sys.executable, script]
        try:
            rc, out_data = _run_capture(argv, RUN_PY_TIMEOUT, RUN_PY_MAX_OUTPUT,
                                        cwd=permissions.WORKSPACE_DIR or None,
                                        memory_mb=RUN_PY_MEMORY_MB)
        except MemoryLimitError as me:
            permissions.audit("run_python", "python <script>",
                              f"memory_limit {me.seen_mb}MB > {me.limit_mb}MB")
            return (
                f"错误：内存超限（峰值约 {me.seen_mb or '?'}MB，上限 {me.limit_mb}MB，进程树已终止）。"
                f"可调大 WHALETALK_RUN_PY_MEMORY_MB（设 0 = 不限），或改流式处理 / 用 start_process。"
            )
        except TimeoutError:
            return (
                f"错误：执行超时（超过同步上限 {RUN_PY_TIMEOUT}s，进程已终止）。"
                f"可调大 WHALETALK_RUN_PY_TIMEOUT（设 0 = 不限）；长任务也可用 start_process 后台"
                f"（list_processes 查进度 / stop_process 停止）。"
            )
        permissions.audit("run_python", "python <script>", f"{len(text)} 字符, rc={rc}")
        # 语义化报告（同 run_command）：非零退出不一律判"错误"，避免误导与污染失败记忆。
        return format_process_result(
            rc, out_data, kind="脚本",
            workspace=(permissions.WORKSPACE_DIR or None),
            timeout=RUN_PY_TIMEOUT)
    except Exception as e:
        return f"错误：{e}"
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@tool(
        {
            "type": "function",
            "function": {
                "name": "run_command",
                "description": "执行系统命令（完整 shell 语法：支持管道 |、重定向 >、变量展开等，Windows 走 cmd、其他平台走 sh）；默认不受限，若在权限页配置了「禁命令」（shell.blocklist）则命中即拒绝。**同步执行**，超时由配置决定（默认 120 秒，超时 kill 进程树）；预计超过 1 分钟的长任务（批量渲染/编译/下载/训练/服务）请改用 start_process 后台启动，不要在此同步干等。效率约定：查看/修改文件优先 read_file/edit_file，不要用 type/sed 拼接一次性补丁脚本。",
                "parameters": {
                    "type": "object",
                    "properties": {"command": {"type": "string", "description": "完整命令行，如 python hello.py 或 dir | findstr .py 或 echo a > out.txt"}},
                    "required": ["command"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='执行系统命令',
    preactivate=(('执行命令', '终端', '命令行', '运行命令', 'cmd'),),
)
def run_command(command):
    """执行系统命令（shell 模式：支持管道/重定向/变量展开）。

    默认自由：shell.blocklist 为空时零限制；用户显式配置的禁命令命中即拒绝
    （blocklist_enabled=False 一键全放行时跳过检查）。
    """
    cmd = str(command or "").strip()
    if not cmd:
        return "错误：命令为空"
    ok, reason, _ = permissions.check_shell(cmd)
    if not ok:
        permissions.audit("run_command", cmd[:200], f"denied: {reason[:120]}")
        return reason
    timeout = permissions.shell_timeout()
    try:
        try:
            # shell=True：Windows 走 cmd /c、POSIX 走 /bin/sh -c，原生支持 | > < 等语法
            rc, out_data = _run_capture(cmd, timeout, 20000,
                                        cwd=_dc.WORKING_DIR or permissions.WORKSPACE_DIR or None,
                                        shell=True)
        except TimeoutError:
            return (f"错误：命令超时（>{timeout} 秒，进程树已终止）。长任务请改用 start_process 后台启动，"
                    f"再用 list_processes 查进度 / stop_process 停止。")
        permissions.audit("run_command", cmd[:200], f"rc={rc}")
        # 语义化报告：非零退出不一定是"执行失败"（ruff/pytest/grep/diff 用非零表示
        # "发现问题"）；一律报"错误："既误导模型，又污染失败记忆。详见 shared.format_process_result。
        return format_process_result(
            rc, out_data, kind="命令",
            workspace=(_dc.WORKING_DIR or permissions.WORKSPACE_DIR or None),
            timeout=timeout)
    except Exception as e:
        return f"错误：{e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "run_lint",
                "description": "静态检查（ruff）：发现语法/风格/未定义变量/未用 import 等常见问题。写完 Python 代码后立即调用，错误尽早暴露成本更低",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "可选：目标目录（不填用工作目录）"},
                        "fix": {"type": "boolean", "description": "可选：是否自动修复（--fix）"},
                    },
                    "required": [],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='静态检查',
    preactivate=(('lint', '静态检查', '语法检查', '代码规范', 'ruff'),),
)
def run_lint(path=None, fix=False):
    """静态检查（ruff）：对目录跑 ruff，返回错误/警告摘要。

    写完 Python 代码后立即调用，快速发现语法/风格/未定义变量/未用 import 等低级错误，
    避免错误累积到测试/运行阶段才暴露。
    """
    import importlib.util
    import shutil
    import sys

    base = path or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or os.getcwd()
    ok, reason = permissions.check_filesystem(base, write=bool(fix))
    if not ok:
        return reason
    base = permissions.resolve(base) or base
    if not os.path.isdir(base):
        return f"错误：目录不存在：{base}"

    # ruff 常以用户级 Python 模块安装，Scripts 目录却不在 PATH（Windows 尤其常见）。
    # 只查 shutil.which 会误报「未安装」，让 verify_project 的静态检查永远失败；
    # 找不到可执行文件时退回 `python -m ruff`，模块也确实不存在才报缺失。
    ruff = shutil.which("ruff")
    if ruff:
        cmd = [ruff]
    else:
        try:
            if importlib.util.find_spec("ruff") is None:
                return "错误：本机未安装 ruff（可 pip install ruff 后重试）"
        except Exception:
            return "错误：本机未安装 ruff（可 pip install ruff 后重试）"
        cmd = [sys.executable, "-m", "ruff"]
    cmd.append("check")
    if fix:
        cmd.append("--fix")
    cmd.append(base)
    try:
        try:
            rc, out_data = _run_capture(cmd, 120, 12000, cwd=base)
        except TimeoutError:
            return "错误：ruff 检查超时（120 秒）"
        if rc == 0:
            return "无问题（ruff 检查通过）"
        return f"ruff 检查发现问题：\n{out_data}"
    except Exception as e:
        return f"错误：ruff 执行失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "run_tests",
                "description": "运行测试（pytest/unittest）并返回结果摘要。写完代码后自测一轮即可，失败再修，不必反复跑同一套",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "可选：测试文件或目录（留空自动扫描允许目录内的 test_*.py）"},
                        "framework": {"type": "string", "description": "可选：auto/pytest/unittest（默认 auto）"},
                    },
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='运行项目测试',
    preactivate=(('一键验证', '验证项目', '自测', '检查一下', '跑测试'), ('代码', '编程', 'python', 'bug', '脚本', '函数')),
)
def run_tests(path=None, framework="auto"):
    """在允许目录内运行测试（pytest/unittest），返回结果摘要。

    path：测试文件或目录（留空则扫描允许目录内 *_test.py / test_*.py）。
    """
    target = None
    if str(path or "").strip():
        target = permissions.resolve(path)
        if not target or not os.path.exists(target):
            return f"错误：路径不存在：{path}"
        ok, reason = permissions.check_filesystem(target, write=False)
        if not ok:
            return reason
    import glob as _glob

    if target is None:
        base = permissions.WORKSPACE_DIR
        if not base:
            return "错误：未配置工作目录"
        found = _glob.glob(os.path.join(base, "**", "test_*.py"), recursive=True)[:20] + \
                _glob.glob(os.path.join(base, "**", "*_test.py"), recursive=True)[:20]
        if not found:
            return "错误：允许目录内未找到测试文件（test_*.py / *_test.py）"
        # 交给测试框架递归发现整个目录（旧实现只取 found[0] → 只跑第一个文件，假通过）
        target = base
    fw = str(framework or "auto").lower()
    if fw == "unittest":
        if target and os.path.isfile(target):
            cmd = [sys.executable, "-m", "unittest", "-v", str(target)]
        else:
            cmd = [sys.executable, "-m", "unittest", "discover", "-v", "-s", str(target)]
    elif fw == "pytest":
        cmd = [sys.executable, "-m", "pytest", "-q"] + ([str(target)] if target else [])
    else:  # auto：优先 pytest（函数测试与 unittest 类都能跑）；pytest 缺失时回退 unittest discover
        try:
            import pytest  # noqa: F401
            _has_pytest = True
        except ImportError:
            _has_pytest = False
        if _has_pytest:
            cmd = [sys.executable, "-m", "pytest", "-q"] + ([str(target)] if target else [])
        elif target and os.path.isfile(target):
            cmd = [sys.executable, "-m", "unittest", "-v", str(target)]
        else:
            cmd = [sys.executable, "-m", "unittest", "discover", "-v", "-s", str(target)]
    try:
        # A6: 统一走 _run_capture（spool 限流防 OOM、超时 kill 进程树、截断读取）
        rc, out_data = _run_capture(
            cmd, 180, 12000,
            cwd=os.path.dirname(target) if os.path.isfile(target) else target,
        )
        if rc not in (0, None):
            return f"错误：测试未通过（退出码 {rc}）\n{out_data}"
        return f"退出码 {rc}\n{out_data}"
    except TimeoutError:
        return "错误：测试执行超时（180 秒）"
    except Exception as e:
        return f"错误：运行测试失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "verify_project",
                "description": "一键验证：静态检查(ruff)→测试(pytest)→前端构建(npm run build)。项目开发完成后调用，按检测到的产物类型跑完并汇总",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "可选：项目目录（不填用工作目录）"},
                    },
                    "required": [],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='一键验证',
    preactivate=(('一键验证', '验证项目', '自测', '检查一下', '跑测试'),),
)
def verify_project(path=None):
    """一键验证：静态检查（ruff）→ 测试（pytest）→ 前端构建（npm run build）。

    项目开发完成后调用，按检测到的产物类型依次跑完验证步骤并汇总结果，
    作为「写完代码自测」的收尾闭环。
    """
    import glob as _glob

    base = path or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or os.getcwd()
    ok, reason = permissions.check_filesystem(base, write=False)
    if not ok:
        return reason
    base = permissions.resolve(base) or base
    if not os.path.isdir(base):
        return f"错误：目录不存在：{base}"

    lines = [f"一键验证：{base}", ""]
    steps = 0
    failed = []

    if _glob.glob(os.path.join(base, "**", "*.py"), recursive=True):
        steps += 1
        lint_out = run_lint(base)
        if lint_out.startswith("错误") or "发现问题" in lint_out:
            failed.append("静态检查")
        lines.append(f"[{steps}] 静态检查（ruff）：")
        lines.append("  " + lint_out.replace("\n", "\n  "))
        lines.append("")

    tests = _glob.glob(os.path.join(base, "**", "test_*.py"), recursive=True) + \
            _glob.glob(os.path.join(base, "**", "*_test.py"), recursive=True)
    if tests:
        steps += 1
        tests_out = run_tests(base)
        if tests_out.startswith("错误"):
            failed.append("测试")
        lines.append(f"[{steps}] 测试（pytest）：")
        lines.append("  " + tests_out.replace("\n", "\n  "))
        lines.append("")

    if os.path.isfile(os.path.join(base, "package.json")):
        steps += 1
        build_out = _verify_build(base)
        if build_out.startswith("错误"):
            failed.append("前端构建")
        lines.append(f"[{steps}] 前端构建（npm run build）：")
        lines.append("  " + build_out.replace("\n", "\n  "))
        lines.append("")

    if steps == 0:
        return "未发现可验证产物（无 .py 文件、无测试文件、无 package.json）"
    if failed:
        lines.append(f"错误：一键验证未通过（失败步骤：{'、'.join(failed)}），请修复后重试")
        return "\n".join(lines)
    lines.append(f"验证完成：共 {steps} 步，全部通过")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "project_scaffold",
                "description": "生成标准项目脚手架：python(后端)/react(前端)/fullstack(全栈)，创建目录结构+基础文件。从零开发项目时先调它，无需手动搭结构",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_type": {"type": "string", "description": "类型：python / react / fullstack"},
                        "name": {"type": "string", "description": "可选：项目名（默认 my_project）"},
                        "path": {"type": "string", "description": "可选：父目录（不填用工作目录）"},
                    },
                    "required": ["project_type"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='项目脚手架',
    preactivate=(('脚手架', '建项目', '初始化项目', '项目模板', '搭项目', '新项目'),),
)
def project_scaffold(project_type, name=None, path=None):
    """生成标准项目脚手架（目录结构 + 基础文件）。

    project_type: python（后端）/ react（前端）/ fullstack（全栈）。
    生成后 AI 直接在此基础上开发，无需从零搭结构。
    """
    ptype = str(project_type or "").strip().lower()
    if ptype not in ("python", "react", "fullstack"):
        return "错误：project_type 仅支持 python / react / fullstack"

    base = path or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or os.getcwd()
    ok, reason = permissions.check_filesystem(base, write=True)
    if not ok:
        return reason
    base = permissions.resolve(base) or base

    name = (name or "my_project").strip()
    # S5 防路径穿越：name 是目录名，含分隔符/.. /盘符 可把脚手架生成到 base 之外
    # （Windows `C:xxx` 在跨盘时会让 os.path.join 直接返回绝对路径）
    if (not name or name in (".", "..") or ":" in name
            or any(c in name for c in "/\\")
            or ".." in name.split("/") or ".." in name.split("\\")):
        return "错误：非法项目名（不允许路径分隔符、盘符或 ..）：%s" % name[:80]
    proj_dir = os.path.join(base, name)
    # 边界断言：归一化后必须仍在 base 之下（双保险）
    try:
        _real_base = os.path.realpath(base)
        _real_proj = os.path.realpath(proj_dir)
        if os.path.commonpath([_real_proj, _real_base]) != _real_base:
            return "错误：非法项目名（越出目标目录）：%s" % name[:80]
        proj_dir = _real_proj
    except (ValueError, OSError):
        return "错误：项目路径无效"
    created = []

    def write(rel, content):
        p = os.path.join(proj_dir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        created.append(rel)

    if ptype in ("python", "fullstack"):
        root = "" if ptype == "python" else "backend"
        write(os.path.join(root, "main.py"),
              "def main():\n    print(\"Hello from __NAME__\")\n\n\nif __name__ == \"__main__\":\n    main()\n")
        write(os.path.join(root, "requirements.txt"), "# 依赖列表，每行一个包名\n")
        write(os.path.join(root, "README.md"),
              "# __NAME__\n\n## 运行\n```\npython main.py\n```\n\n## 测试\n```\npytest tests/\n```\n")
        write(os.path.join(root, "tests", "test_main.py"),
              "def test_main():\n    from main import main\n    assert callable(main)\n")

    if ptype in ("react", "fullstack"):
        root = "" if ptype == "react" else "frontend"
        write(os.path.join(root, "package.json"),
              '{\n  "name": "__NAME__",\n  "version": "0.1.0",\n  "type": "module",\n'
              '  "scripts": {"dev": "vite", "build": "vite build", "preview": "vite preview"},\n'
              '  "dependencies": {"react": "^18.3.1", "react-dom": "^18.3.1"},\n'
              '  "devDependencies": {"@vitejs/plugin-react": "^4.3.4", "vite": "^6.0.0"}\n}\n')
        write(os.path.join(root, "index.html"),
              '<!doctype html>\n<html>\n  <head>\n    <meta charset="UTF-8" />\n    <title>__NAME__</title>\n'
              '  </head>\n  <body>\n    <div id="root"></div>\n    <script type="module" src="/src/main.jsx"></script>\n'
              '  </body>\n</html>\n')
        write(os.path.join(root, "vite.config.js"),
              "import { defineConfig } from 'vite'\nimport react from '@vitejs/plugin-react'\n\n"
              "export default defineConfig({ plugins: [react()] })\n")
        write(os.path.join(root, "src", "main.jsx"),
              "import React from 'react'\nimport ReactDOM from 'react-dom/client'\nimport App from './App.jsx'\n"
              "import './styles.css'\n\nReactDOM.createRoot(document.getElementById('root')).render(\n"
              "  <React.StrictMode><App /></React.StrictMode>\n)\n")
        write(os.path.join(root, "src", "App.jsx"),
              "import React from 'react'\n\nexport default function App() {\n"
              "  return <div className=\"app\"><h1>__NAME__</h1></div>\n}\n")
        write(os.path.join(root, "src", "styles.css"),
              "body { margin: 0; font-family: system-ui, sans-serif; }\n.app { padding: 2rem; }\n")

    for rel in created:
        p = os.path.join(proj_dir, rel)
        with open(p, encoding="utf-8") as f:
            s = f.read()
        with open(p, "w", encoding="utf-8") as f:
            f.write(s.replace("__NAME__", name))

    return f"已生成 {ptype} 脚手架：{proj_dir}\n" + "\n".join(f"  {r}" for r in created)


_REQ_LINE = re.compile(r"^\s*(?:\(?\d+[\.\)、）]|[-*]\s+)\s*(.+?)\s*$")


def _coverage_tokens(text):
    """抽取覆盖比对用 token：英文/数字词 + 中文整段与 bigram（不依赖分词库）。"""
    s = str(text or "").lower()
    toks = set(re.findall(r"[a-z0-9][a-z0-9._%-]{1,}", s))
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", s):
        toks.add(seg)
        if len(seg) > 2:
            for i in range(len(seg) - 1):
                toks.add(seg[i:i + 2])
    return toks


def _numbered_requirements(text):
    """从目标文本提取编号条款：1. / 1) / 1、/ - 开头的行。"""
    reqs = []
    for line in str(text or "").splitlines():
        m = _REQ_LINE.match(line.strip())
        if not m:
            continue
        body = m.group(1).strip()
        if len(body) >= 2:
            reqs.append((len(reqs) + 1, body[:200]))
    return reqs


def _requirement_coverage(goal, steps, reqs=None):
    """需求条款全覆盖校验：逐条映射到最相近步骤，未映射的明确列出。"""
    reqs = _numbered_requirements(goal) if reqs is None else reqs
    if not reqs:
        return ["覆盖校验：未在目标文本中检测到编号需求条款"], [], {}
    step_tokens = [_coverage_tokens(s) for s in steps]
    mapping = {}
    lines = [f"覆盖校验：目标含 {len(reqs)} 条编号需求"]
    uncovered = []
    for rid, body in reqs:
        rt = _coverage_tokens(body)
        best, best_score = 0, 0
        for i, st in enumerate(step_tokens, 1):
            score = len(rt & st)
            if score > best_score:
                best, best_score = i, score
        if best and best_score > 0:
            mapping[str(rid)] = best
            lines.append(f"  {rid}. → 步骤 {best}（{str(steps[best - 1])[:40]}）")
        else:
            uncovered.append((rid, body))
            lines.append(f"  {rid}. → ⚠ 未映射（{body[:60]}）")
    if uncovered:
        lines.append(
            f"⚠ 有 {len(uncovered)} 条需求未映射到任何步骤，请补充步骤或明确标注「不覆盖」："
        )
        for rid, body in uncovered[:20]:
            lines.append(f"  - {rid}. {body[:80]}")
    return lines, uncovered, mapping


def _quote_missing_hint(text):
    """检测「报价」缺数量/型号/价格字段的歧义，提示按框架交付或先确认。"""
    g = str(text or "")
    if "报价" not in g:
        return ""
    missing = [k for k in ("数量", "型号", "单价", "价格") if k not in g]
    if len(missing) >= 2:
        return (
            "⚠ 检测到「报价」但缺少 " + "/".join(missing[:4]) +
            "：请明确是按框架交付（价格栏留空/标待需方确认），还是先向用户确认参数，不要自行编造估价。"
        )
    return ""


@tool(
        {
            "type": "function",
            "function": {
                "name": "dev_plan",
                "description": "开发计划持久化：长项目分步执行、断点恢复。init 初始化计划 / show 查看进度 / step_done 标记完成 / clear 清除",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "init/show/step_done/clear"},
                        "title": {"type": "string", "description": "init 时：计划标题"},
                        "goal": {"type": "string", "description": "init 时：目标说明"},
                        "steps": {"type": "array", "items": {"type": "string"}, "description": "init 时：步骤列表"},
                        "step_index": {"type": "integer", "description": "step_done 时：步骤编号（从 0 开始）"},
                        "path": {"type": "string", "description": "可选：项目目录（不填用工作目录）"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='开发计划',
    preactivate=(('脚手架', '建项目', '初始化项目', '项目模板', '搭项目', '新项目'), ('开发计划', '分步', '任务进度', '断点', '做到哪一步')),
)
def dev_plan(action, title=None, goal=None, steps=None, step_index=None, path=None):
    """开发计划持久化：长项目分步执行、断点恢复，避免迷路/重复劳动。

    action:
      init       初始化计划（title + goal + steps，steps 为字符串数组）
      show       查看当前计划与进度
      step_done  标记某步完成（step_index，从 0 开始）
      clear      清除计划

    计划存于项目目录 .whaletalk_plan.json，跨轮次持久。
    """
    import json
    from datetime import datetime

    base = path or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or os.getcwd()
    ok, reason = permissions.check_filesystem(base, write=(action in ("init", "step_done", "clear")))
    if not ok:
        return reason
    base = permissions.resolve(base) or base
    plan_path = os.path.join(base, ".whaletalk_plan.json")
    act = (action or "").strip().lower()

    def _write_plan(plan):
        """原子写计划（自动建父目录）。

        此前用裸 open(...,'w')：当 base 目录不存在时抛 FileNotFoundError，
        整个工具以「工具执行失败: [Errno 2] …」硬崩（真实失败记录见 failures.json）。
        改用 _dc._atomic_write（内部 os.makedirs(dirname, exist_ok=True)）后，
        目录缺失自动补建，与 write_file 的健壮性一致。
        """
        return _dc._atomic_write(plan_path, json.dumps(plan, ensure_ascii=False, indent=2))

    def load():
        try:
            with open(plan_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    if act == "init":
        if not title or not steps:
            return "错误：init 需要 title 和 steps（步骤列表）"
        step_list = steps if isinstance(steps, list) else [s.strip() for s in str(steps).split("\n") if s.strip()]
        plan = {
            "title": str(title).strip(),
            "goal": str(goal or "").strip(),
            "steps": [{"desc": str(s).strip(), "done": False} for s in step_list],
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        goal_text = str(goal or "")
        reqs = _numbered_requirements(goal_text)
        cov_lines, uncovered, mapping = _requirement_coverage(
            goal_text, [s["desc"] for s in plan["steps"]], reqs=reqs
        )
        plan["requirement_coverage"] = {
            "total": len(reqs),
            "mapped": mapping,
            "uncovered": [{"id": rid, "text": body} for rid, body in uncovered],
            "lines": cov_lines,
        }
        try:
            _write_plan(plan)
        except Exception as e:
            return f"错误：无法写入开发计划到 {plan_path}：{e}"
        out = f"已初始化开发计划「{plan['title']}」（{len(plan['steps'])} 步）\n" + _plan_text(plan)
        out += "\n" + "\n".join(cov_lines)
        hint = _quote_missing_hint(goal_text)
        if hint:
            out += "\n" + hint
        return out

    if act == "show":
        plan = load()
        if not plan:
            return "无进行中的开发计划（用 dev_plan init 初始化）"
        out = _plan_text(plan)
        cov = plan.get("requirement_coverage") or {}
        if cov.get("lines"):
            out += "\n" + "\n".join(cov.get("lines") or [])
        hint = _quote_missing_hint(plan.get("goal"))
        if hint:
            out += "\n" + hint
        return out

    if act == "step_done":
        plan = load()
        if not plan:
            return "无进行中的开发计划"
        try:
            idx = int(step_index)
        except (TypeError, ValueError):
            return "错误：step_index 需为步骤编号（从 0 开始）"
        if idx < 0 or idx >= len(plan["steps"]):
            return f"错误：step_index 越界（0~{len(plan['steps']) - 1}）"
        plan["steps"][idx]["done"] = True
        plan["updated_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            _write_plan(plan)
        except Exception as e:
            return f"错误：无法写入开发计划到 {plan_path}：{e}"
        return _plan_text(plan)

    if act == "clear":
        if os.path.exists(plan_path):
            os.remove(plan_path)
        return "已清除开发计划"

    return "错误：未知 action，可用 init/show/step_done/clear"


@tool(
        {
            "type": "function",
            "function": {
                "name": "get_status",
                "description": "全局态势总览：一次掌握系统、用量、运行任务、健康、待办、当前项目。默认返回核心摘要；需细节用 section 钻取（recent/processes/checkpoint 等）。涉全局/进度/状态/多任务时优先调用",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "section": {"type": "string", "description": "可选：钻取的详情区块（recent/processes/schedules/checkpoint/health），不填返回核心摘要"},
                    },
                    "required": [],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='全局态势总览',
    preactivate=(('全局', '概况', '整体情况', '运行情况', '什么情况', '进展', '状态', '工作台'),),
)
def get_status(section=None):
    """全局态势总览（单一事实源 build_situation）：默认核心摘要，section 取详情。

    由 api_server 注入 BUILD_SITUATION 函数；未接线（如测试/降级）时回退到资源自检。
    """
    if _dc.BUILD_SITUATION is not None:
        try:
            return _dc.BUILD_SITUATION(section)
        except Exception as e:
            return f"态势快照获取失败：{e}"
    return _legacy_system_status()


@tool(
        {
            "type": "function",
            "function": {
                "name": "project_map",
                "description": "生成项目结构地图：文件树 + Python 符号表（函数/类+行号）+ import 依赖图。开发多文件项目前先调它掌握全貌，避免逐文件读全文、漏改跨文件依赖",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "可选：项目目录（不填用工作目录）"},
                        "max_files": {"type": "integer", "description": "可选：文件树/符号表扫描上限（默认 150）"},
                    },
                    "required": [],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='项目结构地图',
    preactivate=(('依赖图', '符号表', '项目结构', '代码地图', '函数定义', '调用关系', '引用'),),
)
def project_map(path=None, max_files=150):
    """生成项目结构地图：文件树 + Python 符号表（函数/类+行号）+ import 依赖图。

    让 AI 无需逐文件读全文即可掌握多文件项目的结构，避免跨文件漏改。
    """
    import ast

    base = path or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or os.getcwd()
    ok, reason = permissions.check_filesystem(base, write=False)
    if not ok:
        return reason
    base = permissions.resolve(base) or base
    if not os.path.isdir(base):
        return f"错误：目录不存在：{base}"

    py_files = []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build")]
        for fn in files:
            if fn.endswith(".py"):
                py_files.append(os.path.join(root, fn))
        if len(py_files) >= max_files:
            break
    py_files = py_files[:max_files]

    lines = [f"项目地图：{base}", f"Python 文件数：{len(py_files)}", "", "[文件树]"]
    for p in py_files:
        lines.append(f"  {os.path.relpath(p, base)}")

    symbols = {}
    imports = {}
    for p in py_files:
        rel = os.path.relpath(p, base)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                tree = ast.parse(f.read())
        except Exception:
            continue
        syms, deps = [], []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                syms.append(f"def {node.name} (L{node.lineno})")
            elif isinstance(node, ast.ClassDef):
                syms.append(f"class {node.name} (L{node.lineno})")
            elif isinstance(node, ast.Import):
                deps.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                deps.append("." * node.level + (node.module or ""))
        if syms:
            symbols[rel] = syms
        if deps:
            imports[rel] = deps

    if symbols:
        lines += ["", "[符号表]"]
        for rel, syms in symbols.items():
            lines.append(f"  {rel}:")
            for s in syms:
                lines.append(f"    - {s}")
    if imports:
        lines += ["", "[依赖图]"]
        for rel, deps in imports.items():
            lines.append(f"  {rel} -> {', '.join(deps[:10])}")
    if not symbols and not imports:
        lines += ["", "（未发现 Python 符号或 import）"]
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "find_symbol",
                "description": "定位 Python 符号（函数/类）的定义与引用位置（文件:行号）。改某个函数前先定位它的所有引用，避免漏改",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "符号名（函数名或类名）"},
                        "path": {"type": "string", "description": "可选：项目目录（不填用工作目录）"},
                        "max_files": {"type": "integer", "description": "可选：扫描文件数上限（默认 150）"},
                    },
                    "required": ["name"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='符号定位',
    preactivate=(('依赖图', '符号表', '项目结构', '代码地图', '函数定义', '调用关系', '引用'),),
)
def find_symbol(name, path=None, max_files=150):
    """定位符号（函数/类）的定义与引用位置（Python ast）。

    返回「定义（文件:行号 def/class ...）」与「引用（文件:行号）」，供精确修改前定位。
    """
    import ast

    name = (name or "").strip()
    if not name:
        return "错误：缺少符号名（函数/类名）"
    base = path or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or os.getcwd()
    ok, reason = permissions.check_filesystem(base, write=False)
    if not ok:
        return reason
    base = permissions.resolve(base) or base
    if not os.path.isdir(base):
        return f"错误：目录不存在：{base}"

    def scan_one(b):
        """在目录 b 下 AST 扫描 name 的定义/引用，返回 (defs, refs)。"""
        d_local, r_local = [], []
        n_files = 0
        for root, dirs, files in os.walk(b):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build", ".workbuddy")]
            for fn in files:
                if not fn.endswith(".py"):
                    continue
                if n_files >= max_files:
                    break
                n_files += 1
                p = os.path.join(root, fn)
                rel = os.path.relpath(p, b)
                try:
                    with open(p, encoding="utf-8", errors="replace") as f:
                        tree = ast.parse(f.read())
                except Exception:
                    continue
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                        d_local.append(f"{rel}:{node.lineno}  def {node.name}(...)")
                    elif isinstance(node, ast.ClassDef) and node.name == name:
                        d_local.append(f"{rel}:{node.lineno}  class {node.name}")
                    elif isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load) or isinstance(node, ast.Attribute) and node.attr == name:
                        r_local.append(f"{rel}:{node.lineno}")
                    elif isinstance(node, ast.ImportFrom):
                        for a in node.names:
                            if a.name == name:
                                r_local.append(f"{rel}:{node.lineno}")
            if n_files >= max_files:
                break
        return d_local, r_local

    defs, refs = scan_one(base)

    # P2 兜底：未显式给 path 时，若工作区/默认目录未命中定义，再补扫 WhaleTalk 源码目录，
    # 以便定位鲸语自身工具函数（get_status/run_python 等定义在 agent_tools/ 域模块）。
    if not defs and not path:
        try:
            _src_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # …/WhaleTalk
            if os.path.isdir(_src_dir) and os.path.abspath(_src_dir) != os.path.abspath(base):
                d2, r2 = scan_one(_src_dir)
                defs = d2
                refs = r2 + refs
        except Exception:
            pass

    lines = [f"符号「{name}」定位结果：", f"  定义（{len(defs)}）："]
    lines += [f"    - {d}" for d in defs[:20]] or ["    - （未找到定义）"]
    lines.append(f"  引用（{len(refs)}）：")
    lines += [f"    - {r}" for r in refs[:30]] or ["    - （未找到引用）"]
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "code_lookup",
                "description": "代码结构定位（AST 只读）：定位 Python 符号的函数/类定义、调用点与导入来源，返回文件行号与摘要。改代码前先查定义与调用点，避免改 A 炸 B",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "要扫描的目录或 .py 文件绝对路径"},
                        "symbol": {"type": "string", "description": "要定位的符号名（函数/类名，import 时可为模块名或别名）"},
                        "kind": {"type": "string", "description": "def=函数定义（默认）/ class=类定义 / call=调用点 / import=导入来源"},
                        "max_results": {"type": "integer", "description": "最多返回条数，默认 20"},
                    },
                    "required": ["path", "symbol"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='代码结构定位（函数/类定义、调用点、导入来源）',
    preactivate=(('在哪定义', '定义在哪', '谁在调用', '调用点', '引用关系', '代码结构', '符号定位', '看下源码'),),
)
def code_lookup(path, symbol, kind="def", max_results=20):
    """代码结构定位（AST 级，只读）：在允许目录内解析 Python 文件，
    返回符号的定义/类/调用点/导入位置，一行一条「文件:行号 摘要」。

    kind：
      def     → 函数/方法定义（含参数摘要）
      class   → 类定义（含基类）
      call    → 函数调用点（含实参个数）
      import  → 导入来源（模块/别名）
    """
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not os.path.exists(p):
        return f"错误：路径不存在：{p}"
    sym = str(symbol or "").strip()
    if not sym:
        return "错误：symbol 不能为空"
    k = str(kind or "def").strip().lower()
    if k not in ("def", "class", "call", "import"):
        return "错误：kind 仅支持 def/class/call/import"
    try:
        limit = clamp_int(max_results, 20, lo=1, hi=200)
    except (TypeError, ValueError):
        limit = 20
    import ast as _ast

    files = []
    if os.path.isfile(p) and p.lower().endswith(".py"):
        files = [p]
    else:
        scanned = 0
        for root, dirs, fns in os.walk(p):
            dirs[:] = [d for d in dirs if d not in _SEARCH_SKIP_DIRS]
            for fn in fns:
                if scanned >= 2000:
                    break
                if fn.endswith(".py"):
                    files.append(os.path.join(root, fn))
                scanned += 1
            if scanned >= 2000:
                break
    hits = []
    for full in files:
        if len(hits) >= limit:
            break
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                src = fh.read()
        except Exception:
            continue
        try:
            tree = _ast.parse(src)
        except SyntaxError:
            continue
        rel = os.path.relpath(full, p) if os.path.isdir(p) else os.path.basename(full)
        for node in _ast.walk(tree):
            if len(hits) >= limit:
                break
            line = getattr(node, "lineno", 0)
            if k == "def" and isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)) and node.name == sym:
                hits.append(f"{rel}:{line}  def {sym}({_code_lookup_args(node)})")
            elif k == "class" and isinstance(node, _ast.ClassDef) and node.name == sym:
                bases = ", ".join(_ast.unparse(b) for b in node.bases[:3]) if node.bases else ""
                hits.append(f"{rel}:{line}  class {sym}({bases})" if bases else f"{rel}:{line}  class {sym}")
            elif k == "call" and isinstance(node, _ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, _ast.Name) else (fn.attr if isinstance(fn, _ast.Attribute) else None)
                if name == sym:
                    n_args = len(node.args) + len(node.keywords)
                    hits.append(f"{rel}:{line}  call {sym}({n_args} 个实参)")
            elif k == "import" and isinstance(node, (_ast.Import, _ast.ImportFrom)):
                for alias in node.names:
                    if alias.name == sym or alias.asname == sym:
                        hits.append(f"{rel}:{line}  import {alias.name}" + (f" as {alias.asname}" if alias.asname else ""))
    if not hits:
        return f"未找到符号「{sym}」（kind={k}，已扫描 {len(files)} 个 .py 文件）"
    note = f"\n[已限制显示前 {limit} 条]" if len(hits) >= limit else ""
    return f"符号「{sym}」（{k}）共 {len(hits)} 处：\n" + "\n".join(hits) + note


@tool(
        {
            "type": "function",
            "function": {
                "name": "write_code_project",
                "description": "创建多文件代码工程（批量写文件，自动建目录，需 write 权限；单文件 ≤50MB、单次 ≤50 文件，无需担心内容字符上限）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_dir": {"type": "string", "description": "工程根目录绝对路径（须在允许目录内）"},
                        "files": {
                            "type": "array",
                            "description": "文件列表",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "path": {"type": "string", "description": "相对工程根目录的路径，如 src/main.py"},
                                    "content": {"type": "string", "description": "文件内容"},
                                },
                                "required": ["path", "content"],
                            },
                        },
                    },
                    "required": ["project_dir", "files"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='创建完整代码项目',
    preactivate=(('写', '保存', '创建', '生成'),),
)
def write_code_project(project_dir, files):
    """创建多文件代码工程：批量写文件（逐文件原子写 + 越界防护）。"""
    ok, reason = permissions.check_filesystem(project_dir, write=True)
    if not ok:
        return reason
    if not isinstance(files, list) or not files:
        return '错误：files 必须是非空数组 [{"path": "...", "content": "..."}]'
    if len(files) > 50:
        return "错误：文件数超过 50 上限"
    base = permissions.resolve(project_dir)
    # 省略占位预检：先在写盘前统一拦截，避免留下半成品工程
    _phs = []
    for f in files[:50]:
        if not isinstance(f, dict):
            continue
        rel = str(f.get("path") or "").strip().replace("\\", "/")
        hit = find_code_placeholder(rel, f.get("content") or "")
        if hit:
            _phs.append(f"{rel or '?'}：命中「{hit}」")
    if _phs:
        return (
            "错误：检测到省略占位，write_code_project 要求给出完整内容（禁止 .../省略/其余不变）：\n"
            + "\n".join("· " + x for x in _phs)
            + "\n请补全后重写，或用 edit_file 做局部修改。"
        )
    created = []
    failed = []
    total = 0
    for f in files[:50]:
        if not isinstance(f, dict):
            failed.append(("?", "元素必须是对象"))
            continue
        rel = str(f.get("path") or "").strip().replace("\\", "/")
        content = f.get("content") or ""
        if not rel or rel in (".", "..") or ".." in rel.split("/"):
            failed.append((rel or "?", "非法相对路径"))
            continue
        # 与 write_file 同规则：按 UTF-8 字节校验（中文 3 字节/字；上限<=0 = 不限）
        _mws = permissions.max_write_size()
        if _mws and _mws > 0 and len(str(content).encode("utf-8", "ignore")) > _mws:
            failed.append((rel, "内容超过大小限制"))
            continue
        full = os.path.normpath(os.path.join(base, rel))
        if full != base and not full.startswith(base.rstrip("\\/") + os.sep):
            failed.append((rel, "路径越界"))
            continue
        try:
            os.makedirs(os.path.dirname(full) or base, exist_ok=True)
            _atomic_write(full, content)
            if not os.path.exists(full):
                failed.append((rel, "写入后核验失败"))
                continue
            created.append(rel)
            total += len(content)
        except Exception as e:
            failed.append((rel, str(e)))
    if not created:
        return "错误：全部文件写入失败：" + "；".join(f"{r}({why})" for r, why in failed)
    permissions.audit("write_code_project", base, f"{len(created)} 个文件")
    lines = [f"已创建代码工程 {base}（{len(created)} 个文件，均核验存在）", "文件清单："]
    lines += ["· " + c for c in created]
    if failed:
        lines.append(f"⚠ 失败 {len(failed)} 个：")
        lines += ["· " + r + "：" + why for r, why in failed]
    lines.append(f"共 {len(created)} 个文件，{total} 字符")
    return "\n".join(lines)


_EVAL_LIMITED_HINTS = (
    ("aspose", "aspose-* 为商业评估版：会截断读取内容（约 3600 字）并加水印，不能作为文档解析依赖。"
               "Word 请用 python-docx/olefile，PDF 用 PyMuPDF，Excel 用 openpyxl。"),
    ("spire", "Spire.* 免费版有页数/段落限制与评估水印，请改用 python-docx/olefile/PyMuPDF/openpyxl。"),
)


def _eval_limited_warning(base):
    for prefix, msg in _EVAL_LIMITED_HINTS:
        if base.startswith(prefix):
            return f"\n⚠ 评估版限制警告：{msg}"
    return ""


@tool(
        {
            "type": "function",
            "function": {
                "name": "pip_install",
                "description": "安装 Python 库，安装后即可在 run_python 中使用；已装常用库：python-docx/olefile/openpyxl/PyMuPDF 等。文档解析勿装 aspose-*（商业评估版会截断正文约 3600 字并加水印）",
                "parameters": {
                    "type": "object",
                    "properties": {"package": {"type": "string", "description": "要安装的包名（如 pandas / requests，是否需用户确认由权限配置决定）"}},
                    "required": ["package"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='安装 Python 包',
    preactivate=(('安装库', 'pip安装', '装个包', '缺库', '装依赖'),),
)

def pip_install(package):
    """安装 Python 库到当前环境（安装后 run_python 直接可用）。
    """
    pkg = str(package or "").strip()
    if not pkg:
        return "错误：请提供要安装的包名"
    # S4 防选项注入：包名以 - 开头（如 -r url / --index-url）会把 pip 的
    # 选项带进来，可被利用从任意源拉取依赖；包名只允许合法字符（字母/数字/
    # _-.[] 与版本比较符），拒绝空白分隔的选项拼接
    if pkg.startswith("-") or not re.match(r"^[A-Za-z0-9_.\-\[\]=<>!~]+(?:[,\s][A-Za-z0-9_.\-\[\]=<>!~]+)*$", pkg):
        return "错误：非法的包名（不允许以 - 开头或含特殊字符）：%s" % pkg[:80]
    base = re.split(r"[<>=!~]", pkg)[0].strip().lower()
    if _dc.PIP_ALLOWLIST is not None and base not in _dc.PIP_ALLOWLIST:
        return f"权限拒绝：仅允许安装白名单库：{_dc.PIP_ALLOWLIST}"
    warn = _eval_limited_warning(base)
    try:
        # A6: 统一走 _run_capture（spool 限流防 OOM、超时 kill、截断读取）
        rc, out_data = _run_capture(
            [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", pkg],
            300, 20000,
        )
        if rc == 0:
            return f"已安装 {pkg}，run_python 可直接 import 使用。{warn}"
        return f"安装失败：{out_data[-800:]}{warn}"
    except TimeoutError:
        return "错误：安装超时（300 秒）"
    except Exception as e:
        return f"错误：{e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "subagent_run",
                "description": "并行子代理：把大任务拆给多个并发子代理。mode=text 汇总结论（并行调研/方案对比）；mode=code 各子代理编写代码模块并落盘（并行开发多模块）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "tasks": {"type": "array", "items": {"type": "string"}, "description": "子任务列表（字符串数组，最多 8 个）"},
                        "parallel": {"type": "integer", "description": "可选：并行数 1-4（默认 2）"},
                        "context": {"type": "string", "description": "可选：共享背景上下文（注入每个子代理）"},
                        "mode": {"type": "string", "description": "可选：text（结论）/ code（代码落盘），默认 text"},
                        "output_dir": {"type": "string", "description": "code 模式：代码落盘目录（默认工作目录）"},
                    },
                    "required": ["tasks"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='派发子智能体并行处理',
    preactivate=(('子代理', '并行处理', '子智能体', '分头做'),),
)
def subagent_run(tasks, parallel=2, context="", mode="text", output_dir=None):
    """并行子代理：把大任务拆给多个并发 LLM 子代理。

    mode:
      text（默认）：子代理输出结论，汇总返回（适合并行调研/多方案对比/多文件并行处理）
      code：子代理各自编写代码模块，输出「@@FILE: 路径 + 代码块」，主代理解析后落盘
            （适合并行开发多个模块；output_dir 指定落盘目录，默认工作目录）
    """
    if not isinstance(tasks, list) or not tasks:
        return "错误：tasks 必须是非空数组（每个元素是一个子任务目标）"
    tasks = [str(t) for t in tasks][:8]
    try:
        parallel = clamp_int(parallel, 2, lo=1, hi=4)
    except (TypeError, ValueError):
        parallel = 2
    client = get_active_client()
    if client is None:
        return "错误：没有可用客户端（请先在设置中配置 API Key）"

    is_code = (mode or "text").strip().lower() == "code"
    out_dir = permissions.resolve(output_dir) if output_dir else (_dc.WORKING_DIR or permissions.WORKSPACE_DIR or os.getcwd())

    base = "你是并行子代理，专注完成分配的子任务，输出简洁、可执行的结论（不要提及子代理身份）。"
    if is_code:
        base = (
            "你是并行子代理，负责编写一个代码模块。\n"
            "输出格式：每个文件用「@@FILE: 相对路径」单独一行开头，紧接着一个代码块（用 ``` 包裹）。\n"
            "例如：\n"
            "@@FILE: src/utils.py\n"
            "```python\n"
            "def helper():\n    return 1\n"
            "```\n"
            "只输出代码文件，不要输出多余的解释或自我介绍。"
        )
    if str(context or "").strip():
        base += f"\n\n【共享背景上下文】\n{context}"
    results = [None] * len(tasks)

    def run(i, task):
        last_err = None
        for attempt in range(2):
            try:
                resp = client.client.chat.completions.create(
                    model=client.model,
                    messages=[
                        {"role": "system", "content": base},
                        {"role": "user", "content": str(task)},
                    ],
                    max_tokens=_dc.get_output_budget(4096 if is_code else 2048),
                    stream=False,
                    timeout=180.0 if is_code else 120.0,
                    extra_body=_dc.get_thinking_extra(),
                )
                results[i] = (resp.choices[0].message.content or "").strip() or "（子代理无输出）"
                return
            except Exception as e:
                last_err = e
                if attempt == 0:
                    time.sleep(1)
        results[i] = f"（子任务失败：{last_err}）"

    import concurrent.futures as cf

    with cf.ThreadPoolExecutor(max_workers=parallel) as ex:
        futures = [ex.submit(run, i, t) for i, t in enumerate(tasks)]
        for _f in cf.as_completed(futures):
            pass

    if is_code:
        return _subagent_write_code(results, tasks, out_dir)

    lines = []
    for i, t in enumerate(tasks):
        lines.append(f"## 子任务 {i + 1}：{t[:80]}\n{results[i]}")
    return "\n\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "verify_output",
                "description": "对照标准答案自评：计算语义相似度（F1/覆盖率），指出缺失要点。用于**交付前的一次性检查**，不满意就说明差异，不要反复自评",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "expected": {"type": "string", "description": "预期答案/标准要点"},
                        "actual": {"type": "string", "description": "实际输出/实现结果"},
                    },
                    "required": ["expected", "actual"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='核验产物/输出',
    preactivate=(('核验输出', '对照检查', '检查结果', '自评', '核对答案'),),
)
def verify_output(expected, actual):
    """对照标准答案自评：计算语义相似度并指出差异要点（自我验证闭环）。

    L1 升级：三维加权——① bigram F1（要点覆盖率）② difflib 字符相似度
    （容忍同义改写/语序变化）③ 数值/日期/百分比结构化对比（关键数字漏报惩罚）。
    此前仅靠 token 交集，同义改写全错判，是本工具最弱一环。
    """
    e = str(expected or "")
    a = str(actual or "")
    if not e.strip():
        return "错误：expected 必填"
    if not a.strip():
        return "评估：实际输出为空（0% 匹配）"
    et, at = set(_mem_tokens(e)), set(_mem_tokens(a))
    if not et or not at:
        return "评估：无法分词比较（内容过短）"
    inter = et & at
    recall = len(inter) / len(et)          # 预期要点覆盖率
    precision = len(inter) / len(at)       # 输出聚焦度
    f1 = 2 * recall * precision / (recall + precision) if (recall + precision) else 0.0
    # ① 字符级相似度：difflib 对整串对齐，同义改写（bigram 全不交集）也有分
    try:
        from difflib import SequenceMatcher
        ratio = SequenceMatcher(None, e, a).ratio()
    except Exception:
        ratio = f1
    # ② 数值/日期/百分比结构化对比：关键数字（含单位）漏报单独扣分
    _NUM_RE = re.compile(r"\d+(?:\.\d+)?(?:%|％|万|亿|年|月|日|人|元|个|次|小时|分钟|秒|GB|MB|KB|km|m)?")
    e_nums = set(_NUM_RE.findall(e))
    a_nums = set(_NUM_RE.findall(a))
    num_recall = (len(e_nums & a_nums) / len(e_nums)) if e_nums else 1.0
    # 综合评分：要点覆盖 50% + 字符相似 30% + 数值覆盖 20%
    score = 0.5 * f1 + 0.3 * ratio + 0.2 * num_recall
    verdict = "通过" if score >= 0.7 else ("基本通过" if score >= 0.5 else "未通过")
    missing = [t for t in et if t not in at][:10]
    lines = [
        f"评估：{verdict}（综合 {score:.2f} = F1 {f1:.2f} × 字符 {ratio:.2f} × 数值 {num_recall:.0%}）",
    ]
    if missing:
        lines.append("缺失要点：" + "、".join(missing))
    if e_nums and num_recall < 1.0:
        missing_nums = sorted(e_nums - a_nums)[:8]
        lines.append("缺失数值：" + "、".join(missing_nums))
    if len(e) > 0 and len(a) > 0 and a.strip().startswith(TOOL_RESULT_FAIL_PREFIXES):
        lines.append("提示：实际输出以错误开头，请检查执行是否成功")
    return "\n".join(lines)


__all__ = ['run_python', 'run_command', 'run_lint', 'run_tests', 'verify_project', 'project_scaffold', 'dev_plan', 'get_status', 'project_map', 'find_symbol', 'code_lookup', 'write_code_project', 'pip_install', 'subagent_run', 'verify_output']
