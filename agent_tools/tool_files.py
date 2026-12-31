"""tool_files —— P0-1 批量拆分（工具域模块）：📁 文件与进程.

共享符号策略：permissions / security / shared / toolkit 为独立模块直接 import；
阈值常量/锁统一从 shared 导入（P1-3 下沉：见 shared.py「工具域阈值与锁」节）；
仅剩余辅助函数仍依赖主文件加载顺序契约（在 `from agent_tools import *` 前已定义）。
"""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime

import code_intel
import deepseek_client as _dc  # 可变注入配置动态访问（dc.X 注入后立即生效）
import permissions
import snapshot as snapshot_mod
from shared import (  # D4: 参数校验辅助
    _ARCHIVE_SKIP_DIRS,
    _COMMON_PACKAGES,
    _SEARCH_EXTS,
    _SEARCH_SKIP_DIRS,
    EDIT_FILE_MAX_SIZE,
    EDIT_FILE_REGEX_MAX,
    EXTRACT_MAX_ENTRIES,
    EXTRACT_MAX_SINGLE_BYTES,
    EXTRACT_MAX_TOTAL_BYTES,
    MAX_PROCESSES,
    READ_FILE_MAX_BYTES,
    READ_LINE_MAX,
    clamp_int,
    find_code_placeholder,
    over_limit,
)
from toolkit import tool  # noqa: F401  # 装饰器 + 工具名 re-export

# ---- L5: search_local 进程内增量索引（避免每次调用全量重扫重读） ----
# 结构：{normcase(root): {relpath: {"mtime": float, "size": int, "lines": [...], "trunc": bool}}}
# 只读"变化"文件（mtime/size 比对），消失文件剔除；不持久化（进程重启后首次调用重建，
# 代价与冷启动一致，符合"增量缓存"语义）。
_SEARCH_IDX_LOCK = threading.Lock()
_SEARCH_INDEX = {}
# 搜索索引预算：0 = 不限（默认），可用 WHALETALK_SEARCH_* 环境变量配置。
try:
    _SEARCH_REFRESH_BUDGET = int(os.environ.get("WHALETALK_SEARCH_REFRESH_BUDGET", "0") or 0)
    _SEARCH_CACHE_BYTES = int(os.environ.get("WHALETALK_SEARCH_CACHE_BYTES", str(64 * 1024)) or 0)
    _SEARCH_CACHE_LINES = int(os.environ.get("WHALETALK_SEARCH_CACHE_LINES", "400") or 0)
    _SEARCH_MAX_FILES = int(os.environ.get("WHALETALK_SEARCH_MAX_FILES", "0") or 0)
    _SEARCH_SKIP_BIG = int(os.environ.get("WHALETALK_SEARCH_SKIP_BIG", "0") or 0)
except Exception:
    _SEARCH_REFRESH_BUDGET = 0
    _SEARCH_CACHE_BYTES = 64 * 1024
    _SEARCH_CACHE_LINES = 400
    _SEARCH_MAX_FILES = 0
    _SEARCH_SKIP_BIG = 0
from deepseek_client import (
    _PROCESSES_LOCK,
    PROCESSES,
    _atomic_write,
    _emit_process,
    _kill_tree,
    _process_reader,
    _recycle_path,
    _search_local_result,
    _win_clipboard_get,
    _win_clipboard_set,
    snapshot_processes,
)


def _prefix_strict_ok(raw, enc):
    """字节前缀能否按 enc「严格」解码（容忍结尾被截断的多字节序列）。

    编码探测只取文件前 8192 字节；若第 8192 字节正好切在某个多字节字符中间
    （UTF-8 汉字 3 字节、GB18030 也有多字节序列），严格的 `raw.decode(enc)`
    会因「结尾不完整」报错，进而误判为 latin-1 → 中文全部乱码
    （实测 codegen_pixel_v1.html：UTF-8 文件被判成 latin-1）。
    用增量解码器 final=False：不完整的尾部被缓冲（不算错），真正非法字节仍报错。
    """
    import codecs
    try:
        codecs.getincrementaldecoder(enc)("strict").decode(raw, final=False)
        return True
    except (UnicodeDecodeError, LookupError):
        return False


def _detect_text_encoding(path):
    """文本编码探测：BOM 优先 -> UTF-8 严格校验 -> GB18030（中文 Windows 最常见）
    -> BIG5 -> latin-1 兜底（单字节永不失败）。返回 (encoding, is_fallback)，
    is_fallback=True 表示非 UTF-8，调用方可在结果中提示编码。"""
    try:
        with open(path, "rb") as f:
            raw = f.read(8192)
    except Exception:
        return "utf-8", False
    if not raw:
        return "utf-8", False
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig", False
    # 先判 UTF-32（其 BOM `xff\xfe\x00\x00` 也以 `\xff\xfe` 开头，会被 UTF-16 误判）
    if raw.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
        return "utf-32", False
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16", False
    if _prefix_strict_ok(raw, "utf-8"):
        return "utf-8", False
    # GB18030 是 GBK 超集，覆盖中文 Windows 绝大多数文本；BIG5 覆盖繁体
    for enc in ("gb18030", "big5"):
        if _prefix_strict_ok(raw, enc):
            return enc, True
    return "latin-1", True


def _write_with_encoding(path, content, enc):
    """按指定编码原子写（保留原文编码，避免把 GBK 文件改写成 UTF-8 损坏中文）。"""
    import tempfile
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=enc, errors="replace", newline="") as f:
            f.write(content)
        try:
            from persistence import _replace_with_retry
        except Exception:
            os.replace(tmp, path)
        else:
            _replace_with_retry(tmp, path)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise


# ── 编码护栏（防盲改 / 防省略 / 防坏语法；不限制 AI 自主决策，只保证写对）──
# 改前必读：仅对「已存在且本进程未读过/未写过」的文件生效，工具自身写入后即登记，
# 因此不会让 AI 为自己刚建的文件多做一次读取；可用 WHALETALK_READ_BEFORE_WRITE=0 关闭。
_READ_STATE = {}                      # abspath(normcase) -> (mtime_ns, size)
_READ_STATE_LOCK = threading.Lock()

# 同文件并发写保护：按规范路径串行化 edit_file 的「读-改-写」临界区，
# 避免两个并行调用都基于旧内容写回导致后写覆盖前写（P0-2）。
_EDIT_PATH_LOCKS = {}
_EDIT_ACTIVE = {}                     # key -> 正在写入的调用数（用于提示已串行）
_EDIT_LOCK_GUARD = threading.Lock()


def _edit_path_lock(key):
    with _EDIT_LOCK_GUARD:
        lock = _EDIT_PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _EDIT_PATH_LOCKS[key] = lock
        return lock


def _edit_begin(key):
    """返回是否因同文件另一调用正在写而需要等待（用于结果提示）。"""
    with _EDIT_LOCK_GUARD:
        waited = _EDIT_ACTIVE.get(key, 0) > 0
        _EDIT_ACTIVE[key] = _EDIT_ACTIVE.get(key, 0) + 1
        return waited


def _edit_end(key):
    with _EDIT_LOCK_GUARD:
        left = _EDIT_ACTIVE.get(key, 1) - 1
        if left > 0:
            _EDIT_ACTIVE[key] = left
        else:
            _EDIT_ACTIVE.pop(key, None)

def _read_before_write_enabled():
    return os.environ.get("WHALETALK_READ_BEFORE_WRITE", "1").strip().lower() not in ("0", "false", "no", "")


def _auto_lint_enabled():
    return os.environ.get("WHALETALK_AUTO_LINT", "1").strip().lower() not in ("0", "false", "no", "")


def _stat_key(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _mark_read(path):
    """登记「本进程已见过该路径当前版本」。写入成功后也调用（内容即最新）。"""
    key = _stat_key(path)
    if key is None:
        return
    with _READ_STATE_LOCK:
        _READ_STATE[os.path.normcase(os.path.abspath(path))] = key


def _read_is_fresh(path):
    key = _stat_key(path)
    if key is None:
        return True  # 不存在 → 无需读
    with _READ_STATE_LOCK:
        return _READ_STATE.get(os.path.normcase(os.path.abspath(path))) == key


def _precheck_read(path, action):
    """已存在且未读（或读后被外部改动）→ 拒绝，附如何解除。新建文件直接放行。"""
    if not _read_before_write_enabled() or not os.path.exists(path):
        return None
    if _read_is_fresh(path):
        return None
    return (
        f"错误：{path} 已存在，但你尚未读取其当前内容（或它在读取后被改动）。"
        f"请先 read_file 确认后再 {action}，避免盲改覆盖；"
        f"确需跳过可设环境变量 WHALETALK_READ_BEFORE_WRITE=0。"
    )


def _syntax_check(path, content):
    """写后语法自检（.py 用 ast、.json 用 json）——不阻断，但把错误立刻回给模型。"""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".py", ".pyi"):
            ast.parse(str(content))
        elif ext == ".json":
            json.loads(str(content))
        else:
            return ""
    except SyntaxError as e:
        return f"\n⚠ 语法自检未通过（已写入，请立即修复）：{e.__class__.__name__}: {e.msg}（第 {e.lineno} 行）"
    except Exception as e:
        return f"\n⚠ 语法自检未通过（已写入，请立即修复）：{e}"
    return ""


def _auto_lint(path, timeout=30, cap=6000):
    """写完 .py 自动跑 ruff（未安装则静默跳过）。返回附在工具结果后的提示。"""
    if os.path.splitext(path)[1].lower() not in (".py", ".pyi") or not _auto_lint_enabled():
        return ""
    ruff = shutil.which("ruff")
    if not ruff:
        return ""
    try:
        r = subprocess.run(
            [ruff, "check", "--output-format", "concise", path],
            capture_output=True, text=True, timeout=timeout,
            cwd=os.path.dirname(path) or None,
        )
    except Exception:
        return ""
    if r.returncode == 0:
        return ""
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    if not out:
        return ""
    if len(out) > cap:
        out = out[:cap] + "\n…[lint 输出已截断]"
    return f"\n⚠ ruff 静态检查发现问题（已自动运行，请修复）：\n{out}"


_COMPACT_REF_RE = re.compile(r"^compact:(.+)$", re.IGNORECASE)
_COMPACT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,32}$")


def _resolve_compact_ref(ref):
    """把 ``compact:<id>`` 解析为 WORKSPACE_DIR/long_results/compact_*<id>*.txt。

    返回 None 表示不是 compact 引用；"" 表示是 compact 引用但找不到文件。
    """
    m = _COMPACT_REF_RE.match(str(ref or "").strip())
    if not m:
        return None
    cid = m.group(1).strip()
    if not _COMPACT_ID_RE.match(cid):
        return ""
    ws = str(getattr(permissions, "WORKSPACE_DIR", "") or "")
    if not ws:
        return ""
    d = os.path.join(ws, "long_results")
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return ""
    want = cid.lower()
    for fn in names:
        low = fn.lower()
        if low.startswith("compact_") and low.endswith(".txt") and want in low:
            return os.path.join(d, fn)
    return ""


