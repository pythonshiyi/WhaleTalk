"""轻量代码索引与编码上下文注入（Python + JS/TS）。

目标：把「仓库地图 / 符号定位」从模型必须主动想起来调用的 pull 工具，
升级为编码任务默认自动注入的 push 上下文；同时为 project_map / find_symbol
提供进程内增量缓存与 JS/TS 支持，减少重复扫描与 Python-only 盲区。

设计约束：
- 不引入第三方依赖；纯标准库。
- 索引只读、有文件数/大小上限，跳过依赖/产物/用户数据目录。
- 缓存按根目录 + 短 TTL 保存；编辑工具落盘后会主动失效对应缓存。
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
import threading
import time

CODE_EXTS = {".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue"}
_PY_EXTS = {".py", ".pyi"}
_JS_EXTS = CODE_EXTS - _PY_EXTS

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env",
    "dist", "build", "coverage", ".pytest_cache", ".pytest_tmp", ".ruff_cache",
    ".next", ".nuxt", ".idea", ".vscode", "data", "backups",
    "out", "trust", "logs", "log", "tmp", "temp",
}

try:
    DEFAULT_MAX_FILES = int(os.environ.get("WHALETALK_CODE_MAX_FILES", "0") or 0)  # 0 = 不限
except Exception:
    DEFAULT_MAX_FILES = 0
try:
    MAX_FILE_BYTES = int(os.environ.get("WHALETALK_CODE_MAX_FILE_BYTES", "0") or 0)  # 0 = 不限
except Exception:
    MAX_FILE_BYTES = 0
CACHE_TTL = 6.0

_INDEX_LOCK = threading.RLock()
_INDEX_CACHE: dict[str, dict] = {}

_JS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\b")
_JS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)\b")
_JS_CONST_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
    r"(?:async\s*)?(?:\([^)]*\)\s*=>|function\b|[A-Za-z_$][\w$]*\s*=>)")
_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]*?\s+from\s+)?|require\s*\(\s*|import\s*\(\s*)['"]([^'"]+)['"]""")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{1,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _norm_root(root):
    try:
        return os.path.abspath(str(root or "."))
    except (OSError, ValueError):
        return os.path.abspath(".")


def invalidate(path=None):
    """编辑/写入后失效索引：传路径时清掉最近 root；不传清全部。"""
    with _INDEX_LOCK:
        if not path:
            _INDEX_CACHE.clear()
            return
        p = os.path.abspath(str(path))
        # 清理路径所在的、已知的缓存根
        for root in list(_INDEX_CACHE):
            try:
                if os.path.commonpath([root, p]) == root:
                    _INDEX_CACHE.pop(root, None)
            except ValueError:
                continue


def _parse_python(src, rel):
    syms = []
    imports = []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return syms, imports, None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            syms.append({"name": node.name, "kind": "def", "line": getattr(node, "lineno", 0)})
        elif isinstance(node, ast.ClassDef):
            syms.append({"name": node.name, "kind": "class", "line": getattr(node, "lineno", 0)})
        elif isinstance(node, ast.Import):
            imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            mod = "." * node.level + (node.module or "")
            imports.append(mod)
            imports.extend(a.name for a in node.names if a.name != "*")
    # 去重保序
    seen = set()
    uniq = []
    for s in syms:
        key = (s["name"], s["kind"], s["line"])
        if key not in seen:
            seen.add(key)
            uniq.append(s)
    return uniq, list(dict.fromkeys(imports)), None


def _parse_js(src):
    syms = []
    imports = []
    for i, line in enumerate(src.splitlines(), 1):
        m = _JS_FUNC_RE.match(line)
        if m:
            syms.append({"name": m.group(1), "kind": "def", "line": i})
            continue
        m = _JS_CLASS_RE.match(line)
        if m:
            syms.append({"name": m.group(1), "kind": "class", "line": i})
            continue
        m = _JS_CONST_RE.match(line)
        if m:
            syms.append({"name": m.group(1), "kind": "const", "line": i})
    for m in _JS_IMPORT_RE.finditer(src):
        imports.append(m.group(1))
    return syms, list(dict.fromkeys(imports)), None


def _scan(root, max_files=DEFAULT_MAX_FILES):
    root = _norm_root(root)
    files = []
    truncated = False
    if not os.path.isdir(root):
        return {"root": root, "files": files, "truncated": False, "ts": time.monotonic()}
    for dp, dirs, fnames in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(fnames):
            if max_files and max_files > 0 and len(files) >= max_files:
                truncated = True
                break
            ext = os.path.splitext(fn)[1].lower()
            if ext not in CODE_EXTS:
                continue
            full = os.path.join(dp, fn)
            try:
                st = os.stat(full)
            except OSError:
                continue
            if MAX_FILE_BYTES and MAX_FILE_BYTES > 0 and st.st_size > MAX_FILE_BYTES:
                continue
            rel = os.path.relpath(full, root).replace("\\", "/")
            try:
                with open(full, encoding="utf-8", errors="replace") as f:
                    src = f.read()
            except OSError:
                continue
            if ext in _PY_EXTS:
                syms, imports, err = _parse_python(src, rel)
                lang = "python"
            else:
                syms, imports, err = _parse_js(src)
                lang = "js"
            files.append({
                "rel": rel, "ext": ext, "lang": lang, "size": st.st_size,
                "mtime": st.st_mtime, "symbols": syms, "imports": imports,
                "error": err,
            })
        if max_files and max_files > 0 and len(files) >= max_files:
            truncated = True
            break
    return {"root": root, "files": files, "truncated": truncated, "ts": time.monotonic()}


def get_index(root, *, force=False, max_files=DEFAULT_MAX_FILES):
    root = _norm_root(root)
    now = time.monotonic()
    with _INDEX_LOCK:
        ent = _INDEX_CACHE.get(root)
        if ent and not force and now - ent.get("ts", 0) <= CACHE_TTL:
            return ent
    # 扫描放在锁外，避免慢盘扫描阻塞其它根目录查询
    idx = _scan(root, max_files=max_files)
    with _INDEX_LOCK:
        _INDEX_CACHE[root] = idx
    return idx


def _clip(text, limit):
    s = str(text)
    return s if len(s) <= limit else s[: max(0, limit - 1)] + "…"


def _sym_text(syms, limit=0):
    if not syms:
        return ""
    parts = []
    seen = set()
    for s in syms:
        name = s.get("name") or ""
        kind = s.get("kind") or ""
        label = {"def": "", "class": "class ", "const": "const "}.get(kind, kind + " ")
        item = f"{label}{name}"
        if item in seen:
            continue
        seen.add(item)
        parts.append(item)
        if limit and limit > 0 and len(parts) >= limit:
            break
    return ", ".join(parts)


def build_repo_map(root=None, max_files=0, max_chars=0):
    """project_map 工具的实现：文件树 + Python/JS/TS 符号表 + import 依赖。0 = 不限。"""
    _mf = int(max_files or 0)
    idx = get_index(root, max_files=_mf if _mf > 0 else DEFAULT_MAX_FILES)
    files = idx["files"][:_mf] if _mf > 0 else idx["files"]
    np = sum(1 for f in files if f["lang"] == "python")
    nj = sum(1 for f in files if f["lang"] == "js")
    lines = [
        f"项目地图：{idx['root']}",
        f"代码文件数：{len(files)}（Python {np} / JS·TS {nj}）"
        + ("（已达扫描上限，结果可能不完整）" if idx.get("truncated") else ""),
        "",
        "[文件树]",
    ]
    for f in files:
        lines.append(f"  {f['rel']}")
    sym_lines = []
    dep_lines = []
    for f in files:
        st = _sym_text(f["symbols"])
        if st:
            sym_lines.append(f"  {f['rel']}: {st}")
        if f["imports"]:
            dep_lines.append(f"  {f['rel']} -> {', '.join(f['imports'])}")
    if sym_lines:
        lines += ["", "[符号表]"] + sym_lines
    if dep_lines:
        lines += ["", "[依赖图]"] + dep_lines
    if not sym_lines and not dep_lines:
        lines += ["", "（未发现可解析的符号或 import）"]
    out = "\n".join(lines)
    try:
        _mc = int(max_chars or 0)
    except (TypeError, ValueError):
        _mc = 0
    return out if _mc <= 0 or len(out) <= _mc else out[: _mc - 1] + "…"


def find_symbols(root, name, max_files=DEFAULT_MAX_FILES):
    """返回 (defs, refs)：
    defs: [{"file","line","kind","signature"}]
    refs: [{"file","line"}]
    覆盖 Python AST 定义与 JS/TS 正则定义；引用用词边界正则扫描索引内源文件。
    """
    name = str(name or "").strip()
    if not name:
        return [], []
    idx = get_index(root, max_files=max_files)
    root_abs = idx["root"]
    defs = []
    refs = []
    pat = re.compile(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])")
    for f in idx["files"]:
        for s in f.get("symbols") or []:
            if s.get("name") == name:
                defs.append({
                    "file": f["rel"], "line": s.get("line", 0),
                    "kind": s.get("kind", ""), "signature": s.get("name", ""),
                })
    # 引用扫描：读文件但限制大小，按行匹配；定义所在行不重复计引用
    for f in idx["files"]:
        full = os.path.join(root_abs, f["rel"].replace("/", os.sep))
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                for lineno, line in enumerate(fh, 1):
                    if not pat.search(line):
                        continue
                    if any(d["file"] == f["rel"] and d["line"] == lineno for d in defs):
                        continue
                    refs.append({"file": f["rel"], "line": lineno})
        except OSError:
            continue
    return defs, refs