def _read_total_lines(path):
    """快速统计文件总行数（按字节块数换行，避免整文件读入内存）。"""
    try:
        count = 0
        last = b"\n"
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                count += chunk.count(b"\n")
                last = chunk[-1:]
        if last != b"\n":
            count += 1
        return count
    except OSError:
        return 0


def _clip_utf8_bytes(text, max_bytes):
    """把文本截到不超过 max_bytes 个 UTF-8 字节（不切断多字节字符）。"""
    s = str(text)
    raw = s.encode("utf-8", "replace")
    if max_bytes <= 0:
        return "", bool(s)
    if len(raw) <= max_bytes:
        return s, False
    return raw[:max_bytes].decode("utf-8", "ignore"), True


@tool(
        {
            "type": "function",
            "function": {
                "name": "read_file",
    "description": "读取本地文本文件（UTF-8，须在允许目录内；默认读取完整内容，不设人为长度上限）；可指定 start_line/max_lines 按行读取；图片文件自动多模态识别",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径（相对路径按工作区解析）"},
                    "start_line": {"type": "integer", "description": "可选：起始行号（从 1 开始，与 max_lines 配合按行读取）"},
                    "max_lines": {"type": "integer", "description": "可选：读取行数上限（0 或留空 = 读到文件末尾）"},
                },
                "required": ["path"],
            },
            },
        },
    groups=['📁 文件与目录'],
    phrases='读取文件内容',
    preactivate=(('文件', '读取', '读一下', '打开'), ('代码', '编程', 'python', 'bug', '脚本', '函数')),
)
def read_file(path, start_line=None, max_lines=None):
    if not path or not str(path).strip():
        return "错误：路径为空"
    display = str(path).strip()
    compact_hit = _resolve_compact_ref(display)
    if compact_hit is not None:
        if not compact_hit:
            return f"错误：未找到压缩结果 {display}（可能已清理；请重新读取原文件或检查 compact 短 id）"
        p = compact_hit
    else:
        # 统一解析相对路径（相对工作区）：write_file 一直这么做，read_file 此前把原始
        # 相对路径直接交给 open()，会按**进程 cwd**（仓库根）解析，导致「刚写进工作区的
        # 文件读不到」——评测中实测踩到。权限判定与后续 open 必须用同一个绝对路径。
        p = permissions.resolve(path)
    if not p:
        return "错误：路径非法"
    # 与 list_dir / write_file 等一致：所有路径操作先经权限模型判定
    # （默认仅允许工作区；读取工作区外文件请在「权限设置 → allowed_dirs」加入目录）
    ok, reason = permissions.check_filesystem(p, write=False)
    if not ok:
        return reason
    # 图片文件：read_file 不再按文本硬读二进制，直接走多模态识别返回可读描述
    _ext = os.path.splitext(p)[1].lower()
    _img_exts = tuple(getattr(_dc, "IMAGE_EXTENSIONS", (".jpg", ".jpeg", ".png", ".gif", ".webp")))
    if _ext in _img_exts:
        try:
            desc = _dc.image_understand(
                p,
                question="请详细描述这张图片的内容；如包含界面、文字、报错或代码，请完整读出关键信息。",
            )
        except Exception as e:  # noqa: BLE001 - 图片识别失败如实返回，不把二进制当文本
            return f"错误：读取图片失败: {e}"
        desc = str(desc or "").strip()
        if desc.startswith("错误"):
            return f"图片文件：{display}\n{desc}"
        return f"[图片文件 {display}]\n{desc}"
    # L7: 编码探测（BOM/UTF-8/GB18030/BIG5/latin-1），替代固定 utf-8 造成的中文乱码
    enc, is_fallback = _detect_text_encoding(p)
    enc_note = f"\n[编码：{enc}]" if is_fallback else ""
    try:
        _cap = READ_FILE_MAX_BYTES if (READ_FILE_MAX_BYTES and READ_FILE_MAX_BYTES > 0) else None
        # 留 ~512B 给行号前缀/续读提示/编码标注，保证单次返回整体贴近上限
        body_budget = max(1024, _cap - 512) if _cap else None
        total_lines = _read_total_lines(p)
        if start_line is not None or max_lines is not None:
            # 按行读取（适合大文件分页）：start_line 从 1 开始；max_lines<=0/未传 = 读到末尾。
            try:
                start = max(1, int(start_line or 1))
                _ml = int(max_lines) if max_lines is not None else 0
                count = _ml if _ml > 0 else None
            except (TypeError, ValueError):
                return "错误：start_line / max_lines 必须是正整数"
            if count is None:
                count = max(1, total_lines - start + 1)
            total_lines = _read_total_lines(p)
            lines = []
            used = 0
            has_more = False
            long_line_clipped = False
            with open(p, encoding=enc, errors="replace") as f:
                for _ in range(start - 1):
                    f.readline()
                # readline(上限)：单行可达数百 MB（minified JSON/日志），
                # 不设上限会一次撑爆内存；超长行截断到 READ_LINE_MAX 并标注
                _linecap = READ_LINE_MAX if (READ_LINE_MAX and READ_LINE_MAX > 0) else None
                for _ in range(count):
                    ln = f.readline(_linecap) if _linecap else f.readline()
                    if ln == "":
                        break
                    if _linecap and len(ln) >= _linecap and not ln.endswith("\n"):
                        ln = ln.rstrip("\n") + "…[超长行已截断]\n"
                    ln_bytes = len(ln.encode("utf-8", "replace"))
                    if body_budget and used + ln_bytes > body_budget:
                        if not lines:
                            clipped, _ = _clip_utf8_bytes(ln, max(1, body_budget - 64))
                            lines.append(clipped.rstrip("\n") + "…[超长行已截断]\n")
                            long_line_clipped = True
                        has_more = True
                        break
                    lines.append(ln)
                    used += ln_bytes
                else:
                    has_more = bool(f.readline(1))
            if not lines:
                _mark_read(p)
                return f"（第 {start} 行起无内容）"
            body = "".join(lines)
            if not body.endswith("\n"):
                body += "\n"
            end_line = start + len(lines) - 1
            prefix = f"[按行读取 {display} 第 {start}-{end_line} 行 / 共 {total_lines} 行]\n"
            more_hint = ""
            if has_more:
                more_hint = (
                    f"\n[已截断：仍有后续内容；用 read_file(path=\"{display}\", "
                    f"start_line={end_line + 1}) 续读"
                    + ("；超长单行中间部分未返回" if long_line_clipped else "")
                    + "]"
                )
            _mark_read(p)
            return prefix + body + more_hint + enc_note
        # 无行范围：按字节读取前 body_budget 字节并明确标注续读行号
        read_cap = body_budget if body_budget else None
        with open(p, "rb") as f:
            raw = f.read(read_cap + 1) if read_cap else f.read()
        truncated = bool(read_cap and len(raw) > read_cap)
        if truncated:
            raw = raw[:read_cap]
        content = raw.decode(enc, "replace")
        if truncated:
            next_line = content.count("\n") + 1
            content += (
                f"\n[已截断：仅返回前 {len(raw)} 字节（约读到第 {next_line - 1} 行 / 全文共 {total_lines} 行）；"
                f"用 read_file(path=\"{display}\", start_line={next_line}) 续读]"
            )
        _mark_read(p)
        return content + enc_note
    except Exception as e:
        return f"错误：无法读取文件 {path}: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "写文件/新建或整体重写代码文件（自动建目录、原子写、自动 .bak）；局部修改用 edit_file",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "目标文件绝对路径（须在允许目录内）"},
                        "content": {"type": "string", "description": "文件完整内容（整体覆盖写入，写入前自动生成 .bak 备份；超过大小上限会被拒绝）"},
                    },
                    "required": ["path", "content"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='写入文件/写代码',
    preactivate=(('写', '保存', '创建', '生成'), ('修改', '编辑', '改动', '改一下', '改一次', '改成', '改为', '改下', '改改', '改掉', '更新', '替换', '重写', '覆盖', '重命名', '改名', '删掉', '删除')),
    hooks=('snapshot',),  # 覆盖已存在文件前自动快照（P0-1：横切关注点声明式，不再内联）
)
def write_file(path, content):
    """写文件：大小限制（按 UTF-8 字节计）+ 原子写 + 自动 .bak + 写入后真实核验。

    快照（覆盖前备份）与信任内核声明由 tool_hooks 的钩子统一处理，见 tool_hooks.py。
    """
    ok, reason = permissions.check_filesystem(path, write=True)
    if not ok:
        return reason
    if content is None:
        return "错误：内容为空"
    # 中文按字符数会超限 3 倍：统一按 UTF-8 字节数校验（上限<=0 = 不限，用户可配）
    content_bytes = len(str(content).encode("utf-8", "ignore"))
    _mws = permissions.max_write_size()
    if _mws and _mws > 0 and content_bytes > _mws:
        return f"错误：内容 {content_bytes} 字节超过大小限制 {_mws}"
    p = permissions.resolve(path)
    _pre = _precheck_read(p, "覆盖写入")
    if _pre:
        return _pre
    _ph = find_code_placeholder(p, content)
    if _ph:
        return (
            f"错误：内容疑似省略占位「{_ph}」。write_file 要求给出完整内容，"
            f"请补全后重写；若只想改局部，请改用 edit_file。"
        )
    try:
        created, real_size = _atomic_write(p, str(content))
        if not os.path.exists(p):
            return f"错误：写入后核验失败，文件不存在：{p}"
        _mark_read(p)  # 写后即最新，避免 AI 改自己刚写的文件时被要求先读
        code_intel.invalidate(p)
        permissions.audit("write_file", p, f"{real_size} 字节")
        return (
            f"已写入 {p}（{'新建' if created else '覆盖'}，"
            f"实际 {real_size} 字节，已核验存在）"
            + _syntax_check(p, content)
            + _auto_lint(p)
        )
    except PermissionError as e:
        return (
            f"错误：写入失败（文件可能被其他程序占用）：{e}。"
            "请关闭正在打开该文件的程序（Word/Excel/WPS 等）后重试，或改写到新文件名。"
        )
    except Exception as e:
        return f"错误：写入失败: {e}"


def _tolerant_json_loads(raw):
    """容忍常见模型手写 JSON：全角引号、单引号、末尾多余逗号。返回 (value, err)。"""
    text = str(raw or "").strip()
    if not text:
        return None, "空字符串"
    try:
        return json.loads(text), None
    except Exception as e0:
        first_err = e0
    norm = (
        text.replace("“", '"').replace("”", '"')
        .replace("‘", "'").replace("’", "'")
    )
    norm = re.sub(r",\s*([}\]])", r"\1", norm)
    try:
        return json.loads(norm), None
    except Exception:
        try:
            return ast.literal_eval(norm), None
        except Exception:
            return None, str(first_err)


def _parse_replacements(value):
    """replacements 解析：原生数组直接用；字符串兼容 JSON / 单引号 / 全角引号 / 末尾逗号。"""
    if isinstance(value, list):
        return value, None
    if isinstance(value, (dict, tuple)):
        value = list(value) if isinstance(value, tuple) else [value]
        return value, None
    if not isinstance(value, str):
        return None, "replacements 需为数组（原生数组或 JSON 字符串）"
    parsed, err = _tolerant_json_loads(value)
    if err is None and isinstance(parsed, str):
        parsed, err = _tolerant_json_loads(parsed)
    if err is not None:
        return None, f"解析失败：{err}"
    if not isinstance(parsed, list):
        return None, "replacements 需为非空数组"
    return parsed, None


def _edit_diff_summary(before, after, max_items=6):
    """生成替换处的行级 diff 摘要（1 行级），便于模型核对落点是否正确。"""
    import difflib
    a = str(before or "").splitlines()
    b = str(after or "").splitlines()
    if a == b:
        return ""
    items = []
    sm = difflib.SequenceMatcher(None, a, b)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag in ("replace", "delete"):
            for k in range(i1, min(i2, i1 + 3)):
                items.append(f"L{k + 1} - {a[k][:100]}")
        if tag in ("replace", "insert"):
            for k in range(j1, min(j2, j1 + 3)):
                items.append(f"L{k + 1} + {b[k][:100]}")
        if len(items) >= max_items:
            break
    if not items:
        return ""
    extra = " …" if len(items) >= max_items else ""
    return "\n[改动位置]\n" + "\n".join(items[:max_items]) + extra


@tool(
        {
            "type": "function",
            "function": {
                "name": "edit_file",
                "description": "编辑代码/文本文件（写代码、局部修改首选）：文本或正则替换，支持 replacements 批量多处修改（自动备份 .bak）、锚点插入",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "文件绝对路径（须在允许目录内，且文件必须已存在；不存在请改用 write_file）"},
                        "old": {"type": "string", "description": "要替换的原文（与 regex 二选一，至少提供一个）"},
                        "new": {"type": "string", "description": "替换后的新文本（插入模式时为要插入的文本）"},
                        "regex": {"type": "string", "description": "可选：正则表达式模式（Python re 语法）"},
                        "replacements": {
                            "type": "array",
                            "description": "可选：批量替换列表（原生数组，不要传 JSON 字符串；如 [{\"old\":\"旧文本\",\"new\":\"新文本\"},{\"regex\":\"正则\",\"new\":\"替换\"}]，按顺序逐项替换；与 old/regex 互斥）",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "old": {"type": "string", "description": "要替换的原文"},
                                    "regex": {"type": "string", "description": "正则表达式（与 old 二选一）"},
                                    "new": {"type": "string", "description": "替换后的新文本"},
                                    "replace_all": {"type": "boolean", "description": "可选：该项是否全部替换"},
                                },
                            },
                        },
                        "replace_all": {"type": "boolean", "description": "可选：当 old 在文件中出现多次时是否全部替换；默认 false——多处命中会报错，须先扩长上下文使其唯一"},
                        "insert_append": {"type": "boolean", "description": "可选：true 时把 new 严格追加到文件末尾（不要同时传 old/regex/replacements）"},
                        "insert_before": {"type": "string", "description": "可选：锚点文本；把 new 插入到该锚点第一次出现之前（锚点必须存在）"},
                        "insert_after": {"type": "string", "description": "可选：锚点文本；把 new 插入到该锚点第一次出现之后（锚点必须存在）"},
                    },
                    "required": ["path", "new"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='编辑文件/修改代码（局部替换）',
    preactivate=(('修改', '编辑', '改动', '改一下', '改一次', '改成', '改为', '改下', '改改', '改掉', '更新', '替换', '重写', '覆盖', '重命名', '改名', '删掉', '删除'),),
    hooks=('snapshot',),  # 改写前自动快照（P0-1：横切关注点声明式，不再内联）
)
def edit_file(path, old="", new="", regex=None, replacements=None, replace_all=False,
              insert_append=False, insert_before="", insert_after=""):
    """编辑文件：按文本/正则替换（自动备份 .bak）；replacements 支持一次批量替换多处。

    同文件并发写自动串行；支持锚点插入（insert_append/insert_before/insert_after）。
    快照与信任内核声明由 tool_hooks 的钩子统一处理，见 tool_hooks.py。
    """
    key = os.path.normcase(os.path.abspath(permissions.resolve(path) or str(path or "")))
    lock = _edit_path_lock(key)
    waited = _edit_begin(key)
    try:
        with lock:
            out = _edit_file_impl(
                path, old=old, new=new, regex=regex, replacements=replacements,
                replace_all=replace_all, insert_append=insert_append,
                insert_before=insert_before, insert_after=insert_after,
            )
    finally:
        _edit_end(key)
    if waited and not str(out).startswith("错误"):
        out += "\n[提示] 检测到同文件并发写入，已自动串行执行（后到者基于最新内容修改）。"
    return out


def _edit_file_impl(path, old="", new="", regex=None, replacements=None, replace_all=False,
                    insert_append=False, insert_before="", insert_after=""):
    ok, reason = permissions.check_filesystem(path, write=True)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not os.path.isfile(p):
        return f"错误：文件不存在：{p}"
    insert_append = insert_append is True or str(insert_append).strip().lower() in ("true", "1", "yes")
    insert_before = str(insert_before or "")
    insert_after = str(insert_after or "")
    modes = sum((bool(insert_append), bool(insert_before.strip()), bool(insert_after.strip())))
    insert_mode = modes > 0
    if modes > 1:
        return "错误：insert_append / insert_before / insert_after 只能使用一种"
    if insert_mode and (replacements or old or regex):
        return "错误：插入模式（insert_*）与 old/regex/replacements 不能同时使用"
    if replacements and (old or regex):
        return "错误：replacements 与 old/regex 不能同时使用"
    _pre = _precheck_read(p, "编辑")
    if _pre:
        return _pre
    try:
        # 读入上限：允许目录内也可能有 GB 级文件，全量读入内存会 OOM（<=0 = 不限，用户可配）
        if EDIT_FILE_MAX_SIZE and EDIT_FILE_MAX_SIZE > 0 and os.path.getsize(p) > EDIT_FILE_MAX_SIZE:
            return f"错误：文件超过 {EDIT_FILE_MAX_SIZE // 1024 // 1024}MB 上限，请改用其他方式处理"
        # 按探测编码读取：GBK/GB18030 文件按 UTF-8 硬读会中文失配、写回即损坏
        src_enc, _fb = _detect_text_encoding(p)
        with open(p, encoding=src_enc, errors="replace") as f:
            content = f.read()
    except Exception as e:
        return f"错误：读取失败: {e}"
    orig_content = content
    n = 0
    if insert_mode:
        ins = str(new or "")
        if not ins:
            return "错误：插入模式需要提供 new（要插入的文本）"
        if insert_append:
            if content and not content.endswith("\n"):
                content += "\n"
            content += ins
        else:
            anchor = insert_before if insert_before.strip() else insert_after
            idx = content.find(anchor)
            if idx < 0:
                return f"错误：锚点未找到（未做任何修改）：{anchor[:60]}"
            if insert_before.strip():
                content = content[:idx] + ins + content[idx:]
            else:
                pos = idx + len(anchor)
                content = content[:pos] + ins + content[pos:]
        n = 1
    # L6: 批量替换（原生数组或 JSON 字符串，按顺序逐项应用）
    elif replacements:
        reps, perr = _parse_replacements(replacements)
        if perr:
            raw_preview = str(replacements)[:80]
            return (
                '错误：replacements 需为原生数组，如 [{"old":"旧文本","new":"新文本"}]（不要传 JSON 字符串）；'
                f"{perr}；实际收到前 80 字符：{raw_preview!r}"
            )
        if not reps:
            return "错误：replacements 需为非空数组"
        for i, rep in enumerate(reps):
            if not isinstance(rep, dict):
                return f"错误：replacements[{i}] 需为对象（含 old 或 regex + new）"
            r_old = str(rep.get("old") or "")
            r_regex = str(rep.get("regex") or "")
            r_new = str(rep.get("new") or "")
            if not r_old and not r_regex:
                return f"错误：replacements[{i}] 缺少 old/regex"
            if r_regex:
                if EDIT_FILE_REGEX_MAX and EDIT_FILE_REGEX_MAX > 0 and len(r_regex) > EDIT_FILE_REGEX_MAX:
                    return f"错误：replacements[{i}] 正则过长（>{EDIT_FILE_REGEX_MAX} 字符）"
                try:
                    # lambda 返回 new 原样：re.sub 字符串替换会把 \1 /\g<1>/\\ 解释为分组引用，
                    # 模型生成的替换文本含反斜杠时会被静默改写
                    # 默认参数绑定循环变量：lambda 在循环内定义，避免闭包延后取值
                    content, k = re.subn(r_regex, lambda m, _new=r_new: _new, content)
                except re.error as e:
                    return f"错误：replacements[{i}] 正则无效: {e}"
                n += k
            else:
                k = content.count(r_old)
                if k == 0:
                    return f"错误：replacements[{i}] 未匹配到目标文本，未做任何修改（拒绝静默半成品）"
                if k > 1 and not (replace_all or rep.get("replace_all")):
                    return (
                        f"错误：replacements[{i}] 目标文本出现 {k} 次、不唯一；"
                        f"请扩长上下文，或在该项传 replace_all=true。"
                    )
                content = content.replace(r_old, r_new)
                n += k
    elif regex:
        if EDIT_FILE_REGEX_MAX and EDIT_FILE_REGEX_MAX > 0 and len(str(regex)) > EDIT_FILE_REGEX_MAX:
            return f"错误：正则过长（>{EDIT_FILE_REGEX_MAX} 字符）"
        try:
            # lambda 返回 new 原样：re.sub 的字符串替换会把 new 中的 \1 / \g<1> /
            # \\ 解释为分组引用与转义，模型生成的替换文本含反斜杠时会被静默改写
            content, n = re.subn(regex, lambda m: new or "", content)
        except re.error as e:
            return f"错误：正则无效: {e}"
    else:
        if not old:
            return "错误：需要提供 old（原文）或 regex（正则）"
        cnt = content.count(old)
        if cnt == 0:
            return "错误：目标文本未找到"
        if cnt > 1 and not replace_all:
            return (
                f"错误：目标文本在文件中出现 {cnt} 次、不唯一，未做修改。"
                f"请扩长 old 使其唯一，或明确传 replace_all=true 表示全部替换。"
            )
        n = cnt
        content = content.replace(old, new or "")
    if n == 0:
        return "错误：无匹配内容，未做修改"
    action = "插入" if insert_mode else "替换"
    try:
        if src_enc in ("utf-8", "utf-8-sig"):
            _atomic_write(p, content)
        else:
            # 保留原编码（GBK/GB18030 等）：否则中文会被写成 UTF-8/替换字符而损坏
            _write_with_encoding(p, content, src_enc)
        if not os.path.exists(p):
            return f"错误：写入后核验失败，文件不存在：{p}"
        _mark_read(p)
        code_intel.invalidate(p)
        permissions.audit("edit_file", p, f"{action} {n} 处")
        diff_note = _edit_diff_summary(orig_content, content)
        return (
            f"已{action} {n} 处，写入 {p}（已核验存在）"
            + diff_note
            + _syntax_check(p, content) + _auto_lint(p)
        )
    except Exception as e:
        return f"错误：写入失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "list_dir",
                "description": "列出目录内容与文件大小（只读，默认允许，目录须在允许目录内）",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "目录绝对路径"}},
                    "required": ["path"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='列出目录',
    preactivate=(('文件', '读取', '读一下', '打开'), ('搜索文件', '检索', '找文件')),
)
def list_dir(path):
    """列目录（只读）。"""
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not os.path.isdir(p):
        # 精确错误：路径是文件时明确区分，帮模型自我纠正（真实失败记录：误传文件路径）
        if os.path.isfile(p):
            return f"错误：{p} 是文件，不是目录；若要查看内容请用 read_file。"
        return f"错误：目录不存在：{p}"
    try:
        with os.scandir(p) as _it:
            entries = list(_it)
        entries.sort(key=lambda e: e.name)
    except Exception as e:
        return f"错误：{e}"
    lines = []
    for e in entries:
        try:
            is_dir = e.is_dir()
            kind = "DIR " if is_dir else "FILE"
            size = ""
            if not is_dir:
                try:
                    size = f" {e.stat().st_size}B"
                except OSError:
                    pass
            lines.append(f"{kind} {e.name}{size}")
        except OSError:
            continue
    tail = f"\n共 {len(entries)} 项"
    return "\n".join(lines) + tail