def _query_tokens(text):
    s = str(text or "")
    toks = set(w.lower() for w in _WORD_RE.findall(s))
    for c in _CJK_RE.findall(s):
        # 中文查询取二元切分，足够匹配中文文件名/注释符号
        for i in range(len(c) - 1):
            toks.add(c[i:i + 2])
    return {t for t in toks if len(t) >= 2}


def _rank_files(files, query, limit=8):
    toks = _query_tokens(query)
    if not files:
        return []
    scored = []
    for f in files:
        rel_l = f["rel"].lower()
        stem = os.path.splitext(os.path.basename(rel_l))[0]
        sym_names = [str(s.get("name") or "").lower() for s in f.get("symbols") or []]
        score = 0.0
        for t in toks:
            if t == stem or t in stem:
                score += 5.0
            elif t in rel_l:
                score += 2.0
            if any(t == sn for sn in sym_names):
                score += 4.0
            elif any(t in sn for sn in sym_names):
                score += 2.0
        # 入口文件/浅层文件轻微加权，查询无命中时也能给出有用骨架
        depth = rel_l.count("/")
        if depth == 0:
            score += 0.4
        if stem in ("main", "app", "api_server", "server", "index", "__init__", "package"):
            score += 0.6
        if score > 0:
            scored.append((score, depth, f["rel"], f))
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    picked = [x[3] for x in scored[:limit]]
    if not picked:
        # 无关键词命中：按浅层 + 短路径给出少量骨架文件
        ordered = sorted(files, key=lambda f: (f["rel"].count("/"), f["rel"]))[: min(limit, 5)]
        picked = ordered
    return picked