def _search_index_file(full):
    """读取文件前 N 字节/行进缓存。超大文件登记 trunc 元数据（查询时实时补扫全文），
    不再直接跳过——否则 >512KB 的文本文件永远搜不到。"""
    try:
        size = os.path.getsize(full)
        if _SEARCH_SKIP_BIG > 0 and size > _SEARCH_SKIP_BIG:
            return {"mtime": os.path.getmtime(full), "size": size, "lines": [], "trunc": True}
        enc, _fb = _detect_text_encoding(full)
        lines = []
        total = 0
        truncated = False
        with open(full, encoding=enc, errors="replace") as f:
            for ln in f:
                total += len(ln.encode("utf-8", errors="replace"))
                if total > _SEARCH_CACHE_BYTES or len(lines) >= _SEARCH_CACHE_LINES:
                    truncated = True
                    break
                lines.append(ln)
        return {
            "mtime": os.path.getmtime(full),
            "size": size,
            "lines": lines,
            "trunc": truncated,
        }
    except Exception:
        return None


def _search_refresh_root(root_walk, idx):
    """增量刷新：walk 比对 mtime/size，预算内读入新/变化文件；剔除消失文件。

    返回 (seen, refreshed, pending)：seen=本次看到的文件数（含未变化跳过），
    refreshed=实际重建数，pending=需要索引但超出预算/索引上限未处理数。"""
    seen = set()
    refreshed = 0
    pending = 0
    try:
        for cur_root, dirs, files in os.walk(root_walk):
            dirs[:] = [d for d in dirs if d not in _SEARCH_SKIP_DIRS]
            for fn in files:
                if not fn.lower().endswith(_SEARCH_EXTS):
                    continue
                full = os.path.join(cur_root, fn)
                rel = os.path.relpath(full, root_walk).replace("\\", "/")
                seen.add(rel)
                meta = idx.get(rel)
                try:
                    mtime = os.path.getmtime(full)
                    size = os.path.getsize(full)
                except OSError:
                    continue
                if meta and meta.get("mtime") == mtime and meta.get("size") == size:
                    continue  # 未变化：命中缓存，零 IO
                if _SEARCH_MAX_FILES > 0 and len(idx) >= _SEARCH_MAX_FILES and rel not in idx:
                    pending += 1
                    continue  # 索引已满，不新增
                if _SEARCH_REFRESH_BUDGET > 0 and refreshed >= _SEARCH_REFRESH_BUDGET:
                    pending += 1
                    continue  # 预算耗尽：本次不读，下次调用续建
                new_meta = _search_index_file(full)
                if new_meta is None:
                    continue
                idx[rel] = new_meta
                refreshed += 1
    except Exception:
        pass
    for rel in list(idx):
        if rel not in seen:
            del idx[rel]  # 文件已消失，剔除索引
    return len(seen), refreshed, pending


def _search_match_root(idx, root_walk, q, limit, hits):
    """在增量索引上匹配关键词。trunc 大文件缓存不完整，实时补扫全文（每文件至多 1 条命中）。"""
    for rel, meta in idx.items():
        lines = meta.get("lines") or []
        if meta.get("trunc"):
            full = os.path.join(root_walk, *rel.split("/"))
            try:
                enc, _fb = _detect_text_encoding(full)
                with open(full, encoding=enc, errors="replace") as f:
                    for ln in f:
                        if q in ln.lower():
                            hits.append(f"{rel}: {ln.strip()}")
                            break
            except Exception:
                continue
        elif lines:
            for ln in lines:
                if q in ln.lower():
                    hits.append(f"{rel}: {ln.strip()}")
                    if len(hits) >= limit:
                        return
            if len(hits) >= limit:
                return


@tool(
        {
            "type": "function",
            "function": {
                "name": "search_local",
                "description": "在允许目录内全文检索文本文件内容（只读，支持常见文本格式，可限量返回）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "要检索的目录绝对路径"},
                        "query": {"type": "string", "description": "检索关键词"},
                        "max_results": {"type": "integer", "description": "最多返回条数，默认 20"},
                    },
                    "required": ["path", "query"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='在允许目录内全文检索文件',
    preactivate=(('文件', '读取', '读一下', '打开'), ('搜索文件', '检索', '找文件')),
)
def search_local(path, query, max_results=20):
    """在允许目录内检索文本文件内容（只读，进程内增量索引加速重复检索）。"""
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not os.path.isdir(p):
        # 精确错误：路径存在但是文件时，明确告知——模型常把文件当成目录传进来
        # （真实失败记录：search_local 收到 api_server.py / xxx.jsx），
        # 笼统说「目录不存在」会让模型反复重试同一个错。
        if os.path.isfile(p):
            return (f"错误：{p} 是一个文件，不是目录。search_local 检索的是**目录**下的文本内容；"
                    f"若要读单个文件请用 read_file(path=\"{p}\")，若要找文件名请用 find_images/search_local 的父目录。"
                    f"正确示例：search_local(path=\"{os.path.dirname(p)}\", query=\"关键词\")")
        return f"错误：目录不存在：{p}"
    try:
        limit = int(max_results)
    except (TypeError, ValueError):
        limit = 20
    if limit <= 0:
        limit = 10**9
    q = str(query or "").lower()
    if not q:
        return "错误：查询关键词为空"
    root_key = os.path.normcase(os.path.normpath(p))
    with _SEARCH_IDX_LOCK:
        idx = _SEARCH_INDEX.setdefault(root_key, {})
        seen, refreshed, pending = _search_refresh_root(p, idx)
        hits = []
        _search_match_root(idx, p, q, limit, hits)
    result = _search_local_result(hits, seen, limit, q)
    if pending:
        result += f"\n[索引增量构建中：本次重建 {refreshed} 个文件，另有 {pending} 个新文件待后续检索]"
    return result


@tool(
        {
            "type": "function",
            "function": {
                "name": "clipboard",
                "description": "系统剪贴板操作：action=get 读取用户剪贴板文本（隐私操作，读用户复制的内容）；action=set 把整理好的内容写入剪贴板，用户可直接粘贴到任意应用",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["get", "set"], "description": "操作：get 读取剪贴板 / set 写入剪贴板"},
                        "text": {"type": "string", "description": "action=set 时要写入剪贴板的内容"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='读写系统剪贴板',
    preactivate=(('剪贴板', '复制到剪贴板', '粘贴出来', '读剪贴板'),),
)
def clipboard(action="", text=""):
    act = str(action or "").strip().lower()
    if act in ("get", "read", "读", "读取"):
        return clipboard_get()
    if act in ("set", "write", "写", "写入"):
        return clipboard_set(text)
    return "错误：action 仅支持 get / set"


def clipboard_get():
    """读取用户剪贴板文本（敏感操作，走审批闸门默认需确认）。"""
    text = _win_clipboard_get()
    if text is None:
        return "错误：无法访问剪贴板"
    if not text.strip():
        return "剪贴板为空"
    return f"[剪贴板内容（{len(text)} 字符）]\n{text}"


def clipboard_set(text):
    """把内容写入剪贴板（用户可直接粘贴使用）。"""
    if not str(text or "").strip():
        return "错误：text 必填"
    t = str(text)
    if _win_clipboard_set(t):
        return f"已写入剪贴板（{len(t)} 字符）"
    return "错误：剪贴板写入失败"


@tool(
        {
            "type": "function",
            "function": {
                "name": "delete_file",
                "description": "删除文件或目录（默认移入回收站可恢复；permanent=true 才物理删除）。高危：删除前自动快照可恢复",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "要删除的文件/目录绝对路径（须在允许目录内）"},
                        "permanent": {"type": "boolean", "description": "可选：true 物理删除不可恢复（默认 false 移入回收站）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='删除文件/目录',
    hooks=('snapshot',),  # 删除前快照（permanent=True 时尤其需要；此前声明了却没挂钩子）
    preactivate=(('修改', '编辑', '改动', '改一下', '改一次', '改成', '改为', '改下', '改改', '改掉', '更新', '替换', '重写', '覆盖', '重命名', '改名', '删掉', '删除'),),
)
def delete_file(path, permanent=False):
    """删除文件/目录。默认移入回收站（可恢复）；permanent=True 才物理删除。"""
    p = permissions.resolve(path)
    if not p or not os.path.exists(p):
        return f"错误：路径不存在：{path}"
    ok, reason = permissions.check_filesystem(p, write=True)
    if not ok:
        return reason
    try:
        if permanent:
            if os.path.isdir(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
            permissions.audit("delete_file", p, "permanent")
            return f"已物理删除：{p}"
        if os.name == "nt":
            if _recycle_path(p):
                permissions.audit("delete_file", p, "recycle")
                return f"已移入回收站（可恢复）：{p}"
            # 回收站不可用（网络盘/被占用等）：默认不静默物理删除——语义是「可恢复」，
            # 需用户显式 permanent=True 才物理删除。
            return ("错误：无法移入回收站（回收站不可用/网络盘/文件被占用）。"
                    "如需物理删除请显式传 permanent=True")
        # 非 Windows：无回收站实现，按物理删除处理
        if os.path.isdir(p):
            shutil.rmtree(p)
        else:
            os.remove(p)
        permissions.audit("delete_file", p, "permanent(non-windows)")
        return f"已删除：{p}"
    except Exception as e:
        return f"错误：删除失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "archive_files",
                "description": "把多个文件/目录打包为 zip 压缩包（工作区内，自动创建目录）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "paths": {"type": "array", "description": "要打包的文件/目录绝对路径列表", "items": {"type": "string"}},
                        "output": {"type": "string", "description": "输出 zip 文件绝对路径"},
                    },
                    "required": ["paths", "output"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='打包压缩',
    preactivate=(('打包', '压缩成', '归档文件', '压缩包'),),
)
def archive_files(paths, output):
    """把多个文件/目录打包为 zip（工作区内，自动建目录，跳过 .git/__pycache__ 等）。"""
    if not isinstance(paths, list) or not paths:
        return "错误：paths 必须是非空数组（文件/目录路径列表）"
    if not str(output or "").strip():
        return "错误：output 必填"
    import zipfile

    out = permissions.resolve(output)
    if not out:
        return "错误：输出路径无效"
    if not out.lower().endswith(".zip"):
        out += ".zip"
    ok, reason = permissions.check_filesystem(out, write=True)
    if not ok:
        return reason
    resolved = []
    for raw in paths[:50]:
        p = permissions.resolve(raw)
        if not p or not os.path.exists(p):
            return f"错误：路径不存在：{raw}"
        ok, reason = permissions.check_filesystem(p, write=False)
        if not ok:
            return reason
        resolved.append(p)
    try:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        count = 0
        total_bytes = 0
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in resolved:
                if os.path.isdir(p):
                    for root, dirs, files in os.walk(p):
                        dirs[:] = [d for d in dirs if d not in _ARCHIVE_SKIP_DIRS]
                        for fn in files:
                            full = os.path.join(root, fn)
                            if EXTRACT_MAX_ENTRIES and EXTRACT_MAX_ENTRIES > 0 and count >= EXTRACT_MAX_ENTRIES:
                                raise ValueError(f"文件数超过上限（{EXTRACT_MAX_ENTRIES}）")
                            fsize = os.path.getsize(full)
                            if over_limit(total_bytes + fsize, EXTRACT_MAX_TOTAL_BYTES):
                                raise ValueError("总大小超过打包上限")
                            zf.write(full, os.path.relpath(full, os.path.dirname(p)))
                            count += 1
                            total_bytes += fsize
                else:
                    if EXTRACT_MAX_ENTRIES and EXTRACT_MAX_ENTRIES > 0 and count >= EXTRACT_MAX_ENTRIES:
                        raise ValueError(f"文件数超过上限（{EXTRACT_MAX_ENTRIES}）")
                    fsize = os.path.getsize(p)
                    if over_limit(total_bytes + fsize, EXTRACT_MAX_TOTAL_BYTES):
                        raise ValueError("总大小超过打包上限")
                    zf.write(p, os.path.basename(p))
                    count += 1
                    total_bytes += fsize
        size = os.path.getsize(out)
        permissions.audit("archive_files", out, f"{count} 个文件")
        return f"已打包 {count} 个文件到 {out}（{size / 1024:.1f} KB）"
    except Exception as e:
        try:
            if os.path.exists(out):
                os.remove(out)
        except OSError:
            pass
        return f"错误：打包失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "extract_archive",
                "description": "解压 zip 压缩包到目标目录（自动越界防护，防止路径穿越逃逸）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "zip 文件绝对路径"},
                        "dest_dir": {"type": "string", "description": "解压目标目录绝对路径"},
                    },
                    "required": ["path", "dest_dir"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='解压归档',
    preactivate=(('解压', '解包', '解压缩', '解压到'),),
)
def extract_archive(path, dest_dir):
    """解压 zip 到目标目录（zip-slip 越界防护）。"""
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：压缩包不存在：{path}"
    ok, reason = permissions.check_filesystem(p, write=False)
    if not ok:
        return reason
    dest = permissions.resolve(dest_dir) if str(dest_dir or "").strip() else None
    if not dest:
        return "错误：dest_dir 必填"
    ok, reason = permissions.check_filesystem(dest, write=True)
    if not ok:
        return reason
    try:
        os.makedirs(dest, exist_ok=True)
        base = os.path.normpath(dest)
        ext = os.path.splitext(p)[1].lower()
        if ext == ".zip":
            import zipfile
            count = 0
            with zipfile.ZipFile(p) as zf:
                infos = zf.infolist()
                if over_limit(len(infos), EXTRACT_MAX_ENTRIES):
                    return f"错误：压缩包条目数超过上限（{EXTRACT_MAX_ENTRIES}），已中止"
                total_size = 0
                for info in infos:
                    target = os.path.normpath(os.path.join(base, info.filename))
                    if not (target == base or target.startswith(base + os.sep)):
                        return f"错误：压缩包含越界条目，已中止：{info.filename}"
                    if over_limit(info.file_size, EXTRACT_MAX_SINGLE_BYTES):
                        return f"错误：压缩包单文件超过大小上限：{info.filename}"
                    total_size += info.file_size
                    if over_limit(total_size, EXTRACT_MAX_TOTAL_BYTES):
                        return "错误：压缩包总解压大小超过上限，已中止"
                for info in infos:
                    zf.extract(info, dest)
                    count += 1
            permissions.audit("extract_archive", dest, f"{count} 个条目")
            return f"已解压 {count} 个条目到 {dest}"
        if ext in (".tar", ".gz", ".tgz"):
            import tarfile
            with tarfile.open(p) as tf:
                members = tf.getmembers()
                if over_limit(len(members), EXTRACT_MAX_ENTRIES):
                    return f"错误：压缩包条目数超过上限（{EXTRACT_MAX_ENTRIES}），已中止"
                total_size = sum(m.size for m in members)
                if over_limit(total_size, EXTRACT_MAX_TOTAL_BYTES):
                    return "错误：压缩包总解压大小超过上限，已中止"
                for m in members:
                    if over_limit(m.size, EXTRACT_MAX_SINGLE_BYTES):
                        return f"错误：压缩包单文件超过大小上限：{m.name}"
                    target = os.path.normpath(os.path.join(base, m.name))
                    if not (target == base or target.startswith(base + os.sep)):
                        return f"错误：压缩包含越界条目，已中止：{m.name}"
                    # tar-slip via 链接：symlink/hardlink 的 linkname 可指向包外
                    # 文件，extractall 会真实创建该链接——解析后必须仍落在解压目录内
                    if m.issym() or m.islnk():
                        ln = (m.linkname or "").replace("\\", "/")
                        if os.path.isabs(ln) or ln.startswith("/"):
                            return f"错误：压缩包含绝对路径链接目标，已中止：{m.name} → {m.linkname}"
                        link_target = os.path.normpath(os.path.join(os.path.dirname(target), ln))
                        if not (link_target == base or link_target.startswith(base + os.sep)):
                            return f"错误：压缩包含越界链接目标，已中止：{m.name} → {m.linkname}"
                try:
                    # Python 3.12+ 内置 data 过滤器（拦越界/绝对路径/外部链接/设备文件）
                    tf.extractall(dest, filter="data")
                except TypeError:
                    # 旧版 Python 不支持 filter 参数：手动校验已覆盖主要攻击面，降级
                    tf.extractall(dest)
            permissions.audit("extract_archive", dest, f"{len(members)} 个条目")
            return f"已解压 {len(members)} 个条目到 {dest}"
        if ext == ".7z":
            import py7zr
            with py7zr.SevenZipFile(p, "r") as z:
                names = z.getnames()
                if over_limit(len(names), EXTRACT_MAX_ENTRIES):
                    return f"错误：压缩包条目数超过上限（{EXTRACT_MAX_ENTRIES}），已中止"
                # 解压大小护栏（py7zr 元数据尽力而为；缺失时至少拦住条目数）
                try:
                    _total = getattr(z.archiveinfo(), "uncompressed", None)
                    if _total and over_limit(int(_total), EXTRACT_MAX_TOTAL_BYTES):
                        return "错误：压缩包总解压大小超过上限，已中止"
                except Exception:
                    pass
                try:
                    for _fi in z.list():
                        _sz = getattr(_fi, "uncompressed", None) or getattr(_fi, "size", None)
                        if _sz and over_limit(int(_sz), EXTRACT_MAX_SINGLE_BYTES):
                            return f"错误：压缩包单文件超过大小上限：{getattr(_fi, 'filename', '?')}"
                except Exception:
                    pass
                for name in names:
                    target = os.path.normpath(os.path.join(base, name))
                    if not (target == base or target.startswith(base + os.sep)):
                        return f"错误：压缩包含越界条目，已中止：{name}"
                z.extractall(dest)
            permissions.audit("extract_archive", dest, f"{len(names)} 个条目")
            return f"已解压 {len(names)} 个条目到 {dest}"
        if ext == ".rar":
            import rarfile
            with rarfile.RarFile(p) as rf:
                infos = rf.infolist()
                if over_limit(len(infos), EXTRACT_MAX_ENTRIES):
                    return f"错误：压缩包条目数超过上限（{EXTRACT_MAX_ENTRIES}），已中止"
                total_size = 0
                for info in infos:
                    target = os.path.normpath(os.path.join(base, info.filename))
                    if not (target == base or target.startswith(base + os.sep)):
                        return f"错误：压缩包含越界条目，已中止：{info.filename}"
                    if over_limit(info.file_size, EXTRACT_MAX_SINGLE_BYTES):
                        return f"错误：压缩包单文件超过大小上限：{info.filename}"
                    total_size += info.file_size
                    if over_limit(total_size, EXTRACT_MAX_TOTAL_BYTES):
                        return "错误：压缩包总解压大小超过上限，已中止"
                rf.extractall(dest)
            permissions.audit("extract_archive", dest, f"{len(infos)} 个条目")
            return f"已解压 {len(infos)} 个条目到 {dest}"
        return f"错误：不支持的压缩格式 {ext or '（无扩展名）'}（支持 zip/tar/gz/7z/rar）"
    except ImportError as e:
        return f"错误：解压该格式需要额外依赖：{e}"
    except Exception as e:
        return f"错误：解压失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "snapshot",
                "description": "文件自动快照操作（写文件/编辑/重命名/数据库写前自动生成）：action=list 列出快照；action=restore 从快照恢复文件原内容（高危：会覆盖当前内容）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["list", "restore"], "description": "操作：list 列出 / restore 恢复"},
                        "id": {"type": "string", "description": "action=restore 时的快照 id（来自 list）"},
                        "limit": {"type": "integer", "description": "action=list 时最多列出条数（默认 50）"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='列出/恢复自动快照',
    preactivate=(('恢复', '撤销', '还原', '回滚文件', '找回', '误删'),),
)
def snapshot(action="", id="", limit=50):
    act = str(action or "").strip().lower()
    if act in ("list", "ls", "列出", "列表"):
        return list_snapshots(limit)
    if act in ("restore", "恢复", "还原"):
        return restore_snapshot(id)
    return "错误：action 仅支持 list / restore"


def list_snapshots(limit=50):
    """列出文件/数据库写操作自动快照（删除可恢复：write/edit/rename/execute 前自动生成）。"""
    try:
        items = snapshot_mod.list_snapshots(int(limit or 50))
    except (TypeError, ValueError):
        items = snapshot_mod.list_snapshots(50)
    if not items:
        return "暂无快照（写文件/编辑/重命名/数据库写操作前会自动生成，可在数据目录 undo/ 查看）"
    lines = ["以下操作自动生成了快照，可用 snapshot(action='restore') 恢复（id 为每行开头的编号）："]
    for s in items:
        size = f"{s['size'] / 1024:.1f}KB" if s.get("size") else "?"
        lines.append(f"- {s['id']} | {s.get('op')} | {s.get('ts')} | {s.get('path')} | {size}{(' | ' + s['note']) if s.get('note') else ''}")
    return "\n".join(lines[:60])


def restore_snapshot(id):
    """从自动快照恢复文件（写文件/编辑/重命名/数据库操作前的原内容）。id 来自 snapshot(action='list')。"""
    ok, msg = snapshot_mod.restore_snapshot(str(id or "").strip())
    return msg if ok else f"错误：{msg}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "batch_rename",
                "description": "批量重命名：把目录内所有文件名中的 pattern 替换为 replacement（dry_run=true 预览不实际改名）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "directory": {"type": "string", "description": "目录绝对路径（须在允许目录内）"},
                        "pattern": {"type": "string", "description": "要替换的原字符串（字面匹配，非正则；文件名含扩展名部分也会被替换）"},
                        "replacement": {"type": "string", "description": "替换为的新字符串（传空字符串表示删除匹配到的片段）"},
                        "dry_run": {"type": "boolean", "description": "可选：true 仅预览改名结果不实际执行（默认 false）"},
                    },
                    "required": ["directory", "pattern", "replacement"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='批量重命名',
    preactivate=(('修改', '编辑', '改动', '改一下', '改一次', '改成', '改为', '改下', '改改', '改掉', '更新', '替换', '重写', '覆盖', '重命名', '改名', '删掉', '删除'), ('批量改名', '批量重命名')),
)
def batch_rename(directory, pattern, replacement, dry_run=False):
    """批量重命名：把文件名中的 pattern 全部替换为 replacement（含扩展名）。"""
    d = permissions.resolve(directory)
    if not d or not os.path.isdir(d):
        return f"错误：目录不存在：{directory}"
    ok, reason = permissions.check_filesystem(d, write=True)
    if not ok:
        return reason
    pattern = str(pattern or "")
    if not pattern:
        return "错误：pattern 必填"
    replacement = str(replacement or "")
    try:
        renamed = []
        copied = []
        failed = []
        for fn in sorted(os.listdir(d)):
            if pattern in fn:
                new = fn.replace(pattern, replacement)
                if new == fn:
                    continue
                src = os.path.join(d, fn)
                dst = os.path.join(d, new)
                # 防路径穿越：replacement 若含 ../ 或路径分隔符（/ \）会把文件
                # 移出目标目录，normpath 后必须仍在 d 内才允许
                dst_norm = os.path.normpath(dst)
                if dst_norm != d and not dst_norm.startswith(d.rstrip("\\/") + os.sep):
                    continue
                if os.path.exists(dst):
                    continue
                if not dry_run:
                    snapshot_mod.snapshot_before("batch_rename", src)
                    try:
                        os.rename(src, dst)
                        renamed.append(f"{fn} → {new}")
                        continue
                    except PermissionError as e:
                        # Windows 文件被占用（WinError 32/5）：改名失败时兜底复制成新名，
                        # 原文件保留并明确告知，避免「以为已改名」留下误发风险。
                        try:
                            shutil.copy2(src, dst)
                        except Exception as e2:
                            failed.append(f"{fn}（被占用/无法改名：{e}；复制兜底也失败：{e2}）")
                            continue
                        copied.append(
                            f"{fn} → {new}（原文件被占用无法改名，已复制为新文件；"
                            "原文件仍保留，请关闭占用程序后手动清理原件）"
                        )
                        continue
                    except OSError as e:
                        failed.append(f"{fn}（改名失败：{e}）")
                        continue
                renamed.append(f"{fn} → {new}")
        total = len(renamed) + len(copied)
        if not total and not failed:
            return f"目录内没有包含「{pattern}」的文件名"
        note = "（预览，未实际重命名）" if dry_run else ""
        lines = []
        if renamed:
            lines.append(f"共 {len(renamed)} 个文件{note}：")
            lines.extend(renamed[:20])
        if copied:
            lines.append(f"⚠ {len(copied)} 个文件因占用走了复制兜底（原文件仍保留）：")
            lines.extend(copied[:20])
        if failed:
            lines.append(f"⚠ {len(failed)} 个文件改名失败：")
            lines.extend(failed[:20])
        if failed and not total:
            return "错误：批量重命名失败：\n" + "\n".join(failed[:20])
        if not dry_run:
            permissions.audit("batch_rename", d, f"{total} 个文件")
        return "\n".join(lines)
    except Exception as e:
        return f"错误：批量重命名失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "process",
                "description": "后台进程管理：action=start 启动长驻进程/长任务（服务器、批量渲染/编译/下载/训练等预计 >1 分钟的操作，返回进程名与 pid，实时输出见进程终端）；action=list 查看进程状态与最近输出；action=stop 按名称或 pid 停止。注意：run_python（约 60s）/run_command（默认 120s）超时会 kill 整个进程树，长任务不要同步干等",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["start", "list", "stop"], "description": "操作：start 启动 / list 列表 / stop 停止"},
                        "command": {"type": "string", "description": "action=start 时的完整命令行，如 python -m http.server 8000"},
                        "name": {"type": "string", "description": "进程名（start 时可指定便于后续查询/停止；stop 时作为定位别名）"},
                        "cwd": {"type": "string", "description": "action=start 时的工作目录（缺省为工作区目录）"},
                        "target": {"type": "string", "description": "action=stop 时的进程名或 pid"},
                        "pid": {"type": "string", "description": "action=stop 时的 pid 别名"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='管理后台进程（启动/列表/停止）',
    preactivate=(('后台进程', '启动服务', '启动服务器', '停止进程', '看进程', '进程列表'),),
)
def process(action="", command="", name="", cwd="", target="", pid=""):
    act = str(action or "").strip().lower()
    if act in ("start", "启动", "开始"):
        return start_process(command, name=name, cwd=cwd)
    if act in ("stop", "停止", "结束"):
        return stop_process(target=target, name=name, pid=pid)
    if act in ("list", "ls", "列表", "status", "状态", "查看"):
        return list_processes()
    return "错误：action 仅支持 start / list / stop"


def start_process(command, name="", cwd=""):
    """后台启动长驻进程（服务器等），输出实时推送终端面板。

    无限制模式：支持完整 shell 语法（管道/重定向/变量）；若在权限页配置了
    「禁命令」（shell.blocklist），命中同样拒绝（与 run_command 同一入口）。
    cwd 可选：在指定目录启动（缺省为工作区目录）；目录不存在会明确报错。
    """
    cmd = str(command or "").strip()
    if not cmd:
        return "错误：命令为空"
    ok, reason, _ = permissions.check_shell(cmd)
    if not ok:
        permissions.audit("start_process", cmd[:200], f"denied: {reason[:120]}")
        return reason
    workdir = str(cwd or "").strip()
    if workdir and not os.path.isdir(workdir):
        return f"错误：工作目录不存在：{workdir}"
    if workdir:
        ok_wd, reason_wd = permissions.check_filesystem(workdir, write=True)
        if not ok_wd:
            permissions.audit("start_process", str(workdir)[:200], f"denied(cwd): {reason_wd[:120]}")
            return reason_wd
    with _PROCESSES_LOCK:
        for k in [k for k, v in PROCESSES.items() if v.get("exited")]:
            PROCESSES.pop(k, None)
        if MAX_PROCESSES and MAX_PROCESSES > 0 and len(PROCESSES) >= MAX_PROCESSES:
            return f"错误：后台进程数已达上限（{MAX_PROCESSES} 个），请先 process(action='stop') 停止部分进程"
    try:
        # shell=True：Windows 走 cmd /c、POSIX 走 /bin/sh -c，原生支持管道/重定向；
        # PYTHONUNBUFFERED=1 替代 -u 注入（shell 模式下无需拆 argv），python 实时日志不缓冲；
        # PYTHONIOENCODING/PYTHONUTF8：强制子进程 stdout 用 UTF-8（Windows 默认 GBK 会乱码）
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=True,
            env=env,
            creationflags=(
                subprocess.CREATE_NO_WINDOW
                if hasattr(subprocess, "CREATE_NO_WINDOW")
                else 0
            ),
            # 与 run_command 一致：在工作目录启动（服务器/脚本的相对路径引用落地）
            cwd=workdir or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or None,
        )
    except Exception as e:
        return f"错误：进程启动失败: {e}"
    # 命名与插入在启动后同一临界区完成：杜绝并发 start 同 base 名互相覆盖
    # （此前查重与插入分开持锁，两并行调用可在间隙抢到同名 → 进程失管无法 stop）
    with _PROCESSES_LOCK:
        for k in [k for k, v in PROCESSES.items() if v.get("exited")]:
            PROCESSES.pop(k, None)
        if MAX_PROCESSES and MAX_PROCESSES > 0 and len(PROCESSES) >= MAX_PROCESSES:
            _kill_tree(proc)  # 启动后才发现达上限：进程必须回收，不能留孤儿
            return f"错误：后台进程数已达上限（{MAX_PROCESSES} 个），请先 process(action='stop') 停止部分进程"
        first_token = (cmd.split(None, 1) or [""])[0]
        base = str(name or "").strip()[:40] or os.path.basename(first_token) or f"proc{len(PROCESSES) + 1}"
        proc_name = base
        i = 2
        while proc_name in PROCESSES:
            proc_name = f"{base}_{i}"
            i += 1
        PROCESSES[proc_name] = {
            "proc": proc,
            "pid": proc.pid,
            "name": proc_name,
            "command": cmd,
            "cwd": workdir or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or "",
            "started": datetime.now().strftime("%H:%M:%S"),
            "started_ts": time.time(),
            "last_activity_ts": time.time(),
            "exited": False,
            "code": None,
            "lines": deque(maxlen=2000),
        }
    _emit_process(proc_name, f"── 进程启动 pid={proc.pid}（{cmd[:120]}）──")
    threading.Thread(target=_process_reader, args=(proc_name,), daemon=True).start()
    permissions.audit("start_process", proc_name, cmd[:200])
    return (
        f"已启动后台进程「{proc_name}」（pid={proc.pid}）\n"
        "实时输出见「工具 → 进程终端」。可用 process(action='stop') 停止，process(action='list') 查询状态。"
    )


def stop_process(target="", name="", process_id="", pid=""):
    """停止后台进程（按名称或 pid 定位并终止，进程由 start_process 启动）。

    参数别名：`target` 是历史名；`name` / `process_id` / `pid` 为等价别名。
    契约错位（start_process 用 name、这里用 target）曾是模型最高频的调用错误，
    故这里全部接受、任一命中即可。
    """
    target = str(target or name or process_id or pid or "").strip()
    if not target:
        return "错误：需要进程名或 pid（target/name/process_id/pid 任一）"
    for name, entry in snapshot_processes():
        if name == target or str(entry["pid"]) == target:
            if not entry["exited"]:
                # 只有确认退出才摘除条目：杀失败就摘 = 进程孤儿化（端口占着、
                # stop/list 都看不见、再也停不掉——历史事故，实测复现过）。
                if not _kill_tree(entry["proc"]):
                    return (f"错误：进程「{name}」（pid={entry['pid']}）未能终止，"
                            f"条目已保留可重试；若需强制终止请用 run_command 执行 "
                            f"`taskkill /F /T /PID {entry['pid']}`。")
                with _PROCESSES_LOCK:
                    entry["exited"] = True
                    PROCESSES.pop(name, None)  # 立即回收条目，防失管/重复 stop
                _emit_process(name, "── 已停止 ──")
                return f"已停止进程「{name}」（pid={entry['pid']}）"
            with _PROCESSES_LOCK:
                PROCESSES.pop(name, None)
            return f"进程「{name}」已退出（code={entry['code']}）"
    running = [f"{n}({e['pid']})" for n, e in snapshot_processes()]
    return f"错误：未找到进程：{target}（运行中：{running or '无'}）"


def list_processes():
    """列出后台进程状态与最近输出。"""
    entries = snapshot_processes()
    if not entries:
        return "当前没有后台进程"
    lines = []
    for name, e in entries:
        status = "运行中" if not e["exited"] else f"已退出(code={e['code']})"
        lines.append(f"· {name}（pid={e['pid']}，{e['started']}，{status}）")
        # 持锁拷贝：reader 线程 extend 与这里迭代并发可能抛 "deque mutated during iteration"
        with _PROCESSES_LOCK:
            recent = list(e["lines"])[-3:]
        for ln in recent:
            lines.append(f"    {ln[:120]}")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "environment_info",
                "description": "获取运行环境信息：Python 版本、已安装的常用包、工作区磁盘空间（避免重复安装已存在的东西）",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    groups=['💻 编程与执行'],
    phrases='环境/依赖信息',
    preactivate=(('环境信息', 'python版本', '已装库', '环境检查', '看环境'),),
)
def environment_info():
    """运行环境信息：避免 AI 重复安装/做无用假设。"""
    import importlib.util

    lines = [f"平台: {sys.platform}", f"Python: {sys.version.split()[0]}"]
    # find_spec 按导入名检测：pillow 的导入名是 PIL（pip 包名 ≠ 导入名）
    _spec_names = {
        "pillow": "PIL", "bs4": "bs4", "yaml": "yaml", "docx": "docx",
        "opencv-python": "cv2", "xlrd": "xlrd", "openpyxl": "openpyxl",
    }
    installed = [
        p if importlib.util.find_spec(_spec_names.get(p, p)) else None
        for p in _COMMON_PACKAGES
    ]
    installed = [p for p in installed if p]
    lines.append(f"已安装常用包: {', '.join(installed) if installed else '（无）'}")
    if permissions.WORKSPACE_DIR:
        try:
            usage = shutil.disk_usage(permissions.WORKSPACE_DIR)
            lines.append(
                f"工作区磁盘: 剩余 {usage.free / 1024 ** 3:.1f}GB / 共 {usage.total / 1024 ** 3:.1f}GB"
            )
        except Exception:
            pass
    # 硬件加速状态（渲染/编码走 GPU 时便于模型判断为何快慢）
    try:
        hw = _dc.ffmpeg_hw_report()
        lines.append(f"视频编码: {hw.get('h264')}（偏好 {hw.get('preference')}，"
                     f"{'GPU 加速' if hw.get('hardware') else 'CPU'}）")
    except Exception:
        pass
    try:
        lines.append(f"CPU 逻辑核数: {os.cpu_count()}")
    except Exception:
        pass
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "find_images",
                "description": "在素材目录中检索本地图片素材（做 PPT/文档时替代占位符）：按文件名关键词、扩展名、最小尺寸筛选，返回候选路径+宽高+大小。便于你从用户本地图库挑选真实素材",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "dir": {"type": "string", "description": "起始目录（须在允许目录内）"},
                        "keyword": {"type": "string", "description": "可选：文件名/路径包含关键词（如 挂号、缴费、案例），支持多个空格分隔=任一命中"},
                        "ext": {"type": "array", "items": {"type": "string"}, "description": "可选：扩展名（默认 png/jpg/jpeg/webp）"},
                        "limit": {"type": "integer", "description": "可选：最多返回条数（默认 30，上限 100）"},
                        "recurse": {"type": "boolean", "description": "可选：是否递归子目录（默认 true，注意 E:/主图 等可能很深，限制条数）"},
                        "min_width": {"type": "integer", "description": "可选：最小宽 px（过滤太小的图标/缩略图）"},
                        "min_height": {"type": "integer", "description": "可选：最小高 px"},
                    },
                    "required": ["dir"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='找素材图',
    preactivate=(('图片', '图像', '截图', '看图', '图表', '视觉执行', '视觉闭环', '屏幕操作'),),
)
def find_images(dir, keyword="", ext=None, limit=30, recurse=True,
                min_width=0, min_height=0):
    """检索本地图片素材候选（路径/尺寸），供选真实图替代占位。"""
    if not str(dir or "").strip():
        return "错误：dir 必填"
    ok, reason = permissions.check_filesystem(dir, write=False)
    if not ok:
        return reason
    p = permissions.resolve(dir)
    if not p or not os.path.isdir(p):
        return f"错误：目录不存在：{dir}"
    try:
        limit = clamp_int(limit, 30, lo=1, hi=100)
    except Exception:
        limit = 30
    exts = {("." + str(x).lstrip(".").lower()) for x in (ext or ["png", "jpg", "jpeg", "webp"])}
    kw_parts = [k for k in str(keyword or "").lower().split() if k.strip()]
    results = []

    def _walk(base):
        try:
            with os.scandir(base) as _it:
                entries = sorted(_it, key=lambda e: e.name)
        except Exception:
            return
        for e in entries:
            if len(results) >= limit:
                return
            try:
                if e.is_dir():
                    if recurse:
                        _walk(e.path)
                else:
                    fn = e.name
                    ext_l = os.path.splitext(fn)[1].lower()
                    if ext_l not in exts:
                        continue
                    if kw_parts and not any(k in os.path.join(base, fn).lower() for k in kw_parts):
                        continue
                    results.append(e.path)
            except OSError:
                continue
    _walk(p)
    # 逐条读尺寸（Pillow 惰性）；失败或过小过滤
    out = []
    for fp in results[:limit]:
        try:
            from PIL import Image
            with Image.open(fp) as im:
                w, h = im.size
        except Exception:
            continue
        if min_width and w < int(min_width):
            continue
        if min_height and h < int(min_height):
            continue
        try:
            sz = os.path.getsize(fp)
        except OSError:
            sz = 0
        out.append(f"{fp}  [{w}x{h}, {sz/1024:.0f}KB]")
        if len(out) >= limit:
            break
    if not out:
        return f"未在 {p} 找到匹配图片（keyword={keyword or '任意'}）"
    note = "（递归）" if recurse else ""
    head = f"在 {p}{note} 找到 {len(out)} 张候选：\n" + "\n".join(out)
    head += "\n提示：文件名常是 hash，别只看名字判断；只有名字无法判断时才抽查内容，无需逐张查看。"
    return head