def _git_changes(root):
    """轻量 git 状态摘要；非仓库/超时返回空。"""
    try:
        r = subprocess.run(
            ["git", "status", "--short", "--untracked-files=no"],
            cwd=root, capture_output=True, text=True, timeout=2.0,
        )
        if r.returncode != 0:
            return []
        return [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()][:12]
    except (OSError, subprocess.SubprocessError):
        return []


def resolve_root(text, active_dir=None):
    """从用户消息中识别可能的项目目录；否则回退 active_dir / cwd。

    仅做轻量启发式：命中显式盘符路径/引号路径，或 active_dir 下的顶层子目录名。
    """
    base = _norm_root(active_dir or os.getcwd())
    s = str(text or "")
    cands = re.findall(r"[A-Za-z]:[\\/][^\s\"'<>|]+", s)
    cands += re.findall(r"[`\"']([^`\"']{2,200})[`\"']", s)
    for c in cands:
        c = c.strip().strip("`\"'")
        if not c:
            continue
        p = c if os.path.isabs(c) else os.path.join(base, c)
        if os.path.isfile(p):
            p = os.path.dirname(p)
        if os.path.isdir(p):
            return _norm_root(p)
    try:
        entries = [d for d in os.listdir(base)
                   if d not in SKIP_DIRS and os.path.isdir(os.path.join(base, d))]
    except OSError:
        entries = []
    low = s.lower()
    # 最长名优先，避免 "app" 抢占 "app-server"
    for name in sorted(entries, key=len, reverse=True):
        if len(name) >= 3 and not name.startswith(".") and name.lower() in low:
            return _norm_root(os.path.join(base, name))
    return base


def build_coding_context(messages, root=None, *, budget=4000):
    """编码任务自动注入文本：仓库概览 + 与查询相关的文件/符号 + git 变更。"""
    if not root:
        return ""
    idx = get_index(root)
    files = idx.get("files") or []
    if not files:
        return ""
    last_user = ""
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(str(x.get("text") or "") for x in c if isinstance(x, dict))
            last_user = str(c or "")
            break
    np = sum(1 for f in files if f["lang"] == "python")
    nj = sum(1 for f in files if f["lang"] == "js")
    lines = [
        "[编码上下文·自动注入]",
        f"工作根目录：{idx['root']}",
        f"已索引源文件 {len(files)} 个（Python {np} / JS·TS {nj}）"
        + ("；已达上限，仅覆盖部分文件" if idx.get("truncated") else ""),
        "使用约定：改前用 read_file 读目标原文；跨文件定位用 find_symbol / code_lookup；"
        "改完运行 run_tests 或 verify(action=\"project\")，失败则修复重跑。",
    ]
    # 顶层目录概览（最多 12 项）
    top = {}
    for f in files:
        head = f["rel"].split("/", 1)[0] if "/" in f["rel"] else "."
        top[head] = top.get(head, 0) + 1
    if top:
        items = sorted(top.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
        lines.append("[布局] " + "；".join(f"{k}/×{v}" if k != "." else f"(根)×{v}" for k, v in items))

    picked = _rank_files(files, last_user, limit=8)
    if picked:
        lines.append("[相关文件与符号]")
        for f in picked:
            st = _sym_text(f.get("symbols") or [], limit=8)
            deps = ", ".join((f.get("imports") or [])[:5])
            detail = []
            if st:
                detail.append(f"符号：{st}")
            if deps:
                detail.append(f"import：{deps}")
            suffix = ("（" + "；".join(detail) + "）") if detail else ""
            lines.append(f"- {f['rel']}{suffix}")

    changes = _git_changes(idx["root"])
    if changes:
        lines.append("[当前未提交变更] " + "；".join(_clip(x, 90) for x in changes[:8]))

    out = "\n".join(lines)
    if len(out) > budget:
        out = out[: max(0, budget - 1)] + "…"
    return out