# ── AI 专属素材空间 ─────────────────────────────────────────
# 理念：AI 从本地任意目录【复制】素材进一个固定的素材库（而非直接改用户原素材），
# 在库内自行按理解重命名/分类，之后做 PPT/文档从库中调用。全程只读原素材 + 写库内，
# blacklist 模式下无需单独授权，且绝不破坏用户原始文件。
def _asset_lib_dir():
    """素材库根目录（AI 固定空间）。默认 <workspace>/素材库，可用 env WHALETALK_ASSET_LIB 覆盖。"""
    env = os.environ.get("WHALETALK_ASSET_LIB", "").strip()
    if env:
        r = permissions.resolve(env)
        if r:
            return r
    ws = permissions.WORKSPACE_DIR
    if ws:
        return os.path.join(ws, "素材库")
    # 兜底：用户主目录下 .whaletalk_assets
    try:
        return os.path.join(os.path.expanduser("~"), ".whaletalk_assets")
    except Exception:
        return os.path.join(os.getcwd(), "素材库")


def _asset_safe_name(base, name):
    """在 base 下生成不冲突的文件名：原名存在则追加 _2、_3…

    先归一为纯文件名（去掉目录成分与 ..）：否则 name 里的 "../../x" 会把复制/重命名
    目标写到素材库之外。
    """
    name = str(name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if name in ("", ".", ".."):
        name = "素材"
    cand = name
    stem, ext = os.path.splitext(name)
    n = 2
    while os.path.exists(os.path.join(base, cand)):
        cand = f"{stem}_{n}{ext}"
        n += 1
    return cand


def _asset_lib_summary(lib):
    exists = os.path.isdir(lib)
    nfiles = 0
    if exists:
        for _root, _dirs, files in os.walk(lib):
            nfiles += len([f for f in files if not f.startswith(".")])
    return lib, exists, nfiles


@tool(
        {
            "type": "function",
            "function": {
                "name": "asset_import",
                "description": "把本地素材【复制】进 AI 专属素材库（不碰原素材）：源可为单文件或目录，复制后按你的意图命名/分类（默认保留原文件名，冲突自动加序号）。返回库内新路径。之后做 PPT/文档从素材库取",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string", "description": "源素材路径（文件或目录）或 find_images 返回的候选路径"},
                        "name": {"type": "string", "description": "可选：入库后的新文件名（如 '挂号缴费机_主图.png'）；缺省保留原名，目录入库则保留原目录名"},
                        "category": {"type": "string", "description": "可选：入库子目录（自动建），用于按你的主题分类（如 '医疗/挂号机'）"},
                        "recursive": {"type": "boolean", "description": "可选：source 为目录时是否递归复制子目录（默认 true）"},
                    },
                    "required": ["source"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='导入素材',
    preactivate=(('图片', '图像', '截图', '看图', '图表', '视觉执行', '视觉闭环', '屏幕操作'),),
)
def asset_import(source, name="", category="", recursive=True):
    """把本地素材复制进素材库（只读原素材，写库内），返回库内路径。"""
    src = permissions.resolve(str(source or "").strip())
    if not src:
        return "错误：源路径无效"
    if not os.path.exists(src):
        return f"错误：源路径不存在：{source}"
    ok, reason = permissions.check_filesystem(src, write=False)
    if not ok:
        return reason
    lib = _asset_lib_dir()
    try:
        os.makedirs(lib, exist_ok=True)
    except Exception as e:
        return f"错误：素材库创建失败: {e}"
    # 目标分类目录（cat 必须留在素材库内；Windows 下 os.path.join 遇盘符绝对路径会重置）
    cat = str(category or "").strip().strip("/\\")
    if ":" in cat or ".." in cat.replace("\\", "/").split("/"):
        return "错误：category 非法（不得含 .. 或盘符）"
    target_dir = os.path.join(lib, cat) if cat else lib
    try:
        _real_lib = os.path.realpath(lib)
        _real_td = os.path.realpath(target_dir)
        if os.path.commonpath([_real_td, _real_lib]) != _real_lib:
            return "错误：category 非法（越出素材库）：%s" % cat[:80]
        target_dir = _real_td
    except (ValueError, OSError):
        return "错误：分类目录无效"
    try:
        os.makedirs(target_dir, exist_ok=True)
    except Exception as e:
        return f"错误：分类目录创建失败: {e}"
    try:
        new_name = str(name or "").strip()
        imported = []
        if os.path.isfile(src):
            stem = new_name or os.path.basename(src)
            fname = _asset_safe_name(target_dir, stem)
            import shutil
            shutil.copy2(src, os.path.join(target_dir, fname))
            imported.append(os.path.join(target_dir, fname))
        else:
            # 目录入库：递归复制其下素材
            top = new_name or os.path.basename(src.rstrip("/\\")) or "素材"
            top = _asset_safe_name(lib if not cat else target_dir, top)
            dest_root = os.path.join(target_dir if cat else lib, top)
            os.makedirs(dest_root, exist_ok=True)
            import shutil
            for root, dirs, files in os.walk(src):
                # 跳过大目录/隐藏/缓存
                dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv")
                           and not d.startswith(".")]
                rel = os.path.relpath(root, src)
                for fn in files:
                    if fn.startswith("."):
                        continue
                    s = os.path.join(root, fn)
                    d = os.path.join(dest_root, rel if rel != "." else "", fn)
                    os.makedirs(os.path.dirname(d), exist_ok=True)
                    shutil.copy2(s, d)
                    imported.append(d)
                if not recursive:
                    dirs[:] = []  # 非递归：只处理根层，不再下潜子目录
        lib_full, _ex, nf = _asset_lib_summary(lib)
        permissions.audit("asset_import", str(source), f"→{lib} {len(imported)} 文件")
        if len(imported) == 1:
            return f"已导入素材库: {imported[0]}（素材库共 {nf} 文件）\n后续可用 asset_list 查看、asset_organize 调整命名/归类。"
        return f"已导入 {len(imported)} 个文件到素材库: {target_dir}（素材库共 {nf} 文件）\n顶层: {lib_full}"
    except Exception as e:
        return f"错误：素材导入失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "asset_list",
                "description": "列出 AI 素材库内容（含分类子目录与文件），可按分类/关键词过滤。做 PPT/文档前从这里找已整理好的素材",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "category": {"type": "string", "description": "可选：只看某分类子目录"},
                        "keyword": {"type": "string", "description": "可选：文件名关键词过滤"},
                        "limit": {"type": "integer", "description": "可选：最多条数（默认 100）"},
                    },
                    "required": [],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='列素材库',
    preactivate=(('图片', '图像', '截图', '看图', '图表', '视觉执行', '视觉闭环', '屏幕操作'),),
)
def asset_list(category="", keyword="", limit=100):
    """列素材库内容（分类/文件名过滤）。返回结构化清单。"""
    lib = _asset_lib_dir()
    if not os.path.isdir(lib):
        return f"素材库为空（{lib}）\n用 asset_import 把本地素材复制进来，AI 自行分类命名后即可调用。"
    cat = str(category or "").strip().strip("/\\")
    if cat and ".." in cat.replace("\\", "/").split("/"):
        return "错误：category 非法（不得含 ..）"
    kw = str(keyword or "").lower().strip()
    base = os.path.join(lib, cat) if cat else lib
    if not os.path.isdir(base):
        return f"分类不存在：{category or ''}"
    lines = [f"📁 AI 素材库: {lib}"]
    n = 0
    try:
        limit = clamp_int(limit, 100, lo=1, hi=500)
    except Exception:
        limit = 100
    # 顶层分类
    for root, dirs, files in os.walk(base):
        rel = os.path.relpath(root, lib)
        prefix = "  " if rel != "." else ""
        dirs.sort(); files.sort()
        if rel != "." and n < limit:
            lines.append(f"{prefix}📂 {rel}/")
        for fn in files:
            if fn.startswith("."):
                continue
            full = os.path.join(root, fn)
            if kw and kw not in fn.lower():
                continue
            if n >= limit:
                break
            try:
                sz = os.path.getsize(full)
            except OSError:
                sz = 0
            relp = os.path.join(rel, fn) if rel != "." else fn
            lines.append(f"{prefix}  • {relp}（{sz/1024:.0f}KB）")
            n += 1
        if n >= limit:
            break
    if n == 0:
        return f"素材库 {lib} 暂无匹配（keyword={keyword or '任意'}）"
    if n >= limit:
        lines.append(f"… 共 {n} 项（已达上限）")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "asset_organize",
                "description": "在 AI 素材库内重命名或移动文件/目录归类（只改库内，不碰用户原素材）。如把 hash 名改成可读名、挪到更贴切的分类",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "素材库内的相对路径（文件或目录，相对素材库根）"},
                        "new_name": {"type": "string", "description": "可选：新的文件名（须在同一分类，保持扩展名）"},
                        "move_category": {"type": "string", "description": "可选：移动到该分类子目录（自动建）"},
                    },
                    "required": ["target"],
                },
            },
        },
    groups=['📁 文件与目录'],
    phrases='整理素材',
    preactivate=(('图片', '图像', '截图', '看图', '图表', '视觉执行', '视觉闭环', '屏幕操作'),),
)
def asset_organize(target, new_name="", move_category=""):
    """素材库内重命名 / 归类（仅库内操作，安全）。"""
    lib = _asset_lib_dir()
    tgt = str(target or "").strip().strip("/\\")
    if not tgt:
        return "错误：target 必填"
    # 防越界：目标必须在素材库内
    src_full = os.path.join(lib, tgt)
    real_src = os.path.realpath(src_full)
    real_lib = os.path.realpath(lib) + os.sep
    if not real_src.startswith(real_lib):
        return "错误：只能在素材库内操作"
    if not os.path.exists(src_full):
        return f"错误：素材库内不存在：{tgt}"
    nn = str(new_name or "").strip()
    mc = str(move_category or "").strip().strip("/\\")
    if not nn and not mc:
        return "错误：需提供 new_name 或 move_category"
    # 防越界：new_name 必须是纯文件名；分类不得含 ..（此前 "../../x" 可把文件移出素材库）
    if nn and ("/" in nn or "\\" in nn or nn in (".", "..") or ".." in nn):
        return "错误：new_name 只能是文件名（不得含路径分隔符或 ..）"
    if mc and ".." in mc.replace("\\", "/").split("/"):
        return "错误：move_category 非法"
    try:
        # 目标目录：move_category 给定则入该分类；否则留在原目录（只改名）
        dest_dir = os.path.join(lib, mc) if mc else os.path.dirname(src_full)
        os.makedirs(dest_dir, exist_ok=True)
        # 目标文件名：给了 new_name 用之；否则用原名（随目录移动）
        fname = nn if nn else os.path.basename(src_full)
        dest = os.path.join(dest_dir, fname)
        real_dest = os.path.realpath(dest)
        real_lib = os.path.realpath(lib) + os.sep
        if not real_dest.startswith(real_lib):
            return "错误：只能在素材库内操作"
        if os.path.abspath(dest) == os.path.abspath(src_full):
            return "错误：新位置与当前相同"
        if os.path.exists(dest):
            return f"错误：目标已存在：{os.path.relpath(dest, lib)}"
        os.rename(src_full, dest)
        permissions.audit("asset_organize", tgt, os.path.relpath(dest, lib))
        return f"已整理: {tgt} → {os.path.relpath(dest, lib)}"
    except Exception as e:
        return f"错误：整理失败: {e}"


__all__ = ['read_file', 'write_file', 'edit_file', 'list_dir', 'search_local', 'find_images', 'asset_import', 'asset_list', 'asset_organize', 'clipboard', 'clipboard_get', 'clipboard_set', 'delete_file', 'archive_files', 'extract_archive', 'snapshot', 'list_snapshots', 'restore_snapshot', 'batch_rename', 'process', 'start_process', 'stop_process', 'list_processes', 'environment_info']
